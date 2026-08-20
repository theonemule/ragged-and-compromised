"""Optional local reranking using FlashRank cross-encoder models."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List


DEFAULT_LOCAL_RERANKER_MODEL = "ms-marco-MiniLM-L-12-v2"
DEFAULT_LOCAL_RERANKER_CACHE_DIR = "./models/flashrank"
DEFAULT_LOCAL_RERANKER_MAX_LENGTH = 512
SUPPORTED_LOCAL_RERANKER_MODELS = [
    "ms-marco-MiniLM-L-12-v2",
    "ms-marco-TinyBERT-L-2-v2",
    "ms-marco-MultiBERT-L-12",
    "rank-T5-flan",
    "ce-esci-MiniLM-L12-v2",
]


class LocalReranker:
    """Small CPU-only reranker backed by FlashRank ONNX models.

    Vector similarity is fast but can be fooled by dense keyword repetition.
    This reranker rescans the first retrieval set with a local cross-encoder and
    keeps Azure calls focused on embedding/classification/generation.
    """

    def __init__(
        self,
        model_name: str = DEFAULT_LOCAL_RERANKER_MODEL,
        cache_dir: str = DEFAULT_LOCAL_RERANKER_CACHE_DIR,
        max_length: int = DEFAULT_LOCAL_RERANKER_MAX_LENGTH,
    ) -> None:
        """Store model settings and delay loading until the first rerank call."""
        self.model_name = model_name.strip() or DEFAULT_LOCAL_RERANKER_MODEL
        self.cache_dir = cache_dir.strip() or DEFAULT_LOCAL_RERANKER_CACHE_DIR
        self.max_length = max(128, int(max_length or DEFAULT_LOCAL_RERANKER_MAX_LENGTH))
        self._ranker = None

    @property
    def model_path(self) -> Path:
        """Local directory where FlashRank expects this model to be cached."""
        return Path(self.cache_dir) / self.model_name

    @property
    def is_cached(self) -> bool:
        """Whether the selected model already exists on disk."""
        return self.model_path.exists()

    def warm_up(self) -> None:
        """Force model initialization so first query latency is paid up front."""
        self._get_ranker()

    def rerank(self, query: str, docs: List[Dict[str, Any]], top_n: int) -> List[Dict[str, Any]]:
        """Return the best matching documents according to the local reranker.

        The returned documents are shallow copies of the originals with
        `rerank_score` and `reranker` metadata added for display/debugging.
        """
        if not docs:
            return docs

        from flashrank import RerankRequest

        ranker = self._get_ranker()
        passages = [
            {
                "id": str(idx),
                "text": doc.get("text", ""),
            }
            for idx, doc in enumerate(docs)
        ]
        ranked = ranker.rerank(RerankRequest(query=query, passages=passages))

        reranked_docs: List[Dict[str, Any]] = []
        for row in ranked[: min(top_n, len(ranked))]:
            source_idx = int(row["id"])
            doc = docs[source_idx].copy()
            doc["rerank_score"] = round(float(row.get("score", 0.0)), 4)
            doc["reranker"] = f"local:{self.model_name}"
            reranked_docs.append(doc)

        return reranked_docs or docs[:top_n]

    def _get_ranker(self):
        """Lazily create and cache the FlashRank Ranker instance."""
        if self._ranker is not None:
            return self._ranker

        try:
            from flashrank import Ranker
        except ImportError as exc:
            raise RuntimeError("Install the local reranker dependency with `pip install flashrank`.") from exc

        Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
        self._ranker = Ranker(
            model_name=self.model_name,
            cache_dir=self.cache_dir,
            max_length=self.max_length,
            log_level="WARNING",
        )
        return self._ranker
