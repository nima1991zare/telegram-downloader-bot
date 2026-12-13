"""Async data-access repositories encapsulating all SQL."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.database.models import (
    CachedMedia,
    DownloadLog,
    MediaType,
    Subscription,
    Tier,
    User,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: int) -> User | None:
        return await self.session.get(User, user_id)

    async def get_or_create(
        self,
        user_id: int,
        *,
        username: str | None = None,
        first_name: str | None = None,
        language_code: str | None = None,
    ) -> tuple[User, bool]:
        user = await self.session.get(User, user_id)
        if user is not None:
            # keep profile fresh
            user.username = username
            user.first_name = first_name
            user.language_code = language_code
            return user, False

        user = User(
            id=user_id,
            username=username,
            first_name=first_name,
            language_code=language_code,
            daily_reset_at=_utcnow(),
        )
        self.session.add(user)
        await self.session.flush()
        return user, True

    async def effective_tier(self, user: User) -> Tier:
        """Premium only while an active, unexpired subscription exists."""
        if user.tier != Tier.PREMIUM:
            return Tier.FREE
        stmt = (
            select(Subscription)
            .where(
                Subscription.user_id == user.id,
                Subscription.is_active.is_(True),
                Subscription.expires_at > _utcnow(),
            )
            .limit(1)
        )
        active = (await self.session.execute(stmt)).scalar_one_or_none()
        if active is None:
            # expired — downgrade lazily
            user.tier = Tier.FREE
            return Tier.FREE
        return Tier.PREMIUM

    async def check_and_reset_quota(self, user: User) -> None:
        """Roll the daily counter over if 24h elapsed."""
        now = _utcnow()
        reset_at = user.daily_reset_at
        if reset_at.tzinfo is None:
            reset_at = reset_at.replace(tzinfo=timezone.utc)
        if now - reset_at >= timedelta(days=1):
            user.daily_count = 0
            user.daily_reset_at = now

    async def can_download(self, user: User) -> tuple[bool, int]:
        """Return (allowed, remaining). Premium => unlimited."""
        tier = await self.effective_tier(user)
        if tier == Tier.PREMIUM:
            return True, -1
        await self.check_and_reset_quota(user)
        remaining = max(0, settings.free_daily_limit - user.daily_count)
        return remaining > 0, remaining

    async def increment_usage(self, user: User) -> None:
        user.daily_count += 1
        user.total_downloads += 1

    async def set_banned(self, user_id: int, banned: bool) -> bool:
        res = await self.session.execute(
            update(User).where(User.id == user_id).values(is_banned=banned)
        )
        return res.rowcount > 0

    async def grant_premium(self, user_id: int, days: int, provider: str = "admin") -> bool:
        user = await self.session.get(User, user_id)
        if user is None:
            return False
        now = _utcnow()
        base = now
        # extend from current expiry if still active
        stmt = (
            select(Subscription)
            .where(
                Subscription.user_id == user_id,
                Subscription.is_active.is_(True),
                Subscription.expires_at > now,
            )
            .order_by(Subscription.expires_at.desc())
            .limit(1)
        )
        active = (await self.session.execute(stmt)).scalar_one_or_none()
        if active is not None:
            base = active.expires_at
            if base.tzinfo is None:
                base = base.replace(tzinfo=timezone.utc)

        sub = Subscription(
            user_id=user_id,
            tier=Tier.PREMIUM,
            provider=provider,
            started_at=now,
            expires_at=base + timedelta(days=days),
            is_active=True,
        )
        user.tier = Tier.PREMIUM
        self.session.add(sub)
        return True

    async def revoke_premium(self, user_id: int) -> bool:
        user = await self.session.get(User, user_id)
        if user is None:
            return False
        user.tier = Tier.FREE
        await self.session.execute(
            update(Subscription)
            .where(Subscription.user_id == user_id, Subscription.is_active.is_(True))
            .values(is_active=False)
        )
        return True

    async def all_active_ids(self) -> list[int]:
        stmt = select(User.id).where(User.is_banned.is_(False))
        return list((await self.session.execute(stmt)).scalars().all())


class SubscriptionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def external_id_exists(self, external_id: str) -> bool:
        stmt = select(Subscription.id).where(
            Subscription.external_id == external_id
        ).limit(1)
        return (await self.session.execute(stmt)).scalar_one_or_none() is not None

    async def record_payment(
        self,
        user_id: int,
        *,
        provider: str,
        amount: float,
        currency: str,
        days: int,
        external_id: str | None = None,
        payload: str | None = None,
    ) -> Subscription:
        now = _utcnow()
        base = now
        stmt = (
            select(Subscription)
            .where(
                Subscription.user_id == user_id,
                Subscription.is_active.is_(True),
                Subscription.expires_at > now,
            )
            .order_by(Subscription.expires_at.desc())
            .limit(1)
        )
        active = (await self.session.execute(stmt)).scalar_one_or_none()
        if active is not None:
            base = active.expires_at
            if base.tzinfo is None:
                base = base.replace(tzinfo=timezone.utc)

        sub = Subscription(
            user_id=user_id,
            tier=Tier.PREMIUM,
            provider=provider,
            amount=amount,
            currency=currency,
            external_id=external_id,
            payment_payload=payload,
            started_at=now,
            expires_at=base + timedelta(days=days),
            is_active=True,
        )
        self.session.add(sub)
        user = await self.session.get(User, user_id)
        if user is not None:
            user.tier = Tier.PREMIUM
        await self.session.flush()
        return sub


class DownloadRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def log(
        self,
        user_id: int,
        *,
        platform: str,
        url: str,
        media_type: MediaType,
        file_size: int = 0,
        from_cache: bool = False,
        success: bool = True,
    ) -> None:
        self.session.add(
            DownloadLog(
                user_id=user_id,
                platform=platform,
                url=url,
                media_type=media_type,
                file_size=file_size,
                from_cache=from_cache,
                success=success,
            )
        )


class CacheRepository:
    """Durable cache of Telegram file_ids keyed by (url_hash, media_type, quality)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find(
        self, url_hash: str, media_type: MediaType, quality: str
    ) -> CachedMedia | None:
        stmt = select(CachedMedia).where(
            CachedMedia.url_hash == url_hash,
            CachedMedia.media_type == media_type,
            CachedMedia.quality == quality,
        )
        hit = (await self.session.execute(stmt)).scalar_one_or_none()
        if hit is not None:
            hit.hit_count += 1
        return hit

    async def store(
        self,
        *,
        url_hash: str,
        source_url: str,
        platform: str,
        media_type: MediaType,
        quality: str,
        file_id: str,
        title: str | None,
        file_size: int,
    ) -> CachedMedia:
        existing = await self.find(url_hash, media_type, quality)
        if existing is not None:
            existing.file_id = file_id
            return existing
        media = CachedMedia(
            url_hash=url_hash,
            source_url=source_url,
            platform=platform,
            media_type=media_type,
            quality=quality,
            file_id=file_id,
            title=title,
            file_size=file_size,
        )
        self.session.add(media)
        await self.session.flush()
        return media


class StatsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def overview(self) -> dict[str, int]:
        now = _utcnow()
        day_ago = now - timedelta(days=1)

        total_users = (
            await self.session.execute(select(func.count(User.id)))
        ).scalar_one()

        premium_users = (
            await self.session.execute(
                select(func.count(User.id)).where(User.tier == Tier.PREMIUM)
            )
        ).scalar_one()

        dau = (
            await self.session.execute(
                select(func.count(func.distinct(DownloadLog.user_id))).where(
                    DownloadLog.created_at >= day_ago
                )
            )
        ).scalar_one()

        total_downloads = (
            await self.session.execute(select(func.count(DownloadLog.id)))
        ).scalar_one()

        cache_hits = (
            await self.session.execute(
                select(func.count(DownloadLog.id)).where(
                    DownloadLog.from_cache.is_(True)
                )
            )
        ).scalar_one()

        bandwidth_saved = (
            await self.session.execute(
                select(func.coalesce(func.sum(DownloadLog.file_size), 0)).where(
                    DownloadLog.from_cache.is_(True)
                )
            )
        ).scalar_one()

        return {
            "total_users": int(total_users),
            "premium_users": int(premium_users),
            "dau": int(dau),
            "total_downloads": int(total_downloads),
            "cache_hits": int(cache_hits),
            "bandwidth_saved": int(bandwidth_saved),
        }
