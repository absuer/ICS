"""Cross-encoder reranker for two-stage retrieval (coarse recall + fine rerank)."""
import logging
import time
from typing import List

import httpx
from langchain_core.documents import Document

from config import (
    RERANKER_MODE,
    RERANKER_BASE_URL,
    RERANKER_API_KEY,
    RERANKER_MODEL,
    RERANKER_LOCAL_MODEL,
    RERANKER_DEVICE,
    RERANKER_USE_FP16,
    FINAL_TOP_K,
)

logger = logging.getLogger("intelligent-cs.reranker")


class RerankerManager:
    """Cross-encoder reranker for two-stage retrieval.

    Supports two modes (switch via RERANKER_MODE):
      - "remote": Call a standalone Reranker HTTP service (option A)
      - "local":  Load FlagEmbedding model in-process (option B)
    """

    def __init__(self):
        self._mode = RERANKER_MODE
        self._local_reranker = None
        self._httpx_client = None
        logger.info(
            "RerankerManager initialized: mode=%s, final_top_k=%d",
            self._mode,
            FINAL_TOP_K,
        )

    def rerank(self, query: str, documents: List[Document], top_k: int = None) -> List[Document]:
        """Rerank candidate documents by cross-encoder relevance to the query.

        Args:
            query: User's original question.
            documents: Candidate documents from coarse recall (typically RETRIEVAL_TOP_K).
            top_k: Number of documents to keep after reranking.
                   If None, falls back to config.FINAL_TOP_K.

        Returns:
            Reranked documents, length = min(len(documents), top_k or FINAL_TOP_K),
            sorted by relevance score descending.
        """
        if not documents:
            return []

        if self._mode == "remote":
            return self._rerank_remote(query, documents, top_k)
        else:
            return self._rerank_local(query, documents, top_k)

    # ------------------------------------------------------------------
    # Remote mode (option A): HTTP POST to standalone Reranker service
    # ------------------------------------------------------------------

    def _get_httpx_client(self) -> httpx.Client:
        """Lazy-create the httpx client for remote mode."""
        if self._httpx_client is None:
            self._httpx_client = httpx.Client(
                base_url=RERANKER_BASE_URL,
                timeout=httpx.Timeout(30.0),
                headers={
                    "Authorization": f"Bearer {RERANKER_API_KEY}",
                    "Content-Type": "application/json",
                },
            )
        return self._httpx_client

    def _rerank_remote(
        self, query: str, documents: List[Document], top_k: int = None
    ) -> List[Document]:
        """Call remote Reranker HTTP service for reranking."""
        if top_k is None:
            top_k = FINAL_TOP_K
        t0 = time.time()
        doc_texts = [doc.page_content for doc in documents]
        payload = {
            "model": RERANKER_MODEL,
            "query": query,
            "documents": doc_texts,
        }

        try:
            client = self._get_httpx_client()
            resp = client.post("rerank", json=payload)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning(
                "[reranker] Remote rerank failed (%s), falling back to top-%d raw results",
                e,
                top_k,
            )
            return documents[:top_k]

        results = data.get("results", [])
        logger.info(
            "[reranker] Remote rerank: %d docs -> %d results in %.2fs",
            len(documents),
            len(results),
            time.time() - t0,
        )

        # Build reranked list from results (already sorted by relevance_score desc)
        reranked = []
        for r in results[:top_k]:
            idx = r["index"]
            if 0 <= idx < len(documents):
                reranked.append(documents[idx])
        return reranked

    # ------------------------------------------------------------------
    # Local mode (option B): In-process FlagEmbedding model
    # ------------------------------------------------------------------

    def _get_local_reranker(self):
        """Lazy-load the FlagReranker model (first call may take ~5-10s)."""
        if self._local_reranker is None:
            logger.info(
                "[reranker] Loading local model: %s (device=%s, use_fp16=%s)...",
                RERANKER_LOCAL_MODEL,
                RERANKER_DEVICE,
                RERANKER_USE_FP16,
            )
            from FlagEmbedding import FlagReranker

            self._local_reranker = FlagReranker(
                RERANKER_LOCAL_MODEL,
                use_fp16=RERANKER_USE_FP16,
                device=RERANKER_DEVICE,
            )
            logger.info("[reranker] Local model loaded successfully")
        return self._local_reranker

    def _rerank_local(
        self, query: str, documents: List[Document], top_k: int = None
    ) -> List[Document]:
        """Use local FlagReranker model to compute relevance scores."""
        if top_k is None:
            top_k = FINAL_TOP_K
        t0 = time.time()
        reranker = self._get_local_reranker()

        # Build (query, doc) pairs for batch scoring
        pairs = [[query, doc.page_content] for doc in documents]
        scores = reranker.compute_score(pairs)

        # Handle single-score case (compute_score returns a scalar for 1 pair)
        if not isinstance(scores, list):
            scores = [scores]

        # Sort by score descending and take top_k
        indexed = list(enumerate(scores))
        indexed.sort(key=lambda x: x[1], reverse=True)

        reranked = []
        for idx, score in indexed[:top_k]:
            reranked.append(documents[idx])

        logger.info(
            "[reranker] Local rerank: %d docs -> %d results in %.2fs (top score: %.4f)",
            len(documents),
            len(reranked),
            time.time() - t0,
            scores[indexed[0][0]] if indexed else 0.0,
        )
        return reranked

    def close(self) -> None:
        """Release resources (httpx client, local model)."""
        if self._httpx_client is not None:
            self._httpx_client.close()
            self._httpx_client = None
        self._local_reranker = None
