#!/bin/bash
# Opens the disk image the way a person does, "drags" the app out, and checks it still works.
# Usage: scripts/test_dmg.sh path/to/Forwardist.dmg
set -euo pipefail
dmg="$1"; work="$(mktemp -d)"; mnt="${work}/mnt"; mkdir -p "${mnt}" "${work}/Applications"
cleanup() { hdiutil detach "${mnt}" -quiet 2>/dev/null || true; rm -rf "${work}"; }
trap cleanup EXIT
hdiutil verify -quiet "${dmg}"
hdiutil attach "${dmg}" -nobrowse -readonly -mountpoint "${mnt}" -quiet
[ -d "${mnt}/Forwardist.app" ] || { echo "the app is not in the disk image"; ls -la "${mnt}"; exit 1; }
[ -L "${mnt}/Applications" ] || { echo "the Applications shortcut is missing"; exit 1; }
[ -f "${mnt}/Read me first.txt" ] || { echo "the read-me is missing"; exit 1; }
codesign --verify --deep --strict "${mnt}/Forwardist.app"
ditto "${mnt}/Forwardist.app" "${work}/Applications/Forwardist.app"      # what dragging to Applications does
hdiutil detach "${mnt}" -quiet
codesign --verify --deep --strict "${work}/Applications/Forwardist.app"
"$(dirname "$0")/smoke.sh" "${work}/Applications/Forwardist.app"
echo "disk image OK"
