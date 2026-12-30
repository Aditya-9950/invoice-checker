"""Make messy uploads in tests/messy/, to test what the app catches before any AI call.

  01_phone_photo_sideways_blurry.jpg  invoice 01 as a phone photo: on a desk, tilted,
                                      blurred, uneven light, turned sideways, 4032x3024
  six_pages.pdf                       invoice 01 plus 5 pages of terms (limit is 5)
  broken.pdf                          invoice 01 cut off partway, like a failed download
  notes_renamed.pdf                   a plain text file renamed to .pdf
  password_protected.pdf              invoice 01 locked with a password

The photo is drawn by the same code as the test PDFs (scripts/make_test_invoices.py),
with a small Pillow stand-in for the reportlab canvas, because no PDF renderer is installed.
Its fields are exactly invoice 01's.

Usage:  python scripts/make_messy_invoices.py
"""

import json
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import make_test_invoices  # noqa: E402  (draws the invoice layout)

OUT_DIR = ROOT / "tests" / "messy"
CLEAN_PDF = ROOT / "tests" / "invoices" / "01_clean.pdf"
PAGE_W, PAGE_H = LETTER  # points
SCALE = 3  # pixels per point for the photo: about 216 dpi


class PillowCanvas:
    """Just the reportlab canvas calls draw_invoice() uses, drawn onto a Pillow image."""

    def __init__(self, _path, pagesize):
        w, h = pagesize
        self.image = Image.new("RGB", (int(w * SCALE), int(h * SCALE)), "white")
        self.draw = ImageDraw.Draw(self.image)
        self.page_h = h
        self.font = None
        PillowCanvas.last = self

    def setTitle(self, _title):
        pass

    def setFont(self, name, size):
        self.font = ImageFont.load_default(size=size * SCALE)  # Pillow's built-in font, any OS

    def _xy(self, x, y):
        return x * SCALE, (self.page_h - y) * SCALE  # PDF y runs up, image y runs down

    def drawString(self, x, y, text):
        self.draw.text(self._xy(x, y), text, fill="black", font=self.font, anchor="ls")

    def drawRightString(self, x, y, text):
        self.draw.text(self._xy(x, y), text, fill="black", font=self.font, anchor="rs")

    def line(self, x1, y1, x2, y2):
        self.draw.line([self._xy(x1, y1), self._xy(x2, y2)], fill="black", width=SCALE)

    def save(self):
        pass


def invoice_01() -> dict:
    data = json.loads(make_test_invoices.GROUND_TRUTH.read_text(encoding="utf-8"))
    return next(inv for inv in data["invoices"] if inv["id"] == "01")


def phone_photo(path: Path) -> None:
    real_canvas = make_test_invoices.canvas.Canvas
    make_test_invoices.canvas.Canvas = PillowCanvas  # draw onto an image instead of a PDF
    try:
        make_test_invoices.draw_invoice(invoice_01(), path)
    finally:
        make_test_invoices.canvas.Canvas = real_canvas
    page = PillowCanvas.last.image

    # The page lying on a desk, slightly tilted, in a 4:3 phone frame.
    desk = Image.new("RGB", (3024, 4032), (118, 104, 92))
    tilted = page.rotate(4, expand=True, fillcolor=(118, 104, 92), resample=Image.BICUBIC)
    tilted.thumbnail((2800, 3800))
    desk.paste(tilted, ((desk.width - tilted.width) // 2, (desk.height - tilted.height) // 2))

    # Uneven light: darker towards the edges (vignette) and towards the bottom (a shadow).
    vignette = Image.radial_gradient("L").resize(desk.size, Image.BICUBIC)
    shadow = Image.linear_gradient("L").resize(desk.size, Image.BICUBIC).point(lambda v: int(v * 0.8))
    light = ImageChops.lighter(vignette, shadow).filter(ImageFilter.GaussianBlur(60))
    desk = Image.composite(ImageEnhance.Brightness(desk).enhance(0.55), desk, light)

    # Out of focus, plus sensor noise.
    desk = desk.filter(ImageFilter.GaussianBlur(3.5))
    noise = Image.effect_noise(desk.size, 18).convert("RGB")
    desk = Image.blend(desk, noise, 0.08)

    # Sideways: the phone was held in landscape and saved no orientation tag.
    desk = desk.rotate(90, expand=True)
    desk.save(path, "JPEG", quality=72)


def six_pages(path: Path) -> None:
    writer = PdfWriter(clone_from=str(CLEAN_PDF))
    terms_path = OUT_DIR / "_terms.pdf"
    c = canvas.Canvas(str(terms_path), pagesize=LETTER)
    for n in range(1, 6):
        c.setFont("Helvetica-Bold", 14)
        c.drawString(54, 740, f"Terms and conditions, page {n} of 5")
        c.setFont("Helvetica", 10)
        for i in range(40):
            c.drawString(54, 710 - 16 * i, f"{n}.{i + 1}  Standard supplier terms apply to all orders.")
        c.showPage()
    c.save()
    for p in PdfReader(str(terms_path)).pages:
        writer.add_page(p)
    with path.open("wb") as fh:
        writer.write(fh)
    terms_path.unlink()


def broken(path: Path) -> None:
    data = CLEAN_PDF.read_bytes()
    path.write_bytes(data[: len(data) // 3])  # a download that stopped a third of the way


def renamed_text(path: Path) -> None:
    path.write_text("Meeting notes, 12/30/2026\n- order more copy paper\n- call Quillfeather about invoice\n",
                    encoding="utf-8")


def password_protected(path: Path) -> None:
    writer = PdfWriter(clone_from=str(CLEAN_PDF))
    writer.encrypt(user_password="fernhaven", algorithm="RC4-128")  # AES would need the cryptography package
    with path.open("wb") as fh:
        writer.write(fh)


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    for name, make in [
        ("01_phone_photo_sideways_blurry.jpg", phone_photo),
        ("six_pages.pdf", six_pages),
        ("broken.pdf", broken),
        ("notes_renamed.pdf", renamed_text),
        ("password_protected.pdf", password_protected),
    ]:
        make(OUT_DIR / name)
        print(f"wrote tests/messy/{name}")


if __name__ == "__main__":
    main()
