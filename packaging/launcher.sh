#!/bin/bash
# Forwardist: opens the setup and status page in its own window (or your browser as a fallback).
# Uses the Python bundled inside the app, so no Apple developer tools are needed.
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
PY="$RES/python/$(/usr/bin/uname -m)/bin/python3"
if [ ! -x "$PY" ]; then
  # Development build without a bundled Python: fall back to the system one.
  PY=/usr/bin/python3
  if ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
    /usr/bin/osascript -e 'display dialog "This build of Forwardist needs the free Apple command line tools. An installer will open now. When it finishes, open Forwardist again." buttons {"OK"} default button 1 with title "Forwardist"'
    /usr/bin/xcode-select --install >/dev/null 2>&1
    exit 0
  fi
fi
# -B: never write cache files inside the app, which would break its signature.
export PYTHONDONTWRITEBYTECODE=1
cd "$HOME" && /usr/bin/nohup "$PY" -B "$RES/gui.py" >/dev/null 2>&1 &
exit 0
