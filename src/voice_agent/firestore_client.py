"""The one place a Firestore client is created."""

from __future__ import annotations

from typing import Any

from voice_agent.config import Settings


def make_firestore_client(settings: Settings) -> Any:
    """Firestore client for these settings, authenticated by Application Default Credentials.

    Imported lazily so local development never loads the Firestore library.
    """
    from google.cloud import firestore

    return firestore.Client(
        project=settings.google_cloud_project or None, database=settings.firestore_database
    )
