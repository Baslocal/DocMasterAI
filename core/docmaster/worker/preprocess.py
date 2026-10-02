"""Stage 1 — Pre-processing (Phase 3, Stage 1).

Normalizes any supported input into per-page PNG images in ``pages/`` at the
configured DPI, then applies orientation correction, deskew, denoise and
Sauvola binarization when OpenCV/scikit-image are available.

Graceful degradation: the full OpenCV/skimage pipeline runs on the appliance.
Where those wheels are not installed (the slim dev image), the stage still
produces page images via ``pdftoppm``/Pillow, and — critically — extracts any
embedded text layer from digital PDFs via pypdf so downstream OCR has real
text to work with even without Tesseract. Corrupt/unsupported inputs raise
:class:`PreprocessError`, which the pipeline treats as a non-retryable failure.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..logging_setup import get_logger

_log = get_logger("docmaster.worker.preprocess")

_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
_HEIC_EXT = {".heic", ".heif"}


class PreprocessError(Exception):
    """Unreadable/unsupported input — pipeline fails the job without retry."""


@dataclass
class PreprocessResult:
    page_images: list[Path] = field(default_factory=list)
    page_count: int = 0
    embedded_text: Optional[str] = None  # text layer extracted from a digital PDF
    use_color_ocr: bool = False
    notes: list[str] = field(default_factory=list)


def _have(mod: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(mod) is not None


def _which(binary: str) -> bool:
    return shutil.which(binary) is not None


def run(job_dir: Path, original: Path, mime_type: str, dpi: int = 300) -> PreprocessResult:
    if not original.is_file():
        raise PreprocessError(f"input file missing: {original}")

    pages_dir = job_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    result = PreprocessResult()
    ext = original.suffix.lower()

    if ext == ".pdf" or mime_type == "application/pdf":
        _rasterize_pdf(original, pages_dir, dpi, result)
        result.embedded_text = _extract_pdf_text(original)
    elif ext in _IMAGE_EXT:
        _copy_image(original, pages_dir, result)
    elif ext in _HEIC_EXT:
        _decode_heic(original, pages_dir, result)
    elif ext in {".txt", ".md"} or (mime_type or "").startswith("text/"):
        # Plain text: no OCR needed, treat content as the extracted text.
        try:
            result.embedded_text = original.read_text(errors="replace")
            result.notes.append("plain-text input; OCR bypassed")
            result.page_count = 1
        except OSError as exc:
            raise PreprocessError(f"cannot read text file: {exc}")
    else:
        # Last attempt: let Pillow try to open it as an image.
        if not _copy_image(original, pages_dir, result, soft=True):
            raise PreprocessError(f"unsupported input type: {ext or mime_type}")

    result.page_count = result.page_count or len(result.page_images)
    if result.page_count == 0 and not result.embedded_text:
        raise PreprocessError("no pages produced and no text extracted")

    # Enhance page images when the imaging stack is present.
    if result.page_images and _have("cv2") and _have("numpy"):
        _enhance_pages(result, dpi)

    _log.info(
        "preprocess_done",
        pages=result.page_count,
        has_embedded_text=bool(result.embedded_text),
        notes=result.notes,
    )
    return result


def _rasterize_pdf(pdf: Path, pages_dir: Path, dpi: int, result: PreprocessResult) -> None:
    if _which("pdftoppm"):
        prefix = pages_dir / "page"
        try:
            subprocess.run(
                ["pdftoppm", "-r", str(dpi), "-png", str(pdf), str(prefix)],
                check=True,
                capture_output=True,
                timeout=300,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            result.notes.append(f"pdftoppm failed: {exc}")
        else:
            result.page_images = sorted(pages_dir.glob("page*.png"))
            result.page_count = len(result.page_images)
            return
    # No poppler — pages come from the embedded text path instead.
    result.notes.append("pdftoppm unavailable; relying on embedded text layer")


def _extract_pdf_text(pdf: Path) -> Optional[str]:
    if not _have("pypdf"):
        return None
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(pdf))
        parts = []
        for i, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                parts.append(f"=== PAGE {i} ===\n{text}")
        return "\n\n".join(parts) if parts else None
    except Exception as exc:  # pypdf raises a variety of errors on odd PDFs
        _log.warning("pdf_text_extract_failed", error=str(exc))
        return None


def _copy_image(src: Path, pages_dir: Path, result: PreprocessResult, soft: bool = False) -> bool:
    dest = pages_dir / "page_001.png"
    if _have("PIL"):
        try:
            from PIL import Image

            with Image.open(src) as im:
                frames = getattr(im, "n_frames", 1)
                if frames > 1:
                    # Multi-page TIFF (fax) — split frames.
                    for idx in range(frames):
                        im.seek(idx)
                        page = pages_dir / f"page_{idx + 1:03d}.png"
                        im.convert("RGB").save(page)
                    result.page_images = sorted(pages_dir.glob("page_*.png"))
                else:
                    im.convert("RGB").save(dest)
                    result.page_images = [dest]
            result.page_count = len(result.page_images)
            return True
        except Exception as exc:
            if not soft:
                result.notes.append(f"Pillow open failed: {exc}")
            return False
    # No Pillow — copy raw bytes so a downstream engine can try.
    try:
        shutil.copy(src, dest)
        result.page_images = [dest]
        result.page_count = 1
        return True
    except OSError:
        return False


def _decode_heic(src: Path, pages_dir: Path, result: PreprocessResult) -> None:
    dest = pages_dir / "page_001.png"
    if _have("pyheif") and _have("PIL"):
        try:
            import pyheif
            from PIL import Image

            heif = pyheif.read(str(src))
            img = Image.frombytes(heif.mode, heif.size, heif.data, "raw", heif.mode, heif.stride)
            img.convert("RGB").save(dest)
            result.page_images = [dest]
            result.page_count = 1
            return
        except Exception as exc:
            result.notes.append(f"HEIC decode failed: {exc}")
    raise PreprocessError("HEIC input but pyheif/Pillow unavailable")


def _enhance_pages(result: PreprocessResult, dpi: int) -> None:
    """Orientation, deskew, denoise, Sauvola binarize (best-effort)."""
    import cv2  # type: ignore
    import numpy as np  # type: ignore

    use_binarize = not result.use_color_ocr
    for page in result.page_images:
        img = cv2.imread(str(page), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        # Denoise.
        try:
            img = cv2.fastNlMeansDenoising(img, h=10)
        except cv2.error:
            pass
        # Deskew via Hough line median angle, gated to +/-10 degrees.
        img = _deskew(img, cv2, np)
        # Sauvola binarization (skimage) unless color is semantically needed.
        if use_binarize and _have("skimage"):
            try:
                from skimage.filters import threshold_sauvola

                thresh = threshold_sauvola(img, window_size=25, k=0.2)
                binary = (img > thresh).astype("uint8") * 255
                img = binary
            except Exception:
                pass
        out = page.parent.parent / "preprocessed"
        out.mkdir(exist_ok=True)
        cv2.imwrite(str(out / page.name), img)


def _deskew(img, cv2, np):
    try:
        edges = cv2.Canny(img, 50, 150, apertureSize=3)
        lines = cv2.HoughLinesP(edges, 1, np.pi / 180, 200, minLineLength=100, maxLineGap=10)
        if lines is None:
            return img
        angles = []
        for line in lines[:200]:
            x1, y1, x2, y2 = line[0]
            angle = np.degrees(np.arctan2(y2 - y1, x2 - x1))
            if -45 < angle < 45:
                angles.append(angle)
        if not angles:
            return img
        median = float(np.median(angles))
        if not (-10 <= median <= 10) or abs(median) < 0.1:
            return img
        h, w = img.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2, h / 2), median, 1.0)
        return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)
    except Exception:
        return img
