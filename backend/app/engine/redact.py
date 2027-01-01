"""Remove secrets and personal data before an event is stored or queued."""

import re
from typing import Any

MASK = "[redacted]"
SECRET_KEY = re.compile(
    r"pass(word|wd|phrase)?$|secret|token|authorization|cookie|api[-_]?key|credential|private[-_]?key|"
    r"card[-_]?(number|no)|^pan$|cvv|cvc|^otp$|^pin$|ssn|aadhaar|iban",
    re.IGNORECASE,
)
PATTERNS = [
    re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"),  # JWT
    re.compile(r"\b(?:bearer|basic)\s+[\w.~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"\b(?:sk|pk|rk|ghp|gho|xox[abp]|AKIA)[-_]?[A-Za-z0-9_-]{12,}"),
    re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),  # user:password@host
    re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]*\w"),  # email
]
CARD = re.compile(r"(?<![\d.-])(?:\d[ -]?){13,19}(?![\d.-])")
MAX_TEXT, MAX_ITEMS, MAX_DEPTH = 2000, 100, 6


def redact(value: Any, depth: int = 0) -> Any:
    if depth > MAX_DEPTH:
        return "[too deep]"
    if isinstance(value, dict):
        return {
            str(k)[:100]: MASK if SECRET_KEY.search(str(k)) else redact(v, depth + 1)
            for k, v in list(value.items())[:MAX_ITEMS]
        }
    if isinstance(value, list):
        return [redact(v, depth + 1) for v in value[:MAX_ITEMS]]
    return redact_text(value) if isinstance(value, str) else value


def redact_text(text: str) -> str:
    text = text[:MAX_TEXT]
    for pattern in PATTERNS:
        text = pattern.sub(MASK, text)
    return CARD.sub(lambda m: MASK if _luhn(m.group()) else m.group(), text)


def _luhn(text: str) -> bool:
    """Real card numbers pass this check; order numbers and timestamps mostly do not."""
    digits = [int(c) for c in text if c.isdigit()][::-1]
    return sum(d if i % 2 == 0 else d * 2 - 9 * (d > 4) for i, d in enumerate(digits)) % 10 == 0
