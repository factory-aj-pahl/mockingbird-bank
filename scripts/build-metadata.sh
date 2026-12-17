#!/usr/bin/env bash
# Prints the build metadata the Dockerfile's build args expect, computed from
# this git checkout - the Docker build context has no .git (see
# .dockerignore), so this is how the version and commit reach the image.
# Mirrors the version logic at the top of build.gradle, reading the same
# baseVersion from gradle.properties.
#
#   scripts/build-metadata.sh                KEY=value lines (e.g. >> "$GITHUB_OUTPUT")
#   scripts/build-metadata.sh --docker-args  --build-arg KEY=value ... for `docker build`
#
# On a PR merge ref, set PR_NUMBER, PR_HEAD_SHA and PR_HEAD_REF together to
# report the real head and record the tested merge's first parent separately.
# The KEY=value form also emits GIT_COMMIT_SHORT in PR mode for image tags.
# Set APP_VERSION to override either computed version (releases use the tag).
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

base_version="$(sed -n 's/^baseVersion=//p' gradle.properties)"

commit="$(git rev-parse HEAD 2>/dev/null || true)"
commit="${commit:-unknown}"
short_commit="${commit:0:7}"

branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
if [[ "$branch" == "HEAD" ]]; then
    branch="detached"
fi
branch="${branch:-unknown}"

if status="$(git status --porcelain 2>/dev/null)"; then
    if [[ -n "$status" ]]; then dirty="true"; else dirty="false"; fi
else
    dirty="unknown"
fi

commit_time="$(git show -s --format=%ct HEAD 2>/dev/null || true)"

base_commit=""
if [[ ${PR_NUMBER+x}${PR_HEAD_SHA+x}${PR_HEAD_REF+x} ]]; then
    if [[ ! "${PR_NUMBER:-}" =~ ^[1-9][0-9]*$ || ! "${PR_HEAD_SHA:-}" =~ ^[0-9a-f]{40}$ ]] ||
       ! git check-ref-format "refs/heads/${PR_HEAD_REF:-}"; then
        echo "Expected PR_NUMBER, full PR_HEAD_SHA and PR_HEAD_REF together" >&2
        exit 1
    fi

    # HEAD must be the merge ref for this event, not a stale merge or the head checkout.
    read -r _ first_parent second_parent extra <<< "$(git rev-list --parents -n 1 HEAD)"
    if [[ -z "$first_parent" || "$second_parent" != "$PR_HEAD_SHA" || -n "$extra" ]] ||
       ! git cat-file -e "$first_parent^{commit}" ||
       ! commit_time="$(git show -s --format=%ct "$PR_HEAD_SHA")"; then
        echo "Expected the PR merge ref with both parents available (checkout fetch-depth: 2)" >&2
        exit 1
    fi
    base_commit="$first_parent"
    commit="$PR_HEAD_SHA"
    short_commit="${commit:0:7}"
    branch="$PR_HEAD_REF"
fi

version="${APP_VERSION:-}"
if [[ -z "$version" ]]; then
    if [[ -n "$base_commit" ]]; then
        version="${base_version}-pr-${PR_NUMBER}-${short_commit}"
    else
        version="${base_version}-${short_commit}"
        if [[ "$dirty" == "true" ]]; then
            version+="-dirty"
        fi
    fi
fi

pairs=(
    "APP_VERSION=${version}"
    "GIT_COMMIT=${commit}"
    "GIT_BRANCH=${branch}"
    "GIT_DIRTY=${dirty}"
    "GIT_COMMIT_TIME=${commit_time}"
)
if [[ -n "$base_commit" ]]; then
    pairs+=("GIT_BASE_COMMIT=${base_commit}")
fi

if [[ "${1:-}" == "--docker-args" ]]; then
    for pair in "${pairs[@]}"; do
        printf -- '--build-arg %s ' "$pair"
    done
    echo
else
    printf '%s\n' "${pairs[@]}"
    if [[ -n "$base_commit" ]]; then
        printf 'GIT_COMMIT_SHORT=%s\n' "$short_commit"
    fi
fi
