"""Turn a rendered PDF into a 'scanned' image: rotation, noise, blur, JPEG artifacts."""

from __future__ import annotations

import io
import random
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageFilter


def rasterize(pdf: Path, dpi: int) -> list[Image.Image]:
    doc = pdfium.PdfDocument(str(pdf))
    pages = [doc[i].render(scale=dpi / 72).to_pil().convert("L") for i in range(len(doc))]
    doc.close()
    return pages


def degrade(
    img: Image.Image, rng: random.Random, np_rng: np.random.Generator, poor: bool = False
) -> Image.Image:
    angle = rng.uniform(-2.0, 2.0)
    img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=250)
    img = img.filter(
        ImageFilter.GaussianBlur(rng.uniform(0.9, 1.3) if poor else rng.uniform(0.4, 1.0))
    )
    arr = np.asarray(img, dtype=np.float32)
    contrast = rng.uniform(0.7, 0.85) if poor else rng.uniform(0.85, 1.05)
    arr = (arr - 128) * contrast + 128 + rng.uniform(-14, 6)
    if poor:  # uneven lighting (shadow gradient) and speckles
        h, w = arr.shape
        grad = np.linspace(rng.uniform(0.8, 1.0), rng.uniform(0.85, 1.0), w)[None, :]
        arr = (arr * grad).astype(np.float32)
        n = int(h * w * 0.0006)
        ys, xs = np_rng.integers(0, h, n), np_rng.integers(0, w, n)
        arr[ys, xs] = 40
    arr += np_rng.normal(0, rng.uniform(10, 16) if poor else rng.uniform(4, 11), arr.shape)
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "L")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=rng.randint(28, 42) if poor else rng.randint(40, 65))
    buf.seek(0)
    return Image.open(buf).convert("L")


def make_scan(pdf: Path, out_stem: Path, rng: random.Random, seed: int) -> tuple[Path, int, bool]:
    """Write the scan next to out_stem; return (path, dpi, poor_quality)."""
    dpi = rng.choice([150, 170, 200])
    np_rng = np.random.default_rng(seed)
    poor = rng.random() < 0.4
    pages = [degrade(p, rng, np_rng, poor) for p in rasterize(pdf, dpi)]
    fmt = rng.choice(["jpg", "jpg", "pdf", "png"]) if len(pages) == 1 else "pdf"
    if fmt == "jpg":
        path = out_stem.with_suffix(".jpg")
        pages[0].save(path, "JPEG", quality=rng.randint(45, 65), optimize=True, dpi=(dpi, dpi))
    elif fmt == "png":
        path = out_stem.with_suffix(".png")
        pages[0].quantize(16).save(path, optimize=True, dpi=(dpi, dpi))
    else:
        path = out_stem.with_suffix(".pdf")
        rgb = [p.convert("RGB") for p in pages]
        rgb[0].save(path, "PDF", resolution=dpi, save_all=True, append_images=rgb[1:], quality=55)
    return path, dpi, poor
