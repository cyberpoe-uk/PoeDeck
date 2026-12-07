#!/usr/bin/env bash
# Select once per run so dependency manifests and installation share one release.
poedeck_release_cleanup() {
    if [[ -n "${POEDECK_RELEASE_DIR:-}" ]]; then
        rm -rf -- "$POEDECK_RELEASE_DIR"
        POEDECK_RELEASE_DIR=''
    fi
}
poedeck_prepare_release() {
    local repository=${POEDECK_REPOSITORY:-https://github.com/cyberpoe-uk/PoeDeck.git}
    local tags selected ref actual
    if [[ -n "${POEDECK_RELEASE_DIR:-}" ]]; then
        [[ -d "$POEDECK_RELEASE_DIR/.git" ]] || return 1
        [[ "$(git -C "$POEDECK_RELEASE_DIR" rev-parse HEAD)" == "$POEDECK_RELEASE_COMMIT" ]] || return 1
        git -C "$POEDECK_RELEASE_DIR" diff --quiet HEAD -- || return 1
        return 0
    fi
    command -v git >/dev/null || { echo 'Install Git before running PoeDeck.' >&2; return 1; }
    tags=$(git ls-remote --tags --refs "$repository") || return 1
    selected=$(awk '$2 ~ /^refs\/tags\/v[0-9]+\.[0-9]+\.[0-9]+$/ { print }' <<< "$tags" | LC_ALL=C sort -k2,2V | tail -n1)
    [[ -n "$selected" ]] || { echo 'No stable PoeDeck release tag was found.' >&2; return 1; }
    read -r POEDECK_RELEASE_OBJECT ref <<< "$selected"
    POEDECK_RELEASE_TAG=${ref#refs/tags/}
    POEDECK_RELEASE_DIR=$(mktemp -d -p "${POEDECK_RELEASE_PARENT:-${TMPDIR:-/tmp}}" poedeck-release-XXXXXXXX) || return 1
    if ! git -C "$POEDECK_RELEASE_DIR" init -q ||
       ! git -C "$POEDECK_RELEASE_DIR" fetch -q --depth=1 "$repository" "$ref:$ref"; then
        poedeck_release_cleanup; return 1
    fi
    actual=$(git -C "$POEDECK_RELEASE_DIR" rev-parse "$ref") || { poedeck_release_cleanup; return 1; }
    [[ "$actual" == "$POEDECK_RELEASE_OBJECT" ]] || {
        echo 'The selected tag changed during download.' >&2; poedeck_release_cleanup; return 1;
    }
    git -C "$POEDECK_RELEASE_DIR" checkout --quiet --detach "$ref" || { poedeck_release_cleanup; return 1; }
    POEDECK_RELEASE_COMMIT=$(git -C "$POEDECK_RELEASE_DIR" rev-parse HEAD) || return 1
    [[ -r "$POEDECK_RELEASE_DIR/install.sh" ]] || { echo 'The selected release has no install.sh.' >&2; poedeck_release_cleanup; return 1; }
    bash -n "$POEDECK_RELEASE_DIR/install.sh" || { poedeck_release_cleanup; return 1; }
}
poedeck_install_latest() {
    local dry_run=false
    if [[ "${1:-}" == --dry-run ]]; then dry_run=true; shift; fi
    poedeck_prepare_release || return 1
    if [[ "$dry_run" == true ]]; then
        printf 'Verified PoeDeck %s: tag %s, commit %s. Dry run; installer not executed.\n' \
            "$POEDECK_RELEASE_TAG" "$POEDECK_RELEASE_OBJECT" "$POEDECK_RELEASE_COMMIT"
        return 0
    fi
    printf 'Installing PoeDeck %s (%s)\n' "$POEDECK_RELEASE_TAG" "$POEDECK_RELEASE_COMMIT"
    local -a origin=("POEDECK_INSTALL_TAG=$POEDECK_RELEASE_TAG"
                     "POEDECK_INSTALL_COMMIT=$POEDECK_RELEASE_COMMIT"
                     "POEDECK_INSTALL_REPOSITORY=${POEDECK_REPOSITORY:-https://github.com/cyberpoe-uk/PoeDeck.git}")
    if [[ ! -t 0 ]] && { true </dev/tty; } 2>/dev/null; then
        env "${origin[@]}" bash "$POEDECK_RELEASE_DIR/install.sh" "$@" </dev/tty
    else
        env "${origin[@]}" bash "$POEDECK_RELEASE_DIR/install.sh" "$@"
    fi
}
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    set -euo pipefail
    trap poedeck_release_cleanup EXIT
    poedeck_install_latest "$@"
fi
