import json
import socket
from http.server import BaseHTTPRequestHandler


CONNECTION_ERRORS = (BrokenPipeError, ConnectionResetError, TimeoutError, socket.timeout)


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class HttpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def handle(self):
        try:
            super().handle()
        except CONNECTION_ERRORS:
            self.close_connection = True

    def read_settings(self, max_size=4096):
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size == 0:
                return {}
            if not 0 < size <= max_size:
                raise ValueError("Invalid settings size.")
            settings = json.loads(self.rfile.read(size))
            if not isinstance(settings, dict):
                raise ValueError("Invalid settings object.")
            return settings
        except (ValueError, UnicodeError) as error:
            message = "Invalid settings." if self.path == "/api/settings" else "Invalid stream settings."
            raise RequestError(400, message) from error

    def json_reply(self, status, payload):
        self.reply(status, json.dumps(payload).encode(), "application/json")

    def reply(self, status, body=b"", content_type=None, *, keep_alive=False):
        if (not keep_alive or "Transfer-Encoding" in self.headers or
                self.headers.get_all("Content-Length", ["0"]) != ["0"]):
            self.close_connection = True
        self.send_response(status)
        if self.close_connection:
            self.send_header("Connection", "close")
        if content_type:
            self.send_header("Content-Type", content_type)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
        )
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, *_):
        pass
