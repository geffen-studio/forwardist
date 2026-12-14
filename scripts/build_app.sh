#!/bin/bash
# Builds Forwardist.app into build/. With build/python present (scripts/bundle_python.sh),
# the app carries its own Python. On a Mac it is also signed ad hoc, which Apple silicon requires.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="${1:-$(cat VERSION)}"; BUILD="${2:-1}"
APP=build/Forwardist.app
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
sed "s/__VERSION__/$VERSION/; s/__BUILD__/$BUILD/" packaging/Info.plist > "$APP/Contents/Info.plist"
install -m 755 packaging/launcher.sh "$APP/Contents/MacOS/Forwardist"
cp packaging/AppIcon.icns packaging/reader-icon.png "$APP/Contents/Resources/"
cp -R app/gui.py app/gui.html app/fonts app/engine "$APP/Contents/Resources/"
mkdir -p "$APP/Contents/Resources/licenses" && cp -R packaging/licenses/. "$APP/Contents/Resources/licenses/" && cp LICENSE THIRD-PARTY-NOTICES.md "$APP/Contents/Resources/licenses/"
if [ -d build/python ]; then mkdir -p "$APP/Contents/Resources/python"; cp -R build/python/arm64 build/python/x86_64 "$APP/Contents/Resources/python/"; fi
find "$APP" -name __pycache__ -prune -exec rm -rf {} +
if command -v codesign >/dev/null 2>&1; then codesign --force --deep --sign - "$APP"; codesign --verify --deep --strict "$APP"; fi
echo "built $APP ($VERSION)"
