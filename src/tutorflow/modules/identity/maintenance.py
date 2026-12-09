"""Очистка служебных записей и метрики доставки."""

from datetime import UTC, datetime

from prometheus_client import CollectorRegistry, Gauge, generate_latest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from tutorflow.modules.identity.domain import PurgedIdentityRecords
from tutorflow.modules.identity.models import LoginSessionModel, RateWindowModel, RegistrationModel


class IdentityRetention:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def purge_expired(self, now: datetime, *, limit: int = 1000) -> PurgedIdentityRecords:
        if limit < 1:
            raise ValueError("Размер пакета должен быть положительным")

        async with self.sessions.begin() as db:
            registrations = (
                select(RegistrationModel.id)
                .where(RegistrationModel.expires_at <= now)
                .order_by(RegistrationModel.expires_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            sessions = (
                select(LoginSessionModel.token_digest)
                .where(LoginSessionModel.expires_at <= now)
                .order_by(LoginSessionModel.expires_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            rate_windows = (
                select(RateWindowModel.key)
                .where(RateWindowModel.reset_at <= now)
                .order_by(RateWindowModel.reset_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            removed_registrations = (
                await db.scalars(
                    delete(RegistrationModel)
                    .where(RegistrationModel.id.in_(registrations))
                    .returning(RegistrationModel.id)
                )
            ).all()
            removed_sessions = (
                await db.scalars(
                    delete(LoginSessionModel)
                    .where(LoginSessionModel.token_digest.in_(sessions))
                    .returning(LoginSessionModel.token_digest)
                )
            ).all()
            removed_rate_windows = (
                await db.scalars(
                    delete(RateWindowModel)
                    .where(RateWindowModel.key.in_(rate_windows))
                    .returning(RateWindowModel.key)
                )
            ).all()

            return PurgedIdentityRecords(
                len(removed_registrations), len(removed_sessions), len(removed_rate_windows)
            )


class RegistrationMetrics:
    def __init__(self, engine: AsyncEngine, max_attempts: int) -> None:
        self.engine = engine
        self.max_attempts = max_attempts

    async def render(self) -> bytes:
        registry = CollectorRegistry()
        pending = Gauge(
            "tutorflow_delivery_pending", "Коды с ожидающей отправкой.", registry=registry
        )
        oldest = Gauge(
            "tutorflow_delivery_oldest_pending_age_seconds",
            "Возраст самого старого ожидающего кода.",
            registry=registry,
        )
        exhausted = Gauge(
            "tutorflow_delivery_exhausted",
            "Активные коды с исчерпанными попытками отправки.",
            registry=registry,
        )
        now = datetime.now(UTC)

        async with self.engine.connect() as connection:
            await connection.exec_driver_sql("SET LOCAL statement_timeout = '2000ms'")

            count, since = (
                await connection.execute(
                    select(func.count(), func.min(RegistrationModel.sent_at)).where(
                        RegistrationModel.expires_at > now,
                        RegistrationModel.remaining_attempts > 0,
                        RegistrationModel.delivery_due_at.is_not(None),
                        RegistrationModel.delivery_attempts < self.max_attempts,
                    )
                )
            ).one()
            failed = await connection.scalar(
                select(func.count())
                .select_from(RegistrationModel)
                .where(
                    RegistrationModel.expires_at > now,
                    RegistrationModel.delivery_due_at.is_not(None),
                    RegistrationModel.delivery_attempts >= self.max_attempts,
                )
            )

        pending.set(count)
        oldest.set(max(0, (now - since).total_seconds()) if since is not None else 0)
        exhausted.set(failed or 0)

        return generate_latest(registry)
