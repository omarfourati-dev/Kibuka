from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from .....core.domain.value_objects.language import Language
from .....core.ports.output.i_book_report_repository import IBookReportRepository
from .....core.ports.output.i_book_repository import IBookRepository
from .....infrastructure.config import settings
from ..dependencies import get_current_user, require_admin
from .books import get_book_report_repository, get_book_repository

logger = logging.getLogger(__name__)

# Every admin endpoint requires an authenticated, active admin account —
# this router exposes user data, feature flags and a local code runner.
router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("/stats")
async def get_stats() -> Any:
    """Admin dashboard statistics."""
    return {"total_users": 0, "total_spaces": 0, "ai_usage_today_usd": 0.0}


@router.get("/users")
async def list_users(page: int = 1, page_size: int = 20) -> Any:
    return {"items": [], "total": 0}


@router.get("/books")
async def list_books(
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    reports: Annotated[IBookReportRepository, Depends(get_book_report_repository)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Any:
    """Veröffentlichte Bücher mit offenen Meldungen, neuestes zuerst."""
    books, total = await repo.list_books(page=page, page_size=page_size)
    open_reports = await reports.list_open([b.id for b in books])
    return {
        "items": [
            {
                "id": b.id,
                "title": b.get_title(Language.DE) or b.id,
                "published_at": b.published_at.isoformat(),
                "is_daily_book": b.is_daily_book,
                "reports": [
                    {
                        "id": r.id,
                        "reason": r.reason.value,
                        "message": r.message,
                        "created_at": r.created_at.isoformat(),
                    }
                    for r in open_reports
                    if r.book_id == b.id
                ],
            }
            for b in books
        ],
        "total": total,
    }


@router.get("/books/drafts")
async def list_drafts(
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
) -> Any:
    """KI-Entwürfe zum Lesen: alle Seiten in allen Sprachen, ältester zuerst."""
    return {
        "items": [
            {
                "id": b.id,
                "created_at": b.created_at.isoformat(),
                "cover_image_url": b.cover_image_url,
                "titles": {t.language.value: t.title for t in b.translations},
                "pages": [
                    {
                        "page_number": p.page_number,
                        "illustration_url": p.illustration_url,
                        "texts": {c.language.value: c.text for c in p.contents},
                        "audio": {c.language.value: c.audio_url for c in p.contents if c.audio_url},
                    }
                    for p in b.pages
                ],
            }
            for b in await repo.list_drafts()
        ]
    }


@router.post("/books/{book_id}/approve", status_code=status.HTTP_204_NO_CONTENT)
async def approve_book(
    book_id: str,
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    admin_id: Annotated[str, Depends(get_current_user)],
) -> None:
    """Entwurf gelesen und für gut befunden: jetzt als Buch des Tages veröffentlichen."""
    if not await repo.approve(book_id):
        raise HTTPException(status_code=404, detail="Book not found")
    logger.warning("Book %s approved by admin %s", book_id, admin_id)


@router.delete("/books/{book_id}", status_code=status.HTTP_204_NO_CONTENT)
async def withdraw_book(
    book_id: str,
    repo: Annotated[IBookRepository, Depends(get_book_repository)],
    admin_id: Annotated[str, Depends(get_current_user)],
) -> None:
    """Buch zurückziehen (für alle unsichtbar, auch für Käufer) oder Entwurf verwerfen."""
    if not await repo.withdraw(book_id):
        raise HTTPException(status_code=404, detail="Book not found")
    logger.warning("Book %s withdrawn by admin %s", book_id, admin_id)


@router.post("/books/{book_id}/reports/dismiss", status_code=status.HTTP_204_NO_CONTENT)
async def dismiss_reports(
    book_id: str,
    reports: Annotated[IBookReportRepository, Depends(get_book_report_repository)],
) -> None:
    """Meldungen geprüft, Buch bleibt online."""
    await reports.dismiss(book_id)


@router.post("/mobile/build")
async def trigger_mobile_build(profile: str = "preview") -> Any:
    """Trigger EAS mobile build via GitHub Actions API."""
    return {"status": "triggered", "profile": profile}


@router.get("/mobile/builds")
async def list_mobile_builds() -> Any:
    return []


@router.post("/ai-code/run")
async def run_ai_code(instruction: str) -> Any:
    """Stream Claude Code CLI output as SSE.

    Executes a local process from user input — only ever available in
    development, and only behind the ENABLE_AI_CODE_EDITOR flag.
    """
    if not settings.enable_ai_code_editor or settings.environment != "development":
        raise HTTPException(status_code=404, detail="Feature not available")

    import asyncio
    from collections.abc import AsyncGenerator as AG

    async def generate() -> AG[str, None]:
        instruction_safe = instruction.replace('"', '\\"')[:2000]
        proc = await asyncio.create_subprocess_exec(
            "claude",
            "--print",
            f"@backend-dev @frontend-dev {instruction_safe}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        if proc.stdout is not None:
            async for line in proc.stdout:
                decoded = line.decode("utf-8", errors="ignore").rstrip()
                yield f"data: {decoded}\n\n"
        await proc.wait()
        yield "data: [DONE]\n\n"

    from fastapi.responses import StreamingResponse

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/feature-flags")
async def get_feature_flags() -> Any:
    return {
        "ENABLE_AI": True,
        "ENABLE_RAG": True,
        "ENABLE_AGENTS": True,
        "ENABLE_BILLING": False,
        "ENABLE_MULTI_TENANT": True,
        "ENABLE_WEBSOCKETS": True,
        "ENABLE_AI_CODE_EDITOR": True,
    }


@router.patch("/feature-flags")
async def update_feature_flags(flags: dict[str, Any]) -> Any:
    return flags
