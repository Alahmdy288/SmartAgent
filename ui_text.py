"""Presentation helpers for Windows/Arabic bidirectional text.

The model output is plain text. Technical tokens are explicitly isolated as LTR
runs rather than reversing the entire Arabic string.
"""
from __future__ import annotations

import re
import unicodedata

LTR_ISOLATE = '\u2066'
POP_ISOLATE = '\u2069'

# Windows paths, web URLs, API endpoints, filenames, model names and common
# technical values are separated into LTR runs by Unicode bidi isolation.
TECHNICAL = re.compile(
    r'https?://[^\s\u0600-\u06FF<>"\']+'
    r'|(?<!\w)[A-Za-z]:[\\/][^\s\u0600-\u06FF<>"\']+'
    r'|(?<!\w)[A-Za-z0-9_.-]+(?:[/\\][A-Za-z0-9_.-]+)+'
    r'|(?<!\w)[A-Za-z0-9_]+(?:[.\-:][A-Za-z0-9_]+)+' ,
    re.IGNORECASE,
)



def primarily_arabic(text: str) -> bool:
    """Use Arabic direction for messages with any Arabic script; otherwise LTR."""
    return any(unicodedata.bidirectional(ch) == 'AL' for ch in text)


def bidi_safe(text: str) -> str:
    """Isolate technical spans without changing user content or its logical order."""
    text = str(text)
    if not primarily_arabic(text):
        return text
    return TECHNICAL.sub(lambda m: LTR_ISOLATE + m.group(0) + POP_ISOLATE, text)


def normalize_message(text: str) -> str:
    return str(text).replace('\r\n', '\n').replace('\r', '\n').strip()
