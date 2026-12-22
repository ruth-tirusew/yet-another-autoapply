"""Compile CV template presets into Jinja HTML templates."""

from __future__ import annotations

import json
from pathlib import Path

from src.config import ROOT
from src.cv_templates.models import CvTemplatePreset, SectionPreset

PARTIALS_DIR = ROOT / "templates" / "cv" / "_partials"

_SECTION_PARTIALS = {
    "basics": "basics.jinja",
    "summary": "summary.jinja",
    "work": "work.jinja",
    "projects": "projects.jinja",
    "education": "education.jinja",
    "certificates": "certificates.jinja",
    "languages": "languages.jinja",
}


def _load_partial(name: str) -> str:
    path = PARTIALS_DIR / name
    return path.read_text(encoding="utf-8")


def _heading_size(scale: str) -> tuple[str, str, str]:
    if scale == "compact":
        return "24px", "15px", "14px"
    if scale == "large":
        return "32px", "19px", "16px"
    return "28px", "17px", "15px"


def _build_css(preset: CvTemplatePreset) -> str:
    h1, h2, h3 = _heading_size(preset.typography.heading_scale)
    page = preset.page
    typo = preset.typography
    colors = preset.colors
    compact = preset.layout == "compact"
    line_height = "1.3" if compact else "1.4"
    section_margin = "8px" if compact else "10px"
    entry_gap = "6px" if compact else "8px"
    contact_size = "12px" if compact else "13px"

    css = f"""
@page {{
  size: {page.size};
  margin: {page.margin};
}}
* {{
  box-sizing: border-box;
}}
html {{
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}}
body {{
  font-family: {typo.font_family};
  max-width: {page.max_width};
  margin: {page.margin} auto;
  padding: 0 16px;
  line-height: {line_height};
  color: {colors.text};
  background: #fff;
  font-size: {typo.body_size};
}}
p {{
  margin: 0;
}}
.header {{
  text-align: center;
  margin-bottom: {section_margin};
}}
h1 {{
  margin: 0;
  color: {colors.heading};
  font-size: {h1};
  font-weight: 400;
  line-height: 1.2;
}}
.headline {{
  color: {colors.heading};
  font-size: {h3};
}}
.contact {{
  color: {typo.meta_color};
  font-size: {contact_size};
}}
.section {{
  margin-top: {section_margin};
}}
h2 {{
  margin: 0 0 {entry_gap};
  padding-bottom: 1px;
  border-bottom: 1px solid {colors.border};
  color: {colors.heading};
  font-size: {h2};
  font-weight: 400;
  line-height: 1.3;
  break-after: avoid;
  page-break-after: avoid;
}}
h3 {{
  margin: 0;
  color: {colors.text};
  font-size: inherit;
  font-weight: 400;
  line-height: inherit;
}}
.org {{
  font-style: italic;
}}
.entry {{
  margin-bottom: {entry_gap};
  break-inside: avoid;
  page-break-inside: avoid;
}}
.entry-compact {{
  margin-bottom: 2px;
}}
.entry:last-child {{
  margin-bottom: 0;
}}
.entry-head {{
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 12px;
  break-after: avoid;
  page-break-after: avoid;
}}
.dates {{
  flex-shrink: 0;
  white-space: nowrap;
}}
.entry-summary {{
  margin: 1px 0;
}}
ul {{
  margin: 1px 0 0;
  padding-left: 18px;
}}
li {{
  margin-bottom: 1px;
}}
.summary {{
  margin: 0;
}}
.skill-row {{
  margin: 0;
}}
ul.skill-tags {{
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 6px;
}}
.skill-tag {{
  background: {colors.accent}15;
  color: {colors.heading};
  border: 1px solid {colors.border};
  border-radius: 4px;
  padding: 1px 8px;
  margin: 0;
  font-size: 12px;
}}
"""
    if preset.print_optimized:
        css += """
@media print {
  body { color: #000; background: #fff; }
  h1, h2, h3, p, li { color: #000; }
  .contact { color: #333; }
  body { margin: 0 auto; padding: 0; }
}
"""
    return css.strip()


def _render_section(section: SectionPreset, preset: CvTemplatePreset) -> str:
    if not section.visible:
        return ""

    section_id = section.id
    title = section.title or ""
    skills_style = section.style or preset.skills_style

    if section_id == "skills":
        partial_name = "skills_tags.jinja" if skills_style == "tags" else "skills_inline.jinja"
        body = _load_partial(partial_name)
    else:
        partial_file = _SECTION_PARTIALS.get(section_id)
        if not partial_file:
            return ""
        body = _load_partial(partial_file)

    if section_id in ("work", "projects", "education", "skills", "certificates", "languages") and title:
        body = f"{{% set section_title = {json.dumps(title)} %}}\n" + body

    return body


def compile_preset(preset: CvTemplatePreset) -> str:
    """Turn a preset into a full Jinja HTML document."""
    sections = preset.sections or CvTemplatePreset.default_sections()
    section_html = "\n".join(_render_section(s, preset) for s in sections)
    css = _build_css(preset)
    show_profiles = "true" if preset.show_profiles else "false"

    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{{{ (resume.basics or {{}}).name or 'Resume' }}}} - Resume</title>
<style>
{css}
</style></head>
<body>
<main class="resume">
{{% set show_profiles = {show_profiles} %}}
{section_html}
</main>
</body></html>"""


def write_compiled_template(preset: CvTemplatePreset, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(compile_preset(preset), encoding="utf-8")
    return dest
