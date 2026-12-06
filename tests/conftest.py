"""Shared test setup."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_real_github(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a developer's GitHub token out of every test.

    Importing voice_agent.app builds the app from .env, and the intake mount copies
    GITHUB_TOKEN into the environment, where any later Settings() would find it. A test that
    then created a ticket or missed a question would open a real issue on the public repo.
    Tests that need GitHub settings pass them explicitly or set them in the test.
    """
    for name in ("GITHUB_TOKEN", "GITHUB_REPO"):
        monkeypatch.delenv(name, raising=False)
