"""Parsing helpers for amounts, dates and currencies found in messy text."""
import re
from datetime import date, datetime

from dateutil import parser as dateparser

SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "৳": "BDT", "₹": "INR", "¥": "JPY", "₨": "PKR"}
WORD_CURRENCIES = {"tk": "BDT", "taka": "BDT", "rs": "INR", "dollars": "USD", "euro": "EUR", "euros": "EUR"}
ISO_CODES = {"USD", "EUR", "GBP", "BDT", "INR", "JPY", "CAD", "AUD", "SGD", "AED", "SAR", "CHF", "CNY", "PKR", "MYR"}

AMOUNT_RE = re.compile(r"\(?-?(?:[$€£৳₹¥]\s?)?\d{1,3}(?:[,.\s]\d{3})*(?:[.,]\d{1,2})?\)?|\(?-?(?:[$€£৳₹¥]\s?)?\d+(?:[.,]\d{1,2})?\)?")


def parse_amount(raw) -> float | None:
    """'1,234.56' / '1.234,56' / '$ 1 234.56' / '(12.00)' -> float. None when not a number."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-")
    s = re.sub(r"[^\d,.\s]", "", s).strip().replace(" ", "")
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):  # European 1.234,56
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = (head.replace(",", "") + "." + tail) if len(tail) in (1, 2) else s.replace(",", "")
    elif s.count(".") > 1:
        head, _, tail = s.rpartition(".")
        s = head.replace(".", "") + ("." + tail if len(tail) in (1, 2) else tail)
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def amounts_in(line: str) -> list[float]:
    out = []
    for m in AMOUNT_RE.finditer(line):
        tok = m.group(0)
        if not re.search(r"\d", tok):
            continue
        v = parse_amount(tok)
        if v is not None:
            out.append(v)
    return out


DATE_PATTERNS = [
    r"\d{4}-\d{2}-\d{2}",
    r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}",
    r"\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}",
    r"[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}",
]
DATE_RE = re.compile("|".join(f"(?:{p})" for p in DATE_PATTERNS))


def parse_date(raw, dayfirst: bool = True) -> tuple[str | None, bool]:
    """Return (ISO date, ambiguous). Ambiguous when day/month order cannot be told apart."""
    if raw is None:
        return None, False
    if isinstance(raw, (date, datetime)):
        d = raw.date() if isinstance(raw, datetime) else raw
        return d.isoformat(), False
    s = str(raw).strip()
    if not s:
        return None, False
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T].*)?", s):
        try:
            return datetime.fromisoformat(s[:10]).date().isoformat(), False
        except ValueError:
            return None, False
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", s)
    ambiguous = bool(m and int(m.group(1)) <= 12 and int(m.group(2)) <= 12 and m.group(1) != m.group(2))
    try:
        d = dateparser.parse(re.sub(r"(\d)(st|nd|rd|th)", r"\1", s), dayfirst=dayfirst, fuzzy=False)
    except (ValueError, OverflowError):
        return None, False
    if not (1990 <= d.year <= 2100):
        return None, False
    return d.date().isoformat(), ambiguous


def find_dates(text: str) -> list[str]:
    return [m.group(0) for m in DATE_RE.finditer(text)]


def detect_currency(text: str) -> tuple[str | None, float]:
    """Return (ISO code, confidence)."""
    codes = re.findall(r"\b([A-Z]{3})\b", text)
    counts: dict[str, int] = {}
    for c in codes:
        if c in ISO_CODES:
            counts[c] = counts.get(c, 0) + 1
    if counts:
        return max(counts, key=counts.get), 0.9
    for sym, code in SYMBOLS.items():
        if sym in text:
            return code, 0.6 if sym == "$" else 0.8  # "$" is also CAD/AUD/SGD...
    for w, code in WORD_CURRENCIES.items():
        if re.search(rf"\b{w}\.?\b", text, re.I):
            return code, 0.6
    return None, 0.0


def normalize_currency(raw) -> str | None:
    if not raw:
        return None
    s = str(raw).strip()
    if s.upper() in ISO_CODES:
        return s.upper()
    if s in SYMBOLS:
        return SYMBOLS[s]
    return WORD_CURRENCIES.get(s.lower().rstrip("."), s.upper()[:8] if re.fullmatch(r"[A-Za-z]{3}", s) else None)


def norm_key(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())
