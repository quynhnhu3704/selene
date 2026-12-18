import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class RerankerClient:
    """Cross-encoder semantic reranker (Jina Reranker v2 multilingual) over product descriptions."""

    def __init__(self, model: str | None = None) -> None:
        self.model = model or settings.reranker_model

    def is_configured(self) -> bool:
        return bool(settings.reranker_enabled and settings.jina_api_key.strip())

    async def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[tuple[int, float]] | None:
        """Return [(doc_index, relevance_score), ...] sorted descending, or None on skip/error."""
        clean_query = " ".join((query or "").split()).strip()
        if not self.is_configured() or not clean_query or not documents:
            return None

        url = "https://api.jina.ai/v1/rerank"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings.jina_api_key}",
        }
        payload = {
            "model": self.model,
            "query": clean_query,
            "documents": [doc[:1200] for doc in documents],
            "top_n": min(top_n or len(documents), len(documents)),
            "return_documents": False,
        }
        try:
            async with httpx.AsyncClient(timeout=settings.reranker_timeout) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            logger.warning("RerankerClient skipped: %r", exc)
            return None

        results = data.get("results")
        if not isinstance(results, list):
            return None

        ranked: list[tuple[int, float]] = []
        for entry in results:
            if not isinstance(entry, dict):
                continue
            idx = entry.get("index")
            score = entry.get("relevance_score")
            if isinstance(idx, int) and 0 <= idx < len(documents):
                try:
                    ranked.append((idx, float(score)))
                except (TypeError, ValueError):
                    continue
        ranked.sort(key=lambda item: item[1], reverse=True)
        return ranked or None
