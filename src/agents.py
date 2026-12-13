"""LLM calls and the three note-making steps: guardrail, chunk notes, final structuring."""
from __future__ import annotations

import json
import logging
import random
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable

import requests
from pydantic import BaseModel

from .config import (
    CHUNK_MAX_WORDS,
    CHUNK_MAX_WORDS_HINDI,
    CHUNK_OVERLAP_WORDS,
    CHUNK_PACING_SECONDS,
    GEMINI_FAST_MODEL,
    GEMINI_STRONG_MODEL,
    GROQ_API_URL,
    GROQ_FAST_MODEL,
    GROQ_STRONG_MODEL,
    SUPPORTED_LANGUAGES,
    env,
)
from .schemas import ChunkNotes, FinalStudyNotes, RelevanceResult

log = logging.getLogger(__name__)

# called with (status, percent)
ProgressFn = Callable[[str, int], None]


def _noop(status: str, pct: int) -> None:
    return None


class GuardrailRejection(ValueError):
    """Raised when a transcript is rejected (too short, not educational, unsupported language)."""


# Chunking

def chunk_transcript(
    text: str,
    max_words: int = CHUNK_MAX_WORDS,
    overlap_words: int = CHUNK_OVERLAP_WORDS,
) -> list[str]:
    """Split into overlapping chunks, breaking at sentence ends where possible."""
    words = text.split()
    if len(words) <= max_words:
        return [text.strip()]

    # sentence ends include the Hindi danda (।)
    raw_sentences = re.split(r"(?<=[.!?\u0964])\s+|\n+", text.strip())

    sentences: list[str] = []
    for seg in raw_sentences:
        seg_words = seg.split()
        if len(seg_words) <= max_words:
            if seg_words:
                sentences.append(seg)
        else:  # no punctuation, so cut by word count
            for i in range(0, len(seg_words), max_words):
                sentences.append(" ".join(seg_words[i : i + max_words]))

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for sent in sentences:
        sent_len = len(sent.split())
        if current and current_len + sent_len > max_words:
            chunk_text = " ".join(current)
            chunks.append(chunk_text)
            tail_words = chunk_text.split()[-overlap_words:] if overlap_words > 0 else []
            current = [" ".join(tail_words)] if tail_words else []
            current_len = len(tail_words)
        current.append(sent)
        current_len += sent_len

    if current:
        chunks.append(" ".join(current))
    return chunks


# Model calls

@lru_cache(maxsize=1)
def _gemini_client():
    from google import genai  # imported here so the module loads without a key

    api_key = env("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    return genai.Client(api_key=api_key)


def _call_with_backoff(fn, max_retries: int = 3, base_delay: float = 4.0):
    """Retry rate limits and timeouts, waiting longer each time."""
    for attempt in range(max_retries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            err = str(exc).lower()
            transient = any(t in err for t in ("429", "503", "rate limit", "resource_exhausted", "overloaded", "timeout"))
            if not transient or attempt == max_retries - 1:
                raise
            wait_s = base_delay * (2 ** attempt) + random.uniform(0.5, 2.0)
            log.warning("[RETRY %d/%d] %s - waiting %.1fs", attempt + 1, max_retries - 1, type(exc).__name__, wait_s)
            time.sleep(wait_s)


def _call_gemini(prompt: str, schema: type[BaseModel], model: str, temperature: float):
    response = _gemini_client().models.generate_content(
        model=model,
        contents=prompt,
        config={
            "response_mime_type": "application/json",
            "response_json_schema": schema.model_json_schema(),
            "temperature": temperature,
        },
    )
    return schema.model_validate_json(response.text)


def _call_groq(prompt: str, schema: type[BaseModel], model: str, temperature: float):
    api_key = env("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set (fallback unavailable).")
    resp = requests.post(
        GROQ_API_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "strict": False, "schema": schema.model_json_schema()},
            },
        },
        timeout=120,
    )
    resp.raise_for_status()
    return schema.model_validate_json(resp.json()["choices"][0]["message"]["content"])


def run_agent(
    prompt: str,
    schema: type[BaseModel],
    gemini_model: str = GEMINI_STRONG_MODEL,
    groq_model: str = GROQ_STRONG_MODEL,
    temperature: float = 0.2,
):
    """Try Gemini first, then Groq."""
    try:
        return _call_with_backoff(lambda: _call_gemini(prompt, schema, gemini_model, temperature))
    except Exception as gemini_err:  # noqa: BLE001
        log.warning("Gemini (%s) failed: %s. Falling back to Groq (%s).", gemini_model, gemini_err, groq_model)
        return _call_with_backoff(lambda: _call_groq(prompt, schema, groq_model, temperature))


# Added to prompts so output is always English

ENGLISH_ONLY_RULE = (
    "LANGUAGE RULE: The transcript may be in English, Hindi (Devanagari) or romanised Hindi/Hinglish. "
    "ALWAYS write your output in clear, plain English only. If the source is Hindi, translate the meaning "
    "faithfully (do not transliterate sentences). Keep standard technical terms, product names, code and "
    "formulas in their usual English form."
)


# Guardrail

def guardrail_agent(transcript: str) -> str:
    """Return 'english' or 'hindi', or raise if the video is not usable."""
    words = transcript.split()
    if len(words) < 120:
        raise GuardrailRejection(f"Transcript too short ({len(words)} words); nothing to build notes from.")

    sample = " ".join(words[:500])
    prompt = (
        "You are a strict content guardrail agent. Decide (1) whether this transcript is educational, "
        "informative, academic, technical, business, financial, scientific, or career/skill-building, and "
        "(2) its main spoken language.\n"
        "Reject vlogs, music lyrics, comedy skits, gaming streams, unboxing, ads, or random chatter.\n"
        "Only English and Hindi (including romanised Hindi/Hinglish) are supported; anything else is 'other'.\n\n"
        f"EXCERPT:\n{sample}"
    )
    result: RelevanceResult = run_agent(
        prompt, RelevanceResult, gemini_model=GEMINI_FAST_MODEL, groq_model=GROQ_FAST_MODEL, temperature=0.0
    )
    if result.language not in SUPPORTED_LANGUAGES:
        raise GuardrailRejection("Unsupported language. Only English and Hindi videos are supported.")
    if not result.is_educational:
        raise GuardrailRejection(f"Not educational content ({result.topic}): {result.reason}")
    return result.language


# Per-chunk notes

def deep_notes_agent(
    transcript: str,
    checkpoint_path: Path | None = None,
    language: str = "english",
    on_progress: ProgressFn = _noop,
) -> list[str]:
    """Take notes chunk by chunk, saving each one so a failed run can resume."""
    max_words = CHUNK_MAX_WORDS_HINDI if language == "hindi" else CHUNK_MAX_WORDS
    chunks = chunk_transcript(transcript, max_words=max_words)
    total = len(chunks)

    cached: dict = {}
    if checkpoint_path and checkpoint_path.exists():
        try:
            cached = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cached = {}
        if cached.get("_meta", {}).get("total") != total:  # chunk count changed, old checkpoint is useless
            cached = {}
    cached["_meta"] = {"total": total}

    all_sections: list[str] = []
    prev_context = "None (this is the start of the video)."

    for idx, chunk in enumerate(chunks, start=1):
        on_progress(f"processing_chunk_{idx}_of_{total}", 10 + int(70 * (idx - 1) / total))
        key = str(idx)
        if key in cached:
            log.info("[CHUNK %d/%d] loaded from checkpoint", idx, total)
            chunk_notes = ChunkNotes.model_validate(cached[key])
        else:
            log.info("[CHUNK %d/%d] extracting (%d words)", idx, total, len(chunk.split()))
            prompt = (
                "You are a meticulous note-taker across all subjects (tech, business, finance, science, humanities). "
                f"You are processing Part {idx} of {total} of a video transcript.\n"
                f"{ENGLISH_ONLY_RULE}\n"
                f"PREVIOUS CHUNK CONTEXT: {prev_context}\n\n"
                "Extract all important concepts, frameworks, workflows, comparisons, examples, analogies, "
                "formulas, code snippets (if any), trade-offs, and key nuances from THIS chunk.\n"
                "Rules: Do NOT skip anything important. Stay strictly grounded in the transcript. "
                "Do not invent facts or use slang.\n\n"
                f"TRANSCRIPT CHUNK {idx}/{total}:\n{chunk}"
            )
            chunk_notes = run_agent(
                prompt, ChunkNotes, gemini_model=GEMINI_FAST_MODEL, groq_model=GROQ_STRONG_MODEL, temperature=0.1
            )
            cached[key] = chunk_notes.model_dump()
            if checkpoint_path:
                checkpoint_path.write_text(json.dumps(cached, indent=2, ensure_ascii=False), encoding="utf-8")
            if idx < total:
                time.sleep(CHUNK_PACING_SECONDS)

        all_sections.extend(chunk_notes.raw_sections)
        prev_context = chunk_notes.ending_context

    return all_sections


def compress_raw_notes_if_needed(
    raw_sections: list[str], max_words: int = 12000, on_progress: ProgressFn = _noop
) -> str:
    """Merge the notes first if they are too long (very long videos)."""
    joined = "\n\n".join(raw_sections)
    if len(joined.split()) <= max_words:
        return joined

    on_progress("consolidating_notes", 82)
    log.info("[REDUCE] raw notes are large (%d words); consolidating", len(joined.split()))
    sub_chunks = chunk_transcript(joined, max_words=CHUNK_MAX_WORDS, overlap_words=0)
    consolidated: list[str] = []
    for idx, sub in enumerate(sub_chunks, start=1):
        prompt = (
            "Consolidate and deduplicate these raw study notes while preserving EVERY important concept, "
            "formula, comparison, workflow, code snippet, and trade-off. Remove only repetition and filler. "
            "Output English only.\n\n"
            f"NOTES PART {idx}/{len(sub_chunks)}:\n{sub}"
        )
        res = run_agent(prompt, ChunkNotes, gemini_model=GEMINI_FAST_MODEL, groq_model=GROQ_STRONG_MODEL, temperature=0.1)
        consolidated.extend(res.raw_sections)
        if idx < len(sub_chunks):
            time.sleep(CHUNK_PACING_SECONDS)
    return "\n\n".join(consolidated)


# Final structuring

STRUCTURIZER_PROMPT = """You are an expert educator across all domains (technology, business, finance, science, humanities, and career skills), documentation writer, and interview preparation coach.

Convert the provided raw notes / video transcript into comprehensive, accurate, well-structured reference notes suitable for PDF export.

# 0. LANGUAGE
- The source video may have been in English or Hindi. The output MUST be entirely in clear, plain English. Never output Devanagari or Hinglish sentences; keep only standard technical terms, names, code and formulas.

# 1. PRIMARY RULE: STAY WITHIN THE VIDEO'S SCOPE
- Cover all important concepts, frameworks, tools, methods, examples, workflows, and explanations discussed in the video.
- Deduplicate overlapping points from chunked notes and merge related subtopics cleanly.
- Do not introduce unrelated topics or expand the document into a broad textbook on the subject.
- Do not omit important concepts that the speaker explains.
- Maintain the speaker's original meaning and intent, reorganizing only to improve clarity and logical flow.
- Do not turn a brief passing mention into an extensive section.

# 2. USE RELEVANT DOMAIN KNOWLEDGE TO IMPROVE EXPLANATIONS
Using established knowledge from the video's domain (technical, business, finance, science, etc.), you MAY:
- Explain concepts in greater depth and clarify mechanisms, principles, or terminology mentioned briefly by the speaker.
- Provide simple, realistic examples, practical analogies, or valid code snippets (ONLY when programming is discussed).
- Explain mathematical, scientific, or financial formulas, define their variables, and include a brief numerical example when helpful.

Every independent addition MUST be directly relevant to a concept taught in the video, factually accurate, and never claimed as explicitly demonstrated in the video if it was not.

# 3. STRICT ACCURACY, ANTI-HALLUCINATION & TONE
- Accuracy always outweighs length. Never pad content just to make the notes longer.
- Never fabricate facts, statistics, benchmarks, dates, API behavior, commands, or formulas.
- If the speaker makes a factually incorrect statement, provide the correct explanation gently without misrepresenting what was said.
- Tone: Clear, professional, plain English. Explain complex ideas step by step so the reader can understand and re-explain them confidently.
- Strictly avoid slang, hype buzzwords, and clichés (never use phrases like "on steroids", "game-changer", "supercharged", or "magic").

# 4. STRUCTURE & SCHEMA MAPPING
Return valid JSON matching the exact schema:
- `title`, `subtitle`, `footer_title`: Clean guide metadata matching the video's subject.
- `quick_recap_points`: 5-8 crisp, standalone high-yield points for quick pre-interview or pre-exam revision.
- `detailed_sections`: Logically ordered sections covering what each concept is, why it matters, how it works, practical application, advantages/limitations, and key trade-offs. Populate optional fields inside each section ONLY when genuinely useful (otherwise return null):
  - `comparison_table`: Only when comparing multiple related concepts, strategies, or approaches.
  - `pipeline_flow`: Only when explaining an end-to-end process, lifecycle, workflow, or architecture.
  - `analogy`: Prefer realistic domain examples or simple, accurate analogies.
  - `formula`: Use clean Unicode math (√, ², ᵀ, ·, →, ≈) and NEVER raw LaTeX dollar signs ($). Explain variables clearly.
  - `code_example`: ONLY when programming/implementation is relevant; must use valid syntax.
  - `key_points`: Detailed bold-labeled bullets covering all important mechanics and nuances without repetition.
- `interview_section_title` & `interview_questions`: 8-12 relevant interview or conceptual Q&As focused on core ideas, how/why things work, differences, trade-offs, and real-world applications from the video.

Before finalizing, silently verify that every important concept from the video is covered accurately, no unrelated topics or fabricated facts exist, and no slang or LaTeX $ symbols appear.

# SOURCE MATERIAL
{joined}
"""


def structurizer_agent(source_text: str) -> FinalStudyNotes:
    prompt = STRUCTURIZER_PROMPT.replace("{joined}", source_text)
    return run_agent(prompt, FinalStudyNotes, gemini_model=GEMINI_STRONG_MODEL, groq_model=GROQ_STRONG_MODEL, temperature=0.2)
