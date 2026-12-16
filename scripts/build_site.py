#!/usr/bin/env python3
"""Builds the small website (home page + privacy policy) into build/site.
The privacy page is made from PRIVACY.md so the two can never disagree."""
import html, os, re, shutil, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "site")

def inline(t):
    t = html.escape(t, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', t)
    return re.sub(r"(?<![\w.@/-])([\w.+-]+@[\w-]+\.[\w.-]+\w)", r'<a href="mailto:\1">\1</a>', t)

def markdown(md):
    out, items = [], []
    def flush():
        if items: out.append("<ul>" + "".join("<li>%s</li>" % i for i in items) + "</ul>"); items.clear()
    for block in re.split(r"\n\s*\n", md.strip()):
        lines = block.split("\n")
        if lines[0].startswith("# "): continue                      # the page has its own title
        rest = [l for l in lines if not l.startswith("- ")]
        if rest: flush(); out.append("<p>%s</p>" % inline(" ".join(rest)))
        items.extend(inline(l[2:]) for l in lines if l.startswith("- ")); flush()
    return "\n".join(out)

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Privacy policy | Forwardist</title>
<meta name="description" content="What Forwardist reads, what it sends, what it keeps on your Mac, and how it uses its Google permission.">
<style>
body { margin:0; font:17px/1.65 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color:#0b1220; -webkit-font-smoothing:antialiased; }
header { background:#04070d; color:#fff; padding:26px 0 54px; }
.wrap { max-width:760px; margin:0 auto; padding:0 24px; }
nav { display:flex; justify-content:space-between; font-size:15px; } nav a { color:#c9d6ea; text-decoration:none; margin-left:22px; } nav b a { margin:0; color:#fff; font-size:17px; }
h1 { font-size:clamp(38px, 7vw, 60px); letter-spacing:-.035em; margin:54px 0 6px; }
header p { color:#9fb0c8; margin:0; }
main { padding:44px 0 80px; } a { color:#2f6fed; }
code { background:#f1f4f9; padding:2px 6px; border-radius:6px; font-size:.92em; }
li { margin:0 0 8px; } footer { border-top:1px solid #e3e8f0; padding:28px 0 48px; color:#5b6678; font-size:14.5px; }
</style></head><body>
<header><div class="wrap"><nav><b><a href="./">Forwardist</a></b><span><a href="./">Home</a><a href="https://github.com/geffen-studio/forwardist">GitHub</a></span></nav>
<h1>Privacy policy</h1><p>Forwardist for Mac, by Geffen Studio.</p></div></header>
<main><div class="wrap">
%s
</div></main>
<footer><div class="wrap">Made by Geffen Studio. Not affiliated with WhatsApp, Meta or Google. The same text lives in the <a href="https://github.com/geffen-studio/forwardist/blob/main/PRIVACY.md">source code</a>, with its full history of changes.</div></footer>
</body></html>
"""

shutil.rmtree(OUT, ignore_errors=True); os.makedirs(os.path.join(OUT, "media"))
shutil.copy(os.path.join(ROOT, "site", "index.html"), OUT)
with open(os.path.join(OUT, "privacy.html"), "w") as f:
    f.write(PAGE % markdown(open(os.path.join(ROOT, "PRIVACY.md")).read()))
for m in ("launch-film.mp4", "poster.jpg", "setup.png", "status.png"):
    shutil.copy(os.path.join(ROOT, "docs", "media", m), os.path.join(OUT, "media"))
print("site built in", OUT)
