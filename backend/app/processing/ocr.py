"""OCR with image clean-up for poor-quality scans and photos."""
import io
import logging
import os

# Tesseract is multi-threaded via OpenMP. We parallelise across pages instead, so each
# process must stay single-threaded or N pages x N threads thrash the CPU (measured: a
# 1-second page took >10 minutes with 4 parallel 4-thread processes).
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

import cv2
import numpy as np
import pytesseract
from PIL import Image, ImageOps

from ..config import get_settings
from .layout import words_to_lines

log = logging.getLogger(__name__)
MAX_SIDE = 5000  # guard against decompression bombs / huge scans


def _to_gray(img: Image.Image) -> np.ndarray:
    img = ImageOps.exif_transpose(img)  # phone photos
    if img.mode not in ("L", "RGB"):
        img = img.convert("RGB")
    arr = np.array(img)
    if arr.ndim == 3:
        arr = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    return arr


def skew_angle(binary: np.ndarray) -> float:
    """Estimate text skew (degrees) by maximising the variance of the horizontal projection
    profile over candidate rotations. Works on a downscaled copy, so it is cheap."""
    ink = (binary < 128).astype(np.uint8) * 255
    scale = 800 / max(ink.shape)
    small = cv2.resize(ink, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else ink
    h, w = small.shape
    best, best_angle = -1.0, 0.0
    for angle in np.arange(-6, 6.01, 0.25):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
        rot = cv2.warpAffine(small, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
        score = float(np.var(rot.sum(axis=1)))
        if score > best:
            best, best_angle = score, float(angle)
    return best_angle


def _deskew(binary: np.ndarray) -> np.ndarray:
    angle = skew_angle(binary)
    if abs(angle) < 0.2:
        return binary
    h, w = binary.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(binary, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=255)


def preprocess(img: Image.Image) -> np.ndarray:
    gray = _to_gray(img)
    h, w = gray.shape
    scale = 1.0
    if max(h, w) > MAX_SIDE:
        scale = MAX_SIDE / max(h, w)
    elif max(h, w) < 1600:  # low-resolution photo: upscale so glyphs are ~30px tall
        scale = min(2.5, 1600 / max(h, w))
    if scale != 1.0:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # Denoise, only if the image is noisy (cheap estimate via Laplacian variance of background)
    gray = cv2.fastNlMeansDenoising(gray, None, h=12, templateWindowSize=7, searchWindowSize=21) if _noisy(gray) else gray
    # Normalise uneven lighting, then binarise
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (25, 25)))
    norm = cv2.divide(gray, bg, scale=255)
    binary = cv2.threshold(norm, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    return _deskew(binary)


def _noisy(gray: np.ndarray) -> bool:
    sample = gray[:: max(1, gray.shape[0] // 400), :: max(1, gray.shape[1] // 400)]
    light = sample[sample > 180]
    return light.size > 0 and float(np.std(light)) > 12


def ocr_image(img: Image.Image) -> tuple[str, float]:
    """Return (text, mean word confidence 0-100)."""
    s = get_settings()
    processed = preprocess(img)
    data = pytesseract.image_to_data(processed, lang=s.ocr_lang, config="--oem 1 --psm 4",
                                     output_type=pytesseract.Output.DICT, timeout=s.ocr_page_timeout_s)
    words, confs = [], []
    for i, word in enumerate(data["text"]):
        if not word.strip():
            continue
        conf = float(data["conf"][i])
        if conf >= 0:
            confs.append(conf)
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append((x, y, x + w, y + h, word))
    text = words_to_lines(words)
    mean = round(sum(confs) / len(confs), 1) if confs else 0.0
    return text, mean


def ocr_bytes(png_bytes: bytes) -> tuple[str, float]:
    return ocr_image(Image.open(io.BytesIO(png_bytes)))
