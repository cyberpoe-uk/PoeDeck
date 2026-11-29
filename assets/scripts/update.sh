#!/usr/bin/env bash
set -Eeuo pipefail

repo=https://github.com/cyberpoe-uk/PoeDeploy.git
command -v git >/dev/null 2>&1 || {
    printf 'PoeDash update requires Git. Install it and try again.\n' >&2
    exit 1
}
ref=main
root=${1:-}
if [[ -n "$root" && -r "$root/update-ref" && "$(< "$root/update-ref")" == feature/debian-support ]]; then
    if [[ -r "$root/update-checkout" ]]; then
        checkout=$(< "$root/update-checkout")
        if [[ "$checkout" == /* && -e "$checkout/.git" && -r "$checkout/poedeploy.sh" ]] &&
           [[ "$(git -C "$checkout" branch --show-current)" == feature/debian-support ]]; then
            printf 'Updating PoeDash from the local development checkout: %s\n' "$checkout"
            printf 'POEDASH_UPDATE_STAGE=install\n'
            exec bash "$checkout/poedeploy.sh" --install-dashboard poedash
        fi
        printf 'PoeDash development checkout is unavailable or is on the wrong branch: %s\n' "$checkout" >&2
        exit 1
    fi
fi
temporary=$(mktemp -d -t poedash-update-XXXXXX)
trap 'rm -rf -- "$temporary"' EXIT
printf 'Downloading PoeDeploy %s for poedash...\n' "$ref"
printf 'POEDASH_UPDATE_STAGE=download\n'
git clone --depth=1 --single-branch --branch "$ref" "$repo" "$temporary/PoeDeploy"
printf 'POEDASH_UPDATE_STAGE=install\n'
bash "$temporary/PoeDeploy/poedeploy.sh" --install-dashboard poedash
