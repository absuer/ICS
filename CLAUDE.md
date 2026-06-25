# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Run the Streamlit app
streamlit run app.py

# Run all tests (pytest discovers tests/ automatically)
pytest tests/

# Run a single test file
pytest tests/test_agent.py

# Run a specific test function or class
pytest tests/test_agent.py::TestTools::test_retriever_tool_has_correct_name

# Install dependencies
pip install -r requirements.txt
```

## Architecture

This is a **RAG-powered intelligent customer service system (智能客服系统)** built with Streamlit + LangChain/LangGraph + remote ChromaDB.

### Data flow

```
User uploads file → FileLoader (parse + chunk) → VectorStoreManager (remote ChromaDB + remote bge-m3 embeddings)
                                                                          ↓
User asks question → AgentManager (LangGraph ReAct agent) ←── retriever tool (search Chroma)
                                              ↓
                                         RerankerManager (two-stage: coarse recall → Cross-Encoder re-rank)
                                              ↓
                                         MemoryManager (buffer window) ←→ Streamlit session_state
```

### Key components

- **`app.py`** — Streamlit UI. Manages uploads, chat display, multiple knowledge base collections, and session state. Supports 10 file types (PDF, DOCX, TXT, MD, CSV, Excel, HTML, PNG/JPG). Has a toggleable "填写调查表" section that auto-fills DOCX/XLSX surveys from the knowledge base. Uploaded files tracked by `f"{name}_{size}"` key. Logs go to `data/app.log` and are viewable in app.log file.

- **`config.py`** — All configuration from env vars. Uses `python-dotenv` to load `.env`. The LLM, embedding service, ChromaDB, and reranker are all **separate remote services** on LAN addresses (`192.168.5.112`). Uses `OpenAI` client protocol (not Anthropic SDK) for all three. Contains retrieval tuning knobs (CHUNK_SIZE, RETRIEVAL_TOP_K, FINAL_TOP_K, DEFAULT_TOP_K).

- **`modules/vector_store.py`** — `VectorStoreManager` wraps **remote ChromaDB** (`chromadb.HttpClient` with token auth) + **remote bge-m3 embeddings** (`OpenAI` client at `192.168.5.112:1236/v1`). Supports runtime collection switching via `switch_collection()` with lazy Chroma store initialization. Collection names for Chinese input are sanitized with MD5 hashing. `search_with_rerank()` does two-stage retrieval (coarse recall → rerank). No local file locks to worry about.

- **`modules/file_loader.py`** — `FileLoader` handles 10 formats with auto-detection. Uses `RecursiveCharacterTextSplitter` with Chinese-aware separators (`\n\n`, `\n`, `。`, `.`, ` `). CSV loader chains encodings (UTF-8 → GBK → GB18030 → latin-1) for robustness. Excel loader renders each row as a key-value Document. Adds `source`, `file_type`, `chunk_index`, `upload_time` metadata to every chunk.

- **`modules/agent.py`** — `AgentManager` creates a LangGraph ReAct agent via `create_react_agent`. LLM is `ChatOpenAI` (OpenAI-compatible) pointed at `192.168.5.112:1235/v1`. **One tool**: `retriever` (no web_search tool). System prompt is in Chinese. `stream_chat()` uses `stream_mode="messages"` with `AIMessageChunk` for incremental rendering. The `build_retriever_tool()` closure captures retrieval parameters (reranker instance, K values) at agent creation time. The `retriever` tool populates `last_retrieved_docs` for UI display of source documents.

- **`modules/reranker.py`** — `RerankerManager` for Cross-Encoder re-ranking. Supports two modes (`RERANKER_MODE`): `"remote"` (HTTP POST to `192.168.5.112:1237/v1`) or `"local"` (in-process `FlagEmbedding.FlagReranker` with optional GPU/FP16). Falls back gracefully to raw top-K on remote failure.

- **`modules/survey_filler.py`** — Auto-fills DOCX/XLSX survey forms from knowledge base content. Pipeline: `DocumentConverter` (extracts anchored text with position keys like `[p3]`, `[t0_r1_c2]`) → `LLMFieldDetector` (LLM identifies fillable fields) → parallel LLM calls (ThreadPoolExecutor) to fill each field. Uses `ChatOpenAI` for field detection and filling. Exposed in app.py sidebar.

- **`modules/memory.py`** — Thin wrapper around `ConversationBufferWindowMemory` (default `k=4`). Stores conversation turns in Streamlit session state.

### Configuration (.env)

Required env vars (see `config.py` for all defaults):
- `LLM_API_KEY`, `LLM_BASE_URL` (e.g. `http://192.168.5.112:1235/v1`), `LLM_MODEL` — Qwen/DeepSeek via OpenAI-compatible endpoint
- `CHROMA_HOST`, `CHROMA_PORT`, `CHROMA_TOKEN`, `CHROMA_COLLECTION` — remote ChromaDB with token auth
- `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL` — remote bge-m3 embedding service
- `RERANKER_MODE`, `RERANKER_BASE_URL` — reranker mode and endpoint

All three services (LLM, embeddings, reranker) run on `192.168.5.112` but on different ports (1235/1236/1237). ChromaDB is on `192.168.5.112:8000` with token auth. The protocol is always **OpenAI-compatible** (`ChatOpenAI` / `openai.OpenAI`), never Anthropic SDK.

### Tests

Tests in `tests/` use pytest. Some tests (suffixed `_live` or `_integration`) require live remote services (ChromaDB, LLM endpoint) and may fail if services are unreachable.
