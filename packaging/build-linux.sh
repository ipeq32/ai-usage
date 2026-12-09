#!/bin/sh
# Turns dist/ai-usage (PyInstaller) into an AppImage, a .deb and an .rpm in dist/.
# Needs appimagetool and nfpm on PATH (the workflow downloads both).
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n "s/^__version__ = '\(.*\)'/\1/p" ai_usage/__init__.py)
[ -x dist/ai-usage/ai-usage ] || { echo "dist/ai-usage is missing: run PyInstaller first" >&2; exit 1; }

# AppImage: the folder under usr/lib, started by AppRun
appdir=build/AppDir
rm -rf "$appdir"
mkdir -p "$appdir/usr/lib"
cp -a dist/ai-usage "$appdir/usr/lib/ai-usage"
cp packaging/linux/AppRun "$appdir/AppRun"
sed 's|@EXEC@|ai-usage|' packaging/linux/io.aiusage.Tray.desktop > "$appdir/io.aiusage.Tray.desktop"
cp ai_usage/icon.svg "$appdir/io.aiusage.Tray.svg"
ln -sf io.aiusage.Tray.svg "$appdir/.DirIcon"
# APPIMAGE_RUNTIME: a pinned runtime file; without it appimagetool downloads its latest one
ARCH=x86_64 appimagetool --no-appstream ${APPIMAGE_RUNTIME:+--runtime-file "$APPIMAGE_RUNTIME"} "$appdir" "dist/AI-Usage-$version-linux-x86_64.AppImage"

# .deb and .rpm: the folder in /opt/ai-usage, a menu entry and an icon
mkdir -p build/linux
sed 's|@EXEC@|/opt/ai-usage/ai-usage|' packaging/linux/io.aiusage.Tray.desktop > build/linux/io.aiusage.Tray.desktop
VERSION=$version nfpm package -f packaging/nfpm.yaml -p deb -t "dist/AI-Usage-$version-linux-amd64.deb"
VERSION=$version nfpm package -f packaging/nfpm.yaml -p rpm -t "dist/AI-Usage-$version-linux-x86_64.rpm"
ls -la dist/*.AppImage dist/*.deb dist/*.rpm
