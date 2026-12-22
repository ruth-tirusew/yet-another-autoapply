"""Shared CV HTML/PDF rendering from JSON Resume."""

from __future__ import annotations

import re
from pathlib import Path

from jinja2 import Template

from src.config import ROOT
from src.cv_templates.models import CvTemplate
from src.cv_templates.resolver import resolve_template_for_user
from src.cv_templates.store import load_template_source
from src.profile_format import normalize_skills
from src.tenant import resolve_user_id

TEMPLATES_DIR = ROOT / "templates"


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_YEAR_MONTH = re.compile(r"^(\d{4})-(\d{1,2})(?:-\d{1,2})?$")
_URL_SCHEME = re.compile(r"^https?://(www\.)?", re.IGNORECASE)
_DATED_SECTIONS = ("work", "projects", "education")
_SINGLE_DATE_SECTIONS = ("certificates",)


def _format_date(value: object) -> str:
    text = str(value or "").strip()
    match = _YEAR_MONTH.match(text)
    if match and 1 <= int(match.group(2)) <= 12:
        return f"{_MONTHS[int(match.group(2)) - 1]} {match.group(1)}"
    return text


def _date_range(start: object, end: object, *, open_ended: bool = True) -> str:
    first, last = _format_date(start), _format_date(end)
    if first and last:
        return f"{first} – {last}"
    if first:
        return f"{first} – Present" if open_ended else first
    return last


def _display_url(url: object) -> str:
    return _URL_SCHEME.sub("", str(url or "").strip()).rstrip("/")


def _normalize_basics(basics: object) -> object:
    if not isinstance(basics, dict):
        return basics
    out = dict(basics)
    out["url_display"] = _display_url(out.get("url"))
    out["profiles"] = [
        {**p, "url_display": _display_url(p.get("url"))} if isinstance(p, dict) else p
        for p in out.get("profiles") or []
    ]
    return out


def _normalize_resume(resume_data: dict) -> dict:
    resume = dict(resume_data)
    resume["basics"] = _normalize_basics(resume.get("basics"))
    for key in _DATED_SECTIONS:
        items = resume.get(key)
        if isinstance(items, list):
            resume[key] = [
                {
                    **item,
                    "dates": _date_range(
                        item.get("startDate"), item.get("endDate"), open_ended=key != "projects"
                    ),
                }
                if isinstance(item, dict)
                else item
                for item in items
            ]
    for key in _SINGLE_DATE_SECTIONS:
        items = resume.get(key)
        if isinstance(items, list):
            resume[key] = [
                {**item, "dates": _format_date(item.get("date"))} if isinstance(item, dict) else item
                for item in items
            ]
    skills = normalize_skills(resume.get("skills"))
    if skills:
        resume["skills"] = skills
    elif "skills" in resume:
        resume["skills"] = None
    return resume


def render_resume_html(
    resume_data: dict,
    *,
    template: CvTemplate | None = None,
    user_id: int | None = None,
) -> str:
    tpl = template or resolve_template_for_user(user_id)
    html_source = load_template_source(tpl)
    resume = _normalize_resume(resume_data)
    return Template(html_source, autoescape=True).render(resume=resume)


def render_resume_pdf(
    resume_data: dict,
    pdf_path: Path,
    *,
    template: CvTemplate | None = None,
    user_id: int | None = None,
) -> Path:
    """Render resume to PDF if WeasyPrint is available, else HTML alongside."""
    uid = resolve_user_id(user_id)
    html = render_resume_html(resume_data, template=template, user_id=uid)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from weasyprint import HTML

        HTML(string=html).write_pdf(str(pdf_path))
        return pdf_path
    except ImportError:
        html_path = pdf_path.with_suffix(".html")
        html_path.write_text(html, encoding="utf-8")
        return html_path


def _default_html_template() -> str:
    return """<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
body{font-family:Arial,sans-serif;max-width:800px;margin:40px auto;line-height:1.5;color:#1e293b;background:#fff}
h1{margin-bottom:0}h2{border-bottom:1px solid #ccc;margin-top:24px}
ul{margin:4px 0;padding-left:20px}.meta{color:#475569;font-size:14px}
</style></head><body>
{% set b = resume.basics or {} %}
<h1>{{ b.name or 'Candidate' }}</h1>
<p class="meta">{{ b.email or '' }} | {{ b.phone or '' }} | {{ b.url or '' }}</p>
{% if b.summary %}<p>{{ b.summary }}</p>{% endif %}
</body></html>"""
