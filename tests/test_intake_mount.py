"""The knowledge intake page (okf-poc) is served inside the app at /intake/."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voice_agent.app import create_app
from voice_agent.config import Settings
from voice_agent.intake import _share_settings, build_intake_app

ROOT = Path(__file__).resolve().parents[1]
READY_MADE = ROOT / "okf-poc" / "inbox" / "test-flows" / "01-product-specs.md"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    kb = tmp_path / "okf-kb"
    kb.mkdir()
    monkeypatch.setenv("OKF_KB_DIR", str(kb))
    for name in ("GITHUB_TOKEN", "GEMINI_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", knowledge_dir=ROOT / "knowledge")
    return TestClient(create_app(settings))


def test_the_app_serves_the_intake_page_and_says_so(client: TestClient) -> None:
    assert client.get("/api/health").json()["intake"] is True

    page = client.get("/intake/")
    assert page.status_code == 200
    assert "Knowledge intake" in page.text
    # Relative, so the page calls /intake/api/... here and /api/... when run on its own.
    assert 'fetch("api/health")' in page.text
    assert 'fetch("/api/' not in page.text and "fetch(`/api/" not in page.text

    # Without the trailing slash those relative addresses would point at the voice app.
    bare = client.get("/intake", follow_redirects=False)
    assert bare.status_code in (307, 308)
    assert bare.headers["location"].endswith("/intake/")


def test_intake_and_voice_app_keep_their_own_health_routes(client: TestClient) -> None:
    assert "gemini_configured" in client.get("/api/health").json()
    assert "kb_entries" in client.get("/intake/api/health").json()
    # The voice client is still served at the root.
    assert "Bolo" in client.get("/").text


def test_ready_made_entries_are_checked_without_gemini(client: TestClient) -> None:
    reply = client.post(
        "/intake/api/intake",
        files={"file": (READY_MADE.name, READY_MADE.read_bytes())},
        data={"requester": "Ravi"},
    )

    assert reply.status_code == 200, reply.text
    checked = reply.json()
    assert checked["mode"] == "entries"
    assert checked["drafts"] and not checked["problems"]
    assert all(draft["status"] == "draft" for draft in checked["drafts"])
    # No GitHub token in this test, so the page can show drafts but not open a pull request.
    assert checked["can_submit"] is False


def test_intake_is_left_out_where_okf_poc_is_not_installed(tmp_path: Path) -> None:
    assert build_intake_app(Settings(_env_file=None), okf_root=tmp_path / "missing") is None


def test_settings_reach_the_intake_code_without_overriding_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_REPO", "from/environment")
    for name in ("GITHUB_TOKEN", "GOOGLE_CLOUD_PROJECT", "GOOGLE_GENAI_USE_VERTEXAI"):
        monkeypatch.setenv(name, "")  # restored after the test
        monkeypatch.delenv(name)
    settings = Settings(
        _env_file=None,
        google_genai_use_vertexai=True,
        google_cloud_project="demo-project",
        github_token="token-from-settings",
        github_repo="from/settings",
    )

    _share_settings(settings)

    assert os.environ["GOOGLE_GENAI_USE_VERTEXAI"] == "true"
    assert os.environ["GOOGLE_CLOUD_PROJECT"] == "demo-project"
    assert os.environ["GITHUB_TOKEN"] == "token-from-settings"
    assert os.environ["GITHUB_REPO"] == "from/environment"
