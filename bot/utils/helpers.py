"""Small shared helpers."""
from __future__ import annotations

import hashlib
import re


def url_hash(url: str) -> str:
    """Stable cache key for a media URL (normalized)."""
    normalized = url.strip().split("?")[0].rstrip("/").lower()
    return hashlib.sha256(normalized.encode()).hexdigest()


def human_size(num_bytes: int | float) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}TB"


def progress_bar(percent: float, width: int = 12) -> str:
    percent = max(0.0, min(100.0, percent))
    filled = int(width * percent / 100)
    return "▓" * filled + "░" * (width - filled)


_URL_RE = re.compile(r"https?://[^\s]+", re.IGNORECASE)


def extract_first_url(text: str) -> str | None:
    match = _URL_RE.search(text or "")
    return match.group(0) if match else None
