"""Exercise the publishing scripts without credentials, Docker, or network access."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from zipfile import ZipFile


SCRIPTS = Path(__file__).resolve().parent
METADATA_ENV = {"APP_VERSION", "PR_NUMBER", "PR_HEAD_SHA", "PR_HEAD_REF"}
ENV = {key: val for key, val in os.environ.items() if key not in METADATA_ENV}
LEGACY_SCRIPT = os.environ.get("LEGACY_BUILD_METADATA")


class BuildMetadataTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        (self.repo / "scripts").mkdir()
        shutil.copy(SCRIPTS / "build-metadata.sh", self.repo / "scripts")
        (self.repo / "gradle.properties").write_text("baseVersion=0.3.0\n")
        self.git("init", "-q", "-b", "master")
        self.git("add", ".")
        self.commit("initial", 1700000000)

    def git(self, *args, input_text=None):
        return subprocess.check_output(
            ["git", *args], input=input_text, cwd=self.repo, env=ENV, text=True,
        ).strip()

    def commit(self, message, time, *parents):
        tree = self.git("write-tree")
        identity = f"Fixture <fixture@example.invalid> {time} +0000"
        obj = "\n".join([
            f"tree {tree}", *(f"parent {parent}" for parent in parents),
            f"author {identity}", f"committer {identity}", "", message, "",
        ])
        commit = self.git("hash-object", "-t", "commit", "-w", "--stdin", input_text=obj)
        self.git("update-ref", "HEAD", commit)
        return commit

    def metadata(self, *args, env=None, repo=None, name="build-metadata.sh"):
        return subprocess.run(
            ["bash", str((repo or self.repo) / "scripts" / name), *args],
            env=ENV | (env or {}), capture_output=True, check=False,
        )

    def test_no_pr_context_matches_legacy_clean_and_dirty(self):
        if LEGACY_SCRIPT:
            shutil.copy(LEGACY_SCRIPT, self.repo / "scripts/legacy-build-metadata.sh")
            (self.repo / ".git/info/exclude").write_text("scripts/legacy-build-metadata.sh\n")
        head = self.git("rev-parse", "HEAD")
        for dirty in (False, True):
            with self.subTest(dirty=dirty):
                if dirty:
                    (self.repo / "untracked").touch()
                pairs = [
                    f"APP_VERSION=0.3.0-{head[:7]}{'-dirty' if dirty else ''}",
                    f"GIT_COMMIT={head}", "GIT_BRANCH=master",
                    f"GIT_DIRTY={str(dirty).lower()}", "GIT_COMMIT_TIME=1700000000",
                ]
                for args, output in (
                    ([], "\n".join(pairs) + "\n"),
                    (["--docker-args"], "".join(f"--build-arg {item} " for item in pairs) + "\n"),
                ):
                    result = self.metadata(*args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, output.encode())
                    if LEGACY_SCRIPT:
                        old = self.metadata(*args, name="legacy-build-metadata.sh")
                        self.assertEqual(old.returncode, 0, old.stderr)
                        self.assertEqual(result.stdout, old.stdout)
        result = self.metadata(env={"APP_VERSION": "9.1.2"})
        self.assertTrue(result.stdout.startswith(b"APP_VERSION=9.1.2\n"))

    def make_pr_merge(self):
        initial = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "feature/SED-1060")
        head = self.commit("head", 1700000010, initial)
        self.git("checkout", "-q", "master")
        base = self.commit("base", 1700000020, initial)
        merge = self.commit("synthetic merge", 1700000030, base, head)
        return {"PR_NUMBER": "23", "PR_HEAD_SHA": head, "PR_HEAD_REF": "feature/SED-1060"}, base, merge

    def test_pr_merge_ref_uses_head_and_first_parent_even_in_shallow_checkout(self):
        env, base, merge = self.make_pr_merge()
        checkout = Path(self.temp.name) / "checkout"
        self.git("clone", "-q", "--depth", "2", self.repo.as_uri(), str(checkout))
        subprocess.run(["git", "-C", checkout, "checkout", "-q", "--detach", merge], check=True)
        head = env["PR_HEAD_SHA"]
        version = f"0.3.0-pr-23-{head[:7]}"
        for dirty in (False, True):
            with self.subTest(dirty=dirty):
                if dirty:
                    (checkout / "untracked").touch()
                result = self.metadata(env=env, repo=checkout)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.decode().splitlines(), [
                    f"APP_VERSION={version}", f"GIT_COMMIT={head}", "GIT_BRANCH=feature/SED-1060",
                    f"GIT_DIRTY={str(dirty).lower()}", "GIT_COMMIT_TIME=1700000010",
                    f"GIT_BASE_COMMIT={base}",
                ])
        override = self.metadata("--docker-args", env=env | {"APP_VERSION": "9.1.2"}, repo=checkout)
        self.assertEqual(override.returncode, 0, override.stderr)
        self.assertTrue(override.stdout.startswith(b"--build-arg APP_VERSION=9.1.2 "))
        self.assertIn(f"--build-arg GIT_BASE_COMMIT={base} ".encode(), override.stdout)

    def test_rejects_incomplete_or_malformed_context(self):
        env, _, _ = self.make_pr_merge()
        for variables in (
            {"PR_NUMBER": "23"}, env | {"PR_NUMBER": ""}, env | {"PR_NUMBER": "0"},
            env | {"PR_HEAD_SHA": "1234567"}, env | {"PR_HEAD_REF": "invalid\nline"},
        ):
            with self.subTest(variables=variables):
                result = self.metadata(env=variables)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"Expected PR_NUMBER", result.stderr)

    def test_rejects_stale_merge_and_missing_parents(self):
        env, base, _ = self.make_pr_merge()
        shallow = Path(self.temp.name) / "too-shallow"
        self.git("clone", "-q", "--depth", "1", self.repo.as_uri(), str(shallow))
        for result in (
            self.metadata(env=env | {"PR_HEAD_SHA": base}),
            self.metadata(env=env, repo=shallow),
        ):
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")
            self.assertIn(b"Expected the PR merge ref", result.stderr)


class ImageTagGuardTest(unittest.TestCase):
    image = "ghcr.io/example/mock-bank"
    manifest = b'{"schemaVersion":2}'
    digest = "sha256:" + hashlib.sha256(manifest).hexdigest()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.jar = self.root / "fixture.jar"
        self.log = self.root / "docker.log"
        docker = self.root / "docker"
        docker.write_text("""#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "$DOCKER_LOG"
case "$1" in
    buildx)
        [[ "$2 $3 $4" == 'imagetools inspect --raw' ]]
        printf '%s' '{"schemaVersion":2}'
        if [[ "$5" == *-wrong-digest ]]; then printf ' '; fi
        ;;
    create)
        [[ "$2 $3 $4" == "--pull always $EXPECTED_IMAGE" ]]
        printf '%s\n' fixture-container
        ;;
    cp)
        [[ "$2" == fixture-container:/app/app.jar ]]
        cp "$FIXTURE_JAR" "$3"
        ;;
    rm)
        [[ "$2" == fixture-container ]]
        ;;
    *) exit 1 ;;
esac
""")
        docker.chmod(0o755)

    def run_guard(self, *args):
        return subprocess.run(
            ["bash", SCRIPTS / "check-image-tags.sh", *args],
            env=ENV | {
                "PATH": f"{self.root}:{ENV['PATH']}", "DOCKER_LOG": str(self.log),
                "FIXTURE_JAR": str(self.jar), "EXPECTED_IMAGE": f"{self.image}@{self.digest}",
            }, capture_output=True, text=True, check=False,
        )

    def write_build_version(self, version):
        with ZipFile(self.jar, "w") as jar:
            jar.writestr("META-INF/build-info.properties", f"build.version={version}\n")

    def test_checks_each_tag_and_reads_the_pushed_jar(self):
        self.write_build_version("0.3.0-aaaaaaa")
        refs = [f"{self.image}:sha-aaaaaaa", f"{self.image}:0.3.0-aaaaaaa"]
        result = self.run_guard("--pushed", self.digest, *refs)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("the pushed jar version 0.3.0-aaaaaaa is an image tag", result.stdout)
        self.assertEqual(self.log.read_text().splitlines()[:2], [
            f"buildx imagetools inspect --raw {ref}" for ref in refs
        ])
        self.assertTrue(self.log.read_text().endswith("rm fixture-container\n"))

    def test_rejects_mismatched_jar_version(self):
        self.write_build_version("0.3.0-aaaaaaa")
        result = self.run_guard("--pushed", self.digest, f"{self.image}:0.3.0-bbbbbbb")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not among the pushed tags", result.stderr)
        self.assertTrue(self.log.read_text().endswith("rm fixture-container\n"))

    def test_pr_aliases_require_the_canonical_version_tag(self):
        version = "0.3.0-pr-23-aaaaaaa"
        self.write_build_version(version)
        aliases = [f"{self.image}:pr-23", f"{self.image}:pr-23-aaaaaaa"]
        result = self.run_guard("--pushed", self.digest, *aliases)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not among the pushed tags", result.stderr)

        result = self.run_guard("--pushed", self.digest, f"{self.image}:{version}", *aliases)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"the pushed jar version {version} is an image tag", result.stdout)

    def test_rejects_latest_before_contacting_docker(self):
        forbidden_tag = "latest"
        forbidden = f"{self.image}:{forbidden_tag}"
        for options in (("--preflight",), ("--pushed", self.digest)):
            with self.subTest(options=options):
                result = self.run_guard(*options, f"{self.image}:0.3.0-aaaaaaa", forbidden)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Refusing forbidden tag latest", result.stderr)
        self.assertFalse(self.log.exists())

    def test_rejects_a_tag_that_does_not_resolve_to_the_pushed_digest(self):
        result = self.run_guard("--pushed", self.digest, f"{self.image}:0.3.0-wrong-digest")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not resolve to the pushed digest", result.stderr)
        self.assertNotIn("create", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
