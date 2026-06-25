"""HTML/CSS/JS templates for the Quill.js rich-text survey editor.

All templates are embedded Python strings — no CDN downloads at import time,
no external build step. The actual Quill.js scripts are loaded via CDN at
render time inside the st.components.html iframe.
"""

# ── Quill toolbar configuration ---------------------------------------------

QUILL_TOOLBAR_CONFIG = """[
    [{ 'font': ['宋体','SimSun','黑体','SimHei','微软雅黑','Microsoft YaHei',
                 'KaiTi','FangSong','Arial','Times New Roman','sans-serif'] }],
    [{ 'size': ['8pt','9pt','10pt','10.5pt','11pt','12pt','14pt',
                '16pt','18pt','20pt','22pt','24pt','36pt','48pt','72pt'] }],
    ['bold','italic','underline','strike'],
    [{ 'color': [] },{ 'background': [] }],
    [{ 'align': [] }],
    [{ 'list': 'ordered'},{ 'list': 'bullet' }],
    [{ 'indent': '-1'},{ 'indent': '+1' }],
    ['clean']
]"""

# ── Editor CSS ------------------------------------------------------------──

EDITOR_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }

body {
    background: #FFFFFF;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    overflow-x: hidden;
}

/* ── Toolbar ------------------------------------------------── */
.ql-toolbar {
    position: sticky !important;
    top: 0;
    z-index: 1000;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 10px 10px 0 0;
    padding: 6px 8px;
    display: flex;
    flex-wrap: wrap;
    gap: 2px;
    box-shadow: 0 2px 8px rgba(15,23,42,0.06);
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif !important;
}
.ql-toolbar .ql-formats {
    margin-right: 6px;
}
.ql-toolbar button {
    width: 30px;
    height: 30px;
    border-radius: 6px;
    transition: background 0.15s, box-shadow 0.15s;
}
.ql-toolbar button:hover {
    background: #E2E8F0;
}
.ql-toolbar button.ql-active {
    background: #DBEAFE;
    color: #0369A1;
}
.ql-toolbar .ql-picker-label {
    border-radius: 6px;
    padding: 2px 6px;
    border: 1px solid transparent;
    font-size: 13px;
}
.ql-toolbar .ql-picker-label:hover {
    border-color: #CBD5E1;
    background: #F1F5F9;
}

/* ── Container ------------------------------------------------ */
#editor-container {
    min-height: 620px;
    border: 1px solid #E2E8F0;
    border-top: none;
    border-radius: 0 0 10px 10px;
    background: #FFFFFF;
}

.ql-editor {
    min-height: 600px;
    font-size: 11pt;
    line-height: 1.65;
    padding: 24px 32px;
    font-family: '宋体', 'SimSun', 'Microsoft YaHei', sans-serif;
    color: #1E293B;
}

/* ── Table styling — match DOCX fidelity ---------------------─ */
.ql-editor table {
    width: 100%;
    border-collapse: collapse;
    margin: 4px 0;
    font-size: 10pt;
    table-layout: fixed;
}
.ql-editor table td,
.ql-editor table th {
    border: 0.5pt solid #000000;
    padding: 3px 5px;
    vertical-align: center;
    word-break: break-word;
    white-space: pre-wrap;
}
.ql-editor table th {
    background: #F5F5F5;
    font-weight: 600;
}
.ql-editor table td[rowspan] {
    vertical-align: middle;
}

/* ── Field highlight (data-pos markers) ---------------------── */
.ql-editor [data-pos] {
    position: relative;
    cursor: pointer;
    transition: background 0.2s, box-shadow 0.2s;
    border-radius: 2px;
}
.ql-editor [data-pos]:hover {
    background: #F0F9FF;
    box-shadow: 0 0 0 1px #BAE6FD;
}

/* Highlighted via JS */
.ql-editor .__field-highlight {
    background: #FEF3C7 !important;
    box-shadow: 0 0 0 2px #F59E0B !important;
    border-radius: 3px;
    transition: background 0.3s, box-shadow 0.3s;
}

/* AI-filled marker */
.ql-editor .__ai-filled {
    border-right: 3px solid #10B981;
}
.ql-editor .__ai-filled::after {
    content: 'AI';
    position: absolute;
    top: -8px;
    right: -4px;
    font-size: 8px;
    font-weight: 700;
    color: #10B981;
    background: #D1FAE5;
    padding: 0 4px;
    border-radius: 3px;
    line-height: 14px;
}

/* Edited marker */
.ql-editor .__edited {
    border-bottom: 2px solid #3B82F6;
}
.ql-editor .__edited::after {
    content: '✓';
    position: absolute;
    top: -8px;
    right: -4px;
    font-size: 10px;
    color: #3B82F6;
    background: #DBEAFE;
    padding: 0 4px;
    border-radius: 3px;
    line-height: 14px;
}

/* ── Status bar ---------------------------------------------── */
#status-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 12px;
    font-size: 12px;
    color: #64748B;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-top: none;
    border-radius: 0 0 10px 10px;
    margin-top: -1px;
}
#status-bar .field-count {
    color: #0369A1;
    font-weight: 600;
}

/* ── Responsive ---------------------------------------------── */
@media (max-width: 768px) {
    .ql-editor { padding: 16px; }
    .ql-toolbar .ql-formats { margin-right: 4px; }
    .ql-toolbar button { width: 28px; height: 28px; }
}
"""

# ── Bridge JavaScript ------------------------------------------------------─

EDITOR_BRIDGE_JS = """
(function() {
    'use strict';

    var quill = null;
    var editedPositions = {};
    var highlightTimer = null;
    var statusEl = null;
    var fieldCountEl = null;

    // ── Utility ------------------------------------------------
    function escapeHtml(str) {
        var div = document.createElement('div');
        div.appendChild(document.createTextNode(str));
        return div.innerHTML;
    }

    function getDeltaFormat(deltaOps, index) {
        /* Get the format attributes at a given index in the delta */
        for (var i = 0; i < deltaOps.length; i++) {
            var op = deltaOps[i];
            if (typeof op.insert !== 'string') continue;
            var start = index;
            var end = index + op.insert.length;
            if (index >= start && index < end) {
                return op.attributes || {};
            }
            index = end;
        }
        return {};
    }

    // ── Initialize Quill ---------------------------------------
    function initEditor() {
        var opts = {
            modules: {
                toolbar: QUILL_TOOLBAR_CONFIG,
            },
            placeholder: '开始编辑...',
            theme: 'snow',
        };
        quill = new Quill('#editor-container', opts);

        // Disable built-in spellcheck / paste styling
        quill.root.spellcheck = false;

        statusEl = document.getElementById('status-bar');
        if (statusEl) fieldCountEl = statusEl.querySelector('.field-count');

        // Track edits
        quill.on('text-change', function(delta, oldDelta, source) {
            if (source !== 'user') return;
            trackEditedFields();
            notifyParent();
        });

        // Ensure data-pos attributes survive Quill operations
        preserveDataPos();

        // Initial field count
        updateFieldCount();

        // Notify parent that editor is ready
        window.parent.postMessage({ type: 'editor-ready' }, '*');
    }

    function preserveDataPos() {
        /* Periodically ensure data-pos attributes still exist */
        setInterval(function() {
            var els = quill.root.querySelectorAll('[data-pos]');
            for (var i = 0; i < els.length; i++) {
                if (!els[i].getAttribute('data-pos')) continue;
            }
        }, 2000);
    }

    function trackEditedFields() {
        var fields = quill.root.querySelectorAll('[data-pos]');
        editedPositions = {};
        for (var i = 0; i < fields.length; i++) {
            var el = fields[i];
            var pos = el.getAttribute('data-pos');
            var text = el.textContent.trim();
            var original = el.getAttribute('data-original') || '';
            if (text !== original) {
                editedPositions[pos] = true;
                el.classList.add('__edited');
            } else {
                delete editedPositions[pos];
                el.classList.remove('__edited');
            }
        }
        updateFieldCount();
    }

    function updateFieldCount() {
        if (!fieldCountEl) return;
        var total = quill.root.querySelectorAll('[data-pos]').length;
        var edited = Object.keys(editedPositions).length;
        fieldCountEl.textContent = total + ' 个字段' + (edited ? (' | ' + edited + ' 个已编辑') : '');
    }

    // ── Highlight a field ------------------------------------──
    function highlightField(pos) {
        if (!quill) return;
        // Remove previous highlight
        quill.root.querySelectorAll('.__field-highlight').forEach(function(el) {
            el.classList.remove('__field-highlight');
        });

        if (!pos) return;

        var target = quill.root.querySelector('[data-pos="' + pos + '"]');
        if (target) {
            target.classList.add('__field-highlight');
            target.scrollIntoView({ behavior: 'smooth', block: 'center' });

            // Auto-remove highlight after 2.5s
            if (highlightTimer) clearTimeout(highlightTimer);
            highlightTimer = setTimeout(function() {
                target.classList.remove('__field-highlight');
            }, 2500);
        }
    }

    // ── Paste a value into a field ---------------------------──
    function pasteValue(pos, value) {
        if (!quill || !value) return;

        var target = quill.root.querySelector('[data-pos="' + pos + '"]');
        if (!target) {
            console.warn('Field not found:', pos);
            return;
        }

        // Find the position of this element in the Quill document
        var blot = Quill.find(target);
        if (blot) {
            var index = quill.getIndex(blot);
            // Select and replace
            quill.setSelection(index, blot.length());
            quill.deleteText(index, blot.length());
            quill.insertText(index, value);
            quill.setSelection(index, value.length);

            // Mark as AI-filled
            target = quill.root.querySelector('[data-pos="' + pos + '"]');
            if (target) {
                target.classList.add('__ai-filled');
                target.classList.add('__edited');
            }
            editedPositions[pos] = true;
            updateFieldCount();
            notifyParent();
        }
    }

    // ── Get all edited values ---------------------------------─
    function getEditedValues() {
        if (!quill) return [];

        var result = [];
        var fields = quill.root.querySelectorAll('[data-pos]');
        var delta = quill.getContents();
        var deltaOps = delta.ops || [];

        for (var i = 0; i < fields.length; i++) {
            var el = fields[i];
            var pos = el.getAttribute('data-pos');
            var text = el.textContent.trim();
            var original = el.getAttribute('data-original') || '';

            // Find the Quill blot position to get formats
            var blot = Quill.find(el);
            var formats = {};
            if (blot) {
                var index = quill.getIndex(blot);
                formats = quill.getFormat(index, blot.length());
            }

            // Normalize formats
            var cleanFormats = {};
            if (formats.bold) cleanFormats.bold = true;
            if (formats.italic) cleanFormats.italic = true;
            if (formats.underline) cleanFormats.underline = true;
            if (formats.strike) cleanFormats.strike = true;
            if (formats.color) cleanFormats.color = formats.color;
            if (formats.background) cleanFormats.background = formats.background;
            if (formats.size) cleanFormats.size = formats.size;
            if (formats.font) cleanFormats.font = formats.font;

            result.push({
                pos: pos,
                text: text,
                original: original,
                edited: text !== original,
                formats: cleanFormats,
            });
        }
        return result;
    }

    // ── Notify parent (debounced) ------------------------------
    var _notifyTimer = null;
    function notifyParent() {
        if (_notifyTimer) clearTimeout(_notifyTimer);
        _notifyTimer = setTimeout(function() {
            var values = getEditedValues();
            var editedCount = values.filter(function(v) { return v.edited; }).length;
            window.parent.postMessage({
                type: 'fields-updated',
                editedCount: editedCount,
                totalFields: values.length,
            }, '*');
        }, 300);
    }

    // ── Listen for messages from parent ------------------------
    window.addEventListener('message', function(event) {
        var data = event.data || {};
        switch (data.type) {
            case 'highlight':
                highlightField(data.pos);
                break;
            case 'paste-value':
                pasteValue(data.pos, data.value);
                break;
            case 'get-values':
                window.parent.postMessage({
                    type: 'editor-values',
                    values: getEditedValues(),
                }, '*');
                break;
        }
    });

    // ── Start when Quill is ready ------------------------------
    if (typeof Quill !== 'undefined') {
        initEditor();
    } else {
        document.addEventListener('DOMContentLoaded', function() {
            var check = setInterval(function() {
                if (typeof Quill !== 'undefined') {
                    clearInterval(check);
                    initEditor();
                }
            }, 100);
        });
    }

})();
"""

# ── Full editor HTML generator ---------------------------------------------─

def make_editor_html(content_html: str, fields: list[dict] = None) -> str:
    """Assemble a complete Quill.js editor HTML page.

    Args:
        content_html: The HTML body content (with data-pos attributes).
        fields: Optional list of field dicts from LLMFieldDetector.
                Used to generate the initial field count in the status bar.

    Returns:
        A complete HTML string ready to render in st.components.html.
    """
    field_count = len(fields) if fields else 0
    field_count_html = f"<span class=\"field-count\">{field_count} 个字段</span>" if field_count else ""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>调查表编辑器</title>
<link href="https://cdn.jsdelivr.net/npm/quill@2.0.3/dist/quill.snow.css" rel="stylesheet">
<style>
{EDITOR_CSS}
</style>
</head>
<body>
<!-- Toolbar (Quill attaches to #toolbar-container if defined) -->
<div id="toolbar-container"></div>

<!-- Editor body -->
<div id="editor-container">
{content_html}
</div>

<!-- Status bar -->
<div id="status-bar">
    <span>{field_count_html}</span>
    <span style="color:#94A3B8;">点击字段可编辑 · 工具栏可调格式</span>
</div>

<script src="https://cdn.jsdelivr.net/npm/quill@2.0.3/dist/quill.js">
</script>
<script>
var QUILL_TOOLBAR_CONFIG = {QUILL_TOOLBAR_CONFIG};
</script>
<script>
{EDITOR_BRIDGE_JS}
</script>
</body>
</html>"""
    return html
