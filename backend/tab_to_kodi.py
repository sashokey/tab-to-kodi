import argparse
import json
import re
import shutil
import signal
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

from capture_limits import NUMBER_RULES, capture_number, valid_number
from display import display_scale_at
from hls import MAX_MEDIA_BYTES, HlsLimitExceeded, PLAYLIST_NAME, SEGMENT_NAME
from kodi import KODI_NETWORKS, Kodi, local_kodi_host
from pipeline import HlsSettings, Stream
from preferences import DEFAULT_PATH, Preferences
from sessions import Busy, Ended, Sessions

ROOT = Path(__file__).resolve().parent
CONNECTION_ERRORS = (BrokenPipeError, ConnectionResetError, TimeoutError, socket.timeout)
MAX_CHUNK_BYTES = 24 * 1024 * 1024
IDLE_TIMEOUT_SECONDS = 30
FPS_ROUNDING_TOLERANCE = 0.0001
SESSION_ROUTE = re.compile(r"/api/session/([0-9a-f]{32})(?:/(data|play|stop|kodi))?")
HLS_ROUTE = re.compile(r"/hls/([0-9a-f]{32})/([^/]+)")
CHUNK_SIZE = re.compile(rb"[0-9a-fA-F]{1,16}")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/favicon.png": ("favicon.png", "image/png"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class AppServer(ThreadingHTTPServer):
    def __init__(self, port, ffmpeg, kodi, video_bitrate, preferences_path=DEFAULT_PATH):
        self.ffmpeg = ffmpeg
        self.kodi = kodi
        self.video_bitrate = video_bitrate
        self.preferences = Preferences(preferences_path)
        self.sessions = Sessions(self._start_stream, idle_seconds=IDLE_TIMEOUT_SECONDS)
        super().__init__(("0.0.0.0", port), Handler)

    def kodi_destination(self, options):
        try:
            host = local_kodi_host(options.get("kodiHost", self.kodi.host))
            port = capture_number(options, "kodiPort", self.kodi.port, "kodi-port")
        except ValueError as error:
            raise RequestError(400, str(error)) from error
        return Kodi(host, port)

    def _start_stream(self, options):
        kodi = self.kodi_destination(options)
        try:
            settings = HlsSettings.from_request(options, self.video_bitrate)
        except ValueError as error:
            raise RequestError(400, str(error)) from error
        return Stream(self.ffmpeg, settings, kodi, self.server_port)

    def service_actions(self):
        self.sessions.expire()

    def server_close(self):
        try:
            self.sessions.close()
        finally:
            super().server_close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def do_GET(self):
        self.dispatch(self.read_route)

    def do_HEAD(self):
        self.dispatch(self.read_route)

    def do_POST(self):
        self.dispatch(self.write_route)

    def do_PUT(self):
        self.dispatch(self.receive_hls)

    def dispatch(self, route):
        try:
            route()
        except RequestError as error:
            self.json_reply(error.status, {"error": str(error)})
        except Busy:
            self.json_reply(409, {"error": "A capture is already running. Stop it in its original tab."})
        except Ended:
            self.json_reply(404, {"error": "This capture has ended."})
        except CONNECTION_ERRORS:
            self.close_connection = True

    def read_route(self):
        media = HLS_ROUTE.fullmatch(self.path)
        if media:
            self.send_hls(*media.groups())
            return
        self.require_local_page()
        asset = STATIC.get(self.path)
        if asset:
            filename, content_type = asset
            self.reply(200, (ROOT / filename).read_bytes(), content_type)
            return
        if self.path == "/api/settings":
            try:
                preferences = self.server.preferences.read()
            except OSError as error:
                raise RequestError(500, "Could not read saved settings.") from error
            self.json_reply(200, {
                "videoBitsPerSecond": self.server.video_bitrate,
                "maxMediaBytes": MAX_MEDIA_BYTES,
                "maxChunkBytes": MAX_CHUNK_BYTES,
                "numberRules": NUMBER_RULES,
                "kodiRanges": [[int(net.network_address), int(net.broadcast_address)] for net in KODI_NETWORKS],
                "kodiHost": self.server.kodi.host,
                "kodiPort": self.server.kodi.port,
                "httpPort": self.server.server_port,
                "hls": HlsSettings().to_dict(),
                "preferences": preferences,
            })
            return
        session = SESSION_ROUTE.fullmatch(self.path)
        if session and session[2] is None:
            self.json_reply(200, self.server.sessions.get(session[1]).status())
            return
        if session and session[2] == "kodi":
            stream = self.server.sessions.get(session[1])
            try:
                playback = stream.kodi.telemetry(stream.playlist_path)
            except OSError:
                playback = None
            self.json_reply(200, {"playback": playback})
            return
        raise RequestError(404, "Not found.")

    def write_route(self):
        self.require_local_page()
        if self.path == "/api/kodi-display":
            self.reply_kodi_display()
            return
        if self.path == "/api/display-scale":
            point = self.read_settings()
            try:
                x, y = point.get("x"), point.get("y")
                if not all(type(v) is int and -(2**31) <= v < 2**31 for v in (x, y)):
                    raise ValueError("Invalid coordinates.")
                scale = display_scale_at(x, y)
            except ValueError as error:
                raise RequestError(400, "Invalid display coordinates.") from error
            except OSError as error:
                raise RequestError(503, "Could not read the display scale.") from error
            self.json_reply(200, {"scale": scale})
            return
        if self.path == "/api/settings":
            edit = self.read_settings(8192)
            try:
                self.server.preferences.update(edit.get("editor"), edit.get("revision"), edit.get("preferences"))
            except ValueError as error:
                raise RequestError(400, "Invalid settings.") from error
            except OSError as error:
                raise RequestError(500, "Could not save settings.") from error
            self.reply(204)
            return
        if self.path == "/api/session":
            options = self.read_settings()
            try:
                stream = self.server.sessions.start(options)
            except OSError as error:
                raise RequestError(500, "Could not start FFmpeg.") from error
            self.json_reply(201, {"id": stream.id})
            return
        match = SESSION_ROUTE.fullmatch(self.path)
        if not match or match[2] not in ("data", "play", "stop"):
            raise RequestError(404, "Not found.")
        stream_id, action = match.groups()
        if action == "stop":
            self.server.sessions.stop(stream_id)
            self.reply(204)
            return
        stream = self.server.sessions.get(stream_id)
        if action == "data":
            self.receive_chunk(stream)
            self.reply(204)
        else:
            self.play_stream(stream)
            self.reply(204)

    def reply_kodi_display(self):
        kodi = self.server.kodi_destination(self.read_settings())
        try:
            mode = kodi.display_mode()
        except OSError as error:
            raise RequestError(502, f"Kodi did not answer at {kodi.host}:{kodi.port}.") from error
        except ValueError as error:
            raise RequestError(502, str(error)) from error
        width, height, fps = mode["width"], mode["height"], mode["fps"]
        maximum_fps = NUMBER_RULES["fps"]["max"]
        if maximum_fps < fps <= maximum_fps + FPS_ROUNDING_TOLERANCE:
            fps = maximum_fps
        supported = (
            valid_number("max-width", width)
            and valid_number("max-height", height)
            and valid_number("fps", fps)
        )
        if not supported:
            raise RequestError(422, f"Kodi's display mode {width} × {height} at {fps:g} Hz is outside the capture limits.")
        self.json_reply(200, {"width": width, "height": height, "fps": fps})

    def require_local_page(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        if self.client_address[0] != "127.0.0.1" or host not in (
            f"127.0.0.1:{port}", f"localhost:{port}"
        ):
            raise RequestError(403, "Open the control page on the Mac at 127.0.0.1.")
        if self.command == "POST" and self.headers.get("Origin") != f"http://{host}":
            raise RequestError(403, "Invalid origin.")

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

    def receive_hls(self):
        self.require_local_page()
        match = HLS_ROUTE.fullmatch(self.path)
        if not match:
            raise RequestError(404, "Not found.")
        stream_id, filename = match.groups()
        if filename != PLAYLIST_NAME and not SEGMENT_NAME.fullmatch(filename):
            raise RequestError(404, "Not found.")
        stream = self.server.sessions.get(stream_id)
        try:
            stream.hls.receive(filename, self.read_hls_body)
        except HlsLimitExceeded as error:
            raise RequestError(413, str(error)) from error
        except FileNotFoundError as error:
            raise RequestError(404, "This capture has ended.") from error
        except ValueError as error:
            raise RequestError(400, str(error)) from error
        self.reply(204)

    def read_hls_body(self, reserve):
        encodings = self.headers.get_all("Transfer-Encoding", [])
        lengths = self.headers.get_all("Content-Length", [])
        body = BytesIO()
        if not lengths and [value.lower() for value in encodings] == ["chunked"]:
            self.read_hls_chunks(body, reserve)
        elif not encodings and len(lengths) == 1 and re.fullmatch(r"[0-9]{1,20}", lengths[0]):
            length = int(lengths[0])
            reserve(length)
            self.copy_hls_bytes(body, length)
        else:
            raise RequestError(400, "Invalid HLS upload framing.")
        return body.getvalue()

    def read_hls_chunks(self, body, reserve):
        while True:
            header = self.rfile.readline(128)
            size = header[:-2].split(b";", 1)[0]
            if not header.endswith(b"\r\n") or not CHUNK_SIZE.fullmatch(size):
                raise RequestError(400, "Invalid HLS chunk size.")
            length = int(size, 16)
            reserve(body.tell() + length)
            self.copy_hls_bytes(body, length)
            if self.rfile.read(2) != b"\r\n":
                raise RequestError(400, "Incomplete HLS chunk.")
            if not length:
                return

    def copy_hls_bytes(self, body, length):
        while length:
            data = self.rfile.read(min(length, 64 * 1024))
            if not data:
                raise RequestError(400, "Incomplete HLS upload.")
            body.write(data)
            length -= len(data)

    def send_hls(self, stream_id, filename):
        stream = self.server.sessions.get(stream_id)
        peer = self.client_address[0]
        if peer not in ("127.0.0.1", stream.kodi.host):
            raise RequestError(403, "HLS is available to Kodi.")
        if filename == PLAYLIST_NAME:
            content_type = "application/vnd.apple.mpegurl"
        elif SEGMENT_NAME.fullmatch(filename):
            content_type = "video/mp2t"
        else:
            raise RequestError(404, "Not found.")
        count_segment = self.command == "GET" and peer == stream.kodi.host and filename != PLAYLIST_NAME
        try:
            with stream.hls.read(filename) as body:
                self.reply(200, body, content_type, keep_alive=True)
        except FileNotFoundError as error:
            if count_segment:
                stream.telemetry.record(missingSegments=1)
            raise RequestError(404, "This segment is not available.") from error
        except CONNECTION_ERRORS:
            if count_segment:
                stream.telemetry.record(interruptedSegments=1)
            raise
        if count_segment:
            stream.telemetry.record(segmentsServed=1, bytesServed=len(body))

    def receive_chunk(self, stream):
        try:
            size = int(self.headers["Content-Length"])
        except (TypeError, ValueError) as error:
            stream.telemetry.record(uploadErrors=1)
            raise RequestError(411, "Invalid chunk size.") from error
        if not 0 < size <= MAX_CHUNK_BYTES:
            stream.telemetry.record(uploadErrors=1)
            raise RequestError(413, "The capture chunk is too large or empty.")
        data = self.rfile.read(size)
        if len(data) != size:
            stream.telemetry.record(uploadErrors=1)
            raise RequestError(400, "The capture chunk was incomplete.")
        try:
            stream.upload(data)
        except (BrokenPipeError, ValueError) as error:
            stream.telemetry.record(uploadErrors=1)
            detail = stream.process_error() or "The HLS process stopped receiving video."
            raise RequestError(503, detail) from error

    def play_stream(self, stream):
        error = stream.process_error()
        if error:
            raise RequestError(503, error)
        if not stream.has_start_buffer():
            raise RequestError(409, "Waiting for enough HLS video to start.")
        try:
            stream.play()
        except RuntimeError as error:
            raise RequestError(502, str(error)) from error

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


def options():
    parser = argparse.ArgumentParser(description="Share a Chrome tab with Kodi over HLS.")
    parser.add_argument("--port", type=int, default=8090, help="Local web and HLS port (default: 8090)")
    parser.add_argument("--kodi-host", help="Local IPv4 address for Kodi")
    parser.add_argument("--kodi-port", type=int, default=9090, help="Kodi JSON-RPC TCP port (default: 9090)")
    parser.add_argument("--ffmpeg", help="Path to the externally installed FFmpeg")
    parser.add_argument("--video-mbps", type=int, default=20, help="Video bitrate goal (default: 20)")
    parser.add_argument("--settings-file", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()
    if args.kodi_host is not None:
        try:
            args.kodi_host = local_kodi_host(args.kodi_host)
        except ValueError as error:
            parser.error(str(error))
    if not 0 <= args.port <= 65535 or not valid_number("kodi-port", args.kodi_port):
        parser.error("Ports must be in range 1–65535 (0 selects a free local port).")
    if not valid_number("video-mbps", args.video_mbps):
        parser.error("Video bitrate must be between 1 and 100 Mbps.")
    return args


def interrupt(*_):
    raise KeyboardInterrupt


def startup_reply(**fields):
    print(json.dumps(fields), flush=True)


def main():
    args = options()
    if sys.version_info < (3, 9):
        startup_reply(error="Python 3.9 or later is required.")
        return 1
    ffmpeg = shutil.which(args.ffmpeg or "ffmpeg")
    if not ffmpeg:
        startup_reply(error="FFmpeg was not found. Install FFmpeg and reopen Tab to Kodi.")
        return 1
    kodi = Kodi(str(args.kodi_host or ""), args.kodi_port)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        with AppServer(args.port, ffmpeg, kodi, args.video_mbps * 1_000_000, args.settings_file) as app:
            startup_reply(url=f"http://127.0.0.1:{app.server_port}/")
            app.serve_forever()
    except KeyboardInterrupt:
        return 0
    except OSError as error:
        startup_reply(error=f"Could not start the local server: {error.strerror or type(error).__name__}.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
