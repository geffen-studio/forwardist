#!/bin/bash
# Runs install.sh the way a user does (piped into macOS's own /bin/bash 3.2), against a local zip.
# Usage: scripts/test_install.sh path/to/Forwardist.zip
set -euo pipefail
zip="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
/bin/bash --version | head -1
sum="$(shasum -a 256 "${zip}" | cut -d' ' -f1)"
sed "s/^SHA256=\"[^\"]*\"/SHA256=\"${sum}\"/" install.sh > "${TMPDIR:-/tmp}/fw-install.sh"
app() { if [ -d /Applications/Forwardist.app ]; then echo /Applications/Forwardist.app; else echo "${HOME}/Applications/Forwardist.app"; fi; }
for run in first-install update; do
  echo "== ${run}"
  FORWARDIST_ZIP="${zip}" FORWARDIST_NO_OPEN=1 /bin/bash < "${TMPDIR:-/tmp}/fw-install.sh"   # stdin, like curl | bash
  codesign --verify --deep --strict "$(app)"
done
echo "== wrong checksum is refused with a clear message"
sed 's/^SHA256="[^"]*"/SHA256="0000000000000000000000000000000000000000000000000000000000000000"/' install.sh > "${TMPDIR:-/tmp}/fw-bad.sh"
if FORWARDIST_ZIP="${zip}" FORWARDIST_NO_OPEN=1 /bin/bash "${TMPDIR:-/tmp}/fw-bad.sh" 2> "${TMPDIR:-/tmp}/fw-err.txt"; then
  echo "a wrong checksum was accepted"; exit 1
fi
grep -q "didn't match its checksum" "${TMPDIR:-/tmp}/fw-err.txt"
grep -q "Nothing on your Mac was changed" "${TMPDIR:-/tmp}/fw-err.txt"
echo "installer OK"
