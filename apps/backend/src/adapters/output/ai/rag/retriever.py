"""RAG Step 2: Query → embedding → cosine similarity search → top-K chunks."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...persistence.models import DocumentChunkModel, DocumentModel
from ..llm_client import embed_with, get_text_client


async def retrieve(
    query: str,
    space_id: str,
    db: AsyncSession,
    top_k: int = 5,
) -> list[str]:
    query_embedding = (await embed_with(get_text_client(), [query]))[0]

    result = await db.execute(
        select(DocumentChunkModel.content)
        .join(DocumentModel, DocumentChunkModel.document_id == DocumentModel.id)
        .where(
            DocumentModel.space_id == space_id,
            DocumentModel.deleted_at.is_(None),
        )
        .order_by(DocumentChunkModel.embedding.cosine_distance(query_embedding))
        .limit(top_k)
    )
    return [row[0] for row in result.fetchall()]
