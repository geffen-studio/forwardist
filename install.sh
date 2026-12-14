#!/bin/bash
# Forwardist installer.
#   curl -fsSL https://raw.githubusercontent.com/geffen-studio/forwardist/main/install.sh | bash
# Downloads the release, checks it against the SHA-256 below, copies Forwardist into
# Applications and opens it. Nothing else on your Mac is changed.
#
# Written for the bash 3.2 that ships with macOS: ASCII only, every variable in braces.
set -euo pipefail

REPO="geffen-studio/forwardist"
VERSION="1.0.3"
SHA256="165f9818e5b568bfef054d31f0070d24696f2ed251c50223550ae01f929e8bfc"   # set by the release workflow for each version

# Testing a pre-release: give both its version and the SHA-256 from its release page, e.g.
#   curl -fsSL .../install.sh | FORWARDIST_VERSION=1.1.0-beta.1 FORWARDIST_SHA256=<sum> bash
if [ -n "${FORWARDIST_VERSION:-}" ] || [ -n "${FORWARDIST_SHA256:-}" ]; then
  VERSION="${FORWARDIST_VERSION:-}"; SHA256="${FORWARDIST_SHA256:-}"
  case "${VERSION}" in [0-9]*.[0-9]*.[0-9]*) ;; *) VERSION="" ;; esac
fi

DMG_PAGE="https://github.com/${REPO}/releases"
HELP_PAGE="https://github.com/${REPO}/issues/new/choose"
step="starting"

say() { printf '%s\n' "$*"; }
fail() {
  printf '\nForwardist could not be installed: %s\n' "$*" >&2
  printf 'Nothing on your Mac was changed.\n' >&2
  printf 'You can download the .dmg instead: %s\n' "${DMG_PAGE}" >&2
  printf 'Or tell us what happened: %s\n' "${HELP_PAGE}" >&2
  exit 1
}
trap 'fail "something went wrong while ${step}."' ERR

step="checking this Mac"
[ "$(uname -s)" = "Darwin" ] || fail "this installer is for macOS."
major="$(sw_vers -productVersion | cut -d. -f1)"
[ "${major}" -ge 13 ] || fail "it needs macOS 13 (Ventura) or newer."
[ -n "${VERSION}" ] || fail "that version number doesn't look right."
case "${SHA256}" in *[!0-9a-f]*|"") fail "this copy of the installer has no checksum. Use the one from the latest release." ;; esac
[ "${#SHA256}" -eq 64 ] || fail "the checksum should be 64 characters."

tmp="$(mktemp -d)"; trap 'rm -rf "${tmp}"' EXIT
zip="${tmp}/Forwardist.zip"

step="downloading Forwardist ${VERSION}"
say "Downloading Forwardist ${VERSION}..."
if [ -n "${FORWARDIST_ZIP:-}" ]; then
  cp "${FORWARDIST_ZIP}" "${zip}"   # used by the project's own tests, with a local build
else
  curl -fsSL "https://github.com/${REPO}/releases/download/v${VERSION}/Forwardist-${VERSION}.zip" -o "${zip}" \
    || fail "the download didn't work. Check your internet connection and try again."
fi

step="checking the download"
echo "${SHA256}  ${zip}" | shasum -a 256 -c - >/dev/null 2>&1 \
  || fail "the download didn't match its checksum."
/usr/bin/ditto -x -k "${zip}" "${tmp}/x"

step="copying Forwardist into Applications"
dest="/Applications"; [ -w "${dest}" ] || { dest="${HOME}/Applications"; mkdir -p "${dest}"; }
if [ -d "${dest}/Forwardist.app" ]; then
  say "Updating the copy in ${dest}..."
  pkill -f "${dest}/Forwardist.app/Contents/" 2>/dev/null || true   # close the setup window if it's open
  rm -rf "${dest}/Forwardist.app"
fi
/usr/bin/ditto "${tmp}/x/Forwardist.app" "${dest}/Forwardist.app"

step="opening Forwardist"
if [ -n "${FORWARDIST_NO_OPEN:-}" ]; then
  say "Installed in ${dest}."
else
  say "Installed in ${dest}. Opening it..."
  open "${dest}/Forwardist.app"
fi
