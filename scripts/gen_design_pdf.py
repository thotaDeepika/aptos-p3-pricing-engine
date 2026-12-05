"""Generate docs/DESIGN.pdf — polished 2-page design document."""
import os, re
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm, mm
from reportlab.lib import colors
from reportlab.platypus import (
    BaseDocTemplate, Frame, PageTemplate,
    Paragraph, Spacer, Preformatted, HRFlowable,
    Table, TableStyle, KeepTogether, NextPageTemplate, PageBreak
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT

W, H = A4
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC  = os.path.join(ROOT, "docs", "DESIGN.md")
OUT  = os.path.join(ROOT, "docs", "DESIGN.pdf")

# ── Palette ──────────────────────────────────────────────────────────────────
NAVY    = colors.HexColor("#0d1b2a")
BLUE    = colors.HexColor("#1b4f72")
TEAL    = colors.HexColor("#148f77")
LTBLUE  = colors.HexColor("#d6eaf8")
LTGREY  = colors.HexColor("#f4f6f7")
GREY    = colors.HexColor("#717d7e")
GREEN   = colors.HexColor("#1e8449")
LGGREEN = colors.HexColor("#d5f5e3")
WHITE   = colors.white
BLACK   = colors.HexColor("#1c2833")

# ── Styles ───────────────────────────────────────────────────────────────────
SS = getSampleStyleSheet()

def sty(name, **kw):
    base = kw.pop("parent", SS["Normal"])
    return ParagraphStyle(name, parent=base, **kw)

DOC_TITLE = sty("DocTitle", fontName="Helvetica-Bold", fontSize=16,
                textColor=WHITE, spaceAfter=1, leading=20)
DOC_SUB   = sty("DocSub",   fontName="Helvetica",      fontSize=9,
                textColor=colors.HexColor("#aed6f1"), spaceAfter=0)
H1        = sty("H1",  fontName="Helvetica-Bold", fontSize=9, textColor=BLUE,
                spaceBefore=5, spaceAfter=2, leading=11)
H2        = sty("H2",  fontName="Helvetica-Bold", fontSize=8, textColor=NAVY,
                spaceBefore=3, spaceAfter=1.5)
BODY      = sty("Body", fontName="Helvetica", fontSize=7.5, leading=10,
                textColor=BLACK, spaceAfter=1.5)
BULLET    = sty("Bul",  fontName="Helvetica", fontSize=7.5, leading=10,
                textColor=BLACK, leftIndent=8, spaceAfter=1)
CODE      = sty("Code", fontName="Courier", fontSize=6.5, leading=8.5,
                backColor=LTGREY, leftIndent=4, rightIndent=4, spaceAfter=2)
ITALIC    = sty("It",   fontName="Helvetica-Oblique", fontSize=8,
                textColor=GREY, spaceAfter=2)
BADGE     = sty("Badge",fontName="Helvetica-Bold", fontSize=8.5,
                textColor=GREEN, spaceAfter=0)

def esc(t):
    return t.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

def inline(t):
    t = esc(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`(.+?)`",        r"<font name='Courier' size='7.5'>\1</font>", t)
    t = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"<i>\1</i>", t)
    return t

# ── Header bar drawn on every page ──────────────────────────────────────────
def header_footer(canvas, doc):
    canvas.saveState()
    # top header bar
    canvas.setFillColor(NAVY)
    canvas.rect(0, H - 1.6*cm, W, 1.6*cm, fill=1, stroke=0)
    canvas.setFont("Helvetica-Bold", 11)
    canvas.setFillColor(WHITE)
    canvas.drawString(1.5*cm, H - 1.1*cm, "Design Document — Aptos Pricing Engine  |  P3")
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#aed6f1"))
    canvas.drawRightString(W - 1.5*cm, H - 1.1*cm, "Deepika Thota")
    # bottom stripe
    canvas.setFillColor(LTBLUE)
    canvas.rect(0, 0, W, 0.6*cm, fill=1, stroke=0)
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(GREY)
    canvas.drawString(1.5*cm, 0.2*cm, "Aptos Retail — Coding Assessment P3")
    canvas.drawRightString(W - 1.5*cm, 0.2*cm, f"Page {doc.page}")
    # thin blue line under header
    canvas.setStrokeColor(TEAL)
    canvas.setLineWidth(1.5)
    canvas.line(0, H - 1.6*cm, W, H - 1.6*cm)
    canvas.restoreState()

# ── Page template ────────────────────────────────────────────────────────────
LM, RM, TM, BM = 1.3*cm, 1.3*cm, 2.0*cm, 1.0*cm
frame = Frame(LM, BM, W-LM-RM, H-TM-BM, id="main",
              leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
pt = PageTemplate(id="main", frames=[frame], onPage=header_footer)
doc = BaseDocTemplate(OUT, pagesize=A4, pageTemplates=[pt],
                      leftMargin=LM, rightMargin=RM, topMargin=TM, bottomMargin=BM)

# ── Build table helper ────────────────────────────────────────────────────────
def mk_table(rows):
    col_n = max(len(r) for r in rows)
    padded = [r + [""]*(col_n-len(r)) for r in rows]
    fmt = []
    for ri, row in enumerate(padded):
        st = sty(f"TH{ri}", fontName="Helvetica-Bold" if ri==0 else "Helvetica",
                 fontSize=7.5, leading=10, textColor=WHITE if ri==0 else BLACK)
        fmt.append([Paragraph(inline(c), st) for c in row])
    col_w = (W - LM - RM - 0.4*cm) / col_n
    tbl = Table(fmt, colWidths=[col_w]*col_n, hAlign="LEFT", repeatRows=1)
    row_styles = []
    for ri in range(len(fmt)):
        bg = BLUE if ri==0 else (LTGREY if ri%2==0 else WHITE)
        row_styles.append(("BACKGROUND",(0,ri),(-1,ri), bg))
    tbl.setStyle(TableStyle([
        ("GRID",    (0,0),(-1,-1), 0.3, colors.HexColor("#c0c0c0")),
        ("TOPPADDING",   (0,0),(-1,-1), 1.5),
        ("BOTTOMPADDING",(0,0),(-1,-1), 1.5),
        ("LEFTPADDING",  (0,0),(-1,-1), 4),
        ("RIGHTPADDING", (0,0),(-1,-1), 4),
    ] + row_styles))
    return tbl

# ── Section heading helper ───────────────────────────────────────────────────
def section(title):
    return KeepTogether([
        HRFlowable(width="100%", thickness=0.8, color=TEAL, spaceAfter=2, spaceBefore=4),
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
    skip_title = True   # skip the # title — drawn in header bar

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
                fl.append(Spacer(1, 3))
                table_rows = []
            continue

        # h1 — skip document title, convert others to section headers
        if re.match(r"^# [^#]", line):
            if skip_title:
                skip_title = False
            else:
                fl.append(section(line[2:].strip()))
            i += 1; continue

        # h2 — section heading
        if re.match(r"^## [^#]", line):
            fl.append(section(line[3:].strip()))
            i += 1; continue

        # h3
        if re.match(r"^### ", line):
            fl.append(Paragraph(inline(line[4:].strip()), H2))
            i += 1; continue

        # byline / italic
        if re.match(r"^\*\*[^*]", line.strip()) and line.strip().endswith("**"):
            fl.append(Paragraph(inline(line.strip()[2:-2]), ITALIC))
            i += 1; continue
        if re.match(r"^\*[^*]", line.strip()) and line.strip().endswith("*"):
            fl.append(Paragraph(esc(line.strip()[1:-1]), ITALIC))
            i += 1; continue

        # HR
        if line.startswith("---"):
            i += 1; continue

        # blank
        if not line.strip():
            fl.append(Spacer(1, 2.5)); i += 1; continue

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

        # green badge line (315 / 315)
        if "315" in line and "passed" in line.lower():
            fl.append(Paragraph(inline(line.strip()), BADGE))
            i += 1; continue

        # normal paragraph
        fl.append(Paragraph(inline(line.strip()), BODY))
        i += 1

    return fl

story = []

# ── Title banner ─────────────────────────────────────────────────────────────
banner_data = [[
    Paragraph("DESIGN DOCUMENT", sty("BT", fontName="Helvetica-Bold",
              fontSize=15, textColor=WHITE, leading=18)),
    Paragraph("Aptos Promotional Pricing Engine  ·  Problem P3",
              sty("BS", fontName="Helvetica", fontSize=9,
              textColor=colors.HexColor("#aed6f1"))),
]]
banner = Table(banner_data, colWidths=[W-LM-RM], hAlign="LEFT")
banner.setStyle(TableStyle([
    ("BACKGROUND",(0,0),(-1,-1), NAVY),
    ("TOPPADDING",(0,0),(-1,-1), 8),
    ("BOTTOMPADDING",(0,0),(-1,-1), 6),
    ("LEFTPADDING",(0,0),(-1,-1), 10),
    ("LINEBELOW",(0,0),(-1,-1), 2, TEAL),
]))
story.append(banner)
story.append(Spacer(1, 6))

# ── Stats bar ─────────────────────────────────────────────────────────────────
stats = [
    ("315 / 315", "Tests Passing"),
    ("500+", "Hypothesis Examples"),
    ("40", "Golden Carts"),
    ("B&B", "Exact Optimizer"),
    ("LRM", "Lossless Spread"),
    ("1 / 200", "Concurrent Claims"),
]
sw = (W - LM - RM) / len(stats)
stat_rows = [[
    Paragraph(f"<b>{v}</b>", sty(f"sv{i}", fontName="Helvetica-Bold",
              fontSize=10, textColor=TEAL, leading=12, alignment=TA_CENTER))
    for i,(v,_) in enumerate(stats)
],[
    Paragraph(l, sty(f"sl{i}", fontName="Helvetica", fontSize=6.5,
              textColor=GREY, leading=8, alignment=TA_CENTER))
    for i,(_,l) in enumerate(stats)
]]
stat_tbl = Table(stat_rows, colWidths=[sw]*len(stats))
stat_tbl.setStyle(TableStyle([
    ("BACKGROUND",(0,0),(-1,-1), LTGREY),
    ("TOPPADDING",(0,0),(-1,-1), 4),
    ("BOTTOMPADDING",(0,0),(-1,-1), 4),
    ("LINEBELOW",(0,0),(-1,-1), 0.5, colors.HexColor("#b3c6d3")),
]))
story.append(stat_tbl)
story.append(Spacer(1, 4))

# ── Main content from markdown ────────────────────────────────────────────────
story.extend(parse(SRC))

doc.build(story)
print(f"Written: {OUT}")
from PyPDF2 import PdfReader
r = PdfReader(OUT)
print(f"Pages: {len(r.pages)}")
