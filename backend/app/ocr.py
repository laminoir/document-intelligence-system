"""Two independent OCR engines.

Tesseract reads the page. RapidOCR (PP-OCR neural models) re-reads only the small areas that hold
numbers and dates we rely on. They fail differently, so agreement between them means something;
asking one engine twice, or checking a value against the text it was taken from, does not.
"""
import threading

import cv2
import numpy as np
import tesserocr
from PIL import Image, ImageOps

from .config import settings
from .layout import build_lines

_local = threading.local()


def _tesseract():
    if not hasattr(_local, "tess"):
        _local.tess = tesserocr.PyTessBaseAPI(path=str(settings().models_dir / "tessdata"), lang="eng",
                                              psm=tesserocr.PSM.SPARSE_TEXT)
    return _local.tess


def _second_engine():
    if not hasattr(_local, "rapid"):
        from rapidocr_onnxruntime import RapidOCR
        _local.rapid = RapidOCR(intra_op_num_threads=2)
    return _local.rapid


def prepare(image: Image.Image) -> Image.Image:
    """Grey, upright by EXIF, at a size Tesseract likes, straightened, evenly lit."""
    image = ImageOps.exif_transpose(image).convert("L")
    long_side = max(image.size)
    if long_side < 2000 or long_side > 3600:
        k = min(3.0, 2400 / long_side)
        image = image.resize((max(1, round(image.width * k)), max(1, round(image.height * k))), Image.LANCZOS)
    a = np.asarray(image)
    background = cv2.medianBlur(cv2.dilate(a, np.ones((9, 9), np.uint8)), 31)
    a = 255 - cv2.absdiff(a, background)
    a = cv2.normalize(a, None, 0, 255, cv2.NORM_MINMAX)
    if cv2.meanStdDev(cv2.absdiff(a, cv2.medianBlur(a, 3)))[1][0][0] > 12:  # speckle
        a = cv2.medianBlur(a, 3)
    angle = skew(a)
    if abs(angle) >= 0.2:
        h, w = a.shape
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        a = cv2.warpAffine(a, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)
    return Image.fromarray(a)


def skew(a: np.ndarray) -> float:
    """Angle that makes rows of text line up best (projection profile), within 6 degrees."""
    small = cv2.resize(a, None, fx=700 / max(a.shape), fy=700 / max(a.shape), interpolation=cv2.INTER_AREA)
    ink = (small < 170).astype(np.float32)
    h, w = ink.shape

    def score(deg):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), deg, 1)
        rows = cv2.warpAffine(ink, m, (w, h)).sum(axis=1)
        return float(((rows[1:] - rows[:-1]) ** 2).sum())

    best = max(np.arange(-6, 6.1, 1.0), key=score)
    return float(max(np.arange(best - 0.8, best + 0.81, 0.2), key=score))


def _words(image: Image.Image) -> tuple[list[dict], float]:
    """Sparse mode finds text anywhere on the page but skips lone digits, such as a quantity of 4.
    Block mode finds those but can garble columns. Take the first and fill its gaps from the second."""
    out = _pass(image, tesserocr.PSM.SPARSE_TEXT)
    for w in _pass(image, tesserocr.PSM.SINGLE_BLOCK) if out else []:
        cx, cy = (w["x0"] + w["x1"]) / 2, (w["y0"] + w["y1"]) / 2
        if w["c"] > 0.6 and any(ch.isalnum() for ch in w["t"]) and not any(
                o["x0"] - 2 <= cx <= o["x1"] + 2 and o["y0"] - 2 <= cy <= o["y1"] + 2
                or w["x0"] <= (o["x0"] + o["x1"]) / 2 <= w["x1"] and w["y0"] <= (o["y0"] + o["y1"]) / 2 <= w["y1"] for o in out):
            out.append(w)
    chars = sum(len(w["t"]) for w in out) or 1
    return out, min(1.0, sum(len(w["t"]) * w["c"] for w in out) / chars) if out else 0.0


def _pass(image: Image.Image, mode) -> list[dict]:
    api = _tesseract()
    api.SetPageSegMode(mode)
    api.SetImage(image)
    api.SetSourceResolution(200)
    api.Recognize()
    out, level = [], tesserocr.RIL.WORD
    if not (api.GetUTF8Text() or "").strip():
        return []
    for r in tesserocr.iterate_level(api.GetIterator(), level):
        try:
            t = r.GetUTF8Text(level)
        except RuntimeError:
            continue
        box, conf = r.BoundingBox(level), r.Confidence(level) / 100
        # Marks on empty paper come back as single letters with almost no confidence.
        if not t or not t.strip() or not box or conf < 0.3 and (len(t.strip()) < 3 and not any(ch.isdigit() for ch in t) or not any(ch.isalnum() for ch in t)):
            continue
        out.append({"t": t.strip().strip("|"), "x0": box[0], "y0": box[1], "x1": box[2], "y1": box[3], "c": conf})
    return out


def _good(words) -> int:
    """Letters and digits in words of three or more that were read with confidence. Text read in the
    wrong direction gives many short, uncertain fragments; average confidence alone does not show it."""
    return sum(len(w["t"]) for w in words if w["c"] > 0.7 and sum(ch.isalnum() for ch in w["t"]) >= 3)


def read_image(image: Image.Image) -> tuple[list[dict], float, Image.Image]:
    """Return (lines, mean confidence, the straightened image the boxes refer to)."""
    image = prepare(image)
    words, conf = _words(image)
    good = _good(words)
    if (np.asarray(image) < 128).mean() > 0.0005 and good <= 0.5 * sum(len(w["t"]) for w in words):  # possibly sideways or upside down
        best = image
        for turn in (90, 180, 270):
            turned = image.rotate(turn, expand=True, fillcolor=255)
            w, c = _words(turned)
            if _good(w) > max(good, 40) * 1.2:
                good, words, conf, best = _good(w), w, c, turned
        image = best
    return build_lines(words, *image.size), conf, image


def second_reading(image: Image.Image, box: list[float]) -> str:
    """Read one small area with the other engine."""
    w, h = image.size
    x0, y0, x1, y1 = box
    pad = max(6, (y1 - y0) * h * 0.35)
    crop = image.crop((max(0, x0 * w - pad), max(0, y0 * h - pad), min(w, x1 * w + pad), min(h, y1 * h + pad)))
    if crop.width < 2 or crop.height < 2:
        return ""
    if crop.height < 48:
        k = 48 / crop.height
        crop = crop.resize((round(crop.width * k), 48), Image.LANCZOS)
    result, _ = _second_engine()(np.asarray(crop.convert("RGB")), use_det=False, use_cls=False)
    return " ".join(r[0] for r in result) if result else ""
