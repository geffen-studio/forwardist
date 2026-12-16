# Third-party notices

Forwardist itself is MIT-licensed (see [LICENSE](LICENSE)). This file lists everything else that ships with it or that it uses, and under which licence. Nothing here is under the GPL.

## Shipped inside Forwardist.app

### Python 3.12.16

From [python-build-standalone](https://github.com/astral-sh/python-build-standalone) release 20261026 (`install_only_stripped`, Apple silicon and Intel), pinned by SHA-256 in `scripts/bundle_python.sh`. CPython is under the Python Software Foundation License; its full text is in [`packaging/licenses/python/LICENSE.cpython.txt`](packaging/licenses/python/LICENSE.cpython.txt).

The build links these libraries into Python. Each licence text is in [`packaging/licenses/python/`](packaging/licenses/python/) and inside the app at `Contents/Resources/licenses/python/`.

| Library | Used by | Licence |
|---|---|---|
| OpenSSL 3 | `ssl`, `hashlib` | Apache-2.0 |
| SQLite | `sqlite3` | Public domain |
| zlib, zlib-ng | `zlib`, `binascii`, `sqlite3` | Zlib |
| libffi | `ctypes` | MIT |
| expat | `xml.parsers.expat` | MIT |
| liblzma (XZ Utils) | `lzma` | 0BSD |
| bzip2 | `bz2` | bzip2-1.0.6 |
| mpdecimal | `decimal` | BSD-2-Clause |
| libedit | `readline` | BSD-3-Clause |
| ncurses | `curses` | X11 |
| libuuid | `uuid` | BSD-3-Clause |

python-build-standalone builds against libedit rather than GNU readline and leaves GDBM out, so no GPL code is included. Tk/Tcl and the other parts Forwardist doesn't use are removed from the app.

### Archivo font

Used in the setup window. Copyright 2020 The Archivo Project Authors, under the SIL Open Font License 1.1 ([`app/fonts/OFL-archivo.txt`](app/fonts/OFL-archivo.txt)).

## Included in the app

### Forwardist Reader (wacrawl)

Forwardist Reader is [wacrawl](https://github.com/openclaw/wacrawl), an open-source tool that reads new messages from WhatsApp for Mac's local database. When the app is built, Forwardist takes it from wacrawl's own GitHub release, pinned to one version and checked against its SHA-256, and puts it inside the app unchanged, with its MIT licence (`Contents/Resources/reader/LICENSE`). Setup copies it to your Mac under the name Forwardist Reader, checks its developer's signature, and saves the licence next to it in `~/Library/Forwardist/licenses/reader-LICENSE.txt`. It is not part of this repository's source.

## The launch film (`docs/media/launch-film.mp4`)

See [`docs/media/CREDITS.md`](docs/media/CREDITS.md).

## Trademarks

WhatsApp is a trademark of WhatsApp LLC. Gmail and Google are trademarks of Google LLC. Mac and macOS are trademarks of Apple Inc. Forwardist is an independent project and is not affiliated with, endorsed by or sponsored by any of them.
