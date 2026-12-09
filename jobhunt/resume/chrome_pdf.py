"""Turn a rendered resume .docx into a PDF with Chrome, so no LibreOffice or Word is needed.

The docx files this tool writes use a small, known set of Word features (centred lines,
bold runs, a bottom rule under section headings, a right-aligned tab for dates, bullets,
a hanging indent for the skills labels). This module reads those from `word/document.xml`,
lays them out as HTML on a Letter page with the same margins, and prints it with Chromium
(`page.pdf()`), preferring the installed Google Chrome and falling back to Playwright's
bundled Chromium. It needs no extra package.

If the page spills past one sheet, spacing and then type shrink in fixed steps; body type
never goes below `MIN_PT`. The last attempt is returned either way, and the caller's
page-count check decides whether it ships.
"""

from __future__ import annotations

import os
import shutil
import sys
import zipfile
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MIN_PT = 9.5  # type is never shrunk below this
DEFAULT_PT = 10.5
FONT_STACK = "Calibri, Carlito, 'Segoe UI', Arial, Helvetica, sans-serif"
# (type scale, line height, paragraph spacing scale), tried in order until one page.
STEPS = [
    (1.0, 1.2, 1.0),
    (1.0, 1.12, 0.7),
    (0.96, 1.08, 0.5),
    (0.92, 1.04, 0.3),
    (0.0, 1.0, 0.0),  # scale 0.0 = "as small as the floor allows"
]


def _attr(el: ET.Element | None, key: str) -> str | None:
    return None if el is None else el.get(W + key)


@dataclass
class _Run:
    text: str = ""
    bold: bool = False
    size: float = DEFAULT_PT
    tab: bool = False
    br: bool = False


@dataclass
class _Para:
    runs: list[_Run] = field(default_factory=list)
    align: str = "left"
    left: float = 0.0  # points
    hanging: float = 0.0
    before: float = 0.0
    after: float = 0.0
    rule: bool = False
    bullet: bool = False
    right_tab: bool = False
    size: float = DEFAULT_PT


def _pt(twips: str | None) -> float:
    try:
        return int(twips or 0) / 20.0
    except ValueError:
        return 0.0


def _read_run(r: ET.Element) -> list[_Run]:
    rpr = r.find(W + "rPr")
    bold = rpr is not None and rpr.find(W + "b") is not None
    sz = _attr(rpr.find(W + "sz") if rpr is not None else None, "val")
    size = int(sz) / 2 if sz and sz.isdigit() else DEFAULT_PT
    out: list[_Run] = []
    for child in r:
        if child.tag == W + "t":
            out.append(_Run(child.text or "", bold, size))
        elif child.tag == W + "tab":
            out.append(_Run("", bold, size, tab=True))
        elif child.tag == W + "br":
            out.append(_Run("", bold, size, br=True))
    return out


def parse_docx(path: Path) -> tuple[list[_Para], dict[str, float]]:
    """Paragraphs plus page geometry (points) from a docx."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    page = {"w": 612.0, "h": 792.0, "top": 36.0, "right": 36.0, "bottom": 36.0, "left": 36.0}
    sect = root.find(f".//{W}sectPr")
    if sect is not None:
        sz, mar = sect.find(W + "pgSz"), sect.find(W + "pgMar")
        if sz is not None:
            page["w"], page["h"] = _pt(_attr(sz, "w")) or 612.0, _pt(_attr(sz, "h")) or 792.0
        if mar is not None:
            for key in ("top", "right", "bottom", "left"):
                page[key] = _pt(_attr(mar, key))
    paras: list[_Para] = []
    for p in root.iter(W + "p"):
        para = _Para()
        ppr = p.find(W + "pPr")
        if ppr is not None:
            para.align = {"center": "center", "right": "right"}.get(_attr(ppr.find(W + "jc"), "val") or "", "left")
            ind, sp = ppr.find(W + "ind"), ppr.find(W + "spacing")
            para.left, para.hanging = _pt(_attr(ind, "left")), _pt(_attr(ind, "hanging"))
            para.before, para.after = _pt(_attr(sp, "before")), _pt(_attr(sp, "after"))
            para.rule = ppr.find(f"{W}pBdr/{W}bottom") is not None
            if ppr.find(W + "numPr") is not None:
                para.bullet = True
                para.left = para.left or 18.0
                para.hanging = para.hanging or 18.0
            para.right_tab = any(
                _attr(t, "val") == "right" for t in ppr.findall(f"{W}tabs/{W}tab")
            )
        for r in p.iter(W + "r"):
            para.runs.extend(_read_run(r))
        sizes = [r.size for r in para.runs if r.text]
        para.size = max(sizes) if sizes else DEFAULT_PT
        paras.append(para)
    return paras, page


def _fit(size: float, scale: float) -> float:
    """Scaled type size, never under MIN_PT unless the source was already smaller."""
    floor = min(size, MIN_PT)
    return max(size * scale, floor) if scale else floor


def _span(runs: list[_Run], scale: float) -> str:
    out = []
    for r in runs:
        if r.br:
            out.append("<br>")
        elif r.text:
            style = f"font-size:{_fit(r.size, scale):.2f}pt"
            if r.bold:
                style += ";font-weight:700"
            out.append(f'<span style="{style}">{escape(r.text)}</span>')
    return "".join(out)


def _html(paras: list[_Para], page: dict[str, float], scale: float, line: float, space: float) -> str:
    body = []
    for para in paras:
        size = _fit(para.size, scale)
        before, after = para.before * space, para.after * space
        css = [f"font-size:{size:.2f}pt", f"text-align:{para.align}", f"margin:{before:.2f}pt 0 {after:.2f}pt 0"]
        if para.rule:
            css.append("border-bottom:0.5pt solid #000;padding-bottom:1pt")
        tab_at = next((i for i, r in enumerate(para.runs) if r.tab), None)
        if not any(r.text for r in para.runs):
            body.append(f'<div style="{";".join(css)}">&nbsp;</div>')
        elif para.bullet:
            css += ["display:flex", f"margin-left:{max(para.left - para.hanging, 0):.2f}pt"]
            body.append(
                f'<div style="{";".join(css)}"><span style="flex:0 0 {para.hanging:.2f}pt">&bull;</span>'
                f'<span style="flex:1">{_span(para.runs, scale)}</span></div>'
            )
        elif tab_at is not None and para.right_tab:
            css += ["display:flex", "justify-content:space-between", "gap:8pt"]
            body.append(
                f'<div style="{";".join(css)}"><span>{_span(para.runs[:tab_at], scale)}</span>'
                f'<span style="white-space:nowrap">{_span(para.runs[tab_at + 1:], scale)}</span></div>'
            )
        elif tab_at is not None:  # label, tab to the hanging indent, text (skills rows)
            css += ["display:flex", f"margin-left:{max(para.left - para.hanging, 0):.2f}pt"]
            body.append(
                f'<div style="{";".join(css)}"><span style="flex:0 0 {para.hanging:.2f}pt">'
                f"{_span(para.runs[:tab_at], scale)}</span>"
                f'<span style="flex:1">{_span(para.runs[tab_at + 1:], scale)}</span></div>'
            )
        else:
            if para.left:
                css.append(f"margin-left:{para.left:.2f}pt")
            body.append(f'<div style="{";".join(css)}">{_span(para.runs, scale)}</div>')
    margins = f"{page['top']:.1f}pt {page['right']:.1f}pt {page['bottom']:.1f}pt {page['left']:.1f}pt"
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>'
        f"@page{{size:{page['w']:.0f}pt {page['h']:.0f}pt;margin:{margins}}}"
        f"html,body{{margin:0;padding:0}}body{{font-family:{FONT_STACK};line-height:{line};color:#000}}"
        "</style></head><body>" + "".join(body) + "</body></html>"
    )


def _known_chrome_paths() -> list[str]:
    home = Path.home()
    if sys.platform == "darwin":
        return [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(home / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
    if sys.platform.startswith("win"):
        bases = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        return [str(Path(b) / "Google/Chrome/Application/chrome.exe") for b in bases if b]
    return [
        found
        for found in (shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chrome"))
        if found
    ]


def chrome_available() -> bool:
    """True when Google Chrome is installed or Playwright's bundled Chromium is present.
    Looks for files only; nothing is launched."""
    if any(Path(p).exists() for p in _known_chrome_paths()):
        return True
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            return Path(pw.chromium.executable_path).exists()
    except Exception:
        return False


def _launch(playwright):
    """The installed Chrome first, then Playwright's bundled Chromium."""
    channel = os.environ.get("JOBHUNT_BROWSER_CHANNEL", "chrome")
    try:
        return playwright.chromium.launch(channel=channel)
    except Exception as first:
        try:
            return playwright.chromium.launch()
        except Exception as second:
            raise RuntimeError(
                f"no Chrome or Chromium could start ({type(first).__name__}, {type(second).__name__})"
            ) from None


def docx_to_pdf_chrome(docx: Path, out_dir: Path) -> Path:
    """Print the docx's content as a PDF at `out_dir/<stem>.pdf`. Shrinks to fit one page."""
    from playwright.sync_api import sync_playwright

    from jobhunt.resume.docx_resume import pdf_page_count

    paras, page_geo = parse_docx(docx)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / (docx.stem + ".pdf")
    with sync_playwright() as playwright:
        browser = _launch(playwright)
        try:
            page = browser.new_page()
            for scale, line, space in STEPS:
                page.set_content(_html(paras, page_geo, scale, line, space), wait_until="load")
                page.pdf(path=str(out), prefer_css_page_size=True, print_background=True)
                if pdf_page_count(out) <= 1:
                    break
        finally:
            browser.close()
    return out
