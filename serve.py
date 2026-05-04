#!/usr/bin/env python3
from http.server import HTTPServer, SimpleHTTPRequestHandler, test
from urllib.parse import urlparse, parse_qs
from urllib.request import urlopen, Request
from urllib.error import URLError


class CORSRequestHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        SimpleHTTPRequestHandler.end_headers(self)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/proxy":
            self._handle_proxy(parsed)
        else:
            super().do_GET()

    def _handle_proxy(self, parsed):
        params = parse_qs(parsed.query)
        target_url = params.get("url", [None])[0]
        if not target_url:
            self.send_error(400, "Missing 'url' parameter")
            return

        # Only proxy http/https URLs
        target_parsed = urlparse(target_url)
        if target_parsed.scheme not in ("http", "https"):
            self.send_error(400, "Only http/https URLs supported")
            return

        try:
            req = Request(target_url, headers={"User-Agent": "TildagonEmulator/1.0"})
            with urlopen(req, timeout=10) as resp:
                data = resp.read()
                self.send_response(resp.status)
                content_type = resp.headers.get("Content-Type", "application/octet-stream")
                self.send_header("Content-Type", content_type)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(data)
        except URLError as e:
            self.send_error(502, f"Proxy error: {e.reason}")
        except Exception as e:
            self.send_error(502, f"Proxy error: {e}")


if __name__ == "__main__":
    test(CORSRequestHandler, HTTPServer, port=8000)
