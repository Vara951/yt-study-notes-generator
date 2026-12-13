"""Settings: env variables, folders, model names and limits."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env", override=False)
load_dotenv(override=False)  # .env in the current folder, if any


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


# Data folders. Set DATA_DIR to store them somewhere else.
DATA_DIR = Path(env("DATA_DIR") or ROOT_DIR / "data").resolve()
TRANSCRIPTS_DIR = DATA_DIR / "transcripts"
CACHE_DIR = DATA_DIR / "cache"      # chunk checkpoints
NOTES_DIR = DATA_DIR / "notes"      # notes as JSON
PDF_DIR = DATA_DIR / "pdfs"         # output PDFs
DB_PATH = DATA_DIR / "jobs.db"


def ensure_dirs() -> None:
    for d in (DATA_DIR, TRANSCRIPTS_DIR, CACHE_DIR, NOTES_DIR, PDF_DIR):
        d.mkdir(parents=True, exist_ok=True)


# Models
GEMINI_FAST_MODEL = env("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite")
GEMINI_STRONG_MODEL = env("GEMINI_STRONG_MODEL", "gemini-3.8-flash")
GROQ_FAST_MODEL = env("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
GROQ_STRONG_MODEL = env("GROQ_STRONG_MODEL", "openai/gpt-oss-120b")
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

# Chunk sizes and delay between calls
CHUNK_MAX_WORDS = 3500           # about 4,650 tokens
CHUNK_MAX_WORDS_HINDI = 2000     # Hindi uses more tokens per word
CHUNK_OVERLAP_WORDS = 150
CHUNK_PACING_SECONDS = float(env("CHUNK_PACING_SECONDS", "4.5"))  # stays under 15 requests/min

# Limits
MAX_TRANSCRIPT_WORDS = int(env("MAX_TRANSCRIPT_WORDS", "150000"))  # about 16 hours of speech
MAX_CONCURRENT_JOBS = int(env("MAX_CONCURRENT_JOBS", "1"))         # free tier limits are shared
APP_API_KEY = env("APP_API_KEY")  # optional API access key

SUPPORTED_LANGUAGES = ("english", "hindi")
