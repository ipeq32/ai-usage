# PyInstaller recipe for the packages. From the repository root, after `python packaging/icons.py`:
#   pyinstaller --noconfirm packaging/ai-usage.spec
# Result: dist/ai-usage/ (one folder). Windows gets a console twin (ai-usage-cli.exe) for the
# command line; macOS gets dist/AI Usage.app.
import os
import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
VERSION = re.search(r"__version__ = '([^']+)'", (ROOT / 'ai_usage/__init__.py').read_text()).group(1)
ICONS = ROOT / 'build/icons'
WIN, MAC = sys.platform == 'win32', sys.platform == 'darwin'

# macOS: the Developer ID that paketler.yml takes from the repository's secrets, if there is one.
# PyInstaller then signs every binary and the app with it, with the hardened runtime and a secure
# timestamp, as Apple's notarization requires. Without it everything gets an ad-hoc signature.
SIGN = (os.environ.get('MAC_SIGN_IDENTITY') or None) if MAC else None
ENTITLEMENTS = str(ROOT / 'packaging/entitlements.plist') if SIGN else None

# The controls are always drawn in the Basic style (QQuickStyle.setStyle('Basic')), so the other
# styles Qt ships are left out.
UNUSED_STYLES = ('Material', 'Universal', 'Imagine', 'Fusion', 'FluentWinUI3', 'iOS', 'macOS', 'Windows')


def unused(dest):
    dest = dest.replace('\\', '/')
    return any(f'/qml/QtQuick/Controls/{style}/' in dest or dest.endswith(f'/qml/QtQuick/Controls/{style}')
               for style in UNUSED_STYLES)


MODULES = sorted('.'.join(path.relative_to(ROOT).with_suffix('').parts).removesuffix('.__init__')
                 for path in (ROOT / 'ai_usage').rglob('*.py'))
assert {'ai_usage.logs.gemini', 'ai_usage.quota.cursor', 'ai_usage.routers.litellm'} <= set(MODULES), MODULES

a = Analysis(
    [str(ROOT / 'packaging/launch.py')],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / 'ai_usage/qml'), 'ai_usage/qml'),
           (str(ROOT / 'ai_usage/icon.svg'), 'ai_usage'),
           (str(ROOT / 'LICENSE.md'), '.')],
    # logs, quota and routers find their sources with pkgutil at run time, so nothing imports
    # them by name: list every module of the package from its files
    hiddenimports=MODULES,
    excludes=['tkinter'],
)
a.datas = [entry for entry in a.datas if not unused(entry[0])]
a.binaries = [entry for entry in a.binaries if not unused(entry[0])]
pyz = PYZ(a.pure)

icon = None
if WIN:
    icon = str(ICONS / 'ai-usage.ico')
elif MAC:
    icon = str(ICONS / 'ai-usage.icns')

programs = [EXE(pyz, a.scripts, [], exclude_binaries=True, name='ai-usage', console=False,
                icon=icon, upx=False, codesign_identity=SIGN, entitlements_file=ENTITLEMENTS)]
if WIN:
    programs.append(EXE(pyz, a.scripts, [], exclude_binaries=True, name='ai-usage-cli', console=True,
                        icon=icon, upx=False))
folder = COLLECT(*programs, a.binaries, a.datas, name='ai-usage', upx=False)

if MAC:
    app = BUNDLE(
        folder,
        name='AI Usage.app',
        icon=icon,
        bundle_identifier='io.aiusage.Tray',
        version=VERSION,
        info_plist={
            'CFBundleName': 'AI Usage',
            'CFBundleDisplayName': 'AI Usage',
            'CFBundleShortVersionString': VERSION,
            'CFBundleVersion': VERSION,
            'LSMinimumSystemVersion': '14.0',    # PySide6 6.12's own minimum
            'LSUIElement': True,                 # a menu bar app: no Dock icon
            'NSHighResolutionCapable': True,
        },
    )
