"""Tests for streaming (流式输出) functionality."""
import pytest
from langchain_core.documents import Document
from modules.agent import AgentManager
from modules.vector_store import VectorStoreManager

TEST_COLLECTION = "test_streaming_tmp"


@pytest.fixture(autouse=True)
def cleanup_collection():
    """Clean up the test collection before and after each test."""
    vs = VectorStoreManager(collection_name=TEST_COLLECTION)
    vs.clear()
    try:
        vs.delete_collection(TEST_COLLECTION)
    except Exception:
        pass
    yield
    vs.clear()
    try:
        vs.delete_collection(TEST_COLLECTION)
    except Exception:
        pass


@pytest.fixture
def agent_with_docs():
    """Create an AgentManager backed by a vector store with test documents."""
    store = VectorStoreManager(collection_name=TEST_COLLECTION)
    docs = [
        Document(
            page_content="本公司的退货政策规定：客户可在购买后7天内申请退货，商品需保持完好。退货时需提供购买凭证。",
            metadata={"source": "returns_policy.txt", "file_type": "txt", "chunk_index": 0},
        ),
        Document(
            page_content="公司位于上海市浦东新区，工作时间周一至周五 9:00-18:00，联系电话 021-12345678。",
            metadata={"source": "contact_info.txt", "file_type": "txt", "chunk_index": 0},
        ),
    ]
    store.add_documents(docs)
    agent_mgr = AgentManager(vector_store=store)
    return agent_mgr


class TestStreaming:
    """Verify that stream_chat produces true token-level streaming output."""

    def test_stream_chat_returns_generator(self, agent_with_docs):
        """stream_chat should return a generator object."""
        result = agent_with_docs.stream_chat("退货政策是什么？")
        assert hasattr(result, "__iter__")
        assert hasattr(result, "__next__")

    def test_stream_chat_yields_incremental_content(self, agent_with_docs):
        """Each yielded chunk should be a superset of the previous chunk (accumulative)."""
        chunks = list(agent_with_docs.stream_chat("退货政策是什么？"))
        assert len(chunks) > 0, "Should yield at least one chunk"

        # Verify chunks are non-decreasing in length (accumulative streaming)
        prev_len = 0
        for chunk in chunks:
            assert isinstance(chunk, str), f"Each chunk should be a string, got {type(chunk)}"
            assert len(chunk) >= prev_len, (
                f"Chunks should grow monotonically; "
                f"previous len={prev_len}, current len={len(chunk)}"
            )
            prev_len = len(chunk)

    def test_stream_chat_final_response_is_meaningful(self, agent_with_docs):
        """The final accumulated response should contain relevant content."""
        final = None
        for chunk in agent_with_docs.stream_chat("退货政策是什么？"):
            final = chunk

        assert final is not None, "Should produce at least one chunk"
        assert len(final) > 10, f"Final response too short: '{final}'"
        # Should mention returns/refund related content
        assert any(keyword in final for keyword in ["退货", "7天", "购买凭证"]), (
            f"Final response should contain policy details, got: '{final[:200]}'"
        )

    def test_stream_chat_yields_multiple_chunks(self, agent_with_docs):
        """With streaming=True, should produce many small chunks (not just one)."""
        chunks = list(agent_with_docs.stream_chat("退货政策是什么？"))
        # True token streaming should yield more than 1 chunk for a non-trivial response
        assert len(chunks) > 1, (
            f"Expected multiple token-level chunks, got {len(chunks)}. "
            f"Check that streaming=True is set on the LLM."
        )

    def test_stream_chat_produces_same_content_as_chat(self, agent_with_docs):
        """The final content from stream_chat should be comparable to chat() (non-streaming).

        Note: Due to LLM non-determinism outputs may differ slightly; we check
        that both are non-empty and both mention the knowledge base content.
        """
        question = "退货政策是什么？"

        # Collect streaming result
        streamed = None
        for chunk in agent_with_docs.stream_chat(question):
            streamed = chunk

        # Non-streaming result
        non_streamed = agent_with_docs.chat(question)

        assert streamed is not None
        assert non_streamed is not None
        assert len(non_streamed) > 10

        # Both should reference the knowledge base
        for keyword in ["退货", "7天"]:
            assert keyword in streamed, f"streamed missing '{keyword}': {streamed[:200]}"
            assert keyword in non_streamed, f"non_streamed missing '{keyword}': {non_streamed[:200]}"

    def test_stream_chat_with_irrelevant_question(self, agent_with_docs):
        """When the knowledge base has no relevant info, streaming should still work."""
        chunks = list(agent_with_docs.stream_chat("今天天气怎么样？"))
        assert len(chunks) > 0
        final = chunks[-1]
        assert len(final) > 0
        # Should gracefully respond (not crash), content may vary by model
        # The system prompt says to reply with a specific fallback message

    def test_stream_chat_clears_last_retrieved_docs(self, agent_with_docs):
        """Each call to stream_chat should reset last_retrieved_docs."""
        agent_with_docs.last_retrieved_docs = ["stale"]
        list(agent_with_docs.stream_chat("退货政策是什么？"))
        # After streaming, last_retrieved_docs should be a fresh list (not the stale one)
        assert agent_with_docs.last_retrieved_docs != ["stale"]

    def test_stream_chat_handles_empty_history(self, agent_with_docs):
        """stream_chat should work with None or empty chat_history."""
        # None history
        result_none = list(agent_with_docs.stream_chat("你好", chat_history=None))
        assert len(result_none) > 0
        assert len(result_none[-1]) > 0

        # Empty list history
        result_empty = list(agent_with_docs.stream_chat("你好", chat_history=[]))
        assert len(result_empty) > 0
        assert len(result_empty[-1]) > 0
