"""Generate docs/SUBMISSION.pdf from docs/SUBMISSION.md using reportlab."""
import os, re
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Preformatted,
    HRFlowable, Table, TableStyle, KeepTogether
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC  = os.path.join(ROOT, "docs", "SUBMISSION.md")
OUT  = os.path.join(ROOT, "docs", "SUBMISSION.pdf")

styles = getSampleStyleSheet()

BRAND   = colors.HexColor("#1a1a2e")
ACCENT  = colors.HexColor("#0f3460")
LIGHT   = colors.HexColor("#e8f4f8")
GREEN   = colors.HexColor("#27ae60")
GREY    = colors.HexColor("#7f8c8d")
WHITE   = colors.white

title_s  = ParagraphStyle("T", parent=styles["Normal"],
              fontName="Helvetica-Bold", fontSize=18, textColor=BRAND,
              spaceAfter=2, leading=22)
sub_s    = ParagraphStyle("Sub", parent=styles["Normal"],
              fontName="Helvetica", fontSize=9, textColor=GREY,
              spaceAfter=10)
h1_s     = ParagraphStyle("H1", parent=styles["Normal"],
              fontName="Helvetica-Bold", fontSize=11, textColor=ACCENT,
              spaceBefore=10, spaceAfter=3)
h2_s     = ParagraphStyle("H2", parent=styles["Normal"],
              fontName="Helvetica-Bold", fontSize=9, textColor=BRAND,
              spaceBefore=6, spaceAfter=2)
body_s   = ParagraphStyle("Body", parent=styles["Normal"],
              fontName="Helvetica", fontSize=8.2, leading=11.5, spaceAfter=3)
bullet_s = ParagraphStyle("Bullet", parent=body_s, leftIndent=10, spaceAfter=2)
code_s   = ParagraphStyle("Code", parent=styles["Normal"],
              fontName="Courier", fontSize=7, leading=9.5,
              backColor=colors.Color(0.95, 0.95, 0.97), spaceAfter=3,
              leftIndent=4, rightIndent=4)
italic_s = ParagraphStyle("It", parent=body_s, fontName="Helvetica-Oblique")
green_s  = ParagraphStyle("Green", parent=body_s, fontName="Helvetica-Bold",
              textColor=GREEN)

def esc(t):
    return t.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

def inline(t):
    t = esc(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`(.+?)`", r"<font name='Courier' size='7.5'>\1</font>", t)
    t = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"<i>\1</i>", t)
    return t

def parse(path):
    fl = []
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()

    in_code = False
    code_buf = []
    table_rows = []

    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\n")

        # code fence
        if line.startswith("```"):
            if not in_code:
                in_code = True; code_buf = []
            else:
                in_code = False
                fl.append(Preformatted("\n".join(code_buf), code_s))
                code_buf = []
            i += 1; continue
        if in_code:
            code_buf.append(line); i += 1; continue

        # table row
        if line.startswith("|"):
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if all(re.match(r"^[-:]+$", c.replace(" ","")) for c in cells):
                i += 1; continue
            table_rows.append(cells)
            i += 1
            if i < len(lines) and lines[i].rstrip("\n").startswith("|"):
                continue
            # flush
            if table_rows:
                col_n = max(len(r) for r in table_rows)
                padded = [r + [""]*(col_n-len(r)) for r in table_rows]
                # format inline in cells
                fmt = []
                for ri, row in enumerate(padded):
                    fmt.append([Paragraph(inline(c), body_s if ri>0 else
                                ParagraphStyle("TH", parent=body_s,
                                fontName="Helvetica-Bold", textColor=WHITE))
                                for c in row])
                tbl = Table(fmt, hAlign="LEFT", repeatRows=1)
                row_bg = []
                for ri in range(len(fmt)):
                    bg = ACCENT if ri == 0 else (LIGHT if ri % 2 == 0 else WHITE)
                    row_bg.append(("BACKGROUND",(0,ri),(-1,ri), bg))
                tbl.setStyle(TableStyle([
                    ("FONTSIZE",(0,0),(-1,-1),8),
                    ("GRID",(0,0),(-1,-1),0.3,colors.Color(0.8,0.8,0.8)),
                    ("TOPPADDING",(0,0),(-1,-1),3),
                    ("BOTTOMPADDING",(0,0),(-1,-1),3),
                    ("LEFTPADDING",(0,0),(-1,-1),5),
                ] + row_bg))
                fl.append(tbl)
                fl.append(Spacer(1,4))
                table_rows = []
            continue

        # title (#)
        if re.match(r"^# [^#]", line):
            fl.append(Paragraph(esc(line[2:]), title_s)); i+=1; continue
        # h2 (##)
        if re.match(r"^## [^#]", line):
            fl.append(HRFlowable(width="100%",thickness=1.2,color=ACCENT,spaceAfter=3,spaceBefore=6))
            fl.append(Paragraph(esc(line[3:]), h1_s)); i+=1; continue
        # h3 (###)
        if re.match(r"^### ", line):
            fl.append(Paragraph(esc(line[4:]), h2_s)); i+=1; continue

        # HR
        if line.startswith("---"):
            fl.append(HRFlowable(width="100%",thickness=0.4,color=GREY,spaceAfter=4)); i+=1; continue

        # italic byline *...*
        if re.match(r"^\*[^*]+\*$", line.strip()):
            fl.append(Paragraph(esc(line.strip()[1:-1]), italic_s)); i+=1; continue

        # blank
        if not line.strip():
            fl.append(Spacer(1,3)); i+=1; continue

        # numbered list
        if re.match(r"^\d+\. ", line):
            txt = re.sub(r"^\d+\. ","",line)
            m = re.match(r"^(\d+)\. ", line)
            num = m.group(1) if m else "•"
            fl.append(Paragraph(f"{num}.  {inline(txt)}", bullet_s)); i+=1; continue

        # bullet
        if line.startswith("- "):
            txt = line[2:].strip()
            # check for bold label: **X** — text
            m = re.match(r"\*\*(.+?)\*\*\s*[—–-]\s*(.+)", txt)
            if m:
                label = m.group(1); rest = m.group(2)
                fl.append(Paragraph(
                    f"<b>{'&nbsp;'*2}• {esc(label)}</b>  {inline(rest)}", bullet_s))
            else:
                fl.append(Paragraph(f"{'&nbsp;'*2}• {inline(txt)}", bullet_s))
            i+=1; continue

        # "315 / 315 passed" highlight
        if "315 / 315" in line or "315/315" in line:
            fl.append(Paragraph(inline(line.strip()), green_s)); i+=1; continue

        # normal
        fl.append(Paragraph(inline(line.strip()), body_s)); i+=1

    return fl

doc = SimpleDocTemplate(
    OUT, pagesize=A4,
    leftMargin=1.6*cm, rightMargin=1.6*cm,
    topMargin=1.5*cm, bottomMargin=1.5*cm
)
doc.build(parse(SRC))
print(f"Written: {OUT}")
from PyPDF2 import PdfReader
r = PdfReader(OUT)
print(f"Pages: {len(r.pages)}")
