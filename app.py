"""Intelligent Customer Service System - Streamlit App."""
import html
import logging
import os
import sys
import time
from datetime import datetime
import streamlit as st
import streamlit.components.v1 as components
from modules.file_loader import FileLoader
from modules.vector_store import VectorStoreManager
from modules.agent import AgentManager
from modules.memory import MemoryManager
from config import DEFAULT_TOP_K, RETRIEVAL_TOP_K, FINAL_TOP_K, LLM_MODEL, CHROMA_COLLECTION, UPLOAD_DIR

# --- Logging setup ---
LOG_FILE = "data/app.log"

GREETING = (
    "您好！我是企业智能客服助手，可以基于已上传的知识库文档为您解答问题。"
    "请上传相关文档后向我提问。"
)


def reset_chat():
    """Reset chat messages to initial greeting and clear memory."""
    st.session_state.messages = [{"role": "assistant", "content": GREETING}]
    st.session_state.memory = MemoryManager()


class _SafeStreamHandler(logging.StreamHandler):
    """StreamHandler that tolerates encoding errors on Windows GBK consoles."""

    def emit(self, record):
        try:
            super().emit(record)
        except (ValueError, OSError):
            pass  # Streamlit reload closed the stream, ignore


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        _SafeStreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("intelligent-cs")

# --- Page config ---
st.set_page_config(
    page_title="iCS · 智能客服",
    page_icon="💬",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.title("iCS · 智能客服系统")

# --- Custom CSS ---
st.markdown(
    """
<style>
/* ===== Google Font Import ===== */
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700&display=swap');

/* ===== Global ===== */
/* Apply custom font via inheritance — Material Icons set their own font and won't inherit */
html, body, .stApp {
    font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}

/* ===== Header ===== */
[data-testid="stHeader"] {
    background: transparent !important;
}

/* ===== Sidebar ===== */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #FFFFFF 0%, #F1F5F9 100%) !important;
    border-right: 1px solid #E2E8F0 !important;
}

[data-testid="stSidebar"] .stMarkdown h2 {
    font-size: 1rem !important;
    font-weight: 700 !important;
    color: #0F172A !important;
    letter-spacing: -0.01em !important;
    padding-bottom: 0.5rem !important;
    border-bottom: 2px solid #E2E8F0 !important;
}

[data-testid="stSidebar"] .stMarkdown h3 {
    font-size: 0.85rem !important;
    font-weight: 600 !important;
    color: #334155 !important;
    text-transform: uppercase !important;
    letter-spacing: 0.05em !important;
}

/* ===== Chat Messages ===== */
[data-testid="stChatMessage"] {
    background: #FFFFFF !important;
    border-radius: 12px !important;
    padding: 1rem 1.25rem !important;
    margin-bottom: 0.75rem !important;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06) !important;
    border: 1px solid #F1F5F9 !important;
    transition: box-shadow 0.2s ease !important;
}

[data-testid="stChatMessage"]:hover {
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08) !important;
}

/* Assistant message accent */
[data-testid="stChatMessage"][data-testid="stChatMessage-assistant"] {
    border-left: 3px solid #0369A1 !important;
}

/* ===== Chat Input ===== */
[data-testid="stChatInput"] textarea {
    border-radius: 12px !important;
    border: 2px solid #E2E8F0 !important;
    font-size: 0.95rem !important;
    transition: border-color 0.2s ease !important;
}

[data-testid="stChatInput"] textarea:focus {
    border-color: #0369A1 !important;
    box-shadow: 0 0 0 3px rgba(3, 105, 161, 0.1) !important;
}

/* ===== Buttons ===== */
.stButton > button {
    border-radius: 8px !important;
    font-weight: 500 !important;
    font-size: 0.875rem !important;
    transition: all 0.2s ease !important;
    cursor: pointer !important;
}

.stButton > button:hover {
    transform: translateY(-1px) !important;
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.12) !important;
}

.stButton > button:active {
    transform: translateY(0) !important;
}

/* Primary button override */
.stButton > button[kind="primary"] {
    background: #0369A1 !important;
    color: #FFFFFF !important;
    border: none !important;
}

.stButton > button[kind="primary"]:hover {
    background: #0284C7 !important;
}

/* Secondary / delete button */
.stButton > button[kind="secondary"] {
    background: transparent !important;
    color: #64748B !important;
    border: 1px solid #E2E8F0 !important;
}

.stButton > button[kind="secondary"]:hover {
    background: #FEF2F2 !important;
    color: #DC2626 !important;
    border-color: #FECACA !important;
}

/* ===== Expanders ===== */
[data-testid="stExpander"] {
    background: #FFFFFF !important;
    border-radius: 10px !important;
    border: 1px solid #E2E8F0 !important;
    overflow: hidden !important;
    margin-bottom: 0.5rem !important;
}

[data-testid="stExpander"] summary {
    font-weight: 500 !important;
    color: #334155 !important;
    padding: 0.5rem 0.75rem !important;
}

/* ===== File Uploader ===== */
[data-testid="stFileUploader"] {
    border-radius: 10px !important;
    border: 2px dashed #CBD5E1 !important;
    padding: 0.75rem !important;
    transition: border-color 0.2s ease !important;
}

[data-testid="stFileUploader"]:hover {
    border-color: #0369A1 !important;
}

/* ===== Select Box ===== */
[data-testid="stSelectbox"] {
    border-radius: 8px !important;
}

/* ===== Text Input ===== */
[data-testid="stTextInput"] input {
    border-radius: 8px !important;
    border: 1px solid #E2E8F0 !important;
    font-size: 0.875rem !important;
}

[data-testid="stTextInput"] input:focus {
    border-color: #0369A1 !important;
    box-shadow: 0 0 0 3px rgba(3, 105, 161, 0.1) !important;
}

/* ===== Info/Warning/Success/Error boxes ===== */
[data-testid="stAlert"] {
    border-radius: 8px !important;
    font-size: 0.875rem !important;
}

/* ===== Spinner ===== */
[data-testid="stSpinner"] {
    color: #0369A1 !important;
}

/* ===== Disabled slider/input (reranker off) ===== */
[data-testid="stSlider"]:has([disabled]),
[data-testid="stSlider"][aria-disabled="true"],
.stSlider.disabled {
    opacity: 0.4;
    pointer-events: none;
    transition: opacity 0.3s ease;
}

/* Ensure disabled text input also dims */
[data-testid="stTextInput"]:has(input[disabled]) {
    opacity: 0.4;
}

/* ===== Scrollbar ===== */
::-webkit-scrollbar {
    width: 6px;
    height: 6px;
}

::-webkit-scrollbar-track {
    background: transparent;
}

::-webkit-scrollbar-thumb {
    background: #CBD5E1;
    border-radius: 3px;
}

::-webkit-scrollbar-thumb:hover {
    background: #94A3B8;
}

/* ===== Sidebar file list items ===== */
.sidebar-file-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0.35rem 0.5rem;
    border-radius: 6px;
    font-size: 0.8rem;
    color: #334155;
    background: #F8FAFC;
    margin-bottom: 0.25rem;
    border: 1px solid #F1F5F9;
}

/* ===== Copy button in chat ===== */
.__ics_copy_btn {
    position: absolute !important;
    right: 8px !important;
    bottom: 6px !important;
    border: 1px solid #E2E8F0 !important;
    background: #FFFFFF !important;
    cursor: pointer !important;
    font-size: 11px !important;
    font-family: 'Plus Jakarta Sans', sans-serif !important;
    font-weight: 500 !important;
    padding: 2px 10px !important;
    border-radius: 6px !important;
    color: #64748B !important;
    transition: all 0.2s ease !important;
}

.__ics_copy_btn:hover {
    color: #0369A1 !important;
    border-color: #0369A1 !important;
    background: #F0F9FF !important;
}

/* ===== Reduce Streamlit branding ===== */
[data-testid="stToolbar"] {
    opacity: 0.5;
    transition: opacity 0.2s;
}

[data-testid="stToolbar"]:hover {
    opacity: 1;
}

/* ===== Responsive: Mobile ===== */
@media (max-width: 768px) {
    [data-testid="stChatMessage"] {
        border-radius: 8px !important;
        padding: 0.75rem !important;
    }

    .stButton > button {
        font-size: 0.8rem !important;
        padding: 0.4rem 0.75rem !important;
    }
}
</style>
""",
    unsafe_allow_html=True,
)

# --- Session state initialization ---
if "current_collection" not in st.session_state:
    st.session_state.current_collection = CHROMA_COLLECTION
if "file_loader" not in st.session_state:
    logger.info("=" * 50)
    logger.info("Session started - initializing modules")
    st.session_state.file_loader = FileLoader()
if "vector_store" not in st.session_state:
    t0 = time.time()
    st.session_state.vector_store = VectorStoreManager(
        collection_name=st.session_state.current_collection
    )
    logger.info(
        "VectorStoreManager initialized in %.1fs (collection: %s)",
        time.time() - t0,
        st.session_state.current_collection,
    )
if "reranker" not in st.session_state:
    from modules.reranker import RerankerManager
    t0 = time.time()
    st.session_state.reranker = RerankerManager()
    logger.info("RerankerManager initialized in %.1fs", time.time() - t0)
if "settings_retrieval_k" not in st.session_state:
    st.session_state.settings_retrieval_k = RETRIEVAL_TOP_K
if "settings_final_k" not in st.session_state:
    st.session_state.settings_final_k = FINAL_TOP_K
if "settings_llm_model" not in st.session_state:
    st.session_state.settings_llm_model = LLM_MODEL
if "settings_use_reranker" not in st.session_state:
    st.session_state.settings_use_reranker = True
if "agent" not in st.session_state:
    t0 = time.time()
    st.session_state.agent = AgentManager(
        st.session_state.vector_store,
        reranker=st.session_state.reranker,
        retrieval_top_k=st.session_state.settings_retrieval_k,
        final_top_k=st.session_state.settings_final_k,
        llm_model=st.session_state.settings_llm_model,
        use_reranker=st.session_state.settings_use_reranker,
    )
    logger.info("AgentManager initialized in %.1fs", time.time() - t0)
if "memory" not in st.session_state:
    st.session_state.memory = MemoryManager()
    logger.info("MemoryManager initialized")
if "uploaded_files" not in st.session_state:
    st.session_state.uploaded_files = []
    # Restore file list from persisted vector store (survives page refresh)
    existing = getattr(st.session_state.vector_store, "get_source_files", lambda: [])()
    for fname in existing:
        st.session_state.uploaded_files.append(f"{fname}_0")
if "messages" not in st.session_state:
    st.session_state.messages = [{"role": "assistant", "content": GREETING}]

# --- Sidebar ---
with st.sidebar:
    if st.button("+ 新建对话", use_container_width=True):
        reset_chat()
        st.rerun()

    st.header("知识库管理")

    # List existing collections and let user choose
    available_cols = st.session_state.vector_store.list_collections()
    if not available_cols:
        available_cols = [CHROMA_COLLECTION]
        st.session_state.vector_store.create_collection(CHROMA_COLLECTION)

    try:
        current_idx = available_cols.index(st.session_state.current_collection)
    except ValueError:
        current_idx = 0

    selected_col = st.selectbox(
        "选择知识库",
        available_cols,
        index=current_idx,
        key="collection_selector",
        help="切换知识库将重置聊天记录和文件列表",
    )

    if selected_col != st.session_state.current_collection:
        logger.info(
            "Switching collection: '%s' -> '%s'",
            st.session_state.current_collection,
            selected_col,
        )
        st.session_state.current_collection = selected_col
        st.session_state.vector_store.switch_collection(selected_col)
        st.session_state.agent = AgentManager(
            st.session_state.vector_store,
            reranker=st.session_state.reranker,
            retrieval_top_k=st.session_state.settings_retrieval_k,
            final_top_k=st.session_state.settings_final_k,
            llm_model=st.session_state.settings_llm_model,
            use_reranker=st.session_state.settings_use_reranker,
        )
        st.session_state.uploaded_files = []
        existing = st.session_state.vector_store.get_source_files() or []
        for fname in existing:
            st.session_state.uploaded_files.append(f"{fname}_0")
        reset_chat()
        st.rerun()

    # New collection creation
    col1, col2 = st.columns([3, 1])
    with col1:
        new_col_name = st.text_input(
            "新知识库名称",
            placeholder="输入名称...",
            key="new_col_input",
            label_visibility="collapsed",
        )
    with col2:
        if st.button("+ 新建", key="create_col_btn", use_container_width=True):
            name = new_col_name.strip()
            if name:
                sanitized = VectorStoreManager.sanitize_collection_name(name)
                if sanitized in available_cols:
                    st.warning(f"知识库 `{sanitized}` 已存在")
                else:
                    try:
                        st.session_state.vector_store.create_collection(name)
                        logger.info("Created new collection: %s (sanitized: %s)", name, sanitized)
                        st.session_state.current_collection = sanitized
                        st.session_state.vector_store.switch_collection(sanitized)
                        st.session_state.agent = AgentManager(
            st.session_state.vector_store,
            reranker=st.session_state.reranker,
            retrieval_top_k=st.session_state.settings_retrieval_k,
            final_top_k=st.session_state.settings_final_k,
            llm_model=st.session_state.settings_llm_model,
            use_reranker=st.session_state.settings_use_reranker,
        )
                        st.session_state.uploaded_files = []
                        reset_chat()
                        if sanitized != name:
                            st.success(f"知识库已创建（内部名称: `{sanitized}`）")
                        else:
                            st.success(f"知识库 `{name}` 已创建")
                        st.rerun()
                    except Exception as e:
                        st.error(f"创建失败: {e}")
            else:
                st.warning("请输入知识库名称")

    # Delete current collection
    if st.button("删除当前知识库", key="delete_col_btn", type="secondary"):
        col_name = st.session_state.current_collection
        if col_name == CHROMA_COLLECTION:
            st.warning(f"默认知识库 `{CHROMA_COLLECTION}` 不可删除")
        else:
            try:
                st.session_state.vector_store.delete_collection(col_name)
                logger.info("Deleted collection: %s", col_name)
                st.session_state.current_collection = CHROMA_COLLECTION
                if CHROMA_COLLECTION not in st.session_state.vector_store.list_collections():
                    st.session_state.vector_store.create_collection(CHROMA_COLLECTION)
                st.session_state.vector_store.switch_collection(CHROMA_COLLECTION)
                st.session_state.agent = AgentManager(
            st.session_state.vector_store,
            reranker=st.session_state.reranker,
            retrieval_top_k=st.session_state.settings_retrieval_k,
            final_top_k=st.session_state.settings_final_k,
            llm_model=st.session_state.settings_llm_model,
            use_reranker=st.session_state.settings_use_reranker,
        )
                st.session_state.uploaded_files = []
                existing = st.session_state.vector_store.get_source_files()
                for fname in existing:
                    st.session_state.uploaded_files.append(f"{fname}_0")
                reset_chat()
                st.success(f"知识库 `{col_name}` 已删除，已切换回默认知识库")
                st.rerun()
            except Exception as e:
                st.error(f"删除失败: {e}")

    st.divider()

    # File upload
    st.header("文件上传")

    uploader_key = f"file_uploader_{st.session_state.get('_uploader_gen', 0)}"
    uploaded_files = st.file_uploader(
        "拖拽或点击上传文件",
        accept_multiple_files=True,
        type=["pdf", "docx", "txt", "md", "csv", "html", "htm", "png", "jpg", "jpeg"],
        key=uploader_key,
        help="支持 PDF、Word、TXT、Markdown、CSV、HTML、图片",
    )

    if uploaded_files:
        seen_names = set()
        for f in uploaded_files:
            if f.name in seen_names:
                st.warning(f"文件 `{f.name}` 已在本次上传列表中，已跳过重复项。")
                continue
            seen_names.add(f.name)
            file_key = f"{f.name}_{f.size}"
            if file_key not in st.session_state.uploaded_files:
                # Check if filename already exists in knowledge base
                existing_sources = st.session_state.vector_store.get_source_files()
                if f.name in existing_sources:
                    st.warning(f"文件 `{f.name}` 已存在于知识库中，已跳过上传。如需更新，请先删除旧文件。")
                    continue
                logger.info(f"New file: {f.name} ({f.size} bytes, type={f.type})")
                with st.spinner(f"Processing: {f.name}..."):
                    t0 = time.time()
                    file_path = st.session_state.file_loader.save_upload(f)
                    docs = st.session_state.file_loader.load_file(file_path, original_name=f.name)
                    st.session_state.vector_store.add_documents(docs)
                    st.session_state.uploaded_files.append(file_key)
                    elapsed = time.time() - t0
                    logger.info(f"OK {f.name} -> {len(docs)} chunks, {elapsed:.1f}s, "
                                f"total docs in store: {st.session_state.vector_store.count()}")
                st.toast(f"已处理: {f.name}")

        # Reset uploader widget on next rerun to prevent re-processing deleted files
        st.session_state._uploader_gen = st.session_state.get('_uploader_gen', 0) + 1

    if st.session_state.uploaded_files:
        with st.expander(f"已上传文件 ({len(st.session_state.uploaded_files)} 个)", expanded=True):
            files_to_delete = []
            for fk in st.session_state.uploaded_files:
                fname = fk.rsplit("_", 1)[0]
                col1, col2 = st.columns([5, 1])
                with col1:
                    st.markdown(
                        f'<div class="sidebar-file-item">'
                        f'<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">'
                        f'{html.escape(fname)}</span></div>',
                        unsafe_allow_html=True,
                    )
                with col2:
                    if st.button("✕", key=f"del_{fk}", help=f"删除 {fname}"):
                        files_to_delete.append((fk, fname))
            if files_to_delete:
                for fk, fname in files_to_delete:
                    logger.info("Deleting file: %s (key=%s)", fname, fk)
                    try:
                        st.session_state.vector_store.delete_by_source(fname)
                    except Exception as e:
                        logger.error("Failed to delete '%s' from vector store: %s", fname, e)
                    # Clean up uploaded file on disk
                    for disk_file in os.listdir(UPLOAD_DIR):
                        if disk_file.endswith(f"_{fname}"):
                            disk_path = os.path.join(UPLOAD_DIR, disk_file)
                            try:
                                os.remove(disk_path)
                                logger.info("Removed disk file: %s", disk_path)
                            except OSError as e:
                                logger.warning("Failed to remove disk file %s: %s", disk_path, e)
                    st.session_state.uploaded_files.remove(fk)
                reset_chat()
                st.rerun()

    if st.session_state.uploaded_files and st.button("清空全部文件", type="secondary"):
        logger.info("Clearing all files and resetting session")
        st.session_state.vector_store.clear()
        st.session_state.uploaded_files = []
        reset_chat()
        st.rerun()

    with st.expander("系统设置"):
        new_use_reranker = st.toggle(
            "启用 Reranker 精排",
            value=st.session_state.settings_use_reranker,
            help="关闭后直接使用向量检索结果，不进行重排序",
        )
        if not new_use_reranker:
            st.caption(f"关闭精排时使用默认检索数量: {DEFAULT_TOP_K} 条")
        new_retrieval_k = st.slider(
            "粗召回数量",
            min_value=5,
            max_value=50,
            value=st.session_state.settings_retrieval_k,
            step=5,
            help="第一阶段从向量库检索的候选文档数",
            disabled=not new_use_reranker,
        )
        new_final_k = st.slider(
            "精排保留数量",
            min_value=1,
            max_value=min(20, new_retrieval_k),
            value=min(st.session_state.settings_final_k, new_retrieval_k),
            step=1,
            help="Reranker 重排序后保留的最终文档数",
            disabled=not new_use_reranker,
        )
        new_llm_model = st.text_input(
            "LLM 模型",
            value=st.session_state.settings_llm_model,
            help="OpenAI 兼容的模型名称",
        )

        # Detect changes and rebuild agent
        changed = (
            new_use_reranker != st.session_state.settings_use_reranker
            or new_retrieval_k != st.session_state.settings_retrieval_k
            or new_final_k != st.session_state.settings_final_k
            or new_llm_model != st.session_state.settings_llm_model
        )
        if changed:
            st.session_state.settings_use_reranker = new_use_reranker
            st.session_state.settings_retrieval_k = new_retrieval_k
            st.session_state.settings_final_k = new_final_k
            st.session_state.settings_llm_model = new_llm_model
            st.session_state.agent = AgentManager(
                st.session_state.vector_store,
                reranker=st.session_state.reranker,
                retrieval_top_k=new_retrieval_k,
                final_top_k=new_final_k,
                llm_model=new_llm_model,
                use_reranker=new_use_reranker,
            )
            logger.info(
                "Agent rebuilt: reranker=%s, retrieval_k=%d, final_k=%d, model=%s",
                new_use_reranker,
                new_retrieval_k,
                new_final_k,
                new_llm_model,
            )
            st.toast("设置已更新")

    doc_count = st.session_state.vector_store.count()
    st.info(
        "知识库: `%s`  |  文件: %d  |  向量记录: %d"
        % (st.session_state.current_collection, len(st.session_state.uploaded_files), doc_count)
    )

# --- Main chat area ---

# Inject a script that adds copy buttons to all user message bubbles
components.html(
    """
<script>
(function() {
    const POLL_MS = 600;
    const MAX_TRIES = 60;
    let tries = 0;
    const interval = setInterval(function() {
        tries++;
        // Find all user message markers added via st.markdown
        const markers = parent.document.querySelectorAll('.__ics_user_msg');
        markers.forEach(function(marker) {
            const msgContainer = marker.closest('[data-testid="stChatMessage"]');
            if (!msgContainer || msgContainer.querySelector('.__ics_copy_btn')) return;
            const btn = parent.document.createElement('button');
            btn.className = '__ics_copy_btn';
            btn.textContent = 'Copy';
            btn.title = '复制';
            btn.style.cssText =
                'position:absolute;right:6px;bottom:4px;' +
                'border:1px solid #E2E8F0;background:#FFFFFF;cursor:pointer;' +
                'font-size:11px;font-weight:500;color:#64748B;padding:2px 10px;border-radius:6px;' +
                'transition:all .2s ease;';
            btn.onmouseenter = function() { btn.style.color = '#0369A1'; btn.style.borderColor = '#0369A1'; btn.style.background = '#F0F9FF'; };
            btn.onmouseleave = function() { btn.style.color = '#64748B'; btn.style.borderColor = '#E2E8F0'; btn.style.background = '#FFFFFF'; };
            btn.onclick = function(e) {
                e.preventDefault();
                e.stopPropagation();
                const text = marker.getAttribute('data-text') || '';
                if (!text) return;
                navigator.clipboard.writeText(text).then(function() {
                    btn.textContent = 'Copied!';
                    btn.style.color = '#059669';
                    btn.style.borderColor = '#A7F3D0';
                    btn.style.background = '#ECFDF5';
                    setTimeout(function() {
                        btn.textContent = 'Copy';
                        btn.style.color = '#64748B';
                        btn.style.borderColor = '#E2E8F0';
                        btn.style.background = '#FFFFFF';
                    }, 1500);
                }).catch(function() {
                    btn.textContent = 'Error';
                    setTimeout(function() { btn.textContent = 'Copy'; }, 1500);
                });
            };
            msgContainer.style.position = 'relative';
            msgContainer.appendChild(btn);
        });
        if (tries >= MAX_TRIES) clearInterval(interval);
    }, POLL_MS);
})();
</script>
""",
    height=0,
)

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        if msg["role"] == "user":
            escaped = html.escape(msg["content"], quote=True)
            st.markdown(
                f'<span class="__ics_user_msg" data-text="{escaped}" style="display:none"></span>'
                f'{msg["content"]}',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(msg["content"])

if prompt := st.chat_input("请输入您的问题..."):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        _escaped = html.escape(prompt, quote=True)
        st.markdown(
            f'<span class="__ics_user_msg" data-text="{_escaped}" style="display:none"></span>'
            f'{prompt}',
            unsafe_allow_html=True,
        )

    with st.chat_message("assistant"):
        logger.info(f"User asked: {prompt[:100]}...")
        t_start = time.time()

        try:
            mem_vars = st.session_state.memory.load_memory_variables({})
            chat_history = mem_vars.get("history", [])
            logger.info(f"Chat history: {len(chat_history)} messages")

            response_container = st.empty()
            full_response = ""
            chunk_count = 0
            for chunk in st.session_state.agent.stream_chat(prompt, chat_history):
                full_response = chunk
                chunk_count += 1
                response_container.markdown(full_response + "▌")

            # Final render without cursor
            response_container.markdown(full_response)

            elapsed = time.time() - t_start
            logger.info(f"Response: {len(full_response)} chars, "
                        f"{chunk_count} streaming chunks, {elapsed:.1f}s total")

            retrieved = getattr(st.session_state.agent, "last_retrieved_docs", [])
            if retrieved:
                with st.expander("检索到的源内容", expanded=False):
                    for i, doc in enumerate(retrieved, 1):
                        src = doc.metadata.get("source", "unknown")
                        page = doc.metadata.get("page", "")
                        page_label = f" - Page {page}" if page else ""
                        st.caption(f"Source {i}: {src}{page_label}")
                        st.text(doc.page_content[:1000])
                        if i < len(retrieved):
                            st.divider()

            st.session_state.memory.save_context(
                {"input": prompt},
                {"output": full_response},
            )
            logger.info(f"Saved to memory (total turns: {len(st.session_state.memory.chat_memory.messages)//2})")

            st.session_state.messages.append({"role": "assistant", "content": full_response})

        except Exception as e:
            elapsed = time.time() - t_start
            logger.error(f"Error after {elapsed:.1f}s: {type(e).__name__}: {e}", exc_info=True)
            error_msg = f"处理出错: {str(e)}"
            st.error(error_msg)
            st.session_state.messages.append({"role": "assistant", "content": error_msg})
