#!/usr/bin/env python3
"""Forwardist — setup & status window (local web page, stdlib only, Python 3.9+).

Serves one page on 127.0.0.1 with a random token, opens it in the default browser,
and quits by itself a couple of minutes after the page is closed.
All real work is done by ~/Library/Forwardist/relay.py (copied there on first launch).
"""
import hashlib, http.server, importlib.util, json, os, platform, re, secrets, shutil, subprocess, sys, tarfile, tempfile, threading, time
from urllib.parse import parse_qs, urlsplit

RES = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
BASE = os.path.join(HOME, "Library", "Forwardist")
RELAY = os.path.join(BASE, "relay.py")
READER = os.path.join(BASE, "bin", "Forwardist Reader")   # the open-source reader, installed under our name; credited in THIRD-PARTY-NOTICES.md
READER_LICENSE = os.path.join(BASE, "licenses", "reader-LICENSE.txt")
LOGS = os.path.join(BASE, "logs")
ARCHIVE = os.path.join(BASE, "archive", "messages.db")
# Python for the background tasks: our own copy in ~/Library/Forwardist once installed,
# otherwise the one running this page (the Python bundled inside the app, or the system one).
PY = sys.executable or "/usr/bin/python3"
READER_VERSION = "0.4.1"
TEAM_ID = "FWJYW4S8P8"
ASSETS = {  # pinned release assets + sha256 (from the release's checksums.txt)
    "arm64": ("darwin_arm64", "3df2c57e8e95ef2c05bb47e43911f192703f20d7b07c59438554d73fe2aaaaaa"),
    "x86_64": ("darwin_amd64", "b5dac56ec2b97ac1fd77b1eded96ae1a2c1e4db5636e53f70d97128595f09445"),
}
URL = "https://github.com/openclaw/wacrawl/releases/download/v{v}/wacrawl_{v}_{a}.tar.gz"
FDA_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
FILEVAULT_PANE = "x-apple.systempreferences:com.apple.preference.security?FileVault"
SETUP_LABEL = "local.forwardist.setup-import"
EMAIL_RE = re.compile(r"^[^@\s\"]+@[^@\s\"]+\.[^@\s\"]+$")
MOCK = os.environ.get("FORWARDIST_GUI_MOCK") == "1"
FONTS = {"archivo.woff2"}

GOOGLE = {"account": None, "url": None, "cancel": threading.Event()}   # the Google sign-in in progress / just finished

def engine():
    """The bundled engine as a module (Google sign-in helpers live there, next to the code that sends)."""
    spec = importlib.util.spec_from_file_location("forwardist_engine", os.path.join(RES, "engine", "relay.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod

TOKEN = secrets.token_urlsafe(24)
JOB = {"name": None, "running": False, "ok": None, "msg": "", "started": 0}
JOB_LOCK = threading.Lock()
LAST_PING = [time.time() + 240]   # grace period before the first page ping


# ---------- helpers ----------
def sh(args, stdin=None, timeout=120):
    try:
        r = subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except OSError as e:
        return 127, "", str(e)

def relay(*args, stdin=None, timeout=180):
    return sh([PY, RELAY] + list(args), stdin=stdin, timeout=timeout)

def err_text(out, err):
    lines = [l for l in (err or out or "").splitlines() if l.strip()]
    m = [l for l in lines if l.startswith("ERROR:")]
    return (m[-1][6:].strip() if m else (lines[-1] if lines else "unknown error"))[:300]

def install_engine():
    """Copy the bundled relay.py into ~/Library/Forwardist (only if it changed)."""
    if MOCK: return
    for d in (BASE, LOGS, os.path.dirname(READER), os.path.dirname(ARCHIVE)):
        os.makedirs(d, mode=0o700, exist_ok=True)
    src = os.path.join(RES, "engine", "relay.py")
    changed = False
    if not os.path.exists(RELAY) or open(src, "rb").read() != open(RELAY, "rb").read():
        shutil.copyfile(src, RELAY + ".tmp"); os.chmod(RELAY + ".tmp", 0o600); os.replace(RELAY + ".tmp", RELAY)
        changed = True
    install_python()
    if changed and os.path.exists(os.path.join(BASE, "config.json")):
        # an update can change how the background tasks are started; bring ones that are on up to date
        threading.Thread(target=lambda: relay("refresh-agents", timeout=60), daemon=True).start()

def install_python():
    """Keep a copy of the app's bundled Python in ~/Library/Forwardist, so the background
    tasks keep working if the app is moved, and no Apple developer tools are needed."""
    global PY
    bundled = os.path.join(RES, "python", platform.machine())
    if not os.path.isfile(os.path.join(bundled, "bin", "python3")): return
    dest, stamp = os.path.join(BASE, "python"), os.path.join(bundled, "VERSION")
    want = open(stamp).read().strip() if os.path.exists(stamp) else "bundled"
    have_f = os.path.join(dest, "VERSION")
    have = open(have_f).read().strip() if os.path.exists(have_f) else None
    if have != want or not os.path.isfile(os.path.join(dest, "bin", "python3")):
        tmp = dest + ".tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(bundled, tmp, symlinks=True)
        with open(os.path.join(tmp, "VERSION"), "w") as f: f.write(want)
        shutil.rmtree(dest, ignore_errors=True); os.replace(tmp, dest)
    PY = os.path.join(dest, "bin", "python3")

def reader_ok():
    if not os.path.exists(READER): return False
    c, out, _ = sh([READER, "--version"], timeout=20)
    if c != 0 or out != READER_VERSION: return False
    if sh(["/usr/bin/codesign", "--verify", READER], timeout=60)[0] != 0: return False   # every byte still as signed
    c, _, err = sh(["/usr/bin/codesign", "-dv", READER], timeout=20)
    return ("TeamIdentifier=%s" % TEAM_ID) in err

_FV = []
def filevault():
    """'on' / 'off' / None (unknown). fdesetup status needs no admin rights."""
    if not _FV:
        c, out, _ = sh(["/usr/bin/fdesetup", "status"], timeout=10)
        _FV.append("on" if c == 0 and "is On" in out else "off" if c == 0 and "is Off" in out else None)
    return _FV[0]

def launchd_job():
    """(present, pid, last_exit) for the setup import job."""
    c, out, _ = sh(["/bin/launchctl", "list"], timeout=20)
    for line in out.splitlines():
        f = line.split()
        if len(f) >= 3 and f[2] == SETUP_LABEL:
            return True, (None if f[0] == "-" else f[0]), f[1]
    return False, None, None


# ---------- state ----------
MOCK_STATE = {"reader": False, "imported": False, "initialized": False, "keychain": False, "enabled": False, "agents": False,
              "account": None, "dest": None, "test_sent": False, "test_confirmed": False, "test_skipped": False, "last_error": None, "whatsapp": True,
              "hide_codes": True, "groups": True, "keep_sent_days": 90, "filevault": "off", "fda_blocked": False}

def state():
    mac = platform.mac_ver()[0] or ("14.5" if MOCK else "")
    major = int(mac.split(".")[0]) if mac else 0
    arch = platform.machine() if not MOCK else "arm64"
    s = {"mac": mac, "mac_ok": major >= 13, "arch": arch, "arch_ok": arch in ASSETS,
         "whatsapp": MOCK_STATE["whatsapp"] if MOCK else os.path.isdir("/Applications/WhatsApp.app"),
         "python": platform.python_version(), "job": dict(JOB), "google": {"account": GOOGLE["account"]}}
    if MOCK:
        m = MOCK_STATE
        s.update(reader=m["reader"], status={"account": m["account"], "dest": m["dest"], "initialized": m["initialized"], "auth": "google",
                 "enabled": m["enabled"], "keychain": m["keychain"], "agents": {"import": m["agents"], "send": m["agents"]},
                 "batches": {"sent": 12, "pending": 1} if m["enabled"] else {}, "last_run_ok": int(time.time()) - 120 if m["enabled"] else None,
                 "last_error": m["last_error"], "archive_last_import": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 300)) if m["imported"] else None,
                 "archive_error": None if m["imported"] else "archive missing", "import_running": False,
                 "recent": [{"t": int(time.time()) - x[0], "n": x[1], "state": "sent"} for x in ((140, 7), (780, 3), (1490, 12), (2700, 1), (4100, 5))] if m["enabled"] else []},
                 test_sent=m["test_sent"], test_confirmed=m["test_confirmed"], test_skipped=m["test_skipped"], filevault=m["filevault"])
        s["status"]["advanced"] = {"hide_codes": m["hide_codes"], "groups": m["groups"], "keep_sent_days": m["keep_sent_days"]}
        return s
    if GOOGLE["account"] is None and not JOB["running"]:
        GOOGLE["account"] = google_account_on_mac() or None
        s["google"] = {"account": GOOGLE["account"]}
    s["reader"] = reader_ok()
    c, out, err = relay("status", "--json", timeout=60)
    try:
        s["status"] = json.loads(out.splitlines()[-1]) if c == 0 and out else {"error": err_text(out, err)}
    except ValueError:
        s["status"] = {"error": err_text(out, err)}
    s["test_sent"] = os.path.exists(os.path.join(BASE, ".test-ok"))
    s["test_confirmed"] = os.path.exists(os.path.join(BASE, ".test-confirmed"))
    try:
        with open(os.path.join(BASE, ".test-confirmed")) as f: s["test_skipped"] = f.read().strip() == "skipped"
    except OSError:
        s["test_skipped"] = False
    s["filevault"] = filevault()
    return s


# ---------- jobs ----------
def start_job(name, fn, *a):
    with JOB_LOCK:
        if JOB["running"]: return False
        JOB.update(name=name, running=True, ok=None, msg="", started=time.time())
    def run():
        try:
            ok, msg = fn(*a)
        except Exception as e:   # never leave the UI spinning
            ok, msg = False, "%s: %s" % (type(e).__name__, e)
        with JOB_LOCK:
            JOB.update(running=False, ok=ok, msg=msg)
    threading.Thread(target=run, daemon=True).start()
    return True

def job_install_reader():
    if MOCK: time.sleep(2); MOCK_STATE["reader"] = True; return True, "installed"
    arch = platform.machine()
    if arch not in ASSETS: return False, "unsupported Mac type: %s" % arch
    asset, sha = ASSETS[arch]
    bundled = os.path.join(RES, "reader", "arm64" if arch == "arm64" else "x86_64", "wacrawl")
    if os.path.exists(bundled):   # release builds carry the reader inside the app: nothing to download
        data = open(bundled, "rb").read()
        lic = os.path.join(RES, "reader", "LICENSE")
        lic_text = open(lic, "rb").read() if os.path.exists(lic) else b""
        ok, msg = place_reader(data, lic_text)
        if ok: return ok, msg      # otherwise fall through and fetch the pinned release instead
    with tempfile.TemporaryDirectory() as td:
        tgz = os.path.join(td, "w.tgz")
        c, _, err = sh(["/usr/bin/curl", "-fsSL", "--max-time", "300", "-o", tgz, URL.format(v=READER_VERSION, a=asset)], timeout=320)
        if c != 0: return False, "download failed (internet?): %s" % err[:200]
        if hashlib.sha256(open(tgz, "rb").read()).hexdigest() != sha:
            return False, "downloaded file does not match the pinned checksum; not installed"
        with tarfile.open(tgz) as t:
            m = next((m for m in t.getmembers() if os.path.basename(m.name) == "wacrawl" and m.isfile()), None)
            if not m: return False, "the reader was not found in the download"
            data = t.extractfile(m).read()
            lic = next((m for m in t.getmembers() if os.path.basename(m.name) == "LICENSE" and m.isfile()), None)
            lic_text = t.extractfile(lic).read() if lic else b""
    return place_reader(data, lic_text)

def place_reader(data, lic_text):
    os.makedirs(os.path.dirname(READER), mode=0o700, exist_ok=True)
    if lic_text:   # MIT: its licence travels with every copy
        os.makedirs(os.path.dirname(READER_LICENSE), mode=0o700, exist_ok=True)
        with open(READER_LICENSE, "wb") as f: f.write(lic_text)
    tmp = READER + ".tmp"
    with open(tmp, "wb") as f: f.write(data)
    os.chmod(tmp, 0o755); os.replace(tmp, READER)   # same path every time keeps the Full Disk Access grant
    if not reader_ok(): return False, "installed file failed the version/signature check"
    icon = os.path.join(RES, "reader-icon.png")
    if os.path.exists(WINDOW) and os.path.exists(icon):
        # A friendlier face than the black "exec" icon when the person looks for it in Finder.
        # The icon lives beside the file's contents, so the developer's signature still covers every byte
        # of the program; if anything about it stops checking out, go back to the plain file.
        sh([WINDOW, "--set-icon", icon, READER], timeout=20)
        if not reader_ok():
            with open(tmp, "wb") as f: f.write(data)
            os.chmod(tmp, 0o755); os.replace(tmp, READER)
            if not reader_ok(): return False, "installed file failed the version/signature check"
    return True, "installed"

def job_import():
    if MOCK:
        time.sleep(4)
        if MOCK_STATE.get("fda_blocked"): return False, "macOS blocked access — make sure Forwardist Reader is in the Full Disk Access list and switched on, then try again"
        MOCK_STATE["imported"] = True; return True, "imported"
    out = os.path.join(LOGS, "setup-import.out")
    sh(["/bin/launchctl", "remove", SETUP_LABEL])
    with open(out, "w"): pass
    os.chmod(out, 0o600)
    # launchd (not this app) must be the process macOS asks about, exactly like the scheduled job later
    c, _, err = sh(["/bin/launchctl", "submit", "-l", SETUP_LABEL, "-o", out, "-e", out, "--", READER, "--json", "--db", ARCHIVE, "import"])
    if c != 0: return False, "could not start the import: %s" % err[:200]
    # Done = the reader printed its summary. launchd keeps a submitted job alive and starts it
    # again after it exits, so the job's own state can't tell us it finished (seen on macOS 27).
    deadline = time.time() + 20 * 60
    try:
        while time.time() < deadline:
            time.sleep(1)
            text = open(out, errors="replace").read()
            low = text.lower()
            if "not permitted" in low or "permission denied" in low:
                return False, "macOS blocked access \u2014 make sure Forwardist Reader is in the Full Disk Access list and switched on, then try again"
            if '"finished_at"' in text:
                return True, "imported"
            present, pid, last = launchd_job()
            if not present:
                return False, "the first read stopped unexpectedly: %s" % text.strip()[-200:]
            if pid is None and last not in (None, "0", 0):
                return False, "the first read failed (exit %s): %s" % (last, text.strip()[-200:])
        return False, "the first read is taking longer than expected. Keep WhatsApp open and try again"
    finally:
        sh(["/bin/launchctl", "remove", SETUP_LABEL])


DONE_PAGE = """<!doctype html><meta charset="utf-8"><title>Forwardist</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1220;color:#e8eef8;font:16px -apple-system,system-ui,sans-serif}
main{max-width:420px;padding:32px;text-align:center}h1{font-size:24px;margin:0 0 8px}p{color:#9fb0c8;line-height:1.5;margin:0}</style>
<main><h1>%s</h1><p>%s</p><p id="c" style="margin-top:14px;font-size:14px;opacity:.7"></p></main>
<script>let n=30;const c=document.getElementById("c");(function t(){if(n<=0){window.close();c.textContent="You can close this tab.";return}
c.textContent="This tab closes in "+n+"s";n--;setTimeout(t,1000)})()</script>"""

def job_google():
    """Google sign-in: open Google's page in the browser, wait for it to come back to this Mac, keep the result in Keychain."""
    GOOGLE["cancel"].clear(); GOOGLE["account"] = None
    if MOCK:
        time.sleep(2); GOOGLE["account"] = MOCK_STATE.get("google_account") or "you@gmail.com"; return True, "connected"
    eng = engine()
    if not (eng.GOOGLE_CLIENT_ID and eng.GOOGLE_CLIENT_SECRET):
        return False, "google-not-ready"
    verifier, challenge = eng.pkce_pair()
    expect = secrets.token_urlsafe(24)
    got = {}

    class CB(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            if q.get("state") != expect or not (q.get("code") or q.get("error")):
                self.send_response(404); self.end_headers(); return
            got.update(q)
            ok = bool(q.get("code"))
            page = DONE_PAGE % (("You're signed in", "Go back to Forwardist to continue. You can close this tab.") if ok else
                                ("Sign-in was cancelled", "Go back to Forwardist and try again whenever you're ready."))
            body = page.encode()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    srv = http.server.HTTPServer(("127.0.0.1", 0), CB); srv.timeout = 1
    redirect = "http://127.0.0.1:%d" % srv.server_port
    GOOGLE["url"] = eng.google_auth_url(redirect, expect, challenge)
    sh(["/usr/bin/open", GOOGLE["url"]])
    try:
        deadline = time.time() + 10 * 60
        while not got and time.time() < deadline and not GOOGLE["cancel"].is_set():
            srv.handle_request()
    finally:
        srv.server_close(); GOOGLE["url"] = None
    if GOOGLE["cancel"].is_set(): return False, "google-cancelled"
    if not got: return False, "google-timeout"
    if got.get("error"): return False, "google-cancelled" if got["error"] == "access_denied" else "google-failed"
    try:
        email, refresh = eng.google_exchange(got["code"], verifier, redirect)
    except eng.RelayError as e:
        return False, "send-not-allowed" if str(e) == "send-not-allowed" else str(e)
    except OSError:
        return False, "google-offline"
    c, out, err = relay("set-google-token", "--account", email, "--stdin", stdin=refresh + "\n")
    if c != 0: return False, err_text(out, err)
    GOOGLE["account"] = email
    return True, "connected"

def google_account_on_mac():
    """The Gmail whose Google sign-in is saved in Keychain (so a restart mid-setup doesn't ask again)."""
    c, out, err = sh(["/usr/bin/security", "find-generic-password", "-s", "forwardist-google"], timeout=20)
    m = re.search(r'"acct"<blob>="([^"]+)"', (out or "") + (err or "")) if c == 0 else None
    return m.group(1) if m and EMAIL_RE.match(m.group(1)) else None

def google_saved(account):
    if MOCK: return True
    return sh(["/usr/bin/security", "find-generic-password", "-s", "forwardist-google", "-a", account])[0] == 0

def job_save(account, dest, password, days):
    if MOCK:
        time.sleep(2)
        if password.replace(" ", "") == "wrongwrongwrongx": return False, "auth"
        MOCK_STATE.update(account=account, dest=dest, initialized=True, keychain=True, test_sent=True, test_confirmed=False); return True, "sent"
    c, out, err = relay("status", "--json", timeout=60)
    st = json.loads(out.splitlines()[-1]) if c == 0 and out else {}
    google = not password.strip() and google_saved(account)
    auth = ["--auth", "google"] if google else []
    if not st.get("initialized"):
        c, out, err = relay("init", "--account", account, "--dest", dest, "--backfill-days", str(days), *auth, timeout=600)
    else:
        c, out, err = relay("configure", "--account", account, "--dest", dest, *(auth or ["--auth", "app-password"] if password.strip() else auth))
    if c != 0: return False, err_text(out, err)
    if google:
        pass
    elif password.strip():
        c, out, err = relay("set-password", "--stdin", stdin=password.strip() + "\n")
        if c != 0: return False, err_text(out, err)
    elif not st.get("keychain") or st.get("account") != account:
        return False, "app password missing"
    c, out, err = relay("test-email", timeout=90)
    if c != 0: return False, err_text(out, err)
    with open(os.path.join(BASE, ".test-ok"), "w") as f: f.write(dest)
    if os.path.exists(os.path.join(BASE, ".test-confirmed")): os.remove(os.path.join(BASE, ".test-confirmed"))
    return True, "sent"

def job_enable():
    if MOCK: time.sleep(3); MOCK_STATE.update(enabled=True, agents=True); return True, "on"
    for args in (("enable", "--yes"), ("install",)):
        c, out, err = relay(*args, timeout=120)
        if c != 0: return False, err_text(out, err)
    return True, "on"

def job_simple(*args):
    if MOCK:
        time.sleep(1)
        if args[0] == "disable": MOCK_STATE["enabled"] = False
        if args[0] == "enable": MOCK_STATE["enabled"] = True
        if args[0] == "uninstall": MOCK_STATE.update(enabled=False, agents=False, initialized=False, keychain=False, imported=False, test_sent=False, test_confirmed=False, reader=False)
        if args[0] == "ack-source": MOCK_STATE["last_error"] = None
        return True, "done"
    c, out, err = relay(*args, timeout=180)
    if c == 0 and args[0] == "uninstall":
        # everything left is ours: engine copy, reader binary, logs, markers. The window keeps running from the app bundle.
        if os.path.basename(BASE) == "Forwardist" and os.path.isdir(BASE):
            shutil.rmtree(BASE, ignore_errors=True)
    return (True, (out or "done")[-300:]) if c == 0 else (False, err_text(out, err))


# ---------- http ----------
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _host_ok(self):
        return self.headers.get("Host", "") == "127.0.0.1:%d" % self.server.server_port

    def _send(self, code, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("" if ctype.startswith("font/") else "; charset=utf-8"))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if not self._host_ok(): return self._send(403, "{}")
        name = self.path.split("?")[0]
        if name.startswith("/fonts/") and os.path.basename(name) in FONTS:
            return self._send(200, open(os.path.join(RES, "fonts", os.path.basename(name)), "rb").read(), "font/woff2")
        if self.path.split("?")[0] == "/" and ("t=" + TOKEN) in self.path:
            html = open(os.path.join(RES, "gui.html"), encoding="utf-8").read().replace("__TOKEN__", TOKEN)
            return self._send(200, html, "text/html")
        self._send(404, "{}")

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-Token") != TOKEN: return self._send(403, "{}")
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, "{}")
        LAST_PING[0] = time.time()
        p = self.path
        res = {"ok": True}
        if p == "/api/state": res = state()
        elif p == "/api/ping": pass
        elif p == "/api/job": res = dict(JOB)
        elif p == "/api/install-reader": res["started"] = start_job("reader", job_install_reader)
        elif p == "/api/open-fda":
            if not MOCK:
                what = body.get("what") or "both"
                if what in ("settings", "both"): sh(["/usr/bin/open", FDA_PANE])
                if what == "both": time.sleep(1)
                if what in ("reader", "both"): sh(["/usr/bin/open", "-R", READER])
        elif p == "/api/import": res["started"] = start_job("import", job_import)
        elif p == "/api/google": res["started"] = start_job("google", job_google)
        elif p == "/api/google-again":
            if GOOGLE["url"] and not MOCK: sh(["/usr/bin/open", GOOGLE["url"]])
        elif p == "/api/google-cancel": GOOGLE["cancel"].set()
        elif p == "/api/save":
            acct, dest = (body.get("account") or "").strip(), (body.get("dest") or "").strip()
            pw, days = body.get("password") or "", 7 if body.get("backfill") == "7" else 0
            if not (EMAIL_RE.match(acct) and EMAIL_RE.match(dest)): res = {"ok": False, "msg": "bad-email"}
            else: res["started"] = start_job("save", job_save, acct, dest, pw, days)
        elif p == "/api/enable":
            res["started"] = start_job("enable", job_enable) if body.get("ack") is True else False
        elif p == "/api/pause": res["started"] = start_job("pause", job_simple, "disable")
        elif p == "/api/resume": res["started"] = start_job("resume", job_simple, "enable", "--yes")
        elif p == "/api/test": res["started"] = start_job("test", job_simple, "test-email")
        elif p == "/api/advanced":
            args = []
            if "hide_codes" in body: args += ["--hide-codes", "on" if body["hide_codes"] else "off"]
            if "groups" in body: args += ["--groups", "on" if body["groups"] else "off"]
            if body.get("keep_sent_days") in (0, 7, 30, 90): args += ["--keep-sent-days", str(body["keep_sent_days"])]
            if MOCK:
                MOCK_STATE.update({k: body[k] for k in ("hide_codes", "groups", "keep_sent_days") if k in body}); res["started"] = start_job("advanced", lambda: (True, "saved"))
            else:
                res["started"] = start_job("advanced", job_simple, "advanced", *args) if args else False
        elif p == "/api/open-filevault":
            if not MOCK: sh(["/usr/bin/open", FILEVAULT_PANE])
        elif p == "/api/ack-source": res["started"] = start_job("ack", job_simple, "ack-source")
        elif p == "/api/confirm-test":
            if MOCK: MOCK_STATE.update(test_confirmed=True, test_skipped=body.get("skipped") is True)
            elif os.path.exists(os.path.join(BASE, ".test-ok")):
                with open(os.path.join(BASE, ".test-confirmed"), "w") as f: f.write("skipped" if body.get("skipped") is True else "1")
        elif p == "/api/mock" and MOCK:
            MOCK_STATE.update({k: v for k, v in body.items() if k in MOCK_STATE})
        elif p == "/api/uninstall":
            res["started"] = start_job("uninstall", job_simple, "uninstall", "--purge") if body.get("confirm") == "REMOVE" else False
        elif p == "/api/open-url":
            u = body.get("url", "")
            if u in ("https://myaccount.google.com/apppasswords", "https://myaccount.google.com/connections", "https://myaccount.google.com/signinoptions/twosv",
                     "https://myaccount.google.com/security", "https://www.whatsapp.com/download") and not MOCK:
                sh(["/usr/bin/open", u])
        else:
            return self._send(404, "{}")
        self._send(200, json.dumps(res))


def watchdog():
    while True:
        time.sleep(10)
        if WINPROC and WINPROC[0].poll() is None:
            continue   # our window is open: stay up even if its timers are napping in the background
        if time.time() - LAST_PING[0] > 120 and not JOB["running"]:
            os._exit(0)

URL_FILE = os.path.join(BASE, ".gui-url")
WINDOW = os.path.join(os.path.dirname(RES), "MacOS", "ForwardistWindow")

WINPROC = []   # the window process this server opened, if any

def show(url, track=False):
    """Open the page in Forwardist's own window; fall back to the default browser."""
    if os.path.exists(WINDOW) and os.access(WINDOW, os.X_OK) and not os.environ.get("FORWARDIST_BROWSER"):
        try:
            p = subprocess.Popen([WINDOW, url + "&app=1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            if track: WINPROC[:] = [p]
            return
        except OSError:
            pass
    subprocess.Popen(["/usr/bin/open", url])

def reuse_running():
    """If a window server is already running, just reopen its page."""
    try:
        url = open(URL_FILE).read().strip()
        import urllib.request
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never route localhost through a proxy
        with opener.open(url, timeout=3) as r:
            if r.status == 200:
                show(url); return True
    except Exception:
        pass
    return False

def main():
    install_engine()   # always refresh the engine, even when a window is already open
    if not MOCK and sys.platform == "darwin" and reuse_running():
        return
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("FORWARDIST_GUI_PORT", "0"))), H)
    url = "http://127.0.0.1:%d/?t=%s" % (srv.server_port, TOKEN)
    if not MOCK:
        with open(URL_FILE, "w") as f: f.write(url)
        os.chmod(URL_FILE, 0o600)
    threading.Thread(target=watchdog, daemon=True).start()
    if sys.platform == "darwin" and not MOCK:
        show(url, track=True)
    else:
        print(url, flush=True)
    srv.serve_forever()

if __name__ == "__main__":
    main()
