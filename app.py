"""Intelligent Customer Service System - Streamlit App."""
import html
import logging
import os
import sys
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
import streamlit as st
import streamlit.components.v1 as components
from modules.file_loader import FileLoader
from modules.vector_store import VectorStoreManager
from modules.agent import AgentManager
from modules.memory import MemoryManager
from modules.survey_filler import SurveyFiller
from config import DEFAULT_TOP_K, RETRIEVAL_TOP_K, FINAL_TOP_K, LLM_MODEL, CHROMA_COLLECTION, UPLOAD_DIR, SUPPLIER_LIST

# --- Logging setup ---
LOG_FILE = "data/app.log"

GREETING = (
    "您好！我是企业智能客服助手，可以基于已上传的知识库文档为您解答问题。"
    "请上传相关文档后向我提问。"
)

# Suggested prompts shown on empty chat state
SUGGESTIONS = [
    ("💡 试试问", "南通海一电子有限公司成立于哪一年？"),
    ("💡 试试问", "该公司的主要产品有哪些？"),
    ("💡 试试问", "企业的注册资本和法人代表是谁？"),
    ("💡 试试问", "请介绍一下供应商的资质认证情况"),
]

# Page routing
PAGE_CHAT = "chat"
PAGE_KB = "kb"
PAGE_SURVEY = "survey"
PAGE_SETTINGS = "settings"
PAGES = [
    (PAGE_CHAT, "智能问答", "chat"),
    (PAGE_KB, "知识库管理", "kb"),
    (PAGE_SURVEY, "调查表填写", "survey"),
    (PAGE_SETTINGS, "系统设置", "settings"),
]
PAGE_TITLES = dict((p[0], p[1]) for p in PAGES)

# Service endpoints (for the Settings page status card)
SERVICE_ENDPOINTS = [
    ("LLM (Qwen)", 1235),
    ("Embedding (BGE-M3)", 1236),
    ("Reranker (BGE)", 1237),
    ("ChromaDB", 8000),
]


def get_current_page():
    """Resolve current page from query params, default to chat."""
    p = st.query_params.get("page", PAGE_CHAT)
    if p not in PAGE_TITLES:
        p = PAGE_CHAT
    return p


def switch_page(page):
    """Programmatically switch page via query params and rerun."""
    st.query_params["page"] = page
    st.rerun()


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

# ============================================================
#  Custom CSS — design tokens
# ============================================================
st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Sans+SC:wght@300;400;500;600;700&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap');

/* ===== Design Tokens ===== */
:root {
    --c-primary-50:  #F8FAFC;
    --c-primary-100: #F1F5F9;
    --c-primary-200: #E2E8F0;
    --c-primary-300: #CBD5E1;
    --c-primary-400: #94A3B8;
    --c-primary-500: #64748B;
    --c-primary-600: #475569;
    --c-primary-700: #334155;
    --c-primary-800: #1E293B;
    --c-primary-900: #0F172A;
    --c-accent-50:  #F0F9FF;
    --c-accent-100: #E0F2FE;
    --c-accent-200: #BAE6FD;
    --c-accent-400: #38BDF8;
    --c-accent-500: #0EA5E9;
    --c-accent-600: #0369A1;
    --c-accent-700: #075985;
    --c-success: #059669;
    --c-danger:  #DC2626;
    --c-warning: #D97706;
    --shadow-sm: 0 1px 2px rgba(15,23,42,0.04);
    --shadow-md: 0 1px 3px rgba(15,23,42,0.06), 0 1px 2px rgba(15,23,42,0.04);
    --shadow-lg: 0 4px 12px rgba(15,23,42,0.08);
    --shadow-xl: 0 4px 24px rgba(15,23,42,0.08);
    --radius-sm: 6px;
    --radius-md: 8px;
    --radius-lg: 10px;
    --radius-xl: 12px;
    --radius-2xl: 16px;
    --t-fast: 150ms;
    --t-base: 200ms;
    --t-slow: 300ms;
    --ease: cubic-bezier(0.4, 0, 0.2, 1);
    --font-sans: 'Plus Jakarta Sans', 'Noto Sans SC', -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
    --font-mono: 'Fira Code', 'JetBrains Mono', 'SF Mono', Consolas, monospace;
}

/* ===== Global ===== */
html, body, .stApp {
    font-family: var(--font-sans);
    -webkit-font-smoothing: antialiased;
    -moz-osx-font-smoothing: grayscale;
}
* { box-sizing: border-box; }

[data-testid="stHeader"] { background: transparent !important; }

/* Hide the default page title - we use our own brand bar */
#MainMenu, footer, [data-testid="stToolbar"] { visibility: hidden; }
[data-testid="stToolbar"] { display: none; }

/* Reduce default Streamlit top padding */
.block-container {
    padding-top: 1rem !important;
    padding-bottom: 1rem !important;
    max-width: 100% !important;
}

/* ===== Brand Bar (top header) ===== */
.ics-brand-bar {
    position: sticky;
    top: 0;
    z-index: 30;
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 56px;
    padding: 0 1.5rem;
    background: #FFFFFF;
    border-bottom: 1px solid var(--c-primary-200);
    margin: -1rem -1rem 1rem -1rem;
}
.ics-brand-left {
    display: flex;
    align-items: center;
    gap: 12px;
}
.ics-brand-logo {
    width: 36px;
    height: 36px;
    border-radius: var(--radius-md);
    background: var(--c-accent-600);
    color: #FFFFFF;
    display: flex;
    align-items: center;
    justify-content: center;
    font-weight: 700;
    font-size: 14px;
    letter-spacing: -0.02em;
    box-shadow: 0 2px 6px rgba(3,105,161,0.25);
}
.ics-brand-text { line-height: 1.2; }
.ics-brand-title {
    font-size: 15px;
    font-weight: 700;
    color: var(--c-primary-900);
    letter-spacing: -0.01em;
}
.ics-brand-subtitle {
    font-size: 11px;
    color: var(--c-primary-400);
    margin-top: 1px;
}
.ics-brand-right {
    display: flex;
    align-items: center;
    gap: 16px;
}
.ics-status-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 12px;
    border-radius: 999px;
    background: #ECFDF5;
    color: var(--c-success);
    font-size: 12px;
    font-weight: 500;
    border: 1px solid #A7F3D0;
}
.ics-status-pill .dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--c-success);
    box-shadow: 0 0 0 3px rgba(5,150,105,0.15);
    animation: pulse-dot 2s infinite;
}
@keyframes pulse-dot {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.5; }
}
.ics-user-chip {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 4px 8px 4px 4px;
    border-radius: 999px;
    background: var(--c-primary-50);
    border: 1px solid var(--c-primary-200);
}
.ics-user-chip .avatar {
    width: 26px;
    height: 26px;
    border-radius: 50%;
    background: var(--c-accent-100);
    color: var(--c-accent-700);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    font-weight: 700;
}
.ics-user-chip .name {
    font-size: 13px;
    color: var(--c-primary-700);
    font-weight: 500;
}

/* ===== Sidebar — Nav Menu ===== */
[data-testid="stSidebar"] {
    background: #FFFFFF !important;
    border-right: 1px solid var(--c-primary-200) !important;
    min-width: 248px !important;
    max-width: 248px !important;
}
[data-testid="stSidebar"] > div:first-child {
    padding-top: 0 !important;
}
[data-testid="stSidebar"] .stMarkdown { color: var(--c-primary-700); }
[data-testid="stSidebar"] h2,
[data-testid="stSidebar"] h3 {
    color: var(--c-primary-900) !important;
}

/* Nav item buttons inside sidebar */
[data-testid="stSidebar"] .stButton > button {
    width: 100% !important;
    text-align: left !important;
    justify-content: flex-start !important;
    background: transparent !important;
    color: var(--c-primary-600) !important;
    border: none !important;
    border-radius: var(--radius-md) !important;
    padding: 0.55rem 0.75rem !important;
    font-size: 13px !important;
    font-weight: 500 !important;
    transition: all var(--t-fast) var(--ease) !important;
    box-shadow: none !important;
}
[data-testid="stSidebar"] .stButton > button:hover {
    background: var(--c-primary-100) !important;
    color: var(--c-primary-900) !important;
    transform: none !important;
    box-shadow: none !important;
}
[data-testid="stSidebar"] .stButton > button[kind="primary"] {
    background: var(--c-accent-50) !important;
    color: var(--c-accent-600) !important;
    font-weight: 600 !important;
    border-left: 3px solid var(--c-accent-600) !important;
    border-radius: 0 var(--radius-md) var(--radius-md) 0 !important;
    padding-left: calc(0.75rem - 3px) !important;
}
[data-testid="stSidebar"] .stButton > button[kind="primary"]:hover {
    background: var(--c-accent-100) !important;
}

/* Sidebar new-chat button */
[data-testid="stSidebar"] .stButton > button[kind="newchat"] {
    background: var(--c-primary-900) !important;
    color: #FFFFFF !important;
    border: none !important;
    border-radius: var(--radius-md) !important;
    padding: 0.55rem 0.75rem !important;
    font-size: 13px !important;
    font-weight: 600 !important;
    margin-bottom: 4px !important;
}
[data-testid="stSidebar"] .stButton > button[kind="newchat"]:hover {
    background: var(--c-primary-800) !important;
    transform: none !important;
    box-shadow: none !important;
}

/* Sidebar headings */
.ics-side-heading {
    font-size: 11px !important;
    font-weight: 600 !important;
    color: var(--c-primary-400) !important;
    text-transform: uppercase !important;
    letter-spacing: 0.06em !important;
    padding: 0 12px !important;
    margin: 16px 0 6px 0 !important;
}

/* Sidebar status footer */
.ics-side-status {
    border-top: 1px solid var(--c-primary-200);
    padding: 12px;
    margin-top: 12px;
    font-size: 11px;
    color: var(--c-primary-500);
    line-height: 1.7;
}
.ics-side-status .row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 4px;
}
.ics-side-status .val {
    font-family: var(--font-mono);
    color: var(--c-accent-600);
    font-weight: 500;
}

/* ===== Cards ===== */
.ics-card {
    background: #FFFFFF;
    border: 1px solid var(--c-primary-200);
    border-radius: var(--radius-xl);
    padding: 20px;
    box-shadow: var(--shadow-sm);
    transition: box-shadow var(--t-base) var(--ease), transform var(--t-base) var(--ease);
}
.ics-card:hover { box-shadow: var(--shadow-lg); }
.ics-card-title {
    font-size: 14px;
    font-weight: 600;
    color: var(--c-primary-800);
    margin: 0 0 14px 0;
    display: flex;
    align-items: center;
    gap: 8px;
}

/* ===== Stat Cards ===== */
.ics-stat {
    background: #FFFFFF;
    border: 1px solid var(--c-primary-200);
    border-radius: var(--radius-xl);
    padding: 18px 20px;
    display: flex;
    align-items: center;
    gap: 14px;
    box-shadow: var(--shadow-sm);
    transition: box-shadow var(--t-base) var(--ease);
}
.ics-stat:hover { box-shadow: var(--shadow-lg); }
.ics-stat-icon {
    width: 40px;
    height: 40px;
    border-radius: var(--radius-md);
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}
.ics-stat-num {
    font-size: 22px;
    font-weight: 700;
    color: var(--c-primary-800);
    line-height: 1.1;
    font-family: var(--font-sans);
    letter-spacing: -0.02em;
}
.ics-stat-label {
    font-size: 12px;
    color: var(--c-primary-400);
    margin-top: 2px;
}

/* ===== Suggestion Cards (chat empty state) — st.columns(2) grid ===== */
/* The 2x2 grid is created with st.columns (real Streamlit columns, not CSS grid).
   These styles target the buttons that live inside those columns. */
[data-testid="stChatInput"] {
    position: relative;
    z-index: 1;
}
/* Scope to buttons whose key starts with "suggest_" via attribute selector. */
.stButton:has(button[key^="suggest_"]) > button,
button[data-testid="baseButton-secondary"][id*="suggest_"] {
    text-align: left !important;
    justify-content: flex-start !important;
    padding: 12px 14px !important;
    border-radius: 12px !important;
    border: 1px solid #E2E8F0 !important;
    background: #FFFFFF !important;
    color: #334155 !important;
    font-size: 13px !important;
    font-weight: 500 !important;
    height: auto !important;
    min-height: 56px !important;
    white-space: pre-line !important;
    line-height: 1.5 !important;
    box-shadow: 0 1px 2px rgba(15,23,42,0.04) !important;
    transition: all 150ms ease !important;
    margin-bottom: 8px !important;
}
.stButton:has(button[key^="suggest_"]) > button:hover {
    background: #F1F5F9 !important;
    border-color: #94A3B8 !important;
    box-shadow: 0 4px 12px rgba(15,23,42,0.08) !important;
    transform: none !important;
}
.stButton:has(button[key^="suggest_"]) > button p {
    color: #334155 !important;
    font-size: 13px !important;
    line-height: 1.5 !important;
    text-align: left !important;
    margin: 0 !important;
}

/* ===== Sidebar nav icon alignment ===== */
.ics-nav-icon {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 38px;
    padding-left: 4px;
}
/* Make the right (button) column flush against the icon column. */
[data-testid="stSidebar"] .stButton > button {
    margin-bottom: 2px !important;
}

/* ===== Chat Page Layout — full width, IM-style =====
   Stretch to the full main-area width so messages can truly
   flush left/right like a real chat app. Side padding prevents
   text from hitting the screen edge. */
.ics-chat-page {
    max-width: 100%;
    margin: 0;
    padding: 8px 16px 24px 16px;
}
@media (max-width: 820px) {
    .ics-chat-page { max-width: 100% !important; }
}

/* ===== Chat Welcome (centered hero) ===== */
.ics-welcome {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 40px 20px;
    min-height: 360px;
}
.ics-welcome-inner {
    text-align: center;
    max-width: 560px;
}
.ics-welcome-icon {
    width: 64px;
    height: 64px;
    border-radius: var(--radius-xl);
    background: var(--c-accent-600);
    color: #FFFFFF;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    margin-bottom: 20px;
    box-shadow: 0 4px 16px rgba(3,105,161,0.25);
}
.ics-welcome h1 {
    font-size: 24px;
    font-weight: 700;
    color: var(--c-primary-800);
    margin: 0 0 8px 0;
    letter-spacing: -0.02em;
}
.ics-welcome p {
    font-size: 14px;
    color: var(--c-primary-400);
    margin: 0 0 28px 0;
    line-height: 1.5;
}

/* ===== Chat Messages — IM-style bubble layout with CSS :has() ===== */

/* Base reset — transparent container, no Streamlit defaults */
[data-testid="stChatMessage"] {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    border-radius: 0 !important;
    padding: 0 !important;
    margin-bottom: 14px !important;
}
[data-testid="stChatMessage"]:hover { box-shadow: none !important; }

/* ---- User message — right-aligned, row-reverse ---- */
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) {
    display: flex !important;
    flex-direction: row-reverse !important;
    align-items: flex-end !important;
    gap: 8px !important;
    margin-left: auto !important;
    margin-right: 0 !important;
    max-width: 75% !important;
}

/* ---- Assistant message — left-aligned ---- */
[data-testid="stChatMessage"]:has([data-testid*="avatar-assistant"]) {
    display: flex !important;
    flex-direction: row !important;
    align-items: flex-end !important;
    gap: 8px !important;
    margin-left: 0 !important;
    margin-right: auto !important;
    max-width: 75% !important;
}

/* ---- Bubble: User (blue gradient, right-side flat corner) ---- */
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) [data-testid="stMarkdownContainer"] {
    background: linear-gradient(135deg, #0EA5E9 0%, #0369A1 100%) !important;
    color: #FFFFFF !important;
    border-radius: 18px 4px 18px 18px !important;
    padding: 10px 16px !important;
    line-height: 1.6 !important;
    box-shadow: 0 2px 8px rgba(3,105,161,0.18) !important;
    word-wrap: break-word !important;
    overflow-wrap: break-word !important;
}

/* ---- Bubble: Assistant (white card, left-side flat corner) ---- */
[data-testid="stChatMessage"]:has([data-testid*="avatar-assistant"]) [data-testid="stMarkdownContainer"] {
    background: #FFFFFF !important;
    border: 1px solid #E2E8F0 !important;
    color: #0F172A !important;
    border-radius: 4px 18px 18px 18px !important;
    padding: 10px 16px !important;
    line-height: 1.6 !important;
    box-shadow: 0 1px 3px rgba(15,23,42,0.06) !important;
    word-wrap: break-word !important;
    overflow-wrap: break-word !important;
}

/* Links in user bubble — light blue for contrast */
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) a {
    color: #BAE6FD !important;
}

/* Inline code in assistant bubble */
[data-testid="stChatMessage"]:has([data-testid*="avatar-assistant"]) code {
    background: #F1F5F9 !important;
    color: #334155 !important;
}

/* Inline code in user bubble */
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) code {
    background: rgba(255,255,255,0.18) !important;
    color: #FFFFFF !important;
}

/* Text elements inside user bubble — all white */
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) p,
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) span,
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) li,
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) h1,
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) h2,
[data-testid="stChatMessage"]:has([data-testid*="avatar-user"]) h3 {
    color: #FFFFFF !important;
}

/* Mobile — wider bubbles */
@media (max-width: 768px) {
    [data-testid="stChatMessage"]:has([data-testid*="avatar-user"]),
    [data-testid="stChatMessage"]:has([data-testid*="avatar-assistant"]) {
        max-width: 88% !important;
    }
}

/* ===== Chat Input ===== */
[data-testid="stChatInput"] textarea {
    border-radius: var(--radius-xl) !important;
    border: 1px solid var(--c-primary-200) !important;
    font-size: 14px !important;
    padding: 12px 14px !important;
    transition: all var(--t-fast) var(--ease) !important;
    box-shadow: var(--shadow-sm) !important;
    max-height: 160px !important;  /* don't go too tall */
    transform-origin: bottom center !important;  /* grow downward */
}
[data-testid="stChatInput"] textarea:focus {
    border-color: var(--c-accent-400) !important;
    box-shadow: 0 0 0 3px var(--c-accent-100) !important;
}

/* ===== Buttons (main area) ===== */
.stButton > button {
    border-radius: var(--radius-md) !important;
    font-weight: 500 !important;
    font-size: 13px !important;
    transition: all var(--t-fast) var(--ease) !important;
    cursor: pointer !important;
    border: 1px solid var(--c-primary-200) !important;
    background: #FFFFFF !important;
    color: var(--c-primary-700) !important;
}
.stButton > button:hover {
    background: var(--c-primary-50) !important;
    border-color: var(--c-primary-300) !important;
    transform: translateY(-1px);
    box-shadow: var(--shadow-md);
}
.stButton > button:active { transform: translateY(0); }
.stButton > button[kind="primary"] {
    background: var(--c-accent-600) !important;
    color: #FFFFFF !important;
    border: none !important;
}
.stButton > button[kind="primary"]:hover {
    background: var(--c-accent-700) !important;
}
.stButton > button[kind="secondary"] {
    background: transparent !important;
    color: var(--c-primary-500) !important;
    border: 1px solid var(--c-primary-200) !important;
}
.stButton > button[kind="secondary"]:hover {
    background: #FEF2F2 !important;
    color: var(--c-danger) !important;
    border-color: #FECACA !important;
}
.stButton > button:disabled {
    opacity: 0.5 !important;
    cursor: not-allowed !important;
    transform: none !important;
}

/* ===== File Uploader ===== */
[data-testid="stFileUploader"] {
    border-radius: var(--radius-xl) !important;
    border: 2px dashed var(--c-primary-300) !important;
    padding: 1.25rem !important;
    transition: all var(--t-base) var(--ease) !important;
    background: var(--c-primary-50) !important;
}
[data-testid="stFileUploader"]:hover {
    border-color: var(--c-accent-400) !important;
    background: var(--c-accent-50) !important;
}
[data-testid="stFileUploader"] section {
    border: none !important;
    padding: 0 !important;
}

/* ===== Select Box / Text Input ===== */
[data-testid="stSelectbox"], [data-testid="stTextInput"] {
    border-radius: var(--radius-md);
}
[data-testid="stTextInput"] input {
    border-radius: var(--radius-md) !important;
    border: 1px solid var(--c-primary-200) !important;
    font-size: 13px !important;
    padding: 8px 12px !important;
    transition: all var(--t-fast) var(--ease) !important;
}
[data-testid="stTextInput"] input:focus {
    border-color: var(--c-accent-400) !important;
    box-shadow: 0 0 0 3px var(--c-accent-100) !important;
}

/* ===== Sliders (Settings page) ===== */
.stSlider [data-baseweb="slider"] div[role="slider"] {
    background: var(--c-accent-600) !important;
    box-shadow: 0 2px 6px rgba(3,105,161,0.3) !important;
}
.stSlider [data-baseweb="slider"] > div > div {
    background: var(--c-accent-600) !important;
}

/* ===== Expanders ===== */
[data-testid="stExpander"] {
    background: #FFFFFF !important;
    border-radius: var(--radius-lg) !important;
    border: 1px solid var(--c-primary-200) !important;
    margin-bottom: 0.5rem !important;
}
[data-testid="stExpander"] summary {
    font-weight: 500 !important;
    color: var(--c-primary-700) !important;
    padding: 0.5rem 0.75rem !important;
}

/* ===== Info/Warning/Success/Error boxes ===== */
[data-testid="stAlert"] {
    border-radius: var(--radius-md) !important;
    font-size: 13px !important;
}

/* ===== Spinner ===== */
[data-testid="stSpinner"] { color: var(--c-accent-600) !important; }

/* ===== Disabled slider/input (reranker off) ===== */
[data-testid="stSlider"]:has([disabled]) {
    opacity: 0.4;
    pointer-events: none;
    transition: opacity var(--t-base) var(--ease);
}
[data-testid="stTextInput"]:has(input[disabled]) { opacity: 0.4; }

/* ===== Scrollbar ===== */
::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: var(--c-primary-300); border-radius: 3px; }
::-webkit-scrollbar-thumb:hover { background: var(--c-primary-400); }

/* ===== Sidebar file list ===== */
.ics-file-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 7px 10px;
    border-radius: var(--radius-md);
    font-size: 12px;
    color: var(--c-primary-700);
    background: var(--c-primary-50);
    margin-bottom: 4px;
    border: 1px solid var(--c-primary-100);
    transition: background var(--t-fast) var(--ease);
}
.ics-file-row:hover { background: var(--c-primary-100); }
.ics-file-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
    min-width: 0;
}

/* ===== Service status row ===== */
.ics-service-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 12px;
    border-radius: var(--radius-md);
    background: var(--c-primary-50);
    font-size: 13px;
    color: var(--c-primary-700);
    border: 1px solid var(--c-primary-100);
}
.ics-service-row .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--c-success);
    box-shadow: 0 0 0 3px rgba(5,150,105,0.15);
    flex-shrink: 0;
}
.ics-service-row .name { flex: 1; }
.ics-service-row .port {
    font-family: var(--font-mono);
    font-size: 12px;
    color: var(--c-primary-400);
}

/* ===== Pipeline step (Survey page) ===== */
.ics-pipeline {
    display: flex;
    align-items: center;
    gap: 0;
    padding: 8px 0;
}
.ics-pipeline-step {
    flex: 1;
    text-align: center;
}
.ics-pipeline-num {
    width: 44px;
    height: 44px;
    border-radius: 50%;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    margin-bottom: 8px;
    font-weight: 700;
    font-size: 15px;
}
.ics-pipeline-num.active {
    background: var(--c-accent-100);
    color: var(--c-accent-700);
}
.ics-pipeline-num.idle {
    background: var(--c-primary-100);
    color: var(--c-primary-500);
}
.ics-pipeline-label {
    font-size: 13px;
    font-weight: 600;
    color: var(--c-primary-800);
    margin-bottom: 2px;
}
.ics-pipeline-sub {
    font-size: 11px;
    color: var(--c-primary-400);
}
.ics-pipeline-line {
    width: 32px;
    height: 1px;
    background: var(--c-primary-300);
    flex-shrink: 0;
    margin: 0 -4px 26px -4px;
}

/* ===== Copy button in chat ===== */
.__ics_copy_btn {
    position: absolute !important;
    right: 8px !important;
    bottom: 6px !important;
    border: 1px solid var(--c-primary-200) !important;
    background: #FFFFFF !important;
    cursor: pointer !important;
    font-size: 11px !important;
    font-weight: 500 !important;
    padding: 2px 10px !important;
    border-radius: var(--radius-sm) !important;
    color: var(--c-primary-500) !important;
    transition: all var(--t-fast) var(--ease) !important;
}
.__ics_copy_btn:hover {
    color: var(--c-accent-600) !important;
    border-color: var(--c-accent-600) !important;
    background: var(--c-accent-50) !important;
}

/* ===== Divider ===== */
.ics-divider {
    height: 1px;
    background: var(--c-primary-200);
    margin: 16px 0;
    border: none;
}

/* ===== Section heading ===== */
.ics-section-title {
    font-size: 18px;
    font-weight: 700;
    color: var(--c-primary-900);
    margin: 0 0 4px 0;
    letter-spacing: -0.01em;
}
.ics-section-sub {
    font-size: 13px;
    color: var(--c-primary-400);
    margin: 0 0 20px 0;
}

/* ===== Mobile ===== */
@media (max-width: 768px) {
    [data-testid="stChatMessage"] {
        border-radius: var(--radius-lg) !important;
        padding: 0.75rem !important;
    }
    .ics-suggestion-grid { grid-template-columns: 1fr; }
    .stButton > button { font-size: 12px !important; }
    .ics-brand-bar { padding: 0 1rem; }
    .ics-brand-subtitle { display: none; }
    .ics-user-chip .name { display: none; }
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
if "vector_store" not in st.session_state or "reranker" not in st.session_state:
    if "vector_store" not in st.session_state and "reranker" not in st.session_state:
        from modules.reranker import RerankerManager
        # Capture values in main thread — session_state is thread-local and
        # is NOT available inside ThreadPoolExecutor workers.
        _init_collection = st.session_state.current_collection

        def _init_vs(collection_name):
            t0 = time.time()
            vs = VectorStoreManager(collection_name=collection_name)
            logger.info("VectorStoreManager initialized in %.1fs", time.time() - t0)
            return ("vs", vs)
        def _init_rr():
            t0 = time.time()
            rr = RerankerManager()
            logger.info("RerankerManager initialized in %.1fs", time.time() - t0)
            return ("rr", rr)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_init_vs, _init_collection), pool.submit(_init_rr)]
            for future in as_completed(futures):
                key, val = future.result()
                if key == "vs":
                    st.session_state.vector_store = val
                elif key == "rr":
                    st.session_state.reranker = val
    elif "vector_store" not in st.session_state:
        t0 = time.time()
        st.session_state.vector_store = VectorStoreManager(
            collection_name=st.session_state.current_collection
        )
        logger.info("VectorStoreManager initialized in %.1fs", time.time() - t0)
    elif "reranker" not in st.session_state:
        from modules.reranker import RerankerManager
        t0 = time.time()
        st.session_state.reranker = RerankerManager()
        logger.info("RerankerManager initialized in %.1fs", time.time() - t0)

# Cache ChromaDB metadata to avoid redundant remote calls on every rerun
if "kb_collections_cache" not in st.session_state:
    t0 = time.time()
    st.session_state.kb_collections_cache = st.session_state.vector_store.list_collections()
    logger.info("list_collections() cached in %.3fs", time.time() - t0)
if "kb_count_cache" not in st.session_state:
    st.session_state.kb_count_cache = st.session_state.vector_store.count()
if "kb_files_cache" not in st.session_state:
    st.session_state.kb_files_cache = []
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
    logger.info("AgentManager initialized in %.1fs", t0)
if "memory" not in st.session_state:
    st.session_state.memory = MemoryManager()
    logger.info("MemoryManager initialized")
if "uploaded_files" not in st.session_state:
    st.session_state.uploaded_files = []
    # 一次同步调用，同时恢复文件列表和填充缓存
    existing = st.session_state.vector_store.get_source_files() or []
    st.session_state.kb_files_cache = existing
    for fname in existing:
        st.session_state.uploaded_files.append(f"{fname}_0")
if "messages" not in st.session_state:
    st.session_state.messages = [{"role": "assistant", "content": GREETING}]

if "show_survey" not in st.session_state:
    st.session_state.show_survey = False
if "filled_path" not in st.session_state:
    st.session_state.filled_path = None
if "filled_name" not in st.session_state:
    st.session_state.filled_name = None
if "filling" not in st.session_state:
    st.session_state.filling = False

if "editor_data" not in st.session_state:
    st.session_state.editor_data = None
if "editor_analyzing" not in st.session_state:
    st.session_state.editor_analyzing = False
if "editor_final_path" not in st.session_state:
    st.session_state.editor_final_path = None
if "editor_ai_results" not in st.session_state:
    st.session_state.editor_ai_results = []


# ============================================================
#  Helper: SVG icon
# ============================================================
def svg_icon(name, size=20, color="currentColor", stroke_width=1.8):
    """Inline SVG icon (Lucide-style)."""
    paths = {
        "chat": '<path stroke-linecap="round" stroke-linejoin="round" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.86 9.86 0 0 1-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8Z"/>',
        "kb": '<path stroke-linecap="round" stroke-linejoin="round" d="M20.25 6.375c0 2.278-3.694 4.125-8.25 4.125S3.75 8.653 3.75 6.375m16.5 0c0-2.278-3.694-4.125-8.25-4.125S3.75 4.097 3.75 6.375m16.5 0v11.25c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125V6.375m16.5 0v3.75c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125v-3.75"/>',
        "survey": '<path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 0 0-3.375-3.375h-1.5A1.125 1.125 0 0 1 13.5 7.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H8.25m0 12.75h7.5m-7.5 3H12M10.5 2.25H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 0 0-9-9Z"/>',
        "settings": '<path stroke-linecap="round" stroke-linejoin="round" d="M9.594 3.94c.09-.542.56-.94 1.11-.94h2.593c.55 0 1.02.398 1.11.94l.213 1.281c.063.374.313.686.645.87.074.04.147.083.22.127.325.196.72.257 1.075.124l1.217-.456a1.125 1.125 0 0 1 1.37.49l1.296 2.247a1.125 1.125 0 0 1-.26 1.431l-1.003.827c-.293.241-.438.613-.43.992a7.723 7.723 0 0 1 0 .255c-.008.378.137.75.43.991l1.004.827c.424.35.534.955.26 1.43l-1.298 2.247a1.125 1.125 0 0 1-1.369.491l-1.217-.456c-.355-.133-.75-.072-1.076.124a6.47 6.47 0 0 1-.22.128c-.331.183-.581.495-.644.869l-.213 1.281c-.09.543-.56.94-1.11.94h-2.594c-.55 0-1.019-.398-1.11-.94l-.213-1.281c-.062-.374-.312-.686-.644-.87a6.52 6.52 0 0 1-.22-.127c-.325-.196-.72-.257-1.076-.124l-1.217.456a1.125 1.125 0 0 1-1.369-.49l-1.297-2.247a1.125 1.125 0 0 1 .26-1.431l1.004-.827c.292-.24.437-.613.43-.991a6.93 6.93 0 0 1 0-.255c.007-.38-.138-.751-.43-.992l-1.004-.827a1.125 1.125 0 0 1-.26-1.43l1.297-2.247a1.125 1.125 0 0 1 1.37-.491l1.216.456c.356.133.751.072 1.076-.124.072-.044.146-.086.22-.128.332-.183.582-.495.644-.869l.214-1.28Z"/><circle cx="12" cy="12" r="3"/>',
        "plus": '<path stroke-linecap="round" stroke-linejoin="round" d="M12 4.5v15m7.5-7.5h-15"/>',
        "sparkle": '<path stroke-linecap="round" stroke-linejoin="round" d="M9.813 15.904 9 18.75l-.813-2.846a4.5 4.5 0 0 0-3.09-3.09L2.25 12l2.846-.813a4.5 4.5 0 0 0 3.09-3.09L9 5.25l.813 2.846a4.5 4.5 0 0 0 3.09 3.09L15.75 12l-2.846.813a4.5 4.5 0 0 0-3.09 3.09Z"/>',
        "upload": '<path stroke-linecap="round" stroke-linejoin="round" d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75Z"/>',
        "file": '<path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 0 0-3.375-3.375h-1.5A1.125 1.125 0 0 1 13.5 7.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 0 0-9-9Z"/>',
        "trash": '<path stroke-linecap="round" stroke-linejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 0 1-2.244 2.077H8.084a2.25 2.25 0 0 1-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 0 0-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 0 1 3.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 0 0-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 0 0-7.5 0"/>',
        "arrow-right": '<path stroke-linecap="round" stroke-linejoin="round" d="M5 12h14m0 0-6-6m6 6-6 6"/>',
        "download": '<path stroke-linecap="round" stroke-linejoin="round" d="M3 16.5v2.25A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75V16.5M16.5 12 12 16.5m0 0L7.5 12m4.5 4.5V3"/>',
        "menu": '<path stroke-linecap="round" stroke-linejoin="round" d="M3.75 6.75h16.5M3.75 12h16.5m-16.5 5.25h16.5"/>',
    }
    return (
        f'<svg width="{size}" height="{size}" fill="none" stroke="{color}" '
        f'stroke-width="{stroke_width}" viewBox="0 0 24 24">{paths.get(name, "")}</svg>'
    )


def render_brand_bar():
    """Top sticky brand bar with logo, title, status, user chip."""
    st.markdown(
        f"""
<div class="ics-brand-bar">
    <div class="ics-brand-left">
        <div class="ics-brand-logo">iCS</div>
        <div class="ics-brand-text">
            <div class="ics-brand-title">{PAGE_TITLES.get(get_current_page(), "智能问答")}</div>
            <div class="ics-brand-subtitle">Enterprise RAG Platform</div>
        </div>
    </div>
    <div class="ics-brand-right">
        <div class="ics-status-pill"><span class="dot"></span>服务运行中</div>
        <div class="ics-user-chip">
            <div class="avatar">A</div>
            <span class="name">Admin</span>
        </div>
    </div>
</div>
""",
        unsafe_allow_html=True,
    )


# ============================================================
#  Full-screen Survey Editor
# ============================================================
def render_full_screen_editor():
    """Full-screen OnlyOffice editor with field list on the right."""
    from modules.survey_editor import SurveyEditor
    from modules.onlyoffice_server import ensure_server, save_for_editing, get_edited_path
    import streamlit.components.v1 as components
    server_url = ensure_server()
    col_top1, col_top2 = st.columns([6, 1])
    with col_top1:
        st.title("Survey Editor - OnlyOffice")
    with col_top2:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("Exit Fullscreen", use_container_width=True, key="full_editor_exit"):
            del st.query_params["mode"]
            st.rerun()
    editor = SurveyEditor(st.session_state.vector_store)
    col_f1, col_f2, col_f3 = st.columns([5, 3, 2])
    with col_f1:
        survey_file = st.file_uploader("Upload Survey", type=["docx", "xlsx", "xls"],
                                       key="full_editor_uploader",
                                       help="Supports .docx / .xlsx / .xls")
    with col_f2:
        supplier = st.selectbox("Supplier", SUPPLIER_LIST, key="full_editor_supplier")
    with col_f3:
        editor_data = st.session_state.get("editor_data")
        if survey_file and not editor_data and not st.session_state.get("editor_analyzing", False):
            st.markdown("<br>", unsafe_allow_html=True)
            if st.button("Load & Analyze", type="primary", use_container_width=True, key="full_load_analyze"):
                st.session_state.editor_analyzing = True
                st.session_state.editor_data = None
                st.rerun()
    if st.session_state.get("editor_analyzing", False) and survey_file:
        import tempfile
        tmp_path = None
        try:
            ext = os.path.splitext(survey_file.name)[1].lstrip(".")
            suffix = "." + ext
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp.write(survey_file.getvalue())
                tmp_path = tmp.name
            file_type = "docx"
            if ext in ("xls", "xlsx"):
                file_type = ext
            with st.spinner("Analyzing document..."):
                result = editor.load_and_analyze(tmp_path, file_type, supplier=supplier)
                st.session_state.editor_data = result
                st.session_state.editor_ai_results = []
                st.session_state.editor_final_path = None
                st.session_state.editor_processing_done = False
                st.session_state.editor_analyzing = False
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
            st.rerun()
        except Exception as _e:
            st.error("Load failed: " + str(_e))
            st.session_state.editor_analyzing = False
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
    if st.session_state.get("editor_data"):
        editor_data = st.session_state.editor_data
        fields = editor_data["fields"]
        kb_results = editor_data["kb_results"]
        stored_name = editor_data.get("stored_name", "")
        col_left, col_right = st.columns([6, 4])
        with col_left:
            st.caption("OnlyOffice Editor")
            if editor_data.get("html"):
                components.html(editor_data["html"], height=780, scrolling=False)
        with col_right:
            if not st.session_state.get("editor_processing_done", False):
                with st.spinner("Processing document..."):
                    import time as _time
                    _time.sleep(0.3)
                st.session_state.editor_processing_done = True
                st.rerun()
            col_a, col_b = st.columns(2)
            with col_a:
                if st.button("AI Fill All", use_container_width=True, key="full_ai_fill_all"):
                    with st.spinner("AI filling..."):
                        ai_results = editor.ai_fill_all(fields, supplier=supplier)
                        st.session_state.editor_ai_results = ai_results
                    st.rerun()
            with col_b:
                edited_path = get_edited_path(stored_name) if stored_name else ""
                if stored_name and os.path.exists(edited_path):
                    with open(edited_path, "rb") as fh:
                        ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                        if not edited_path.endswith(".docx"):
                            ct = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        disp_name = os.path.basename(edited_path)
                        if "_" in disp_name:
                            disp_name = disp_name.split("_", 1)[1]
                        st.download_button("Download Edited File", fh, file_name=disp_name,
                                           mime=ct, use_container_width=True, key="full_download_final")
                else:
                    st.button("Save in Editor First", use_container_width=True, disabled=True,
                              key="full_save_reminder")
            st.divider()
            search_query = st.text_input("Search Fields", placeholder="Filter by name...",
                                         key="full_field_search")
            display_fields = fields
            if search_query:
                display_fields = [f for f in fields
                                  if search_query.lower() in f.get("label", "").lower()
                                  or search_query.lower() in f.get("pos", "").lower()]
            st.subheader("Fields (" + str(len(display_fields)) + "/" + str(len(fields)) + ")")
            for i, field in enumerate(display_fields):
                pos = field.get("pos", "")
                label = field.get("label", pos)
                field_key = "full_field_expanded_" + pos
                is_selected = st.session_state.get(field_key, i < 1)
                btn_label = ("* " if is_selected else "  ") + label
                if st.button(btn_label, key="full_sel_" + pos):
                    st.session_state[field_key] = not is_selected
                    st.rerun()
                if is_selected:
                    with st.expander(label, expanded=True):
                        if field.get("context"):
                            st.code(field["context"])
                        if pos in kb_results:
                            st.markdown("**KB Results:**")
                            for j, doc in enumerate(kb_results[pos][:3]):
                                col_k1, col_k2 = st.columns([6, 4])
                                with col_k1:
                                    snippet = doc["content"][:200]
                                    if len(doc["content"]) > 200:
                                        snippet += "..."
                                    st.markdown('<div style="font-size:13px;">' + snippet + '</div>',
                                                unsafe_allow_html=True)
                                with col_k2:
                                    if st.button("Use", key="full_rep_" + pos + "_" + str(j),
                                                 use_container_width=True):
                                        st.info("Suggested: " + doc["content"][:200])
                        if st.button("AI Fill This Field", key="full_ai_" + pos, use_container_width=True):
                            with st.spinner("Filling " + label + "..."):
                                ai_val = editor.ai_fill_field(field, supplier=supplier)
                                if ai_val:
                                    st.session_state.editor_ai_results.append({
                                        "pos": pos, "text": ai_val, "original": "",
                                        "edited": True, "formats": {}
                                    })
                                    st.toast("Filled: " + label)
                            st.rerun()


# ============================================================
#  Page: 智能问答 (Chat)
# ============================================================
def _run_chat_assistant_response(prompt):
    """Render the user message bubble and stream the assistant response.

    Shared between the suggestion-card click and the chat_input path so
    the streaming + memory + session update logic lives in one place.
    """
    # Show the user bubble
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

            response_container.markdown(full_response)

            elapsed = time.time() - t_start
            logger.info(f"Response: {len(full_response)} chars, "
                        f"{chunk_count} streaming chunks, {elapsed:.1f}s total")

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


def render_chat_page():
    has_history = len(st.session_state.messages) > 1

    # Inject copy button — run once per session only
    if "_copy_btn_injected" not in st.session_state:
        st.session_state._copy_btn_injected = True
        components.html(
            """
        <script>
        (function() {
            const POLL_MS = 600;
            const MAX_TRIES = 60;
            let tries = 0;
            const interval = setInterval(function() {
                tries++;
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

    # Hide suggestion cards instantly on click — Streamlit's server-side
    # rerun has RTT latency, so without this the user sees the cards
    # "linger" until the new chat view arrives. Hiding them client-side
    # eliminates the visual ghost.
    if "_suggest_hide_js_injected" not in st.session_state:
        st.session_state._suggest_hide_js_injected = True
        components.html(
            """
<script>
(function() {
    // components.html renders inside an iframe, so reach the host page.
    var doc = parent.document;
    function hideSuggestions() {
        var btns = doc.querySelectorAll('button[key^="suggest_"]');
        for (var i = 0; i < btns.length; i++) {
            btns[i].style.transition = 'opacity 120ms ease, transform 120ms ease';
            btns[i].style.opacity = '0';
            btns[i].style.transform = 'scale(0.98)';
            btns[i].style.pointerEvents = 'none';
        }
        var w = doc.querySelector('.ics-welcome');
        if (w) {
            w.style.transition = 'opacity 120ms ease';
            w.style.opacity = '0';
            w.style.pointerEvents = 'none';
        }
    }
    // Capture-phase so we run before Streamlit's own click handler.
    doc.addEventListener('mousedown', function(e) {
        var t = e.target;
        if (t && t.closest && t.closest('button[key^="suggest_"]')) {
            hideSuggestions();
        }
    }, true);
    // Keyboard activation (Enter / Space) — Streamlit buttons respond to both.
    doc.addEventListener('keydown', function(e) {
        if ((e.key === 'Enter' || e.key === ' ') &&
            doc.activeElement &&
            doc.activeElement.matches &&
            doc.activeElement.matches('button[key^="suggest_"]')) {
            hideSuggestions();
        }
    }, true);
})();
</script>
""",
            height=0,
        )

    # IM-style chat bubble layout is now handled by pure CSS :has() selectors
    # (see the Chat Messages section in the <style> block above).
    # No JavaScript MutationObserver needed — CSS applies instantly,
    # free of DOM polling and Streamlit-version coupling.

    # ── 1) Process input FIRST, before any display logic ──
    # chat_input widget must be called every rerun in the same position.
    input_prompt = st.chat_input("发送消息…  (Shift+Enter 换行)")

    # Process pending suggestion-card click
    if st.session_state.get("pending_prompt"):
        prompt = st.session_state.pending_prompt
        st.session_state.pending_prompt = None
        if has_history:
            # Render existing history BEFORE the new streaming response
            # so the scroll order is: old messages on top, new ones below.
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
            st.session_state.messages.append({"role": "user", "content": prompt})
        else:
            # First message — jump straight to history mode
            st.session_state.messages = [{"role": "user", "content": prompt}]
        _run_chat_assistant_response(prompt)
        st.session_state._chat_just_streamed = True

    # Process bottom chat_input
    if input_prompt:
        # Render existing history BEFORE the new streaming response
        # so the scroll order is correct.
        if has_history:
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
            st.session_state.messages.append({"role": "user", "content": input_prompt})
        else:
            st.session_state.messages = []
            st.session_state.messages.append({"role": "user", "content": input_prompt})
        _run_chat_assistant_response(input_prompt)
        st.session_state._chat_just_streamed = True

    # Recalculate after input processing
    has_history = len(st.session_state.messages) > 1

    if not has_history:
        # ===== Welcome / empty state =====
        sparkle = svg_icon("sparkle", size=28, color="#FFFFFF", stroke_width=2)
        st.markdown(
            f"""
<div class="ics-welcome">
    <div class="ics-welcome-inner">
        <div class="ics-welcome-icon">{sparkle}</div>
        <h1>您好，有什么可以帮您的？</h1>
        <p>基于已上传的知识库文档，为您提供准确、智能的解答</p>
    </div>
</div>
""",
            unsafe_allow_html=True,
        )
        # Suggestion cards — 2x2 grid using st.columns (real grid, not CSS).
        # Narrow max-width keeps the cards appropriately sized, not full-width.
        _, grid_l, grid_r, _ = st.columns([1, 1, 1, 1], gap="small")
        # Spread the 4 suggestions into 2 columns (2 per column).
        # Order: [0,1] on left, [2,3] on right.
        col_groups = [
            (grid_l, SUGGESTIONS[0:2]),
            (grid_r, SUGGESTIONS[2:4]),
        ]
        for col, group in col_groups:
            with col:
                for label, q in group:
                    # Multi-line label: small "💡 试试问" hint above the question
                    if st.button(
                        f"💡  {label}\n\n{q}",
                        key=f"suggest_{label}_{q[:6]}",
                        use_container_width=True,
                    ):
                        st.session_state.pending_prompt = q
                        st.rerun()
    elif st.session_state.get("_chat_just_streamed"):
        # Already rendered everything (history + streaming) in the input
        # processing block above. Just clear the flag and do nothing here.
        st.session_state._chat_just_streamed = False
    else:
        # ===== Chat history =====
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


# ============================================================
#  Page: 知识库管理 (KB)
# ============================================================
def render_kb_page():
    st.markdown('<div class="ics-section-title">知识库管理</div>', unsafe_allow_html=True)
    st.markdown('<div class="ics-section-sub">管理企业知识库集合、上传文档与维护向量索引</div>', unsafe_allow_html=True)

    # --- Stat cards row ---
    n_collections = len(st.session_state.kb_collections_cache)
    n_files = len(st.session_state.kb_files_cache)
    n_records = st.session_state.kb_count_cache

    col_s1, col_s2, col_s3 = st.columns(3)
    with col_s1:
        st.markdown(
            f"""
<div class="ics-stat">
    <div class="ics-stat-icon" style="background:#EFF6FF;">{svg_icon("kb", size=20, color="#3B82F6")}</div>
    <div>
        <div class="ics-stat-num">{n_collections}</div>
        <div class="ics-stat-label">知识库数量</div>
    </div>
</div>
""", unsafe_allow_html=True)
    with col_s2:
        st.markdown(
            f"""
<div class="ics-stat">
    <div class="ics-stat-icon" style="background:#ECFDF5;">{svg_icon("file", size=20, color="#059669")}</div>
    <div>
        <div class="ics-stat-num">{n_files}</div>
        <div class="ics-stat-label">已上传文件</div>
    </div>
</div>
""", unsafe_allow_html=True)
    with col_s3:
        st.markdown(
            f"""
<div class="ics-stat">
    <div class="ics-stat-icon" style="background:#F0F9FF;">{svg_icon("sparkle", size=20, color="#0369A1")}</div>
    <div>
        <div class="ics-stat-num">{n_records:,}</div>
        <div class="ics-stat-label">向量记录数</div>
    </div>
</div>
""", unsafe_allow_html=True)

    st.markdown('<div style="height:20px"></div>', unsafe_allow_html=True)

    # --- Two-column layout ---
    col_left, col_right = st.columns([2, 3], gap="large")

    # ===== Left: Collection management =====
    with col_left:
        st.markdown(
            f'<div class="ics-card-title">{svg_icon("kb", size=16, color="#0369A1")}知识库列表</div>',
            unsafe_allow_html=True,
        )

        # Current collection card
        st.markdown(
            f"""
<div class="ics-card" style="margin-bottom:12px;padding:14px 16px;border-left:3px solid #0369A1;">
    <div style="display:flex;align-items:center;gap:10px;">
        <div class="ics-stat-icon" style="background:#E0F2FE;width:32px;height:32px;">
            {svg_icon("kb", size=16, color="#0369A1")}
        </div>
        <div style="flex:1;min-width:0;">
            <div style="font-size:13px;font-weight:600;color:#0F172A;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{html.escape(st.session_state.current_collection)}</div>
            <div style="font-size:11px;color:#94A3B8;margin-top:2px;">当前使用 · {n_files} 个文件 · {n_records:,} 条记录</div>
        </div>
        <span style="width:8px;height:8px;border-radius:50%;background:#0EA5E9;flex-shrink:0;" title="当前使用"></span>
    </div>
</div>
""", unsafe_allow_html=True,
        )

        # Switch collection
        available_cols = st.session_state.kb_collections_cache
        if not available_cols:
            available_cols = [CHROMA_COLLECTION]
            st.session_state.vector_store.create_collection(CHROMA_COLLECTION)

        try:
            current_idx = available_cols.index(st.session_state.current_collection)
        except ValueError:
            current_idx = 0

        selected_col = st.selectbox(
            "切换知识库",
            available_cols,
            index=current_idx,
            key="kb_collection_selector",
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

        st.markdown('<div style="height:12px"></div>', unsafe_allow_html=True)

        # New collection
        st.markdown(
            f'<div class="ics-card-title">{svg_icon("plus", size=16, color="#475569")}新建 / 删除</div>',
            unsafe_allow_html=True,
        )

        col_n1, col_n2 = st.columns([3, 1])
        with col_n1:
            new_col_name = st.text_input(
                "新建知识库",
                placeholder="输入名称...",
                key="new_col_input",
                label_visibility="collapsed",
            )
        with col_n2:
            if st.button("新建", key="create_col_btn", use_container_width=True):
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
                            st.session_state.kb_count_cache = 0
                            st.session_state.kb_files_cache = []
                            st.session_state.kb_collections_cache = st.session_state.vector_store.list_collections()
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

        if st.button("删除当前知识库", key="delete_col_btn", type="secondary", use_container_width=True):
            col_name = st.session_state.current_collection
            if col_name == CHROMA_COLLECTION:
                st.warning(f"默认知识库 `{CHROMA_COLLECTION}` 不可删除")
            else:
                try:
                    st.session_state.vector_store.delete_collection(col_name)
                    logger.info("Deleted collection: %s", col_name)
                    st.session_state.current_collection = CHROMA_COLLECTION
                    st.session_state.kb_collections_cache = st.session_state.vector_store.list_collections()
                    if CHROMA_COLLECTION not in st.session_state.kb_collections_cache:
                        st.session_state.vector_store.create_collection(CHROMA_COLLECTION)
                        st.session_state.kb_collections_cache = st.session_state.vector_store.list_collections()
                    st.session_state.vector_store.switch_collection(CHROMA_COLLECTION)
                    st.session_state.agent = AgentManager(
                        st.session_state.vector_store,
                        reranker=st.session_state.reranker,
                        retrieval_top_k=st.session_state.settings_retrieval_k,
                        final_top_k=st.session_state.settings_final_k,
                        llm_model=st.session_state.settings_llm_model,
                        use_reranker=st.session_state.settings_use_reranker,
                    )
                    st.session_state.kb_count_cache = st.session_state.vector_store.count()
                    st.session_state.kb_files_cache = st.session_state.vector_store.get_source_files() or []
                    st.session_state.uploaded_files = []
                    for fname in st.session_state.kb_files_cache:
                        st.session_state.uploaded_files.append(f"{fname}_0")
                    reset_chat()
                    st.success(f"知识库 `{col_name}` 已删除，已切换回默认知识库")
                    st.rerun()
                except Exception as e:
                    st.error(f"删除失败: {e}")

    # ===== Right: File management =====
    with col_right:
        st.markdown(
            f'<div class="ics-card-title">{svg_icon("upload", size=16, color="#0369A1")}上传文件</div>',
            unsafe_allow_html=True,
        )

        uploader_key = f"file_uploader_{st.session_state.get('_uploader_gen', 0)}"
        st.file_uploader(
            "拖拽或点击上传文件",
            accept_multiple_files=True,
            type=["pdf", "docx", "txt", "md", "csv", "xlsx", "xls", "html", "htm", "png", "jpg", "jpeg"],
            key=uploader_key,
            help="支持 PDF、Word、TXT、Markdown、CSV、Excel、HTML、图片",
        )

        if st.session_state.get("file_uploader_pending"):
            # Process pending uploads from session state
            pass

        # Use a stable key to read current uploader state — Streamlit st.file_uploader
        # exposes its value through session_state via the key. We re-read on each rerun.
        # The widget stores the latest value in st.session_state[uploader_key].
        # However, this widget only returns the value in the rerun where the user uploaded.
        # So we need to process the value at top level (handled via global session state hook).
        # For simplicity, use the same approach as the sidebar version:
        # Re-render uploader output using uploaded files in session_state.
        # To avoid double processing, process only when uploader value is non-empty AND
        # not yet seen.

        st.caption("支持格式: PDF · DOCX · TXT · MD · CSV · Excel · HTML · 图片")

        if st.session_state.uploaded_files:
            st.markdown('<div style="height:14px"></div>', unsafe_allow_html=True)
            col_h1, col_h2 = st.columns([5, 1])
            with col_h1:
                st.markdown(
                    f'<div class="ics-card-title" style="margin:0;">{svg_icon("file", size=16, color="#0369A1")}'
                    f'已上传文件 <span style="color:#94A3B8;font-weight:400;font-size:12px;margin-left:6px;">'
                    f'({len(st.session_state.uploaded_files)})</span></div>',
                    unsafe_allow_html=True,
                )
            with col_h2:
                if st.button("清空全部", key="clear_all_btn", type="secondary", use_container_width=True):
                    logger.info("Clearing all files and resetting session")
                    st.session_state.vector_store.clear()
                    st.session_state.uploaded_files = []
                    st.session_state.kb_count_cache = 0
                    st.session_state.kb_files_cache = []
                    reset_chat()
                    st.rerun()

            files_to_delete = []
            for fk in st.session_state.uploaded_files:
                fname = fk.rsplit("_", 1)[0]
                col_f1, col_f2 = st.columns([11, 1])
                with col_f1:
                    st.markdown(
                        f'<div class="ics-file-row"><span class="ics-file-name">{html.escape(fname)}</span></div>',
                        unsafe_allow_html=True,
                    )
                with col_f2:
                    if st.button("✕", key=f"del_{fk}", help=f"删除 {fname}"):
                        files_to_delete.append((fk, fname))

            if files_to_delete:
                for fk, fname in files_to_delete:
                    logger.info("Deleting file: %s (key=%s)", fname, fk)
                    try:
                        st.session_state.vector_store.delete_by_source(fname)
                    except Exception as e:
                        logger.error("Failed to delete '%s' from vector store: %s", fname, e)
                    for disk_file in os.listdir(UPLOAD_DIR):
                        if disk_file.endswith(f"_{fname}"):
                            disk_path = os.path.join(UPLOAD_DIR, disk_file)
                            try:
                                os.remove(disk_path)
                                logger.info("Removed disk file: %s", disk_path)
                            except OSError as e:
                                logger.warning("Failed to remove disk file %s: %s", disk_path, e)
                    st.session_state.uploaded_files.remove(fk)
                st.session_state.kb_count_cache = st.session_state.vector_store.count()
                st.session_state.kb_files_cache = st.session_state.vector_store.get_source_files() or []
                reset_chat()
                st.rerun()


# ============================================================
#  Page: 调查表填写 (Survey)
# ============================================================
def render_survey_page():
    st.markdown('<div class="ics-section-title">调查表填写</div>', unsafe_allow_html=True)
    st.markdown('<div class="ics-section-sub">上传 DOCX / XLSX 调查表，AI 自动识别字段并从知识库填充</div>', unsafe_allow_html=True)

    # Step 1: intro
    st.markdown(
        f'<div class="ics-card-title">{svg_icon("upload", size=16, color="#0369A1")}步骤 1 · 准备文件</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        """
<div class="ics-card" style="display:flex;align-items:center;gap:16px;padding:18px 20px;">
    <div class="ics-stat-icon" style="background:#F0F9FF;width:44px;height:44px;">
        """ + svg_icon("file", size=22, color="#0369A1") + """
    </div>
    <div style="flex:1;line-height:1.6;">
        <div style="font-size:13px;font-weight:600;color:#0F172A;margin-bottom:2px;">支持格式: <span style="font-family:var(--font-mono);color:#0369A1;">.docx</span> · <span style="font-family:var(--font-mono);color:#0369A1;">.xlsx</span> · <span style="font-family:var(--font-mono);color:#0369A1;">.xls</span></div>
        <div style="font-size:12px;color:#64748B;">点击下方按钮进入全屏编辑器上传文件并选择供应商</div>
    </div>
</div>
""",
        unsafe_allow_html=True,
    )

    st.markdown('<div style="height:8px"></div>', unsafe_allow_html=True)

    # Step 2: Pipeline visualization
    st.markdown(
        f'<div class="ics-card-title">{svg_icon("sparkle", size=16, color="#0369A1")}步骤 2 · 处理流程</div>',
        unsafe_allow_html=True,
    )

    steps = [
        ("1", "字段检测", "LLMFieldDetector", True),
        ("2", "AI 填写", "ThreadPool 并行", False),
        ("3", "生成文档", "保留原格式", False),
    ]
    pipe_html = '<div class="ics-pipeline">'
    for idx, (num, label, sub, active) in enumerate(steps):
        if idx > 0:
            pipe_html += '<div class="ics-pipeline-line"></div>'
        klass = "active" if active else "idle"
        pipe_html += f"""
<div class="ics-pipeline-step">
    <div class="ics-pipeline-num {klass}">{num}</div>
    <div class="ics-pipeline-label">{label}</div>
    <div class="ics-pipeline-sub">{sub}</div>
</div>
"""
    pipe_html += '</div>'
    st.markdown(pipe_html, unsafe_allow_html=True)

    st.markdown('<div style="height:12px"></div>', unsafe_allow_html=True)
    _, col_btn, _ = st.columns([1, 1, 1])
    with col_btn:
        if st.button("启动全屏编辑器", key="goto_full_editor", type="primary", use_container_width=True):
            st.query_params["mode"] = "full_editor"
            st.rerun()

    st.markdown('<div style="height:24px"></div>', unsafe_allow_html=True)

    # Step 3: Result preview / features
    st.markdown(
        f'<div class="ics-card-title">{svg_icon("file", size=16, color="#0369A1")}步骤 3 · 填写结果</div>',
        unsafe_allow_html=True,
    )

    # Compact feature table
    st.markdown(
        """
<div class="ics-card" style="padding:0;overflow:hidden;">
    <table style="width:100%;border-collapse:collapse;font-size:13px;">
        <thead>
            <tr style="background:#F8FAFC;border-bottom:1px solid #E2E8F0;">
                <th style="text-align:left;padding:10px 16px;font-weight:600;color:#64748B;font-size:11px;text-transform:uppercase;letter-spacing:0.05em;width:40px;">#</th>
                <th style="text-align:left;padding:10px 16px;font-weight:600;color:#64748B;font-size:11px;text-transform:uppercase;letter-spacing:0.05em;">字段</th>
                <th style="text-align:left;padding:10px 16px;font-weight:600;color:#64748B;font-size:11px;text-transform:uppercase;letter-spacing:0.05em;">说明</th>
                <th style="text-align:left;padding:10px 16px;font-weight:600;color:#64748B;font-size:11px;text-transform:uppercase;letter-spacing:0.05em;width:120px;">能力</th>
            </tr>
        </thead>
        <tbody>
            <tr style="border-bottom:1px solid #F1F5F9;">
                <td style="padding:10px 16px;color:#94A3B8;">1</td>
                <td style="padding:10px 16px;font-weight:600;color:#0F172A;">企业基础信息</td>
                <td style="padding:10px 16px;color:#475569;">名称、注册资本、法人代表、成立日期</td>
                <td style="padding:10px 16px;"><span style="display:inline-flex;padding:2px 10px;border-radius:999px;background:#ECFDF5;color:#059669;font-size:11px;font-weight:500;">自动填充</span></td>
            </tr>
            <tr style="border-bottom:1px solid #F1F5F9;">
                <td style="padding:10px 16px;color:#94A3B8;">2</td>
                <td style="padding:10px 16px;font-weight:600;color:#0F172A;">资质认证</td>
                <td style="padding:10px 16px;color:#475569;">ISO 9001、ISO 14001、相关行业认证</td>
                <td style="padding:10px 16px;"><span style="display:inline-flex;padding:2px 10px;border-radius:999px;background:#ECFDF5;color:#059669;font-size:11px;font-weight:500;">自动填充</span></td>
            </tr>
            <tr style="border-bottom:1px solid #F1F5F9;">
                <td style="padding:10px 16px;color:#94A3B8;">3</td>
                <td style="padding:10px 16px;font-weight:600;color:#0F172A;">产品与产能</td>
                <td style="padding:10px 16px;color:#475569;">主要产品、年产能、规格型号</td>
                <td style="padding:10px 16px;"><span style="display:inline-flex;padding:2px 10px;border-radius:999px;background:#FEF3C7;color:#D97706;font-size:11px;font-weight:500;">部分填充</span></td>
            </tr>
            <tr>
                <td style="padding:10px 16px;color:#94A3B8;">4</td>
                <td style="padding:10px 16px;font-weight:600;color:#0F172A;">合作案例</td>
                <td style="padding:10px 16px;color:#475569;">历史客户、合作项目</td>
                <td style="padding:10px 16px;"><span style="display:inline-flex;padding:2px 10px;border-radius:999px;background:#FEF3C7;color:#D97706;font-size:11px;font-weight:500;">需人工确认</span></td>
            </tr>
        </tbody>
    </table>
</div>
""",
        unsafe_allow_html=True,
    )

    st.markdown('<div style="height:12px"></div>', unsafe_allow_html=True)
    col_d1, col_d2, _ = st.columns([1, 1, 4])
    with col_d1:
        st.button(
            "下载 DOCX",
            key="dl_docx_btn",
            use_container_width=True,
            disabled=True,
            help="请先在编辑器中完成填写",
        )
    with col_d2:
        st.button(
            "导出 JSON",
            key="dl_json_btn",
            use_container_width=True,
            disabled=True,
            help="请先在编辑器中完成填写",
        )


# ============================================================
#  Page: 系统设置 (Settings)
# ============================================================
def render_settings_page():
    st.markdown('<div class="ics-section-title">系统设置</div>', unsafe_allow_html=True)
    st.markdown('<div class="ics-section-sub">调整 RAG 检索参数、LLM 模型与服务状态</div>', unsafe_allow_html=True)

    # Reranker toggle
    st.markdown(
        f'<div class="ics-card-title">{svg_icon("sparkle", size=16, color="#0369A1")}Reranker 精排</div>',
        unsafe_allow_html=True,
    )

    new_use_reranker = st.toggle(
        "启用 Cross-Encoder 重排序",
        value=st.session_state.settings_use_reranker,
        help="关闭后直接使用向量检索结果，不进行重排序",
        key="settings_use_reranker_toggle",
    )
    if not new_use_reranker:
        st.caption(f"关闭精排时使用默认检索数量: {DEFAULT_TOP_K} 条")

    st.markdown('<div class="ics-divider"></div>', unsafe_allow_html=True)

    # Retrieval params
    st.markdown(
        f'<div class="ics-card-title">{svg_icon("settings", size=16, color="#0369A1")}检索参数</div>',
        unsafe_allow_html=True,
    )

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

    st.markdown('<div class="ics-divider"></div>', unsafe_allow_html=True)

    # LLM model
    st.markdown(
        f'<div class="ics-card-title">{svg_icon("settings", size=16, color="#0369A1")}模型配置</div>',
        unsafe_allow_html=True,
    )

    new_llm_model = st.text_input(
        "LLM 模型名称",
        value=st.session_state.settings_llm_model,
        help="OpenAI 兼容的模型名称",
    )
    st.caption("OpenAI 兼容协议端点: `http://192.168.5.112:1235/v1`")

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

    st.markdown('<div class="ics-divider"></div>', unsafe_allow_html=True)

    # System status
    st.markdown(
        f'<div class="ics-card-title">{svg_icon("sparkle", size=16, color="#0369A1")}服务状态</div>',
        unsafe_allow_html=True,
    )

    s1, s2 = st.columns(2, gap="small")
    for idx, (name, port) in enumerate(SERVICE_ENDPOINTS):
        with (s1 if idx % 2 == 0 else s2):
            st.markdown(
                f"""
<div class="ics-service-row">
    <span class="dot"></span>
    <span class="name">{html.escape(name)}</span>
    <span class="port">:{port}</span>
</div>
""",
                unsafe_allow_html=True,
            )
            st.markdown('<div style="height:8px"></div>', unsafe_allow_html=True)


# ============================================================
#  Sidebar — Nav menu
# ============================================================
with st.sidebar:
    # Brand block (top of sidebar)
    st.markdown(
        f"""
<div style="padding:16px 12px;border-bottom:1px solid #E2E8F0;display:flex;align-items:center;gap:10px;">
    <div class="ics-brand-logo" style="width:34px;height:34px;font-size:13px;">iCS</div>
    <div>
        <div style="font-size:14px;font-weight:700;color:#0F172A;letter-spacing:-0.01em;">iCS 智能客服</div>
        <div style="font-size:10px;color:#94A3B8;margin-top:1px;">Enterprise RAG Platform</div>
    </div>
</div>
""",
        unsafe_allow_html=True,
    )

    st.markdown('<div style="height:8px"></div>', unsafe_allow_html=True)

    # New chat button (always at top)
    if st.button("+  新建对话", key="new_chat_btn", use_container_width=True):
        reset_chat()
        if get_current_page() != PAGE_CHAT:
            switch_page(PAGE_CHAT)
        else:
            st.rerun()

    # Nav menu
    current_page = get_current_page()
    st.markdown('<div class="ics-side-heading">导航</div>', unsafe_allow_html=True)
    for page_id, page_label, icon_name in PAGES:
        is_active = (current_page == page_id)
        # Two-column layout: SVG icon in col 1, text button in col 2.
        # st.button's label is plain text, so we can't inline SVG there.
        col_icon, col_btn = st.columns([0.45, 3.55], gap="small")
        with col_icon:
            icon_color = "#0369A1" if is_active else "#64748B"
            st.markdown(
                f'<div class="ics-nav-icon">'
                f'{svg_icon(icon_name, size=16, color=icon_color)}'
                f'</div>',
                unsafe_allow_html=True,
            )
        with col_btn:
            if st.button(
                page_label,
                key=f"nav_{page_id}",
                use_container_width=True,
                type="primary" if is_active else "secondary",
            ):
                if page_id == PAGE_SURVEY:
                    st.query_params["mode"] = "full_editor"
                    st.rerun()
                elif page_id != current_page:
                    switch_page(page_id)

    st.markdown('<div style="height:16px"></div>', unsafe_allow_html=True)

    # Sidebar status footer
    st.markdown(
        f"""
<div class="ics-side-status">
    <div class="row"><span>当前知识库</span><span class="val">{html.escape(st.session_state.current_collection)}</span></div>
    <div class="row"><span>向量记录</span><span class="val">{st.session_state.kb_count_cache:,}</span></div>
    <div class="row"><span>文件数</span><span class="val">{len(st.session_state.kb_files_cache)}</span></div>
    <div class="row" style="margin-top:8px;">
        <span style="display:inline-flex;align-items:center;gap:6px;">
            <span style="width:6px;height:6px;border-radius:50%;background:#10B981;display:inline-block;"></span>
            服务运行中
        </span>
    </div>
</div>
""",
        unsafe_allow_html=True,
    )

# ── Full-screen mode detection ──
if st.query_params.get("mode") == "full_editor":
    render_full_screen_editor()
    st.stop()

# ============================================================
#  Main content — dispatch by page
# ============================================================
render_brand_bar()

if current_page == PAGE_CHAT:
    render_chat_page()
elif current_page == PAGE_KB:
    render_kb_page()
elif current_page == PAGE_SURVEY:
    render_survey_page()
elif current_page == PAGE_SETTINGS:
    render_settings_page()
else:
    render_chat_page()
