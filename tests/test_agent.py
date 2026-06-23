"""Tests for agent module."""
import pytest
from langchain_core.documents import Document
from modules.agent import AgentManager, build_retriever_tool
from modules.vector_store import VectorStoreManager

TEST_COLLECTION = "test_agent_tmp"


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


class TestTools:
    def test_retriever_tool_has_correct_name(self):
        store = VectorStoreManager(collection_name=TEST_COLLECTION)
        tool = build_retriever_tool(store, reranker=None)
        assert tool.name == "retriever"
        assert "retrieve" in tool.description.lower()

    def test_retriever_tool_returns_documents(self):
        store = VectorStoreManager(collection_name=TEST_COLLECTION)
        docs = [
            Document(
                page_content="Streamlit是一个用于构建数据应用的Python框架。",
                metadata={"source": "test.txt", "file_type": "txt", "chunk_index": 0}
            )
        ]
        store.add_documents(docs)

        tool = build_retriever_tool(store, reranker=None)
        result = tool.invoke({"query": "Streamlit是什么"})
        assert "Streamlit" in result


class TestAgentManager:
    def test_create_agent(self):
        store = VectorStoreManager(collection_name=TEST_COLLECTION)
        agent_mgr = AgentManager(vector_store=store, reranker=None)
        assert agent_mgr.agent is not None
