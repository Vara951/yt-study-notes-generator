"""Read the video ID, fetch the transcript and clean it."""
from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, urlparse

import requests

from .config import TRANSCRIPTS_DIR, env

log = logging.getLogger(__name__)

_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
_YT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}


class TranscriptError(RuntimeError):
    pass


def get_video_id(url_or_id: str) -> str:
    """Get the video ID from a YouTube URL or a bare ID."""
    value = (url_or_id or "").strip()
    if _ID_RE.fullmatch(value):
        return value

    parsed = urlparse(value if "://" in value else f"https://{value}")
    host = (parsed.hostname or "").lower()
    if host not in _YT_HOSTS:
        raise ValueError("Not a YouTube URL.")

    if host.endswith("youtu.be"):
        candidate = parsed.path.lstrip("/").split("/")[0]
    else:
        parts = [p for p in parsed.path.split("/") if p]
        if parts and parts[0] in {"embed", "shorts", "live", "v"} and len(parts) > 1:
            candidate = parts[1]
        else:
            candidate = (parse_qs(parsed.query).get("v") or [""])[0]

    if not _ID_RE.fullmatch(candidate):
        raise ValueError(f"Could not extract video ID from: '{value}'")
    return candidate


def clean_transcript(raw) -> str:
    """Tidy the text but keep punctuation, which chunking relies on."""
    if not raw:
        return ""

    if isinstance(raw, list):
        text = " ".join(
            item if isinstance(item, str) else str(item.get("text") or item.get("content") or "")
            for item in raw
            if item
        )
    elif isinstance(raw, dict):
        for key in ("transcript", "text", "content", "segments"):
            if raw.get(key):
                text = clean_transcript(raw[key])
                break
        else:
            text = ""
    else:
        text = str(raw)

    text = re.sub(r"\[[^\]]*\]", " ", text)  # [Music], [Applause]
    text = re.sub(r"([.!?\u0964])([A-Za-z\u0900-\u097F])", r"\1 \2", text)  # \u0964 is the Hindi full stop
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def detect_script(text: str) -> str:
    """Quick script check: 'devanagari', 'latin' or 'unsupported'.

    Hinglish counts as 'latin'. The guardrail decides the actual language.
    """
    sample = text[:20000]
    letters = [c for c in sample if c.isalpha()]
    if not letters:
        return "unsupported"
    dev = sum("\u0900" <= c <= "\u097F" for c in letters)
    latin = sum(c.isascii() or "\u00C0" <= c <= "\u024F" for c in letters)
    other = len(letters) - dev - latin
    if other / len(letters) > 0.2:
        return "unsupported"
    return "devanagari" if dev / len(letters) > 0.3 else "latin"


# Transcript providers

def fetch_transcriptapi(video_id: str) -> str:
    api_key = env("TRANSCRIPT_API_KEY")
    if not api_key:
        raise ValueError("TRANSCRIPT_API_KEY is missing")
    resp = requests.get(
        "https://transcriptapi.com/api/v2/youtube/transcript",
        params={"video_url": video_id, "format": "json"},
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=30,
    )
    resp.raise_for_status()
    payload = resp.json()
    raw = payload.get("transcript") if isinstance(payload, dict) else payload
    return clean_transcript(raw)


def fetch_youtube_transcript_io(video_id: str) -> str:
    token = env("YOUTUBE_TRANSCRIPT_IO_TOKEN")
    if not token:
        raise ValueError("YOUTUBE_TRANSCRIPT_IO_TOKEN is missing")
    auth = token if token.lower().startswith(("basic ", "bearer ")) else f"Basic {token}"
    resp = requests.post(
        "https://www.youtube-transcript.io/api/transcripts",
        headers={"Authorization": auth, "Content-Type": "application/json"},
        json={"ids": [video_id]},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list) and data:
        raw = data[0]
    elif isinstance(data, dict):
        raw = data.get(video_id) or data.get("transcripts") or data
    else:
        raw = ""
    return clean_transcript(raw)


def fetch_transcript(video_id: str) -> str:
    """Use the saved transcript, else try each provider and save the result."""
    cache_file = TRANSCRIPTS_DIR / f"{video_id}.txt"
    if cache_file.exists():
        return cache_file.read_text(encoding="utf-8")

    errors: list[str] = []
    text = ""
    for provider in (fetch_transcriptapi, fetch_youtube_transcript_io):
        try:
            text = provider(video_id)
            if text:
                break
            errors.append(f"{provider.__name__}: empty transcript")
        except Exception as exc:  # noqa: BLE001 - try the next one
            log.warning("%s failed: %s", provider.__name__, exc)
            errors.append(f"{provider.__name__}: {type(exc).__name__}")

    if not text:
        raise TranscriptError("Could not fetch a transcript for this video (" + "; ".join(errors) + ").")

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(text, encoding="utf-8")
    return text
