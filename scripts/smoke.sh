#!/bin/bash
# Starts the setup page from a built app in demo mode and checks that it answers.
set -euo pipefail
APP="$1"; RES="$APP/Contents/Resources"; PY="$RES/python/$(uname -m)/bin/python3"; "$PY" -c pass 2>/dev/null || PY=python3
tmp="$(mktemp -d)"; export HOME="$tmp" FORWARDIST_HOME="$tmp/Forwardist" FORWARDIST_GUI_MOCK=1 FORWARDIST_GUI_PORT=8899
PYTHONDONTWRITEBYTECODE=1 "$PY" -B "$RES/gui.py" > "$tmp/log" 2>&1 & pid=$!
trap 'kill $pid 2>/dev/null; rm -rf "$tmp"' EXIT
for _ in $(seq 40); do grep -q 't=' "$tmp/log" 2>/dev/null && break; sleep 0.25; done
tok="$(grep -o 't=[A-Za-z0-9_-]*' "$tmp/log" | head -1 | cut -d= -f2)"
[ -n "$tok" ] || { cat "$tmp/log"; exit 1; }
page="$(curl -fsS "http://127.0.0.1:8899/?t=$tok")"; grep -q "Forwardist" <<<"$page"
state="$(curl -fsS -X POST -H "X-Token: $tok" -H "Content-Type: application/json" -d '{}' http://127.0.0.1:8899/api/state)"; grep -q '"mac"' <<<"$state"
# the reader inside the app must still carry its developer's signature (setup checks it)
for a in arm64 x86_64; do
  f="$RES/reader/$a/wacrawl"
  if [ -f "$f" ] && command -v codesign >/dev/null 2>&1; then
    codesign --verify --strict "$f"
    codesign -dv "$f" 2>&1 | grep -q "TeamIdentifier=FWJYW4S8P8"
    echo "bundled reader $a: signature intact"
  fi
done
win="$APP/Contents/MacOS/ForwardistWindow"
if [ -x "$win" ]; then
  out="$(perl -e 'alarm 60; exec @ARGV' "$win" --selftest "http://127.0.0.1:8899/?t=$tok")"; echo "$out"
  grep -q "selftest: loaded Forwardist" <<<"$out"
fi
# the reader gets a friendly Finder icon at setup; it must still verify, identify and run afterwards
f="$RES/reader/$(uname -m)/wacrawl"
if [ -x "$win" ] && [ -f "$f" ] && command -v codesign >/dev/null 2>&1; then
  cp "$f" "$tmp/Forwardist Reader"; chmod 755 "$tmp/Forwardist Reader"
  "$win" --set-icon "$RES/reader-icon.png" "$tmp/Forwardist Reader"
  xattr "$tmp/Forwardist Reader" | grep -q "com.apple.FinderInfo"
  codesign --verify "$tmp/Forwardist Reader"
  codesign -dv "$tmp/Forwardist Reader" 2>&1 | grep -q "TeamIdentifier=FWJYW4S8P8"
  [ "$("$tmp/Forwardist Reader" --version)" != "" ]
  echo "reader icon: set, signature intact, still runs"
fi
echo "smoke ok"
