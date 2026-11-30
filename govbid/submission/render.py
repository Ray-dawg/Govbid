"""Turning approved content into PDF files. Nothing is invented here: every word on a page is text a
person approved (a final section), a price built from the verified rate card, or the tender's own
identifiers. A missing company name is a blocker upstream, never a placeholder.
"""

from __future__ import annotations

import html
import io
from typing import Any

import pymupdf

_PAGE = pymupdf.paper_rect("letter")
_BODY = _PAGE + (54, 54, -54, -64)
_CSS = """
body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.35; }
h1 { font-size: 20pt; margin: 0 0 6pt 0; }
h2 { font-size: 14pt; margin: 14pt 0 4pt 0; }
p { margin: 0 0 7pt 0; }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #555555; padding: 3pt 5pt; text-align: left; }
th { background-color: #e6e6e6; }
td.n { text-align: right; }
.muted { color: #555555; }
"""


def _paragraphs(text: str) -> str:
    out = []
    for block in (text or "").replace("\r\n", "\n").split("\n"):
        block = block.strip()
        if block:
            out.append(f"<p>{html.escape(block)}</p>")
    return "".join(out)


def _render(body_html: str, *, title: str, author: str, footer: str) -> bytes:
    story = pymupdf.Story(html=body_html, user_css=_CSS)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    more = 1
    pages = 0
    while more:
        device = writer.begin_page(_PAGE)
        more, _ = story.place(_BODY)
        story.draw(device)
        writer.end_page()
        pages += 1
        if pages > 2000:  # a runaway layout is a fault, not a long document
            raise RuntimeError("the document did not finish laying out")
    writer.close()

    doc = pymupdf.open(stream=buf.getvalue(), filetype="pdf")
    try:
        total = doc.page_count
        for i, page in enumerate(doc, start=1):
            page.insert_text(
                (54, _PAGE.height - 36),
                f"{footer}   -   page {i} of {total}",
                fontsize=8,
                color=(0.35, 0.35, 0.35),
            )
        doc.set_metadata({"title": title, "author": author, "producer": "", "creator": ""})
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def render_proposal(
    *,
    company: str,
    title: str,
    solicitation: str,
    department: str | None,
    sections: list[dict[str, Any]],
) -> bytes:
    """The proposal: a cover block, then each FINAL section in order under its number and title."""
    parts = [
        f"<h1>{html.escape(title)}</h1>",
        f"<p>Solicitation number: {html.escape(solicitation)}</p>",
    ]
    if department:
        parts.append(f"<p>Issued by: {html.escape(department)}</p>")
    parts.append(f"<p>Submitted by: {html.escape(company)}</p>")
    for s in sections:
        heading = " ".join(x for x in (s.get("section_number"), s.get("title")) if x)
        parts.append(f"<h2>{html.escape(heading)}</h2>")
        parts.append(_paragraphs(s.get("content") or ""))
    return _render(
        "".join(parts),
        title=f"{company} - {solicitation}",
        author=company,
        footer=f"{company}  -  {solicitation}",
    )


def render_pricing(*, company: str, title: str, solicitation: str, price: dict[str, Any]) -> bytes:
    """The price, exactly as built from the verified rate card: one row per rate, the total, the currency."""
    rows = []
    for line in price["lines"]:
        rows.append(
            "<tr>"
            f"<td>{html.escape(str(line.get('role', '')))}</td>"
            f"<td>{html.escape(str(line.get('description', '')))}</td>"
            f"<td>{html.escape(str(line.get('unit', '')))}</td>"
            f"<td class='n'>{float(line['rate']):,.2f}</td>"
            f"<td class='n'>{float(line['quantity']):,.2f}</td>"
            f"<td class='n'>{float(line['extended']):,.2f}</td>"
            "</tr>"
        )
    currency = html.escape(str(price.get("currency") or "CAD"))
    body = (
        f"<h1>Price</h1><p>{html.escape(title)}</p>"
        f"<p>Solicitation number: {html.escape(solicitation)}</p>"
        f"<p>Submitted by: {html.escape(company)}</p>"
        "<table><tr><th>Role</th><th>Description</th><th>Unit</th><th>Rate</th>"
        "<th>Quantity</th><th>Amount</th></tr>" + "".join(rows) + "</table>"
        f"<h2>Total: {float(price['total']):,.2f} {currency}</h2>"
    )
    return _render(
        body,
        title=f"{company} - price - {solicitation}",
        author=company,
        footer=f"{company}  -  {solicitation}  -  price",
    )
