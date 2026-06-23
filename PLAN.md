# Reranker 集成实现计划

## 概述

在现有 RAG 检索链路中插入 Cross-Encoder Reranker，实现两阶段检索（粗召回 + 精排）。

- **模型**: `BAAI/bge-reranker-v2-m3`，通过 `FlagEmbedding` 库加载
- **部署**: 独立 Reranker HTTP 服务，部署于 `192.168.5.112:1237`
- **粗召回**: `RETRIEVAL_TOP_K = 20`
- **精排后**: `FINAL_TOP_K = 4`

---

## 涉及文件清单

| 操作 | 文件 | 说明 |
|------|------|------|
| 修改 | `config.py` | 新增 reranker 相关配置项 |
| 修改 | `requirements.txt` | 新增 `FlagEmbedding` 依赖 |
| 新建 | `modules/reranker.py` | RerankerManager 类（进程内方案） |
| 修改 | `modules/vector_store.py` | 新增 `search_with_rerank()` 方法 |
| 修改 | `modules/agent.py` | retriever tool 改用 `search_with_rerank()` |
| 修改 | `app.py` | Sidebar slider 范围调整、新增 reranker 初始化 |
| 新建 | `reranker_service/` | 独立 Reranker HTTP 服务（方案 A） |
| 新建 | `tests/test_reranker.py` | Reranker 单元测试 |
| 修改 | `tests/test_vector_store.py` | 新增 `search_with_rerank` 测试 |
| 修改 | `tests/test_agent.py` | 适配 reranker 集成后的 agent 测试 |

---

## 详细规格

### 1. `config.py` — 新增配置项

在现有配置块末尾追加以下环境变量读取：

```
# ===== Reranker (Cross-Encoder 精排) =====
# 模型: BAAI/bge-reranker-v2-m3
# 部署模式: "local" (进程内加载) 或 "remote" (独立 HTTP 服务)
RERANKER_MODE = os.getenv("RERANKER_MODE", "remote")

# 远程服务 (方案 A, 默认)
RERANKER_BASE_URL = os.getenv("RERANKER_BASE_URL", "http://192.168.5.112:1237/v1")
RERANKER_API_KEY = os.getenv("RERANKER_API_KEY", "unused")
RERANKER_MODEL = os.getenv("RERANKER_MODEL", "bge-reranker-v2-m3")

# 本地加载 (方案 B, RERANKER_MODE="local" 时生效)
RERANKER_LOCAL_MODEL = os.getenv("RERANKER_LOCAL_MODEL", "BAAI/bge-reranker-v2-m3")
RERANKER_DEVICE = os.getenv("RERANKER_DEVICE", "cpu")  # cpu | cuda

# 两阶段检索参数
RETRIEVAL_TOP_K = int(os.getenv("RETRIEVAL_TOP_K", "20"))   # 粗召回数量
FINAL_TOP_K = int(os.getenv("FINAL_TOP_K", "4"))            # 精排后保留数量
```

**重要**：原有的 `DEFAULT_TOP_K = 4` 保留不动（作为未启用 reranker 时的 fallback）。

---

### 2. `requirements.txt` — 新增依赖

在文件末尾追加：

```
FlagEmbedding>=1.3.0
```

`FlagEmbedding` 提供 `FlagReranker` 类，是 BAAI 官方推荐的 bge-reranker 推理库，底层基于 transformers。

---

### 3. `modules/reranker.py` — 新建文件

#### 3.1 类设计

```python
class RerankerManager:
    """Cross-encoder reranker for two-stage retrieval.

    支持两种模式 (通过 RERANKER_MODE 切换):
      - "remote": 调用独立部署的 Reranker HTTP 服务 (方案 A)
      - "local":  进程内加载 FlagEmbedding 模型 (方案 B)
    """

    def __init__(self):
        """根据 RERANKER_MODE 初始化对应的后端。"""

    def rerank(self, query: str, documents: List[Document]) -> List[Document]:
        """对候选文档列表按 (query, doc) 相关性降序排列。

        Args:
            query: 用户原始提问。
            documents: 粗召回返回的候选文档列表，长度一般为 RETRIEVAL_TOP_K。

        Returns:
            重排后的文档列表，长度 = min(len(documents), FINAL_TOP_K)。
            排序依据: cross-encoder 相关性分数，从高到低。
        """

    def _rerank_remote(self, query: str, documents: List[Document]) -> List[Document]:
        """通过 HTTP 调用远程 Reranker 服务。

        POST {RERANKER_BASE_URL}/rerank
        Body: {
            "model": RERANKER_MODEL,
            "query": query,
            "documents": [doc.page_content for doc in documents]
        }
        Response: {
            "results": [
                {"index": 3, "relevance_score": 0.92},
                {"index": 0, "relevance_score": 0.87},
                ...
            ]
        }
        """

    def _rerank_local(self, query: str, documents: List[Document]) -> List[Document]:
        """使用本地 FlagReranker 模型计算相关性分数。

        使用 FlagEmbedding 的 FlagReranker:
          from FlagEmbedding import FlagReranker
          reranker = FlagReranker('BAAI/bge-reranker-v2-m3', use_fp16=True)
          scores = reranker.compute_score([[query, doc.page_content] for doc in documents])
        """
```

#### 3.2 关键行为约定

- `rerank()` 返回的文档数量 = `min(len(documents), FINAL_TOP_K)`
- 输入文档保持原始顺序不变，通过分数排序后取 top-N
- 如果 `documents` 为空列表，直接返回空列表
- 远程模式网络错误时：**fallback 到原始前 FINAL_TOP_K 个文档**（不丢结果），并 log warning
- 本地模式首次调用时模型加载可能较慢（~5-10s），只在第一次实例化时加载，后续调用复用
- `use_fp16=True` 在 CPU 上自动退化为 FP32，无需特殊处理

#### 3.3 远程 Reranker 服务的 API 契约

服务地址：`http://192.168.5.112:1237/v1`

**`POST /rerank`**

Request:
```json
{
    "model": "bge-reranker-v2-m3",
    "query": "用户问题文本",
    "documents": ["文档1内容", "文档2内容", ...]
}
```

Response (HTTP 200):
```json
{
    "results": [
        {"index": 0, "relevance_score": 0.87},
        {"index": 1, "relevance_score": 0.92},
        ...
    ]
}
```

`results` 按 `relevance_score` 降序排列。`index` 指回 `documents` 数组的原始位置。

---

### 4. `modules/vector_store.py` — 新增方法

在 `VectorStoreManager` 类中新增一个方法：

```python
def search_with_rerank(
    self,
    query: str,
    retriever: "RerankerManager",
    retrieval_k: int = RETRIEVAL_TOP_K,
    final_k: int = FINAL_TOP_K,
) -> List[Document]:
    """两阶段检索：粗召回 + Cross-Encoder 精排。

    Args:
        query: 查询文本。
        retriever: RerankerManager 实例。
        retrieval_k: 第一阶段从 ChromaDB 召回的候选数量。
        final_k: 精排后保留的文档数量。

    Returns:
        精排后的文档列表，长度 ≤ final_k。
    """
```

**实现逻辑**：
1. 若向量库为空（`self.count() == 0`），直接返回 `[]`
2. 调用 `self.store.similarity_search(query, k=retrieval_k)` 获取粗召回结果
3. 若粗召回结果数量 ≤ `final_k`，无需精排，直接返回
4. 调用 `retriever.rerank(query, docs)` 进行精排
5. 返回精排后的结果

---

### 5. `modules/agent.py` — 修改 retriever tool

#### 5.1 `build_retriever_tool()` 函数签名

**当前**：
```python
def build_retriever_tool(vector_store: VectorStoreManager, results_sink: list = None):
```

**改为**：
```python
def build_retriever_tool(
    vector_store: VectorStoreManager,
    reranker: "RerankerManager" = None,
    results_sink: list = None,
):
```

#### 5.2 retriever tool 内部逻辑

在 `retriever` 函数体内，将：

```python
docs = vector_store.search(query, k=DEFAULT_TOP_K)
```

改为：

```python
if reranker is not None:
    docs = vector_store.search_with_rerank(query, reranker)
else:
    docs = vector_store.search(query, k=DEFAULT_TOP_K)
```

**行为约定**：如果 `reranker` 为 `None`（reranker 未启用），行为与现在完全一致，保证向后兼容。

#### 5.3 `AgentManager.__init__()` 修改

**当前**：
```python
def __init__(self, vector_store: VectorStoreManager):
```

**改为**：
```python
def __init__(self, vector_store: VectorStoreManager, reranker: "RerankerManager" = None):
```

并在创建 tools 时传入 reranker：

```python
self.tools = [
    build_retriever_tool(vector_store, reranker=reranker, results_sink=self.last_retrieved_docs),
]
```

---

### 6. `app.py` — UI 侧修改

#### 6.1 新增 RerankerManager 初始化

在 session state 初始化区域（约第 75-78 行，`AgentManager` 初始化之前），新增：

```python
if "reranker" not in st.session_state:
    from modules.reranker import RerankerManager
    t0 = time.time()
    st.session_state.reranker = RerankerManager()
    logger.info("RerankerManager initialized in %.1fs", time.time() - t0)
```

#### 6.2 AgentManager 创建时传入 reranker

所有 `AgentManager(...)` 调用处（共 4 处），新增 `reranker` 参数：

| 行号 | 当前 | 改为 |
|------|------|------|
| 77 | `AgentManager(st.session_state.vector_store)` | `AgentManager(st.session_state.vector_store, reranker=st.session_state.reranker)` |
| 122 | `AgentManager(st.session_state.vector_store)` | `AgentManager(st.session_state.vector_store, reranker=st.session_state.reranker)` |
| 152 | `AgentManager(st.session_state.vector_store)` | `AgentManager(st.session_state.vector_store, reranker=st.session_state.reranker)` |
| 178 | `AgentManager(st.session_state.vector_store)` | `AgentManager(st.session_state.vector_store, reranker=st.session_state.reranker)` |

#### 6.3 Sidebar Settings 区域

将 `top_k` slider 的标签和范围更新（约第 271 行）：

```python
# 当前
top_k = st.slider("Retrieval count", 1, 10, DEFAULT_TOP_K)

# 改为
st.caption(f"Reranker: {'ON' if st.session_state.get('reranker') else 'OFF'} | "
           f"粗召回: {RETRIEVAL_TOP_K} | 精排: {FINAL_TOP_K}")
```

`DEFAULT_TOP_K` 的 import 可以保留或移除（保留以保证向后兼容）。

---

### 7. `reranker_service/` — 新建独立 Reranker HTTP 服务

新建目录 `reranker_service/`，包含以下文件：

#### 7.1 `reranker_service/requirements.txt`

```
fastapi>=0.110.0
uvicorn>=0.29.0
FlagEmbedding>=1.3.0
torch>=2.0.0
```

#### 7.2 `reranker_service/server.py`

一个 FastAPI 应用，提供以下端点：

**`GET /health`** — 健康检查

```json
{"status": "ok", "model": "bge-reranker-v2-m3", "device": "cuda"}
```

**`POST /v1/rerank`** — Rerank 接口

Request body 见上文 3.3 节的 API 契约。

**启动方式**：
```bash
cd reranker_service
uvicorn server:app --host 0.0.0.0 --port 1237
```

**实现要点**：
- 使用 `FlagReranker` 加载模型
- 模型在服务启动时加载一次（`@app.on_event("startup")`）
- 使用 `reranker.compute_score()` 批量计算所有 (query, doc) 对
- 按分数降序排列后返回 `results` 数组
- 需要处理空 documents 的边界情况
- 添加基本的请求日志

---

### 8. 测试

#### 8.1 `tests/test_reranker.py` — 新建

测试用例（使用 `pytest`）：

| 测试方法 | 说明 |
|----------|------|
| `test_rerank_orders_by_relevance` | 给定 query + 3 个已知相关性的文档，验证返回顺序正确 |
| `test_rerank_empty_docs` | 输入空列表，返回空列表 |
| `test_rerank_fewer_than_final_k` | 输入 2 个文档，FINAL_TOP_K=4，返回 2 个（不崩溃） |
| `test_reranker_manager_creation` | RerankerManager 可以正常实例化 |
| `test_rerank_preserves_metadata` | 重排后文档的 metadata 完整保留 |

**注意**：
- 远程模式 (`RERANKER_MODE="remote"`) 的测试需要 mock HTTP 响应，使用 `unittest.mock.patch("httpx.post")` 或 `requests_mock`
- 本地模式 (`RERANKER_MODE="local"`) 的测试会实际下载模型，在 CI 中可能较慢，建议默认 skip（`@pytest.mark.skipif`）或用 mock

#### 8.2 `tests/test_vector_store.py` — 新增测试

| 测试方法 | 说明 |
|----------|------|
| `test_search_with_rerank_calls_reranker` | 验证 `search_with_rerank` 调用了 reranker |
| `test_search_with_rerank_empty_store` | 向量库为空时返回空列表 |

#### 8.3 `tests/test_agent.py` — 适配修改

- `build_retriever_tool` 的导入和调用需要适配新签名（新增 `reranker` 参数）
- 现有测试传 `reranker=None` 即可保持行为不变

---

## 实现顺序

```
1. config.py          — 新增配置项
2. requirements.txt   — 新增 FlagEmbedding 依赖
3. modules/reranker.py     — 新建 RerankerManager
4. modules/vector_store.py — 新增 search_with_rerank()
5. modules/agent.py        — retriever tool 集成 reranker
6. app.py                   — UI 侧初始化 + AgentManager 传参
7. tests/test_reranker.py   — 新建测试
8. tests/test_vector_store.py — 新增测试
9. tests/test_agent.py      — 适配修改
10. reranker_service/       — 独立部署服务 (如果需要)
```

每步完成后运行 `pytest tests/ -v` 确保不引入回归。

---

## 验证

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 运行全部测试
pytest tests/ -v

# 3. 启动应用（远程模式需要 reranker 服务已运行）
streamlit run app.py

# 4. 验证 reranker 生效
#    - 上传一个文档
#    - 提一个问题
#    - 查看日志中的 "[reranker]" 记录
#    - 展开 "Retrieved source content" 查看返回的文档是否与问题高度相关

# 5. 单独启动 reranker 服务（方案 A）
cd reranker_service
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 1237
```
