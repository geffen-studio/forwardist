"""Tests: fake reader archive + fake SMTP. No real WhatsApp data. Run: python3 -m unittest -v"""
import io, os, shutil, smtplib, sqlite3, tempfile, time, unittest, email, datetime as dt
import unittest.mock
from email import policy
import relay
from relay import Relay, RelayError
DEST = "assistant@example.com"

SCHEMA = """
create table messages(rowid integer primary key autoincrement, event_id text unique, chat_jid text, chat_name text,
 sender_jid text, sender_name text, ts integer, from_me integer, text text, raw_type integer, message_type text,
 media_type text, media_title text, deleted_at integer, media_path text);
create table chats(jid text primary key, kind text, name text);
create table message_revisions(id integer primary key autoincrement, event_id text, recorded_at integer, reason text);
create table sync_state(key text primary key, value text);
create table contacts(jid text primary key, phone text, full_name text, first_name text, last_name text, business_name text, lid text, deleted_at integer);
"""
NOW = 1_790_000_000

class FakeSMTP:
    """Records accepted mail. Class-level knobs simulate failures."""
    sent, fail, auth_fail, raw = [], None, False, []
    def __init__(self, cfg): pass
    def login(self, a, p):
        if FakeSMTP.auth_fail: raise smtplib.SMTPAuthenticationError(535, b"bad")
    def mail(self, a): return 250, b"ok"
    def rcpt(self, a):
        assert a == DEST
        return 250, b"ok"
    def data(self, raw):
        if FakeSMTP.fail: raise FakeSMTP.fail
        FakeSMTP.raw.append(raw); FakeSMTP.sent.append(email.message_from_bytes(raw, policy=policy.default)); return 250, b"2.0.0 OK queued"
    def quit(self): pass

class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); FakeSMTP.sent, FakeSMTP.fail, FakeSMTP.auth_fail = [], None, False
        self.arc_path = os.path.join(self.d, "arc.db")
        self.a = sqlite3.connect(self.arc_path, isolation_level=None); self.a.executescript(SCHEMA)
        self.set_sync(NOW - 60)
        self.a.execute("insert into sync_state values('merge_source_store_identity','store-A')")
        self.alerts = []
        self.cfg = dict(relay.DEFAULTS, account="sender@gmail.com", dest=DEST, archive=self.arc_path, reader=None,
                        ledger=os.path.join(self.d, "l.db"), idle_flush_s=0, max_hold_s=0, digest_interval_s=0, log=os.path.join(self.d, "log", "r.log"))
        self.clock = [NOW]
    def tearDown(self): shutil.rmtree(self.d, ignore_errors=True)
    def set_sync(self, epoch):
        t = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.a.execute("insert into sync_state values('last_import_at',?) on conflict(key) do update set value=excluded.value", (t,))
    def relay(self, **kw):
        return Relay(self.cfg, get_password=lambda a: "pw", smtp_factory=FakeSMTP, notify=lambda t, m: self.alerts.append(m),
                     now=lambda: self.clock[0], **kw)
    def chat(self, jid, kind="dm", name="Noam"):
        self.a.execute("insert or replace into chats values(?,?,?)", (jid, kind, name))
    def msg(self, eid, jid="1@s.whatsapp.net", text="hi", ts=NOW - 100, me=0, mt="text", sender="1@s.whatsapp.net", sname="Noam", media=None, title=None):
        self.a.execute("insert into messages(event_id,chat_jid,chat_name,sender_jid,sender_name,ts,from_me,text,raw_type,message_type,media_type,media_title) "
                       "values(?,?,?,?,?,?,?,?,0,?,?,?)", (eid, jid, sname, sender, sname, ts, me, text, mt, media, title))
    def go(self, r, enable=True):
        if enable: r.ledger.set_meta("enabled", 1)
        return r.run()
    def init(self, days=7, r=None, live_start=False):
        r = r or self.relay(); r.init("sender@gmail.com", days)
        # the fixtures stamp "new" messages a little before NOW; pretend it was turned on a day ago
        if days == 0 and not live_start: r.ledger.set_meta("start_ts", NOW - 86400)
        return r
    def content(self): return [m for m in FakeSMTP.sent if "Needs a look" not in m["Subject"]]
    def alerted(self, kind):   # the person is told in plain words; the kind is in the log
        return bool(self.alerts) and ("ALERT %s" % kind) in open(self.cfg["log"]).read()
    def bodies(self): return [m.get_content().replace("\r\n", "\n") for m in FakeSMTP.sent]

class TestContent(Base):
    def test_hebrew_mixed_emoji_and_group_sender(self):
        self.chat("1@s.whatsapp.net"); self.chat("g@g.us", "group", "משפחה 👨‍👩‍👧")
        self.msg("e1", text="שלום עולם! how are you? 🎉")
        self.msg("e2", jid="g@g.us", sender="9@lid", sname="רוני", text="שורה 1\nשורה 2", ts=NOW - 50)
        self.msg("e3", me=1, text="reply out", ts=NOW - 40)
        r = self.init(); self.assertEqual(self.go(r), 0)
        allb = "\n".join(self.bodies())
        for s in ("שלום עולם! how are you? 🎉", "IN | 9 <9@lid>", "    שורה 1\n    שורה 2", "OUT | me", "IN | +1 <1@s.whatsapp.net>"):
            self.assertIn(s, allb)
        subs = [m["Subject"] for m in FakeSMTP.sent]
        self.assertTrue(any("משפחה" in s for s in subs)); self.assertEqual({m["To"] for m in FakeSMTP.sent}, {DEST})
        self.assertEqual(len(FakeSMTP.sent), 2)                 # one email per chat

    def test_header_injection_and_media_markers(self):
        self.chat("1@s.whatsapp.net", name="Evil\r\nBcc: x@y.z")
        self.msg("e1", mt="image", media="image", text="", title="cap\x00tion")
        self.msg("e2", mt="reaction", text="👍", ts=NOW - 90)
        self.msg("e3", mt="type_66", text=None, ts=NOW - 80)
        r = self.init(); self.go(r)
        m = FakeSMTP.sent[0]; self.assertIsNone(m["Bcc"]); self.assertNotIn("\n", m["Subject"].replace("\r", ""))
        b = m.get_content().replace("\r\n", "\n")
        self.assertIn('[image not forwarded: "caption"]', b); self.assertIn("[reaction] 👍", b)
        self.assertIn("[unsupported message type: type_66]", b)

    def test_scope_excludes_newsletter_status_system(self):
        self.chat("n@newsletter", "newsletter"); self.chat("s@status", "status"); self.chat("1@s.whatsapp.net")
        self.msg("n", jid="n@newsletter"); self.msg("s", jid="s@status"); self.msg("sys", mt="system", text="x"); self.msg("ok")
        r = self.init(); self.go(r); self.assertEqual(len(FakeSMTP.sent), 1)
        self.assertNotIn("id=n\n", self.bodies()[0]); self.assertNotIn("id=sys", self.bodies()[0])

class TestDiscovery(Base):
    def test_same_timestamp_and_no_double_send(self):
        self.chat("1@s.whatsapp.net")
        for i in range(5): self.msg("t%d" % i, ts=NOW - 10)
        r = self.init(); self.go(r); b = self.bodies()[0]
        for i in range(5): self.assertIn("id=t%d\n" % i, b)
        self.go(r); self.assertEqual(len(FakeSMTP.sent), 1)     # rerun idempotent

    def test_delayed_arrival_older_timestamp_not_lost(self):
        self.chat("1@s.whatsapp.net"); self.msg("a", ts=NOW - 10)
        r = self.init(); self.go(r)
        self.msg("late", ts=NOW - 3600 * 5)                     # synced later, but timestamp is older than the last sent one
        self.go(r); self.assertIn("id=late", self.bodies()[-1]); self.assertEqual(len(FakeSMTP.sent), 2)

    def test_backfill_window_and_from_now(self):
        self.chat("1@s.whatsapp.net")
        self.msg("old", ts=NOW - 30 * 86400); self.msg("recent", ts=NOW - 86400)
        r = self.init(days=7); self.go(r); self.assertNotIn("id=old", "".join(self.bodies())); self.assertIn("id=recent", "".join(self.bodies()))
        FakeSMTP.sent.clear(); self.tearDown(); self.setUp()
        self.chat("1@s.whatsapp.net"); self.msg("old"); r = self.init(days=0); self.go(r)
        self.assertEqual(FakeSMTP.sent, []); self.msg("new"); self.go(r); self.assertEqual(len(FakeSMTP.sent), 1)

    def test_offline_hours_then_catch_up(self):
        self.chat("1@s.whatsapp.net"); r = self.init(days=0)
        self.set_sync(NOW - 6 * 3600); self.msg("x", ts=NOW - 5 * 3600)
        self.assertEqual(self.go(r), 2); self.assertEqual(self.content(), [])   # stale archive: no new content sent
        self.assertTrue(self.alerted("stale-sync"))
        self.set_sync(NOW - 30); self.assertEqual(self.go(r), 0); self.assertIn("id=x", self.bodies()[-1])

    def test_dry_run_writes_nothing(self):
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init(days=0); self.msg("b")
        out = io.StringIO(); r.run(dry=True, out=out)
        self.assertIn("new items: 1", out.getvalue()); self.assertNotIn("Noam", out.getvalue())
        self.assertEqual(r.ledger.db.execute("select count(*) from batches").fetchone()[0], 0)

    def test_wal_rows_visible(self):
        self.chat("1@s.whatsapp.net"); r = self.init(days=0)
        w = sqlite3.connect(self.arc_path, isolation_level=None); w.execute("pragma journal_mode=wal")
        w.execute("pragma wal_autocheckpoint=0")
        w.execute("insert into messages(event_id,chat_jid,ts,from_me,raw_type,message_type,text) values('walrow','1@s.whatsapp.net',%d,0,0,'text','in wal')" % (NOW - 5))
        self.assertGreater(os.path.getsize(self.arc_path + "-wal"), 0)
        main_only = sqlite3.connect(":memory:"); self.a.backup(main_only)   # sanity: connection sees it
        self.go(r); self.assertIn("id=walrow", self.bodies()[0])

class TestWalClean(Base):
    def test_wal_mode_archive_closed_cleanly_without_sidecars(self):
        self.a.execute("pragma journal_mode=wal"); self.chat("1@s.whatsapp.net"); self.msg("a")
        self.a.execute("pragma wal_checkpoint(truncate)"); self.a.close()
        for suf in ("-wal", "-shm"):
            if os.path.exists(self.arc_path + suf): os.remove(self.arc_path + suf)
        os.chmod(self.arc_path, 0o600)
        r = self.init(days=7); self.go(r); self.assertEqual(len(self.content()), 1)
        arc = relay.Archive(self.arc_path)
        with self.assertRaises(sqlite3.OperationalError): arc.db.execute("delete from messages")   # read-only in effect

class TestNames(Base):
    def test_saved_names_dm_group_and_fallback(self):
        self.a.execute("insert into contacts(jid,phone,full_name,lid) values('111@s.whatsapp.net','+111','רוני כהן','777@lid')")
        self.a.execute("insert into contacts(jid,phone,first_name,last_name) values('222@s.whatsapp.net','222','Ron','Levi')")
        self.chat("111@s.whatsapp.net", name="+111"); self.chat("333@s.whatsapp.net", name="+333"); self.chat("g@g.us", "group", "Team")
        self.msg("e1", jid="111@s.whatsapp.net", sender="111@s.whatsapp.net", sname="pushname")
        self.msg("e2", jid="333@s.whatsapp.net", sender="333@s.whatsapp.net", sname="push333", ts=NOW - 90)
        self.msg("e3", jid="g@g.us", sender="222@s.whatsapp.net", sname="pushron", ts=NOW - 80)
        self.msg("e4", jid="g@g.us", sender="777@lid", sname="x", ts=NOW - 70)      # LID mapped to saved contact
        self.msg("e5", jid="g@g.us", sender="888@lid", sname="y", ts=NOW - 60)      # unknown -> raw
        r = self.init(); self.go(r); allb = "\n".join(self.bodies()); subs = " ".join(m["Subject"] for m in FakeSMTP.sent)
        self.assertIn("רוני כהן", subs); self.assertIn("IN | רוני כהן <111@s.whatsapp.net> | id=e1", allb)
        self.assertIn("+333", subs); self.assertIn("IN | +333 <333@s.whatsapp.net> | id=e2", allb)
        self.assertIn("IN | Ron Levi <222@s.whatsapp.net> | id=e3", allb); self.assertIn("IN | רוני כהן <777@lid> | id=e4", allb)
        self.assertIn("IN | 888 <888@lid> | id=e5", allb); self.assertIn("chat: Team", allb); self.assertNotIn("pushname", allb)

class TestRelabel(Base):
    def test_pending_batch_picks_up_new_saved_name(self):
        self.chat("111@s.whatsapp.net", name="x"); self.msg("e1", jid="111@s.whatsapp.net", sender="111@s.whatsapp.net")
        r = self.init(days=7); self.assertIn("+111", r.ledger.db.execute("select body from batches").fetchone()[0])
        self.a.execute("insert into contacts(jid,phone,full_name) values('111@s.whatsapp.net','111','Noam Saved')")
        self.go(r); self.assertIn("Noam Saved", self.bodies()[0]); self.assertIn("id=e1", self.bodies()[0])

class TestVolume(Base):
    def test_burst_coalesces_into_one_email_after_idle(self):
        self.cfg.update(idle_flush_s=120, max_hold_s=600); self.chat("1@s.whatsapp.net"); r = self.init(days=0)
        self.msg("a"); self.go(r); self.assertEqual(self.content(), [])              # held: chat still active
        self.clock[0] += 60; self.msg("b"); self.go(r); self.assertEqual(self.content(), [])
        self.clock[0] += 130; self.go(r)                                              # idle 130s >= 120s
        self.assertEqual(len(self.content()), 1); self.assertIn("id=a", self.bodies()[0]); self.assertIn("id=b", self.bodies()[0])

    def test_max_hold_bounds_latency(self):
        self.cfg.update(idle_flush_s=120, max_hold_s=600); self.chat("1@s.whatsapp.net"); r = self.init(days=0)
        for i in range(12):
            self.msg("m%d" % i); self.go(r); self.clock[0] += 60                    # never idle
        self.assertGreaterEqual(len(self.content()), 1)

    def test_hourly_budget_defers_not_drops(self):
        self.cfg.update(max_emails_per_hour=3)
        for i in range(6):
            self.chat("%d@s.whatsapp.net" % i); self.msg("e%d" % i, jid="%d@s.whatsapp.net" % i)
        r = self.init(); self.go(r); self.assertEqual(len(self.content()), 3)
        self.go(r); self.assertEqual(len(self.content()), 3)                          # still capped
        self.clock[0] += 3700; self.go(r); self.assertEqual(len(self.content()), 6)   # window rolled: rest delivered

    def test_daily_cap_defers_not_drops(self):
        self.cfg.update(max_emails_per_hour=99, max_emails_per_day=2)
        for i in range(4):
            self.chat("%d@s.whatsapp.net" % i); self.msg("e%d" % i, jid="%d@s.whatsapp.net" % i)
        r = self.init(); self.go(r); self.assertEqual(len(self.content()), 2)
        self.clock[0] += 3600 * 5; self.go(r); self.assertEqual(len(self.content()), 2)   # same 24h window
        self.clock[0] += 86400; self.go(r); self.assertEqual(len(self.content()), 4)

    def test_url_secrets_stripped_context_kept(self):
        self.chat("1@s.whatsapp.net")
        self.msg("u", text="see https://ex.com/p/1?id=5&token=abc123&x=y#a and https://u:pw@ex.org/z?api_key=K&lang=he.")
        r = self.init(); self.go(r); b = self.bodies()[0]
        for bad in ("abc123", "api_key", "u:pw", "token="): self.assertNotIn(bad, b)
        self.assertIn("https://ex.com/p/1?id=5&x=y#a", b); self.assertIn("https://ex.org/z?lang=he.", b)

class TestDigest(Base):
    def test_one_email_per_window_across_chats_then_next_window(self):
        self.cfg.update(digest_interval_s=600)
        self.chat("1@s.whatsapp.net", name="Noam"); self.chat("g@g.us", "group", "Team"); self.chat("2@s.whatsapp.net", name="Ron")
        self.msg("a", jid="1@s.whatsapp.net"); self.msg("b", jid="g@g.us", sender="2@s.whatsapp.net", ts=NOW - 90); self.msg("c", jid="2@s.whatsapp.net", ts=NOW - 80)
        r = self.init(days=0); self.msg("d", jid="1@s.whatsapp.net", ts=NOW - 70); self.msg("e", jid="g@g.us", sender="2@s.whatsapp.net", ts=NOW - 60)
        self.go(r); self.assertEqual(len(self.content()), 1)                        # first window: everything in ONE email
        m = self.content()[0]; b = m.get_content().replace("\r\n", "\n")
        self.assertIn("digest, 2 chats", m["Subject"]); self.assertEqual(b.count("chat-id:"), 2)
        for i in "de": self.assertIn("id=%s\n" % i, b)
        self.clock[0] += 120; self.msg("f"); self.go(r); self.assertEqual(len(self.content()), 1)   # inside window: held
        self.clock[0] += 600; self.go(r); self.assertEqual(len(self.content()), 2); self.assertIn("id=f", self.bodies()[-1])
        self.clock[0] += 700; self.go(r); self.assertEqual(len(self.content()), 2)   # nothing new: no email

    def test_digest_splits_only_when_oversized(self):
        self.cfg.update(digest_interval_s=600, digest_max_items=3); self.chat("1@s.whatsapp.net")
        for i in range(7): self.msg("m%d" % i, ts=NOW - 100 + i)
        r = self.init(); self.go(r); self.assertEqual(len(self.content()), 3)

class TestMediaLabels(Base):
    def test_opaque_hash_is_not_a_caption_real_caption_kept_voice_note_named(self):
        H = "cYSb5uoG9LqI8UpTpRfo85PlUDknnP+2GkbJSbHlzoQ="
        self.chat("1@s.whatsapp.net")
        self.msg("i1", mt="image", media="image", text=H, title=H, ts=NOW - 90)
        self.msg("i2", mt="image", media="image", text="תמונה של החוזה", title="תמונה של החוזה", ts=NOW - 80)
        self.msg("v1", mt="video", media="video", text=H, title=H, ts=NOW - 70, me=1)
        self.msg("s1", mt="sticker", media="sticker", text=H, title=H, ts=NOW - 60)
        self.msg("a1", mt="audio", media="audio", text=H, title=H, ts=NOW - 50, me=1)
        self.a.execute("update messages set media_path='Media/x.opus' where event_id='a1'")
        r = self.init(); self.go(r); b = self.bodies()[0]
        self.assertNotIn(H, b)
        for want in ('[image not forwarded]', '[image not forwarded: "תמונה של החוזה"]', '[video not forwarded]',
                     '[sticker not forwarded]', '[voice note not forwarded]'):
            self.assertIn(want, b)

class TestLinks(Base):
    def test_link_message_keeps_its_text(self):
        self.chat("1@s.whatsapp.net"); self.msg("l1", mt="link", media="link", text="look https://ex.com/a?token=zz")
        r = self.init(); self.go(r); b = self.bodies()[0]
        self.assertIn("[link] look https://ex.com/a", b); self.assertNotIn("not forwarded", b); self.assertNotIn("token", b)

class TestFollowups(Base):
    def test_edit_and_delete_notices(self):
        self.chat("1@s.whatsapp.net"); self.msg("m1", text="original", ts=NOW - 100); r = self.init(days=7); self.go(r)
        self.clock[0] = NOW + 100
        self.a.execute("update messages set text='edited text' where event_id='m1'")
        self.a.execute("insert into message_revisions(event_id,recorded_at,reason) values('m1',?, 'edit')", (NOW + 50,))
        self.go(r); self.assertIn("[edited] edited text", self.bodies()[-1])
        self.a.execute("update messages set text=null, deleted_at=? where event_id='m1'", (NOW + 90,))
        self.go(r); self.assertIn("[message deleted by sender]", self.bodies()[-1]); self.assertNotIn("edited text", self.bodies()[-1])
        n = len(FakeSMTP.sent); self.go(r); self.assertEqual(len(FakeSMTP.sent), n)

class TestFailures(Base):
    def test_smtp_temp_failure_retryable(self):
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init(); FakeSMTP.fail = smtplib.SMTPServerDisconnected("x")
        self.assertEqual(self.go(r), 2); st = r.ledger.db.execute("select state from batches").fetchone()[0]; self.assertEqual(st, "pending")
        FakeSMTP.fail = None; self.assertEqual(self.go(r), 0)
        self.assertEqual(r.ledger.db.execute("select state, smtp_response from batches").fetchone()[0], "sent"); self.assertEqual(len(FakeSMTP.sent), 1)

    def test_auth_failure_notifies_locally_no_email(self):
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init(); FakeSMTP.auth_fail = True
        self.assertEqual(self.go(r), 2); self.assertTrue(self.alerted("auth")); self.assertEqual(FakeSMTP.sent, [])
        self.assertEqual(r.ledger.db.execute("select state from batches").fetchone()[0], "pending")

    def test_crash_after_send_resends_same_message_id(self):
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init()
        def boom(): raise KeyboardInterrupt
        r2 = self.relay(hooks={"crash_after_send": boom}); r2.ledger.set_meta("enabled", 1)
        with self.assertRaises(KeyboardInterrupt): r2.run()
        self.assertEqual(len(FakeSMTP.sent), 1); self.assertEqual(r.ledger.db.execute("select state from batches").fetchone()[0], "sending")
        self.assertEqual(self.relay().run(), 0)                 # next run: documented possible duplicate, never a loss
        self.assertEqual(len(FakeSMTP.sent), 2); self.assertEqual(FakeSMTP.sent[0]["Message-ID"], FakeSMTP.sent[1]["Message-ID"])
        self.assertEqual(self.relay().run(), 0); self.assertEqual(len(FakeSMTP.sent), 2)

    def test_crash_before_send_then_ok(self):
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init()
        self.assertEqual(self.go(r), 0); self.assertEqual(len(FakeSMTP.sent), 1)

    def test_schema_break(self):
        self.chat("1@s.whatsapp.net"); r = self.init(days=0)
        self.a.execute("alter table messages rename column event_id to eid")
        self.assertEqual(self.go(r), 2); self.assertTrue(self.alerted("schema-break"))

    def test_account_switch_stops(self):
        self.chat("1@s.whatsapp.net"); r = self.init(days=0)
        self.a.execute("update sync_state set value='store-B' where key='merge_source_store_identity'"); self.msg("x")
        self.assertEqual(self.go(r), 2); self.assertEqual(self.content(), []); self.assertTrue(self.alerted("source-identity"))

    def test_source_missing_and_implausible_drop(self):
        self.chat("1@s.whatsapp.net")
        for i in range(20): self.msg("m%d" % i)
        r = self.init(days=0); self.a.execute("delete from messages where rowid>3")
        self.assertEqual(self.go(r), 2); self.assertTrue(self.alerted("implausible"))
        os.remove(self.arc_path); self.assertEqual(self.go(r), 2); self.assertTrue(self.alerted("source-missing"))

    def test_disabled_queues_but_never_sends(self):
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init(); self.assertEqual(r.run(), 0); self.assertEqual(FakeSMTP.sent, [])

    def test_alert_rate_limited_and_email_has_no_content(self):
        self.chat("1@s.whatsapp.net"); self.msg("secret-body", text="TOPSECRET"); r = self.init(); r.ledger.set_meta("enabled", 1)
        self.a.execute("update sync_state set value='store-B' where key='merge_source_store_identity'")
        r.run(); r.run()
        alerts = [m for m in FakeSMTP.sent if "Needs a look" in m["Subject"]]
        self.assertEqual(len(alerts), 1); self.assertNotIn("TOPSECRET", alerts[0].get_content())

    def test_files_are_private(self):
        self.chat("1@s.whatsapp.net"); r = self.init(days=0); r.log("x")
        for p in (self.cfg["ledger"], self.cfg["log"]): self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)

if __name__ == "__main__":
    unittest.main()


class GeneralizedTests(Base):
    def test_no_dest_refuses_to_send(self):
        self.cfg["dest"] = None
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init(); r.ledger.set_meta("enabled", 1)
        self.assertEqual(r.run(), 2); self.assertEqual(FakeSMTP.sent, [])

    def test_sends_only_to_configured_dest(self):
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init(); self.go(r)
        self.assertTrue(FakeSMTP.sent); self.assertEqual({m["To"] for m in FakeSMTP.sent}, {DEST})

    def test_password_validation(self):
        with self.assertRaises(RelayError): relay.store_password("a@b.com", "too short")
        with self.assertRaises(RelayError): relay.store_password('x"@b.com', "abcd efgh ijkl mnop")

    def test_cli_accepts_google_sign_in_option(self):
        # the setup window passes --auth google to both init and configure
        import argparse
        for argv in (["init", "--account", "a@gmail.com", "--dest", "a@gmail.com", "--backfill-days", "0", "--auth", "google"],
                     ["configure", "--account", "a@gmail.com", "--dest", "b@x.com", "--auth", "google"]):
            self.assertEqual(relay.build_parser().parse_args(argv).auth, "google")

    def test_cli_init_rejects_bad_address(self):
        # sending to the same Gmail is allowed: some assistants read that very inbox
        self.assertEqual(relay.main(["init", "--account", "nope", "--dest", "x@y.com", "--backfill-days", "0"]), 2)
        self.assertEqual(relay.main(["init", "--account", "a@gmail.com", "--dest", "nope", "--backfill-days", "0"]), 2)


class StatusTests(Base):
    def test_status_recent_has_no_content(self):
        self.chat("1@s.whatsapp.net"); self.msg("a", text="TOPSECRET"); r = self.init(); self.go(r)
        d = relay.status_dict(r)
        self.assertTrue(d["recent"]); self.assertEqual(set(d["recent"][0]), {"t", "n", "state"})
        self.assertNotIn("TOPSECRET", str(d))


class WireFormatTests(Base):
    def test_smtp_data_uses_crlf_only(self):
        self.chat("1@s.whatsapp.net"); self.msg("a", text="line1\nline2"); r = self.init(); self.go(r)
        raw = FakeSMTP.raw[-1]
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))


class HardeningTests(Base):
    def test_wire_format_is_crlf_only(self):
        self.chat("1@s.whatsapp.net"); self.msg("a", text="line1\nline2"); r = self.init(); self.go(r)
        raw = FakeSMTP.raw[-1]
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))

    def test_card_numbers_and_codes_masked(self):
        self.chat("1@s.whatsapp.net")
        self.msg("c1", text="my card 4580 1234 5678 9012 3 no wait 4111-1111-1111-1111")
        self.msg("c2", text="Your verification code is 482913. Do not share it.", ts=NOW - 90)
        self.msg("c3", text="\u05e7\u05d5\u05d3 \u05d4\u05d0\u05d9\u05de\u05d5\u05ea \u05e9\u05dc\u05da: 5521", ts=NOW - 80)
        self.msg("c4", text="meet at 1930, room 4021, call 0521234567", ts=NOW - 70)
        r = self.init(); self.go(r); b = "\n".join(self.bodies())
        self.assertNotIn("4111-1111-1111-1111", b); self.assertIn("[card number removed]", b)
        self.assertNotIn("482913", b); self.assertNotIn("5521", b); self.assertIn("[code removed]", b)
        self.assertIn("1930", b); self.assertIn("4021", b); self.assertIn("0521234567", b)   # no code wording: untouched

    def test_redaction_can_be_turned_off(self):
        self.cfg["redact_sensitive"] = False
        self.chat("1@s.whatsapp.net"); self.msg("c2", text="Your code is 482913")
        r = self.init(); self.go(r)
        self.assertIn("482913", "\n".join(self.bodies()))


class AdvancedTests(Base):
    def test_forget_old_sent_erases_text_only(self):
        self.chat("1@s.whatsapp.net"); self.msg("a", text="old secret"); r = self.init(); self.go(r)
        self.cfg["keep_sent_days"] = 7; self.clock[0] += 8 * 86400; r.forget_old_sent()
        row = r.ledger.db.execute("select body, state, n_items from batches").fetchone()
        self.assertEqual(row["body"], ""); self.assertEqual(row["state"], "sent"); self.assertEqual(row["n_items"], 1)

    def test_clears_after_90_days_by_default(self):
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init(); self.go(r)
        self.clock[0] += 80 * 86400; self.assertEqual(r.forget_old_sent(), 0)
        self.clock[0] += 20 * 86400; self.assertGreaterEqual(r.forget_old_sent(), 1)

    def test_keep_forever_when_set_to_zero(self):
        self.cfg["keep_sent_days"] = 0
        self.chat("1@s.whatsapp.net"); self.msg("a"); r = self.init(); self.go(r)
        self.clock[0] += 400 * 86400; self.assertEqual(r.forget_old_sent(), 0)

    def test_groups_off_skips_group_messages(self):
        self.cfg["scope"] = ["dm"]
        self.chat("1@s.whatsapp.net"); self.chat("g@g.us", "group", "Team")
        self.msg("a"); self.msg("b", jid="g@g.us", sender="2@s.whatsapp.net", text="group talk", ts=NOW - 90)
        r = self.init(); self.go(r); b = "\n".join(self.bodies())
        self.assertIn("id=a", b); self.assertNotIn("group talk", b)


class TestGoogleSending(Base):
    """The same queue, through the Gmail API with the send-only permission."""
    def google(self, send_status=200, token_status=200):
        posted = []
        def post(url, data=None, headers=None, timeout=30):
            if url == relay.GOOGLE_TOKEN_URL:
                return (token_status, {"access_token": "ya29.t"} if token_status == 200 else {"error": "invalid_grant"})
            import base64, json as _j
            posted.append(email.message_from_bytes(base64.urlsafe_b64decode(_j.loads(data)["raw"]), policy=policy.default))
            return send_status, ({"id": "m%d" % len(posted)} if send_status == 200 else {})
        self.cfg["auth"] = "google"
        r = Relay(self.cfg, get_password=lambda a: "1//refresh", smtp_factory=lambda cfg: relay.GmailApi(cfg, post=post),
                  notify=lambda t, m: self.alerts.append(m), now=lambda: self.clock[0])
        return r, posted

    def test_sends_and_marks_sent(self):
        self.chat("1@s.whatsapp.net"); self.msg("e1", text="hello via api")
        r, posted = self.google(); self.init(r=r)
        self.assertEqual(self.go(r), 0)
        self.assertEqual(len(posted), 1); self.assertEqual(posted[0]["To"], DEST)
        self.assertIn("hello via api", posted[0].get_content())
        row = r.ledger.db.execute("select state, smtp_response from batches").fetchone()
        self.assertEqual(row["state"], "sent"); self.assertIn("gmail-api id=m1", row["smtp_response"])

    def test_removed_permission_keeps_messages_queued(self):
        self.chat("1@s.whatsapp.net"); self.msg("e1")
        r, posted = self.google(token_status=400); self.init(r=r)
        self.go(r)
        self.assertEqual(posted, [])
        self.assertEqual(r.ledger.db.execute("select state from batches").fetchone()[0], "pending")
        self.assertTrue(r.ledger.meta("last_error").startswith("auth|"))

    def test_rate_limited_is_retried_later(self):
        self.chat("1@s.whatsapp.net"); self.msg("e1")
        r, posted = self.google(send_status=429); self.init(r=r)
        self.go(r)
        self.assertEqual(r.ledger.db.execute("select state from batches").fetchone()[0], "pending")
        self.assertTrue(r.ledger.meta("last_error").startswith("smtp|"))


class TestSenderCommand(unittest.TestCase):
    def test_launcher_is_named_forwardist_and_runs_the_engine(self):
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.object(relay, "BASE", d):
            cmd = relay.sender_command()
            self.assertEqual(os.path.basename(cmd[0]), "Forwardist")
            self.assertEqual(cmd[1:], ["run"])
            body = open(cmd[0]).read()
            self.assertTrue(body.startswith("#!/bin/sh\n"))
            self.assertIn(relay.SELF, body)
            self.assertTrue(os.access(cmd[0], os.X_OK))

    def test_agents_are_attributed_to_the_app(self):
        import plistlib
        p = plistlib.loads(relay.plist("x", ["a"], 60, "/tmp/l"))
        self.assertEqual(p["AssociatedBundleIdentifiers"], ["studio.geffen.forwardist"])


class TestStartFromNow(Base):
    def test_messages_from_before_turning_on_are_not_new(self):
        # the archive can be a day old when setup finishes; what arrived in between is not sent
        self.chat("1@s.whatsapp.net"); self.msg("seen", ts=NOW - 2 * 86400)
        r = self.init(days=0, live_start=True)
        self.msg("yesterday", text="while setup was unfinished", ts=NOW - 3600)
        self.msg("fresh", text="after turning on", ts=NOW + 5)
        self.clock[0] = NOW + 60; self.go(r)
        b = "\n".join(self.bodies())
        self.assertIn("after turning on", b); self.assertNotIn("while setup was unfinished", b)

    def test_a_chosen_backfill_is_not_cut_short(self):
        self.chat("1@s.whatsapp.net"); self.msg("old", text="three days back", ts=NOW - 3 * 86400)
        r = self.init(days=7); self.go(r)
        self.assertIn("three days back", "\n".join(self.bodies()))


class TestImportPacing(Base):
    """The reader re-reads the whole history each time; a large one must not be killed or hammered."""
    def setUp(self):
        super().setUp(); self.chat("1@s.whatsapp.net"); self.r = self.init(days=0); self.kicks = []
        self.r.start_import = lambda: self.kicks.append(1)
    def touch(self, age): t = time.time() - age; os.utime(self.cfg["archive"], (t, t))
    def meta(self, k): return int(float(self.r.ledger.meta(k, "0") or 0))

    def test_rest_grows_with_how_long_an_import_takes(self):
        self.assertEqual(self.r.import_gap(30), 900)            # small history: every 15 minutes, as before
        self.assertEqual(self.r.import_gap(7 * 60), 21 * 60)    # a 7 minute import rests 21
        self.assertEqual(self.r.import_gap(40 * 60), 3600)      # never more than an hour

    def test_not_started_again_too_soon_after_a_long_import(self):
        self.r.ledger.set_meta("import_started", int(time.time()) - 1500); self.touch(600)   # ran 15 min, ended 10 min ago
        self.r.schedule_import(False)
        self.assertEqual(self.kicks, []); self.assertAlmostEqual(self.meta("import_last_s"), 900, delta=5)

    def test_started_when_due_and_only_once(self):
        self.r.ledger.set_meta("import_started", int(time.time()) - 2000); self.touch(1900)  # ran ~100s, ended ~32 min ago
        self.r.schedule_import(False); self.r.schedule_import(True); self.r.schedule_import(True)
        self.assertEqual(len(self.kicks), 1)

    def test_a_quick_import_nobody_saw_running_still_gets_a_next_one(self):
        self.touch(1000); self.r.schedule_import(False)
        self.assertEqual(len(self.kicks), 1)

    def test_one_started_by_launchd_is_timed_too(self):
        self.r.schedule_import(True)
        self.assertAlmostEqual(self.meta("import_started"), time.time(), delta=5); self.assertEqual(self.kicks, [])

    def _watchdog(self, etime, idle):
        self.cfg["reader"] = "/x/reader"; self.touch(idle); killed = []
        def run(cmd, **kw):
            out = "4242\n" if "pgrep" in cmd[0] else etime
            return type("R", (), {"stdout": out, "returncode": 0})()
        self.r.stop_reader = killed.append; self.r.sweep_snapshots = lambda **kw: 0
        with unittest.mock.patch.object(relay.subprocess, "run", run):
            self.r.watchdog_import()
        return killed

    def test_slow_but_working_import_is_left_alone(self):
        self.assertEqual(self._watchdog("45:00", idle=20), [])

    def test_import_that_stopped_writing_is_killed(self):
        self.assertEqual(self._watchdog("25:00", idle=700), [4242])

    def test_no_import_runs_for_ever(self):
        self.assertEqual(self._watchdog("03:10:00", idle=5), [4242])

    def test_short_import_is_never_touched(self):
        self.assertEqual(self._watchdog("05:00", idle=900), [])

    def test_stale_limit_allows_for_a_slow_reader(self):
        arc = relay.Archive(self.cfg["archive"]); self.set_sync(NOW - 80 * 60); self.a.commit()
        with self.assertRaises(relay.RelayError): self.r.check_source(arc)                 # fast reader: 80 minutes is stale
        self.r.ledger.set_meta("import_last_s", 20 * 60); self.r.check_source(arc)         # 20 minute imports: it is not

    def test_low_disk_is_said_plainly(self):
        self.cfg["min_free_bytes"] = 10 ** 15
        self.go(self.r)
        self.assertIn("disk|", self.r.ledger.meta("last_error"))


class TestReaderLeftovers(Base):
    """A reader that is stopped leaves a copy of the chat database behind; those must not pile up."""
    def setUp(self):
        super().setUp(); self.chat("1@s.whatsapp.net"); self.r = self.init(days=0)
        self.cfg["reader"] = "/x/reader"; self.cfg["tmp"] = os.path.join(self.d, "tmp"); os.makedirs(self.cfg["tmp"])
        self.shared = os.path.join(self.d, "shared"); os.makedirs(self.shared)
        self.running = False; self.r.import_running = lambda: self.running
    def left(self, root, name, age):
        d = os.path.join(root, name); os.makedirs(d)
        with open(os.path.join(d, "ChatStorage.sqlite"), "wb") as f: f.write(b"x" * 4096)
        t = time.time() - age; os.utime(d, (t, t)); return d
    def sweep(self, **kw):
        with unittest.mock.patch.dict(os.environ, {"TMPDIR": self.shared}), unittest.mock.patch.object(relay.tempfile, "gettempdir", lambda: self.shared):
            return self.r.sweep_snapshots(**kw)

    def test_own_leftovers_go_after_two_minutes(self):
        old = self.left(self.cfg["tmp"], "wacrawl-desktop-1", 300); new = self.left(self.cfg["tmp"], "wacrawl-desktop-2", 10)
        self.assertEqual(self.sweep(), 1); self.assertFalse(os.path.exists(old)); self.assertTrue(os.path.exists(new))

    def test_everything_goes_right_after_stopping_a_reader(self):
        new = self.left(self.cfg["tmp"], "wacrawl-desktop-2", 1)
        self.assertEqual(self.sweep(just_stopped=True), 1); self.assertFalse(os.path.exists(new))

    def test_nothing_is_touched_while_a_read_is_running(self):
        old = self.left(self.cfg["tmp"], "wacrawl-desktop-1", 9999); self.running = True
        self.assertEqual(self.sweep(), 0); self.assertTrue(os.path.exists(old))

    def test_shared_temp_folder_only_after_an_hour(self):
        recent = self.left(self.shared, "wacrawl-desktop-a", 1800); stale = self.left(self.shared, "wacrawl-desktop-b", 4000)
        self.assertEqual(self.sweep(just_stopped=True), 1); self.assertTrue(os.path.exists(recent)); self.assertFalse(os.path.exists(stale))

    def test_only_the_readers_own_folders_are_removed(self):
        other = self.left(self.cfg["tmp"], "something-else", 9999); link = os.path.join(self.cfg["tmp"], "wacrawl-desktop-link")
        os.symlink(other, link); t = time.time() - 9999; os.utime(link, (t, t), follow_symlinks=False)
        self.assertEqual(self.sweep(), 0); self.assertTrue(os.path.exists(other)); self.assertTrue(os.path.islink(link))

    def test_the_reader_is_asked_to_stop_before_it_is_forced(self):
        sent, alive = [], [True, True, False]
        def kill(pid, sig):
            if sig == 0:
                if not alive.pop(0): raise ProcessLookupError()
            else: sent.append(sig)
        with unittest.mock.patch.object(relay.os, "kill", kill), unittest.mock.patch.object(relay.time, "sleep", lambda s: None):
            self.r.stop_reader(4242)
        self.assertEqual(sent, [relay.signal.SIGTERM])

    def test_a_reader_that_will_not_stop_is_forced(self):
        sent = []
        def kill(pid, sig):
            if sig: sent.append(sig)
        clock = iter(range(0, 1000))
        with unittest.mock.patch.object(relay.os, "kill", kill), unittest.mock.patch.object(relay.time, "sleep", lambda s: None), \
             unittest.mock.patch.object(relay.time, "time", lambda: next(clock)):
            self.r.stop_reader(4242)
        self.assertEqual(sent, [relay.signal.SIGTERM, relay.signal.SIGKILL])

    def test_the_reader_gets_its_own_scratch_folder(self):
        import plistlib
        p = plistlib.loads(relay.plist("x", ["a"], 60, "/tmp/l", {"TMPDIR": "/somewhere/tmp"}))
        self.assertEqual(p["EnvironmentVariables"], {"PATH": "/usr/bin:/bin", "TMPDIR": "/somewhere/tmp"})
