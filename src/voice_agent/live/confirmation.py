"""Server-side confirmation for tools that write (tickets, device faults, plans).

The prompt asks the model to read the details back and wait for a yes, but a prompt is a
request, not a rule. This gate makes it a rule: the first call of a write tool only
proposes the write and returns an id; the write runs on a second call with that id, and
only if the server itself saw the agent speak (the read-back) and then saw the user agree,
by voice, by typing, or with the Confirm button.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

CONFIRM_TTL_SECONDS = 120.0

# Speech transcripts arrive in the user's own script, so each list carries Latin and native
# spellings for English and the Indian languages on offer. Single words match whole words only.
_YES = frozenset(
    {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "confirm", "confirmed", "correct"}
    | {"proceed", "haan", "han", "haa", "ji", "sahi", "bilkul", "kardo", "howdu", "haudu"}
    | {"sari", "maadi", "madi", "aamaa", "aama", "aamam", "seri", "pannunga"}
    | {"हाँ", "हां", "जी", "ठीक", "सही", "बिल्कुल", "ಹೌದು", "ಸರಿ", "ಮಾಡಿ"}
    | {"ஆமா", "ஆமாம்", "சரி", "பண்ணுங்க", "செய்யுங்க"}
    # Marathi, Bengali, Malayalam, Odia, Konkani and Bhojpuri
    # ("ho" alone is left out: in Hindi it turns up in ordinary sentences.)
    | {"hoy", "hyan", "athe", "sheri", "hau", "thik"}
    | {"होय", "हय", "हँ", "হ্যাঁ", "হাঁ", "ঠিক", "അതെ", "ശരി", "ହଁ", "ଠିକ୍"}
)
_YES_PHRASES = ("go ahead", "do it", "please do", "theek hai", "thik hai", "kar do", "कर दो")
_NO = frozenset(
    {"no", "nope", "not", "don't", "dont", "cancel", "stop", "wait", "hold", "change", "wrong"}
    | {"nahi", "nahin", "mat", "ruko", "illa", "beda", "venda", "vendam"}
    | {"नहीं", "नही", "मत", "रुको", "रुकिए", "गलत", "ಇಲ್ಲ", "ಬೇಡ", "ತಪ್ಪು"}
    | {"இல்லை", "வேண்டாம்", "தப்பு"}
    # Marathi, Bengali, Malayalam, Odia, Konkani and Bhojpuri
    # (Hindi "na" is left out: "kar do na" is a yes.)
    | {"nako", "naka"}
    | {"नको", "नाही", "नाका", "না", "নয়", "ভুল", "വേണ്ട", "അല്ല", "തെറ്റ്", "ନା", "ନାହିଁ", "ଭୁଲ୍"}
)
_NO_PHRASES = ("ek minute", "one minute", "hang on")

# Split on spaces and punctuation only: Indic vowel signs are not "word characters" to the
# regex engine, so \w would cut Hindi, Kannada and Tamil words into pieces.
_SEPARATORS = re.compile(r"[\s,.!?;:\"()।॥…-]+")


def said_yes(text: str) -> bool:
    """True if the words are a clear yes: an agreeing word and nothing that takes it back."""
    words = [word for word in _SEPARATORS.split(text.casefold()) if word]
    spoken = " ".join(words)
    if _NO.intersection(words) or any(phrase in spoken for phrase in _NO_PHRASES):
        return False
    return bool(_YES.intersection(words)) or any(phrase in spoken for phrase in _YES_PHRASES)


@dataclass
class Proposal:
    id: str
    tool: str
    args: dict[str, Any]
    created: float
    read_back: bool = False  # the agent has spoken since the proposal
    heard: str = ""  # what the user said after the read-back
    approved: bool = False  # the Confirm button was pressed


@dataclass
class ConfirmationGate:
    """Tracks, for one session, the write that is waiting for the user's yes."""

    ttl: float = CONFIRM_TTL_SECONDS
    clock: Callable[[], float] = time.monotonic
    pending: Proposal | None = None
    _done: dict[str, dict[str, Any]] = field(default_factory=dict)

    def propose(self, tool: str, args: dict[str, Any]) -> Proposal:
        """Start a new proposal. It replaces any earlier one: only the latest can run."""
        self.pending = Proposal(uuid.uuid4().hex[:8], tool, args, self.clock())
        return self.pending

    def open_for(self, tool: str) -> Proposal | None:
        """The proposal waiting for an answer, if it is this tool's and has not expired."""
        if self.pending is None or self.pending.tool != tool or self._expired():
            return None
        return self.pending

    def withdraw(self, proposal_id: str) -> None:
        """Drop a proposal that no longer describes what would be done."""
        if self.pending is not None and self.pending.id == proposal_id:
            self.pending = None

    def agent_spoke(self) -> None:
        if self.pending is not None:
            self.pending.read_back = True

    def user_said(self, text: str) -> None:
        """Words from the user. They count only once the details have been read back."""
        if self.pending is not None and self.pending.read_back:
            self.pending.heard += text

    def press(self, proposal_id: str, *, accept: bool) -> bool:
        """The Confirm or Cancel button. Returns False if that proposal is no longer open."""
        if self.pending is None or self.pending.id != proposal_id or self._expired():
            return False
        if accept:
            self.pending.approved = True
        else:
            self.pending = None
        return True

    def check(self, tool: str, proposal_id: str) -> tuple[Proposal | None, str]:
        """Decide whether the proposal may run now.

        Returns (proposal, "") when it may, else (None, reason). A refused check asks for
        a fresh read-back and a fresh answer, so an old "yes" can never be reused.
        """
        pending = self.pending
        if pending is None or pending.id != proposal_id or pending.tool != tool:
            return None, "unknown"
        if self._expired():
            self.pending = None
            return None, "expired"
        if pending.approved or (pending.read_back and said_yes(pending.heard)):
            self.pending = None
            return pending, ""
        reason = "not_read_back" if not pending.read_back else "no_clear_yes"
        pending.read_back, pending.heard = False, ""
        return None, reason

    def remember(self, proposal_id: str, result: dict[str, Any]) -> None:
        self._done[proposal_id] = result

    def already_done(self, proposal_id: str) -> dict[str, Any] | None:
        """The saved result of a proposal that already ran, so a repeat never writes twice."""
        return self._done.get(proposal_id)

    def _expired(self) -> bool:
        return self.pending is not None and self.clock() - self.pending.created > self.ttl
