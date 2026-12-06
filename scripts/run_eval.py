"""Measure answer accuracy and lookup time on the question set in evals/questions.yaml.

Runs every question through the same retrieve, draft and verify pipeline the voice
agent uses, against the configured Gemini backend, and prints a Markdown report.
It makes one embedding call and up to two short text calls per question; no audio.

Usage: uv run python scripts/run_eval.py [--questions evals/questions.yaml]
"""

from __future__ import annotations

import argparse
import asyncio
import re
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
# Runnable without an installed package: put src/ on the path.
sys.path.insert(0, str(ROOT / "src"))

from voice_agent.config import get_settings
from voice_agent.contracts import GroundedAnswer


@dataclass
class Outcome:
    question: str
    lang: str
    should_answer: bool
    answered: bool
    correct: bool
    seconds: float
    detail: str


def contains_fact(answer: str, fact: str) -> bool:
    """True if `fact` appears in `answer`; numbers match as whole numbers, commas ignored."""
    text = answer.lower().replace(",", "")
    fact = fact.lower().replace(",", "")
    if re.fullmatch(r"\d+(\.\d+)?", fact):
        return re.search(rf"(?<![\d.]){re.escape(fact)}(?!\.?\d)", text) is not None
    return fact in text


def score(case: dict[str, Any], result: GroundedAnswer) -> tuple[bool, str]:
    """Return (correct, reason) for one question."""
    allowed = set(case.get("source") or [])
    if not allowed:
        if result.answered:
            return False, f"answered a question it should refuse: {result.answer[:80]}"
        return True, "refused"
    if not result.answered:
        return False, f"refused: {result.reason}"
    cited = {source.entry_id for source in result.sources}
    if not cited & allowed:
        return False, f"cited {sorted(cited)}, expected one of {sorted(allowed)}"
    for alternatives in case.get("expect") or []:
        if not any(contains_fact(result.answer, fact) for fact in alternatives):
            return False, f"missing {' / '.join(alternatives)}: {result.answer[:80]}"
    return True, "correct"


class _NoGapLog:
    """The real knowledge base, minus gap logging, so an eval run leaves no content gaps."""

    def __init__(self, kb: Any) -> None:
        self._kb = kb

    def search(self, query: str, **kwargs: Any) -> Any:
        return self._kb.search(query, **kwargs)

    def log_gap(self, *args: Any, **kwargs: Any) -> None:
        return None


async def run(cases: list[dict[str, Any]]) -> list[Outcome]:
    from voice_agent.kb import build_knowledge_base
    from voice_agent.live import GeminiTextModel, GroundedAnswerer
    from voice_agent.live.answering import verifier_from_settings

    settings = get_settings()
    # Same verifier choices as the app, so a cheaper verifier is measured before it is used.
    answerer = GroundedAnswerer(
        _NoGapLog(build_knowledge_base(settings)),
        GeminiTextModel(settings),
        verifier_model=verifier_from_settings(settings),
        number_check=settings.verifier_number_check,
    )
    outcomes = []
    for case in cases:
        started = time.perf_counter()
        as_of = date.fromisoformat(str(case["as_of"])) if case.get("as_of") else None
        result = await answerer.answer(case["q"], language=case["lang"], session_id="eval", as_of=as_of)
        seconds = time.perf_counter() - started
        correct, detail = score(case, result)
        outcomes.append(
            Outcome(
                question=case["q"],
                lang=case["lang"],
                should_answer=bool(case.get("source")),
                answered=result.answered,
                correct=correct,
                seconds=seconds,
                detail=detail,
            )
        )
        print(f"{'ok  ' if correct else 'FAIL'} {seconds:5.1f}s  {case['q'][:70]}", flush=True)
    return outcomes


def _rate(items: list[Outcome]) -> str:
    if not items:
        return "n/a"
    good = sum(o.correct for o in items)
    return f"{good}/{len(items)} ({100 * good / len(items):.0f}%)"


def report(outcomes: list[Outcome]) -> str:
    answerable = [o for o in outcomes if o.should_answer]
    refusals = [o for o in outcomes if not o.should_answer]
    english = [o for o in answerable if o.lang == "en"]
    indic = [o for o in answerable if o.lang != "en"]
    times = sorted(o.seconds for o in outcomes)
    p90 = times[min(len(times) - 1, int(0.9 * len(times)))]
    lines = [
        "",
        "| Metric | Result |",
        "| --- | --- |",
        f"| Overall correct | {_rate(outcomes)} |",
        f"| Answerable, English | {_rate(english)} |",
        f"| Answerable, Indic or code-mixed (asked untranslated) | {_rate(indic)} |",
        f"| Correctly refused (not in approved knowledge) | {_rate(refusals)} |",
        (
            "| Wrong answers given (answered when it should refuse) | "
            f"{sum(o.answered for o in refusals)}/{len(refusals)} |"
        ),
        f"| Lookup time, median | {statistics.median(times):.1f} s |",
        f"| Lookup time, 90th percentile | {p90:.1f} s |",
    ]
    failures = [o for o in outcomes if not o.correct]
    if failures:
        lines += ["", "Failures:"]
        lines += [f"- [{o.lang}] {o.question} -> {o.detail}" for o in failures]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--questions", type=Path, default=ROOT / "evals" / "questions.yaml")
    args = parser.parse_args()
    cases = yaml.safe_load(args.questions.read_text(encoding="utf-8"))
    outcomes = asyncio.run(run(cases))
    print(report(outcomes))
    return 0 if all(o.correct for o in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
