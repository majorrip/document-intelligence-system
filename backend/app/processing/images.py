"""JPG / PNG / TIFF (incl. multi-page TIFF) via OCR."""
from pathlib import Path

from PIL import Image, ImageSequence, UnidentifiedImageError

from .ocr import ocr_image
from .types import Page, ParsedDocument, ProcessingError

Image.MAX_IMAGE_PIXELS = 120_000_000  # decompression-bomb guard (~11k x 11k)
MAX_FRAMES = 500


def parse_image(path: Path) -> ParsedDocument:
    try:
        with Image.open(path) as probe:
            probe.verify()  # detects truncated / corrupted files
        img = Image.open(path)
        img.load()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as e:
        raise ProcessingError("corrupted_file", f"Could not read image: {e}") from e

    pages, warnings = [], []
    with img:
        for i, frame in enumerate(ImageSequence.Iterator(img)):
            if i >= MAX_FRAMES:
                warnings.append(f"Only the first {MAX_FRAMES} frames were processed.")
                break
            text, conf = ocr_image(frame.copy())
            pages.append(Page(i + 1, text, "ocr", ocr_confidence=conf))
    if not any(p.text.strip() for p in pages):
        warnings.append("OCR found no text in the image.")
    return ParsedDocument("image", pages, warnings=warnings)
