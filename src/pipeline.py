"""Video ID -> transcript -> notes -> PDF, reusing anything already saved."""
from __future__ import annotations

import logging
from pathlib import Path

from . import agents
from .config import CACHE_DIR, MAX_TRANSCRIPT_WORDS, NOTES_DIR, PDF_DIR, TRANSCRIPTS_DIR
from .pdf_builder import create_pdf
from .schemas import FinalStudyNotes
from .transcript import detect_script, fetch_transcript

log = logging.getLogger(__name__)


def pdf_path_for(video_id: str) -> Path:
    return PDF_DIR / f"{video_id}.pdf"


def is_cached(video_id: str) -> bool:
    return pdf_path_for(video_id).exists()


def generate_notes(video_id: str, on_progress: agents.ProgressFn = agents._noop) -> Path:
    """Build the notes PDF for a video and return its path.

    Saved files are reused: the PDF, the notes JSON, chunk checkpoints and the transcript.
    """
    pdf_path = pdf_path_for(video_id)
    if pdf_path.exists():
        on_progress("completed", 100)
        return pdf_path

    json_path = NOTES_DIR / f"{video_id}.json"
    if json_path.exists():
        notes = FinalStudyNotes.model_validate_json(json_path.read_text(encoding="utf-8"))
        log.info("[%s] notes JSON cache hit", video_id)
    else:
        on_progress("extracting", 5)
        transcript = fetch_transcript(video_id)

        n_words = len(transcript.split())
        if n_words > MAX_TRANSCRIPT_WORDS:
            raise agents.GuardrailRejection(
                f"Video is too long ({n_words:,} words; limit {MAX_TRANSCRIPT_WORDS:,})."
            )
        if detect_script(transcript) == "unsupported":
            raise agents.GuardrailRejection("Unsupported language. Only English and Hindi videos are supported.")

        on_progress("checking_content", 8)
        language = agents.guardrail_agent(transcript)
        log.info("[%s] language=%s words=%d", video_id, language, n_words)

        raw_sections = agents.deep_notes_agent(
            transcript,
            checkpoint_path=CACHE_DIR / f"{video_id}_chunks.json",
            language=language,
            on_progress=on_progress,
        )
        merged = agents.compress_raw_notes_if_needed(raw_sections, on_progress=on_progress)
        on_progress("structuring_notes", 88)
        notes = agents.structurizer_agent(merged)
        json_path.write_text(notes.model_dump_json(indent=2), encoding="utf-8")

    on_progress("rendering_pdf", 95)
    create_pdf(notes, pdf_path)
    on_progress("completed", 100)
    return pdf_path


def clear_cache(video_id: str, keep_transcript: bool = True) -> None:
    """Delete saved output so the next run generates it again."""
    targets = [pdf_path_for(video_id), NOTES_DIR / f"{video_id}.json", CACHE_DIR / f"{video_id}_chunks.json"]
    if not keep_transcript:
        targets.append(TRANSCRIPTS_DIR / f"{video_id}.txt")
    for t in targets:
        t.unlink(missing_ok=True)
