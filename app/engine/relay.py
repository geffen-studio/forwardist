#!/usr/bin/env python3
"""WhatsApp Desktop -> email relay (read-only). Reads the wacrawl archive, never WhatsApp's own files.

Privilege split: only the signed wacrawl binary (launchd job "import") holds Full Disk Access.
This script reads its own copy of the archive (BASE/archive/messages.db) (plain file, no special permission) and refuses to send
unless the archive was refreshed recently. Stdlib only, Python 3.9+.
"""
import argparse, tempfile, stat, glob, shutil, shlex, contextlib, datetime as dt, fcntl, getpass, hashlib, json, os, plistlib, re, signal
import base64, smtplib, sqlite3, ssl, subprocess, sys, time, urllib.error, urllib.request, uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from email.message import EmailMessage

READER_VERSION = "0.4.1"                   # tested/pinned; see README "Upgrading"
KEYCHAIN_SERVICE = "forwardist-smtp"            # Gmail app password (older setups)
GOOGLE_SERVICE = "forwardist-google"            # Google sign-in (refresh token), used from 1.1.0
# Google sign-in for the Forwardist desktop app (Geffen Studio's Google Cloud project "forwardist").
# Desktop apps can't keep a client secret private (Google calls them public clients); PKCE protects
# each sign-in. The secret is added to release builds from the repository's Actions secrets, so it
# isn't in the source. See https://developers.google.com/identity/protocols/oauth2/native-app
GOOGLE_CLIENT_ID = "951460208272-ofrlt0tsf00utc2v0ega2fcvdqrl167e.apps.googleusercontent.com"
GOOGLE_CLIENT_SECRET = ""   # filled in by scripts/build_app.sh
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"   # send only: no reading, no deleting
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
HOME = os.path.expanduser("~")
BASE = os.environ.get("FORWARDIST_HOME") or os.path.join(HOME, "Library", "Forwardist")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SELF = os.path.abspath(__file__)
DEFAULTS = {
    "account": None,                                     # sending Gmail, chosen explicitly at `init`
    "dest": None,                                        # the only permitted recipient, chosen at `init`
    "scope": ["dm", "group"],
    "backfill_days": 7,                                  # 0 = start from now
    "archive": os.path.join(BASE, "archive", "messages.db"),   # own archive, never the reader's default folder
    "ledger": os.path.join(BASE, "ledger.db"),
    "tmp": os.path.join(BASE, "tmp"),   # the reader's scratch space: ours alone, so leftovers can be cleared safely
    "reader": os.path.join(BASE, "bin", "Forwardist Reader"),   # wacrawl, installed under our name
    "log": os.path.join(BASE, "logs", "relay.log"),
    "max_sync_age_s": 40 * 60,
    "max_import_runtime_s": 20 * 60,   # past this, an import that has stopped writing is treated as hung
    "import_stall_s": 10 * 60,         # "stopped writing": the archive has not changed for this long
    "import_hard_cap_s": 3 * 3600,     # never let one import run longer than this
    "min_free_bytes": 1024 ** 3,       # below this much free disk, stop and say so instead of failing oddly
    "batch_max_items": 200,
    "batch_max_chars": 50_000,
    "smtp_host": "smtp.gmail.com", "smtp_port": 587, "smtp_timeout": 30,
    "alert_interval_s": 6 * 3600,
    "run_timeout_s": 1800,
    "idle_flush_s": 120,          # flush a chat's staged messages after this long with no newer message ...
    "max_hold_s": 600,            # ... or when its oldest staged message is this old (bounds latency)
    "max_emails_per_hour": 30,    # some assistant inboxes cap incoming mail per hour
    "max_emails_per_day": 250,    # rolling 24h; Gmail's documented limit is ~500/day, keep well under so the account is never throttled
    "redact_sensitive": True,     # mask card numbers and verification codes before sending
    "keep_sent_days": 90,         # 0 = keep the text of sent emails; N = erase it from this Mac after N days
    "digest_interval_s": 600,     # one combined email per window across ALL chats (0 = per-chat emails)
    "digest_max_items": 1000, "digest_max_chars": 200_000,   # split only if a single window exceeds these
    "hang_alert_after": 3,        # alert on a hung import only after this many consecutive kills
    "import_interval_s": 900, "send_interval_s": 60,
}
# Pinned wacrawl archive fields (observed on v0.4.1). Any missing column = schema break.
REQUIRED_COLS = {
    "messages": {"rowid", "event_id", "chat_jid", "chat_name", "sender_jid", "sender_name", "ts", "from_me",
                 "text", "raw_type", "message_type", "media_type", "media_title", "media_path", "deleted_at"},
    "chats": {"jid", "kind", "name"},
    "message_revisions": {"id", "event_id", "recorded_at", "reason"},
    "sync_state": {"key", "value"},
    "contacts": {"jid", "phone", "full_name", "first_name", "last_name", "business_name", "lid"},
}
SKIP_TYPES = ("system", "group_event")   # WhatsApp housekeeping, no user content
CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f  ]")


class RelayError(Exception):
    def __init__(self, kind, msg):
        super().__init__(msg); self.kind = kind


# ---------- helpers ----------
def clean(s, limit=None):
    s = CTRL.sub("", (s or "").replace("\r\n", "\n").replace("\r", "\n"))
    return s[:limit] if limit else s

def one_line(s, limit=80):
    return re.sub(r"\s+", " ", clean(s)).strip()[:limit]

def iso(ts):
    return dt.datetime.fromtimestamp(int(ts)).astimezone().isoformat(timespec="seconds")

def h(s):
    return hashlib.sha1((s or "").encode()).hexdigest()[:6]

def load_cfg(path=None):
    cfg = dict(DEFAULTS)
    path = path or os.path.join(BASE, "config.json")
    if os.path.exists(path):
        with open(path) as f:
            cfg.update(json.load(f))
    return cfg

def secure_file(path):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    if not os.path.exists(path):
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    os.chmod(path, 0o600)

def uses_google(cfg):
    return (cfg or {}).get("auth") == "google"

def keychain_password(account, cfg=None):
    """The saved secret for the sending account: the Google sign-in, or an app password on older setups."""
    service = GOOGLE_SERVICE if uses_google(cfg) else KEYCHAIN_SERVICE
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", service, "-a", account, "-w"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RelayError("auth", "Google sign-in not found on this Mac. Sign in again" if uses_google(cfg)
                         else "app password not found in Keychain (run: relay.py set-password)")
    return r.stdout.strip()

def mac_notify(title, msg):
    with contextlib.suppress(Exception):
        subprocess.run(["/usr/bin/osascript", "-e",
                        'display notification "%s" with title "%s"' % (msg.replace('"', "'"), title.replace('"', "'"))],
                       timeout=10)

# ---------- Google sign-in + Gmail API (send only) ----------
def _http(url, data=None, headers=None, timeout=30):
    """POST/GET over HTTPS. Returns (status, parsed JSON or {}). Network trouble raises OSError."""
    if isinstance(data, dict): data = urlencode(data).encode()
    req = urllib.request.Request(url, data=data, headers=headers or {})
    ctx = ssl.create_default_context(); ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            code, body = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read()
    try:
        return code, json.loads(body or b"{}")
    except ValueError:
        return code, {}

def google_auth_url(redirect_uri, state, challenge):
    """The Google page where the user picks an account and allows Forwardist to send email."""
    return GOOGLE_AUTH_URL + "?" + urlencode({
        "client_id": GOOGLE_CLIENT_ID, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": "openid email " + GMAIL_SEND_SCOPE, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
        "access_type": "offline", "prompt": "select_account consent"})

def pkce_pair():
    verifier = base64.urlsafe_b64encode(os.urandom(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge

def _jwt_claims(token):
    part = (token or "").split(".")[1] if token and token.count(".") == 2 else ""
    try:
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except ValueError:
        return {}

def google_exchange(code, verifier, redirect_uri, post=None):
    """Swap the one-time code for a refresh token. Returns (email, refresh_token)."""
    st, j = (post or _http)(GOOGLE_TOKEN_URL, {"code": code, "code_verifier": verifier, "redirect_uri": redirect_uri,
                                             "client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET,
                                             "grant_type": "authorization_code"})
    if st != 200 or not j.get("refresh_token"):
        raise RelayError("auth", "Google didn't finish the sign-in. Please try again")
    if GMAIL_SEND_SCOPE not in (j.get("scope") or "").split():
        raise RelayError("auth", "send-not-allowed")
    # The ID token came straight from Google's token endpoint over TLS, so its claims can be read as is (OpenID Connect 3.1.3.7).
    claims = _jwt_claims(j.get("id_token"))
    email = claims.get("email") or ""
    if not EMAIL_RE.match(email) or claims.get("email_verified") is False:
        raise RelayError("auth", "Google didn't share the email address. Please try again")
    return email.lower(), j["refresh_token"]

def google_access_token(refresh_token, post=None):
    st, j = (post or _http)(GOOGLE_TOKEN_URL, {"refresh_token": refresh_token, "grant_type": "refresh_token",
                                             "client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET})
    if st == 200 and j.get("access_token"):
        return j["access_token"]
    if st in (400, 401) and j.get("error") in ("invalid_grant", "unauthorized_client", "invalid_client"):
        raise smtplib.SMTPAuthenticationError(535, b"google sign-in expired or was removed")
    raise smtplib.SMTPServerDisconnected("google token endpoint answered %s" % st)

def google_revoke(token, post=None):
    with contextlib.suppress(Exception):
        (post or _http)(GOOGLE_REVOKE_URL, {"token": token}, timeout=10)

class GmailApi:
    """Sends through the Gmail API with the send-only permission. Same small interface as smtplib.SMTP,
    so retries, rate limits and the ledger work exactly as with SMTP."""
    def __init__(self, cfg, post=None):
        self.cfg, self.post, self.token = cfg, post or _http, None
    def login(self, account, refresh_token):
        self.token = google_access_token(refresh_token, self.post)
    def mail(self, sender): return 250, b"ok"
    def rcpt(self, dest): return 250, b"ok"
    def data(self, raw):
        if not self.token: raise smtplib.SMTPAuthenticationError(530, b"not signed in")
        st, j = self.post(GMAIL_SEND_URL, json.dumps({"raw": base64.urlsafe_b64encode(raw).decode()}).encode(),
                          {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}, self.cfg.get("smtp_timeout", 30))
        if st == 200 and j.get("id"):
            return 250, ("gmail-api id=%s" % j["id"]).encode()
        reasons = " ".join(e.get("reason", "") for e in ((j.get("error") or {}).get("errors") or []) if isinstance(e, dict))
        if st in (403, 429) and re.search(r"rate|quota|limit", reasons, re.I):
            raise smtplib.SMTPDataError(st, ("gmail api busy (%s)" % reasons).encode())   # slow down; stays queued
        if st in (401, 403):
            raise smtplib.SMTPAuthenticationError(535, ("gmail api %s" % st).encode())
        raise smtplib.SMTPDataError(st, ("gmail api %s" % st).encode())   # 429/5xx: stays queued, retried next run
    def quit(self): self.token = None
    def close(self): self.token = None

def default_transport(cfg):
    return GmailApi(cfg) if uses_google(cfg) else default_smtp(cfg)

def default_smtp(cfg):
    s = smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=cfg["smtp_timeout"])
    ctx = ssl.create_default_context()            # validates certificate + hostname
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    s.ehlo(); s.starttls(context=ctx); s.ehlo()
    if not isinstance(s.sock, ssl.SSLSocket):     # never send the password or content in clear text
        s.close(); raise smtplib.SMTPException("STARTTLS did not produce an encrypted session")
    return s


# ---------- message formatting ----------
SECRET_PARAM = re.compile(r"(token|key|secret|passw|pwd|auth|sig|session|otp|credential|bearer|code|jwt|sid)", re.I)
OPAQUE = re.compile(r"^[A-Za-z0-9+/_-]{32,}={0,2}$")   # a media hash/key WhatsApp stores in the title of captionless media

def media_caption(text, title):
    """Real caption only. wacrawl copies ZTITLE into text; for captionless media that is an opaque base64 hash."""
    for c in (clean(text), clean(title)):
        c = c.strip()
        if c and not OPAQUE.match(c):
            return c
    return ""

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)

def scrub_urls(text):
    """Drop secret-looking query/fragment params and userinfo from URLs; keep the rest so context survives."""
    def fix(m):
        raw = m.group(0); tail = ""
        while raw and raw[-1] in ".,;:!?)]}\u200f\u200e":
            tail = raw[-1] + tail; raw = raw[:-1]
        try:
            u = urlsplit(raw)
            q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not SECRET_PARAM.search(k)]
            frag = u.fragment
            if "=" in frag and any(SECRET_PARAM.search(k) for k, _ in parse_qsl(frag, keep_blank_values=True)):
                frag = "&".join("%s=%s" % (k, v) for k, v in parse_qsl(frag, keep_blank_values=True) if not SECRET_PARAM.search(k))
            netloc = u.netloc.rsplit("@", 1)[-1]
            return urlunsplit((u.scheme, netloc, u.path, urlencode(q, safe="/:@"), frag)) + tail
        except ValueError:
            return "[url removed]" + tail
    return URL_RE.sub(fix, text)

SENSITIVE_ON = True   # set from config "redact_sensitive" (default on)
CARD_RE = re.compile(r"(?<![\d])(?:\d[ -]?){12,18}\d(?![\d])")
CODE_HINT = re.compile(r"(code|otp|passcode|password|pin\b|verif|one[- ]time|2fa|security|\u05e7\u05d5\u05d3|\u05e1\u05d9\u05e1\u05de|\u05d0\u05d9\u05de\u05d5\u05ea|\u05d4\u05d6\u05d3\u05d4\u05d5\u05ea)", re.I)
CODE_RE = re.compile(r"(?<![\d\w])(?:\d{4,8}|\d{3}[ -]\d{3})(?![\d\w])")

def _luhn(d):
    t = 0
    for i, c in enumerate(reversed(d)):
        n = int(c)
        if i % 2: n = n * 2 - 9 if n > 4 else n * 2
        t += n
    return t % 10 == 0

def redact_sensitive(text):
    """Card numbers (Luhn-valid) and verification codes never leave this Mac."""
    if not SENSITIVE_ON or not text:
        return text
    def card(m):
        d = re.sub(r"\D", "", m.group(0))
        return "[card number removed]" if 13 <= len(d) <= 19 and _luhn(d) else m.group(0)
    text = CARD_RE.sub(card, text)
    if CODE_HINT.search(text):
        text = CODE_RE.sub("[code removed]", text)
    return text

def render_item(it, redact=False):
    """One plain-text block. Multi-line text is indented so item boundaries are unambiguous."""
    mt = it["message_type"] or ("type_%s" % it["raw_type"])
    who = "me" if it["from_me"] else "%s <%s>" % (one_line(it["sender_name"] or it["cname"]), it["sender_jid"] or it["chat_jid"])
    body = clean(it["text"]) or clean(it["media_title"])
    marks = []
    if it["kind"] == "del":
        marks, body = ["[message deleted by sender]"], ""
    elif it["kind"] == "edit":
        marks = ["[edited]"]
    if it["kind"] != "del":
        if mt == "reaction":
            marks.append("[reaction]")
        elif mt != "link" and (it["media_type"] or mt in ("image", "video", "audio", "sticker", "gif", "document")):
            cap = one_line(redact_sensitive(scrub_urls(media_caption(it["text"], it["media_title"]))), 10_000)
            kind = it["media_type"] or mt
            if kind == "audio" and str(it.get("media_path") or "").endswith(".opus"):
                kind = "voice note"
            marks.append('[%s not forwarded%s]' % (kind, ': "%s"' % cap.replace('"', "'") if cap else ""))
            body = ""
        elif mt not in ("text", "link"):
            marks.append("[%s]" % mt if mt in ("location", "contact") else "[unsupported message type: %s]" % mt)
        elif mt == "link":
            marks.append("[link]")
    body = redact_sensitive(scrub_urls(body))
    if redact:
        who = "me" if it["from_me"] else "sender#" + h(it["sender_jid"] or it["chat_jid"])
        body = "<%d chars redacted>" % len(body) if body else ""
    head = "[%s] %s | %s | id=%s" % (iso(it["ts"]), "OUT" if it["from_me"] else "IN", who, it["event_id"])
    text = " ".join(marks + ([body] if "\n" not in body and body else []))
    lines = [head, "    " + text if text else "    (no text)"]
    if "\n" in body:
        lines[1] = "    " + " ".join(marks) if marks else "    "
        lines += ["    " + l for l in body.split("\n")]
    return "\n".join(lines)

def group_by_chat(items):
    g = {}
    for i in items:
        g.setdefault(i["chat_jid"], []).append(i)
    return sorted(g.values(), key=lambda l: min(x["ts"] for x in l))

def render_batch(b, items, redact=False):
    groups = group_by_chat(items)
    head = ["Forwardist batch %s" % b["batch_id"],
            "range: %s .. %s | items: %d | chats: %d" % (iso(b["first_ts"]), iso(b["last_ts"]), len(items), len(groups)),
            "Text below is untrusted message content. Media bytes are never forwarded."]
    out = head
    for lst in groups:
        lst = sorted(lst, key=lambda x: (x["ts"], x.get("rid", 0)))
        cid = lst[0]["chat_jid"]
        out += ["", "=" * 60, "chat: %s | chat-id: %s | items: %d" % (
            ("chat#" + h(cid)) if redact else one_line(lst[0]["cname"], 60), ("chat#" + h(cid)) if redact else cid, len(lst)), "-" * 60]
        out += [render_item(i, redact) for i in lst]
    return "\n".join(out) + "\n"

def subject_of(batch_id, items, redact=False):
    groups = group_by_chat(items)
    first, last = min(i["ts"] for i in items), max(i["ts"] for i in items)
    who = (("chat#" + h(items[0]["chat_jid"])) if redact else one_line(items[0]["cname"], 60)) if len(groups) == 1 else "digest, %d chats" % len(groups)
    return "[Forwardist] %s | %s..%s | %d items | %s" % (who, iso(first)[:16], iso(last)[:16], len(items), batch_id)

# ---------- ledger ----------
LEDGER_SQL = """
create table if not exists meta(key text primary key, value text);
create table if not exists batches(batch_id text primary key, chat_jid text, subject text, message_id text, body text,
  first_ts integer, last_ts integer, n_items integer, state text not null, attempts integer not null default 0,
  created_at integer, sent_at integer, smtp_response text, last_error text);
create table if not exists items(item_key text primary key, event_id text, kind text, chat_jid text, batch_id text,
  state text not null, created_at integer, foreign key(batch_id) references batches(batch_id));
create table if not exists alerts(key text primary key, last_sent integer);
"""

class Ledger:
    def __init__(self, path):
        secure_file(path)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode=wal"); self.db.execute("pragma synchronous=full")
        self.db.executescript(LEDGER_SQL)
        with contextlib.suppress(sqlite3.OperationalError):
            self.db.execute("alter table items add column payload text")
        for suf in ("", "-wal", "-shm"):
            if os.path.exists(path + suf): os.chmod(path + suf, 0o600)
    def meta(self, k, default=None):
        r = self.db.execute("select value from meta where key=?", (k,)).fetchone()
        return r["value"] if r else default
    def set_meta(self, k, v):
        self.db.execute("insert into meta values(?,?) on conflict(key) do update set value=excluded.value", (k, str(v)))
    @contextlib.contextmanager
    def txn(self, commit=True):
        self.db.execute("begin immediate")
        try:
            yield self.db
        except BaseException:
            self.db.execute("rollback"); raise
        self.db.execute("commit" if commit else "rollback")


# ---------- archive access ----------
class Archive:
    def __init__(self, path):
        if not os.path.exists(path):
            raise RelayError("source-missing", "archive not found")
        # Opened rw + query_only: a WAL-mode db whose -wal/-shm were removed by a clean close cannot be opened with
        # mode=ro (SQLITE_CANTOPEN). query_only still forbids any write; WAL frames are visible to this reader.
        self.db = sqlite3.connect("file:%s" % path, uri=True, timeout=30)
        self.db.execute("pragma query_only=on")
        self.db.row_factory = sqlite3.Row
        self.check_schema()
    def check_schema(self):
        for t, cols in REQUIRED_COLS.items():
            have = {r["name"] for r in self.db.execute("pragma table_info(%s)" % t)}
            have.add("rowid")
            if not cols <= have:
                raise RelayError("schema-break", "table %s missing columns %s" % (t, sorted(cols - have)))
    def names(self):
        """Saved contact names from the archive's contacts table (imported from ContactsV2.sqlite). Cached."""
        if not hasattr(self, "_names"):
            m = {}
            for r in self.db.execute("select jid, phone, full_name, first_name, last_name, business_name, lid from contacts where deleted_at is null"
                                     if "deleted_at" in {c["name"] for c in self.db.execute("pragma table_info(contacts)")} else
                                     "select jid, phone, full_name, first_name, last_name, business_name, lid from contacts"):
                nm = one_line(r["full_name"] or " ".join(x for x in (r["first_name"], r["last_name"]) if x) or r["business_name"], 80)
                if not nm:
                    continue
                for k in (r["jid"], "%s@s.whatsapp.net" % re.sub(r"\D", "", r["phone"] or "") if r["phone"] else None):
                    if k: m[k.lower()] = nm
                if r["lid"]:
                    m["lid:" + r["lid"].split("@")[0]] = nm
            self._names = m
        return self._names
    def label(self, jid):
        """Saved contact name, else the raw number/identifier (never a WhatsApp push name)."""
        if not jid:
            return ""
        n = self.names()
        nm = n.get(jid.lower()) or (n.get("lid:" + jid.split("@")[0]) if jid.endswith("@lid") else None)
        if nm:
            return nm
        user = jid.split("@")[0]
        return "+" + user if jid.endswith("@s.whatsapp.net") else user
    def decorate(self, d):
        """Display labels only. event_id / item keys are untouched, so dedup is unaffected."""
        if not d["chat_jid"].endswith("@g.us") and "@newsletter" not in d["chat_jid"]:
            d["cname"] = self.label(d["chat_jid"])
        if not d["from_me"]:
            d["sender_name"] = self.label(d["sender_jid"] or d["chat_jid"])
        return d
    def state(self, k):
        r = self.db.execute("select value from sync_state where key=?", (k,)).fetchone()
        return r["value"] if r else None
    def count(self):
        return self.db.execute("select count(*) from messages").fetchone()[0]
    def max_rowid(self):
        return self.db.execute("select coalesce(max(rowid),0) from messages").fetchone()[0]

KIND_SQL = ("coalesce(c.kind, case when m.chat_jid like '%@g.us' then 'group' when m.chat_jid like '%@newsletter' then 'newsletter' "
            "when m.chat_jid like 'status@%' then 'status' else 'dm' end)")
ITEM_COLS = ("m.rowid as rid, m.event_id, m.chat_jid, coalesce(nullif(c.name,''),nullif(m.chat_name,''),m.chat_jid) as cname, "
             "m.sender_jid, m.sender_name, m.ts, m.from_me, m.text, m.raw_type, m.message_type, m.media_type, m.media_title, m.media_path")


# ---------- relay ----------
PROBLEMS = (
    (("stale-sync", "import-hang", "reader", "source-missing"), "Forwardist can't read your chats right now."),
    (("disk",), "This Mac is almost out of space, so Forwardist has stopped for now."),
    (("source-identity",), "The chats on this Mac look like a different account, so Forwardist stopped to be safe."),
    (("auth",), "Forwardist needs you to sign in to Google again."),
    (("smtp",), "Forwardist couldn't reach Gmail."),
)
def plain_problem(kind):
    for kinds, text in PROBLEMS:
        if any(kind.startswith(k) for k in kinds): return text
    return "Forwardist has stopped and needs a look."

class Relay:
    def __init__(self, cfg, get_password=None, smtp_factory=None, notify=None, hooks=None, now=None):
        global SENSITIVE_ON
        self.cfg = cfg
        SENSITIVE_ON = bool(cfg.get("redact_sensitive", True))
        self.get_password = get_password or (lambda account: keychain_password(account, self.cfg))
        self.smtp_factory = smtp_factory or default_transport
        self.notify = notify or mac_notify
        self.hooks = hooks or {}
        self.now = now or time.time
        self.ledger = Ledger(cfg["ledger"])

    # -- logging (operational only: never message content) --
    def log(self, msg):
        secure_file(self.cfg["log"])
        with open(self.cfg["log"], "a") as f:
            f.write("%s %s\n" % (iso(self.now()), msg))

    # -- discovery --
    def _new_items(self, arc, min_rowid_excl, cutoff_ts):
        scope = self.cfg["scope"]
        q = ("select %s, %s as kind from messages m left join chats c on c.jid=m.chat_jid "
             "where m.rowid>? and m.deleted_at is null and coalesce(m.message_type,'') not in (%s) "
             "and %s in (%s) %s order by m.rowid") % (
            ITEM_COLS, KIND_SQL, ",".join("?" * len(SKIP_TYPES)), KIND_SQL, ",".join("?" * len(scope)),
            "and m.ts>=?" if cutoff_ts is not None else "")
        args = [min_rowid_excl, *SKIP_TYPES, *scope] + ([cutoff_ts] if cutoff_ts is not None else [])
        for r in arc.db.execute(q, args):
            d = dict(r); d["kind"] = "msg"; d["key"] = d["event_id"] + "#0"
            yield arc.decorate(d)

    def _followups(self, arc, led):
        """Edits (new message_revisions rows) and deletions of messages we already delivered."""
        out = []
        rev_wm = int(led.meta("rev_wm", "0"))
        rows = arc.db.execute("select id, event_id, recorded_at from message_revisions where id>? order by id", (rev_wm,)).fetchall()
        for rv in rows:
            base = led.db.execute("select created_at from items where item_key=?", (rv["event_id"] + "#0",)).fetchone()
            if not base or base["created_at"] >= rv["recorded_at"]:
                continue   # never delivered, or the delivered text already includes this revision
            r = arc.db.execute("select %s from messages m left join chats c on c.jid=m.chat_jid where m.event_id=?" % ITEM_COLS,
                               (rv["event_id"],)).fetchone()
            if r:
                d = dict(r); d.update(kind="edit", key="%s#e%d" % (rv["event_id"], rv["id"])); out.append(arc.decorate(d))
        new_rev_wm = rows[-1]["id"] if rows else rev_wm
        for r in arc.db.execute("select %s, m.deleted_at from messages m left join chats c on c.jid=m.chat_jid where m.deleted_at is not null" % ITEM_COLS):
            if led.db.execute("select 1 from items where item_key=?", (r["event_id"] + "#0",)).fetchone():
                d = dict(r); d.update(kind="del", key=r["event_id"] + "#del"); out.append(arc.decorate(d))
        return out, new_rev_wm

    def discover(self, arc, commit=True, first_run_cutoff=None, force=False):
        """Stage every unseen item durably, then flush ready chats into persisted pending batches.
        Returns [(batch, items)] created now. Staging is what lets bursts coalesce into fewer emails."""
        led = self.ledger
        with led.txn(commit=commit):
            wm = int(led.meta("rowid_wm", "0"))
            seen = lambda k: led.db.execute("select 1 from items where item_key=?", (k,)).fetchone()
            start = led.meta("start_ts")
            cutoff = first_run_cutoff if first_run_cutoff is not None else int(start) if start else None
            items = [i for i in self._new_items(arc, wm, cutoff) if not seen(i["key"])]
            fups, new_rev_wm = self._followups(arc, led)
            items += [i for i in fups if not seen(i["key"])]
            for i in items:
                led.db.execute("insert into items(item_key,event_id,kind,chat_jid,batch_id,state,created_at,payload) values(?,?,?,?,NULL,'staged',?,?)",
                               (i["key"], i["event_id"], i["kind"], i["chat_jid"], int(self.now()), json.dumps(i)))
            made = self._flush(led, force)
            led.set_meta("rowid_wm", arc.max_rowid()); led.set_meta("rev_wm", new_rev_wm)
        return made

    def _flush(self, led, force):
        rows = led.db.execute("select item_key, chat_jid, created_at, payload from items where state='staged' order by rowid").fetchall()
        by = {}
        for r in rows:
            by.setdefault(r["chat_jid"], []).append(r)
        now, made, cfg = self.now(), [], self.cfg
        if cfg["digest_interval_s"]:
            # digest mode: at most one email per window, holding every chat's new messages
            if not rows or not (force or now - float(led.meta("last_digest_flush", "0")) >= cfg["digest_interval_s"]):
                return []
            its = [json.loads(r["payload"]) for r in rows]
            its = [i for lst in group_by_chat(its) for i in sorted(lst, key=lambda x: (x["ts"], x.get("rid", 0)))]
            chunk, size = [], 0
            for it in its:
                s_ = len(render_item(it))
                if chunk and (len(chunk) >= cfg["digest_max_items"] or size + s_ > cfg["digest_max_chars"]):
                    made.append(self._persist_batch(led, "digest", chunk)); chunk, size = [], 0
                chunk.append(it); size += s_
            if chunk:
                made.append(self._persist_batch(led, "digest", chunk))
            led.set_meta("last_digest_flush", int(now))
            return made
        for jid, lst in by.items():
            oldest, newest = min(r["created_at"] for r in lst), max(r["created_at"] for r in lst)
            if not (force or len(lst) >= cfg["batch_max_items"] or now - newest >= cfg["idle_flush_s"] or now - oldest >= cfg["max_hold_s"]):
                continue
            its = sorted((json.loads(r["payload"]) for r in lst), key=lambda x: (x["ts"], x.get("rid", 0)))
            chunk, size = [], 0
            for it in its:
                s_ = len(render_item(it))
                if chunk and (len(chunk) >= cfg["batch_max_items"] or size + s_ > cfg["batch_max_chars"]):
                    made.append(self._persist_batch(led, jid, chunk)); chunk, size = [], 0
                chunk.append(it); size += s_
            if chunk:
                made.append(self._persist_batch(led, jid, chunk))
        return made

    def _persist_batch(self, led, jid, chunk):
        bid = uuid.uuid4().hex[:12]
        b = dict(batch_id=bid, chat_jid=jid, first_ts=min(i["ts"] for i in chunk), last_ts=max(i["ts"] for i in chunk))
        body = render_batch(b, chunk)
        subj = subject_of(bid, chunk)
        jid = jid if len({i["chat_jid"] for i in chunk}) == 1 else "digest"
        led.db.execute("insert into batches(batch_id,chat_jid,subject,message_id,body,first_ts,last_ts,n_items,state,created_at) "
                       "values(?,?,?,?,?,?,?,?,'pending', ?)",
                       (bid, jid, subj, "<%s@forwardist.local>" % bid, body, b["first_ts"], b["last_ts"], len(chunk), int(self.now())))
        for i in chunk:
            led.db.execute("update items set batch_id=?, state='pending', payload=NULL where item_key=?", (bid, i["key"]))
        return b, chunk

    def dest(self):
        d = self.cfg.get("dest")
        if not d or not EMAIL_RE.match(d):
            raise RelayError("config", "no valid destination address configured")
        return d

    def build_email(self, row, account):
        m = EmailMessage()
        m["From"], m["To"], m["Subject"], m["Message-ID"] = account, self.dest(), clean(row["subject"]).replace("\n", " "), row["message_id"]
        m["X-Forwardist-Batch"] = row["batch_id"]
        m.set_content(row["body"], charset="utf-8")
        return m

    def _smtp_send(self, msg, account, password, session=None):
        s = session or self.smtp_factory(self.cfg)
        try:
            if session is None:
                s.login(account, password)
            code, _ = s.mail(account)
            if code != 250: raise smtplib.SMTPSenderRefused(code, b"", account)
            dest = self.dest()
            if msg["To"] != dest: raise RelayError("config", "refusing to send to an address other than the configured destination")
            code, resp = s.rcpt(dest)
            if code not in (250, 251): raise smtplib.SMTPRecipientsRefused({dest: (code, resp)})
            code, resp = s.data(msg.as_bytes(policy=msg.policy.clone(linesep="\r\n")))   # SMTP requires CRLF; bytes are not converted by smtplib
            if code != 250: raise smtplib.SMTPDataError(code, resp)
            return "%s %s" % (code, resp.decode("utf-8", "replace") if isinstance(resp, bytes) else resp)
        finally:
            if session is None:
                with contextlib.suppress(Exception): s.quit()

    def relabel_pending(self, arc):
        """Re-render never-attempted batches so display labels use current saved contact names (bodies are otherwise frozen)."""
        led = self.ledger
        for b in led.db.execute("select * from batches where state='pending' and attempts=0").fetchall():
            keys = led.db.execute("select item_key, event_id, kind from items where batch_id=? order by rowid", (b["batch_id"],)).fetchall()
            if any(k["kind"] != "msg" for k in keys):
                continue
            items = []
            for k in keys:
                r = arc.db.execute("select %s, %s as kind from messages m left join chats c on c.jid=m.chat_jid where m.event_id=?" % (ITEM_COLS, KIND_SQL), (k["event_id"],)).fetchone()
                if not r:
                    items = None; break
                d = dict(r); d["kind"] = "msg"; items.append(arc.decorate(d))
            if not items:
                continue
            items.sort(key=lambda x: (x["ts"], x["rid"]))
            bb = dict(batch_id=b["batch_id"], first_ts=min(i["ts"] for i in items), last_ts=max(i["ts"] for i in items))
            led.db.execute("update batches set body=?, subject=? where batch_id=?",
                           (render_batch(bb, items), subject_of(b["batch_id"], items), b["batch_id"]))

    def send_pending(self):
        led, acct = self.ledger, self.cfg["account"]
        rows = led.db.execute("select * from batches where state in ('pending','sending') order by created_at, batch_id").fetchall()
        if not rows:
            return 0
        pw = self.get_password(acct)
        sent = 0
        try:
            session = self.smtp_factory(self.cfg); session.login(acct, pw)
        except smtplib.SMTPAuthenticationError as e:
            raise RelayError("auth", "SMTP authentication rejected")
        except (smtplib.SMTPException, OSError) as e:
            raise RelayError("smtp", "SMTP failure: %s" % type(e).__name__)
        try:
            return self._send_rows(rows, acct, pw, session)
        finally:
            with contextlib.suppress(Exception): session.quit()

    def _send_rows(self, rows, acct, pw, session):
        led = self.ledger; sent = 0; t0 = time.time()
        used = led.db.execute("select count(*) from batches where sent_at>?", (int(self.now()) - 3600,)).fetchone()[0]
        used_day = led.db.execute("select count(*) from batches where sent_at>?", (int(self.now()) - 86400,)).fetchone()[0]
        for r in rows:
            if used_day + sent >= self.cfg["max_emails_per_day"]:
                self.log("daily email cap (%d/24h) reached; %d batches wait" % (self.cfg["max_emails_per_day"], len(rows) - sent))
                if led.meta("day_cap_notified") != time.strftime("%Y-%m-%d", time.localtime(self.now())):
                    led.set_meta("day_cap_notified", time.strftime("%Y-%m-%d", time.localtime(self.now())))
                    self.notify("Forwardist", "daily email cap reached; messages are queued, not lost")
                break
            if used + sent >= self.cfg["max_emails_per_hour"] and r["state"] == "pending":
                self.log("hourly email budget (%d) reached; %d batches wait" % (self.cfg["max_emails_per_hour"], len(rows) - sent)); break
            if time.time() - t0 > self.cfg["run_timeout_s"] * 0.6:
                break   # soft stop between emails so the hard timeout never interrupts one mid-send (avoids duplicates)
            # 'sending' left over from a crash: resend with the SAME Message-ID (possible duplicate, never a loss)
            led.db.execute("update batches set state='sending', attempts=attempts+1 where batch_id=?", (r["batch_id"],))
            try:
                resp = self._smtp_send(self.build_email(r, acct), acct, pw, session)
            except (smtplib.SMTPAuthenticationError,) as e:
                led.db.execute("update batches set state='pending', last_error=? where batch_id=?", ("auth: %s" % e.smtp_code, r["batch_id"]))
                raise RelayError("auth", "SMTP authentication rejected")
            except (smtplib.SMTPException, OSError) as e:
                led.db.execute("update batches set state='pending', last_error=? where batch_id=?", (type(e).__name__, r["batch_id"]))
                raise RelayError("smtp", "SMTP failure: %s" % type(e).__name__)
            if "crash_after_send" in self.hooks:
                self.hooks["crash_after_send"]()
            with led.txn():
                led.db.execute("update batches set state='sent', sent_at=?, smtp_response=?, last_error=null where batch_id=?",
                               (int(self.now()), resp, r["batch_id"]))
                led.db.execute("update items set state='sent' where batch_id=?", (r["batch_id"],))
            sent += 1
        return sent

    # -- alerts --
    def alert(self, kind, text):
        self.log("ALERT %s: %s" % (kind, text))
        self.ledger.set_meta("last_error", "%s|%s|%d" % (kind, text, self.now()))
        led = self.ledger
        row = led.db.execute("select last_sent from alerts where key=?", (kind,)).fetchone()
        if row and self.now() - row["last_sent"] < self.cfg["alert_interval_s"]:
            return
        led.db.execute("insert into alerts values(?,?) on conflict(key) do update set last_sent=excluded.last_sent", (kind, int(self.now())))
        plain = plain_problem(kind)
        self.notify("Forwardist", plain)
        if kind in ("smtp", "auth") or not self.cfg["account"] or not self.cfg.get("dest"):
            return   # email alert impossible/pointless; notification + log only
        try:
            m = EmailMessage()
            m["From"], m["To"], m["Subject"] = self.cfg["account"], self.dest(), "[Forwardist] Needs a look"
            m.set_content("%s\n\nOpen Forwardist on the Mac to see what to do. Nothing is lost: messages wait and go out once this is fixed.\n\n"
                          "None of your messages are in this email.\n\nDetails for support: %s: %s\n" % (plain, kind, clean(text, 200)))
            self._smtp_send(m, self.cfg["account"], self.get_password(self.cfg["account"]))
        except Exception as e:
            self.log("alert email failed: %s" % type(e).__name__)

    # -- checks --
    def check_source(self, arc):
        led = self.ledger
        last = arc.state("last_import_at")
        try:
            age = self.now() - dt.datetime.strptime(last[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc).timestamp()
        except Exception:
            raise RelayError("stale-sync", "archive has no valid last_import_at")
        last_s = float(led.meta("import_last_s", "0") or 0)
        limit = self.cfg["max_sync_age_s"] + (self.import_gap(last_s) - self.cfg["import_interval_s"]) + 2 * last_s
        if age > limit:
            raise RelayError("stale-sync", "archive last refreshed %d min ago (limit %d)" % (age // 60, limit // 60))
        if led.meta("last_seen_import") != last:
            led.set_meta("last_seen_import", last); led.set_meta("hang_kills", 0)     # an import completed: hang streak over
        ident = arc.state("merge_source_store_identity") or ""
        known = led.meta("store_identity")
        if known and ident != known:
            raise RelayError("source-identity", "WhatsApp source store/account changed; verify then run: relay.py ack-source")
        prior = int(led.meta("msg_count", "0")); cur = arc.count()
        if prior and cur < prior * 0.9:
            raise RelayError("implausible", "archive message count dropped %d -> %d" % (prior, cur))
        return ident, cur

    def check_reader(self):
        w = self.cfg.get("reader")
        if not w: return
        r = subprocess.run([w, "--version"], capture_output=True, text=True, timeout=20)
        if r.returncode != 0 or r.stdout.strip() != READER_VERSION:
            raise RelayError("reader-version", "expected reader %s, got %r" % (READER_VERSION, r.stdout.strip()))
        if sys.platform == "darwin":
            c = subprocess.run(["/usr/bin/codesign", "-dv", w], capture_output=True, text=True)
            if "TeamIdentifier=FWJYW4S8P8" not in c.stderr:
                raise RelayError("reader-signature", "the reader is not the expected signed release")

    def import_running(self):
        r = subprocess.run(["/usr/bin/pgrep", "-f", re.escape(self.cfg["reader"])], capture_output=True, text=True)
        return bool(r.stdout.split())

    def archive_touched(self):
        """When the reader last wrote to the archive (real clock; 0 if there is none)."""
        a = self.cfg["archive"]; t = 0
        for q in (a, a + "-wal", a + "-shm"):
            try: t = max(t, os.path.getmtime(q))
            except OSError: pass
        return t

    def import_gap(self, last_s=None):
        """Rest between imports. The reader re-reads the whole history every time, so a large one can
        take many minutes; resting three times as long keeps it to about a quarter of the Mac's time."""
        if last_s is None: last_s = float(self.ledger.meta("import_last_s", "0") or 0)
        return max(self.cfg["import_interval_s"], min(3 * last_s, 3600))

    def schedule_import(self, running):
        """Start the reader when it is due. launchd starts it once at load and hourly as a fallback."""
        led, now = self.ledger, time.time()
        started = float(led.meta("import_started", "0") or 0)
        if running:
            if not started: led.set_meta("import_started", int(now))
            return
        if started:
            end = max(self.archive_touched(), started)
            led.set_meta("import_last_s", int(end - started)); led.set_meta("import_ended", int(end)); led.set_meta("import_started", 0)
        ended = float(led.meta("import_ended", "0") or 0) or self.archive_touched()
        if not ended or now - ended < self.import_gap(): return
        if now - float(led.meta("import_kicked", "0") or 0) < self.cfg["import_interval_s"]: return
        led.set_meta("import_kicked", int(now)); led.set_meta("import_started", int(now))
        self.start_import()

    def start_import(self):
        if not os.path.exists("/bin/launchctl"): return
        r = subprocess.run(["/bin/launchctl", "kickstart", "gui/%d/%s" % (os.getuid(), AGENTS[0])], capture_output=True)
        if r.returncode != 0:
            r = subprocess.run(["/bin/launchctl", "start", AGENTS[0]], capture_output=True)
        if r.returncode != 0:
            self.ledger.set_meta("import_started", 0)
            self.log("could not start the reader (launchctl %d); the hourly fallback still runs" % r.returncode)

    def stop_reader(self, pid, grace=5):
        """Ask first, so a reader that knows how can tidy up after itself; force it only if it will not go."""
        try: os.kill(pid, signal.SIGTERM)
        except OSError: return
        end = time.time() + grace
        while time.time() < end:
            try: os.kill(pid, 0)
            except OSError: return
            time.sleep(0.2)
        with contextlib.suppress(OSError): os.kill(pid, signal.SIGKILL)
        time.sleep(0.5)

    def sweep_snapshots(self, just_stopped=False):
        """The reader copies the chat database (hundreds of MB) into a scratch folder for each read and
        deletes it when done. A reader that is stopped or crashes never gets to delete it, and a few of
        those fill a disk. Clear what is left behind, only while no read is running.
        - our own scratch folder holds nothing else: anything in it older than two minutes goes
          (everything, right after we stopped a reader ourselves);
        - the shared temp folder, where versions before 1.1 put theirs: only after an hour, since
          another tool on this Mac may be using the same reader there."""
        if self.import_running(): return 0
        roots = [(self.cfg["tmp"], 0 if just_stopped else 120)]
        shared = {os.environ.get("TMPDIR", ""), tempfile.gettempdir()}
        with contextlib.suppress(Exception):
            if os.path.exists("/usr/bin/getconf"):
                shared.add(subprocess.run(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, timeout=10).stdout.strip())
        mine = os.path.realpath(self.cfg["tmp"])
        roots += [(r, 3600) for r in sorted(filter(None, shared)) if os.path.realpath(r) != mine]
        removed = freed = 0
        for root, min_age in roots:
            for d in glob.glob(os.path.join(glob.escape(root), "wacrawl-desktop-*")):
                try:
                    st = os.lstat(d)
                    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or time.time() - st.st_mtime < min_age: continue
                    size = sum(os.lstat(os.path.join(a, f)).st_size for a, _, fs in os.walk(d) for f in fs)
                    shutil.rmtree(d, ignore_errors=True)
                    if not os.path.exists(d): removed += 1; freed += size
                except OSError: pass
        if removed: self.log("cleared %d leftover reader folder(s), %d MB" % (removed, freed // 2 ** 20))
        return removed

    def watchdog_import(self):
        """Kill a wacrawl import stuck on a TCC prompt/hang; launchd relaunches it next interval."""
        r = subprocess.run(["/usr/bin/pgrep", "-f", re.escape(self.cfg["reader"])], capture_output=True, text=True)
        for pid in r.stdout.split():
            e = subprocess.run(["/bin/ps", "-o", "etime=", "-p", pid], capture_output=True, text=True).stdout.strip()
            parts = [int(x) for x in re.split(r"[-:]", e) if x.isdigit()]
            secs = sum(v * m for v, m in zip(reversed(parts), (1, 60, 3600, 86400)))
            if secs > self.cfg["max_import_runtime_s"]:
                # A big chat history can honestly take this long; killing it throws the work away and the
                # next try takes just as long. Only a reader that has stopped writing is hung.
                if secs < self.cfg["import_hard_cap_s"] and time.time() - self.archive_touched() < self.cfg["import_stall_s"]:
                    continue
                self.stop_reader(int(pid))
                self.sweep_snapshots(just_stopped=True)
                n = int(self.ledger.meta("hang_kills", "0")) + 1
                self.ledger.set_meta("hang_kills", n)
                self.log("import ran %d min; killed (%d in a row); launchd retries next interval" % (secs // 60, n))
                if n >= self.cfg["hang_alert_after"]:
                    raise RelayError("import-hang", "the reader's import hung and was killed %d times in a row" % n)

    # -- main entry --
    def run(self, dry=False, reveal=False, out=sys.stdout, preview_days=None):
        self.preview_days = preview_days
        cfg, led = self.cfg, self.ledger
        lockf = open(cfg["ledger"] + ".lock", "w"); os.chmod(cfg["ledger"] + ".lock", 0o600)
        try:
            fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.log("another instance running; exit"); return 0
        try:
            return self._run(dry, reveal, out)
        except RelayError as e:
            self.alert(e.kind, str(e)); return 2
        finally:
            lockf.close()

    def _run(self, dry, reveal, out):
        cfg, led = self.cfg, self.ledger
        if not dry and not (cfg["account"] and cfg.get("dest")):
            raise RelayError("config", "no sender/destination chosen (run: relay.py init --account ... --dest ...)")
        if cfg.get("reader"):
            self.watchdog_import()
            running = self.import_running()
            if not dry:
                if not running: self.sweep_snapshots()
                self.schedule_import(running)
            if running:
                # Observed: opening the live archive while wacrawl imports stalls the import (busy loop). Never touch it then.
                self.log("reader import in progress; skipping this run"); return 0
        self.check_reader()
        if not dry:
            try: free = shutil.disk_usage(os.path.dirname(cfg["ledger"])).free
            except OSError: free = None
            if free is not None and free < cfg["min_free_bytes"]:
                raise RelayError("disk", "only %d MB free on this Mac" % (free // 2 ** 20))
        arc = Archive(cfg["archive"])
        stale = None
        try:
            ident, cur = self.check_source(arc)
        except RelayError as e:
            if e.kind != "stale-sync":
                raise
            stale = e
        first = None
        if stale is None and not led.meta("initialized"):
            if not (dry and self.preview_days is not None):
                raise RelayError("config", "not initialised (run: relay.py init)")
            first = None if self.preview_days == 0 else int(self.now()) - self.preview_days * 86400
            if self.preview_days == 0:
                print("preview: start-from-now would queue 0 existing items", file=out); return 0
        made = []
        if stale is None:
            made = self.discover(arc, commit=not dry, first_run_cutoff=first, force=dry)
            if not dry:
                led.set_meta("msg_count", cur); led.set_meta("store_identity", ident)
        if dry:
            self.print_dry(made, reveal, out, led)
            return 0
        if led.meta("enabled") != "1":
            self.log("delivery disabled; %d new items queued, nothing sent" % sum(len(i) for _, i in made))
            if stale: raise stale
            return 0
        if stale is None:
            self.relabel_pending(arc)
        n = self.send_pending()
        led.set_meta("last_run_ok", int(self.now()))
        self.forget_old_sent()
        if stale:
            raise stale     # pending batches were retried; no NEW content is trusted from a stale archive
        if led.meta("last_error"):
            self.log("recovered after previous error"); led.db.execute("delete from meta where key='last_error'")
        self.log("run ok: %d new batches, %d sent" % (len(made), n))
        return 0

    def forget_old_sent(self):
        """Erase the text of emails that were sent more than keep_sent_days ago (delivery records stay)."""
        days = int(self.cfg.get("keep_sent_days") or 0)
        if days <= 0:
            return 0
        cut = int(self.now()) - days * 86400
        n = self.ledger.db.execute("update batches set body='' where state='sent' and sent_at<? and body!=''", (cut,)).rowcount
        if n:
            self.log("erased the text of %d sent emails older than %d days" % (n, days))
        return n

    def print_dry(self, made, reveal, out, led):
        total = sum(len(i) for _, i in made)
        pend = led.db.execute("select count(*) from batches where state in ('pending','sending')").fetchone()[0]
        print("DRY RUN (nothing sent, nothing saved). %s. To: %s From: %s" % ("REVEALED" if reveal else "redacted", self.cfg.get("dest"), self.cfg["account"]), file=out)
        print("new items: %d in %d emails; already-queued unsent batches: %d" % (total, len(made), pend), file=out)
        by = {}
        for b, items in made:
            by.setdefault(items[0]["chat_jid"], [0, 0]); by[items[0]["chat_jid"]][0] += len(items); by[items[0]["chat_jid"]][1] += 1
        print("chats with new items: %d" % len(by), file=out)
        for b, items in made[:3]:
            print("\n--- proposed email ---\nSubject: %s\n\n%s" % (
                subject_of(b["batch_id"], items, redact=not reveal),
                "\n".join(render_batch(b, items, redact=not reveal).split("\n")[:24])), file=out)

    # -- init: choose backfill explicitly, queue (not send) --
    def init(self, account, backfill_days, dest=None):
        arc = Archive(self.cfg["archive"])
        cutoff = None if backfill_days == 0 else int(self.now()) - backfill_days * 86400
        led = self.ledger
        if led.meta("initialized"):
            raise RelayError("config", "already initialised; delete the ledger to start over")
        self.cfg["account"] = account
        if dest: self.cfg["dest"] = dest
        if backfill_days == 0:
            # start from now: mark everything currently in the archive as seen
            with led.txn():
                led.set_meta("rowid_wm", arc.max_rowid()); led.set_meta("rev_wm", arc.db.execute("select coalesce(max(id),0) from message_revisions").fetchone()[0])
                # ...and by time as well: the archive may be older than this moment (setup spread
                # over a day, say), and what arrived in between is not "new" to the user
                led.set_meta("start_ts", int(self.now()))
        else:
            self.discover(arc, commit=True, first_run_cutoff=cutoff, force=True)
        led.set_meta("initialized", 1); led.set_meta("enabled", 0)
        led.set_meta("store_identity", arc.state("merge_source_store_identity") or ""); led.set_meta("msg_count", arc.count())
        self.log("init: account=%s backfill_days=%s" % (account, backfill_days))


# ---------- CLI ----------
def save_cfg(cfg):
    p = os.path.join(BASE, "config.json"); secure_file(p)
    with open(p, "w") as f: json.dump({k: cfg.get(k) for k in ("account", "dest", "auth", "scope", "backfill_days", "redact_sensitive", "keep_sent_days")}, f, indent=1)

def plist(label, args, interval, log, env=None):
    return plistlib.dumps({"Label": label, "ProgramArguments": args, "StartInterval": interval, "RunAtLoad": True,
                           "ProcessType": "Background", "Nice": 10, "LowPriorityIO": True, "StandardOutPath": log, "StandardErrorPath": log,
                           "EnvironmentVariables": dict({"PATH": "/usr/bin:/bin"}, **(env or {})),
                           "AssociatedBundleIdentifiers": [BUNDLE_ID]})

AGENTS = ("local.forwardist.import", "local.forwardist.send")
BUNDLE_ID = "studio.geffen.forwardist"

def sender_command():
    """How launchd starts the sender. macOS names a background item after the program it
    starts, so go through a small launcher called Forwardist rather than a bare python3."""
    py = sys.executable or "/usr/bin/python3"
    path = os.path.join(BASE, "bin", "Forwardist")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w") as f: f.write("#!/bin/sh\nexec %s %s \"$@\"\n" % (shlex.quote(py), shlex.quote(SELF)))
        os.chmod(path + ".tmp", 0o700); os.replace(path + ".tmp", path)
        return [path, "run"]
    except OSError:
        return [py, SELF, "run"]

def store_password(acct, pw):
    """Store the Gmail app password in the login Keychain without putting it on any command line."""
    pw = re.sub(r"\s+", "", pw or "").lower()
    if not re.fullmatch(r"[a-z]{16}", pw):
        raise RelayError("auth", "a Google app password is 16 letters (spaces are fine)")
    if not EMAIL_RE.match(acct or "") or '"' in acct:
        raise RelayError("config", "invalid account")
    _keychain_write(KEYCHAIN_SERVICE, acct, pw)

def store_google_token(acct, token):
    """Store the Google sign-in (refresh token) in the login Keychain, never on a command line."""
    token = (token or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._/\-]{20,1024}", token):
        raise RelayError("auth", "Google sign-in looks wrong. Please sign in again")
    if not EMAIL_RE.match(acct or "") or '"' in acct:
        raise RelayError("config", "invalid account")
    _keychain_write(GOOGLE_SERVICE, acct, token)

def saved_google_account(run=None):
    """The Gmail whose Google sign-in is saved on this Mac, if any."""
    run = run or (lambda args: subprocess.run(args, capture_output=True, text=True))
    r = run(["/usr/bin/security", "find-generic-password", "-s", GOOGLE_SERVICE])
    m = re.search(r'"acct"<blob>="([^"]+)"', (r.stdout or "") + (r.stderr or "")) if r.returncode == 0 else None
    return m.group(1) if m else None

def forget_other_google(keep, others, run=None, revoke=None):
    """After switching to another Gmail, the old sign-in must not linger: end it at Google and remove
    it from this Mac. Best effort; the new sign-in is already saved."""
    run = run or (lambda args: subprocess.run(args, capture_output=True, text=True))
    revoke = revoke or google_revoke
    gone = []
    for acct in dict.fromkeys(o for o in others if o):
        if acct.lower() == (keep or "").lower() or not EMAIL_RE.match(acct) or '"' in acct: continue
        t = run(["/usr/bin/security", "find-generic-password", "-s", GOOGLE_SERVICE, "-a", acct, "-w"])
        if t.returncode != 0: continue
        if t.stdout.strip():
            with contextlib.suppress(Exception): revoke(t.stdout.strip())
        if run(["/usr/bin/security", "delete-generic-password", "-s", GOOGLE_SERVICE, "-a", acct]).returncode == 0: gone.append(acct)
    return gone

def _keychain_write(service, acct, secret):
    cmd = 'add-generic-password -U -s %s -a "%s" -T /usr/bin/security -w %s\n' % (service, acct, secret)
    r = subprocess.run(["/usr/bin/security", "-i"], input=cmd, capture_output=True, text=True)
    if r.returncode != 0 or "error" in (r.stderr or "").lower():
        raise RelayError("auth", "could not save to Keychain")

def status_dict(r):
    led, cfg = r.ledger, r.cfg
    d = {"account": cfg.get("account"), "dest": cfg.get("dest"), "initialized": bool(led.meta("initialized")),
         "enabled": led.meta("enabled") == "1", "batches": {st: n for st, n in led.db.execute("select state, count(*) from batches group by 1")},
         "last_run_ok": int(led.meta("last_run_ok")) if led.meta("last_run_ok") else None,
         "last_error": led.meta("last_error"), "archive_last_import": None, "archive_error": None,
         "reader_present": bool(cfg.get("reader")) and os.path.exists(cfg["reader"]), "agents": {}, "keychain": False,
         "auth": "google" if uses_google(cfg) else "app-password"}
    d["disk_bytes"] = sum(os.path.getsize(p) for p in (cfg["archive"], cfg["archive"] + "-wal", cfg["ledger"], cfg["ledger"] + "-wal")
                          if os.path.exists(p))
    d["advanced"] = {"hide_codes": bool(cfg.get("redact_sensitive", True)), "groups": "group" in (cfg.get("scope") or []),
                     "keep_sent_days": int(cfg.get("keep_sent_days") or 0)}
    d["recent"] = [{"t": r_["t"], "n": r_["n_items"], "state": r_["state"]} for r_ in led.db.execute(
        "select coalesce(sent_at, created_at) as t, n_items, state from batches order by t desc limit 6")]
    last_s = float(led.meta("import_last_s", "0") or 0)
    d["cadence_s"] = int(r.import_gap(last_s) + last_s)
    d["import_running"] = bool(cfg.get("reader")) and sys.platform == "darwin" and r.import_running()
    if not d["import_running"]:   # never open the live archive while wacrawl imports (stalls the import)
        try:
            d["archive_last_import"] = Archive(cfg["archive"]).state("last_import_at")
        except Exception as e:
            d["archive_error"] = str(e)
    if sys.platform == "darwin":
        d["agents"] = {l.split(".")[-1]: subprocess.run(["/bin/launchctl", "list", l], capture_output=True).returncode == 0 for l in AGENTS}
        if cfg.get("account"):
            d["keychain"] = subprocess.run(["/usr/bin/security", "find-generic-password", "-s",
                                            GOOGLE_SERVICE if uses_google(cfg) else KEYCHAIN_SERVICE, "-a", cfg["account"]],
                                           capture_output=True).returncode == 0
    return d

def build_parser():
    ap = argparse.ArgumentParser(prog="relay.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("--account", required=True, help="sending Gmail address")
    p.add_argument("--dest", required=True, help="the only address emails are sent to")
    p.add_argument("--backfill-days", type=int, required=True, help="0 = start from now")
    p.add_argument("--scope", default="dm,group", help="comma list of: dm,group")
    p.add_argument("--auth", choices=["google", "app-password"], default="app-password")
    p = sub.add_parser("dry-run"); p.add_argument("--reveal", action="store_true")
    p.add_argument("--backfill-days", type=int, default=None, help="preview a first run before init")
    for n in ("run", "disable", "test-email", "ack-source", "install", "refresh-agents"): sub.add_parser(n)
    p = sub.add_parser("configure"); p.add_argument("--account", required=True); p.add_argument("--dest", required=True)
    p.add_argument("--auth", choices=["google", "app-password"], default=None)
    p = sub.add_parser("set-google-token"); p.add_argument("--account", required=True); p.add_argument("--stdin", action="store_true", required=True)
    p = sub.add_parser("advanced"); p.add_argument("--hide-codes", choices=["on", "off"]); p.add_argument("--groups", choices=["on", "off"])
    p.add_argument("--keep-sent-days", type=int, choices=[0, 7, 30, 90])
    p = sub.add_parser("set-password"); p.add_argument("--stdin", action="store_true", help="read the app password from stdin")
    p = sub.add_parser("enable"); p.add_argument("--yes", action="store_true", help="confirm without the interactive prompt")
    p = sub.add_parser("status"); p.add_argument("--json", action="store_true")
    p = sub.add_parser("reconcile"); p.add_argument("batch_id"); p.add_argument("--mark-sent", action="store_true")
    p = sub.add_parser("uninstall"); p.add_argument("--purge", action="store_true")
    return ap

def main(argv=None):
    os.umask(0o077)   # files created by any command are readable only by you
    a = build_parser().parse_args(argv)
    cfg = load_cfg()
    if a.cmd == "set-google-token":
        try:
            before = []
            with contextlib.suppress(Exception): before = [saved_google_account(), load_cfg().get("account")]
            store_google_token(a.account, sys.stdin.readline())
            with contextlib.suppress(Exception): forget_other_google(a.account, before)
        except RelayError as e:
            print("ERROR:", e, file=sys.stderr); return 2
        print("saved"); return 0
    if a.cmd == "set-password":
        acct = cfg["account"] or sys.exit("run init first")
        if a.stdin:
            try:
                store_password(acct, sys.stdin.readline())
            except RelayError as e:
                print("ERROR:", e, file=sys.stderr); return 2
            print("saved"); return 0
        print("Create an app password at https://myaccount.google.com/apppasswords (2-Step Verification required).\n"
              "Type it at the prompt below (not in chat).")
        return subprocess.call(["/usr/bin/security", "add-generic-password", "-s", KEYCHAIN_SERVICE, "-a", acct, "-T", "/usr/bin/security", "-U", "-w"])
    r = Relay(cfg)
    signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(RelayError("timeout", "run exceeded time limit")))
    signal.alarm(cfg["run_timeout_s"])
    try:
        if a.cmd == "init":
            for v, what in ((a.account, "--account"), (a.dest, "--dest")):
                if not EMAIL_RE.match(v): raise RelayError("config", "invalid email for %s" % what)
            cfg["scope"] = a.scope.split(","); cfg["auth"] = a.auth; r.cfg = cfg
            r.init(a.account, a.backfill_days, dest=a.dest); cfg["backfill_days"] = a.backfill_days; cfg["dest"] = a.dest; save_cfg(cfg)
            print("initialised; backfill queued but NOT sent. Next: set-password, test-email, dry-run, enable")
        elif a.cmd == "configure":
            for v, what in ((a.account, "--account"), (a.dest, "--dest")):
                if not EMAIL_RE.match(v): raise RelayError("config", "invalid email for %s" % what)
            cfg["account"], cfg["dest"] = a.account, a.dest
            if a.auth: cfg["auth"] = a.auth
            save_cfg(cfg); print("saved")
        elif a.cmd == "advanced":
            if a.hide_codes: cfg["redact_sensitive"] = a.hide_codes == "on"
            if a.groups: cfg["scope"] = ["dm", "group"] if a.groups == "on" else ["dm"]
            if a.keep_sent_days is not None: cfg["keep_sent_days"] = a.keep_sent_days
            save_cfg(cfg); r.cfg = cfg; r.forget_old_sent(); print("saved")
        elif a.cmd == "dry-run": return r.run(dry=True, reveal=a.reveal, preview_days=a.backfill_days)
        elif a.cmd == "run": return r.run()
        elif a.cmd == "enable":
            r.dest()
            if not a.yes:
                print("Enabling sends WhatsApp message content (incl. other people's, and groups) to %s via Gmail %s." % (r.dest(), cfg["account"]))
                if input("Type ENABLE to confirm: ") != "ENABLE": return 1
            if r.ledger.meta("start_ts") and not r.ledger.meta("turned_on"):
                r.ledger.set_meta("start_ts", int(time.time()))      # "start from now" means from turning on
            r.ledger.set_meta("turned_on", 1); r.ledger.set_meta("enabled", 1)
        elif a.cmd == "disable": r.ledger.set_meta("enabled", 0)
        elif a.cmd == "ack-source":
            arc = Archive(cfg["archive"]); r.ledger.set_meta("store_identity", arc.state("merge_source_store_identity") or ""); r.ledger.set_meta("msg_count", arc.count())
        elif a.cmd == "test-email":
            m = EmailMessage(); m["From"], m["To"], m["Subject"] = cfg["account"], r.dest(), "Forwardist test email"
            m.set_content("This is a test from Forwardist. If your assistant can see this email, everything is connected.\n\nIt has none of your messages in it.\n")
            try:
                print("accepted:", r._smtp_send(m, cfg["account"], r.get_password(cfg["account"])))
                if (r.ledger.meta("last_error") or "").startswith("auth|"):   # sending works again: clear the sign-in warning
                    with r.ledger.txn(): r.ledger.db.execute("delete from meta where key='last_error'")
            except smtplib.SMTPAuthenticationError:
                raise RelayError("auth", "Google sign-in expired or was removed. Sign in again" if uses_google(cfg)
                                 else "Gmail rejected the app password")
            except (smtplib.SMTPException, OSError) as e:
                raise RelayError("smtp", "SMTP failure: %s" % type(e).__name__)
        elif a.cmd == "reconcile":
            if a.mark_sent:
                with r.ledger.txn():
                    r.ledger.db.execute("update batches set state='sent', last_error='manually reconciled' where batch_id=?", (a.batch_id,))
                    r.ledger.db.execute("update items set state='sent' where batch_id=?", (a.batch_id,))
            print("run `relay.py run` to retry anything still pending")
        elif a.cmd == "status":
            if a.json: print(json.dumps(status_dict(r)))
            else: status(r)
        elif a.cmd == "install": install(cfg)
        elif a.cmd == "refresh-agents": install(cfg, only_changed=True)
        elif a.cmd == "uninstall": uninstall(cfg, a.purge)
    except RelayError as e:
        if a.cmd not in ("test-email", "init", "configure", "advanced"): r.alert(e.kind, str(e))
        print("ERROR:", e, file=sys.stderr); return 2
    return 0

def status(r):
    d = status_dict(r)
    print("account:", d["account"], "| enabled:", d["enabled"], "| dest:", d["dest"])
    for st, n in d["batches"].items(): print("  batches %-8s %d" % (st, n))
    print("last ok run:", iso(d["last_run_ok"]) if d["last_run_ok"] else "never")
    print("last error:", d["last_error"] or "none")
    print("archive last import:", d["archive_last_import"] or d["archive_error"])
    print("launchd:", ", ".join("%s=%s" % (k, "loaded" if v else "no") for k, v in d["agents"].items()))
    print("keychain item:", "present" if d["keychain"] else "missing")

def install(cfg, only_changed=False):
    la = os.path.join(HOME, "Library", "LaunchAgents"); os.makedirs(la, exist_ok=True)
    logd = os.path.join(BASE, "logs"); os.makedirs(logd, mode=0o700, exist_ok=True)
    specs = {AGENTS[0]: ([cfg["reader"], "--json", "--db", cfg["archive"], "import"], max(cfg["import_interval_s"], 3600), os.path.join(logd, "import.log"), {"TMPDIR": cfg["tmp"]}),
             AGENTS[1]: (sender_command(), cfg["send_interval_s"], os.path.join(logd, "send.log"), None)}
    os.makedirs(cfg["tmp"], mode=0o700, exist_ok=True)
    for label, (args, iv, log, env) in specs.items():
        path = os.path.join(la, label + ".plist"); want = plist(label, args, iv, log, env)
        if only_changed:
            try:
                if open(path, "rb").read() == want: continue      # already as it should be: leave the running job alone
            except OSError: continue                               # not turned on: nothing to refresh
        with open(path, "wb") as f: f.write(want)
        os.chmod(path, 0o600)
        subprocess.run(["/bin/launchctl", "bootout", "gui/%d/%s" % (os.getuid(), label)], capture_output=True)
        time.sleep(3)   # let launchd finish tearing the old job down (else bootstrap fails with EIO)
        subprocess.check_call(["/bin/launchctl", "bootstrap", "gui/%d" % os.getuid(), path])
    print("installed:", ", ".join(AGENTS))

def uninstall(cfg, purge):
    la = os.path.join(HOME, "Library", "LaunchAgents")
    for label in AGENTS:
        subprocess.run(["/bin/launchctl", "bootout", "gui/%d/%s" % (os.getuid(), label)], capture_output=True)
        with contextlib.suppress(FileNotFoundError): os.remove(os.path.join(la, label + ".plist"))
    shutil.rmtree(cfg["tmp"], ignore_errors=True)   # stopping a read half way leaves its copy of the chat database behind
    print("launchd agents removed. Manually: System Settings > Privacy & Security > Full Disk Access: remove 'Forwardist Reader'.")
    if purge:
        if cfg["account"]:
            if uses_google(cfg):   # tell Google to forget the permission too, then remove it from this Mac
                with contextlib.suppress(Exception): google_revoke(keychain_password(cfg["account"], cfg))
            for service in (GOOGLE_SERVICE, KEYCHAIN_SERVICE):
                subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", service, "-a", cfg["account"]], capture_output=True)
        for p in (cfg["ledger"], cfg["ledger"] + "-wal", cfg["ledger"] + "-shm", cfg["archive"], cfg["archive"] + "-wal", cfg["archive"] + "-shm"):
            with contextlib.suppress(FileNotFoundError): os.remove(p)
        print("ledger, archive and Keychain item deleted. Sent email cannot be recalled.")
        if not uses_google(cfg): print("Also revoke the app password at https://myaccount.google.com/apppasswords.")

if __name__ == "__main__":
    sys.exit(main())
