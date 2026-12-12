import argparse
import json
import re
import shutil
import signal
import socket
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

from capture_limits import MAX_QUEUE_BYTES, NUMBER_RULES, capture_number, valid_number
from display import display_scale_at
from http_transport import HttpHandler, RequestError
from media_http import HlsUpload, MAX_CHUNK_BYTES, receive_chunk, send_hls
from kodi import KODI_NETWORKS, Kodi, local_kodi_host
from pipeline import Buffering, HlsSettings, Stream, StreamFailed
from preferences import DEFAULT_PATH, Preferences
from sessions import Busy, Ended, Sessions

ROOT = Path(__file__).resolve().parent
IDLE_TIMEOUT_SECONDS = 30
FPS_ROUNDING_TOLERANCE = 0.0001
SESSION_ROUTE = re.compile(r"/api/session/([0-9a-f]{32})(?:/(data|play|stop|kodi))?")
HLS_ROUTE = re.compile(r"/hls/([0-9a-f]{32})/([^/]+)")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/favicon.png": ("favicon.png", "image/png"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


class AppServer(ThreadingHTTPServer):
    request_queue_size = socket.SOMAXCONN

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

    def stream_options(self, options):
        kodi = self.kodi_destination(options)
        try:
            settings = HlsSettings.from_request(options, self.video_bitrate)
        except ValueError as error:
            raise RequestError(400, str(error)) from error
        return settings, kodi

    def _start_stream(self, options):
        settings, kodi = self.stream_options(options)
        return Stream(self.ffmpeg, settings, kodi, self.server_port)

    def service_actions(self):
        self.sessions.expire(lambda finish: Thread(target=finish).start())

    def run(self):
        stopped = Event()

        def listen():
            try:
                self.serve_forever(poll_interval=0.1)
            finally:
                stopped.set()

        listener = Thread(target=listen)
        listener.start()
        try:
            startup_reply(url=f"http://127.0.0.1:{self.server_port}/")
            stopped.wait()
        finally:
            self.shutdown()
            listener.join()

    def shutdown(self):
        try:
            self.sessions.close()
        finally:
            super().shutdown()

    def server_close(self):
        try:
            self.sessions.close()
        finally:
            super().server_close()


class Handler(HttpHandler):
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

    def read_route(self):
        media = HLS_ROUTE.fullmatch(self.path)
        if media:
            stream = self.server.sessions.get(media[1])
            send_hls(stream, media[2], self.client_address[0], self.command, self.reply)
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
                "maxChunkBytes": MAX_CHUNK_BYTES,
                "maxQueueBytes": MAX_QUEUE_BYTES,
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
            self.json_reply(200, {"playback": stream.playback()})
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
        if self.path == "/api/session/check":
            self.server.stream_options(self.read_settings())
            self.server.sessions.check_available()
            self.reply(204)
            return
        if self.path == "/api/session":
            options = self.read_settings()
            try:
                stream = self.server.sessions.start(options)
            except OSError as error:
                raise RequestError(500, "Could not start FFmpeg.") from error
            try:
                self.json_reply(201, {"id": stream.id})
            except OSError:
                self.server.sessions.stop(stream.id)
                raise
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
            receive_chunk(stream, self.headers, self.rfile)
            self.reply(204, body_consumed=True)
            return
        try:
            stream.play()
        except Buffering as error:
            raise RequestError(409, str(error)) from error
        except StreamFailed as error:
            raise RequestError(503, str(error)) from error
        except RuntimeError as error:
            raise RequestError(502, str(error)) from error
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
        name = host.partition(":")[0]
        if self.client_address[0] != "127.0.0.1" or name not in ("127.0.0.1", "localhost"):
            raise RequestError(403, "Open the control page on the Mac at 127.0.0.1.")
        authorities = {f"{name}:{port}"}
        if port == 80:
            authorities.add(name)
        if host not in authorities:
            raise RequestError(403, "Invalid local port.")
        if self.command == "POST" and self.headers.get("Origin") not in {f"http://{value}" for value in authorities}:
            raise RequestError(403, "Invalid origin.")

    def receive_hls(self):
        self.require_local_page()
        match = HLS_ROUTE.fullmatch(self.path)
        if not match:
            raise RequestError(404, "Not found.")
        stream_id, filename = match.groups()
        stream = self.server.sessions.get_for_hls(stream_id)
        HlsUpload(self.headers, self.rfile).receive(stream.hls, filename)
        self.reply(204)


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
            app.run()
    except KeyboardInterrupt:
        return 0
    except OSError as error:
        startup_reply(error=f"Could not start the local server: {error.strerror or type(error).__name__}.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
