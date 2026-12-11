"""Writes update.json for a release: its version and, for each package in the folder, the file
name, size and SHA-256. The app reads it to find and verify the file for its kind of install
(ai_usage/update.py). Only files that are really there are listed.

    python packaging/update_json.py FOLDER VERSION
"""

import hashlib
import json
import sys
from pathlib import Path

KINDS = (('-win-x64.exe', 'windows'), ('-mac-arm64.dmg', 'mac-arm64'), ('-mac-x64.dmg', 'mac-x64'),
         ('-linux-x86_64.AppImage', 'appimage'), ('-linux-amd64.deb', 'deb'), ('-linux-x86_64.rpm', 'rpm'),
         ('-source.tar.gz', 'source'))


def main(folder, version):
    files = {}
    for path in sorted(Path(folder).iterdir()):
        for suffix, key in KINDS:
            if path.name.startswith('AI-Usage-') and path.name.endswith(suffix) and f'-{version}-' in path.name:
                digest = hashlib.sha256()
                with open(path, 'rb') as handle:
                    for chunk in iter(lambda: handle.read(1 << 20), b''):
                        digest.update(chunk)
                files[key] = {'name': path.name, 'size': path.stat().st_size, 'sha256': digest.hexdigest()}
    if not files:
        sys.exit(f'no packages for {version} in {folder}')
    out = Path(folder) / 'update.json'
    out.write_text(json.dumps({'version': version, 'files': files}, indent=1) + '\n', encoding='utf-8')
    print(out.read_text(encoding='utf-8'))


if __name__ == '__main__':
    main(*sys.argv[1:3])
