"""HTML template for the notes and PDF export with Playwright."""
from __future__ import annotations

import html
import os
from pathlib import Path

from jinja2 import Template

from .schemas import FinalStudyNotes

PDF_TEMPLATE = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body { font-family: Arial, Helvetica, sans-serif; font-size: 10pt; line-height: 1.5; color: #1e293b; margin: 0; }
  .eyebrow { font-size: 8.5pt; font-weight: bold; letter-spacing: 1px; color: #1d4ed8; text-transform: uppercase; margin-bottom: 4px; }
  h1 { font-size: 20pt; color: #0f172a; margin: 0 0 6px 0; line-height: 1.2; }
  .subtitle { font-size: 9.8pt; color: #475569; margin: 0 0 16px 0; padding-bottom: 12px; border-bottom: 2px solid #1d4ed8; }
  .recap-box { background: #eff6ff; border: 1px solid #bfdbfe; border-left: 4px solid #1d4ed8; border-radius: 4px; padding: 12px 14px; margin-bottom: 18px; }
  .recap-title { font-size: 9.5pt; font-weight: bold; letter-spacing: 0.5px; color: #1e3a8a; text-transform: uppercase; margin: 0 0 8px 0; }
  .recap-box ul { margin: 0; padding-left: 16px; }
  .recap-box li { margin-bottom: 6px; }
  h2 { font-size: 13.5pt; color: #0f172a; border-bottom: 1.5px solid #cbd5e1; padding-bottom: 4px; margin: 20px 0 8px 0; break-after: avoid; }
  p { margin: 0 0 8px 0; }
  .lead { margin-top: 10px; break-after: avoid; }
  .bridge { margin-top: 10px; color: #334155; font-style: italic; }
  table { width: 100%; border-collapse: collapse; margin: 10px 0 14px 0; font-size: 9.3pt; }
  thead { display: table-header-group; }
  th { background: #1e3a8a; color: #ffffff; text-align: left; padding: 7px 9px; border: 1px solid #1e3a8a; }
  td { padding: 7px 9px; border: 1px solid #cbd5e1; vertical-align: top; }
  tbody tr:nth-child(even) { background: #f8fafc; }
  tr { break-inside: avoid; }
  .flow-container { margin: 10px 0 14px 0; }
  .flow-io { background: #0f172a; color: #ffffff; font-weight: bold; font-size: 9.3pt; padding: 7px 12px; border-radius: 4px; text-align: center; break-inside: avoid; }
  .flow-step { background: #f8fafc; border: 1px solid #94a3b8; border-left: 4px solid #2563eb; border-radius: 4px; padding: 8px 12px; break-inside: avoid; }
  .flow-step-title { font-weight: bold; color: #1e3a8a; font-size: 9.5pt; margin-bottom: 4px; }
  .flow-step ul { margin: 0; padding-left: 16px; font-size: 9.2pt; }
  .flow-step li { margin-bottom: 3px; }
  .flow-arrow { text-align: center; color: #2563eb; font-size: 11pt; line-height: 1.2; margin: 3px 0; }
  .analogy-box { background: #fefce8; border-left: 4px solid #ca8a04; padding: 9px 12px; margin: 10px 0; border-radius: 0 4px 4px 0; break-inside: avoid; }
  .formula-box { background: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 4px; padding: 8px 12px; margin: 10px 0; text-align: center; font-family: "Segoe UI", Arial, sans-serif; font-weight: bold; font-size: 10.5pt; color: #0f172a; break-inside: avoid; }
  .code-box { background: #0f172a; color: #e2e8f0; border-radius: 4px; padding: 10px 12px; margin: 10px 0; font-family: Consolas, "Courier New", monospace; font-size: 8.8pt; line-height: 1.45; white-space: pre-wrap; word-break: break-word; break-inside: avoid; }
  .key-points { margin: 8px 0 12px 0; padding-left: 18px; }
  .key-points li { margin-bottom: 6px; }
  .qa-item { margin-bottom: 12px; break-inside: avoid; }
  .qa-q { font-weight: bold; color: #1e3a8a; margin-bottom: 3px; }
  .qa-a { margin: 0; color: #1e293b; }
</style>
</head>
<body>
  <div class="eyebrow">STUDY, INTERVIEW &amp; REFERENCE NOTES</div>
  <h1>{{ notes.title }}</h1>
  <p class="subtitle">{{ notes.subtitle }}</p>

  <div class="recap-box">
    <div class="recap-title">QUICK RECAP &amp; HIGH-YIELD REVISION</div>
    <ul>
      {% for pt in notes.quick_recap_points %}
        <li><strong>{{ pt.label }}:</strong> {{ pt.detail }}</li>
      {% endfor %}
    </ul>
  </div>

  {% for sec in notes.detailed_sections %}
    <h2>{{ loop.index }}. {{ sec.heading }}</h2>
    <p>{{ sec.intro }}</p>

    {% if sec.key_points %}
      <ul class="key-points">
        {% for pt in sec.key_points %}
          <li><strong>{{ pt.label }}:</strong> {{ pt.detail }}</li>
        {% endfor %}
      </ul>
    {% endif %}
    {% if sec.analogy %}
      <div class="analogy-box"><strong>{{ sec.analogy.label }}:</strong> {{ sec.analogy.detail }}</div>
    {% endif %}

    {% if sec.comparison_table %}
      <p class="lead">{{ sec.table_intro or "The table below puts these side by side." }}</p>
      <table>
        <thead>
          <tr>
            {% for header in sec.comparison_table.headers %}
              <th>{{ header }}</th>
            {% endfor %}
          </tr>
        </thead>
        <tbody>
          {% for row in sec.comparison_table.rows %}
            <tr>
              {% for cell in row %}
                <td>{% if loop.first %}<strong>{{ cell }}</strong>{% else %}{{ cell }}{% endif %}</td>
              {% endfor %}
            </tr>
          {% endfor %}
        </tbody>
      </table>
    {% endif %}

    {% if sec.pipeline_flow %}
      <p class="lead">{{ sec.flow_intro or "The steps below show how this happens, in order." }}</p>
      <div class="flow-container">
        <div class="flow-io">{{ sec.pipeline_flow.input_label }}</div>
        {% for step in sec.pipeline_flow.steps %}
          <div class="flow-arrow">&#9660;</div>
          <div class="flow-step">
            <div class="flow-step-title">{{ step.step_title }}</div>
            <ul>
              {% for b in step.bullets %}
                <li>{{ b }}</li>
              {% endfor %}
            </ul>
          </div>
        {% endfor %}
        <div class="flow-arrow">&#9660;</div>
        <div class="flow-io">{{ sec.pipeline_flow.output_label }}</div>
      </div>
    {% endif %}

    {% if sec.formula %}
      <p class="lead">{{ sec.formula_intro or "This can be written as a formula:" }}</p>
      <div class="formula-box">{{ sec.formula }}</div>
    {% endif %}

    {% if sec.code_example %}
      <p class="lead">{{ sec.code_intro or "Here is how it looks in code:" }}</p>
      <pre class="code-box"><code>{{ sec.code_example }}</code></pre>
    {% endif %}

    {% if sec.bridge %}
      <p class="bridge">{{ sec.bridge }}</p>
    {% endif %}
  {% endfor %}

  <h2>{{ notes.detailed_sections | length + 1 }}. {{ notes.interview_section_title }}</h2>
  {% for qa in notes.interview_questions %}
    <div class="qa-item">
      <div class="qa-q">Q{{ loop.index }}. {{ qa.question }}</div>
      <p class="qa-a">{{ qa.answer }}</p>
    </div>
  {% endfor %}
</body>
</html>
"""

_template = Template(PDF_TEMPLATE, autoescape=True)  # escape model output


def render_html(notes: FinalStudyNotes) -> str:
    return _template.render(notes=notes)


def create_pdf(notes: FinalStudyNotes, output_pdf: Path) -> Path:
    """Save the notes as an A4 PDF using headless Chromium."""
    from playwright.sync_api import sync_playwright  # only needed when making a PDF

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    tmp_pdf = output_pdf.with_suffix(".pdf.tmp")  # renamed when done, so no half-written PDF

    footer_html = f"""
    <div style="width:100%; font-family:Arial,Helvetica,sans-serif; font-size:8.5pt; color:#64748b;
                border-top:0.75pt solid #cbd5e1; padding:4pt 1.8cm 0 1.8cm;
                display:flex; justify-content:space-between; box-sizing:border-box;">
      <span>{html.escape(notes.footer_title)}</span>
      <span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span>
    </div>
    """

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = browser.new_page()
            page.set_content(render_html(notes), wait_until="load")
            page.pdf(
                path=str(tmp_pdf),
                format="A4",
                print_background=True,
                display_header_footer=True,
                header_template="<div></div>",
                footer_template=footer_html,
                margin={"top": "1.8cm", "right": "1.8cm", "bottom": "2.1cm", "left": "1.8cm"},
            )
        finally:
            browser.close()

    os.replace(tmp_pdf, output_pdf)
    return output_pdf
