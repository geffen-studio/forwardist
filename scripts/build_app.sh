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
cp packaging/AppIcon.icns "$APP/Contents/Resources/"
cp -R app/gui.py app/gui.html app/fonts app/engine "$APP/Contents/Resources/"
mkdir -p "$APP/Contents/Resources/licenses" && cp -R packaging/licenses/. "$APP/Contents/Resources/licenses/" && cp LICENSE THIRD-PARTY-NOTICES.md "$APP/Contents/Resources/licenses/"
if [ -d build/python ]; then mkdir -p "$APP/Contents/Resources/python"; cp -R build/python/arm64 build/python/x86_64 "$APP/Contents/Resources/python/"; fi
# The open-source reader goes inside the app (pinned version, checksums checked), so setup downloads nothing
python3 scripts/fetch_reader.py "$APP/Contents/Resources"
# Release builds get the Google sign-in secret from the repository's Actions secrets (never in the source).
if [ -n "${GOOGLE_CLIENT_SECRET:-}" ]; then
  python3 - "$APP/Contents/Resources/engine/relay.py" <<'PYEOF'
import os, re, sys
p = sys.argv[1]; s = open(p).read(); v = os.environ["GOOGLE_CLIENT_SECRET"].strip()
assert re.fullmatch(r"[A-Za-z0-9_-]{20,80}", v), "unexpected secret format"
s2 = s.replace('GOOGLE_CLIENT_SECRET = ""', 'GOOGLE_CLIENT_SECRET = "%s"' % v, 1)
assert s2 != s, "secret placeholder not found"
open(p, "w").write(s2)
PYEOF
  echo "Google sign-in: enabled"
else
  echo "Google sign-in: not set up in this build (no GOOGLE_CLIENT_SECRET)"
fi
# Forwardist's own window (needs the Swift compiler, which every macOS runner has)
if command -v swiftc >/dev/null 2>&1; then
  mkdir -p build/window
  for a in arm64 x86_64; do swiftc -O -target "$a-apple-macos13" packaging/window/main.swift -o "build/window/$a"; done
  lipo -create build/window/arm64 build/window/x86_64 -output "$APP/Contents/MacOS/ForwardistWindow"
fi
cp packaging/reader-icon.png "$APP/Contents/Resources/reader-icon.png"
find "$APP" -name __pycache__ -prune -exec rm -rf {} +
if command -v codesign >/dev/null 2>&1; then codesign --force --deep --sign - "$APP"; codesign --verify --deep --strict "$APP"; fi
echo "built $APP ($VERSION)"
