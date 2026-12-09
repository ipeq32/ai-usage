"""Compares a packaged build's --smoke report with the source run's on the same machine.
  python packaging/check_smoke.py source.json packaged.json [program-menus-should-start]
Fails unless every check passed, it is a frozen build, the same sources were packaged, and
(optionally) menus and login items would start the given program."""

import json
import os
import sys


def main(source, packaged, program=None):
    src = json.load(open(source, encoding='utf-8'))
    pkg = json.load(open(packaged, encoding='utf-8'))
    print(json.dumps(pkg, indent=1, ensure_ascii=False))
    problems = []
    if src.get('smoke') != 'ok':
        problems.append(f'the source run itself failed: {src.get("checks")}')
    if pkg.get('smoke') != 'ok':
        problems.append(f'checks {pkg.get("checks")}, QML: {pkg.get("qml_messages")}')
    if not pkg.get('frozen'):
        problems.append('not a packaged build')
    if pkg.get('counts') != src.get('counts'):
        problems.append(f'sources {pkg.get("counts")} differ from the source run {src.get("counts")}')
    if pkg.get('version') != src.get('version'):
        problems.append(f'version {pkg.get("version")} differs from {src.get("version")}')
    if program:
        norm = lambda p: os.path.normcase(os.path.normpath(p))  # noqa: E731
        if norm(pkg['launch'][0]) != norm(program):
            problems.append(f'menus would start {pkg["launch"][0]}, not {program}')
    if problems:
        print('FAIL\n  ' + '\n  '.join(problems))
        return 1
    print('smoke ok')
    return 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
