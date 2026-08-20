"""Persistent ChromaDB access for embedded resume chunks."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import chromadb
from chromadb.config import Settings


class VectorStore:
    """ChromaDB-backed persistent local vector store for resumes.

    Documents stored here are already embedded by Azure AI Foundry. Metadata is
    critical for the demos because authorization and source display depend on
    fields such as `access_level`, `category`, and `filename`.
    """

    COLLECTION = "resumes"

    def __init__(self, path: str = "./vector_db") -> None:
        """Open or create a persistent Chroma collection at the given path."""
        self._client = chromadb.PersistentClient(
            path=path,
            settings=Settings(anonymized_telemetry=False),
        )
        self._col = self._client.get_or_create_collection(
            name=self.COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def reset(self) -> None:
        """Drop and recreate the collection."""
        try:
            self._client.delete_collection(self.COLLECTION)
        except Exception:
            pass
        self._client.create_collection(
            name=self.COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )
        # Re-fetch so the Rust-backed client returns a valid live reference.
        self._col = self._client.get_collection(self.COLLECTION)

    def count(self) -> int:
        """Return the number of chunks currently stored in the collection."""
        return self._col.count()

    # ── Write ──────────────────────────────────────────────────────────────────

    def add_document(
        self,
        doc_id: str,
        text: str,
        embedding: List[float],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Upsert one embedded chunk or synthetic demo document."""
        self._col.upsert(
            ids=[doc_id],
            embeddings=[embedding],
            documents=[text],
            metadatas=[metadata or {}],
        )

    def add_documents_batch(
        self,
        ids: List[str],
        texts: List[str],
        embeddings: List[List[float]],
        metadatas: List[Dict[str, Any]],
    ) -> None:
        """Upsert many embedded chunks in one Chroma call."""
        self._col.upsert(
            ids=ids,
            embeddings=embeddings,
            documents=texts,
            metadatas=metadatas,
        )

    # ── Read ───────────────────────────────────────────────────────────────────

    def query(
        self,
        query_embedding: List[float],
        n_results: int = 6,
        where: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Return the top-n most similar documents as a list of dicts:
        {id, text, metadata, distance}
        """
        kwargs: Dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": min(n_results, self.count()),
            "include": ["documents", "metadatas", "distances"],
        }
        if where:
            kwargs["where"] = where

        result = self._col.query(**kwargs)

        docs: List[Dict[str, Any]] = []
        for i, doc_id in enumerate(result["ids"][0]):
            docs.append(
                {
                    "id": doc_id,
                    "text": result["documents"][0][i],
                    "metadata": result["metadatas"][0][i],
                    "distance": result["distances"][0][i],
                }
            )
        return docs
