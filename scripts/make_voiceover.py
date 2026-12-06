"""Generate the demo video narration with Google Cloud Text-to-Speech.

Reads docs/submission/video/narration.json and writes one MP3 per scene to
docs/submission/video/voiceover/, plus durations.json (seconds per clip) so the
video can size each scene to its narration.

Needs the gcloud CLI, signed in, with the Text-to-Speech API enabled on the
active project. Run:  uv run python scripts/make_voiceover.py [--only 03-ask]
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import urllib.request
from pathlib import Path

VIDEO_DIR = Path(__file__).resolve().parent.parent / "docs" / "submission" / "video"
ENDPOINT = "https://texttospeech.googleapis.com/v1/text:synthesize"


def _gcloud(*args: str) -> str:
    return subprocess.run(
        ["gcloud", *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def synthesize(text: str, voice: str, language: str, token: str, project: str) -> bytes:
    body = {
        "input": {"text": text},
        "voice": {"languageCode": language, "name": voice},
        "audioConfig": {"audioEncoding": "MP3"},
    }
    request = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "x-goog-user-project": project,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return base64.b64decode(json.load(response)["audioContent"])


def duration_seconds(path: Path) -> float:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        check=True, capture_output=True, text=True,
    ).stdout
    return round(float(out), 2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", help="regenerate just this scene id")
    parser.add_argument("--voice", help="override the voice in narration.json")
    args = parser.parse_args()

    narration = json.loads((VIDEO_DIR / "narration.json").read_text())
    voice = args.voice or narration["voice"]
    out_dir = VIDEO_DIR / "voiceover"
    out_dir.mkdir(exist_ok=True)
    token = _gcloud("auth", "print-access-token")
    project = _gcloud("config", "get-value", "project")

    for scene in narration["scenes"]:
        if args.only and scene["id"] != args.only:
            continue
        path = out_dir / f"{scene['id']}.mp3"
        path.write_bytes(
            synthesize(scene["text"], voice, narration["language"], token, project)
        )
        print(f"{path.name}: {duration_seconds(path)} s")

    durations = {p.stem: duration_seconds(p) for p in sorted(out_dir.glob("*.mp3"))}
    (out_dir / "durations.json").write_text(json.dumps(durations, indent=2) + "\n")
    print(f"total: {round(sum(durations.values()), 1)} s")


if __name__ == "__main__":
    main()
