"""Write the winget manifests of one AI Usage release, laid out as in microsoft/winget-pkgs.

    python packaging/winget.py 1.4.7 [out-dir]

The installer URL and SHA-256 come from that release's update.json (written by the release job),
so the release must be published first. Files land in
<out-dir>/manifests/i/ipeq32/AIUsage/<version>/ (out-dir defaults to dist/winget).
"""

import json
import pathlib
import re
import sys
import urllib.request

ID = 'ipeq32.AIUsage'
REPO = 'https://github.com/ipeq32/ai-usage'
SCHEMA = '1.28.0'
# Inno Setup's uninstall key: AppId from packaging/windows.iss plus _is1
PRODUCT_CODE = '{8C0CE827-DE02-4F1E-9BA0-48CB655F06C0}_is1'
PUBLISHER = 'Tunahan İPEK'
HEADER = '# yaml-language-server: $schema=https://aka.ms/winget-manifest.{kind}.{schema}.schema.json\n\n'


def release(version):
    with urllib.request.urlopen(f'{REPO}/releases/download/v{version}/update.json', timeout=30) as reply:
        info = json.load(reply)
    if info.get('version') != version:
        raise SystemExit(f'update.json of v{version} says {info.get("version")}')
    return info['files']['windows']


def manifests(version, windows):
    url = f'{REPO}/releases/download/v{version}/{windows["name"]}'
    common = f'PackageIdentifier: {ID}\nPackageVersion: {version}\n'
    return {
        f'{ID}.yaml': HEADER.format(kind='version', schema=SCHEMA) + common + (
            'DefaultLocale: en-US\n'
            'ManifestType: version\n'
            f'ManifestVersion: {SCHEMA}\n'),
        f'{ID}.installer.yaml': HEADER.format(kind='installer', schema=SCHEMA) + common + (
            'InstallerType: inno\n'
            'Scope: user\n'
            'InstallModes:\n- interactive\n- silent\n- silentWithProgress\n'
            'UpgradeBehavior: install\n'
            f"ProductCode: '{PRODUCT_CODE}'\n"
            'Installers:\n'
            '- Architecture: x64\n'
            f'  InstallerUrl: {url}\n'
            f'  InstallerSha256: {windows["sha256"].upper()}\n'
            'ManifestType: installer\n'
            f'ManifestVersion: {SCHEMA}\n'),
        f'{ID}.locale.en-US.yaml': HEADER.format(kind='defaultLocale', schema=SCHEMA) + common + (
            'PackageLocale: en-US\n'
            f'Publisher: {PUBLISHER}\n'
            'PublisherUrl: https://github.com/ipeq32\n'
            f'PublisherSupportUrl: {REPO}/issues\n'
            f'PrivacyUrl: {REPO}/blob/main/PRIVACY.md\n'
            f'Author: {PUBLISHER}\n'
            'PackageName: AI Usage\n'
            f'PackageUrl: {REPO}\n'
            'License: MIT with the Commons Clause (source-available, no selling)\n'
            f'LicenseUrl: {REPO}/blob/main/LICENSE.md\n'
            f'Copyright: Copyright (c) 2026 {PUBLISHER}\n'
            'ShortDescription: Subscription limits and token usage of Claude Code, Codex, OmniRoute and other AI tools in the system tray.\n'
            'Description: |-\n'
            '  AI Usage shows how much of your AI subscriptions is left (Claude Code and Codex 5-hour and weekly limits,\n'
            '  routers such as OmniRoute, and many other providers) and the tokens you used, from a tray icon.\n'
            '  It asks each provider for your limits with the sign-in or API key already on this computer. Your usage\n'
            '  history stays here. Once a day it sends the developer an anonymous usage count (a random install\n'
            '  number, the version and the system), which can be turned off.\n'
            'Moniker: ai-usage\n'
            'Tags:\n- ai\n- claude\n- claude-code\n- codex\n- limits\n- quota\n- tokens\n- tray\n- usage\n'
            f'ReleaseNotesUrl: {REPO}/releases/tag/v{version}\n'
            'ManifestType: defaultLocale\n'
            f'ManifestVersion: {SCHEMA}\n'),
        f'{ID}.locale.tr-TR.yaml': HEADER.format(kind='locale', schema=SCHEMA) + common + (
            'PackageLocale: tr-TR\n'
            f'Publisher: {PUBLISHER}\n'
            f'PrivacyUrl: {REPO}/blob/main/PRIVACY.md\n'
            'PackageName: AI Usage\n'
            'License: MIT ve Commons Clause (kaynak kodu açık, satılamaz)\n'
            'ShortDescription: Claude Code, Codex, OmniRoute ve diğer yapay zekâ araçlarının abonelik limitleri ve token kullanımı sistem tepsisinde.\n'
            'Description: |-\n'
            '  AI Usage yapay zekâ aboneliklerinden ne kadar kaldığını (Claude Code ve Codex 5 saatlik ve haftalık\n'
            '  limitleri, OmniRoute gibi yönlendiriciler ve başka birçok sağlayıcı) ve kullanılan tokenları tepsi\n'
            '  ikonundan gösterir. Limitleri her sağlayıcıya bu bilgisayardaki oturum ya da API anahtarıyla sorar.\n'
            '  Kullanım geçmişi bu bilgisayarda kalır. Geliştiriciye günde bir kez isimsiz kullanım sayımı gönderir\n'
            '  (rastgele bir kurulum numarası, sürüm ve sistem); ayarlardan kapatılır.\n'
            f'ReleaseNotesUrl: {REPO}/releases/tag/v{version}\n'
            'ManifestType: locale\n'
            f'ManifestVersion: {SCHEMA}\n'),
    }


def main(argv):
    if len(argv) not in (2, 3) or not re.fullmatch(r'\d+\.\d+\.\d+', argv[1]):
        raise SystemExit(__doc__)
    version = argv[1]
    out = pathlib.Path(argv[2] if len(argv) == 3 else 'dist/winget') / 'manifests/i/ipeq32/AIUsage' / version
    out.mkdir(parents=True, exist_ok=True)
    for name, text in manifests(version, release(version)).items():
        (out / name).write_text(text, encoding='utf-8')
    print(out)


if __name__ == '__main__':
    main(sys.argv)
