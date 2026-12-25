# Telegram Media Downloader Bot

Production-ready, high-concurrency Telegram bot that downloads media from
**YouTube, Instagram, TikTok, Spotify, SoundCloud, Pinterest, Twitter/X** and
1000+ other sites via `yt-dlp`. Built on `aiogram 3.x` (AsyncIO), PostgreSQL
(`SQLAlchemy 2.0` async), and Redis.

## Features

- **Universal link handler** — regex platform detection, fully async pipeline.
- **Output formats** — video (up to 1080p), MP3 320k, and **Telegram voice notes** (Ogg/Opus).
- **Intelligent caching** — resends via Telegram `file_id` on repeat links (0 bandwidth, instant).
- **Tiered monetization** — free (3/day) vs. premium (unlimited, 1080p/320kbps, batch).
- **Payments** — Telegram Stars, @CryptoBot (USDT/TON), extensible local gateway hook.
- **Forced sponsor-channel join** gate.
- **Admin panel** — `/broadcast`, `/stats`, `/ban`, `/unban`, `/grant_premium`, `/revoke_premium`.
- **Leaky-bucket rate limiting** (atomic Redis Lua), progress bars, robust error handling.

## Project structure

```
Downloader Bot/
├── docker-compose.yml        # bot + postgres + redis
├── Dockerfile                # python 3.11 + ffmpeg
├── requirements.txt
├── .env.example
└── bot/
    ├── __main__.py           # entrypoint & wiring
    ├── config.py             # pydantic settings
    ├── cache/
    │   └── redis_client.py   # pool, file_id cache, leaky-bucket limiter
    ├── database/
    │   ├── base.py           # async engine + session factory
    │   ├── models.py         # User, Subscription, DownloadLog, CachedMedia
    │   └── repositories.py   # all data access
    ├── services/
    │   ├── platforms.py      # URL -> Platform detection
    │   ├── downloader.py     # yt-dlp engine + Spotify + ID3 tagging
    │   └── cryptobot.py      # Crypto Pay API client
    ├── middlewares/
    │   ├── database.py       # session injection + commit/rollback
    │   ├── user.py           # auto-register + ban gate
    │   ├── throttling.py     # redis rate limit
    │   └── subscription.py   # sponsor-channel membership check
    ├── keyboards/inline.py
    └── handlers/
        ├── start.py          # /start /help /account
        ├── download.py       # core workflow
        ├── payments.py       # Stars + crypto
        ├── admin.py          # admin commands
        └── callbacks.py      # fallbacks
```

## Quick start (Docker)

1. Copy env and fill it in:
   ```bash
   cp .env.example .env
   ```
   Set at minimum `BOT_TOKEN` and `ADMIN_IDS`.

2. Launch the stack:
   ```bash
   docker compose up -d --build
   ```

3. Tables are created automatically on first boot. Open your bot in Telegram
   and send `/start`.

## Local development (without Docker)

Requires Python 3.11+, `ffmpeg` on PATH, and running Postgres + Redis.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
# point POSTGRES_HOST / REDIS_HOST at localhost in .env
python -m bot
```

## Platform support (tested 2026-11)

| Platform | Status | Notes |
|---|---|---|
| YouTube / Shorts | ✅ | Works anonymously |
| TikTok | ✅ | Video, audio, voice-note |
| SoundCloud | ✅ | Non-DRM tracks (major-label Go+ tracks are DRM-locked) |
| Spotify | ✅* | Metadata via API, audio matched from YouTube; needs `SPOTIFY_CLIENT_ID/SECRET` |
| Instagram | 🔑 | **Requires `COOKIES_FILE`** — refuses anonymous access |
| Twitter/X | 🔑 | Usually requires `COOKIES_FILE` for protected/age-gated media |
| Pinterest | ⚠️ | Video pins work; image-only pins are not yet delivered as photos |

### Enabling Instagram / Twitter (cookies)

Instagram and X block anonymous downloads. Export a `cookies.txt` (Netscape
format) from a browser logged into the account — e.g. the
[Get cookies.txt LOCALLY](https://chromewebstore.google.com/) extension — place
it at `./cookies/cookies.txt`, and it is mounted into the container and used by
`yt-dlp`. Use a throwaway account; cookies grant access to that account.

## Notes & limits

- **50MB upload cap**: the public Telegram Bot API limits bot uploads to 50MB.
  Files over the limit are rejected with an upsell. To raise it to **2GB**,
  run a [self-hosted Bot API server](https://github.com/tdlib/telegram-bot-api)
  and set `TELEGRAM_API_URL` in `.env`.
- **Spotify**: `spotipy` reads metadata only; audio is matched and fetched from a
  public source via `yt-dlp`, then tagged (ID3 title/artist/album + cover art).
- **Sponsor check** requires the bot to be an admin of each sponsor channel.
- All blocking IO (`yt-dlp`, ffmpeg, DB, HTTP) runs via `asyncio.to_thread` or
  async drivers, so the event loop never blocks.
- Respect each platform's Terms of Service and applicable copyright law when
  deploying.

## Payment setup

- **Telegram Stars**: works out of the box (uses `XTR` currency, no extra keys).
- **Crypto**: create a Crypto Pay app in [@CryptoBot](https://t.me/CryptoBot),
  put the token in `CRYPTOBOT_TOKEN`.
- **Local gateway (ZarinPal, etc.)**: a hook is scaffolded in `.env`; wire your
  provider in `handlers/payments.py` under the `buy:local` branch.

---

## 🤖 Continue with a new AI — Handoff (2026-11-08)
- **What:** Download media from YouTube/Instagram/TikTok/etc; tiered free/premium; Stars/CryptoBot payments.
- **Built with:** aiogram 3.x + SQLAlchemy async + PostgreSQL + Redis + yt-dlp. Dockerized.
- **Run:** copy `.env.example` → `.env` and fill it (see `Desktop/ALL-SECRETS.md` for which keys), then `docker compose up -d` (or `pip install -r requirements.txt && python main.py`).
- **⚠️ Do NOT touch / never commit:** `.env` (BOT_TOKEN, API keys), `data/` (SQLite DB + media). No live secrets are committed — only `.env.example` templates ship.

---

### Built by Nima Zare

**Nima Zare** — Full-Stack Developer & Product Builder · Shiraz, Iran · remote worldwide

- Portfolio: [nimabuild.podu.dev](https://nimabuild.podu.dev/)
- GitHub: [@nima1991zare](https://github.com/nima1991zare)
- LinkedIn: [nima-zare-dev](https://www.linkedin.com/in/nima-zare-dev/)
- Email: nima1991zare@gmail.com
