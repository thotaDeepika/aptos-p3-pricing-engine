"""Generate DESIGN_DOCUMENT.pdf — clean report style, no color."""
import os, re, shutil
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Preformatted,
    HRFlowable, Table, TableStyle, KeepTogether
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT

W, H = A4
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC  = os.path.join(ROOT, "docs", "DESIGN_DOCUMENT.md")
OUT  = os.path.join(ROOT, "docs", "DESIGN_DOCUMENT.pdf")
OUT2 = os.path.join(ROOT, "DESIGN_DOCUMENT.pdf")

BLACK  = colors.HexColor("#000000")
DGREY  = colors.HexColor("#333333")
MGREY  = colors.HexColor("#666666")
LGREY  = colors.HexColor("#f2f2f2")
BORDER = colors.HexColor("#aaaaaa")
WHITE  = colors.white

SS = getSampleStyleSheet()

def sty(name, **kw):
    base = kw.pop("parent", SS["Normal"])
    return ParagraphStyle(name, parent=base, **kw)

TITLE  = sty("Title", fontName="Helvetica-Bold", fontSize=18, textColor=BLACK,
             leading=22, spaceAfter=4, alignment=TA_CENTER)
META   = sty("Meta",  fontName="Helvetica", fontSize=10, textColor=MGREY,
             leading=14, spaceAfter=2, alignment=TA_CENTER)
H1     = sty("H1",    fontName="Helvetica-Bold", fontSize=10, textColor=BLACK,
             spaceBefore=9, spaceAfter=2, leading=13)
H2     = sty("H2",    fontName="Helvetica-Bold", fontSize=9, textColor=DGREY,
             spaceBefore=5, spaceAfter=2, leading=12)
BODY   = sty("Body",  fontName="Helvetica", fontSize=8.5, leading=12,
             textColor=DGREY, spaceAfter=3)
BULLET = sty("Bul",   fontName="Helvetica", fontSize=8.5, leading=12,
             textColor=DGREY, leftIndent=12, firstLineIndent=-5, spaceAfter=2)
CODE   = sty("Code",  fontName="Courier", fontSize=7, leading=9.5,
             backColor=LGREY, leftIndent=6, rightIndent=6,
             spaceBefore=3, spaceAfter=4)
ITALIC = sty("It",    fontName="Helvetica-Oblique", fontSize=8.5,
             textColor=MGREY, spaceAfter=6, alignment=TA_CENTER)
TH     = sty("TH",    fontName="Helvetica-Bold", fontSize=8.5, textColor=BLACK, leading=11)
TD     = sty("TD",    fontName="Helvetica",      fontSize=8.5, textColor=DGREY, leading=11)

def esc(t):
    return t.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

def inline(t):
    t = esc(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`(.+?)`", r"<font name='Courier' size='8.5'>\1</font>", t)
    t = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"<i>\1</i>", t)
    return t

def mk_table(rows):
    col_n = max(len(r) for r in rows)
    padded = [r + [""]*(col_n - len(r)) for r in rows]
    fmt = []
    for ri, row in enumerate(padded):
        st = TH if ri == 0 else TD
        fmt.append([Paragraph(inline(c), st) for c in row])
    avail = W - 3.6*cm
    if col_n == 3:
        col_w = [avail*0.22, avail*0.22, avail*0.56]
    elif col_n == 2:
        col_w = [avail*0.30, avail*0.70]
    else:
        col_w = [avail/col_n]*col_n
    tbl = Table(fmt, colWidths=col_w, hAlign="LEFT", repeatRows=1)
    row_styles = []
    for ri in range(len(fmt)):
        bg = LGREY if ri == 0 else (WHITE if ri % 2 else colors.HexColor("#fafafa"))
        row_styles.append(("BACKGROUND",(0,ri),(-1,ri), bg))
    tbl.setStyle(TableStyle([
        ("GRID",         (0,0),(-1,-1), 0.5, BORDER),
        ("TOPPADDING",   (0,0),(-1,-1), 4),
        ("BOTTOMPADDING",(0,0),(-1,-1), 4),
        ("LEFTPADDING",  (0,0),(-1,-1), 6),
        ("RIGHTPADDING", (0,0),(-1,-1), 6),
        ("VALIGN",       (0,0),(-1,-1), "TOP"),
    ] + row_styles))
    return tbl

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
                fl.append(Spacer(1, 6))
                table_rows = []
            continue

        if re.match(r"^# [^#]", line):
            if skip_title:
                skip_title = False
                fl.append(Paragraph(esc(line[2:].strip()), TITLE))
            else:
                fl.append(Paragraph(inline(line[2:].strip()), H1))
            i += 1; continue

        if re.match(r"^## [^#]", line):
            fl.append(HRFlowable(width="100%", thickness=0.5, color=BORDER,
                                 spaceBefore=6, spaceAfter=4))
            fl.append(Paragraph(inline(line[3:].strip()), H1))
            i += 1; continue

        if re.match(r"^### ", line):
            fl.append(Paragraph(inline(line[4:].strip()), H2))
            i += 1; continue

        if re.match(r"^\*\*[^*]", line.strip()) and line.strip().endswith("**"):
            fl.append(Paragraph(esc(line.strip()[2:-2]), ITALIC))
            i += 1; continue

        if line.startswith("---"):
            fl.append(HRFlowable(width="100%", thickness=0.5, color=BORDER,
                                 spaceBefore=4, spaceAfter=4))
            i += 1; continue

        if not line.strip():
            fl.append(Spacer(1, 2)); i += 1; continue

        if re.match(r"^\d+\. ", line):
            m = re.match(r"^(\d+)\. (.+)", line)
            fl.append(Paragraph(f"<b>{m.group(1)}.</b>  {inline(m.group(2))}", BULLET))
            i += 1; continue

        if line.startswith("- "):
            txt = line[2:].strip()
            m = re.match(r"\*\*(.+?)\*\*\s*([—–|-])\s*(.+)", txt)
            if m:
                fl.append(Paragraph(
                    f"<b>•  {esc(m.group(1))}</b>  —  {inline(m.group(3))}", BULLET))
            else:
                fl.append(Paragraph(f"•  {inline(txt)}", BULLET))
            i += 1; continue

        fl.append(Paragraph(inline(line.strip()), BODY))
        i += 1

    return fl

doc = SimpleDocTemplate(
    OUT, pagesize=A4,
    leftMargin=2.0*cm, rightMargin=2.0*cm,
    topMargin=1.8*cm, bottomMargin=1.8*cm,
    title="Design Document — P3 Promotion & Pricing Engine",
    author="Deepika Thota",
)

story = []
story.append(Paragraph("Design Document", TITLE))
story.append(Paragraph("P3 Promotion &amp; Pricing Engine", META))
story.append(Paragraph("Deepika Thota  ·  Roll No. 1MS23CS191  ·  Aptos Intern Hiring 2027", META))
story.append(Spacer(1, 6))
story.append(HRFlowable(width="100%", thickness=1, color=BLACK, spaceAfter=10))
story.extend(parse(SRC))

doc.build(story)
print(f"Written: {OUT}")
shutil.copy2(OUT, OUT2)
print(f"Copied:  {OUT2}")

from PyPDF2 import PdfReader
r = PdfReader(OUT)
print(f"Pages: {len(r.pages)}")
