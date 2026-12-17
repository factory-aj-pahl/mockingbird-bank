"""Exercise the publishing scripts without credentials, Docker, or network access."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from textwrap import dedent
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

    def make_pr_merge(self, branch="feature/SED-1060"):
        initial = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", branch)
        head = self.commit("head", 1700000010, initial)
        self.git("checkout", "-q", "master")
        base = self.commit("base", 1700000020, initial)
        merge = self.commit("synthetic merge", 1700000030, base, head)
        return {"PR_NUMBER": "23", "PR_HEAD_SHA": head, "PR_HEAD_REF": branch}, base, merge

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
                    f"GIT_COMMIT_SHORT={head[:7]}",
                ])
        override = self.metadata("--docker-args", env=env | {"APP_VERSION": "9.1.2"}, repo=checkout)
        self.assertEqual(override.returncode, 0, override.stderr)
        self.assertTrue(override.stdout.startswith(b"--build-arg APP_VERSION=9.1.2 "))
        self.assertIn(f"--build-arg GIT_BASE_COMMIT={base} ".encode(), override.stdout)
        self.assertNotIn(b"GIT_COMMIT_SHORT", override.stdout)

    def test_pr_publisher_uses_script_short_sha_and_preserves_quoted_ref(self):
        ref = 'feature/csv,"quoted",name'
        env, _, _ = self.make_pr_merge(ref)
        result = self.metadata(env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"GIT_BRANCH={ref}\n".encode(), result.stdout)
        workflow = (SCRIPTS.parent / ".github/workflows/qa.yml").read_text().split(
            "\n  publish-dockerhub:\n", maxsplit=1
        )[1]
        self.assertIn('${{ steps.buildmeta.outputs.GIT_COMMIT_SHORT }}', workflow)
        self.assertIn('GIT_BRANCH: ${{ steps.buildmeta.outputs.GIT_BRANCH }}', workflow)
        build_args = workflow.split("build-args: |\n", maxsplit=1)[1].split("          cache-from:", maxsplit=1)[0]
        self.assertIn("GIT_BRANCH", dedent(build_args).splitlines())
        self.assertNotIn("GIT_BRANCH=", build_args)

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


class PublishDeploymentTest(unittest.TestCase):
    workflow = (SCRIPTS.parent / ".github/workflows/publish-image.yml").read_text()
    publish, deployment = workflow.split("\n  deployment-smoke-test:\n", maxsplit=1)

    def test_failed_verification_does_not_skip_deployment_record_or_start_image(self):
        self.assertIn(
            "pushed_digest: ${{ steps.push.outcome == 'success' && steps.push.outputs.digest || '' }}",
            self.publish,
        )
        job = self.deployment.split("\n    steps:\n", maxsplit=1)[0]
        self.assertIn("needs: publish", job)
        self.assertIn("if: ${{ !cancelled() && needs.publish.outputs.pushed_digest != '' }}", job)
        self.assertIn("PUBLISH_RESULT: ${{ needs.publish.result }}", job)
        self.assertIn("IMAGE_DIGEST: ${{ needs.publish.outputs.pushed_digest }}", job)
        self.assertIn("image: ${{ needs.publish.result == 'success' && 'postgres:16-alpine' || '' }}", job)
        for name in (
            "Log in to GHCR",
            "Pull the image that was just published",
            "Boot the image and wait for a healthy /actuator/health",
        ):
            with self.subTest(name=name):
                self.assertIn("if: needs.publish.result == 'success'", self.step(name))
        for name in (
            "Pull the image that was just published",
            "Boot the image and wait for a healthy /actuator/health",
        ):
            self.assertIn('"$IMAGE_NAME@$IMAGE_DIGEST"', self.step(name))

    def step(self, name):
        return self.deployment.split(f"\n      - name: {name}\n", maxsplit=1)[1].split(
            "\n      - name:", maxsplit=1
        )[0]

    def test_create_deployment_describes_the_pushed_digest_and_actual_action(self):
        script = dedent(self.step("Create GitHub deployment").split("run: |\n", maxsplit=1)[1])
        commit = "d" * 40
        image = "ghcr.io/fixture/repo"
        digest = "sha256:" + "a1" * 32
        for publish, description in (("success", "Smoke test"), ("failure", "Verification failed")):
            with self.subTest(publish=publish), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                gh = root / "gh"
                gh.write_text("""#!/usr/bin/env bash
set -euo pipefail
case "$*" in
    "api repos/fixture/repo/deployments --input - --jq .id")
        cat > "$FIXTURE_PAYLOAD"
        printf '%s\\n' 123
        ;;
    "api repos/fixture/repo/deployments/123/statuses "*)
        printf '%s\\n' "$@" > "$FIXTURE_STATUS"
        ;;
    *) exit 1 ;;
esac
""")
                gh.chmod(0o755)
                payload = root / "payload"
                status = root / "status"
                outputs = root / "outputs"
                env = ENV | {
                    "PATH": f"{temp}:{ENV['PATH']}", "PUBLISH_RESULT": publish,
                    "IMAGE_NAME": image, "IMAGE_DIGEST": digest, "GITHUB_SHA": commit,
                    "GITHUB_REPOSITORY": "fixture/repo", "GITHUB_OUTPUT": str(outputs),
                    "FIXTURE_PAYLOAD": str(payload), "FIXTURE_STATUS": str(status),
                }
                result = subprocess.run(
                    ["bash", "-c", script], capture_output=True, env=env, text=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(payload.read_text()), {
                    "ref": commit, "environment": "production", "auto_merge": False,
                    "required_contexts": [], "description": f"{description}: {image}@{digest}",
                })
                self.assertEqual(outputs.read_text(), "id=123\n")
                if publish == "success":
                    self.assertIn("state=in_progress", status.read_text().splitlines())
                else:
                    self.assertFalse(status.exists())

    def test_report_records_guard_failure_instead_of_health_failure(self):
        step = self.step("Report deployment status")
        self.assertIn("if: always() && steps.create-deployment.outputs.id != ''", step)
        self.assertIn("SMOKE_OUTCOME: ${{ steps.smoke_test.outcome }}", step)
        script = dedent(step.split("run: |\n", maxsplit=1)[1])
        for publish, smoke, state, reason in (
            ("failure", "skipped", "failure", "did not pass version and tag verification"),
            ("success", "failure", "failure", "failed to boot or become healthy"),
            ("success", "success", "success", "reported UP"),
        ):
            with self.subTest(publish=publish, smoke=smoke), tempfile.TemporaryDirectory() as temp:
                gh = Path(temp) / "gh"
                gh.write_text("#!/usr/bin/env bash\nprintf '%s\\n' \"$@\" >&2\n")
                gh.chmod(0o755)
                env = ENV | {
                    "PATH": f"{temp}:{ENV['PATH']}", "GITHUB_REPOSITORY": "fixture/repo",
                    "DEPLOYMENT_ID": "123", "PUBLISH_RESULT": publish, "SMOKE_OUTCOME": smoke,
                }
                result = subprocess.run(
                    ["bash", "-c", script], capture_output=True, env=env, text=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("repos/fixture/repo/deployments/123/statuses\n", result.stderr)
                self.assertIn(f"state={state}\n", result.stderr)
                self.assertRegex(result.stderr, rf"description=.*{re.escape(reason)}")

    def test_alert_distinguishes_verification_and_health_failure(self):
        step = self.step("Notify Slack if verification or the smoke test failed")
        self.assertIn("if: ${{ !cancelled() && (failure() || needs.publish.result == 'failure') }}", step)
        script = dedent(step.split("run: |\n", maxsplit=1)[1])
        image = "ghcr.io/fixture/repo"
        digest = "sha256:" + "a1" * 32
        stale_tag = f"{image}:sha-deadbee"
        with tempfile.TemporaryDirectory() as temp:
            curl = Path(temp) / "curl"
            curl.write_text("#!/usr/bin/env bash\nprintf '%s\\n' \"$@\"\n")
            curl.chmod(0o755)
            for publish, webhook, reason in (
                ("failure", "fixture", "was not booted"),
                ("success", "fixture", "never reported healthy"),
                ("failure", "", None),
            ):
                with self.subTest(publish=publish, webhook=bool(webhook)):
                    env = ENV | {
                        "PATH": f"{temp}:{ENV['PATH']}", "PUBLISH_RESULT": publish,
                        "SLACK_WEBHOOK_URL": webhook, "RUN_URL": "https://example.invalid/run",
                        "IMAGE_NAME": image, "IMAGE_DIGEST": digest, "IMAGE_TAG": stale_tag,
                    }
                    result = subprocess.run(
                        ["bash", "-c", script], capture_output=True, env=env, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if reason:
                        self.assertIn(f"pushed image `{image}@{digest}` {reason}", result.stdout)
                        self.assertNotIn(stale_tag, result.stdout)
                    else:
                        self.assertEqual("", result.stdout)
                        self.assertIn("skipping Slack notification", result.stderr)


class ReleaseVersionTest(unittest.TestCase):
    def test_version_gate_reserves_master_tags_before_release_side_effects(self):
        workflow = (SCRIPTS.parent / ".github/workflows/release.yml").read_text()
        prefix, script_and_steps = workflow.split(
            "      - name: Determine version from tag\n        id: version\n        run: |\n",
            maxsplit=1,
        )
        self.assertNotIn("release-drafter/release-drafter", prefix)
        script, remaining = script_and_steps.split("\n      - name:", maxsplit=1)
        self.assertIn("release-drafter/release-drafter", remaining)
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            for ref, rejected in (
                ("v0.3.0-deadbee", True), ("v1.2.3-1234567", True),
                ("v0.3.0", False), ("v1.2.3-rc.1", False), ("v1.2.3-abcdef01", False),
            ):
                with self.subTest(ref=ref):
                    output.write_text("")
                    result = subprocess.run(
                        ["bash", "-c", dedent(script)],
                        env=ENV | {"GITHUB_REF_NAME": ref, "GITHUB_OUTPUT": str(output)},
                        capture_output=True, text=True, check=False,
                    )
                    if rejected:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("reserved for master image tags", result.stderr)
                        self.assertEqual(output.read_text(), "")
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(output.read_text(), f"version={ref[1:]}\n")


if __name__ == "__main__":
    unittest.main()
