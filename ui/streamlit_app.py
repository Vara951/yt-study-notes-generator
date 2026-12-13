"""Study Notes Generator web page.
"""

from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st
import streamlit.components.v1 as components

from src import config, pipeline
from src.agents import GuardrailRejection
from src.pdf_builder import render_html
from src.schemas import FinalStudyNotes
from src.transcript import TranscriptError, get_video_id

st.set_page_config(
    page_title="Study Notes Generator",
    page_icon="📝",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# Page styles. The top padding keeps the badge below Streamlit's top bar.
st.markdown(
    """
    <style>
      .block-container { padding-top: 4.5rem; padding-bottom: 3rem; max-width: 820px; }
      .hero-badge {
        display: inline-block; padding: 5px 12px; border-radius: 999px;
        background: #eff6ff; color: #1d4ed8; font-size: 0.78rem;
        font-weight: 600; letter-spacing: 0.5px; line-height: 1.3;
        margin-bottom: 0.75rem;
      }
      .hero-title { font-size: 2.2rem; font-weight: 700; margin: 0; line-height: 1.2; color: #0f172a; }
      .hero-sub { color: #475569; font-size: 1rem; line-height: 1.6; margin: 0.6rem 0 1.6rem 0; }
      .result-card {
        border: 1px solid #e2e8f0; border-left: 4px solid #2563eb;
        border-radius: 10px; padding: 1rem 1.2rem; background: #f8fafc;
        margin-bottom: 1rem;
      }
      .result-title { font-size: 1.15rem; font-weight: 700; color: #0f172a; margin: 0 0 0.25rem 0; }
      .result-meta { font-size: 0.86rem; color: #475569; margin: 0; }
      iframe { border: 1px solid #cbd5e1 !important; border-radius: 10px; background: #ffffff; }
    </style>
    """,
    unsafe_allow_html=True,
)

# keep results so Download doesn't reset the page
st.session_state.setdefault("result", None)
st.session_state.setdefault("url_input", "")


def reset_app() -> None:
  """Clear the notes and URL box."""
  st.session_state["result"] = None
  st.session_state["url_input"] = ""


def make_pdf_filename(title: str | None, video_id: str) -> str:
  """PDF file name based on the notes title."""
  if not title:
    return f"{video_id}_notes.pdf"
  clean = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")[:80].rstrip("_")
  if not clean:
    return f"{video_id}_notes.pdf"
  return f"{clean}.pdf" if "notes" in clean.lower() else f"{clean}_Notes.pdf"


def format_step(status: str) -> str:
  """Turn a pipeline status into a progress message."""
  s = status.lower().strip()
  if "cache" in s:
    return "⚡ Found cached notes — loading instantly..."
  if "transcript" in s or "fetch" in s:
    return "🎧 Pulling and cleaning the YouTube transcript..."
  if "guardrail" in s or "check" in s:
    return "🛡️ Verifying educational & study relevance..."
  if "chunk" in s:
    return f"🧠 Deep-reading video content ({s.replace('_', ' ')})..."
  if "reduce" in s or "compress" in s or "merge" in s:
    return "🧩 Connecting concepts and removing repetition..."
  if "structur" in s or "polish" in s or "format" in s:
    return "✨ Writing simple explanations, tables & knowledge-check Q&As..."
  if "pdf" in s or "render" in s:
    return "📄 Typesetting your clean A4 PDF..."
  if "done" in s or "complete" in s:
    return "✅ Study notes PDF is ready!"
  return f"⚙️ {status.replace('_', ' ').capitalize()}..."


# Header
st.markdown('<div class="hero-badge">AI-POWERED LEARNING ASSISTANT</div>', unsafe_allow_html=True)
st.markdown('<h1 class="hero-title">Study Notes Generator</h1>', unsafe_allow_html=True)
st.markdown(
    '<p class="hero-sub">'
    "Focus on learning, this tool handles the note-taking. Paste any YouTube lecture to get "
    "clean, structured notes for quick revision, clearer understanding, and targeted questions "
    "to test your knowledge. For now, the limit for smooth responses is up to 3hrs"
    "</p>",
    unsafe_allow_html=True,
)

config.ensure_dirs()

# check API keys
missing = [k for k in ("GEMINI_API_KEY",) if not config.env(k)]
if not (config.env("TRANSCRIPT_API_KEY") or config.env("YOUTUBE_TRANSCRIPT_IO_TOKEN")):
  missing.append("TRANSCRIPT_API_KEY or YOUTUBE_TRANSCRIPT_IO_TOKEN")
if missing:
  st.warning("Missing in `.env`: " + ", ".join(missing))

# Input screen
if st.session_state["result"] is None:
  with st.form("notes_form", border=False):
    url = st.text_input(
        "YouTube URL",
        key="url_input",
        placeholder="https://www.youtube.com/watch?v=...",
    )

    with st.expander("Advanced options"):
      rerun = st.checkbox(
          "Re-run AI steps (regenerates notes & PDF while keeping the saved transcript)"
      )

    generate_clicked = st.form_submit_button(
        "Generate Study Notes",
        type="primary",
        use_container_width=True,
    )

  if generate_clicked:
    if not url.strip():
      st.warning("Please paste a YouTube URL first.")
      st.stop()

    try:
      video_id = get_video_id(url)
    except ValueError as exc:
      st.error(str(exc))
      st.stop()

    if rerun:
      pipeline.clear_cache(video_id)
    elif pipeline.is_cached(video_id):
      st.toast("Loaded from local cache — instant & free!", icon="⚡")

    progress_bar = st.progress(0)
    seen_steps: list[str] = []

    with st.status("Starting your study notes pipeline...", expanded=True) as status_box:
      step_placeholder = st.empty()

      def on_progress(status: str, pct: int) -> None:
        clamped = min(max(int(pct), 0), 100)
        progress_bar.progress(clamped)
        pretty = format_step(status)
        status_box.update(label=f"{pretty} ({clamped}%)")
        if not seen_steps or seen_steps[-1] != pretty:
          seen_steps.append(pretty)
          step_placeholder.markdown("\n\n".join(seen_steps))

      try:
        pdf_path = pipeline.generate_notes(video_id, on_progress=on_progress)
      except GuardrailRejection as exc:
        status_box.update(label="Video rejected by relevance check", state="error")
        st.error(f"This video can't be converted into study notes: {exc}")
        st.stop()
      except TranscriptError as exc:
        status_box.update(label="Transcript unavailable", state="error")
        st.error(str(exc))
        st.stop()
      except Exception as exc:  # noqa: BLE001
        status_box.update(label="Pipeline error", state="error")
        st.exception(exc)
        st.stop()

      progress_bar.progress(100)
      status_box.update(label="✅ Study notes PDF ready!", state="complete", expanded=False)

    notes_json = config.NOTES_DIR / f"{video_id}.json"
    notes = (
        FinalStudyNotes.model_validate_json(notes_json.read_text(encoding="utf-8"))
        if notes_json.exists()
        else None
    )

    st.session_state["result"] = {
        "video_id": video_id,
        "pdf_bytes": pdf_path.read_bytes(),
        "pdf_name": make_pdf_filename(notes.title if notes else None, video_id),
        "html_preview": render_html(notes) if notes else None,
        "title": notes.title if notes else f"Study Notes ({video_id})",
        "subtitle": notes.subtitle if notes else "",
        "recap_points": notes.quick_recap_points if notes else [],
        "section_count": len(notes.detailed_sections) if notes else 0,
        "qa_count": len(notes.interview_questions) if notes else 0,
    }
    st.rerun()

# Results screen
if st.session_state["result"] is not None:
  res = st.session_state["result"]

  st.markdown(
      f"""
      <div class="result-card">
        <div class="result-title">{res["title"]}</div>
        <p class="result-meta">
          {res["section_count"]} detailed sections &nbsp;•&nbsp; {res["qa_count"]} review Q&As &nbsp;•&nbsp; Video ID: <code>{res["video_id"]}</code>
        </p>
      </div>
      """,
      unsafe_allow_html=True,
  )

  col1, col2 = st.columns([2, 1])
  with col1:
    st.download_button(
        "⬇️ Download PDF Notes",
        data=res["pdf_bytes"],
        file_name=res["pdf_name"],
        mime="application/pdf",
        type="primary",
        use_container_width=True,
    )
  with col2:
    st.button(
        "🔄 Try another video",
        on_click=reset_app,
        use_container_width=True,
    )

  if res["html_preview"]:
    tab_preview, tab_recap = st.tabs(["📄 PDF Preview", "⚡ Quick Recap"])
    with tab_preview:
      components.html(res["html_preview"], height=520, scrolling=True)
    with tab_recap:
      if res["subtitle"]:
        st.caption(res["subtitle"])
      for pt in res["recap_points"]:
        st.markdown(f"- **{pt.label}:** {pt.detail}")
