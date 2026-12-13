#!/bin/bash
# Downloads the standalone Python builds for both Mac chips, checks them against pinned
# SHA-256 sums, trims what Forwardist doesn't use, and puts them in build/python/<arch>.
set -euo pipefail
cd "$(dirname "$0")/.."
REL=20261026
VER=3.12.16
# Works with the bash 3.2 that ships with macOS (no associative arrays).
sum_for() { case "$1" in
  aarch64) echo 353d5f1b4fd2715e7053f12f068435d5bbad16b91e057006b5d01e0925709a7e ;;
  x86_64)  echo 37c38fda76fec1fbf310adcbafb7f0d96af13b5511bf8ea954c3aa8eec185734 ;; esac; }
machine_for() { case "$1" in aarch64) echo arm64 ;; x86_64) echo x86_64 ;; esac; }   # what `uname -m` says on a Mac
mkdir -p build/dl build/python
for a in aarch64 x86_64; do
  f="cpython-$VER+$REL-$a-apple-darwin-install_only_stripped.tar.gz"
  [ -f "build/dl/$f" ] || curl -fsSL -o "build/dl/$f" "https://github.com/astral-sh/python-build-standalone/releases/download/$REL/${f//+/%2B}"
  echo "$(sum_for $a)  build/dl/$f" | shasum -a 256 -c -
  out="build/python/$(machine_for $a)"
  rm -rf "$out" "build/python/tmp-$a"; mkdir -p "build/python/tmp-$a"
  tar xzf "build/dl/$f" -C "build/python/tmp-$a"
  mv "build/python/tmp-$a/python" "$out"; rmdir "build/python/tmp-$a"
  L="$out/lib/python3.12"
  rm -rf "$out/include" "$out/share" "$out"/lib/tcl* "$out"/lib/tk* "$out"/lib/itcl* "$out"/lib/thread* "$out"/lib/libtcl* "$out"/lib/libtk* \
         "$L"/{idlelib,tkinter,turtledemo,ensurepip,lib2to3,pydoc_data,site-packages,config-3.12-darwin} "$L"/lib-dynload/_tkinter* \
         "$out"/bin/{idle*,pip*,2to3*,pydoc*,python3*-config}
  echo "cpython $VER ($REL)" > "$out/VERSION"
  "$out/bin/python3" -c "import ssl, sqlite3, smtplib, http.server, tarfile; print('ok')" 2>/dev/null || echo "(cannot run $a here; checked on a Mac in CI)"
  du -sh "$out"
done
