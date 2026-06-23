# 智能客服系统 — API 服务使用说明

## 架构概览

所有 AI 服务均部署在内网服务器 **`192.168.5.112`** 上，无需访问外网。

```
┌─────────────────────────────────────────────────────┐
│                   192.168.5.112                      │
│                                                      │
│  ┌──────────────────┐  ┌──────────────────┐         │
│  │  大模型 (LLM)     │  │  嵌入模型          │         │
│  │  Qwen3.5-122B-A  │  │  bge-m3 (1024维)  │         │
│  │  端口: 1235       │  │  端口: 1236        │         │
│  │  API: /v1        │  │  API: /v1         │         │
│  └────────┬─────────┘  └────────┬─────────┘         │
│           │                     │                    │
│  ┌────────┴─────────────────────┴─────────┐         │
│  │           ChromaDB 向量数据库             │         │
│  │           端口: 8000                     │         │
│  │           Token 认证                     │         │
│  └─────────────────────────────────────────┘         │
└─────────────────────────────────────────────────────┘
```

## 一、大模型服务 (LLM)

### 基本信息

| 项目 | 值 |
|------|-----|
| 地址 | `http://192.168.5.112:1235/v1` |
| 模型名称 | `Qwen3.5-122B-A` |
| API Key | `llama-tjr-20260316` |
| 接口协议 | OpenAI 兼容 (`/v1/chat/completions`) |
| 特性 | 推理模型（回复前会先思考），支持流式输出 |

### Python 调用示例

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://192.168.5.112:1235/v1",
    api_key="llama-tjr-20260316",
)

# 普通对话
response = client.chat.completions.create(
    model="Qwen3.5-122B-A",
    messages=[
        {"role": "system", "content": "你是企业智能客服助手。"},
        {"role": "user", "content": "IT 部门电话是多少？"},
    ],
    temperature=0.3,
    max_tokens=4096,
)

print(response.choices[0].message.content)
```

### 流式输出（打字机效果）

```python
import requests, json

resp = requests.post(
    "http://192.168.5.112:1235/v1/chat/completions",
    headers={
        "Authorization": "Bearer llama-tjr-20260316",
        "Content-Type": "application/json",
    },
    json={
        "model": "Qwen3.5-122B-A",
        "messages": [{"role": "user", "content": "介绍一下公司"}],
        "max_tokens": 8192,
        "temperature": 0.7,
        "stream": True,
    },
    timeout=180,
    stream=True,
)

for line in resp.iter_lines(decode_unicode=True):
    if line and line.startswith("data: "):
        data_str = line[6:]
        if data_str.strip() == "[DONE]":
            break
        chunk = json.loads(data_str)
        content = chunk["choices"][0].get("delta", {}).get("content", "")
        if content:
            print(content, end="", flush=True)
```

### API 参数说明

| 参数 | 类型 | 说明 |
|------|------|------|
| `model` | string | 固定为 `Qwen3.5-122B-A` |
| `messages` | array | 对话消息列表，支持 system/user/assistant 角色 |
| `temperature` | float | 0~2，越低越确定，建议 0.3~0.7 |
| `max_tokens` | int | 最大输出 token 数，建议 4096~8192 |
| `stream` | bool | 是否流式输出 |
| `enable_thinking` | bool | 是否启用思考模式（默认开启），关闭可直接回复 |

---

## 二、嵌入模型服务 (Embedding)

### 基本信息

| 项目 | 值 |
|------|-----|
| 地址 | `http://192.168.5.112:1236/v1` |
| 模型名称 | `bge-m3` |
| API Key | 无需认证（填任意值即可，如 `unused`） |
| 向量维度 | **1024** |
| 接口协议 | OpenAI 兼容 (`/v1/embeddings`) |

### Python 调用示例

```python
from openai import OpenAI

embed_client = OpenAI(
    base_url="http://192.168.5.112:1236/v1",
    api_key="unused",  # 嵌入服务未设置 API key，任意填
)

response = embed_client.embeddings.create(
    model="bge-m3",
    input="企业知识库测试文本",
)

vector = response.data[0].embedding   # 1024 维浮点数列表
print(f"向量维度: {len(vector)}")     # 输出: 1024
```

### 批量嵌入

```python
texts = ["文档一", "文档二", "文档三"]
vectors = []

for text in texts:
    resp = embed_client.embeddings.create(model="bge-m3", input=text)
    vectors.append(resp.data[0].embedding)
```

---

## 三、ChromaDB 向量数据库

### 基本信息

| 项目 | 值 |
|------|-----|
| 地址 | `http://192.168.5.112:8000` |
| 认证方式 | Token 认证 |
| Token | `chroma-tjr-20260316` |
| 集合名称 | `enterprise_kb` |

### Python 调用示例

```python
import chromadb
from chromadb.config import Settings
from openai import OpenAI

# 1. 定义嵌入函数（调用 192.168.5.112:1236 的 bge-m3）
class BgeEmbedding:
    def __init__(self):
        self._client = OpenAI(
            base_url="http://192.168.5.112:1236/v1",
            api_key="unused",
        )

    def __call__(self, input):
        results = []
        for text in input:
            resp = self._client.embeddings.create(
                model="bge-m3", input=text
            )
            results.append(resp.data[0].embedding)
        return results

# 2. 连接 ChromaDB
client = chromadb.HttpClient(
    host="192.168.5.112",
    port=8000,
    settings=Settings(
        chroma_client_auth_provider=(
            "chromadb.auth.token_authn.TokenAuthClientProvider"
        ),
        chroma_client_auth_credentials="chroma-tjr-20260316",
    ),
)

# 3. 获取或创建集合
collection = client.get_or_create_collection(
    name="enterprise_kb",
    embedding_function=BgeEmbedding(),
)

# 4. 添加文档
collection.add(
    documents=["公司成立于2020年，主营AI客服系统。"],
    ids=["doc_001"],
)

# 5. 检索
results = collection.query(
    query_texts=["公司什么时候成立的？"],
    n_results=3,
)
print(results["documents"])  # 相关文档列表
```

---

## 四、完整 RAG 问答流程

```
用户提问
   │
   ▼
┌─────────────────────────────┐
│ 1. 查询向量化                │
│    调用 192.168.5.112:1236  │  ← 嵌入模型 bge-m3
│    问题 → 1024维向量         │
└─────────────┬───────────────┘
              ▼
┌─────────────────────────────┐
│ 2. 相似检索                  │
│    调用 192.168.5.112:8000  │  ← ChromaDB
│    找到 top-k 相关文档       │
└─────────────┬───────────────┘
              ▼
┌─────────────────────────────┐
│ 3. 构建提示词                │
│    系统指令 + 检索文档 + 问题 │
└─────────────┬───────────────┘
              ▼
┌─────────────────────────────┐
│ 4. 大模型生成回复            │
│    调用 192.168.5.112:1235  │  ← Qwen3.5-122B-A
│    返回最终答案              │
└─────────────────────────────┘
```

---

## 五、快速配置汇总

在你的项目中，只需以下 3 个客户端的配置：

```python
# ===== 大模型客户端 =====
# 用途：对话生成、RAG 最终回答
# 地址：192.168.5.112:1235
from openai import OpenAI
llm = OpenAI(
    base_url="http://192.168.5.112:1235/v1",
    api_key="llama-tjr-20260316",
)

# ===== 嵌入模型客户端 =====
# 用途：文本转向量（为 RAG 检索提供向量）
# 地址：192.168.5.112:1236
embed = OpenAI(
    base_url="http://192.168.5.112:1236/v1",
    api_key="unused",
)

# ===== 向量数据库客户端 =====
# 用途：存储和检索知识库文档
# 地址：192.168.5.112:8000
import chromadb
db = chromadb.HttpClient(
    host="192.168.5.112",
    port=8000,
    settings=chromadb.config.Settings(
        chroma_client_auth_provider="chromadb.auth.token_authn.TokenAuthClientProvider",
        chroma_client_auth_credentials="chroma-tjr-20260316",
    ),
)
```

---

## 六、安全凭证汇总

| 服务 | 端口 | API Key / Token |
|------|------|-----------------|
| 大模型 (Qwen3.5) | 1235 | `llama-tjr-20260316` |
| 嵌入模型 (bge-m3) | 1236 | 无（填任意值） |
| ChromaDB | 8000 | `chroma-tjr-20260316` |

---

## 七、故障排查

### 大模型无响应
```bash
# 检查服务是否存活
curl http://192.168.5.112:1235/v1/models -H "Authorization: Bearer llama-tjr-20260316"
```

### 嵌入服务无响应
```bash
curl http://192.168.5.112:1236/health
```

### ChromaDB 无响应
```bash
curl http://192.168.5.112:8000/api/v2/heartbeat -H "X-Chroma-Token: chroma-tjr-20260316"
```

### 常见问题

| 现象 | 可能原因 | 解决 |
|------|----------|------|
| 连接超时 | 服务未启动 | SSH 到 192.168.5.112 检查进程 |
| 401 错误 | API Key 错误 | 检查大模型服务的 `api_key` |
| 403 错误 (ChromaDB) | Token 错误 | 检查 `CHROMA_TOKEN` |
| 模型返回空内容 | 推理模型在思考，content 为空 | 增大 `max_tokens`，或读取 `reasoning_content` |
| 向量维度不匹配 | 用了别的嵌入模型 | bge-m3 固定 1024 维 |
