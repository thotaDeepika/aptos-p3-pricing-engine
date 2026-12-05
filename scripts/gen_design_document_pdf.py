"""Generate DESIGN_DOCUMENT.pdf — clean 2-page report."""
import os, re, shutil
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer,
    HRFlowable, Table, TableStyle, KeepTogether
)
from reportlab.lib.enums import TA_CENTER

W, H = A4
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC  = os.path.join(ROOT, "docs", "DESIGN_DOCUMENT.md")
OUT  = os.path.join(ROOT, "docs", "DESIGN_DOCUMENT.pdf")
OUT2 = os.path.join(ROOT, "DESIGN_DOCUMENT.pdf")

BLACK = colors.HexColor("#111111")
DGREY = colors.HexColor("#444444")
MGREY = colors.HexColor("#777777")
LGREY = colors.HexColor("#f2f2f2")
BORDER= colors.HexColor("#aaaaaa")
WHITE = colors.white

SS = getSampleStyleSheet()
def sty(name, **kw):
    return ParagraphStyle(name, parent=kw.pop("parent", SS["Normal"]), **kw)

TITLE = sty("T",  fontName="Helvetica-Bold", fontSize=15, textColor=BLACK,
            leading=18, spaceAfter=3, alignment=TA_CENTER)
META  = sty("M",  fontName="Helvetica", fontSize=9, textColor=MGREY,
            leading=12, spaceAfter=2, alignment=TA_CENTER)
H1    = sty("H1", fontName="Helvetica-Bold", fontSize=9.5, textColor=BLACK,
            spaceBefore=8, spaceAfter=2, leading=12)
BODY  = sty("Bo", fontName="Helvetica", fontSize=8.5, leading=12,
            textColor=DGREY, spaceAfter=3)
BUL   = sty("Bu", fontName="Helvetica", fontSize=8.5, leading=12,
            textColor=DGREY, leftIndent=10, firstLineIndent=-6, spaceAfter=2)
TH    = sty("TH", fontName="Helvetica-Bold", fontSize=8, textColor=BLACK, leading=10)
TD    = sty("TD", fontName="Helvetica",      fontSize=8, textColor=DGREY, leading=10)

def esc(t):
    return t.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

def inline(t):
    t = esc(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`(.+?)`", r"<font name='Courier' size='8'>\1</font>", t)
    return t

def mk_table(rows):
    col_n = max(len(r) for r in rows)
    padded = [r + [""]*(col_n - len(r)) for r in rows]
    fmt = [[Paragraph(inline(c), TH if ri==0 else TD) for c in row]
           for ri, row in enumerate(padded)]
    avail = W - 4.0*cm
    cw = {2: [avail*0.28, avail*0.72], 3: [avail*0.22, avail*0.25, avail*0.53]}
    col_w = cw.get(col_n, [avail/col_n]*col_n)
    tbl = Table(fmt, colWidths=col_w, hAlign="LEFT", repeatRows=1)
    rs = [("BACKGROUND",(0,ri),(-1,ri), LGREY if ri==0 else (WHITE if ri%2 else colors.HexColor("#fafafa")))
          for ri in range(len(fmt))]
    tbl.setStyle(TableStyle([
        ("GRID",(0,0),(-1,-1),0.4,BORDER),
        ("TOPPADDING",(0,0),(-1,-1),3), ("BOTTOMPADDING",(0,0),(-1,-1),3),
        ("LEFTPADDING",(0,0),(-1,-1),5), ("RIGHTPADDING",(0,0),(-1,-1),5),
        ("VALIGN",(0,0),(-1,-1),"TOP"),
    ] + rs))
    return tbl

def parse(path):
    fl = []
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    in_code = False; code_buf = []; table_rows = []; skip_title = True
    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\n")
        if line.startswith("```"):
            in_code = not in_code
            if not in_code and code_buf:
                fl.append(Paragraph("<font name='Courier' size='8'>" +
                    esc("\n".join(code_buf)).replace("\n","<br/>") + "</font>", BODY))
                code_buf = []
            i += 1; continue
        if in_code:
            code_buf.append(line); i += 1; continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if all(re.match(r"^[-:]+$", c.replace(" ","")) for c in cells):
                i += 1; continue
            table_rows.append(cells); i += 1
            if i < len(lines) and lines[i].rstrip("\n").startswith("|"): continue
            if table_rows:
                fl.append(mk_table(table_rows)); fl.append(Spacer(1,4)); table_rows = []
            continue
        if re.match(r"^# ", line):
            skip_title = False; i += 1; continue
        if re.match(r"^## ", line):
            fl.append(KeepTogether([
                HRFlowable(width="100%", thickness=0.4, color=BORDER, spaceBefore=4, spaceAfter=2),
                Paragraph(inline(line[3:].strip()), H1),
            ])); i += 1; continue
        if re.match(r"^\*\*[^*]", line.strip()) and line.strip().endswith("**"):
            fl.append(Paragraph(esc(line.strip()[2:-2]),
                sty("BL", fontName="Helvetica-Oblique", fontSize=8.5,
                    textColor=MGREY, spaceAfter=6, alignment=TA_CENTER))); i += 1; continue
        if line.startswith("---"):
            i += 1; continue
        if not line.strip():
            fl.append(Spacer(1, 2)); i += 1; continue
        if line.startswith("- "):
            txt = line[2:].strip()
            m = re.match(r"\*\*(.+?)\*\*\s*([—–|-])\s*(.+)", txt)
            fl.append(Paragraph(
                f"<b>• {esc(m.group(1))}</b> — {inline(m.group(3))}" if m
                else f"• {inline(txt)}", BUL)); i += 1; continue
        fl.append(Paragraph(inline(line.strip()), BODY)); i += 1
    return fl

doc = SimpleDocTemplate(OUT, pagesize=A4,
    leftMargin=2.0*cm, rightMargin=2.0*cm,
    topMargin=1.8*cm, bottomMargin=1.8*cm,
    title="Design Document — P3 Promotion & Pricing Engine",
    author="Deepika Thota")

story = [
    Paragraph("Design Document", TITLE),
    Paragraph("P3 Promotion &amp; Pricing Engine", META),
    Paragraph("Deepika Thota  ·  Roll No. 1MS23CS191  ·  Aptos Intern Hiring 2027", META),
    Spacer(1, 4),
    HRFlowable(width="100%", thickness=0.8, color=BLACK, spaceAfter=6),
]
story.extend(parse(SRC))
doc.build(story)
print(f"Written: {OUT}")
shutil.copy2(OUT, OUT2)
print(f"Copied:  {OUT2}")
from PyPDF2 import PdfReader
print(f"Pages: {len(PdfReader(OUT).pages)}")
