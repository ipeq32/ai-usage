"""Entry point PyInstaller freezes: the same main() as `python -m ai_usage`."""

import sys

from ai_usage import autostart

autostart.package_dll_search()   # the Microsoft Store build: before any Qt library loads

from ai_usage.__main__ import main

if __name__ == '__main__':
    sys.exit(main())
