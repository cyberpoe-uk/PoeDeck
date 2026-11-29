#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "$(realpath -- "$0")")/.." && pwd)
source "$root/scripts/release.sh"
trap poedeck_release_cleanup EXIT
printf 'POEDECK_UPDATE_STAGE=download\n'
poedeck_prepare_release
printf 'POEDECK_UPDATE_STAGE=install\n'
poedeck_install_latest --skip-deps --non-interactive --no-integrate --no-start
