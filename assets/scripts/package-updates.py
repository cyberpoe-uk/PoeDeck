#!/usr/bin/env python3
"""List pending Arch repository and AUR package updates without installing them."""
import argparse
import subprocess
import sys

from packages import AUR, CACHE, NAME, atomic_json, compare, fetch, json_cache, metadata_records, run


def aur_versions():
    path = CACHE / 'aur-versions.json'
    saved = json_cache(path, 300)
    if isinstance(saved, dict) and saved and all(isinstance(version, str) for version in saved.values()):
        return saved

    # Compare locally against the public index so no installed package names
    # are sent to the AUR during a dashboard refresh.
    versions = {
        item['Name']: item['Version']
        for item in metadata_records(fetch(AUR + '/packages-meta-v1.json.gz'))
        if isinstance(item.get('Name'), str) and NAME.fullmatch(item['Name'])
        and isinstance(item.get('Version'), str) and item['Version']
    }
    if not versions:
        raise RuntimeError('AUR version index is empty')
    atomic_json(path, versions)
    return versions


def pending_updates():
    updates = {}
    for line in run(['checkupdates'], timeout=60, codes=(0, 2)).splitlines():
        fields = line.split()
        if len(fields) == 4 and NAME.fullmatch(fields[0]) and fields[2] == '->':
            updates[fields[0]] = line

    # pacman -Qm exits 1 when no foreign packages are installed. Packages
    # without an AUR entry can be local builds and have no AUR update to count.
    foreign = {}
    for line in run(['pacman', '-Qm'], codes=(0, 1)).splitlines():
        fields = line.split()
        if len(fields) == 2 and NAME.fullmatch(fields[0]) and fields[0] not in updates:
            foreign[fields[0]] = fields[1]

    if foreign:
        versions = aur_versions()
        for name, installed in sorted(foreign.items()):
            version = versions.get(name)
            if version and compare(version, installed) > 0:
                updates[name] = f'{name} {installed} -> {version} (AUR)'
    return list(updates.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--count', action='store_true')
    args = parser.parse_args()
    try:
        updates = pending_updates()
    except (EOFError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        print('Could not check repository and AUR updates.', file=sys.stderr)
        return 1
    if args.count:
        print(len(updates))
    else:
        print('\n'.join(updates) or 'No repository or AUR updates available.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
