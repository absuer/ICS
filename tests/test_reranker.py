"""Tests for RerankerManager (remote mode via mock)."""
import os
import pytest
from unittest.mock import patch, MagicMock
from langchain_core.documents import Document

# Force remote mode for tests (no real HTTP calls)
os.environ.setdefault("RERANKER_MODE", "remote")
os.environ.setdefault("RETRIEVAL_TOP_K", "20")
os.environ.setdefault("FINAL_TOP_K", "4")

from modules.reranker import RerankerManager


def _make_docs(texts):
    """Helper: create Documents from a list of strings."""
    return [
        Document(
            page_content=t,
            metadata={"source": f"test_{i}.txt", "chunk_index": i},
        )
        for i, t in enumerate(texts)
    ]


def _mock_rerank_response(*scores_and_indices):
    """Build a mock HTTP response for /rerank."""
    results = [
        {"index": idx, "relevance_score": score}
        for idx, score in scores_and_indices
    ]
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"results": results}
    mock_resp.raise_for_status.return_value = None
    return mock_resp


class TestRerankerManager:
    def test_reranker_manager_creation(self):
        m = RerankerManager()
        assert m._mode == "remote"
        assert m._local_reranker is None

    @patch("modules.reranker.RerankerManager._get_httpx_client")
    def test_rerank_orders_by_relevance(self, mock_client):
        """Given query + 3 docs with known relevance, verify correct order."""
        query = "Python programming"
        docs = _make_docs([
            "Java is a statically typed language.",
            "Python is an interpreted language widely used for data science.",
            "C is a low-level systems language.",
        ])
        # Doc 1 (Python) score 0.92, Doc 0 (Java) score 0.45, Doc 2 (C) score 0.12
        mock_client.return_value.post.return_value = _mock_rerank_response(
            (1, 0.92), (0, 0.45), (2, 0.12)
        )

        m = RerankerManager()
        result = m.rerank(query, docs)

        assert len(result) == 3  # all 3 fit within FINAL_TOP_K=4
        assert "Python" in result[0].page_content  # highest score
        assert "Java" in result[1].page_content     # second
        assert "C" in result[2].page_content        # third

    @patch("modules.reranker.RerankerManager._get_httpx_client")
    def test_rerank_empty_docs(self, mock_client):
        """Empty input returns empty list."""
        m = RerankerManager()
        result = m.rerank("query", [])
        assert result == []
        # HTTP client should never be called for empty docs
        mock_client.assert_not_called()

    @patch("modules.reranker.RerankerManager._get_httpx_client")
    def test_rerank_fewer_than_final_k(self, mock_client):
        """Input 2 docs, FINAL_TOP_K=4 -> returns all 2 (no crash)."""
        docs = _make_docs(["Doc A content", "Doc B content"])
        mock_client.return_value.post.return_value = _mock_rerank_response(
            (1, 0.8), (0, 0.3)
        )

        m = RerankerManager()
        result = m.rerank("query", docs)
        assert len(result) == 2

    @patch("modules.reranker.RerankerManager._get_httpx_client")
    def test_rerank_preserves_metadata(self, mock_client):
        """Reranked docs retain original metadata."""
        docs = _make_docs(["Doc 1", "Doc 2", "Doc 3"])
        mock_client.return_value.post.return_value = _mock_rerank_response(
            (2, 0.9), (0, 0.7), (1, 0.5)
        )

        m = RerankerManager()
        result = m.rerank("query", docs)
        for doc in result:
            assert "source" in doc.metadata
            assert "chunk_index" in doc.metadata

    @patch("modules.reranker.RerankerManager._get_httpx_client")
    def test_rerank_remote_fallback_on_error(self, mock_client):
        """Network error -> fallback to first FINAL_TOP_K docs."""
        docs = _make_docs(["Doc 1", "Doc 2", "Doc 3", "Doc 4", "Doc 5"])
        mock_client.return_value.post.side_effect = ConnectionError("timeout")

        m = RerankerManager()
        result = m.rerank("query", docs)
        # Fallback: returns first 4 (FINAL_TOP_K)
        assert len(result) == 4
        assert result[0].page_content == "Doc 1"
        assert result[1].page_content == "Doc 2"

    @patch("modules.reranker.RerankerManager._get_httpx_client")
    def test_rerank_truncates_to_final_k(self, mock_client):
        """10 docs in, FINAL_TOP_K=4 -> returns exactly 4."""
        docs = _make_docs([f"Doc {i}" for i in range(10)])
        results = [(i, 1.0 - i * 0.1) for i in range(10)]
        mock_client.return_value.post.return_value = _mock_rerank_response(*results)

        m = RerankerManager()
        result = m.rerank("query", docs)
        assert len(result) == 4

    def test_rerank_remote_uses_correct_url(self):
        """Verify remote URL construction is correct."""
        from config import RERANKER_BASE_URL
        assert RERANKER_BASE_URL == "http://192.168.5.112:1237/v1"
        # The POST goes to {RERANKER_BASE_URL}/rerank
        assert RERANKER_BASE_URL.endswith("/v1")


class TestRerankerClose:
    def test_close_cleans_up(self):
        m = RerankerManager()
        # Should not raise
        m.close()
        assert m._httpx_client is None
        assert m._local_reranker is None
