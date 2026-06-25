"""HTML templates for OnlyOffice editor integration."""
import json
import os
import uuid

ONLYOFFICE_API_URL = "http://192.168.5.112:8080/web-apps/apps/api/documents/api.js"

def make_editor_html(server_url, stored_name, file_type, doc_key=None):
    if doc_key is None:
        doc_key = uuid.uuid4().hex
    file_url = server_url + "/onlyoffice/files/" + stored_name
    callback_url = server_url + "/onlyoffice/callback/" + stored_name
    oo_doc_type = "word" if file_type == "docx" else "cell"
    oo_file_type = file_type if file_type == "docx" else "xlsx"
    display_title = stored_name
    if "_" in stored_name:
        parts = stored_name.split("_", 1)
        if len(parts) > 1:
            display_title = parts[1]
    config = {
        "document": {
            "fileType": oo_file_type,
            "key": doc_key,
            "title": display_title,
            "url": file_url,
            "permissions": {
                "edit": True,
                "comment": True,
                "download": True,
                "print": True,
                "review": True,
            }
        },
        "documentType": oo_doc_type,
        "editorConfig": {
            "callbackUrl": callback_url,
            "lang": "zh-CN",
            "mode": "edit",
            "user": {"id": "streamlit-user", "name": "User"},
            "customization": {
                "autosave": True,
                "forcesave": False,
                "compactHeader": False,
                "toolbarNoTabs": False,
                "help": False,
                "hideRightMenu": False,
            }
        },
        "height": "100%",
        "width": "100%",
    }
    config_json = json.dumps(config)
    html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>OnlyOffice Editor</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
html, body { height: 100%; overflow: hidden; }
#placeholder { width: 100%; height: 100%; }
.loading-overlay {
    position: absolute; top: 0; left: 0; width: 100%; height: 100%;
    display: flex; align-items: center; justify-content: center;
    background: #F8FAFC; z-index: 999;
    font-family: -apple-system, BlinkMacSystemFont, sans-serif;
    font-size: 14px; color: #64748B;
}
.loading-overlay.hidden { display: none; }
.spinner {
    width: 24px; height: 24px; border: 2px solid #E2E8F0;
    border-top-color: #0369A1; border-radius: 50%;
    animation: spin 0.8s linear infinite; margin-right: 10px;
}
@keyframes spin { to { transform: rotate(360deg); } }
</style>
</head>
<body>
<div id="placeholder"></div>
<div class="loading-overlay" id="loading">
    <div class="spinner"></div>
    Loading editor...
</div>
<script src="__OO_API_URL__"></script>
<script>
(function() {
    var config = __OO_CONFIG__;
    function init() {
        if (typeof DocsAPI === 'undefined') {
            setTimeout(init, 200);
            return;
        }
        var editor = new DocsAPI.DocEditor('placeholder', config);
        editor.on('onReady', function() {
            document.getElementById('loading').classList.add('hidden');
        });
        editor.on('onError', function(err) {
            document.getElementById('loading').innerHTML =
                '<span style=color:#EF4444>Editor error: ' +
                (err ? (err.data || 'unknown') : 'unknown') + '</span>';
        });
        editor.on('onSave', function() {
            window.parent.postMessage({type: 'oo-saved'}, '*');
        });
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
</script>
</body>
</html>"""
    html = html.replace("__OO_API_URL__", ONLYOFFICE_API_URL)
    html = html.replace("__OO_CONFIG__", config_json)
    return html
