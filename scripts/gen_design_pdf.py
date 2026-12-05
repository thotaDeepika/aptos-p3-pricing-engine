"""Generate docs/DESIGN.pdf from docs/DESIGN.md using reportlab."""
import os, re, sys
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Preformatted, HRFlowable, Table, TableStyle
)
from reportlab.lib.enums import TA_LEFT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "docs", "DESIGN.md")
OUT = os.path.join(ROOT, "docs", "DESIGN.pdf")

styles = getSampleStyleSheet()
title_style   = ParagraphStyle("Title2", parent=styles["Title"], fontSize=13, spaceAfter=4)
h1_style      = ParagraphStyle("H1", parent=styles["Heading1"], fontSize=10, spaceAfter=2, spaceBefore=6)
h2_style      = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=9, spaceAfter=2, spaceBefore=5)
body_style    = ParagraphStyle("Body", parent=styles["Normal"], fontSize=8, leading=10.5, spaceAfter=3)
code_style    = ParagraphStyle("Code", parent=styles["Code"], fontSize=6.5, leading=9,
                               fontName="Courier", backColor=colors.Color(0.95, 0.95, 0.95),
                               spaceAfter=3)
italic_style  = ParagraphStyle("Italic", parent=body_style, fontName="Helvetica-Oblique")

def escape(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def parse_md(path):
    flowables = []
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()

    in_code = False
    code_buf = []
    in_table = False
    table_rows = []

    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\n")

        # Code block
        if line.startswith("```"):
            if not in_code:
                in_code = True
                code_buf = []
            else:
                in_code = False
                flowables.append(Preformatted("\n".join(code_buf), code_style))
                code_buf = []
            i += 1
            continue
        if in_code:
            code_buf.append(line)
            i += 1
            continue

        # Table
        if line.startswith("|"):
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if all(re.match(r"^[-:]+$", c.replace(" ","")) for c in cells):
                i += 1
                continue
            table_rows.append(cells)
            i += 1
            # check if next line is still a table
            if i < len(lines) and lines[i].rstrip("\n").startswith("|"):
                continue
            # flush table
            if table_rows:
                col_count = max(len(r) for r in table_rows)
                padded = [r + [""] * (col_count - len(r)) for r in table_rows]
                tbl = Table(padded, hAlign="LEFT")
                tbl.setStyle(TableStyle([
                    ("FONTSIZE", (0,0), (-1,-1), 7.5),
                    ("GRID", (0,0), (-1,-1), 0.3, colors.grey),
                    ("BACKGROUND", (0,0), (-1,0), colors.Color(0.88,0.88,0.88)),
                    ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
                    ("TOPPADDING", (0,0), (-1,-1), 2),
                    ("BOTTOMPADDING", (0,0), (-1,-1), 2),
                ]))
                flowables.append(tbl)
                flowables.append(Spacer(1, 4))
                table_rows = []
            continue

        # Headings
        if line.startswith("# ") and not line.startswith("## "):
            flowables.append(Paragraph(escape(line[2:]), title_style))
            i += 1; continue
        if line.startswith("## "):
            flowables.append(HRFlowable(width="100%", thickness=0.5, color=colors.grey, spaceAfter=2))
            flowables.append(Paragraph(escape(line[3:]), h1_style))
            i += 1; continue
        if line.startswith("### "):
            flowables.append(Paragraph(escape(line[4:]), h2_style))
            i += 1; continue

        # HR
        if line.startswith("---"):
            i += 1; continue

        # Italic line (*text*)
        if re.match(r"^\*[^*]+\*$", line.strip()):
            flowables.append(Paragraph(escape(line.strip()[1:-1]), italic_style))
            i += 1; continue

        # Blank
        if not line.strip():
            flowables.append(Spacer(1, 4))
            i += 1; continue

        # Bullet
        if line.startswith("- "):
            txt = line[2:].strip()
            # handle **bold** inline
            txt = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(txt))
            flowables.append(Paragraph(f"• {txt}", body_style))
            i += 1; continue

        # Normal paragraph — handle inline bold/code
        txt = escape(line.strip())
        txt = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", txt)
        txt = re.sub(r"`(.+?)`", r"<font name='Courier'>\1</font>", txt)
        txt = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", txt)
        flowables.append(Paragraph(txt, body_style))
        i += 1

    return flowables

doc = SimpleDocTemplate(
    OUT, pagesize=A4,
    leftMargin=1.5*cm, rightMargin=1.5*cm, topMargin=1.5*cm, bottomMargin=1.5*cm
)
doc.build(parse_md(SRC))
print(f"Written {OUT}")

# Count pages
from reportlab.lib.pagesizes import A4
from PyPDF2 import PdfReader
try:
    r = PdfReader(OUT)
    print(f"Pages: {len(r.pages)}")
except Exception:
    print("(page count unavailable)")
