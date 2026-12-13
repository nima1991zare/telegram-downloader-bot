"""Download engine wrapping yt-dlp with async-safe execution and post-processing.

All blocking work (yt-dlp, ffmpeg, spotipy, file IO) runs inside
`asyncio.to_thread` so the aiogram event loop is never blocked.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import spotipy
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1
from mutagen.id3._util import ID3NoHeaderError
from spotipy.oauth2 import SpotifyClientCredentials
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError, ExtractorError

from bot.config import settings
from bot.database.models import MediaType
from bot.services.platforms import Platform, detect_platform
from bot.utils.logging import get_logger

log = get_logger("downloader")

DOWNLOAD_ROOT = Path(os.getenv("DOWNLOAD_DIR", "downloads"))
DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class DownloadException(Exception):
    """User-facing download failure with a friendly message."""

    def __init__(self, message: str, *, private: bool = False, too_large: bool = False):
        super().__init__(message)
        self.message = message
        self.private = private
        self.too_large = too_large


@dataclass
class QualityOption:
    label: str          # shown on the button, e.g. "1080p"
    key: str            # short identifier used in callback data, e.g. "v1080"
    media_type: MediaType
    ytdl_format: str     # yt-dlp format selector


@dataclass
class MediaInfo:
    title: str
    platform: Platform
    duration: int | None
    thumbnail: str | None
    is_playlist: bool
    options: list[QualityOption] = field(default_factory=list)
    uploader: str | None = None


@dataclass
class DownloadResult:
    path: Path
    media_type: MediaType
    title: str
    file_size: int
    thumbnail_path: Path | None = None
    duration: int | None = None
    width: int | None = None
    height: int | None = None
    artist: str | None = None


# ---- Quality menus per media type ----

def _video_options(max_height: int) -> list[QualityOption]:
    """Build the format selectors capped at the tier's max height."""
    tiers = [
        ("1080p", "v1080", 1080),
        ("720p", "v720", 720),
        ("480p", "v480", 480),
        ("360p", "v360", 360),
    ]
    options: list[QualityOption] = []
    for label, key, height in tiers:
        if height > max_height:
            continue
        # Robust chain: prefer mp4/m4a, then any muxed stream at the height,
        # then fall back to the single best format (covers TikTok, Twitter,
        # Pinterest and other single-stream sources that lack ext/height tags).
        fmt = (
            f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={height}]+bestaudio/"
            f"best[height<={height}]/best"
        )
        options.append(QualityOption(label, key, MediaType.VIDEO, fmt))
    # Audio extraction from any video
    options.append(
        QualityOption("🎵 Audio (MP3)", "amp3", MediaType.AUDIO, "bestaudio/best")
    )
    options.append(
        QualityOption("🎙 Voice note", "avoice", MediaType.VOICE, "bestaudio/best")
    )
    return options


class Downloader:
    """High-level download orchestrator."""

    def __init__(self) -> None:
        self._spotify: spotipy.Spotify | None = None
        if settings.spotify_client_id and settings.spotify_client_secret:
            self._spotify = spotipy.Spotify(
                auth_manager=SpotifyClientCredentials(
                    client_id=settings.spotify_client_id,
                    client_secret=settings.spotify_client_secret,
                )
            )

    # ---------- Base yt-dlp options ----------
    def _base_opts(self, workdir: Path) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "nocheckcertificate": True,
            "geo_bypass": True,
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 30,
            "http_headers": {"User-Agent": _USER_AGENT},
            "outtmpl": str(workdir / "%(id)s.%(ext)s"),
            "restrictfilenames": True,
            "concurrent_fragment_downloads": 4,
        }
        self._apply_cookies(opts)
        return opts

    @staticmethod
    def _apply_cookies(opts: dict[str, Any]) -> None:
        """Attach a cookies.txt for login-gated sites (Instagram, X, …)."""
        if settings.cookies_file and os.path.exists(settings.cookies_file):
            opts["cookiefile"] = settings.cookies_file

    # ---------- Metadata / quality probing ----------
    async def probe(self, url: str, *, max_height: int) -> MediaInfo:
        platform = detect_platform(url)

        if platform == Platform.SPOTIFY:
            return await asyncio.to_thread(self._probe_spotify, url)

        return await asyncio.to_thread(self._probe_ytdlp, url, platform, max_height)

    def _probe_ytdlp(self, url: str, platform: Platform, max_height: int) -> MediaInfo:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
            "nocheckcertificate": True,
            "geo_bypass": True,
            "http_headers": {"User-Agent": _USER_AGENT},
        }
        self._apply_cookies(opts)
        try:
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except (DownloadError, ExtractorError) as exc:
            raise self._translate_error(exc) from exc

        if info is None:
            raise DownloadException("Could not read that link.")

        is_playlist = info.get("_type") == "playlist"
        if is_playlist:
            entries = info.get("entries") or []
            title = info.get("title") or "Playlist"
            first = next((e for e in entries if e), {})
            thumb = first.get("thumbnail")
            options = _audio_option_only() if platform in {Platform.SOUNDCLOUD} else _video_options(max_height)
            return MediaInfo(
                title=f"{title} ({len(entries)} items)",
                platform=platform,
                duration=None,
                thumbnail=thumb,
                is_playlist=True,
                options=options,
                uploader=info.get("uploader"),
            )

        if platform == Platform.SOUNDCLOUD:
            options = _audio_option_only()
        else:
            options = _video_options(max_height)
            # If the source has no video stream, keep audio only.
            if not any(f.get("vcodec") not in (None, "none") for f in info.get("formats", [])):
                options = _audio_option_only()

        return MediaInfo(
            title=info.get("title") or "media",
            platform=platform,
            duration=info.get("duration"),
            thumbnail=info.get("thumbnail"),
            is_playlist=False,
            options=options,
            uploader=info.get("uploader") or info.get("channel"),
        )

    def _probe_spotify(self, url: str) -> MediaInfo:
        meta = self._spotify_metadata(url)
        return MediaInfo(
            title=f"{meta['artist']} - {meta['title']}",
            platform=Platform.SPOTIFY,
            duration=meta.get("duration"),
            thumbnail=meta.get("cover"),
            is_playlist=meta.get("is_playlist", False),
            options=_audio_option_only(),
            uploader=meta["artist"],
        )

    # ---------- Downloading ----------
    async def download(
        self,
        url: str,
        option: QualityOption,
        *,
        progress_cb: Callable[[float, str], None] | None = None,
    ) -> DownloadResult:
        platform = detect_platform(url)
        workdir = DOWNLOAD_ROOT / uuid.uuid4().hex
        workdir.mkdir(parents=True, exist_ok=True)

        loop = asyncio.get_running_loop()

        def _emit(percent: float, label: str) -> None:
            if progress_cb is not None:
                loop.call_soon_threadsafe(progress_cb, percent, label)

        try:
            if platform == Platform.SPOTIFY:
                return await asyncio.to_thread(
                    self._download_spotify, url, workdir, _emit
                )
            return await asyncio.to_thread(
                self._download_ytdlp, url, platform, option, workdir, _emit
            )
        except DownloadException:
            shutil.rmtree(workdir, ignore_errors=True)
            raise
        except (DownloadError, ExtractorError) as exc:
            shutil.rmtree(workdir, ignore_errors=True)
            raise self._translate_error(exc) from exc
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(workdir, ignore_errors=True)
            log.error("download_failed", url=url, error=str(exc))
            raise DownloadException("Download failed. Please try again later.") from exc

    def _progress_hook(self, emit: Callable[[float, str], None]) -> Callable[[dict], None]:
        last = {"pct": -5.0}

        def hook(d: dict[str, Any]) -> None:
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes", 0)
                if total:
                    pct = done / total * 100
                    # Only emit on ~5% milestones to avoid Telegram flood limits.
                    if pct - last["pct"] >= 5 or pct >= 100:
                        last["pct"] = pct
                        emit(pct, "Downloading")
            elif d.get("status") == "finished":
                emit(100.0, "Processing")

        return hook

    def _download_ytdlp(
        self,
        url: str,
        platform: Platform,
        option: QualityOption,
        workdir: Path,
        emit: Callable[[float, str], None],
    ) -> DownloadResult:
        opts = self._base_opts(workdir)
        opts["format"] = option.ytdl_format
        opts["progress_hooks"] = [self._progress_hook(emit)]
        opts["writethumbnail"] = True

        postprocessors: list[dict[str, Any]] = []
        if option.media_type == MediaType.VOICE:
            # Telegram voice notes must be OGG/Opus.
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "opus",
                    "preferredquality": "0",
                }
            )
        elif option.media_type == MediaType.AUDIO:
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "320",
                }
            )
            postprocessors.append({"key": "FFmpegMetadata"})
            postprocessors.append({"key": "EmbedThumbnail"})
        else:
            # Ensure a Telegram-friendly mp4 container.
            opts["merge_output_format"] = "mp4"
        opts["postprocessors"] = postprocessors

        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)

        if info is None:
            raise DownloadException("Could not download that link.")

        media_path = self._resolve_output(workdir, option.media_type)
        if option.media_type == MediaType.VOICE and media_path.suffix.lower() != ".ogg":
            # Telegram voice notes must carry an .ogg extension (Ogg/Opus).
            renamed = media_path.with_suffix(".ogg")
            media_path.rename(renamed)
            media_path = renamed
        self._enforce_size(media_path)

        thumb_path = self._find_thumbnail(workdir, media_path)
        width = info.get("width")
        height = info.get("height")

        return DownloadResult(
            path=media_path,
            media_type=option.media_type,
            title=info.get("title") or media_path.stem,
            file_size=media_path.stat().st_size,
            thumbnail_path=thumb_path,
            duration=info.get("duration"),
            width=width,
            height=height,
            artist=info.get("uploader"),
        )

    # ---------- Spotify (metadata -> YouTube audio fallback) ----------
    def _spotify_metadata(self, url: str) -> dict[str, Any]:
        if self._spotify is None:
            raise DownloadException(
                "Spotify support is not configured. Set SPOTIFY_CLIENT_ID/SECRET."
            )
        try:
            if "/track/" in url:
                track = self._spotify.track(url)
                return self._track_meta(track)
            if "/album/" in url or "/playlist/" in url:
                # Represent the first track; full playlist handled by caller.
                if "/album/" in url:
                    items = self._spotify.album_tracks(url)["items"]
                    first = self._spotify.track(items[0]["id"]) if items else None
                else:
                    items = self._spotify.playlist_items(url, limit=1)["items"]
                    first = items[0]["track"] if items else None
                if first is None:
                    raise DownloadException("That Spotify playlist/album is empty.")
                meta = self._track_meta(first)
                meta["is_playlist"] = True
                return meta
        except spotipy.SpotifyException as exc:
            raise DownloadException("Could not read that Spotify link.") from exc
        raise DownloadException("Unsupported Spotify link.")

    @staticmethod
    def _track_meta(track: dict[str, Any]) -> dict[str, Any]:
        artist = ", ".join(a["name"] for a in track.get("artists", [])) or "Unknown"
        images = (track.get("album") or {}).get("images") or []
        return {
            "title": track.get("name", "Unknown"),
            "artist": artist,
            "album": (track.get("album") or {}).get("name"),
            "cover": images[0]["url"] if images else None,
            "duration": (track.get("duration_ms") or 0) // 1000,
            "is_playlist": False,
        }

    def _download_spotify(
        self, url: str, workdir: Path, emit: Callable[[float, str], None]
    ) -> DownloadResult:
        meta = self._spotify_metadata(url)
        emit(10.0, "Finding audio source")

        query = f"{meta['artist']} - {meta['title']} audio"
        opts = self._base_opts(workdir)
        opts["format"] = "bestaudio/best"
        opts["noplaylist"] = True
        opts["default_search"] = "ytsearch1"
        opts["progress_hooks"] = [self._progress_hook(emit)]
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "320",
            }
        ]

        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch1:{query}", download=True)

        if info and info.get("entries"):
            info = info["entries"][0]
        if not info:
            raise DownloadException("Could not find a matching audio source.")

        media_path = self._resolve_output(workdir, MediaType.AUDIO)
        cover_path = self._download_cover(meta.get("cover"), workdir)
        self._tag_mp3(media_path, meta, cover_path)
        self._enforce_size(media_path)

        return DownloadResult(
            path=media_path,
            media_type=MediaType.AUDIO,
            title=f"{meta['artist']} - {meta['title']}",
            file_size=media_path.stat().st_size,
            thumbnail_path=cover_path,
            duration=meta.get("duration"),
            artist=meta["artist"],
        )

    # ---------- ID3 tagging ----------
    def _download_cover(self, cover_url: str | None, workdir: Path) -> Path | None:
        if not cover_url:
            return None
        try:
            import urllib.request

            dest = workdir / "cover.jpg"
            req = urllib.request.Request(cover_url, headers={"User-Agent": _USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
                dest.write_bytes(resp.read())
            return dest
        except Exception:  # noqa: BLE001
            return None

    def _tag_mp3(
        self, path: Path, meta: dict[str, Any], cover_path: Path | None
    ) -> None:
        try:
            try:
                tags = ID3(str(path))
            except ID3NoHeaderError:
                tags = ID3()
            tags["TIT2"] = TIT2(encoding=3, text=meta.get("title", ""))
            tags["TPE1"] = TPE1(encoding=3, text=meta.get("artist", ""))
            if meta.get("album"):
                tags["TALB"] = TALB(encoding=3, text=meta["album"])
            if cover_path and cover_path.exists():
                tags["APIC"] = APIC(
                    encoding=3,
                    mime="image/jpeg",
                    type=3,
                    desc="Cover",
                    data=cover_path.read_bytes(),
                )
            tags.save(str(path))
        except Exception as exc:  # noqa: BLE001
            log.warning("id3_tag_failed", error=str(exc))

    # ---------- Helpers ----------
    def _resolve_output(self, workdir: Path, media_type: MediaType) -> Path:
        if media_type == MediaType.AUDIO:
            wanted_ext = {".mp3", ".m4a", ".ogg", ".opus"}
        elif media_type == MediaType.VOICE:
            wanted_ext = {".ogg", ".opus", ".oga"}
        else:
            wanted_ext = {".mp4", ".mkv", ".webm"}
        candidates = [
            p for p in workdir.iterdir() if p.is_file() and p.suffix.lower() in wanted_ext
        ]
        if not candidates:
            # fall back to the largest non-image file
            candidates = [
                p
                for p in workdir.iterdir()
                if p.is_file() and p.suffix.lower() not in {".jpg", ".png", ".webp"}
            ]
        if not candidates:
            raise DownloadException("Download produced no media file.")
        return max(candidates, key=lambda p: p.stat().st_size)

    def _find_thumbnail(self, workdir: Path, media_path: Path) -> Path | None:
        for p in workdir.iterdir():
            if p.is_file() and p.suffix.lower() in {".jpg", ".png", ".webp"} and p != media_path:
                return p
        return None

    def _enforce_size(self, path: Path) -> None:
        size = path.stat().st_size
        if size > settings.max_file_size_bytes:
            raise DownloadException(
                f"File is {size / 1024 / 1024:.1f}MB, over the "
                f"{settings.max_file_size_mb}MB upload limit.",
                too_large=True,
            )

    def _translate_error(self, exc: Exception) -> DownloadException:
        text = str(exc).lower()
        if any(k in text for k in ("private", "login required", "sign in", "not available in your country")):
            return DownloadException(
                "This media is private, geo-blocked, or requires login.", private=True
            )
        if any(k in text for k in ("not available", "deleted", "removed", "unavailable", "404")):
            return DownloadException("This media was deleted or is unavailable.")
        if "unsupported url" in text:
            return DownloadException("That link isn't supported.")
        return DownloadException("Could not process that link.")


def _audio_option_only() -> list[QualityOption]:
    return [
        QualityOption("🎵 Audio (MP3 320k)", "amp3", MediaType.AUDIO, "bestaudio/best"),
        QualityOption("🎙 Voice note", "avoice", MediaType.VOICE, "bestaudio/best"),
    ]


# key -> height for rebuilding a QualityOption from compact callback data.
_KEY_HEIGHTS = {"v1080": 1080, "v720": 720, "v480": 480, "v360": 360}


def option_from_key(key: str) -> QualityOption | None:
    """Rebuild the chosen option from its callback key (no re-probe needed)."""
    if key == "amp3":
        return QualityOption("🎵 Audio (MP3 320k)", "amp3", MediaType.AUDIO, "bestaudio/best")
    if key == "avoice":
        return QualityOption("🎙 Voice note", "avoice", MediaType.VOICE, "bestaudio/best")
    height = _KEY_HEIGHTS.get(key)
    if height is None:
        return None
    label = f"{height}p"
    fmt = (
        f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={height}]+bestaudio/"
        f"best[height<={height}]/best"
    )
    return QualityOption(label, key, MediaType.VIDEO, fmt)


# singleton
downloader = Downloader()


def cleanup(result: DownloadResult) -> None:
    """Remove the per-download working directory after upload."""
    try:
        shutil.rmtree(result.path.parent, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass
