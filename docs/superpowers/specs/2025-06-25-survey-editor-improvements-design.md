# 调查表编辑器改进 — 设计文档

**创建日期**: 2025-06-25
**状态**: 设计稿 ✅

## 概述

对现有的调查表编辑器进行三项改进：(1) 字段列表改为固定高度可滚动视图，替代当前依次展开的 expander；(2) 新增全屏编辑器模式，通过 `st.query_params` 实现无边框编辑体验；(3) 移除大模型回答后的知识库检索结果展示，只保留 LLM 回答。

## 问题 1：字段列表改为可滚动列表

### 目标

- 字段列表不再使用 `st.expander` 依次排列
- 改为固定高度容器，内部可滚动，高度与左侧 Quill 编辑器一致（~780px）
- 每个字段一行，点击选中后展开该字段的详情（位置、上下文、操作按钮）

### 详细设计

#### 布局

```
┌──── 右侧面板 ──────────────────┐
│ 🔍 [搜索框]                     │
│ 📍 字段列表 (15/50)             │
│ ┌─── .field-list-container ────┐│
│ │ ◎ 供应商名称                 ││  ← 未选中
│ │ ● 法定代表人                 ││  ← 选中，展开详情
│ │   ┌─ 详情 ────────────────┐  ││
│ │   │ 位置: t0_r1_c2         │  ││
│ │   │ 上下文: [t0_r1_c2] ... │  ││
│ │   │ [🤖 填写] [👁 定位]   │  ││
│ │   └───────────────────────┘  ││
│ │ ◎ 注册资本                   ││
│ │ ◎ 经营范围                   ││
│ └───────────────────────────── ┘│
└─────────────────────────────────┘
```

#### 交互行为

| 操作 | 行为 |
|------|------|
| 点击字段行 | 切换选中状态：选中则展开详情，再次点击收起详情 |
| 搜索字段 | 实时过滤，匹配 label 或 pos |
| 点击"🤖 填写" | 调用 AI 填写该字段，更新编辑器内容和列表状态 |
| 点击"👁 定位" | 发消息给 iframe 高亮编辑器中的对应字段 |
| KB 结果替换按钮 | 保留现状：在详情面板中显示知识库匹配结果及"⬇ 替换"按钮 |

#### 实现方案

在 `app.py` 的右侧面板区域：

```python
with col_right:
    # 搜索框保持现状不变
    search_query = st.text_input("🔍 搜索字段", ...)
    
    # 字段列表 — 两态设计
    st.markdown('<div class="field-list-container">', unsafe_allow_html=True)
    for i, field in enumerate(display_fields):
        pos = field.get("pos", "")
        label = field.get("label", pos)
        field_key = f"field_{pos}"
        
        # 状态指示器 + 标签（点击切换选中）
        is_selected = st.session_state.get(f"field_expanded_{pos}", i < 1)
        cols = st.columns([0.5, 9.5])
        with cols[0]:
            st.markdown("●" if is_selected else "○")
        with cols[1]:
            if st.button(label, key=f"sel_{pos}"):
                st.session_state[f"field_expanded_{pos}"] = not is_selected
                st.rerun()
        
        # 选中状态下展开详情
        if is_selected:
            st.caption(f"位置: {pos}")
            if field.get("context"):
                st.code(field["context"])
            # KB 结果（如果存在）
            if pos in kb_results:
                ...
            # 操作按钮
            st.button("🤖 填写此字段", key=f"ai_{pos}")
            st.button("👁 定位", key=f"hl_{pos}")
    st.markdown('</div>', unsafe_allow_html=True)
```

#### CSS 变更（`app.py` 的样式区域）

```css
.field-list-container {
    max-height: 780px;
    overflow-y: auto;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 6px;
    background: #FFFFFF;
}

.field-list-container .field-item {
    padding: 6px 8px;
    border-radius: 6px;
    cursor: pointer;
    transition: background 0.15s;
    margin-bottom: 2px;
}

.field-list-container .field-item:hover {
    background: #F0F9FF;
}

.field-list-container .field-item.active {
    background: #DBEAFE;
}

.field-list-container .field-detail {
    padding: 8px 8px 8px 24px;
    background: #FAFAFA;
    border-radius: 6px;
    margin: 2px 0 6px 0;
    border-left: 3px solid #93C5FD;
}
```

#### 涉及文件

- [app.py](app.py) — 替换 expander 循环为 st.button + CSS 可滚动容器
- 无需修改 survey_editor.py、editor_templates.py

---

## 问题 2：全屏编辑器模式

### 目标

- 用户可通过按钮切换到全屏编辑器，独占整个页面
- 不显示侧边栏、不显示聊天区
- 左右分栏布局，编辑器与字段列表等高，充分使用窗口空间
- 通过 `st.query_params` 实现模式切换

### 详细设计

#### 模式切换流程

```
┌─ 普通模式 ─────────────────────────────────┐
│  侧边栏 | 聊天区 + 编辑器                   │
│          | [📝 调查表编辑器 → 全屏模式]      │
└────────────────────────────────────────────┘
       ↓ 点击"全屏模式"按钮
       ↓ st.query_params["mode"] = "full_editor"
       ↓ st.rerun()
┌─ 全屏编辑器模式 ────────────────────────────┐
│  [← 退出全屏]  供应商: [下拉]              │
│  ┌──── 编辑器 ────┐┌─── 字段列表 ────────┐│
│  │                ││                    ││
│  │  Quill.js      ││  可滚动字段卡片     ││
│  │  iframe        ││                    ││
│  │                ││                    ││
│  └────────────────┘└────────────────────┘│
│  [🤖 AI 代填全部] [📥 下载文件]          │
└────────────────────────────────────────────┘
       ↓ 点击"退出全屏"
       ↓ st.query_params.pop("mode")
       ↓ st.rerun()
┌─ 普通模式 ─────────────────────────────────┐
│  ... (恢复原状)                             │
└────────────────────────────────────────────┘
```

#### 代码结构

在 `app.py` 中，侧边栏渲染之前添加模式检测：

```python
# app.py 开头，st.set_page_config 之后，侧边栏之前

def render_full_screen_editor():
    """全屏编辑器模式 - 独占页面，无侧边栏和聊天区。"""
    from modules.survey_editor import SurveyEditor
    
    # 标题栏 + 退出按钮
    col_top1, col_top2 = st.columns([6, 4])
    with col_top1:
        st.title("📝 调查表编辑器 - 全屏模式")
    with col_top2:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("← 退出全屏", use_container_width=True):
            del st.query_params["mode"]
            st.rerun()
    
    # 供应商选择
    supplier = st.selectbox("供应商", SUPPLIER_LIST, key="full_editor_supplier")
    
    # 文件上传
    survey_file = st.file_uploader("上传调查表", type=["docx", "xlsx", "xls"], 
                                   key="full_editor_uploader")
    
    # 如果已有 editor_data 则显示编辑器
    if st.session_state.get("editor_data"):
        editor_data = st.session_state.editor_data
        fields = editor_data["fields"]
        kb_results = editor_data["kb_results"]
        
        col_left, col_right = st.columns([6, 4])
        with col_left:
            components.html(editor_data["html"], height=780, scrolling=True)
        with col_right:
            # ... 字段列表（复用问题1的可滚动列表）...
    elif survey_file:
        # 加载中或空状态
        ...

# ── 入口 ──
if st.query_params.get("mode") == "full_editor":
    render_full_screen_editor()
    st.stop()

# ... 以下为原有的侧边栏和聊天区代码 ...
```

#### 数据共享

全屏模式复用 `session_state.editor_data`、`editor_ai_results`、`editor_final_path`，与嵌入式模式共享同一组数据。这样用户在嵌入式模式加载完调查表后，切换到全屏模式无需重新上传。

关键：`editor_data` 存储在 `st.session_state` 中是全局的，两种模式共享。

#### 退出全屏时的状态保留

- 退出全屏后 `editor_data` 仍在 `session_state` 中
- 普通模式的 "调查表编辑器" 按钮会检测到 `editor_data` 存在并显示编辑器
- 用户无感知地回到之前的编辑位置

#### 涉及文件

- [app.py](app.py) — 增加 `render_full_screen_editor()` 函数和模式检测逻辑
- [editor_templates.py](modules/editor_templates.py) — 可选的 CSS 微调，适应全屏布局
- 不修改 survey_editor.py 和 survey_filler.py

---

## 问题 3：移除检索结果展示

### 目标

- 用户发送问题后，只看到大模型的回答
- 不再显示 "检索到的源内容" 可展开区域

### 改动

删除 [app.py:952-962](app.py#L952-L962) 的以下代码段：

```python
# === 删除以下 11 行 ===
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
```

### 不涉及的变更

- `agent.py` 中 `last_retrieved_docs` 属性保留，内部逻辑不受影响
- 检索和 rerank 流程不变
- 仅在 UI 层移除展示

### 涉及文件

- [app.py](app.py) — 删除上述代码段

---

## 文件变更汇总

| 文件 | 变更类型 | 说明 |
|------|---------|------|
| `app.py` | 修改 | ① 字段列表改为固定高度可滚动容器 ② 新增全屏编辑器模式 ③ 删除检索结果展示 |
| `editor_templates.py` | 可选微调 | 全屏模式下的 CSS 适配 |
| `survey_editor.py` | 不变 | 逻辑复用现有方法 |
| `survey_filler.py` | 不变 | 逻辑复用现有方法 |
| `llm_field_detector.py` | 不变 | 无变更 |

## 无需处理的部分

- 调查表的加载、分析、AI 填充逻辑不变
- 文档转换器不变
- 字段检测逻辑不变
- 知识库搜索逻辑不变
- Quill 编辑器 JS 逻辑不变

## 风险和注意事项

1. **全屏模式状态共享**：`session_state` 在 Streamlit rerun 时保持，但需要注意用户先全屏后切换知识库可能导致 `editor_data` 失效。安全做法是检测到 `editor_data` 为 `None` 时显示文件上传界面而非空白。

2. **字段列表状态**：用户在嵌入式模式下展开了一些字段、又在全屏下展开另一些字段，两个模式共享 `field_expanded_xxx` 状态。如果有混淆，可以将全屏模式的状态 key 加上 `full_` 前缀隔离。

3. **st.button 的 key 冲突**：全屏模式和嵌入式模式可能使用相同 key 的 st.button，导致 Streamlit 的 widget key 冲突报错。需要确保全屏模式的所有 widget key 有独特前缀（如 `full_editor_`）。

4. **st.query_params 的 Streamlit 版本要求**：st.query_params 在 Streamlit 1.30.0+ 中稳定可用。当前项目未指定版本下限，需确认兼容性。

## 验收标准

1. 字段列表在滚动容器中展示，高度与编辑器一致，无溢出/截断
2. 点击字段行展开/收起详情
3. 全屏模式下无侧边栏，页面独占
4. 全屏模式和嵌入式模式可以互相切换，状态不丢失
5. 聊天回复底部不再显示知识库检索结果
6. 搜索框过滤正常
7. AI 填写、定位字段、下载文件等现有功能在全屏模式下正常运作
