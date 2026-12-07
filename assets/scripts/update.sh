#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "$(realpath -- "$0")")/.." && pwd)
source "$root/scripts/release.sh"
case "$1" in
    prepare)
        POEDECK_RELEASE_PARENT=$2
        trap poedeck_release_cleanup EXIT
        poedeck_prepare_release
        printf '%s\n' "$POEDECK_RELEASE_DIR" "$POEDECK_RELEASE_TAG" "$POEDECK_RELEASE_COMMIT" >"$2/release"
        trap - EXIT
        ;;
    install)
        mapfile -t release <"$2/release"
        POEDECK_RELEASE_DIR=${release[0]}
        POEDECK_RELEASE_TAG=${release[1]}
        POEDECK_RELEASE_COMMIT=${release[2]}
        trap poedeck_release_cleanup EXIT
        [[ -d "$3" && "$3" != "$root" ]]
        poedeck_install_latest --skip-deps --non-interactive --no-integrate --no-start --update-stage "$3" --update-target "$root"
        ;;
    *)
        echo 'A verified release and a separate staging directory are required.' >&2
        exit 1
        ;;
esac
