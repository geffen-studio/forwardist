"""Google sign-in and Gmail API sending (send-only permission). No network: Google is faked."""
import base64, email, json, smtplib
from email import policy
from urllib.parse import parse_qs, urlsplit

import pytest

import relay
from relay import GmailApi, RelayError


def id_token(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return "%s.%s.sig" % (enc({"alg": "RS256"}), enc(claims))


class FakeGoogle:
    def __init__(self, token=(200, None), send=(200, {"id": "abc"})):
        self.calls, self.token, self.send = [], token, send

    def __call__(self, url, data=None, headers=None, timeout=30):
        self.calls.append((url, data, headers or {}))
        if url == relay.GOOGLE_TOKEN_URL:
            st, body = self.token
            return st, body if body is not None else {"access_token": "ya29.x"}
        if url == relay.GMAIL_SEND_URL:
            return self.send
        return 200, {}


def test_auth_url_asks_only_to_send_and_uses_pkce():
    u = urlsplit(relay.google_auth_url("http://127.0.0.1:5555", "st8", "chal"))
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert q["scope"].split() == ["openid", "email", relay.GMAIL_SEND_SCOPE]
    assert q["code_challenge_method"] == "S256" and q["code_challenge"] == "chal"
    assert q["redirect_uri"] == "http://127.0.0.1:5555" and q["state"] == "st8"
    assert "select_account" in q["prompt"]
    assert not any(s.endswith(("gmail.readonly", "gmail.modify", "mail.google.com/")) for s in q["scope"].split())


def test_pkce_pair_is_s256():
    import hashlib
    v, c = relay.pkce_pair()
    assert 43 <= len(v) <= 128
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def test_exchange_returns_email_and_refresh_token():
    g = FakeGoogle(token=(200, {"refresh_token": "1//abc-def_ghi.jkl", "scope": "openid email " + relay.GMAIL_SEND_SCOPE,
                                 "id_token": id_token({"email": "Me@Gmail.com", "email_verified": True})}))
    assert relay.google_exchange("code", "verifier", "http://127.0.0.1:1", post=g) == ("me@gmail.com", "1//abc-def_ghi.jkl")
    sent = g.calls[0][1]
    assert sent["code_verifier"] == "verifier" and sent["grant_type"] == "authorization_code"


def test_exchange_refuses_when_send_box_was_unticked():
    g = FakeGoogle(token=(200, {"refresh_token": "1//x" * 6, "scope": "openid email", "id_token": id_token({"email": "a@b.co"})}))
    with pytest.raises(RelayError, match="send-not-allowed"):
        relay.google_exchange("c", "v", "r", post=g)


def test_exchange_failure_is_a_clear_error():
    with pytest.raises(RelayError, match="didn't finish"):
        relay.google_exchange("c", "v", "r", post=FakeGoogle(token=(400, {"error": "invalid_grant"})))


def test_gmail_api_sends_the_exact_message():
    g = FakeGoogle()
    api = GmailApi({"smtp_timeout": 5}, post=g)
    api.login("me@gmail.com", "1//refresh")
    m = email.message.EmailMessage(); m["From"], m["To"], m["Subject"] = "me@gmail.com", "bot@x.com", "hi"; m.set_content("body")
    raw = m.as_bytes(policy=m.policy.clone(linesep="\r\n"))
    code, resp = api.data(raw)
    assert code == 250 and b"abc" in resp
    url, body, headers = g.calls[-1]
    assert headers["Authorization"] == "Bearer ya29.x"
    assert base64.urlsafe_b64decode(json.loads(body)["raw"]) == raw


def test_revoked_sign_in_is_an_auth_error():
    api = GmailApi({}, post=FakeGoogle(token=(400, {"error": "invalid_grant"})))
    with pytest.raises(smtplib.SMTPAuthenticationError):
        api.login("me@gmail.com", "1//refresh")


@pytest.mark.parametrize("status,exc", [(401, smtplib.SMTPAuthenticationError), (403, smtplib.SMTPAuthenticationError),
                                        (429, smtplib.SMTPDataError), (503, smtplib.SMTPDataError)])
def test_send_errors_map_to_retry_or_auth(status, exc):
    api = GmailApi({}, post=FakeGoogle(send=(status, {})))
    api.login("me@gmail.com", "1//r")
    with pytest.raises(exc):
        api.data(b"x")


def test_token_endpoint_outage_is_temporary_not_auth():
    api = GmailApi({}, post=FakeGoogle(token=(503, {})))
    with pytest.raises(smtplib.SMTPServerDisconnected):
        api.login("me@gmail.com", "1//r")


def test_transport_follows_config():
    assert isinstance(relay.default_transport({"auth": "google"}), GmailApi)


def test_google_token_validation():
    with pytest.raises(RelayError):
        relay.store_google_token("me@gmail.com", "bad token with spaces")
    with pytest.raises(RelayError):
        relay.store_google_token("not-an-email", "1//" + "a" * 40)


def test_rate_limit_403_is_temporary_not_a_sign_in_problem():
    body = {"error": {"errors": [{"reason": "userRateLimitExceeded"}], "status": "PERMISSION_DENIED"}}
    api = GmailApi({}, post=FakeGoogle(send=(403, body)))
    api.login("me@gmail.com", "1//r")
    with pytest.raises(smtplib.SMTPDataError):
        api.data(b"x")


def test_switching_gmail_removes_and_ends_the_old_sign_in():
    calls, revoked = [], []
    def run(args):
        calls.append(args)
        out = "1//old-token-abcdefghijklmnop" if "-w" in args else ""
        return type("R", (), {"returncode": 0, "stdout": out, "stderr": ""})()
    gone = relay.forget_other_google("new@gmail.com", ["old@gmail.com", "new@gmail.com", None, "old@gmail.com"], run=run, revoke=revoked.append)
    assert gone == ["old@gmail.com"] and revoked == ["1//old-token-abcdefghijklmnop"]
    assert [c[1] for c in calls] == ["find-generic-password", "delete-generic-password"]
    assert all("new@gmail.com" not in c for c in calls)


def test_signing_in_again_with_the_same_gmail_removes_nothing():
    calls = []
    assert relay.forget_other_google("Me@gmail.com", ["me@gmail.com"], run=calls.append, revoke=calls.append) == [] and calls == []
