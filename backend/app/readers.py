"""Read one page of any supported file. Every reader returns the same shape."""
import csv
import io
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, UnidentifiedImageError

from . import ocr
from .config import settings
from .errors import DocumentError
from .layout import build_lines, text_of

MAX_ROWS = 50_000


@dataclass
class PageResult:
    method: str
    lines: list = field(default_factory=list)
    confidence: float | None = None
    image: Image.Image | None = None  # straightened scan that the boxes refer to
    label: str | None = None

    @property
    def text(self):
        return text_of(self.lines)


# ---------------------------------------------------------------- PDF
def open_pdf(path: Path) -> pdfium.PdfDocument:
    try:
        pdf = pdfium.PdfDocument(path)
        if len(pdf) == 0:
            raise DocumentError("corrupted", "The PDF has no pages.")
        return pdf
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise DocumentError("encrypted", "The PDF is password-protected. Upload an unlocked copy.")
        raise DocumentError("corrupted", "The PDF is damaged and cannot be opened.")


def read_pdf_page(pdf: pdfium.PdfDocument, number: int) -> PageResult:
    try:
        page = pdf[number - 1]
    except pdfium.PdfiumError:
        raise DocumentError("page_damaged", f"Page {number} is damaged.")
    lines = build_lines(*_pdf_words(page))
    # A scan can carry a few stray characters (a stamp, a page number); that is not a text layer.
    if sum(ch.isalnum() for line in lines for ch in line["t"]) >= 40:
        return PageResult("text", lines, 1.0)
    image = render(page, 200)
    lines, conf, image = ocr.read_image(image)
    return PageResult("ocr", lines, conf, image)


def render(page, dpi: int) -> Image.Image:
    w, h = page.get_size()
    scale = min(dpi / 72, (settings().max_image_pixels / max(1, w * h)) ** 0.5)
    return page.render(scale=scale).to_pil()


def _pdf_words(page) -> tuple[list[dict], float, float]:
    """Words with positions. Text that is invisible on the page (white, tiny) is still text here;
    that is why the model that reads it is given no tools and its answers are checked."""
    width, height = page.get_size()
    tp = page.get_textpage()
    n = tp.count_chars()
    text = tp.get_text_range() if n else ""
    words, cur = [], None
    if len(text) != n:  # surrogate pairs or odd mappings: fall back to one call per character
        text = "".join((tp.get_text_range(i, 1) or " ")[0] for i in range(n))
    for i, ch in enumerate(text):
        if ch.isspace() or ch in "\x00\ufffe\uffff":
            cur = None
            continue
        l, b, r, t = tp.get_charbox(i, loose=True)
        y0, y1 = height - t, height - b
        if cur and abs(y0 - cur["y0"]) < 2 and -2 < l - cur["x1"] < 0.25 * (y1 - y0) + 0.5:
            cur["t"] += ch
            cur["x1"] = max(cur["x1"], r)
            cur["y0"], cur["y1"] = min(cur["y0"], y0), max(cur["y1"], y1)
        else:
            cur = {"t": ch, "x0": l, "y0": y0, "x1": r, "y1": y1, "c": 1.0}
            words.append(cur)
    return words, width, height


# ---------------------------------------------------------------- images
def open_image(path: Path) -> Image.Image:
    Image.MAX_IMAGE_PIXELS = settings().max_image_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            return Image.open(path, formats=("JPEG", "PNG", "TIFF"))  # no other parser sees an upload
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise DocumentError("too_large", "The image has too many pixels to process safely.")
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise DocumentError("corrupted", "The image is damaged and cannot be opened.")


def read_image_frame(path: Path, number: int) -> PageResult:
    image = open_image(path)
    try:
        image.seek(number - 1)
        image.load()
    except (OSError, EOFError, SyntaxError, ValueError):
        raise DocumentError("page_damaged", f"Image frame {number} is damaged or incomplete.")
    lines, conf, image = ocr.read_image(image)
    return PageResult("ocr", lines, conf, image)


# ---------------------------------------------------------------- spreadsheets
def cell_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == datetime.min.time() else v.isoformat(" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(round(v, 6))
    return " ".join(str(v).split())


def col_name(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def read_sheets(path: Path, kind: str) -> list[tuple[str, list[list[str]]]]:
    """All sheets as (name, rows of text)."""
    try:
        if kind == "csv":
            return [("CSV", _read_csv(path))]
        if kind == "xls":
            import xlrd
            book = xlrd.open_workbook(path, logfile=io.StringIO())
            out = []
            for sh in book.sheets():
                rows = []
                for r in range(min(sh.nrows, MAX_ROWS)):
                    row = []
                    for c in sh.row(r):
                        v = c.value
                        if c.ctype == xlrd.XL_CELL_DATE:
                            v = xlrd.xldate_as_datetime(v, book.datemode)
                        elif c.ctype == xlrd.XL_CELL_ERROR:
                            v = None
                        row.append(cell_text(v))
                    rows.append(row)
                out.append((sh.name, rows))
            return out
        import openpyxl
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            # A stream, because stored files have no extension and openpyxl refuses such paths.
            book = openpyxl.load_workbook(io.BytesIO(path.read_bytes()), data_only=True, read_only=True)
            out = []
            for ws in book.worksheets:
                rows = [[cell_text(v) for v in row] for row, _ in zip(ws.iter_rows(values_only=True), range(MAX_ROWS))]
                out.append((ws.title, rows))
            book.close()
            return out
    except DocumentError:
        raise
    except Exception as e:  # these libraries raise many unrelated types on damaged files
        if "encrypt" in str(e).lower() or "password" in str(e).lower():
            raise DocumentError("encrypted", "The spreadsheet is password-protected. Upload an unlocked copy.")
        raise DocumentError("corrupted", "The spreadsheet is damaged and cannot be opened.")


def _read_csv(path: Path) -> list[list[str]]:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        if enc == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("latin-1")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    rows = [[cell_text(c) for c in row]
            for row, _ in zip(csv.reader(io.StringIO(text), delimiter=delimiter), range(MAX_ROWS))]
    if not any(any(r) for r in rows):
        raise DocumentError("empty_file", "The CSV file has no data.")
    return rows


def sheet_lines(rows: list[list[str]]) -> list[dict]:
    """Same line shape as pages, but each segment carries a cell reference in place of a box."""
    lines = []
    for r, row in enumerate(rows):
        segs = [{"t": v, "cell": f"{col_name(c)}{r + 1}", "c": 1.0} for c, v in enumerate(row) if v]
        if segs:
            lines.append({"t": " | ".join(s["t"] for s in segs), "s": segs})
    return lines


def count_pages(path: Path, kind: str) -> int:
    if kind == "pdf":
        pdf = open_pdf(path)
        n = len(pdf)
        pdf.close()
    elif kind == "image":
        n = getattr(open_image(path), "n_frames", 1)
    else:
        n = len(read_sheets(path, kind))
    if n > settings().max_pages:
        raise DocumentError("too_many_pages", f"The file has {n} pages; the limit is {settings().max_pages}.")
    return n
