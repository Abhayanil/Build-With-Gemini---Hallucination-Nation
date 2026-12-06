"""The requester is taken from IAP's signed assertion, and from nothing weaker.

Tokens here are signed with a key made for the test; the verifier is given the matching
public key in place of Google's. Nothing is fetched from the network.
"""
import time
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("google.auth")
pytest.importorskip("httpx")
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.auth import jwt  # noqa: E402
from google.auth.crypt import es256  # noqa: E402

from fakes import FakeLLM, gold_for  # noqa: E402
from okf_tools import github_pr, identity, server  # noqa: E402

AUDIENCE = "/projects/123456/locations/asia-south1/services/okf-intake"
D08 = Path(__file__).resolve().parents[1] / "inbox" / "dev" / "d08-troubleshooting-ecg-3.md"


def keypair():
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    public = key.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return private, public


GOOGLE_PRIVATE, GOOGLE_PUBLIC = keypair()  # stands in for IAP's signing key
ATTACKER_PRIVATE, _ = keypair()


def assertion(private=GOOGLE_PRIVATE, kid="k1", **changes) -> str:
    now = int(time.time())
    claims = {"iss": identity.IAP_ISSUER, "aud": AUDIENCE, "sub": "accounts.google.com:1001",
              "email": "Ravi@Example.com", "iat": now - 10, "exp": now + 600, **changes}
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(es256.ES256Signer.from_string(private, kid), claims).decode()


def verifier(keys=None, audience=AUDIENCE):
    return identity.IapVerifier(audience, keys=lambda: keys if keys is not None else {"k1": GOOGLE_PUBLIC})


def test_a_valid_assertion_gives_the_email():
    who = verifier().verify(assertion())
    assert who == identity.Identity(email="ravi@example.com", subject="accounts.google.com:1001")


@pytest.mark.parametrize("token", [
    pytest.param(lambda: assertion(private=ATTACKER_PRIVATE), id="signed by someone else's key"),
    pytest.param(lambda: assertion(kid="k9"), id="unknown key id"),
    pytest.param(lambda: assertion(aud="/projects/999/locations/x/services/other"), id="for another service"),
    pytest.param(lambda: assertion(iss="https://accounts.example.com"), id="not issued by IAP"),
    pytest.param(lambda: assertion(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200), id="expired"),
    pytest.param(lambda: assertion(email=None), id="no email"),
    pytest.param(lambda: assertion()[:-6] + "AAAAAA", id="signature tampered"),
    pytest.param(lambda: "not-a-jwt", id="not a token"),
    pytest.param(lambda: "eyJhbGciOiJub25lIiwia2lkIjoiazEifQ.eyJlbWFpbCI6ImFAYi5jIn0.", id="alg none"),
])
def test_anything_else_is_refused(token):
    with pytest.raises(identity.AuthError):
        verifier().verify(token())


def test_a_changed_payload_does_not_verify():
    """Swap the claims for ones naming another person, keeping the real signature."""
    head, _, sig = assertion().split(".")
    _, other, _ = assertion(private=ATTACKER_PRIVATE, email="boss@example.com").split(".")
    with pytest.raises(identity.AuthError):
        verifier().verify(f"{head}.{other}.{sig}")


def test_keys_are_fetched_again_when_google_rotates_them_but_not_on_every_request():
    calls, clock, keys = [], [0.0], {"old": GOOGLE_PUBLIC}

    def fetch():
        calls.append(clock[0])
        return dict(keys)

    v = identity.IapVerifier(AUDIENCE, keys=fetch, now=lambda: clock[0])
    clock[0] = 100.0
    v.verify(assertion(kid="old"))
    v.verify(assertion(kid="old"))
    assert len(calls) == 1
    keys["new"] = GOOGLE_PUBLIC
    with pytest.raises(identity.AuthError):  # an unknown key id inside the minute: no refetch
        v.verify(assertion(kid="new"))
    clock[0] = 200.0
    assert v.verify(assertion(kid="new")).email == "ravi@example.com" and len(calls) == 2


def test_it_fails_closed_when_it_cannot_check():
    with pytest.raises(identity.AuthUnavailable):
        identity.IapVerifier("")  # no audience configured

    def down():
        raise OSError("no network")

    with pytest.raises(identity.AuthUnavailable):
        identity.IapVerifier(AUDIENCE, keys=down).verify(assertion())


# ---- the server

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OKF_KB_DIR", str(tmp_path))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    monkeypatch.setenv("OKF_AUTH", "iap")
    monkeypatch.setenv("OKF_IAP_AUDIENCE", AUDIENCE)
    monkeypatch.setattr(identity, "fetch_keys", lambda: {"k1": GOOGLE_PUBLIC})
    identity.reset()
    server.app.state.llm = FakeLLM(gold_for(D08.name), gold_for(D08.name))
    yield TestClient(server.app)
    server.app.state.llm = None
    identity.reset()


def signed(**changes):
    return {identity.IAP_HEADER: assertion(**changes)}


def test_behind_iap_every_route_needs_the_assertion(client):
    for path in ("/", "/api/health", "/health", "/search?q=price"):
        assert client.get(path).status_code == 401, path
        assert client.get(path, headers=signed()).status_code == 200, path
    assert client.post("/gaps", json={"question": "q", "lang": "en"}).status_code == 401
    assert client.post("/api/intake", files={"file": (D08.name, D08.read_bytes())}).status_code == 401
    bad = {identity.IAP_HEADER: assertion(private=ATTACKER_PRIVATE)}
    assert client.get("/api/health", headers=bad).status_code == 401


def test_a_bare_email_header_is_never_trusted(client):
    spoof = {"x-goog-authenticated-user-email": "accounts.google.com:boss@example.com",
             "x-goog-authenticated-user-id": "accounts.google.com:1"}
    assert client.get("/api/health", headers=spoof).status_code == 401
    # Alongside a real assertion it changes nothing: the signed email wins.
    assert client.get("/api/health", headers={**spoof, **signed()}).json()["user"] == "ravi@example.com"


def test_the_requester_is_the_signed_in_person_not_the_typed_name(client, monkeypatch):
    r = client.post("/api/intake", files={"file": (D08.name, D08.read_bytes())},
                    data={"requester": "Someone Else"}, headers=signed())
    assert r.status_code == 200, r.text
    d = r.json()
    assert "submitted by ravi@example.com" in d["pr_body"] and "Someone Else" not in d["pr_body"]

    # Another signed-in person cannot open a pull request in Ravi's name.
    other = signed(email="meena@example.com", sub="accounts.google.com:1002")
    assert client.post(f"/api/intake/{d['id']}/pr", headers=other).status_code == 403
    seen = {}
    monkeypatch.setattr(github_pr, "open_pr", lambda it, body: seen.update(body=body) or "https://pr/1")
    assert client.post(f"/api/intake/{d['id']}/pr", headers=signed()).json() == {"url": "https://pr/1"}
    assert "submitted by ravi@example.com" in seen["body"]


def test_iap_without_an_audience_refuses_everyone(client, monkeypatch):
    monkeypatch.delenv("OKF_IAP_AUDIENCE")
    identity.reset()
    r = client.get("/api/health", headers=signed())
    assert r.status_code == 503 and "OKF_IAP_AUDIENCE" in r.json()["detail"]


def test_without_iap_the_typed_name_is_used_and_headers_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("OKF_KB_DIR", str(tmp_path))
    monkeypatch.delenv("OKF_AUTH", raising=False)
    identity.reset()
    server.app.state.llm = FakeLLM(gold_for(D08.name))
    try:
        c = TestClient(server.app)
        spoof = {"x-goog-authenticated-user-email": "accounts.google.com:boss@example.com"}
        assert c.get("/api/health", headers=spoof).json()["user"] is None
        d = c.post("/api/intake", files={"file": (D08.name, D08.read_bytes())}, data={"requester": "Ravi"},
                   headers=spoof).json()
        assert "submitted by Ravi" in d["pr_body"] and "boss@example.com" not in d["pr_body"]
    finally:
        server.app.state.llm = None
