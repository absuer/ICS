"""Configuration for the intelligent customer service system."""
import os
from dotenv import load_dotenv

load_dotenv()

# ===== 大模型 (LLM) =====
# 服务地址: 192.168.5.112:1235, OpenAI 兼容协议
LLM_MODEL = os.getenv("LLM_MODEL", "Qwen3.5-122B-A")
LLM_API_KEY = os.getenv("LLM_API_KEY", "llama-tjr-20260316")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://192.168.5.112:1235/v1")
LLM_ENABLE_THINKING = os.getenv("LLM_ENABLE_THINKING", "false").lower() == "true"

# ===== 嵌入模型 (Embedding) =====
# 服务地址: 192.168.5.112:1236, OpenAI 兼容协议, bge-m3 (1024维)
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "bge-m3")
EMBEDDING_BASE_URL = os.getenv("EMBEDDING_BASE_URL", "http://192.168.5.112:1236/v1")
EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY", "unused")  # 该服务无需认证

# ===== 远程 ChromaDB =====
# 服务地址: 192.168.5.112:8000, Token 认证
CHROMA_HOST = os.getenv("CHROMA_HOST", "192.168.5.112")
CHROMA_PORT = int(os.getenv("CHROMA_PORT", "8000"))
CHROMA_TOKEN = os.getenv("CHROMA_TOKEN", "chroma-tjr-20260316")
CHROMA_COLLECTION = os.getenv("CHROMA_COLLECTION", "enterprise_kb")

# ===== 本地文件上传缓存 =====
UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "data", "uploads")

# ===== 分块 =====
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150

# ===== 检索 =====
DEFAULT_TOP_K = 30

# ===== 记忆 =====
MEMORY_MAX_TOKEN_LIMIT = 4000
MEMORY_KEEP_RECENT = 4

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
RERANKER_USE_FP16 = os.getenv("RERANKER_USE_FP16", "true").lower() == "true"

# 两阶段检索参数
RETRIEVAL_TOP_K = int(os.getenv("RETRIEVAL_TOP_K", "30"))   # 粗召回数量
FINAL_TOP_K = int(os.getenv("FINAL_TOP_K", "10"))           # 精排后保留数量

# ===== Survey filler =====
FILLED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "filled")
os.makedirs(FILLED_DIR, exist_ok=True)

FILL_KB_TOP_K = int(os.getenv("FILL_KB_TOP_K", "5"))
FILL_MAX_WORKERS = int(os.getenv("FILL_MAX_WORKERS", "4"))  # ThreadPoolExecutor workers

LLM_FIELD_DETECTION_TIMEOUT = int(os.getenv("LLM_FIELD_DETECTION_TIMEOUT", "300"))
LLM_FIELD_DETECTION_MAX_CHARS = int(os.getenv("LLM_FIELD_DETECTION_MAX_CHARS", "16000"))

# 供应商列表
SUPPLIER_LIST = [
    s.strip() for s in os.getenv(
        "SUPPLIER_LIST",
        "南通海一电子有限公司,南通海星电子股份有限公司,四川中雅科技有限公司,宁夏海力电子有限公司"
    ).split(",") if s.strip()
]
