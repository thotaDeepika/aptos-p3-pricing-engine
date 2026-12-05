"""Generate DESIGN_DOCUMENT.pdf — official 2-page design document."""
import os, re, shutil
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import (
    BaseDocTemplate, Frame, PageTemplate,
    Paragraph, Spacer, Preformatted, HRFlowable,
    Table, TableStyle, KeepTogether, PageBreak
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER

W, H = A4
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC  = os.path.join(ROOT, "docs", "DESIGN_DOCUMENT.md")
OUT  = os.path.join(ROOT, "docs", "DESIGN_DOCUMENT.pdf")
OUT2 = os.path.join(ROOT, "DESIGN_DOCUMENT.pdf")

# ── Palette ──────────────────────────────────────────────────────────────────
NAVY    = colors.HexColor("#0d1b2a")
BLUE    = colors.HexColor("#1a5276")
TEAL    = colors.HexColor("#148f77")
LTBLUE  = colors.HexColor("#d6eaf8")
LTGREY  = colors.HexColor("#f4f6f7")
GREY    = colors.HexColor("#717d7e")
GREEN   = colors.HexColor("#1e8449")
LGGREEN = colors.HexColor("#d5f5e3")
MIDGREY = colors.HexColor("#eaecee")
WHITE   = colors.white
BLACK   = colors.HexColor("#1c2833")

# ── Styles ───────────────────────────────────────────────────────────────────
SS = getSampleStyleSheet()

def sty(name, **kw):
    base = kw.pop("parent", SS["Normal"])
    return ParagraphStyle(name, parent=base, **kw)

H1    = sty("H1",  fontName="Helvetica-Bold", fontSize=8.5, textColor=BLUE,
            spaceBefore=6, spaceAfter=2, leading=11)
H2    = sty("H2",  fontName="Helvetica-Bold", fontSize=7.5, textColor=NAVY,
            spaceBefore=4, spaceAfter=1.5, leading=10)
BODY  = sty("Body", fontName="Helvetica", fontSize=7.2, leading=9.8,
            textColor=BLACK, spaceAfter=1.5)
BULLET= sty("Bul",  fontName="Helvetica", fontSize=7.2, leading=9.8,
            textColor=BLACK, leftIndent=8, spaceAfter=1)
CODE  = sty("Code", fontName="Courier", fontSize=6.2, leading=8,
            backColor=LTGREY, leftIndent=4, rightIndent=4, spaceAfter=2)
BADGE = sty("Badge",fontName="Helvetica-Bold", fontSize=8,
            textColor=GREEN, spaceAfter=1)

def esc(t):
    return t.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

def inline(t):
    t = esc(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`(.+?)`", r"<font name='Courier' size='7'>\1</font>", t)
    t = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"<i>\1</i>", t)
    return t

# ── Header/footer on every page ──────────────────────────────────────────────
def header_footer(canvas, doc):
    canvas.saveState()
    # top header bar
    canvas.setFillColor(NAVY)
    canvas.rect(0, H - 1.5*cm, W, 1.5*cm, fill=1, stroke=0)
    canvas.setFont("Helvetica-Bold", 10)
    canvas.setFillColor(WHITE)
    canvas.drawString(1.4*cm, H - 0.95*cm, "Design Document  —  P3 Promotion & Pricing Engine")
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(colors.HexColor("#aed6f1"))
    canvas.drawRightString(W - 1.4*cm, H - 0.95*cm, "Deepika Thota  ·  Roll No. 1MS23CS191")
    # teal accent line under header
    canvas.setStrokeColor(TEAL)
    canvas.setLineWidth(1.5)
    canvas.line(0, H - 1.5*cm, W, H - 1.5*cm)
    # bottom stripe
    canvas.setFillColor(LTBLUE)
    canvas.rect(0, 0, W, 0.55*cm, fill=1, stroke=0)
    canvas.setFont("Helvetica", 6.5)
    canvas.setFillColor(GREY)
    canvas.drawString(1.4*cm, 0.18*cm, "Aptos Retail — Coding Assessment P3  ·  Intern Hiring 2027")
    canvas.drawRightString(W - 1.4*cm, 0.18*cm, f"Page {doc.page}")
    canvas.restoreState()

# ── Page template ────────────────────────────────────────────────────────────
LM, RM, TM, BM = 1.2*cm, 1.2*cm, 1.9*cm, 0.9*cm
frame = Frame(LM, BM, W-LM-RM, H-TM-BM, id="main",
              leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
pt = PageTemplate(id="main", frames=[frame], onPage=header_footer)
doc = BaseDocTemplate(OUT, pagesize=A4, pageTemplates=[pt],
                      leftMargin=LM, rightMargin=RM, topMargin=TM, bottomMargin=BM)

# ── Table helper ─────────────────────────────────────────────────────────────
def mk_table(rows):
    col_n = max(len(r) for r in rows)
    padded = [r + [""]*(col_n-len(r)) for r in rows]
    fmt = []
    for ri, row in enumerate(padded):
        st = sty(f"TH{ri}", fontName="Helvetica-Bold" if ri==0 else "Helvetica",
                 fontSize=7, leading=9.5, textColor=WHITE if ri==0 else BLACK)
        fmt.append([Paragraph(inline(c), st) for c in row])
    # distribute columns: first column narrower if 3 cols, equal otherwise
    avail = W - LM - RM - 0.3*cm
    if col_n == 3:
        col_w = [avail*0.22, avail*0.22, avail*0.56]
    elif col_n == 2:
        col_w = [avail*0.32, avail*0.68]
    else:
        col_w = [avail/col_n]*col_n
    tbl = Table(fmt, colWidths=col_w, hAlign="LEFT", repeatRows=1)
    row_styles = []
    for ri in range(len(fmt)):
        bg = BLUE if ri==0 else (LTGREY if ri%2==0 else WHITE)
        row_styles.append(("BACKGROUND",(0,ri),(-1,ri), bg))
    tbl.setStyle(TableStyle([
        ("GRID",    (0,0),(-1,-1), 0.3, colors.HexColor("#b0b0b0")),
        ("TOPPADDING",   (0,0),(-1,-1), 2),
        ("BOTTOMPADDING",(0,0),(-1,-1), 2),
        ("LEFTPADDING",  (0,0),(-1,-1), 4),
        ("RIGHTPADDING", (0,0),(-1,-1), 4),
        ("VALIGN",       (0,0),(-1,-1), "TOP"),
    ] + row_styles))
    return tbl

# ── Section heading ───────────────────────────────────────────────────────────
def section(title):
    return KeepTogether([
        HRFlowable(width="100%", thickness=0.7, color=TEAL, spaceAfter=2, spaceBefore=5),
        Paragraph(title.upper(), H1),
    ])

# ── Parse markdown ────────────────────────────────────────────────────────────
def parse(path):
    fl = []
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()

    in_code = False
    code_buf = []
    table_rows = []
    skip_title = True

    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\n")

        # code fence
        if line.startswith("```"):
            if not in_code:
                in_code = True; code_buf = []
            else:
                in_code = False
                fl.append(Preformatted("\n".join(code_buf), CODE))
                code_buf = []
            i += 1; continue
        if in_code:
            code_buf.append(line); i += 1; continue

        # table
        if line.startswith("|"):
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if all(re.match(r"^[-:]+$", c.replace(" ","")) for c in cells):
                i += 1; continue
            table_rows.append(cells)
            i += 1
            if i < len(lines) and lines[i].rstrip("\n").startswith("|"):
                continue
            if table_rows:
                fl.append(mk_table(table_rows))
                fl.append(Spacer(1, 2))
                table_rows = []
            continue

        # h1 — skip document title
        if re.match(r"^# [^#]", line):
            if skip_title:
                skip_title = False
            else:
                fl.append(section(line[2:].strip()))
            i += 1; continue

        # h2
        if re.match(r"^## [^#]", line):
            fl.append(section(line[3:].strip()))
            i += 1; continue

        # h3
        if re.match(r"^### ", line):
            fl.append(Paragraph(inline(line[4:].strip()), H2))
            i += 1; continue

        # byline / italic
        if re.match(r"^\*\*[^*]", line.strip()) and line.strip().endswith("**"):
            byline_text = line.strip()[2:-2]
            fl.append(Paragraph(esc(byline_text),
                sty("BL", fontName="Helvetica-Oblique", fontSize=7.5,
                    textColor=GREY, spaceAfter=3)))
            i += 1; continue

        # HR
        if line.startswith("---"):
            fl.append(HRFlowable(width="100%", thickness=0.4, color=MIDGREY,
                                 spaceAfter=2, spaceBefore=2))
            i += 1; continue

        # blank
        if not line.strip():
            fl.append(Spacer(1, 2)); i += 1; continue

        # numbered item
        if re.match(r"^\d+\. ", line):
            m = re.match(r"^(\d+)\. (.+)", line)
            fl.append(Paragraph(f"<b>{m.group(1)}.</b>  {inline(m.group(2))}", BULLET))
            i += 1; continue

        # bullet
        if line.startswith("- "):
            txt = line[2:].strip()
            m = re.match(r"\*\*(.+?)\*\*\s*([—–|-])\s*(.+)", txt)
            if m:
                fl.append(Paragraph(
                    f"<b>•  {esc(m.group(1))}</b>  {inline(m.group(3))}", BULLET))
            else:
                fl.append(Paragraph(f"•  {inline(txt)}", BULLET))
            i += 1; continue

        # green badge (315)
        if "315" in line and ("passed" in line.lower() or "315" in line):
            fl.append(Paragraph(inline(line.strip()), BADGE))
            i += 1; continue

        # normal paragraph
        fl.append(Paragraph(inline(line.strip()), BODY))
        i += 1

    return fl

story = []

# ── Title banner ──────────────────────────────────────────────────────────────
avail_w = W - LM - RM
title_data = [[
    Paragraph("DESIGN DOCUMENT",
        sty("BT", fontName="Helvetica-Bold", fontSize=16, textColor=WHITE, leading=20)),
    Paragraph("P3 Promotion &amp; Pricing Engine  ·  Aptos Intern Hiring 2027",
        sty("BS", fontName="Helvetica", fontSize=8.5, textColor=colors.HexColor("#aed6f1"), leading=11)),
    Paragraph("Deepika Thota  ·  Roll No. 1MS23CS191",
        sty("BC", fontName="Helvetica-Oblique", fontSize=7.5,
            textColor=colors.HexColor("#85c1e9"), leading=10)),
]]
banner = Table(title_data, colWidths=[avail_w], hAlign="LEFT")
banner.setStyle(TableStyle([
    ("BACKGROUND",(0,0),(-1,-1), NAVY),
    ("TOPPADDING",(0,0),(-1,-1), 9),
    ("BOTTOMPADDING",(0,0),(-1,-1), 7),
    ("LEFTPADDING",(0,0),(-1,-1), 10),
    ("RIGHTPADDING",(0,0),(-1,-1), 10),
    ("LINEBELOW",(0,0),(-1,-1), 2.5, TEAL),
]))
story.append(banner)
story.append(Spacer(1, 5))

# ── Stats bar ─────────────────────────────────────────────────────────────────
from reportlab.lib.enums import TA_CENTER
stats = [
    ("315 / 315", "Tests Passing"),
    ("500+", "Hypothesis Carts"),
    ("40", "Golden Carts"),
    ("8", "Greedy Failures"),
    ("B&B", "Exact Optimizer"),
    ("LRM", "Lossless Spread"),
    ("1 / 200", "Concurrent Claims"),
]
sw = avail_w / len(stats)
stat_rows = [[
    Paragraph(f"<b>{v}</b>",
        sty(f"sv{i}", fontName="Helvetica-Bold", fontSize=9, textColor=TEAL,
            leading=11, alignment=TA_CENTER))
    for i,(v,_) in enumerate(stats)
],[
    Paragraph(l,
        sty(f"sl{i}", fontName="Helvetica", fontSize=6, textColor=GREY,
            leading=7.5, alignment=TA_CENTER))
    for i,(_,l) in enumerate(stats)
]]
stat_tbl = Table(stat_rows, colWidths=[sw]*len(stats))
stat_tbl.setStyle(TableStyle([
    ("BACKGROUND",(0,0),(-1,-1), LTGREY),
    ("TOPPADDING",(0,0),(-1,-1), 3),
    ("BOTTOMPADDING",(0,0),(-1,-1), 3),
    ("LINEBELOW",(0,-1),(-1,-1), 0.5, colors.HexColor("#b3c6d3")),
    ("GRID",(0,0),(-1,-1), 0.3, colors.HexColor("#d5dbdb")),
]))
story.append(stat_tbl)
story.append(Spacer(1, 4))

# ── Content ───────────────────────────────────────────────────────────────────
story.extend(parse(SRC))

doc.build(story)
print(f"Written: {OUT}")

# copy to project root
shutil.copy2(OUT, OUT2)
print(f"Copied:  {OUT2}")

from PyPDF2 import PdfReader
r = PdfReader(OUT)
print(f"Pages: {len(r.pages)}")
