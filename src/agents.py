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
    "ALWAYS write your output in clear, plain, grammatically correct English only. If the source is Hindi, "
    "translate the meaning faithfully and rebuild each sentence the natural English way (never translate word "
    "for word or transliterate). Keep standard technical terms, product names, code and formulas in their "
    "usual English form."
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
                "You are an experienced expert in whatever field this video is about (first work out the field "
                "from the transcript), and a careful note-taker. "
                f"You are processing Part {idx} of {total} of a video transcript.\n"
                f"{ENGLISH_ONLY_RULE}\n"
                f"PREVIOUS CHUNK CONTEXT: {prev_context}\n\n"
                "Capture EVERYTHING the speaker teaches in THIS chunk: concepts, definitions, reasons, steps, "
                "comparisons, examples, analogies, numbers, formulas, code, trade-offs, warnings and advice.\n"
                "Rules:\n"
                "- Write complete, correct sentences, not fragments. Each point must make sense on its own.\n"
                "- Keep the speaker's reasoning (why and how), not only the names of topics.\n"
                "- The transcript is spoken and may be auto-captioned. Remove filler, repetition, greetings and "
                "promotions. Fix an obviously misheard word only when the context makes the correct word certain.\n"
                "- Record only what is in this chunk. Do not add outside facts at this stage and do not use slang.\n\n"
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
            "You are an expert in the subject of these study notes. Merge repeated points while preserving EVERY "
            "important concept, reason, example, number, formula, comparison, workflow, code snippet and trade-off. "
            "Remove only true repetition and filler; do not shorten explanations or add new facts. "
            "Write complete, grammatically correct English sentences.\n\n"
            f"NOTES PART {idx}/{len(sub_chunks)}:\n{sub}"
        )
        res = run_agent(prompt, ChunkNotes, gemini_model=GEMINI_FAST_MODEL, groq_model=GROQ_STRONG_MODEL, temperature=0.1)
        consolidated.extend(res.raw_sections)
        if idx < len(sub_chunks):
            time.sleep(CHUNK_PACING_SECONDS)
    return "\n\n".join(consolidated)


# Final structuring

STRUCTURIZER_PROMPT = """You are an experienced expert and a gifted teacher in the exact field of the source material below. First work out what that field is, then write as someone who has practised and taught it for years.

Turn the source material (notes taken from a video) into study notes for a PDF. The reader has watched the video and wants to (1) revise it quickly, (2) understand every part of it properly, and (3) test themselves.

# 0. LANGUAGE AND GRAMMAR
- The video may have been in English or Hindi. Write entirely in clear, plain, grammatically correct English. Never output Devanagari or Hinglish sentences; keep only standard technical terms, names, code and formulas.
- Write natural, complete sentences with correct articles (a, an, the), verb agreement, tenses and punctuation. Never copy broken spoken phrasing from the source.
- This applies to every field, including headings, bullets, table cells and answers. Bullets may be short, but must still read correctly.

# 1. EXPLAIN SIMPLY
- Write for an intelligent beginner who is new to this subject. Simple words do not mean shallow content.
- Use short sentences, one idea in each. Prefer everyday words to difficult ones.
- Define every technical term or abbreviation in plain words the first time it appears.
- For each concept, explain in this order where it applies: what it is (in one simple line), why it matters, how it works step by step, and an example.
- Do not just name an idea. Explain it so the reader could teach it to someone else.

# 2. COVER THE WHOLE VIDEO
- Include every concept, method, example, number, piece of advice and explanation in the source. Do not skip or compress away anything the speaker teaches.
- Merge repeated points and arrange topics in a logical order, without changing the speaker's meaning.
- Do not turn a passing mention into a long section.

# 3. GO BEYOND THE VIDEO ONLY TO MAKE IT CLEARER
- Use your own expert knowledge to fill gaps, explain the reasoning, add a simple example or analogy, or show a small worked calculation or code sample, whenever it helps the reader understand something the video covers.
- Do not add unrelated topics.
- Never present your own addition as something the speaker said.

# 4. ACCURACY
- Never invent facts, statistics, dates, names, quotes, commands, formulas or product behaviour. If you are not sure, leave it out.
- If the speaker says something factually wrong, state the correct point politely and clearly.
- If a word or number in the source looks garbled and you cannot be sure of it, do not guess.
- Accuracy matters more than length. No padding, no hype, no slang, no clichés such as "game-changer", "supercharged" or "magic".

# 5. TELL IT AS ONE CONNECTED STORY
- Before writing, plan the path: the starting problem or basic idea, then what builds on it, then what builds on that. Order the sections along this path, even if the video jumped around.
- Every idea must be introduced before it is used. Never mention something as if the reader already knows it.
- Each section `intro` starts from where the previous section ended and says why this topic comes next. The first one starts from the basics.
- Inside a section, `key_points` follow one another in order (this happens, which causes that, so we then do this). They are not a random list of facts. Link them with words such as "because", "so", "next" and "however".
- `bridge` closes the section and raises the question that the next section answers.
- Vary the wording of these links so they do not sound repetitive.

# 6. STRUCTURE (return valid JSON matching the schema)
- `title`, `subtitle`, `footer_title`: short, accurate and grammatical.
- `quick_recap_points`: 5-8 points, in the same order as the story, that let the reader revise the whole video in about two minutes. Each gives the actual takeaway, not just the topic name.
- `detailed_sections`: the full explanation. On the page each section reads in this order: intro, key_points, analogy, then any table, flow, formula or code, then bridge. Most of the content belongs in `intro` and `key_points`.
- `interview_questions`: 8-12 questions that test real understanding (why, how, difference between, what would happen if, apply it to a situation). Order them from easy to harder. Answers are simple, complete and based on what the notes explain.
- `interview_section_title`: a heading that suits the subject (for example "Test Your Understanding").

# 7. OPTIONAL VISUALS: the default is null
A visual only supports what the text has already explained. It never introduces a new idea.
Add one only if it is clearly easier to understand than plain text. Many sections, and some whole videos, need none.
Whenever you add one, you must also write its lead-in (`table_intro`, `flow_intro`, `formula_intro` or `code_intro`), saying what it shows and why the reader should look at it.
- `comparison_table`: only for two or more things compared on two or more points. Every row must have exactly as many cells as there are headers.
- `pipeline_flow`: only for a real sequence of three or more steps where the order matters. A plain list of items is not a flow. Use plain labels, without tags like [INPUT] or [OUTPUT].
- `analogy`: only for a genuinely difficult idea.
- `formula`: only when a real formula is relevant. Use Unicode math (√, ², ᵀ, ·, →, ≈), never LaTeX $ signs, and explain each symbol.
- `code_example`: only when the video is about programming. The code must be valid.

# FINAL CHECK (do this silently before answering)
- Is everything in the source covered?
- Reading only the text from start to end, does it flow as one story with no sudden jumps?
- Does every table, flow, formula and code sample have a lead-in and follow its explanation?
- Would a beginner understand each explanation on first reading?
- Is every sentence grammatically correct?
- Is anything invented or unrelated? Remove it.
- Is any table or flow unnecessary? Set it to null.

# SOURCE MATERIAL
{joined}
"""


def structurizer_agent(source_text: str) -> FinalStudyNotes:
    prompt = STRUCTURIZER_PROMPT.replace("{joined}", source_text)
    return run_agent(prompt, FinalStudyNotes, gemini_model=GEMINI_STRONG_MODEL, groq_model=GROQ_STRONG_MODEL, temperature=0.2)
