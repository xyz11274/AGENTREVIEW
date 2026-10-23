"""Credential redaction for error diagnostics, never for source or model text.

Callers must opt in at diagnostic boundaries. Applying this to a raw review or
source artifact would corrupt evidence, so this module is deliberately separate
from general JSON serialization and successful completion persistence.
"""

from __future__ import annotations

from collections.abc import Mapping
import os
import re
from typing import Any


REDACTED = "[REDACTED]"
_SECRET_ENV = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD)$", re.IGNORECASE)
_NAMED_CREDENTIAL = re.compile(
    r"(?P<prefix>\b(?:authorization|proxy-authorization|api[_-]?key|access[_-]?token|"
    r"refresh[_-]?token|client[_-]?secret|password)\b[\"']?\s*[:=]\s*)"
    r"(?P<value>\"[^\"\r\n]*\"|'[^'\r\n]*'|(?:Bearer|Basic)\s+[^\s,;\}\]\)]+|[^\s,;\}\]\)]+)",
    re.IGNORECASE,
)
_AUTH_SCHEME = re.compile(r"\b(Bearer|Basic)\s+[^\s,;\}\]\)\"']+", re.IGNORECASE)


def redact_error_text(value: Any) -> str:
    """Remove named credentials and active environment secret values from errors.

    Environment values are read at each call, including credentials installed
    after import. Very short values are ignored to avoid destroying diagnostics.
    Longest-first replacement avoids revealing a suffix when secrets overlap.
    """
    text = str(value)
    secrets = sorted({secret for name, secret in os.environ.items()
                      if _SECRET_ENV.search(name) and len(secret) >= 8},
                     key=lambda secret: (-len(secret), secret))
    for secret in secrets:
        text = text.replace(secret, REDACTED)
    text = _NAMED_CREDENTIAL.sub(lambda match: match.group("prefix") + REDACTED, text)
    return _AUTH_SCHEME.sub(lambda match: match.group(1) + " " + REDACTED, text)


def exception_diagnostic(error: BaseException, *, include_type: bool = True) -> str:
    value = f"{type(error).__name__}: {error}" if include_type else str(error)
    return redact_error_text(value)


def redact_diagnostic(value: Any) -> Any:
    """Copy a JSON-shaped *diagnostic* with sensitive strings redacted."""
    if isinstance(value, str):
        return redact_error_text(value)
    if isinstance(value, Mapping):
        return {redact_error_text(key) if isinstance(key, str) else key:
                REDACTED if isinstance(key, str) and _SECRET_ENV.search(key)
                else redact_diagnostic(item)
                for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [redact_diagnostic(item) for item in value]
    return value
