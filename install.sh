#!/bin/bash
# Forwardist installer.
#   curl -fsSL https://raw.githubusercontent.com/geffen-studio/forwardist/main/install.sh | bash
# Downloads the release, checks it against the SHA-256 below, copies Forwardist into
# Applications and opens it. Nothing else on your Mac is changed.
set -euo pipefail

REPO="geffen-studio/forwardist"
VERSION="1.0.1"
SHA256="cc3583befaf43704a4996e9af0828266a8be4b623515428d4b5efc7839c4652a"   # set by the release workflow for each version

say() { printf '%s\n' "$*"; }
fail() { printf 'Forwardist: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || fail "this installer is for macOS."
major="$(sw_vers -productVersion | cut -d. -f1)"
[ "$major" -ge 13 ] || fail "needs macOS 13 (Ventura) or newer."
case "$SHA256" in *[!0-9a-f]*|"") fail "this copy of the installer has no checksum. Use the one from the latest release." ;; esac

tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
zip="$tmp/Forwardist.zip"
say "Downloading Forwardist $VERSION…"
curl -fsSL "https://github.com/$REPO/releases/download/v$VERSION/Forwardist-$VERSION.zip" -o "$zip"
echo "$SHA256  $zip" | shasum -a 256 -c - >/dev/null || fail "the download didn't match its checksum, so nothing was installed."

/usr/bin/ditto -x -k "$zip" "$tmp/x"
dest="/Applications"; [ -w "$dest" ] || { dest="$HOME/Applications"; mkdir -p "$dest"; }
if [ -d "$dest/Forwardist.app" ]; then say "Updating the copy in $dest…"; rm -rf "$dest/Forwardist.app"; fi
/usr/bin/ditto "$tmp/x/Forwardist.app" "$dest/Forwardist.app"
say "Installed in $dest. Opening it…"
open "$dest/Forwardist.app"
