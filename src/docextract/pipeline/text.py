"""Load a pdf/image, get words with boxes (text layer or OCR) and a layout-preserving text."""

from __future__ import annotations

import math
import threading
import time
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np
import pdfplumber
import pypdfium2 as pdfium
from PIL import Image

from .state import Word

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
OCR_DPI = 200
_OCR: Any = None
_OCR_LOCK = threading.Lock()


def _ocr_engine() -> Any:
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR

        _OCR = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    return _OCR


def estimate_skew(img: Image.Image) -> float:
    """Skew angle in degrees (projection-profile search on a small binarised copy)."""
    g = img.convert("L")
    scale = 700 / max(g.size)
    small = g.resize((max(1, int(g.width * scale)), max(1, int(g.height * scale))))
    best, best_angle = -1.0, 0.0
    for a10 in range(-30, 31, 3):
        a = a10 / 10
        arr = np.asarray(small.rotate(a, fillcolor=255), dtype=np.float32) < 150
        score = float(np.var(arr.sum(axis=1)))
        if score > best:
            best, best_angle = score, a
    return best_angle


def _split_words(
    text: str, x0: float, x1: float, y0: float, y1: float, conf: float, page: int
) -> list[Word]:
    toks = text.split()
    if not toks:
        return []
    total = sum(len(t) for t in toks) + (len(toks) - 1)
    out: list[Word] = []
    pos = 0
    for t in toks:
        a = x0 + (x1 - x0) * pos / total
        b = x0 + (x1 - x0) * (pos + len(t)) / total
        out.append(Word(text=t, page=page, bbox=(a, y0, b, y1), conf=conf, line=-1))
        pos += len(t) + 1
    return out


def ocr_image(img: Image.Image, page: int) -> list[Word]:
    """OCR one page image; word boxes are line boxes split proportionally to characters,
    mapped back to the original (un-deskewed) image coordinates."""
    img = img.convert("RGB")
    angle = estimate_skew(img)
    work = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    with _OCR_LOCK:
        res, _ = _ocr_engine()(np.asarray(work))
    W, H = img.size
    cx, cy = W / 2, H / 2
    rad = math.radians(angle)
    cos, sin = math.cos(rad), math.sin(rad)

    def back(px: float, py: float) -> tuple[float, float]:
        # PIL rotate(angle) turns counter-clockwise; undo by rotating clockwise about the centre.
        dx, dy = px - cx, py - cy
        return cx + dx * cos - dy * sin, cy + dx * sin + dy * cos

    words: list[Word] = []
    for box, text, score in res or []:
        pts = [back(p[0], p[1]) for p in box]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1 = max(0.0, min(xs)) / W, min(W, max(xs)) / W
        y0, y1 = max(0.0, min(ys)) / H, min(H, max(ys)) / H
        words.extend(_split_words(text, x0, x1, y0, y1, float(score), page))
    return words


def render_pdf_page(pdf: pdfium.PdfDocument, i: int, dpi: int = OCR_DPI) -> Image.Image:
    return pdf[i].render(scale=dpi / 72).to_pil()


def pdf_text_words(plumber_page: Any, page: int) -> list[Word]:
    W, H = float(plumber_page.width), float(plumber_page.height)
    out: list[Word] = []
    for w in plumber_page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False):
        out.append(
            Word(
                text=w["text"],
                page=page,
                bbox=(w["x0"] / W, w["top"] / H, w["x1"] / W, w["bottom"] / H),
                conf=1.0,
                line=-1,
            )
        )
    return out


def assign_lines(words: list[Word]) -> None:
    """Group words into lines per page (in place) and order them in reading order."""
    words.sort(key=lambda w: (w["page"], (w["bbox"][1] + w["bbox"][3]) / 2))
    heights = [w["bbox"][3] - w["bbox"][1] for w in words] or [0.01]
    tol = 0.55 * median(heights)
    line = -1
    cur_y = -1.0
    cur_page = -1
    n_in_line = 0
    for w in words:
        yc = (w["bbox"][1] + w["bbox"][3]) / 2
        if w["page"] != cur_page or abs(yc - cur_y) > tol:
            line += 1
            cur_page, cur_y, n_in_line = w["page"], yc, 0
        w["line"] = line
        n_in_line += 1
        cur_y += (yc - cur_y) / n_in_line
    words.sort(key=lambda w: (w["line"], w["bbox"][0]))


def layout_text(words: list[Word], cols: int = 110) -> str:
    """Layout-preserving text: one text line per visual line, words placed by x position."""
    out: list[str] = []
    cur_line = -1
    cur_page = -1
    buf = ""
    for w in words:
        if w["page"] != cur_page:
            if buf:
                out.append(buf)
                buf = ""
            out.append(f"--- page {w['page'] + 1} ---")
            cur_page = w["page"]
            cur_line = -1
        if w["line"] != cur_line:
            if buf:
                out.append(buf)
            buf = ""
            cur_line = w["line"]
        col = int(w["bbox"][0] * cols)
        if len(buf) < col:
            buf += " " * (col - len(buf))
        elif buf:
            buf += " "
        buf += w["text"]
    if buf:
        out.append(buf)
    return "\n".join(out)


def load_document(path: str | Path, min_chars: int = 15) -> dict[str, Any]:
    """Return {kind, n_pages, is_scanned, words, text, ocr_ms}."""
    p = Path(path)
    ext = p.suffix.lower()
    words: list[Word] = []
    ocr_ms = 0.0
    if ext in IMAGE_EXT:
        kind, n_pages, scanned = "image", 1, True
        t0 = time.perf_counter()
        words = ocr_image(Image.open(p), 0)
        ocr_ms = (time.perf_counter() - t0) * 1000
    elif ext == ".pdf":
        scanned = False
        kind = "pdf_text"
        with pdfplumber.open(p) as plumber:
            n_pages = len(plumber.pages)
            pdf: pdfium.PdfDocument | None = None
            for i, page in enumerate(plumber.pages):
                pw = pdf_text_words(page, i)
                if sum(len(w["text"]) for w in pw) >= min_chars:
                    words.extend(pw)
                    continue
                scanned = True
                kind = "pdf_scan"
                if pdf is None:
                    pdf = pdfium.PdfDocument(str(p))
                t0 = time.perf_counter()
                words.extend(ocr_image(render_pdf_page(pdf, i), i))
                ocr_ms += (time.perf_counter() - t0) * 1000
    else:
        raise ValueError(f"unsupported file type: {ext}")
    assign_lines(words)
    return {
        "kind": kind,
        "n_pages": n_pages,
        "is_scanned": scanned,
        "words": words,
        "text": layout_text(words),
        "ocr_ms": ocr_ms,
    }
