"""Lays out the Microsoft Store package (MSIX) of AI Usage and, on Windows, packs it.
From the repository root, after PyInstaller (dist/ai-usage):
  python packaging/msix.py --name NAME --publisher "CN=..." --publisher-name "..." [--pack OUT.msix]

NAME, the publisher (CN=...) and its display name come from Partner Center (the app's Product
identity page): the Store accepts a package only with exactly those. The Store signs the package
itself; a package for testing is signed with a throwaway certificate whose subject is the same
publisher (paketler.yml does that).

What the package holds, beside the PyInstaller folder:
  * AppxManifest.xml: one full-trust desktop application (ai-usage.exe), a StartupTask for start at
    sign-in, and the execution alias `ai-usage` for the console twin (ai-usage-cli.exe).
  * ai-usage-tray.exe: a copy of ai-usage.exe that the StartupTask starts. A StartupTask cannot
    pass --tray; the program sees its own name instead (autostart.tray_program).
  * Assets/: the tile and taskbar icons drawn from ai_usage/icon.svg, and resources.pri, which
    tells Windows which size to use where (MakePri.exe).
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from icons import draw
from PySide6.QtGui import QGuiApplication
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / 'dist/ai-usage'
OUT = ROOT / 'build/msix'
TRAY = 'ai-usage-tray.exe'   # autostart.TRAY_PROGRAM
DESCRIPTION = 'AI subscription limits and token usage in the tray.'

# Windows' own sizes for each icon: scale-N is N% of the base size; targetsize-N with
# altform-unplated is the taskbar, Start list and Explorer icon, drawn without a coloured plate.
SQUARE = {'Square44x44Logo': 44, 'Square150x150Logo': 150, 'StoreLogo': 50}
SCALES = (100, 125, 150, 200, 400)
TARGETS = (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 256)

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:uap3="http://schemas.microsoft.com/appx/manifest/uap/windows10/3"
         xmlns:desktop="http://schemas.microsoft.com/appx/manifest/desktop/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap uap3 desktop rescap">
  <Identity Name={name} Publisher={publisher} Version="{version}" ProcessorArchitecture="x64"/>
  <Properties>
    <DisplayName>{display}</DisplayName>
    <PublisherDisplayName>{publisher_name}</PublisherDisplayName>
    <Logo>Assets\\StoreLogo.png</Logo>
    <Description>{description}</Description>
  </Properties>
  <Dependencies>
    <!-- Qt 6's own minimum: Windows 10 1809 -->
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.17763.0" MaxVersionTested="10.0.26100.0"/>
  </Dependencies>
  <Resources>
    <Resource Language="en-US"/>
    <Resource Language="tr-TR"/>
  </Resources>
  <Applications>
    <Application Id="AIUsage" Executable="ai-usage.exe" EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements DisplayName={display_attr} Description="{description}" BackgroundColor="transparent"
                          Square150x150Logo="Assets\\Square150x150Logo.png" Square44x44Logo="Assets\\Square44x44Logo.png">
        <uap:DefaultTile ShortName={display_attr}/>
      </uap:VisualElements>
      <Extensions>
        <desktop:Extension Category="windows.startupTask" Executable="{tray}" EntryPoint="Windows.FullTrustApplication">
          <desktop:StartupTask TaskId="AIUsageTray" Enabled="true" DisplayName={display_attr}/>
        </desktop:Extension>
        <uap3:Extension Category="windows.appExecutionAlias" Executable="ai-usage-cli.exe" EntryPoint="Windows.FullTrustApplication">
          <uap3:AppExecutionAlias>
            <desktop:ExecutionAlias Alias="ai-usage.exe"/>
          </uap3:AppExecutionAlias>
        </uap3:Extension>
      </Extensions>
    </Application>
  </Applications>
  <Capabilities>
    <rescap:Capability Name="runFullTrust"/>
  </Capabilities>
</Package>
"""


def msix_version(version):
    """1.4.10 -> 1.4.10.0: four numbers, and the Store wants the last one to be 0."""
    parts = [int(part) for part in re.findall(r'\d+', version)[:3]]
    if len(parts) != 3:
        raise ValueError(f'not a version: {version}')
    return '.'.join(map(str, parts + [0]))


def manifest(name, publisher, publisher_name, version, display='AI Usage'):
    if not re.fullmatch(r'[A-Za-z0-9.-]{3,50}', name):
        raise ValueError(f'package name: {name!r}')
    if not publisher.startswith('CN='):
        raise ValueError(f'publisher must start with CN=: {publisher!r}')
    # the Store wants the name reserved in Partner Center here ("AI Usage" itself was taken)
    return MANIFEST.format(name=quoteattr(name), publisher=quoteattr(publisher), publisher_name=escape(publisher_name),
                           version=msix_version(version), description=DESCRIPTION, tray=TRAY,
                           display=escape(display), display_attr=quoteattr(display))


def assets(folder):
    """Draws every icon file the manifest names, at each size Windows asks for."""
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841 (Qt needs it for painting)
    renderer = QSvgRenderer(str(ROOT / 'ai_usage/icon.svg'))
    if not renderer.isValid():
        sys.exit('icon.svg could not be read')
    folder.mkdir(parents=True, exist_ok=True)
    for name, base in SQUARE.items():
        for scale in SCALES:
            # tiles and the Store logo keep a margin, as Windows' own icons do
            margin = 0.0 if name == 'Square44x44Logo' else 0.16
            draw(renderer, round(base * scale / 100), margin).save(str(folder / f'{name}.scale-{scale}.png'))
    for size in TARGETS:
        image = draw(renderer, size)
        image.save(str(folder / f'Square44x44Logo.targetsize-{size}.png'))
        image.save(str(folder / f'Square44x44Logo.targetsize-{size}_altform-unplated.png'))
        image.save(str(folder / f'Square44x44Logo.targetsize-{size}_altform-lightunplated.png'))
    return sorted(path.name for path in folder.iterdir())


def layout(name, publisher, publisher_name, version, dist=DIST, out=OUT, display='AI Usage'):
    if not (dist / 'ai-usage.exe').is_file() or not (dist / 'ai-usage-cli.exe').is_file():
        sys.exit(f'no PyInstaller build in {dist}')
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(dist, out)
    shutil.copy2(out / 'ai-usage.exe', out / TRAY)
    (out / 'AppxManifest.xml').write_text(manifest(name, publisher, publisher_name, version, display), encoding='utf-8')
    return assets(out / 'Assets')


def sdk_tool(name):
    """MakeAppx.exe / MakePri.exe from the newest Windows SDK on this machine."""
    found = shutil.which(name)
    if found:
        return found
    base = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Windows Kits/10/bin'
    tools = sorted(base.glob(f'10.*/x64/{name}'), key=lambda path: [int(n) for n in path.parent.parent.name.split('.')])
    if not tools:
        sys.exit(f'{name} not found: the Windows SDK is needed')
    return str(tools[-1])


def pack(out, target):
    makepri, makeappx = sdk_tool('makepri.exe'), sdk_tool('makeappx.exe')
    config = out.parent / 'priconfig.xml'
    subprocess.run([makepri, 'createconfig', '/cf', str(config), '/dq', 'en-US_tr-TR', '/pv', '10.0.0', '/o'], check=True)
    subprocess.run([makepri, 'new', '/pr', str(out), '/cf', str(config), '/mn', str(out / 'AppxManifest.xml'),
                    '/of', str(out / 'resources.pri'), '/o'], check=True)
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([makeappx, 'pack', '/d', str(out), '/p', str(target), '/o'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--name', required=True, help='Package/Identity/Name from Partner Center')
    parser.add_argument('--publisher', required=True, help='Package/Identity/Publisher (CN=...)')
    parser.add_argument('--publisher-name', required=True, help='Package/Properties/PublisherDisplayName')
    parser.add_argument('--display-name', default='AI Usage', help='the name reserved in Partner Center')
    parser.add_argument('--version', help='app version (default: ai_usage/__init__.py)')
    parser.add_argument('--pack', metavar='OUT.msix', help='pack it (Windows, with the Windows SDK)')
    args = parser.parse_args()
    version = args.version or re.search(r"__version__ = '([^']+)'", (ROOT / 'ai_usage/__init__.py').read_text()).group(1)
    files = layout(args.name, args.publisher, args.publisher_name, version, display=args.display_name)
    print(f'{OUT}: {msix_version(version)}, {len(files)} icon files')
    if args.pack:
        pack(OUT, args.pack)
        print('packed:', args.pack)


if __name__ == '__main__':
    main()
