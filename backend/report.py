"""PDF report for one analysis result."""
import io, base64
from datetime import datetime
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image

INK, MUTED, RULE = colors.HexColor("#161616"), colors.HexColor("#6b6a64"), colors.HexColor("#d9d7d0")
LEVEL = {"fake": colors.HexColor("#b42318"), "mixed": colors.HexColor("#a15c07"), "real": colors.HexColor("#17703f")}
S = {
    "title": ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=INK),
    "sub": ParagraphStyle("s", fontName="Helvetica", fontSize=9, leading=12, textColor=MUTED),
    "h": ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=INK, spaceBefore=12, spaceAfter=6),
    "body": ParagraphStyle("b", fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK),
    "small": ParagraphStyle("sm", fontName="Helvetica", fontSize=8, leading=10.5, textColor=MUTED),
    "mono": ParagraphStyle("m", fontName="Courier", fontSize=8, leading=10.5, textColor=INK),
    "flag": ParagraphStyle("f", fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK, leftIndent=8, spaceBefore=6),
    "flagcode": ParagraphStyle("fc", fontName="Courier", fontSize=8.5, leading=11, textColor=INK, leftIndent=8, spaceBefore=6),
    "why": ParagraphStyle("w", fontName="Helvetica", fontSize=8, leading=10.5, textColor=MUTED, leftIndent=8),
}


def P(text, style="body"):
    return Paragraph(escape(str(text)), S[style])


def grid(rows, widths, header=True):
    t = Table(rows, colWidths=widths, hAlign="LEFT")
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), .4, RULE),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("LEFTPADDING", (0, 0), (-1, -1), 0)]
    if header: style.append(("LINEBELOW", (0, 0), (-1, 0), .8, INK))
    t.setStyle(TableStyle(style)); return t


def _footer(c, doc):
    c.saveState(); c.setFont("Helvetica", 7.5); c.setFillColor(MUTED)
    c.drawString(20 * mm, 12 * mm, "TruthLens AI. Automated estimate from forensic checks and detection models. Not legal proof.")
    c.drawRightString(A4[0] - 20 * mm, 12 * mm, f"Page {doc.page}"); c.restoreState()


def build(r):
    b = io.BytesIO(); W = A4[0] - 40 * mm
    doc = SimpleDocTemplate(b, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=20 * mm,
                            title="TruthLens AI analysis report", author="TruthLens AI")
    created = str(r.get("created") or "")
    try: created = datetime.fromisoformat(created).astimezone().strftime("%d %b %Y, %H:%M")
    except ValueError: pass  # not a date: print it as it came
    story = [P("TruthLens AI analysis report", "title"), Spacer(1, 3),
             P("\u00a0\u00a0\u00a0\u00a0".join([f"Report {str(r.get('id') or 'unsaved')[:12]}", f"Generated {created}", f"Processing time {r.get('elapsed', 0)} s"]), "sub"), Spacer(1, 12)]

    col = LEVEL.get(r.get("level"), INK)
    score = Table([[Paragraph(f"<font color='{col.hexval().replace('0x', '#')}'>{r['fake']:.0f}%</font>",
                              ParagraphStyle("big", fontName="Helvetica-Bold", fontSize=34, leading=38)),
                    [Paragraph(f"<b>{escape(r['verdict'])}</b>", ParagraphStyle("v", fontName="Helvetica", fontSize=13, leading=16, textColor=col)),
                     P(f"Probability that this {r['kind']} is " + ("written by AI." if r["kind"] in ("text", "code") else "AI generated or manipulated."), "small"),
                     P(f"File: {r['filename']}", "small")]]], colWidths=[38 * mm, W - 38 * mm])
    score.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("LINEABOVE", (0, 0), (-1, 0), 1.2, INK), ("LINEBELOW", (0, 0), (-1, 0), .4, RULE),
                               ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story += [score]

    if r.get("signals"):
        story += [P("Signal breakdown", "h"),
                  grid([[P("Check"), P("What it looks at"), P("Score")]] +
                       [[P(s["name"]), P(s["note"], "small"), P(f"{s['score']:.0f} / 100")] for s in r["signals"]],
                       [55 * mm, W - 80 * mm, 25 * mm])]
    story += [P("Findings", "h")] + [P(f"{i}.  {x}") for i, x in enumerate(r["findings"], 1)]

    if r.get("heatmap"):
        img = ImageReader(io.BytesIO(base64.b64decode(r["heatmap"]))); iw, ih = img.getSize()
        w = min(W, 150 * mm); h = w * ih / iw
        if h > 110 * mm: h = 110 * mm; w = h * iw / ih
        caption = "Mel spectrogram (warm colours are louder frequencies)." if r["kind"] == "audio" else \
                  "Error level heatmap. Red areas show the strongest compression inconsistency."
        story += [P("Heatmap", "h"), Image(io.BytesIO(base64.b64decode(r["heatmap"])), width=w, height=h, hAlign="LEFT"),
                  Spacer(1, 4), P(caption, "small")]
    flagged = [h for h in r.get("highlights", []) if h.get("f") == 1][:12]
    if flagged:
        story.append(P("Flagged passages", "h"))
        for h in flagged:
            t = h["t"] if len(h["t"]) <= 300 else h["t"][:300].rsplit(" ", 1)[0] + " [...]"
            story += [P(t, "flagcode" if r["kind"] == "code" else "flag"), P(h["why"], "why")]

    story += [P("File details", "h"),
              grid([[P(k, "small"), P(v, "mono" if k == "SHA-256" else "body")] for k, v in r.get("metadata", {}).items()],
                   [40 * mm, W - 40 * mm], header=False),
              Spacer(1, 14),
              P("How to read this report: scores from 0 to 39 point to authentic content, 40 to 59 are inconclusive and 60 to 100 "
                "point to AI generation or manipulation. Results come from automated analysis and can be wrong. Confirm important "
                "media with the original source.", "small")]
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return b.getvalue()
