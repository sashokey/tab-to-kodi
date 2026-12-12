import json
import socket
from http.server import BaseHTTPRequestHandler


CONNECTION_ERRORS = (BrokenPipeError, ConnectionResetError, TimeoutError, socket.timeout)


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def content_length(headers):
    lengths = headers.get_all("Content-Length", [])
    if "Transfer-Encoding" in headers or len(lengths) > 1:
        raise ValueError("Expected a single content length.")
    if not lengths:
        return None
    value = lengths[0].strip(" \t")
    if len(value) > 20 or not value.isascii() or not value.isdecimal():
        raise ValueError("Invalid content length.")
    return int(value)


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
            size = content_length(self.headers)
            if not size:
                return {}
            if size > max_size:
                raise ValueError("Invalid settings size.")
            data = self.rfile.read(size)
            if len(data) != size:
                raise ValueError("Incomplete settings.")
            settings = json.loads(data)
            if not isinstance(settings, dict):
                raise ValueError("Invalid settings object.")
            return settings
        except ValueError as error:
            message = "Invalid settings." if self.path == "/api/settings" else "Invalid stream settings."
            raise RequestError(400, message) from error

    def json_reply(self, status, payload):
        self.reply(status, json.dumps(payload).encode(), "application/json")

    def reply(self, status, body=b"", content_type=None, *, body_consumed=False):
        bodyless_read = (
            self.command in ("GET", "HEAD") and "Transfer-Encoding" not in self.headers
            and self.headers.get_all("Content-Length", ["0"]) == ["0"]
        )
        if status >= 400 or not (bodyless_read or body_consumed):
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
