#!/usr/bin/env bash
# Check prospective tags, or verify those tags and the jar at a pushed digest.
set -euo pipefail

fail() {
    echo "$*" >&2
    exit 1
}

mode="${1:-}"
case "$mode" in
    --preflight) shift ;;
    --pushed)
        digest="${2:-}"
        [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || fail "Expected the pushed image's sha256 digest"
        shift 2
        ;;
    *) fail "Usage: $0 --preflight IMAGE:TAG... | --pushed DIGEST IMAGE:TAG..." ;;
esac
(( $# > 0 )) || fail "Expected at least one image tag"

repository=""
tags=()
for ref in "$@"; do
    tag="${ref##*:}"
    image="${ref%:*}"
    [[ "$image" != "$ref" && "$image" != *'@'* && -n "$image" &&
       "$tag" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]] || fail "Expected an explicit image tag: $ref"
    [[ "$tag" != latest ]] || fail "Refusing forbidden tag latest on $image"
    repository="${repository:-$image}"
    [[ "$image" == "$repository" ]] || fail "Expected all tags to refer to the same image repository"
    tags+=("$tag")
done

[[ "$mode" == --pushed ]] || exit 0

for ref in "$@"; do
    # Buildx's raw output is the original manifest bytes, without a trailing newline.
    hash="$(docker buildx imagetools inspect --raw "$ref" | sha256sum)"
    [[ "sha256:${hash%% *}" == "$digest" ]] || fail "$ref does not resolve to the pushed digest $digest"
done

scratch="$(mktemp -d)"
container=""
# shellcheck disable=SC2317
cleanup() {
    rm -r -- "$scratch"
    if [[ -n "$container" ]]; then docker rm "$container" >/dev/null; fi
}
trap cleanup EXIT
container="$(docker create --pull always "$repository@$digest")"
docker cp "$container:/app/app.jar" "$scratch/app.jar"
properties="$(unzip -p "$scratch/app.jar" META-INF/build-info.properties)"
version="$(printf '%s\n' "$properties" | sed -n 's/^build\.version=//p')"
[[ -n "$version" ]] || fail "Pushed image jar has no build.version"
for tag in "${tags[@]}"; do
    if [[ "$tag" == "$version" ]]; then
        printf 'Verified %s: the pushed jar version %s is an image tag.\n' "$digest" "$version"
        exit 0
    fi
done
fail "Jar build.version '$version' is not among the pushed tags: ${tags[*]}"
