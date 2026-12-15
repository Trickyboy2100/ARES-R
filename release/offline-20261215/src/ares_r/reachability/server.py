"""Shared web routes and optional loopback-only server. No dispatcher or SDK."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import urlparse

from .analysis import analyze, catalog

ASSETS = {
    "/reachability": ("index.html", "text/html"),
    "/reachability/app.js": ("app.js", "application/javascript"),
    "/reachability/style.css": ("style.css", "text/css"),
}
LIMIT = BoundedSemaphore(2)


def send(handler, value, mime="application/json", status=200):
    data = (
        value
        if isinstance(value, bytes)
        else json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
    )
    handler.send_response(status)
    handler.send_header("Content-Type", mime + "; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'; object-src 'none'",
    )
    handler.end_headers()
    handler.wfile.write(data)


def serve(handler, path):
    try:
        if handler.command == "GET" and path in ASSETS:
            name, mime = ASSETS[path]
            return send(handler, Path(__file__).with_name(name).read_bytes(), mime)
        if handler.command == "GET" and path == "/api/reachability/catalog":
            return send(handler, catalog())
        if handler.command != "POST" or path != "/api/reachability/analyze":
            return send(handler, {"error": "未知分析接口"}, status=404)
        length = int(handler.headers.get("Content-Length", "0"))
        if not 0 < length <= 131072:
            return send(
                handler, {"error": "数据大小应在 1 至 128 KiB 以内"}, status=413
            )
        if handler.headers.get_content_type() != "application/json":
            return send(handler, {"error": "需要 JSON 数据"}, status=415)
        body = json.loads(handler.rfile.read(length))
        if not LIMIT.acquire(timeout=3):
            return send(handler, {"error": "分析繁忙，请稍后重试"}, status=503)
        try:
            result = analyze(body)
        finally:
            LIMIT.release()
        send(handler, result)
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        send(handler, {"error": str(exc)[:180]}, status=400)
    except (ConnectionResetError, BrokenPipeError):
        return


class OfflineHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlparse(self.path).path
        serve(self, "/reachability" if path == "/" else path)

    def do_POST(self):
        serve(self, urlparse(self.path).path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18791)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), OfflineHandler) as server:
        print(f"http://127.0.0.1:{server.server_port}/reachability", flush=True)
        server.serve_forever()
