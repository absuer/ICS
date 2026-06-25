"""OnlyOffice companion HTTP server."""
import json
import logging
import os
import socket
import threading
import time
import uuid
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, unquote

logger = logging.getLogger("intelligent-cs.onlyoffice_server")
_server_instance = None
_server_lock = threading.Lock()
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ONLYOFFICE_DIR = os.path.join(os.path.dirname(BASE_DIR), "data", "onlyoffice")

_cached_ip = None

def _get_local_ip():
    global _cached_ip
    if _cached_ip is not None:
        return _cached_ip
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2)
        s.connect(("192.168.5.112", 8080))
        ip = s.getsockname()[0]
        s.close()
        _cached_ip = ip
        return ip
    except Exception:
        _cached_ip = "127.0.0.1"
        return _cached_ip

class OnlyOfficeHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        logger.info("OO: " + format % args)
    def _send_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors()
        self.end_headers()
    def do_GET(self):
        p = urlparse(self.path)
        path = unquote(p.path)
        if path.startswith("/onlyoffice/files/"):
            fn = path[len("/onlyoffice/files/"):].lstrip("/")
            fp = os.path.join(ONLYOFFICE_DIR, fn)
            if not os.path.isfile(fp):
                self.send_error(404)
                return
            self.send_response(200)
            self._send_cors()
            ct = "application/octet-stream"
            if fn.endswith(".docx"):
                ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            elif fn.endswith(".xlsx") or fn.endswith(".xls"):
                ct = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            self.send_header("Content-Type", ct)
            self.end_headers()
            with open(fp, "rb") as fh:
                self.wfile.write(fh.read())
            return
        if path == "/onlyoffice/status":
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok"}).encode())
            return
        self.send_error(404)
    def do_POST(self):
        p = urlparse(self.path)
        path = unquote(p.path)
        if path.startswith("/onlyoffice/callback/"):
            fn = path[len("/onlyoffice/callback/"):].lstrip("/")
            cl = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(cl) if cl else b""
            fp = os.path.join(ONLYOFFICE_DIR, fn)
            try:
                cb = json.loads(body) if body else {}
            except json.JSONDecodeError:
                if body and len(body) > 100:
                    with open(fp, "wb") as fh:
                        fh.write(body)
                    logger.info("Saved (direct): %s (%d)", fn, len(body))
            else:
                st = cb.get("status", 0)
                if st == 2 and "url" in cb:
                    import urllib.request
                    try:
                        with urllib.request.urlopen(cb["url"]) as r:
                            with open(fp, "wb") as fh:
                                fh.write(r.read())
                        logger.info("Downloaded: %s", fn)
                    except Exception as e:
                        logger.error("Download fail: %s", e)
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": 0}).encode())
            return
        self.send_error(404)

def _run_server(port):
    global _server_instance
    server = HTTPServer(("0.0.0.0", port), OnlyOfficeHandler)
    _server_instance = server
    logger.info("OO server on port %d", port)
    server.serve_forever()

def get_server_url(port=8889):
    return "http://" + _get_local_ip() + ":" + str(port)

def ensure_server(port=8889):
    global _server_instance
    with _server_lock:
        if _server_instance is not None:
            return get_server_url(port)
        os.makedirs(ONLYOFFICE_DIR, exist_ok=True)
        t = threading.Thread(target=_run_server, args=(port,), daemon=True)
        t.start()
        for _ in range(20):
            if _server_instance is not None:
                break
            time.sleep(0.05)
        return get_server_url(port)

def save_for_editing(file_data, filename):
    os.makedirs(ONLYOFFICE_DIR, exist_ok=True)
    uid = uuid.uuid4().hex[:8]
    sn = uid + "_" + filename
    fp = os.path.join(ONLYOFFICE_DIR, sn)
    with open(fp, "wb") as fh:
        fh.write(file_data)
    logger.info("Saved: %s (%d)", sn, len(file_data))
    return sn

def get_edited_path(stored_name):
    return os.path.join(ONLYOFFICE_DIR, stored_name)
