"""Shared utility helpers."""

from __future__ import annotations

import random
import re
import time
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

from normalizers import clean_text


PROPERTY_FINDER_HOSTS = {"propertyfinder.ae", "www.propertyfinder.ae"}


def describe_exception(exc: BaseException) -> str:
    """Return a stable, user-facing exception summary."""
    detail = clean_text(str(exc))
    if detail:
        return f"{exc.__class__.__name__}: {detail}"
    return exc.__class__.__name__


def safe_slug(text: str, default: str = "project") -> str:
    """Create a filesystem-safe slug."""
    cleaned = clean_text(text).lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", cleaned)
    cleaned = cleaned.strip("-")
    if not cleaned:
        return default
    return cleaned[:80]


def ensure_directory(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def split_urls(text: str) -> list[str]:
    """Split newline-delimited URLs and keep order while de-duplicating."""
    seen: set[str] = set()
    urls: list[str] = []
    for raw_line in text.splitlines():
        url = clean_text(raw_line)
        if not url or url in seen:
            continue
        seen.add(url)
        urls.append(url)
    return urls


def is_allowed_propertyfinder_url(url: str) -> bool:
    """Allow only Property Finder UAE new-project pages."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False

    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.netloc.lower() not in PROPERTY_FINDER_HOSTS:
        return False
    return "new-project" in parsed.path.lower()


def coerce_blank(value: object, keep_blank: bool = True) -> object:
    if value in (None, [], ()):
        return "" if keep_blank else None
    if isinstance(value, str) and not value.strip():
        return "" if keep_blank else None
    return value


def dedupe_keep_order(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for value in values:
        cleaned = clean_text(value)
        if not cleaned:
            continue
        if cleaned in seen:
            continue
        seen.add(cleaned)
        output.append(cleaned)
    return output


def maybe_sleep(base_seconds: float) -> None:
    if base_seconds <= 0:
        return
    jitter = random.uniform(0.0, 0.4)
    time.sleep(base_seconds + jitter)


def is_transient_error(message: str) -> bool:
    lowered = message.lower()
    transient_markers = (
        "timeout",
        "timed out",
        "net::err",
        "connection",
        "temporarily",
        "navigation failed",
    )
    return any(marker in lowered for marker in transient_markers)
