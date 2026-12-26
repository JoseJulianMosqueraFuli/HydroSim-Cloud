"""Render the HydroSim Markdown cases as a standalone, offline study guide."""
from __future__ import annotations

import os
import re
from html import escape
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/lab/estudio.html"
TOKEN = re.compile(r"`([^`\n]+)`|\*\*([^*\n]+)\*\*|\[([^\]\n]+)\]\(([^()\s]+)\)")


def inline(text: str, source: Path) -> str:
    """Render only the Markdown used by the cases. Escape all source text."""
    parts = []
    start = 0
    for match in TOKEN.finditer(text):
        parts.append(escape(text[start:match.start()]))
        code, bold, label, url = match.groups()
        if code:
            parts.append(f"<code>{escape(code)}</code>")
        elif bold:
            parts.append(f"<strong>{escape(bold)}</strong>")
        else:
            href = ""
            if url.startswith("https://"):
                href = escape(url)
            elif re.fullmatch(r"[./\w-]+", url) and not url.startswith("/"):
                target = (source.parent / url).resolve()
                if target.is_relative_to(ROOT):
                    href = quote(Path(os.path.relpath(target, OUTPUT.parent)).as_posix())
            content = escape(label.replace("`", ""))
            if href:
                content = f'<a href="{href}" target="_blank" rel="noopener noreferrer">{content}</a>'
            parts.append(content)
        start = match.end()
    parts.append(escape(text[start:]))
    return "".join(parts)


def blocks(text: str, source: Path) -> str:
    output = []
    for i, part in enumerate(re.split(r"^```\w*\n(.*?)^```[ \t]*$", text, flags=re.M | re.S)):
        if i % 2:
            output.append(f"<pre><code>{escape(part.rstrip())}</code></pre>")
        else:
            for paragraph in part.strip().split("\n\n"):
                if paragraph:
                    output.append(f"<p>{inline(paragraph, source)}</p>")
    return "\n".join(output)


def render_exam(source: Path) -> str:
    raw = source.read_text(encoding="utf-8")
    intro, *sections = re.split(r"^## (\d+\. .+)$", raw, flags=re.M)
    title = intro.partition("\n")[0].removeprefix("# ")
    guide = re.search(r"\]\((https://docs\.aws\.amazon\.com/[^)\s]+)\)", intro)
    link = inline(f"[Guía de AWS ↗]({guide[1]})", source) if guide else ""
    if not title or not sections:
        raise ValueError(f"Faltan dominios en {source.name}.")
    articles = []
    for heading, content in zip(sections[::2], sections[1::2]):
        domain, _, weight = heading.partition(" · ")
        question, _, answer = content.strip().partition("\n\n")
        if not question or not answer.startswith(("**Decisión.", "**Elegiría ")):
            raise ValueError(f"Revisa la pregunta y la respuesta en {source.name}, {domain}.")
        articles.append(
            f'<article hidden data-exam="{escape(title)}">'
            f'<div class="row tag"><span>{escape(weight)}</span>{link}</div>'
            f'<h2>{escape(domain)}</h2>'
            f'{blocks(question.removeprefix("**Caso.** "), source)}'
            '<label>Tu decisión y la condición que la cambiaría'
            '<textarea rows="3" placeholder="Escribe aquí si quieres contrastar tu respuesta."></textarea></label>'
            '<details><summary>Ver decisión y ejercicio</summary>'
            f'{blocks(answer, source)}</details></article>'
        )
    return "\n".join(articles)


def build() -> str:
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    exams = sorted((ROOT / "docs/casos").glob("*.md"))
    if not exams:
        raise ValueError("No se encontraron casos en docs/casos.")
    return template.replace("<!-- CASES -->", "\n".join(map(render_exam, exams)))


if __name__ == "__main__":
    html = build()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(html, encoding="utf-8")
    print(OUTPUT)
