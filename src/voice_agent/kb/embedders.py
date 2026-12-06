"""Text embedders: Gemini for real use, token hashing for tests and offline runs."""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections import Counter
from typing import Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from voice_agent.config import Settings
from voice_agent.genai_client import make_client

# Defaults per backend; settings.embedding_model overrides either. Both backends
# currently serve the same stable text model under the same id.
DEFAULT_EMBEDDING_MODEL = "gemini-embedding-001"  # Gemini Developer API
VERTEX_EMBEDDING_MODEL = "gemini-embedding-001"  # Vertex AI

# Indexing is a batch job and can wait out a rate limit or a slow permission change.
_MAX_ATTEMPTS = 8
# A query is a person waiting for a spoken answer. No retry starts after this many seconds:
# past that, an honest "I don't know" is better than more silence.
QUERY_RETRY_SECONDS = 2.5

_TOKEN = re.compile(r"\w+")
_STOPWORDS = frozenset(
    {"a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "has"}
    | {"have", "how", "i", "if", "in", "is", "it", "its", "my", "of", "on", "or", "our", "that"}
    | {"the", "this", "to", "was", "what", "when", "which", "who", "will", "with", "you", "your"}
)


class Embedder(Protocol):
    name: str
    """Identifies the vector space. An index is only queried by the embedder that built it."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class HashingEmbedder:
    """Deterministic bag-of-words embedder. No network, no model, lexical match only."""

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions
        self.name = f"hashing-{dimensions}"

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)

    def _embed(self, text: str) -> list[float]:
        tokens = [t for t in _TOKEN.findall(text.lower()) if t not in _STOPWORDS]
        vector = [0.0] * self.dimensions
        for token, count in Counter(tokens).items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            vector[int.from_bytes(digest, "big") % self.dimensions] += 1.0 + math.log(count)
        return _l2_normalise(vector)


class GeminiEmbedder:
    """Embeddings from Gemini through the google-genai SDK (Developer API or Vertex AI).

    Call shapes follow https://ai.google.dev/gemini-api/docs/embeddings:
    `gemini-embedding-001` takes a list of strings plus a `task_type`;
    `gemini-embedding-2` has no `task_type` (the task goes in a text prefix) and
    returns one vector per `Content`, so each text is wrapped in its own.

    `batch_size` is the number of texts per request. Vertex AI accepts a single
    input text per request for `gemini-embedding-001`, so use 1 there.
    """

    def __init__(
        self, client: genai.Client, model: str, *, dimensions: int = 768, batch_size: int = 50
    ) -> None:
        self.model = model
        self.dimensions = dimensions
        self.name = f"gemini:{model}:{dimensions}"
        self._client = client
        self._batch_size = batch_size
        self._prefix_style = model.rsplit("/", 1)[-1].startswith("gemini-embedding-2")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            vectors.extend(self._embed(texts[start : start + self._batch_size], query=False))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], query=True)[0]

    def _embed_with_retry(
        self, contents: list, config: types.EmbedContentConfig, *, give_up_after: float | None
    ):
        """Retry rate limits, server errors, and the 403 Vertex AI returns
        intermittently while a billing or API change is still propagating.

        `give_up_after` is in seconds from the first attempt: the error is raised instead
        of starting a wait that would end later than that. None means every attempt is used.
        """
        started = time.monotonic()
        for attempt in range(_MAX_ATTEMPTS):
            try:
                return self._client.models.embed_content(
                    model=self.model, contents=contents, config=config
                )
            except genai_errors.APIError as exc:
                retryable = exc.code in (403, 429) or (exc.code or 0) >= 500
                delay = min(0.5 * 2**attempt, 4.0)
                too_late = (
                    give_up_after is not None and time.monotonic() - started + delay > give_up_after
                )
                if not retryable or attempt == _MAX_ATTEMPTS - 1 or too_late:
                    raise
                time.sleep(delay)
        raise AssertionError("unreachable")

    def _embed(self, texts: list[str], *, query: bool) -> list[list[float]]:
        if self._prefix_style:
            prefix = "task: search result | query: " if query else "title: none | text: "
            contents: list = [
                types.Content(parts=[types.Part.from_text(text=prefix + text)]) for text in texts
            ]
            config = types.EmbedContentConfig(output_dimensionality=self.dimensions)
        else:
            contents = list(texts)
            config = types.EmbedContentConfig(
                task_type="RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT",
                output_dimensionality=self.dimensions,
            )
        response = self._embed_with_retry(
            contents, config, give_up_after=QUERY_RETRY_SECONDS if query else None
        )
        embeddings = response.embeddings or []
        if len(embeddings) != len(texts):
            raise RuntimeError(
                f"{self.model} returned {len(embeddings)} embeddings for {len(texts)} texts"
            )
        # Reduced-dimension vectors from gemini-embedding-001 are not unit length.
        return [_l2_normalise(list(embedding.values or [])) for embedding in embeddings]


def make_embedder(settings: Settings) -> Embedder:
    """Gemini embeddings when a Gemini backend is configured, else the offline embedder."""
    if not settings.genai_configured:
        return HashingEmbedder()
    default = VERTEX_EMBEDDING_MODEL if settings.use_vertexai else DEFAULT_EMBEDDING_MODEL
    return GeminiEmbedder(
        # The query embedding is on the path of every spoken answer, so it is made in the
        # region nearest the users. The index only has to be built with the same model.
        make_client(settings, location=settings.embedding_location or None),
        settings.embedding_model or default,
        batch_size=1 if settings.use_vertexai else 50,
    )


def _l2_normalise(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector
