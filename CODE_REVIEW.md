# Code Review: Reranker 集成 (第二轮)

**评审日期**: 2026-06-23
**评审范围**: 全部 Reranker 集成改动

---

## 第一轮问题追踪

| # | 问题 | 严重度 | 状态 |
|---|------|--------|------|
| 1 | httpx URL 拼接错误 (`/rerank` → `rerank`) | 🔴 | ✅ 已修复 |
| 2 | DEVICE 写死 CPU | 🟡 | ✅ 已修复 |
| 3 | logging 配置顺序 | 🟡 | ✅ 已修复 |
| 4 | 空 documents 返回 200 | 🟢 | ✅ 已修复 |
| 5 | requirements.txt 缺 torch | 🟢 | ⚠️ 未修复 (server.py 已 import torch，但 requirements 未加) |
| 6 | 跳过重排时无日志 | 🟢 | ✅ 已修复 |

---

## 第二轮深度审查

### 🔴 严重 — 必须修复

#### 1. `search_with_rerank` 与 `reranker.rerank()` 参数断层

**位置**: [modules/vector_store.py:268](modules/vector_store.py#L268) ↔ [modules/reranker.py:41](modules/reranker.py#L41)

`search_with_rerank` 接受 `final_k` 参数，用它来做「跳过重排」的判断：

```python
# vector_store.py:264
if len(docs) <= final_k:        # ← 用调用者传入的 final_k
    return docs

return reranker.rerank(query, docs)  # ← 但 rerank() 根本不接受 final_k！
```

而 `reranker.rerank()` 的签名是：

```python
# reranker.py:41
def rerank(self, query: str, documents: List[Document]) -> List[Document]:
    # 内部直接读全局 FINAL_TOP_K，无视 search_with_rerank 的 final_k 参数
```

**后果**：如果你调用 `search_with_rerank(query, reranker, final_k=8)`，跳过判断用 8，但 `rerank()` 内部仍用全局 `FINAL_TOP_K=4`，最终只返回 4 条。当前调用方都用默认值所以未触发，但这是一个参数语义不一致的陷阱。

**修复方案** (二选一)：

```python
# 方案 A：让 reranker.rerank() 接受 final_k 参数，search_with_rerank 透传
def rerank(self, query: str, documents: List[Document],
           final_k: int = FINAL_TOP_K) -> List[Document]:
    ...
    for r in results[:final_k]:  # 用参数而非全局
        ...

# 方案 B：删除 search_with_rerank 的 final_k 参数，统一用全局 FINAL_TOP_K
# (更简单，当前也没有调用方需要自定义 final_k)
```

**推荐方案 B** — 没有调用方需要自定义 `final_k`，去掉参数减少混淆。

---

### 🟡 中等

#### 2. `reranker_service/server.py` — import 散落文件中间

**位置**: [reranker_service/server.py:21](reranker_service/server.py#L21) [reranker_service/server.py:24](reranker_service/server.py#L24)

```python
# 行 12-16: logging 配置
import os         # ← 行 21，不应该在这里
import torch      # ← 行 24，不应该在这里
```

`os` 和 `torch` 应该移到文件顶部 (`"""docstring"""` 之后、`logging` 之前)。当前能跑，但违反 PEP 8，且不利于代码维护。

#### 3. 缺少 `search_with_rerank` 真正走 rerank 路径的测试

**位置**: [tests/test_vector_store.py:83-99](tests/test_vector_store.py#L83-L99)

`TestSearchWithRerank` 只有两个用例：
- `test_search_with_rerank_empty_store` — 空库
- `test_search_with_rerank_fewer_docs_than_final_k` — 文档数 ≤ final_k，跳过重排

**缺失**：文档数 > final_k 时，验证 `mock_reranker.rerank` 被真正调用且返回值被正确使用。这是 `search_with_rerank` 的核心路径。

#### 4. 缺少 local 模式的测试

**位置**: [tests/test_reranker.py](tests/test_reranker.py)

全部 9 个测试都 mock 了 `_get_httpx_client`，即只测 remote 模式。local 模式的 `_rerank_local` 完全没有覆盖。即使 CI 环境不方便真正加载模型，至少应该加一个 mock `FlagReranker` 的测试验证逻辑分支。

---

### 🟢 小建议

| # | 位置 | 问题 | 建议 |
|---|------|------|------|
| 7 | [reranker_service/server.py:26](reranker_service/server.py#L26) | `USE_FP16` 默认 `true`，即使 DEVICE 是 CPU | CPU 上 `use_fp16=True` 会被 FlagEmbedding 静默忽略，但会误导。建议默认值绑定 DEVICE：`os.getenv("RERANKER_USE_FP16", "true" if DEVICE == "cuda" else "false")` |
| 8 | [reranker_service/server.py:39](reranker_service/server.py#L39) | `from FlagEmbedding import FlagReranker` 写在 lifespan 内部 | 如果模型加载失败，每次请求都会重新 import 再失败。移到文件顶部 import，错误只暴露一次 |
| 9 | [modules/reranker.py:100](modules/reranker.py#L100) | fallback 返回 `documents[:FINAL_TOP_K]` 不记录具体异常类型 | 建议 `logger.warning(..., exc_info=True)` 以便排查是网络超时还是服务 500 |
| 10 | [reranker_service/requirements.txt](reranker_service/requirements.txt) | 缺 `torch` | server.py 已 `import torch`，应显式加上 `torch>=2.0.0` |
| 11 | [modules/reranker.py:103](modules/reranker.py#L103) | 日志仅记录结果数，不记录分数分布 | 建议在 DEBUG 级别打印前 3 个分数，方便调参 |

---

## 第二次评审总结

第一轮的 🔴 URL 拼接 bug 已修。本轮新发现一个 **参数断层问题** (#1) 建议修复，其余为测试覆盖和代码风格问题，不阻塞上线。

| 修复优先级 | 内容 |
|------------|------|
| P0 (上线前) | `search_with_rerank` 参数断层 (#1) — 推荐方案 B，删掉 `final_k` 参数 |
| P1 (后续迭代) | 补充核心路径测试 (#3)、import 规范 (#2) |
| P2 (锦上添花) | 🟢 建议 #7~#11 |
