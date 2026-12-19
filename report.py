import io, base64
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

def build(r):
    b = io.BytesIO(); c = canvas.Canvas(b, pagesize=A4); W, H = A4; y = H - 60
    c.setFont("Helvetica-Bold", 20); c.drawString(50, y, "TruthLens AI - Analysis Report"); y -= 32
    c.setFont("Helvetica", 11)
    for l in [f"File: {r['filename']} ({r['kind']})", f"Verdict: {r['verdict']}   |   Fake probability: {r['fake']}%",
              "Note: automated estimate (heuristics + optional ML); not legal proof."]:
        c.drawString(50, y, l); y -= 18
    y -= 8; c.setFont("Helvetica-Bold", 12); c.drawString(50, y, "Findings"); y -= 18; c.setFont("Helvetica", 10)
    for f in r["findings"]: c.drawString(55, y, "- " + f[:105]); y -= 15
    if r.get("heatmap"):
        c.drawImage(ImageReader(io.BytesIO(base64.b64decode(r["heatmap"]))), 50, max(y - 310, 40), width=400, height=300, preserveAspectRatio=True)
    c.save(); return b.getvalue()
