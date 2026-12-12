import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from urllib.parse import urlsplit

BACKEND = Path(os.environ.get("TAB_TO_KODI_BACKEND", Path(__file__).resolve().parents[1] / "backend"))
APP = BACKEND / "tab_to_kodi.py"


class MockKodi(BaseRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        while True:
            message = self.read_request()
            if message is None:
                return
            self.send_reply(message)

    def read_request(self):
        data = bytearray()
        while len(data) < 4096:
            more = self.request.recv(4096 - len(data))
            if not more:
                return
            data.extend(more)
            try:
                return json.loads(data)
            except json.JSONDecodeError:
                continue

    def send_reply(self, message):
        self.server.requests.append(message)
        reply = {"jsonrpc": "2.0", "id": message["id"]}
        method = message["method"]
        if method == "Player.Open":
            if len(self.server.requests) == 1:
                reply["error"] = {"code": -32603, "message": "Test refusal"}
            else:
                self.server.player_file = message["params"]["item"]["file"]
                reply["result"] = "OK"
        elif method == "Player.GetItem":
            reply["result"] = {"item": {"file": self.server.player_file}}
        elif method == "Player.GetProperties":
            reply["result"] = {"speed": 1, "cachepercentage": 100}
        elif method == "XBMC.GetInfoLabels":
            reply["result"] = {"Player.Process(videofps)": "10.000"}
        self.request.sendall(json.dumps(reply).encode())


def video_hashes(file):
    output = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(file), "-map", "0:v:0", "-f", "framemd5", "-"],
        text=True,
        timeout=10,
    )
    return [line.rsplit(",", 1)[1].strip() for line in output.splitlines() if not line.startswith("#")]


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(APP.is_file(), "The prototype entry point does not exist")
        kodi = ThreadingTCPServer(("127.0.0.1", 0), MockKodi)
        kodi.requests = []
        kodi.player_file = ""
        self.kodi = kodi
        self.addCleanup(kodi.server_close)
        worker = threading.Thread(target=kodi.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(kodi.shutdown)
        app_temp = tempfile.TemporaryDirectory()
        self.addCleanup(app_temp.cleanup)
        self.app_temp = Path(app_temp.name)
        command = [
            sys.executable, "-B", str(APP), "--port", "0",
            "--kodi-host", "127.0.0.1", "--kodi-port", str(kodi.server_address[1]),
            "--settings-file", str(self.app_temp / "settings.json"),
        ]
        env = {
            **os.environ,
            "TMPDIR": app_temp.name,
            "http_proxy": f"http://127.0.0.1:{kodi.server_address[1]}",
            "no_proxy": "",
        }
        self.app = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        self.addCleanup(self.close_app)
        message = json.loads(self.app.stdout.readline())
        address = urlsplit(message["url"])
        self.assertEqual((address.scheme, address.hostname), ("http", "127.0.0.1"))
        self.origin = message["url"].rstrip("/")
        self.port = address.port

    def close_app(self):
        self.app.terminate()
        try:
            self.app.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            self.app.kill()
            self.app.communicate()

    def request(self, method, path, body=None, origin=None):
        headers = {}
        if method == "POST":
            headers["Origin"] = self.origin if origin is None else origin
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_control_rejects_a_foreign_origin(self):
        status, _ = self.request("POST", "/api/session", b"", origin="https://elsewhere.invalid")
        self.assertEqual(status, 403)

    def test_stream_copy_and_kodi_retry(self):
        status, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b">Start</button>", page)
        icon_status, icon = self.request("GET", "/favicon.png")
        self.assertEqual(icon_status, 200)
        self.assertEqual(icon[:8], b"\x89PNG\r\n\x1a\n")
        _, settings = self.request("GET", "/api/settings")
        self.assertEqual(json.loads(settings)["videoBitsPerSecond"], 20_000_000)
        status, _ = self.request("POST", "/api/session", b'{"startBufferSeconds":99,"playlistSize":3}')
        self.assertEqual(status, 400)
        launch = {"kodiHost": "127.0.0.1", "kodiPort": self.kodi.server_address[1],
                  "segmentSeconds": 1.8, "playlistSize": 3, "startBufferSeconds": 5}
        status, response = self.request("POST", "/api/session", json.dumps(launch).encode())
        self.assertEqual(status, 201)
        session = json.loads(response)["id"]
        path = "/api/session/" + session
        self.assertEqual(self.request("POST", "/api/session", b"")[0], 409)
        self.assertEqual(self.request("POST", path + "/play", b"")[0], 409)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "capture.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10",
                 "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                 "-t", "18", "-c:v", "libx264", "-threads:v", "1", "-g", "10",
                 "-sc_threshold", "0", "-c:a", "aac",
                 "-movflags", "frag_keyframe+empty_moov+default_base_moof", str(source)],
                check=True, timeout=10,
            )
            with source.open("rb") as media:
                for part in iter(lambda: media.read(4096), b""):
                    status, detail = self.request("POST", path + "/data", part)
                    self.assertEqual(status, 204, detail)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                _, body = self.request("GET", path)
                state = json.loads(body)
                if state["ready"] and state["latest"] and int(state["latest"]["segment"][8:-3]) >= 7:
                    break
                self.assertIsNone(state["error"], state)
                time.sleep(0.1)
            else:
                self.fail(f"HLS did not become ready: {state}")
            self.assertEqual(list(self.app_temp.iterdir()), [], "The backend created named temporary files")
            self.assertGreater(state["averageMbps"], 0)
            self.assertEqual(state["transfer"]["ingestedBytes"], source.stat().st_size)
            self.assertEqual(state["latest"]["video"]["codec_name"], "h264")
            self.assertNotIn("level", state["latest"]["video"])
            self.assertEqual(state["latest"]["audio"]["codec_name"], "aac")
            self.assertGreater(state["latest"]["measuredFps"], 9)
            self.assertEqual(self.request("POST", path + "/play", b"")[0], 502)
            self.assertEqual(self.request("POST", path + "/play", b""), (204, b""))
            message = self.kodi.requests[-1]
            self.assertEqual(message["method"], "Player.Open")
            url = urlsplit(message["params"]["item"]["file"])
            self.assertEqual((url.hostname, url.port), ("127.0.0.1", self.port))
            status, body = self.request("GET", url.path)
            self.assertEqual(status, 200)
            self.assertEqual(self.request("HEAD", url.path), (200, b""))
            playlist = body.decode().splitlines()
            self.assertIn("#EXT-X-TARGETDURATION:4", playlist)
            self.assertGreaterEqual(sum(float(line[8:-1]) for line in playlist if line.startswith("#EXTINF:")), 12)
            self.assertNotIn("#EXT-X-MEDIA-SEQUENCE:0", playlist)
            first_file = next(line for line in playlist if line.endswith(".ts"))
            segment_url = url.path.rsplit("/", 1)[0] + "/" + first_file
            status, segment = self.request("GET", segment_url)
            self.assertEqual(status, 200)
            _, report = self.request("GET", path)
            self.assertEqual(json.loads(report)["transfer"]["segmentsServed"], 1)
            status, report = self.request("GET", path + "/kodi")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(report)["playback"]["fps"], "10.000")
            target = Path(directory) / "segment.ts"
            target.write_bytes(segment)
            original_frames = video_hashes(source)
            copied_frames = video_hashes(target)
            self.assertGreater(len(copied_frames), 10)
            first_frame = original_frames.index(copied_frames[0])
            self.assertGreater(first_frame, 0)
            self.assertEqual(copied_frames, original_frames[first_frame:first_frame + len(copied_frames)])
            codecs = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
                 "-of", "csv=p=0", str(target)], text=True, timeout=5,
            )
            self.assertEqual(set(codecs.replace(",", "").split()), {"h264", "aac"})
        self.assertEqual(self.request("POST", path + "/stop", b"")[0], 204)
        self.assertEqual(self.request("GET", url.path)[0], 404)
        self.assertEqual(self.request("POST", "/api/session", b"")[0], 201)


if __name__ == "__main__":
    unittest.main()
