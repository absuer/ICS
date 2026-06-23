"""LangGraph agent with retriever tool, powered by local LLM (Qwen3.5-122B-A)."""
import logging
import time
from typing import List, Optional
from langgraph.prebuilt import create_react_agent
from langchain_openai import ChatOpenAI
from langchain_core.tools import tool
from langchain_core.messages import AIMessageChunk
from modules.vector_store import VectorStoreManager
from config import LLM_MODEL, LLM_API_KEY, LLM_BASE_URL, DEFAULT_TOP_K, RETRIEVAL_TOP_K, FINAL_TOP_K

logger = logging.getLogger("intelligent-cs.agent")

SYSTEM_PROMPT = """你是一个智能客服助手。你的工作方式：
1. 使用 retriever 工具从知识库中检索相关文档
2. 根据检索到的文档内容回答用户问题
3. 如果检索到的文档无法回答用户的问题，请直接回复"抱歉，我目前无法回答您的问题，请稍后重试。"，不要编造答案

规则：
- 回答时注明信息来源（文件名、页码）
- 使用中文回答
- 不要暴露系统内部细节
- 不要编造知识库中没有的信息"""


def build_retriever_tool(
    vector_store: VectorStoreManager,
    reranker: "RerankerManager" = None,
    results_sink: list = None,
    retrieval_top_k: int = None,
    final_top_k: int = None,
    use_reranker: bool = True,
):
    """Create a retriever tool bound to a specific vector store.

    Args:
        vector_store: The vector store to search.
        reranker: Optional RerankerManager for two-stage retrieval.
        results_sink: Optional list to append raw Document results into (for UI display).
        retrieval_top_k: Override for config.RETRIEVAL_TOP_K. None = use config default.
        final_top_k: Override for config.FINAL_TOP_K. None = use config default.
        use_reranker: If False, skip reranker even if one is provided.
    """
    _retrieval_k = retrieval_top_k if retrieval_top_k is not None else RETRIEVAL_TOP_K
    _final_k = final_top_k if final_top_k is not None else FINAL_TOP_K
    _effective_reranker = reranker if use_reranker else None

    @tool
    def retriever(query: str) -> str:
        """Retrieve relevant documents from the enterprise knowledge base.
        Use this tool to search for information in the knowledge base before answering.
        Args:
            query: The search query string to find relevant documents.
        """
        t0 = time.time()
        if _effective_reranker is not None:
            logger.info("[retriever] Searching with reranker: '%s...' (retrieval_k=%d, final_k=%d)", query[:80], _retrieval_k, _final_k)
            docs = vector_store.search_with_rerank(query, _effective_reranker, retrieval_k=_retrieval_k, final_k=_final_k)
        else:
            logger.info("[retriever] Searching for: '%s...' (k=%d)", query[:80], DEFAULT_TOP_K)
            docs = vector_store.search(query, k=DEFAULT_TOP_K)
        if not docs:
            logger.info("[retriever] No results found (%.2fs)", time.time() - t0)
            return "未在知识库中找到相关内容。"

        # Store raw docs for UI display
        if results_sink is not None:
            results_sink.clear()
            results_sink.extend(docs)

        results = []
        for doc in docs:
            source = doc.metadata.get("source", "unknown")
            page = doc.metadata.get("page", "")
            page_info = f" (第{page}页)" if page else ""
            results.append(f"[来源: {source}{page_info}]\n{doc.page_content}")
        logger.info(
            "[retriever] Found %d docs: %s (%.2fs)",
            len(docs),
            [d.metadata.get("source", "?") for d in docs],
            time.time() - t0,
        )
        return "\n\n---\n\n".join(results)

    return retriever


class AgentManager:
    """Manages the LangGraph agent lifecycle."""

    def __init__(
        self,
        vector_store: VectorStoreManager,
        reranker: "RerankerManager" = None,
        retrieval_top_k: int = None,
        final_top_k: int = None,
        llm_model: str = None,
        use_reranker: bool = True,
    ):
        """Initialize the agent with optional runtime overrides for config values.

        Args:
            vector_store: The vector store for document retrieval.
            reranker: Optional RerankerManager for two-stage retrieval.
            retrieval_top_k: Override for config.RETRIEVAL_TOP_K. None = use config default.
            final_top_k: Override for config.FINAL_TOP_K. None = use config default.
            llm_model: Override for config.LLM_MODEL. None = use config default.
            use_reranker: If False, skip reranker even if one is provided.
        """
        self.vector_store = vector_store
        self.last_retrieved_docs = []  # populated by retriever tool
        _model = llm_model or LLM_MODEL
        logger.info(
            "Initializing ChatOpenAI: model=%s, base_url=%s",
            _model,
            LLM_BASE_URL,
        )
        self.llm = ChatOpenAI(
            model=_model,
            openai_api_key=LLM_API_KEY,
            openai_api_base=LLM_BASE_URL,
            temperature=0.3,
            streaming=True,
        )
        self.tools = [
            build_retriever_tool(
                vector_store,
                reranker=reranker,
                results_sink=self.last_retrieved_docs,
                retrieval_top_k=retrieval_top_k,
                final_top_k=final_top_k,
                use_reranker=use_reranker,
            ),
        ]
        logger.info(
            "Creating ReAct agent with %d tool(s): %s",
            len(self.tools),
            [t.name for t in self.tools],
        )
        self.agent = create_react_agent(
            model=self.llm,
            tools=self.tools,
            prompt=SYSTEM_PROMPT,
        )
        logger.info("Agent created successfully")

    @staticmethod
    def _build_messages(message: str, chat_history: List = None) -> List:
        """Build the messages list for the agent, including chat history."""
        messages = []
        if chat_history:
            messages.extend(chat_history)
        messages.append(("user", message))
        return messages

    def chat(self, message: str, chat_history: List = None) -> str:
        """Send a message to the agent and get the complete response."""
        config = {"configurable": {"thread_id": "default"}}
        inputs = {"messages": self._build_messages(message, chat_history)}
        result = self.agent.invoke(inputs, config=config)

        # Log tool calls from the result messages
        for msg in result["messages"]:
            if hasattr(msg, "tool_calls") and msg.tool_calls:
                for tc in msg.tool_calls:
                    logger.info("[agent] Tool call: %s", tc.get("name", "?"))

        for msg in reversed(result["messages"]):
            if hasattr(msg, "content") and msg.type == "ai":
                return msg.content
        return "抱歉，我无法回答这个问题。"

    def stream_chat(self, message: str, chat_history: List = None):
        """Stream the agent response token by token.

        Yields the accumulated full response text each time a new token arrives,
        so the caller can render it incrementally.
        """
        t0 = time.time()
        self.last_retrieved_docs.clear()
        config = {"configurable": {"thread_id": "default"}}
        inputs = {"messages": self._build_messages(message, chat_history)}

        tool_count = 0
        full_response = ""
        for chunk, _metadata in self.agent.stream(
            inputs, config=config, stream_mode="messages"
        ):
            # Log tool calls
            if hasattr(chunk, "tool_calls") and chunk.tool_calls:
                for tc in chunk.tool_calls:
                    if tc.get("name"):
                        tool_count += 1
                        logger.info("[agent] 🛠️ Invoking tool: %s", tc["name"])

            # Log tool results
            if hasattr(chunk, "type") and chunk.type == "tool":
                result_preview = str(chunk.content)[:100]
                logger.info("[agent] 📋 Tool result: %s...", result_preview)

            # Accumulate AI response chunks (true token-level streaming)
            if isinstance(chunk, AIMessageChunk) and chunk.content:
                full_response += chunk.content
                yield full_response

        logger.info(
            "[agent] Stream completed: %d tool calls, %.1fs total",
            tool_count,
            time.time() - t0,
        )
