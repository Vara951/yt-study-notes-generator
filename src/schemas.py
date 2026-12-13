"""Data models for the model responses and the API."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class RelevanceResult(BaseModel):
    is_educational: bool = Field(
        description="True if educational, informative, academic, technical, business, financial, scientific, or skill-building; False for vlogs, music, gaming, pranks, ads, or casual chatter."
    )
    language: Literal["english", "hindi", "other"] = Field(
        description="Main spoken language of the transcript. Use 'hindi' for Hindi in Devanagari OR romanised Hindi/Hinglish; 'english' for English; 'other' for any other language."
    )
    topic: str = Field(description="Short detected topic and domain.")
    reason: str = Field(description="One-sentence reason for pass/fail.")


class ChunkNotes(BaseModel):
    raw_sections: list[str] = Field(
        description="Comprehensive, detailed ENGLISH notes covering every important concept, framework, workflow, comparison, example, formula, code snippet (if relevant), and nuance in this chunk."
    )
    ending_context: str = Field(
        description="1-2 sentences (English) summarizing the final concept being discussed at the end of this chunk so the next chunk has continuity."
    )


class LabeledPoint(BaseModel):
    label: str = Field(description="Short bold lead-in title (e.g., 'Core Principle', 'Key Trade-off', or 'Why It Matters')")
    detail: str = Field(description="Clear, plain-English explanation")


class ComparisonTable(BaseModel):
    headers: list[str] = Field(description="Column headers, e.g. ['Dimension', 'Option A', 'Option B']")
    rows: list[list[str]] = Field(description="Table rows matching the number of headers")


class PipelineStep(BaseModel):
    step_title: str = Field(description="Short uppercase step title, e.g. '1. PROBLEM DEFINITION'")
    bullets: list[str] = Field(description="2-4 crisp bullets explaining what happens in this stage")


class PipelineFlow(BaseModel):
    input_label: str = Field(description="Starting point / input label, e.g. '[INPUT] ...'")
    steps: list[PipelineStep] = Field(description="Ordered steps in the end-to-end process, workflow, or framework")
    output_label: str = Field(description="Final outcome / output label, e.g. '[OUTPUT] ...'")


class DetailedSection(BaseModel):
    heading: str = Field(description="Section title without leading number (template adds 1., 2., etc.)")
    intro: str = Field(description="Simple, intuitive opening explanation of the concept")
    comparison_table: ComparisonTable | None = Field(
        default=None,
        description="Include only when contrasting two or more related concepts, models, strategies, or approaches",
    )
    pipeline_flow: PipelineFlow | None = Field(
        default=None,
        description="Include only when explaining a step-by-step process, workflow, lifecycle, or system architecture",
    )
    analogy: LabeledPoint | None = Field(
        default=None,
        description="Optional practical analogy or realistic example to clarify a tricky concept",
    )
    formula: str | None = Field(
        default=None,
        description="Optional equation/formula in clean Unicode math (√, ², ᵀ, ·, →, ≈) with variable explanation. Never use raw LaTeX $ symbols.",
    )
    code_example: str | None = Field(
        default=None,
        description="Optional short, valid, runnable code snippet ONLY when the video discusses programming or implementation",
    )
    key_points: list[LabeledPoint] = Field(
        default_factory=list,
        description="Detailed breakdown points with bold lead-ins covering mechanisms, principles, trade-offs, and nuances",
    )


class InterviewQA(BaseModel):
    question: str = Field(description="High-value interview or conceptual review question grounded in the video's topics (without Q1/Q2 prefix)")
    answer: str = Field(description="Simple, crisp, accurate answer ready to explain in an interview or exam")


class FinalStudyNotes(BaseModel):
    title: str = Field(description="Main guide title, e.g. 'Supply & Demand Explained - Simple & Complete Guide'")
    subtitle: str = Field(description="1-2 line overview of all major topics covered in the notes")
    footer_title: str = Field(description="Short title for page footer, e.g. 'Supply & Demand - Complete Study & Interview Notes'")
    quick_recap_points: list[LabeledPoint] = Field(description="5-8 high-yield quick recap points with bold lead-in labels for fast revision")
    detailed_sections: list[DetailedSection] = Field(description="Thorough, logically ordered study sections covering every important concept from the video")
    interview_section_title: str = Field(description="Heading for the final Q&A section, e.g. 'Most-Asked Interview & Review Questions with Simple Answers'")
    interview_questions: list[InterviewQA] = Field(description="8-12 relevant interview or conceptual questions with concise, accurate answers")


# API models

class NoteRequest(BaseModel):
    youtube_url: str = Field(description="A YouTube watch / youtu.be / shorts / embed / live URL")


class JobOut(BaseModel):
    job_id: str
    video_id: str
    state: Literal["queued", "running", "completed", "failed"]
    status: str = Field(description="extracting | checking_content | processing_chunk_4_of_12 | consolidating_notes | structuring_notes | rendering_pdf | completed | failed")
    progress: int = Field(description="0-100")
    error: str | None = None
    error_kind: Literal["rejected", "error"] | None = Field(
        default=None, description="'rejected' = guardrail (not educational / unsupported language); 'error' = technical failure"
    )
    cached: bool = False
    download_url: str | None = None
