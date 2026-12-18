"""ARQ background worker — Kibuka children's book generator.

This module defines:
- ``startup`` / ``shutdown`` lifecycle hooks that wire all service dependencies.
- ``WorkerSettings`` consumed by the ARQ CLI (``python -m arq src.workers.arq_worker.WorkerSettings``).

The daily 06:00 UTC cron job (plus catch-up runs) calls ``generate_daily_book_job`` which is
implemented in the service layer and merely looked up from ``ctx``.
"""

from __future__ import annotations

import logging

from arq import cron
from arq.connections import RedisSettings

from ..adapters.output.ai.image_service import OpenAIImageService
from ..adapters.output.ai.llm_client import create_openai_client, create_text_client
from ..adapters.output.ai.tts_service import GoogleTTSService
from ..adapters.output.persistence.repositories.book_repository import SqlBookRepository
from ..adapters.output.storage.s3_storage_service import S3StorageService
from ..adapters.services.book_generation_service import (
    BookGenerationService,
    generate_daily_book_job,
)
from ..infrastructure.config import settings
from ..infrastructure.database import async_session_maker

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lifecycle hooks
# ---------------------------------------------------------------------------


async def startup(ctx: dict) -> None:  # type: ignore[type-arg]
    """Initialise all service dependencies and store them in the ARQ context.

    ARQ passes *ctx* (a plain dict) to every job function, so we use it as a
    lightweight DI container.  All heavy clients (OpenAI, Google TTS, S3,
    database) are created once here and reused across jobs.
    """
    logger.info("ARQ worker starting up — wiring service dependencies")

    # OpenAI: moderation, safety verdict and images — always OpenAI.
    openai_client = create_openai_client(settings)
    # Text LLM: story + translations — OpenAI or self-hosted (LLM_BASE_URL).
    text_client = create_text_client(settings)

    # Storage
    storage_service = S3StorageService(
        bucket=settings.s3_bucket,
        region=settings.s3_region,
        access_key_id=settings.s3_access_key_id,
        secret_access_key=settings.s3_secret_access_key,
        endpoint_url=settings.s3_endpoint_url,
        public_url_base=settings.s3_public_url_base,
    )

    # TTS (Google Cloud) — credentials_json may be empty; GoogleTTSService falls back to ADC
    tts_service = GoogleTTSService(
        storage_service=storage_service,
        credentials_json=settings.google_tts_credentials_json or None,
    )

    # Image generation (always OpenAI)
    image_service = OpenAIImageService(
        openai_client=openai_client,
        storage=storage_service,
        model=settings.image_model,
    )

    # Database session — kept open for the lifetime of the worker process.
    # ARQ jobs are sequential within max_jobs, so one session per worker is safe.
    db_session = async_session_maker()
    ctx["_db_session"] = db_session

    book_repository = SqlBookRepository(session=db_session)

    # Assemble the orchestrating service
    book_generation_service = BookGenerationService(
        openai_client=openai_client,
        book_repository=book_repository,
        tts_service=tts_service,
        image_service=image_service,
        price_single=settings.book_price_single_eur,
        text_client=text_client,
        story_model=settings.llm_story_model,
        safety_model=settings.safety_model,
        safety_reasoning_effort=settings.safety_reasoning_effort,
        reasoning_effort=settings.llm_reasoning_effort,
    )

    ctx["book_generation_service"] = book_generation_service
    logger.info("ARQ worker startup complete")


async def shutdown(ctx: dict) -> None:  # type: ignore[type-arg]
    """Clean up resources on worker shutdown."""
    logger.info("ARQ worker shutting down")
    db_session = ctx.get("_db_session")
    if db_session is not None:
        await db_session.close()
    logger.info("ARQ worker shutdown complete")


# ---------------------------------------------------------------------------
# WorkerSettings — consumed by the ARQ CLI
# ---------------------------------------------------------------------------


class WorkerSettings:
    """ARQ worker configuration.

    Run with::

        python -m arq src.workers.arq_worker.WorkerSettings
    """

    functions = [generate_daily_book_job]

    cron_jobs = [
        # Nach 6 Uhr nur Nachholtermine: Gibt es das Buch des Tages schon,
        # tut der Job nichts.
        cron(generate_daily_book_job, hour={6, 8, 10, 14}, minute=0),
    ]

    redis_settings = RedisSettings(host=settings.redis_host, port=settings.redis_port)

    on_startup = startup
    on_shutdown = shutdown

    #: Maximum number of jobs running concurrently on this worker.
    max_jobs = 10

    #: Seconds before a job is considered timed out.
    #: Book generation: story + ~27 translation calls + 9 images + 36 TTS calls.
    #: A CPU-only local LLM needs far longer than OpenAI — allow 30 min.
    job_timeout = 1800

    #: Interval (seconds) between worker health-check log lines.
    health_check_interval = 30
