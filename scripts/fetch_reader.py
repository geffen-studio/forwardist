#!/usr/bin/env python3
"""Put the open-source reader (wacrawl, MIT) inside the app at build time, so users don't download
anything extra during setup. Uses the same pinned version and SHA-256 checksums as app/gui.py.

  scripts/fetch_reader.py <Resources dir>

Writes <Resources>/reader/<arch>/wacrawl for arm64 and x86_64, plus reader/LICENSE.
"""
import ast, hashlib, io, os, sys, tarfile, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pinned():
    tree = ast.parse(open(os.path.join(ROOT, "app", "gui.py")).read())
    vals = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in ("READER_VERSION", "ASSETS", "URL"):
                vals[node.targets[0].id] = ast.literal_eval(node.value)
    return vals["READER_VERSION"], vals["ASSETS"], vals["URL"]


def main(res):
    version, assets, url = pinned()
    lic_written = False
    for arch, (asset, sha) in assets.items():
        data = urllib.request.urlopen(url.format(v=version, a=asset), timeout=120).read()
        got = hashlib.sha256(data).hexdigest()
        if got != sha:
            sys.exit("reader %s: checksum mismatch (%s != %s)" % (arch, got, sha))
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            members = {os.path.basename(m.name): m for m in t.getmembers() if m.isfile()}
            if "wacrawl" not in members:
                sys.exit("reader %s: binary not found in the archive" % arch)
            out = os.path.join(res, "reader", arch)
            os.makedirs(out, exist_ok=True)
            with open(os.path.join(out, "wacrawl"), "wb") as f:
                f.write(t.extractfile(members["wacrawl"]).read())
            os.chmod(os.path.join(out, "wacrawl"), 0o755)
            if not lic_written and "LICENSE" in members:
                with open(os.path.join(res, "reader", "LICENSE"), "wb") as f:
                    f.write(t.extractfile(members["LICENSE"]).read())
                lic_written = True
        print("reader %s %s: ok" % (version, arch))
    if not lic_written:
        sys.exit("reader: LICENSE not found")


if __name__ == "__main__":
    main(sys.argv[1])
