"""Regex-based platform detection for incoming media URLs."""
from __future__ import annotations

import enum
import re


class Platform(str, enum.Enum):
    INSTAGRAM = "instagram"
    YOUTUBE = "youtube"
    TIKTOK = "tiktok"
    SPOTIFY = "spotify"
    SOUNDCLOUD = "soundcloud"
    PINTEREST = "pinterest"
    TWITTER = "twitter"
    GENERIC = "generic"


# Ordered: most specific first. Each maps to (Platform, compiled regex).
_PATTERNS: list[tuple[Platform, re.Pattern[str]]] = [
    (
        Platform.INSTAGRAM,
        re.compile(r"https?://(?:www\.)?instagram\.com/(?:p|reel|reels|tv|stories)/", re.I),
    ),
    (
        Platform.YOUTUBE,
        re.compile(
            r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?v=|shorts/|live/|embed/)|youtu\.be/)",
            re.I,
        ),
    ),
    (
        Platform.TIKTOK,
        re.compile(r"https?://(?:www\.|vm\.|vt\.|m\.)?tiktok\.com/", re.I),
    ),
    (
        Platform.SPOTIFY,
        re.compile(r"https?://open\.spotify\.com/(?:intl-[a-z]+/)?(?:track|playlist|album)/", re.I),
    ),
    (
        Platform.SOUNDCLOUD,
        re.compile(r"https?://(?:www\.|m\.)?soundcloud\.com/", re.I),
    ),
    (
        Platform.PINTEREST,
        re.compile(r"https?://(?:www\.|[a-z]{2}\.)?(?:pinterest\.[a-z.]+|pin\.it)/", re.I),
    ),
    (
        Platform.TWITTER,
        re.compile(r"https?://(?:www\.|mobile\.)?(?:twitter\.com|x\.com)/\w+/status/", re.I),
    ),
]


def detect_platform(url: str) -> Platform:
    for platform, pattern in _PATTERNS:
        if pattern.search(url):
            return platform
    # yt-dlp supports 1000+ sites; treat any other http(s) URL as generic.
    if re.match(r"https?://", url, re.I):
        return Platform.GENERIC
    return Platform.GENERIC


# Platforms where audio is the primary/only media (music services).
AUDIO_ONLY = {Platform.SPOTIFY, Platform.SOUNDCLOUD}

# Platforms that are photo-centric (video still possible).
PHOTO_CAPABLE = {Platform.INSTAGRAM, Platform.PINTEREST, Platform.TWITTER}
