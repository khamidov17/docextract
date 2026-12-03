"""Render document pages to PNG for the review screen."""

from __future__ import annotations

import io
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

PDF_SCALE = 2.0  # ~144 dpi


def page_count(path: Path) -> int:
    if path.suffix.lower() == ".pdf":
        pdf = pdfium.PdfDocument(str(path))
        try:
            return len(pdf)
        finally:
            pdf.close()
    return 1


def render_page_png(path: Path, n: int) -> bytes | None:
    """PNG bytes for 1-based page n, or None if the page does not exist."""
    if n < 1:
        return None
    if path.suffix.lower() == ".pdf":
        pdf = pdfium.PdfDocument(str(path))
        try:
            if n > len(pdf):
                return None
            image = pdf[n - 1].render(scale=PDF_SCALE).to_pil().convert("RGB")
        finally:
            pdf.close()
    else:
        if n != 1:
            return None
        image = Image.open(path)
        image.load()
        image = image.convert("RGB")
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=False)
    return buf.getvalue()
