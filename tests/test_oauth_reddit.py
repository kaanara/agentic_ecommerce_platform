"""Reddit Ads in the OAuth token store: provider quirks (Basic auth, User-Agent, no PKCE), `check_client`, and the CLI.

Offline only. `pinned_post`/`resolve_public` are faked, `OAUTH_TOKEN_FILE` lives under tmp_path, and every credential
here is an obvious dummy; nothing real is ever used or needed.
"""

import base64
import json
import sys
import types
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select

from aecom import cli, oauth_tokens
from aecom.db import AuditLog, session

ID, SECRET = "dummy-client-id", "dummy-client-secret-123"
REDIRECT = "http://localhost:8080/callback"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("OAUTH_TOKEN_FILE", str(tmp_path / "oauth_tokens.json"))
    monkeypatch.setenv("REDDIT_ADS_CLIENT_ID", ID)
    monkeypatch.setenv("REDDIT_ADS_CLIENT_SECRET", SECRET)
    monkeypatch.setenv("GOOGLE_ADS_CLIENT_ID", "g-id")
    monkeypatch.setenv("GOOGLE_ADS_CLIENT_SECRET", "g-secret")


class Fake:
    def __init__(self):
        self.calls: list[dict] = []
        self.response = httpx.Response(200, json={"access_token": "AT-1", "expires_in": 86400, "refresh_token": "RT-1"})
        self.exc: BaseException | None = None

    def install(self, monkeypatch):
        monkeypatch.setattr(oauth_tokens, "resolve_public", lambda url: url)
        monkeypatch.setattr(oauth_tokens, "pinned_post", self.post)

    def post(self, target, *, data=None, json=None, headers=None, timeout=15):
        self.calls.append({"url": target, "data": data, "headers": headers})
        if self.exc:
            raise self.exc
        self.response.request = httpx.Request("POST", target)
        return self.response


@pytest.fixture
def http(monkeypatch):
    fake = Fake()
    fake.install(monkeypatch)
    return fake


def basic(user=ID, pw=SECRET):
    return "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()


# --------------------------------------------------------------------------- the provider entry
def test_provider_is_read_only_and_follows_reddit_quirks():
    p = oauth_tokens.PROVIDERS["reddit_ads"]
    assert p.scopes == ("adsread",)  # never adsedit / adsconversions / adsdatadeletion by default
    assert p.basic_auth and not p.pkce and p.user_agent and dict(p.authorize_extra) == {"duration": "permanent"}
    assert p.client_id_env == "REDDIT_ADS_CLIENT_ID" and p.client_secret_env == "REDDIT_ADS_CLIENT_SECRET"


def test_consent_link_asks_for_a_permanent_token_without_pkce():
    url, verifier = oauth_tokens.authorize_url("reddit_ads", "STATE1", REDIRECT)
    q = parse_qs(urlparse(url).query)
    assert url.startswith("https://www.reddit.com/api/v1/authorize?")
    assert q["duration"] == ["permanent"] and q["scope"] == ["adsread"] and q["state"] == ["STATE1"]
    assert q["redirect_uri"] == [REDIRECT] and q["client_id"] == [ID]
    assert "code_challenge" not in q and verifier == ""


def test_other_providers_keep_pkce_in_their_consent_link():
    url, verifier = oauth_tokens.authorize_url("google_ads", "S", REDIRECT)
    q = parse_qs(urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"] and "duration" not in q and len(verifier) >= 43


# --------------------------------------------------------------------------- code exchange and refresh
def test_exchange_uses_basic_auth_and_keeps_secrets_out_of_the_body_and_the_audit(http):
    oauth_tokens.exchange_code("reddit_ads", "the-code", "", REDIRECT, by="kaan")
    call = http.calls[0]
    assert call["url"] == "https://www.reddit.com/api/v1/access_token"
    assert call["headers"]["Authorization"] == basic() and call["headers"]["User-Agent"] == "aecom:ads-reporting:1.0"
    assert call["data"] == {"grant_type": "authorization_code", "code": "the-code", "redirect_uri": REDIRECT}
    assert oauth_tokens.status()["reddit_ads"]["connected"] is True
    with session() as s:
        text = json.dumps([r.detail for r in s.scalars(select(AuditLog))])
    assert SECRET not in text and "RT-1" not in text and "the-code" not in text


def test_refresh_uses_basic_auth_too(http):
    oauth_tokens.set_refresh_token("reddit_ads", "stored-refresh-token", "kaan")
    assert oauth_tokens.access_token("reddit_ads") == "AT-1"
    call = http.calls[0]
    assert call["headers"]["Authorization"] == basic()
    assert call["data"] == {"grant_type": "refresh_token", "refresh_token": "stored-refresh-token"}


def test_google_still_sends_credentials_in_the_body_without_basic_auth(http):
    oauth_tokens.set_refresh_token("google_ads", "g-refresh-token", "kaan")
    oauth_tokens.access_token("google_ads")
    call = http.calls[0]
    assert call["data"]["client_id"] == "g-id" and call["data"]["client_secret"] == "g-secret"
    assert "Authorization" not in call["headers"] and "User-Agent" not in call["headers"]


# --------------------------------------------------------------------------- check_client
def test_accepted_client_is_recognised_by_the_refused_test_code(http):
    http.response = httpx.Response(200, json={"error": "invalid_grant"})
    r = oauth_tokens.check_client("reddit_ads", REDIRECT)
    assert r["ok"] is True and "Nothing was stored" in r["detail"]
    assert http.calls[0]["data"]["code"] == oauth_tokens.CHECK_CODE and http.calls[0]["headers"]["Authorization"] == basic()
    assert oauth_tokens.status()["reddit_ads"]["connected"] is False  # no token issued or stored


@pytest.mark.parametrize("response", [httpx.Response(401, json={"message": "Unauthorized", "error": 401}),
                                      httpx.Response(403, json={}),
                                      httpx.Response(200, json={"error": "invalid_client"})])
def test_rejected_client_is_reported_as_not_ok(http, response):
    http.response = response
    r = oauth_tokens.check_client("reddit_ads", REDIRECT)
    assert r["ok"] is False and "rejected" in r["detail"]


def test_unexpected_answers_and_network_errors_are_inconclusive_and_never_leak(http):
    http.response = httpx.Response(200, json={"error": "something_new"})
    r = oauth_tokens.check_client("reddit_ads", REDIRECT)
    assert r["ok"] is None and "something_new" in r["detail"]
    http.exc = httpx.ConnectError(f"boom while sending {SECRET}")
    r = oauth_tokens.check_client("reddit_ads", REDIRECT)
    assert r["ok"] is None and SECRET not in json.dumps(r)


@pytest.mark.parametrize("missing", ["REDDIT_ADS_CLIENT_ID", "REDDIT_ADS_CLIENT_SECRET"])
def test_missing_credentials_are_named_not_sent(http, monkeypatch, missing):
    monkeypatch.delenv(missing)
    r = oauth_tokens.check_client("reddit_ads", REDIRECT)
    assert r["ok"] is False and missing in r["detail"] and http.calls == []


# --------------------------------------------------------------------------- CLI
def test_cli_check_exit_codes(http, capsys):
    http.response = httpx.Response(200, json={"error": "invalid_grant"})
    with pytest.raises(SystemExit) as ok:
        cli.main(["oauth", "check", "reddit_ads"])
    assert ok.value.code == 0 and '"ok": true' in capsys.readouterr().out
    http.response = httpx.Response(401, json={})
    with pytest.raises(SystemExit) as bad:
        cli.main(["oauth", "check", "reddit_ads"])
    assert bad.value.code == 1


def test_cli_status_unknown_provider_and_missing_name(capsys):
    cli.main(["oauth", "status"])
    assert "reddit_ads" in capsys.readouterr().out
    for argv in (["oauth", "check", "shopify"], ["oauth", "check"], ["oauth", "connect", "reddit_ads"]):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code not in (0, None)


def connect(monkeypatch, pasted: str):
    monkeypatch.setattr("secrets.token_urlsafe", lambda n=32: "STATE123")
    monkeypatch.setattr("getpass.getpass", lambda prompt="": pasted)
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))
    cli.main(["oauth", "connect", "reddit_ads", "--by", "kaan"])


def test_cli_connect_exchanges_the_code_when_the_state_matches(http, monkeypatch, capsys):
    connect(monkeypatch, f"{REDIRECT}?state=STATE123&code=abc123")
    assert oauth_tokens.status()["reddit_ads"]["connected"] is True
    assert http.calls[0]["data"]["code"] == "abc123"
    out = capsys.readouterr().out
    assert "duration=permanent" in out and "AT-1" not in out and "RT-1" not in out


@pytest.mark.parametrize("pasted,why", [(f"{REDIRECT}?state=OTHER&code=abc", "state"),
                                        (f"{REDIRECT}?state=STATE123&error=access_denied", "access_denied"),
                                        (f"{REDIRECT}?state=STATE123", "code")])
def test_cli_connect_refuses_a_bad_address(http, monkeypatch, pasted, why):
    with pytest.raises(SystemExit) as e:
        connect(monkeypatch, pasted)
    assert why in str(e.value.code) and http.calls == []
    assert oauth_tokens.status()["reddit_ads"]["connected"] is False
