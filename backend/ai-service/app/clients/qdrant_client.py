import logging
import uuid
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from app.core.config import settings

logger = logging.getLogger(__name__)


class QdrantStoreClient:
    """Wrapper around QdrantClient supporting both remote server and local disk storage."""

    def __init__(self) -> None:
        if settings.qdrant_url:
            self._client = QdrantClient(
                url=settings.qdrant_url,
                api_key=settings.qdrant_api_key or None,
            )
            self.mode = "remote"
        else:
            self._client = QdrantClient(path=settings.qdrant_path)
            self.mode = "local"
        self.collection_name = settings.qdrant_collection

    def ensure_collection(self, vector_size: int | None = None) -> None:
        size = vector_size or settings.embedding_dim
        collections = self._client.get_collections().collections
        existing_names = {c.name for c in collections}

        if self.collection_name not in existing_names:
            self._client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(size=size, distance=Distance.COSINE),
            )
            logger.info("Created Qdrant collection '%s' (dim=%s)", self.collection_name, size)

    def upsert_points(self, points: list[PointStruct]) -> None:
        if not points:
            return
        self._client.upsert(collection_name=self.collection_name, points=points)

    def search(
        self,
        query_vector: list[float],
        limit: int = 5,
        score_threshold: float | None = None,
    ) -> list[dict[str, Any]]:
        collections = {c.name for c in self._client.get_collections().collections}
        if self.collection_name not in collections:
            return []

        response = self._client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            limit=limit,
            score_threshold=score_threshold,
            with_payload=True,
        )

        return [
            {
                "id": str(point.id),
                "score": float(point.score),
                "payload": dict(point.payload or {}),
            }
            for point in response.points
        ]

    def get_by_product_id(
        self,
        product_id: str,
        *,
        with_vector: bool = True,
    ) -> dict[str, Any] | None:
        """Fetch a single product point from Qdrant by product_id (UUID5 fast path + payload filter fallback)."""
        pid = str(product_id or "").strip()
        if not pid:
            return None
        collections = {c.name for c in self._client.get_collections().collections}
        if self.collection_name not in collections:
            return None

        def _extract_vector(raw_vec: Any) -> list[float] | None:
            if isinstance(raw_vec, list) and raw_vec and isinstance(raw_vec[0], (int, float)):
                return [float(x) for x in raw_vec]
            if isinstance(raw_vec, dict):
                for val in raw_vec.values():
                    if isinstance(val, list) and val and isinstance(val[0], (int, float)):
                        return [float(x) for x in val]
            return None

        point = None
        try:
            deterministic_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"selene:product:{pid}"))
            points = self._client.retrieve(
                collection_name=self.collection_name,
                ids=[deterministic_id],
                with_payload=True,
                with_vectors=with_vector,
            )
            if points:
                point = points[0]
        except Exception as exc:
            logger.debug("Qdrant retrieve by UUID5 failed for %s: %s", pid, exc)

        if point is None:
            try:
                scrolled, _ = self._client.scroll(
                    collection_name=self.collection_name,
                    scroll_filter=Filter(
                        must=[FieldCondition(key="product_id", match=MatchValue(value=pid))]
                    ),
                    limit=1,
                    with_payload=True,
                    with_vectors=with_vector,
                )
                if scrolled:
                    point = scrolled[0]
            except Exception as exc:
                logger.debug("Qdrant scroll by product_id failed for %s: %s", pid, exc)

        if point is None:
            return None

        return {
            "id": str(point.id),
            "payload": dict(point.payload or {}),
            "vector": _extract_vector(getattr(point, "vector", None)) if with_vector else None,
        }

    def count(self) -> int:
        collections = {c.name for c in self._client.get_collections().collections}
        if self.collection_name not in collections:
            return 0
        return int(self._client.count(collection_name=self.collection_name).count)

    def health_check(self) -> bool:
        try:
            self._client.get_collections()
            return True
        except Exception as exc:
            logger.warning("Qdrant health check failed: %s", exc)
            return False
