from contextlib import redirect_stderr
import io
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from hls import HlsBuffer
from kodi import Kodi
from tab_to_kodi import AppServer, Handler, options


class MemoryConnection:
    def __init__(self, path, method="HEAD", headers="Host: localhost\r\n", body=b"", on_body=None):
        self.input = io.BytesIO(f"{method} {path} HTTP/1.1\r\n{headers}\r\n".encode() + body)
        self.output = bytearray()
        self.on_body = on_body

    def settimeout(self, _):
        pass

    def makefile(self, mode, buffering):
        return self.input

    def sendall(self, data):
        if self.output and self.on_body is not None:
            self.on_body()
        self.output.extend(data)


class MemoryAppServer(AppServer):
    def server_bind(self):
        self.server_port = self.server_address[1]

    def server_activate(self):
        pass


class PreferencesTest(unittest.TestCase):
    def setUp(self):
        self.revision = 0
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "Tab to Kodi" / "settings.json"

    def server(self):
        server = MemoryAppServer(8090, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000, self.path)
        self.addCleanup(server.server_close)
        return server

    def request(self, server, method, values=None, origin="http://localhost:8090", peer="127.0.0.1", revision=None):
        if values is not None:
            self.revision += 1
            data = {"editor": "70836c2e-3671-4231-9713-74faa387efc9", "revision": revision or self.revision,
                    "preferences": values}
            body = json.dumps(data).encode()
        else:
            body = b""
        headers = f"Host: localhost:8090\r\nOrigin: {origin}\r\nContent-Length: {len(body)}\r\n"
        connection = MemoryConnection("/api/settings", method, headers, body)
        Handler(connection, (peer, 0), server)
        head, body = bytes(connection.output).split(b"\r\n\r\n", 1)
        return int(head.split()[1]), json.loads(body) if body else None

    def test_incomplete_json_does_not_replace_saved_settings(self):
        server = self.server()
        self.assertEqual(self.request(server, "POST", {"fps": 25})[0], 204)
        body = json.dumps({"editor": "a" * 36, "revision": 2, "preferences": {"fps": 30}}).encode()
        headers = f"Host: localhost:8090\r\nOrigin: http://localhost:8090\r\nContent-Length: {len(body) + 1}\r\n"
        request = MemoryConnection("/api/settings", "POST", headers, body)
        Handler(request, ("127.0.0.1", 0), server)
        self.assertEqual(int(request.output.split()[1]), 400)
        self.assertEqual(self.request(server, "GET")[1]["preferences"], {"fps": 25})

    def test_out_of_order_edits_keep_the_latest_value_of_each_field(self):
        server = self.server()
        self.assertEqual(self.request(server, "POST", {"fps": 30}, revision=2)[0], 204)
        self.assertEqual(self.request(server, "POST", {"fps": 25, "video-mbps": 24}, revision=1)[0], 204)
        self.assertEqual(self.request(server, "GET")[1]["preferences"], {"fps": 30, "video-mbps": 24})

    def test_saves_edited_preferences_across_server_restart_without_a_capture(self):
        server = self.server()
        first = {
            "kodi-host": "192.168.0.7", "kodi-port": 9091, "video-mbps": 24.5,
            "send-audio": False, "start-buffer": 7.5, "source": "new", "match-kodi-display": True,
            "window-url": "https://example.test/video",
        }
        self.assertEqual(self.request(server, "POST", first), (204, None))
        self.assertEqual(self.request(server, "POST", {"fps": 59.94006}), (204, None))
        server.server_close()
        status, response = self.request(self.server(), "GET")
        self.assertEqual(status, 200)
        self.assertEqual(response["preferences"], {**first, "fps": 59.94006})
        self.assertEqual(response["videoBitsPerSecond"], 20_000_000)
        self.assertNotIn("kodiAddress", response)
        self.assertEqual(response["maxChunkBytes"], 24 * 1024 * 1024)

    def test_rejects_invalid_values_without_overwriting_saved_preferences(self):
        server = self.server()
        self.assertEqual(self.request(server, "GET")[1].get("preferences"), {})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.request(server, "POST", {"fps": 25})[0], 204)
        self.assertEqual(self.request(server, "POST", {"fps": 30, "kodi-port": 0})[0], 400)
        self.assertEqual(self.request(server, "GET")[1]["preferences"], {"fps": 25})

    def test_legacy_resolution_does_not_override_current_capture_dimensions(self):
        server = self.server()
        self.assertEqual(self.request(server, "POST", {"max-width": 1280})[0], 204)
        self.assertEqual(self.request(server, "POST", {"window-resolution": "1920x1080"})[0], 400)
        self.assertEqual(self.request(server, "GET")[1]["preferences"], {"max-width": 1280})

    def test_numeric_steps_apply_on_edit_and_restore(self):
        server = self.server()
        for key, invalid in (("keyframe-ms", 550), ("chunk-ms", 275), ("video-mbps", 20.05),
                             ("segment-seconds", 1.85), ("start-buffer", 5.55)):
            with self.subTest(key=key):
                self.assertEqual(self.request(server, "POST", {key: invalid})[0], 400)
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps({"fps": 59.94006, "keyframe-ms": 550, "window-resolution": "1920x1080"}))
        settings = self.request(server, "GET")[1]
        self.assertEqual(settings["preferences"], {"fps": 59.94006})
        self.assertEqual(settings["numberRules"]["keyframe-ms"], {"min": 500, "max": 6000, "step": 100})
        self.assertEqual(self.request(server, "POST", {"keyframe-ms": 600, "chunk-ms": 300})[0], 204)

    def test_preferences_are_only_accessible_to_the_local_page(self):
        server = self.server()
        self.assertEqual(self.request(server, "POST", {"fps": 25}, origin="https://example.test")[0], 403)
        self.assertEqual(self.request(server, "GET", peer="192.0.2.1")[0], 403)
        self.assertFalse(self.path.exists())

    def test_non_local_kodi_addresses_cannot_overwrite_saved_settings(self):
        server = self.server()
        self.assertEqual(self.request(server, "POST", {"kodi-host": "192.168.0.7"})[0], 204)
        self.assertEqual(self.request(server, "POST", {"kodi-host": "8.8.8.8"})[0], 400)
        self.assertEqual(self.request(server, "GET")[1]["preferences"], {"kodi-host": "192.168.0.7"})


class CaptureDisplayTest(unittest.TestCase):
    def test_display_limits_apply_without_an_http_request(self):
        import capture_limits

        mode = {"width": 1920, "height": 1080, "fps": 59.94006}
        self.assertEqual(capture_limits.capture_display_mode(mode), mode)
        rounded = capture_limits.capture_display_mode({**mode, "fps": 60.0001})
        self.assertEqual(rounded, {**mode, "fps": 60})
        for field, value in (("fps", 60.0002), ("height", 1081), ("width", 319)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "outside"):
                capture_limits.capture_display_mode({**mode, field: value})


class KodiDisplayTest(unittest.TestCase):
    def request(self, mode, origin="http://localhost:8090", host="192.168.0.42"):
        server = MemoryAppServer(8090, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000)
        self.addCleanup(server.server_close)
        body = json.dumps({"kodiHost": host, "kodiPort": 9190}).encode()
        headers = f"Host: localhost:8090\r\nOrigin: {origin}\r\nContent-Length: {len(body)}\r\n"
        connection = MemoryConnection("/api/kodi-display", "POST", headers, body)
        with patch("socket.create_connection") as connect:
            tcp = connect.return_value.__enter__.return_value
            tcp.recv.return_value = json.dumps({"id": 1, "result": {"System.ScreenMode": mode}}).encode()
            Handler(connection, ("127.0.0.1", 0), server)
        head, body = bytes(connection.output).split(b"\r\n\r\n", 1)
        return int(head.split()[1]), json.loads(body), connect

    def test_looks_up_the_requested_destination(self):
        status, response, connect = self.request("1920x1080 @ 59.940060 - Full Screen")
        self.assertEqual((status, response), (200, {"width": 1920, "height": 1080, "fps": 59.94006}))
        connect.assert_called_once_with(("192.168.0.42", 9190), timeout=3)

    def test_preserves_local_kodi_address_ranges(self):
        for host in ("10.0.0.42", "172.31.0.42", "127.0.0.1", "169.254.0.42"):
            with self.subTest(host=host):
                status, _, connect = self.request("1920x1080 @ 60 Hz", host=host)
                self.assertEqual(status, 200)
                connect.assert_called_once_with((host, 9190), timeout=3)

    def test_rejects_non_local_kodi_before_connecting(self):
        for host in ("8.8.8.8", "172.32.0.42", "100.64.0.42", "0.0.0.0", "224.0.0.1"):
            with self.subTest(host=host):
                status, response, connect = self.request("1920x1080 @ 60 Hz", host=host)
                self.assertEqual(status, 400)
                self.assertIn("local IPv4 address", response["error"])
                connect.assert_not_called()

    def test_rejects_an_unsupported_output_mode(self):
        status, response, _ = self.request("3840x2160 @ 60 - Full Screen")
        self.assertEqual(status, 422)
        self.assertIn("3840 × 2160", response["error"])

    def test_accepts_rounding_noise_in_a_sixty_hertz_mode(self):
        status, response, _ = self.request("1920x1080 @ 60.000004 - Full Screen")
        self.assertEqual((status, response), (200, {"width": 1920, "height": 1080, "fps": 60}))

    def test_rejects_a_foreign_origin_before_connecting(self):
        status, _, connect = self.request("", origin="https://example.test")
        self.assertEqual(status, 403)
        connect.assert_not_called()


class KodiOptionsTest(unittest.TestCase):
    def test_rejects_non_local_kodi_from_the_command_line(self):
        with patch.object(sys, "argv", ["tab_to_kodi.py", "--kodi-host", "8.8.8.8"]), redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as failure:
                options()
        self.assertEqual(failure.exception.code, 2)
        self.assertIn("local IPv4 address", stderr.getvalue())


class DisplayScaleTest(unittest.TestCase):
    def request(self, coordinates, origin="http://localhost:8090"):
        server = MemoryAppServer(8090, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000)
        self.addCleanup(server.server_close)
        body = json.dumps(coordinates).encode()
        headers = f"Host: localhost:8090\r\nOrigin: {origin}\r\nContent-Length: {len(body)}\r\n"
        connection = MemoryConnection("/api/display-scale", "POST", headers, body)
        Handler(connection, ("127.0.0.1", 0), server)
        head, body = bytes(connection.output).split(b"\r\n\r\n", 1)
        return int(head.split()[1]), json.loads(body)

    def test_reads_scale_for_the_requested_display(self):
        with patch("tab_to_kodi.display_scale_at", return_value=2) as display_scale:
            self.assertEqual(self.request({"x": -1599, "y": 25}), (200, {"scale": 2}))
            display_scale.assert_called_once_with(-1599, 25)

    def test_rejects_an_invalid_position_and_a_foreign_origin(self):
        self.assertEqual(self.request({"x": "0", "y": 25})[0], 400)
        self.assertEqual(self.request({"x": 1, "y": 25}, origin="https://example.test")[0], 403)


class ControlAddressTest(unittest.TestCase):
    def request(self, port, host, origin=None):
        with MemoryAppServer(port, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000) as app:
            headers = f"Host: {host}\r\n"
            if origin:
                headers += f"Origin: {origin}\r\n"
                request = MemoryConnection("/api/session/check", "POST", headers)
            else:
                request = MemoryConnection("/", "GET", headers)
            Handler(request, ("127.0.0.1", 0), app)
            return int(request.output.split()[1])

    def test_default_http_port(self):
        for name in ("127.0.0.1", "localhost"):
            for host in (name, name + ":80"):
                with self.subTest(host=host):
                    self.assertEqual(self.request(80, host), 200)
                    self.assertEqual(self.request(80, host, "http://" + name), 204)
                    self.assertEqual(self.request(80, host, "http://" + name + ":80"), 204)

    def test_implicit_port_does_not_relax_origin_checks(self):
        self.assertEqual(self.request(8090, "localhost"), 403)
        self.assertEqual(self.request(80, "localhost:8090"), 403)
        for origin in ("http://127.0.0.1", "http://localhost:81", "https://localhost", "http://example.test"):
            with self.subTest(origin=origin):
                self.assertEqual(self.request(80, "localhost", origin), 403)


class SessionDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.server = MemoryAppServer(8090, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000)
        self.addCleanup(self.server.server_close)

    def post(self, path, on_body=None):
        headers = "Host: localhost:8090\r\nOrigin: http://localhost:8090\r\nContent-Length: 2\r\n"
        connection = MemoryConnection(path, "POST", headers, b"{}", on_body)
        Handler(connection, ("127.0.0.1", 0), self.server)
        return int(connection.output.split()[1])

    @patch("subprocess.Popen")
    def test_incomplete_and_ambiguous_requests_cannot_start_a_session(self, launch):
        for framing in ("Content-Length: 3", "Content-Length: 2\r\nContent-Length: 2",
                        "Transfer-Encoding: chunked", "Content-Length: 2\r\nTransfer-Encoding: chunked"):
            with self.subTest(framing=framing):
                headers = f"Host: localhost:8090\r\nOrigin: http://localhost:8090\r\n{framing}\r\n"
                request = MemoryConnection("/api/session", "POST", headers, b"{}")
                Handler(request, ("127.0.0.1", 0), self.server)
                self.assertEqual(int(request.output.split()[1]), 400)
                self.assertIn(b"Connection: close", request.output)
        self.assertEqual(launch.call_count, 0)
        self.assertEqual(self.post("/api/session/check"), 204)

    @patch("subprocess.Popen")
    def test_lost_reply_releases_new_stream_for_immediate_retry(self, launch):
        def disconnect():
            raise BrokenPipeError

        self.post("/api/session", disconnect)
        self.assertEqual(self.post("/api/session"), 201)
        self.assertEqual(launch.call_count, 2)

    @patch("subprocess.Popen")
    def test_busy_check_prevents_another_capture_picker(self, launch):
        self.assertEqual(self.post("/api/session"), 201)
        self.assertEqual(self.post("/api/session/check"), 409)
        self.assertEqual(self.post("/api/session"), 409)
        launch.assert_called_once()


class HlsUploadTest(unittest.TestCase):
    def setUp(self):
        self.server = MemoryAppServer(8090, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000)
        self.addCleanup(self.server.server_close)
        with patch("subprocess.Popen") as popen:
            self.process = popen.return_value
            self.process.poll.return_value = 0
            self.stream = self.server.sessions.start({"playlistSize": 3, "startBufferSeconds": 3})
        self.ffmpeg_env = popen.call_args.kwargs.get("env", {})
        self.path = self.stream.playlist_path.rsplit("/", 1)[0] + "/"

    def request(self, method, name, headers="", body=b"", peer="127.0.0.1", on_body=None):
        connection = MemoryConnection(self.path + name, method, "Host: localhost:8090\r\n" + headers, body, on_body)
        Handler(connection, (peer, 0), self.server)
        head, body = bytes(connection.output).split(b"\r\n\r\n", 1)
        return int(head.split()[1]), head, body

    def put(self, name, body):
        status, _, _ = self.request("PUT", name, f"Content-Length: {len(body)}\r\n", body)
        self.assertEqual(status, 204)

    def playlist(self, first, last):
        lines = ["#EXTM3U", f"#EXT-X-MEDIA-SEQUENCE:{first}"]
        for number in range(first, last + 1):
            lines.extend(("#EXTINF:1.8,", f"segment-{number:06d}.ts"))
        return ("\n".join(lines) + "\n").encode()

    def test_upload_and_status_requests_reuse_the_same_connection(self):
        path = "/api/session/" + self.stream.id
        headers = "Host: localhost:8090\r\nOrigin: http://localhost:8090\r\nContent-Length: 3\r\n"
        status = f"GET {path} HTTP/1.1\r\nHost: localhost:8090\r\n\r\n"
        final = f"POST {path}/data HTTP/1.1\r\n{headers}Connection: close\r\n\r\ndef"
        request = MemoryConnection(path + "/data", "POST", headers, ("abc" + status + final).encode())
        Handler(request, ("127.0.0.1", 0), self.server)
        responses = bytes(request.output).split(b"HTTP/1.1 ")[1:]
        self.assertEqual([int(reply[:3]) for reply in responses], [204, 200, 204])
        self.assertEqual(json.loads(responses[1].split(b"\r\n\r\n")[1])["transfer"]["ingestedBytes"], 3)
        self.assertEqual(self.stream.telemetry.transfer()["ingestedBytes"], 6)
        self.assertEqual(request.output.count(b"Connection: close"), 1)

    def test_invalid_upload_framing_is_rejected_before_stream_input(self):
        path = "/api/session/" + self.stream.id + "/data"
        for extra in ("Content-Length: 3", "Transfer-Encoding: chunked"):
            with self.subTest(extra=extra):
                headers = f"Host: localhost:8090\r\nOrigin: http://localhost:8090\r\nContent-Length: 3\r\n{extra}\r\n"
                request = MemoryConnection(path, "POST", headers, b"abc")
                Handler(request, ("127.0.0.1", 0), self.server)
                self.assertEqual(int(request.output.split()[1]), 400)
                self.assertIn(b"Connection: close", request.output)
        self.assertEqual(self.stream.telemetry.transfer()["ingestedBytes"], 0)

    def test_unread_status_body_still_closes_the_connection(self):
        path = "/api/session/" + self.stream.id
        body = f"GET {path} HTTP/1.1\r\nHost: localhost:8090\r\n\r\n".encode()
        headers = f"Host: localhost:8090\r\nContent-Length: {len(body)}\r\n"
        request = MemoryConnection(path, "GET", headers, body)
        Handler(request, ("127.0.0.1", 0), self.server)
        self.assertIn(b"Connection: close", request.output)
        self.assertEqual(request.output.count(b"HTTP/1.1 200"), 1)

    def test_interrupted_uploads_are_counted_once_before_the_encoder(self):
        headers = "Host: localhost:8090\r\nOrigin: http://localhost:8090\r\nContent-Length: 4\r\n"
        for expected, error in enumerate((socket.timeout(), ConnectionResetError()), 1):
            request = MemoryConnection("/api/session/" + self.stream.id + "/data", "POST", headers)
            with patch.object(request.input, "read", side_effect=error):
                Handler(request, ("127.0.0.1", 0), self.server)
            transfer = self.stream.telemetry.transfer()
            self.assertEqual(transfer["uploadErrors"], expected)
            self.assertEqual(transfer["ingestedBytes"], 0)

    def test_disconnected_clients_do_not_escape_error_replies(self):
        def disconnected():
            raise BrokenPipeError

        for path in ("/unknown", "/api/session/" + "0" * 32):
            request = MemoryConnection(path, "GET", "Host: localhost:8090\r\n", on_body=disconnected)
            Handler(request, ("127.0.0.1", 0), self.server)
            self.assertTrue(request.output.startswith(b"HTTP/1.1 404"))

    def test_head_returns_hls_metadata_without_the_playlist_body(self):
        playlist = self.playlist(1, 1)
        self.put("segment-000001.ts", b"media")
        self.put("tab.m3u8", playlist)
        status, head, body = self.request("HEAD", "tab.m3u8")
        self.assertEqual(status, 200)
        self.assertIn(f"Content-Length: {len(playlist)}".encode(), head)
        self.assertEqual(body, b"")

    def test_segment_write_timeout_is_counted_once_and_head_is_excluded(self):
        def timeout():
            raise socket.timeout("timed out")

        self.put("segment-000001.ts", b"media")
        self.request("HEAD", "segment-000001.ts", on_body=timeout)
        self.request("GET", "segment-000001.ts", on_body=timeout)
        transfer = self.stream.telemetry.transfer()
        self.assertEqual(transfer["interruptedSegments"], 1)
        self.assertEqual(transfer["segmentsServed"], 0)
        self.assertEqual(transfer["bytesServed"], 0)

    def test_kodi_can_read_multiple_hls_objects_on_one_connection(self):
        playlist = self.playlist(1, 1)
        self.put("segment-000001.ts", b"media")
        self.put("tab.m3u8", playlist)
        second_request = f"GET {self.path}segment-000001.ts HTTP/1.1\r\nHost: localhost:8090\r\nConnection: close\r\n\r\n"
        connection = MemoryConnection(self.path + "tab.m3u8", "GET", body=second_request.encode())
        Handler(connection, ("127.0.0.1", 0), self.server)
        first_head, responses = bytes(connection.output).split(b"\r\n\r\n", 1)
        self.assertIn(f"Content-Length: {len(playlist)}".encode(), first_head)
        self.assertEqual(responses[:len(playlist)], playlist)
        self.assertTrue(responses[len(playlist):].startswith(b"HTTP/1.1 200 "))
        self.assertTrue(responses.endswith(b"\r\n\r\nmedia"))

    def test_hls_connection_closes_if_the_request_body_is_unread(self):
        self.put("segment-000001.ts", b"media")
        next_request = f"GET {self.path}segment-000001.ts HTTP/1.1\r\nHost: localhost:8090\r\n\r\n".encode()
        headers = f"Host: localhost:8090\r\nContent-Length: {len(next_request)}\r\n"
        connection = MemoryConnection(self.path + "segment-000001.ts", "GET", headers, next_request)
        Handler(connection, ("127.0.0.1", 0), self.server)
        head, body = bytes(connection.output).split(b"\r\n\r\n", 1)
        self.assertIn(b"Connection: close", head)
        self.assertEqual(body, b"media")

    def test_publishes_only_after_a_complete_chunked_segment(self):
        playlist = self.playlist(1, 1)
        self.put("tab.m3u8", playlist)
        self.assertEqual(self.request("GET", "tab.m3u8")[0], 404)
        self.assertEqual(self.stream.hls.window(), ())
        name = "segment-000001.ts"
        headers = "Transfer-Encoding: chunked\r\n"
        self.assertEqual(self.request("PUT", name, headers, b"2\r\nab\r\n3\r\nc")[0], 400)
        self.assertEqual(self.request("GET", name)[0], 404)
        self.assertEqual(self.request("PUT", name, headers, b"2\r\nab\r\n3\r\ncde\r\n0\r\n\r\n")[0], 204)
        self.assertEqual(self.request("GET", name)[2], b"abcde")
        self.assertEqual(self.request("GET", "tab.m3u8")[2], playlist)
        segment, = self.stream.hls.window()
        with self.stream.hls.read(name) as data:
            self.assertEqual((segment.name, segment.seconds, segment.size, data), (name, 1.8, 5, b"abcde"))

    def test_retains_each_removed_segment_for_its_longest_window_plus_its_duration(self):
        with patch("time.monotonic") as clock:
            clock.return_value = 0
            self.stream.hls = HlsBuffer(8)
            for number in range(1, 14):
                clock.return_value = number * 2
                self.put(f"segment-{number:06d}.ts", b"media")
                self.put("tab.m3u8", self.playlist(max(1, number - 7), number).replace(b"1.8,", b"2,"))
            clock.return_value = 35.99
            self.assertEqual(self.request("GET", "segment-000001.ts")[2], b"media")
            clock.return_value = 36
            self.assertEqual(self.request("GET", "segment-000001.ts")[0], 404)
            self.assertEqual(self.request("GET", "segment-000002.ts")[2], b"media")

    def test_uses_the_longest_window_even_if_the_last_playlist_is_shorter(self):
        with patch("time.monotonic") as clock:
            clock.return_value = 0
            for index in range(1, 5):
                self.put(f"segment-{index:06d}.ts", b"media")
            self.put("tab.m3u8", b"#EXTM3U\n#EXTINF:4,\nsegment-000001.ts\n#EXTINF:1,\nsegment-000002.ts\n")
            self.put("tab.m3u8", b"#EXTM3U\n#EXTINF:1,\nsegment-000002.ts\n#EXTINF:1,\nsegment-000003.ts\n")
            clock.return_value = 1
            self.put("tab.m3u8", self.playlist(3, 4))
            clock.return_value = 6.99
            self.assertEqual(self.request("GET", "segment-000002.ts")[2], b"media")
            clock.return_value = 7
            self.assertEqual(self.request("GET", "segment-000002.ts")[0], 404)
            self.assertEqual(self.request("GET", "segment-000001.ts")[2], b"media")

    @patch("time.monotonic")
    def test_retains_previous_segments_and_ignores_an_outdated_playlist(self, clock):
        for number in range(1, 10):
            clock.return_value = 2 * number
            self.put(f"segment-{number:06d}.ts", b"media")
            self.put("tab.m3u8", self.playlist(max(1, number - 2), number))
        self.put("tab.m3u8", self.playlist(6, 8))
        self.assertEqual(self.request("GET", "tab.m3u8")[2], self.playlist(7, 9))
        self.assertEqual(self.request("GET", "segment-000002.ts")[0], 404)
        self.assertEqual(self.request("GET", "segment-000003.ts")[2], b"media")
        self.server.sessions.stop(self.stream.id)
        self.assertEqual(self.request("GET", "segment-000009.ts")[0], 404)

    def test_rejects_uploads_from_a_lan_peer(self):
        status, _, _ = self.request("PUT", "segment-000001.ts", "Content-Length: 1\r\n", b"a", peer="192.0.2.1")
        self.assertEqual(status, 403)

    def test_stop_during_kodi_connection_cancels_the_unsent_command(self):
        self.process.poll.return_value = None
        for index in range(1, 4):
            self.put(f"segment-{index:06d}.ts", b"media")
        self.put("tab.m3u8", self.playlist(1, 3))
        headers = "Host: localhost:8090\r\nOrigin: http://localhost:8090\r\n"
        path = "/api/session/" + self.stream.id

        def post(action):
            request = MemoryConnection(path + action, "POST", headers)
            Handler(request, ("127.0.0.1", 0), self.server)
            return int(request.output.split()[1])

        with patch("socket.create_connection") as connect:
            tcp = connect.return_value.__enter__.return_value
            tcp.getsockname.return_value = ("127.0.0.1", 9000)
            tcp.recv.return_value = b'{"id":1,"result":"OK"}'

            def connect_after_stop(*args, **kwargs):
                self.assertEqual(post("/stop"), 204)
                return connect.return_value

            connect.side_effect = connect_after_stop
            self.assertEqual(post("/play"), 404)
            tcp.sendall.assert_not_called()

    @patch("time.monotonic")
    def test_stale_or_failed_stream_cannot_send_open_after_connecting(self, clock):
        self.process.poll.return_value = None
        clock.return_value = 0
        for index in range(1, 4):
            self.put(f"segment-{index:06d}.ts", b"media")
        self.put("tab.m3u8", self.playlist(1, 3))
        headers = "Host: localhost:8090\r\nOrigin: http://localhost:8090\r\n"
        for reason, expected in (("stale", 409), ("encoder", 503)):
            with self.subTest(reason=reason), patch("socket.create_connection") as connect:
                clock.return_value = 5.999
                tcp = connect.return_value.__enter__.return_value
                tcp.getsockname.return_value = ("127.0.0.1", 9000)
                tcp.recv.return_value = b'{"id":1,"result":"OK"}'

                def connected(*args, **kwargs):
                    if reason == "stale":
                        clock.return_value = 6.001
                    else:
                        self.process.poll.return_value = 1
                    return connect.return_value

                connect.side_effect = connected
                request = MemoryConnection("/api/session/" + self.stream.id + "/play", "POST", headers)
                Handler(request, ("127.0.0.1", 0), self.server)
                self.assertEqual(int(request.output.split()[1]), expected)
                tcp.sendall.assert_not_called()

    def test_accepted_open_has_no_speculative_playback_payload(self):
        self.process.poll.return_value = None
        for index in range(1, 3):
            self.put(f"segment-{index:06d}.ts", b"media")
        self.put("tab.m3u8", self.playlist(1, 2))
        headers = "Host: localhost:8090\r\nOrigin: http://localhost:8090\r\n"
        request = MemoryConnection("/api/session/" + self.stream.id + "/play", "POST", headers)
        with patch.object(Kodi, "play"):
            Handler(request, ("127.0.0.1", 0), self.server)
        header, body = request.output.split(b"\r\n\r\n")
        self.assertEqual((int(header.split()[1]), body), (204, b""))

    def test_malformed_hls_input_is_not_published(self):
        for headers, body in (
            ("Content-Length: 3\r\n", b"ab"),
            ("Content-Length: 2\r\nTransfer-Encoding: chunked\r\n", b"ab"),
            ("Transfer-Encoding: chunked\r\n", b"z\r\n"),
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.request("PUT", "segment-000001.ts", headers, body)[0], 400)
                self.assertEqual(self.request("GET", "segment-000001.ts")[0], 404)

    def test_playback_policy_applies_outside_http_and_after_stop(self):
        from sessions import Ended
        self.process.poll.return_value = None
        with patch.object(Kodi, "play") as play:
            with self.assertRaisesRegex(RuntimeError, "Waiting"):
                self.stream.play()
            self.server.sessions.stop(self.stream.id)
            with self.assertRaises(Ended):
                self.stream.play()
            play.assert_not_called()

    def test_reorder_queue_errors_are_distinct_from_media_byte_limits(self):
        for number in range(6):
            self.put(f"segment-{number:06d}.ts", b"media")
        code, _, body = self.request("PUT", "segment-000006.ts", "Content-Length: 1\r\n", b"x")
        self.assertEqual(code, 409)
        self.assertIn("reorder", json.loads(body)["error"])
        self.assertEqual(self.stream.process_error(), json.loads(body)["error"])

    def test_ffmpeg_sends_loopback_uploads_directly(self):
        self.assertIn("127.0.0.1", self.ffmpeg_env.get("no_proxy", "").split(","))

    def test_terminal_failure_rejects_source(self):
        self.process.poll.return_value = None
        self.stream.hls = HlsBuffer(3, max_media_bytes=3)
        status, _, body = self.request("PUT", "segment-000000.ts", "Content-Length: 4\r\n", b"four")
        self.assertEqual(status, 413)
        last_upload = self.stream.last_upload
        with self.assertRaisesRegex(ValueError, "memory limit"):
            self.stream.upload(b"received before failure")
        headers = "Host: localhost:8090\r\nOrigin: http://localhost:8090\r\nContent-Length: 1\r\n"
        source = MemoryConnection("/api/session/" + self.stream.id + "/data", "POST", headers, b"x")
        with patch.object(source.input, "read", wraps=source.input.read) as read:
            Handler(source, ("127.0.0.1", 0), self.server)
        read.assert_not_called()
        head, error = source.output.split(b"\r\n\r\n", 1)
        self.assertEqual((int(head.split()[1]), error), (503, body))
        self.assertEqual(self.stream.last_upload, last_upload)
        self.process.stdin.write.assert_not_called()
        transfer = self.stream.telemetry.transfer()
        self.assertEqual((transfer["ingestedBytes"], transfer["uploadErrors"]), (0, 1))

    def test_caps_media_bytes(self):
        self.stream.hls = HlsBuffer(3, max_media_bytes=5)
        self.put("segment-000001.ts", b"1234")
        status, _, _ = self.request("PUT", "segment-000002.ts", "Transfer-Encoding: chunked\r\n", b"2\r\n56\r\n0\r\n\r\n")
        self.assertEqual(status, 413)
        self.assertIn("memory limit", self.stream.status()["error"])
        self.assertEqual(self.request("GET", "segment-000001.ts")[2], b"1234")
        self.assertEqual(self.request("GET", "segment-000002.ts")[0], 404)

    @patch("time.monotonic")
    def test_reclaims_expired_segments_before_reaching_the_byte_limit(self, clock):
        self.stream.hls = HlsBuffer(3, max_media_bytes=20)
        for number in range(1, 8):
            clock.return_value = number * 8
            name = f"segment-{number:06d}.ts"
            headers = "Transfer-Encoding: chunked\r\n"
            self.assertEqual(self.request("PUT", name, headers, b"2\r\nab\r\n3\r\ncde\r\n0\r\n\r\n")[0], 204)
            self.put("tab.m3u8", self.playlist(max(1, number - 2), number))
        self.assertEqual(self.request("GET", "tab.m3u8")[2], self.playlist(5, 7))
        self.assertEqual(self.request("GET", "segment-000003.ts")[0], 404)
        self.assertEqual(self.request("GET", "segment-000004.ts")[2], b"abcde")

    @patch("time.monotonic")
    def test_counts_an_evicted_segment_until_its_response_finishes(self, clock):
        clock.return_value = 0
        self.stream.hls = HlsBuffer(3, max_media_bytes=40)
        for number in range(1, 8):
            self.put(f"segment-{number:06d}.ts", b"media")
            self.put("tab.m3u8", self.playlist(max(1, number - 2), number))

        def while_sending():
            self.put("segment-000008.ts", b"media")
            self.put("tab.m3u8", self.playlist(6, 8))
            clock.return_value = 8
            self.assertEqual(self.request("GET", "segment-000001.ts")[0], 404)
            status, _, _ = self.request("PUT", "segment-000009.ts", "Content-Length: 22\r\n", b"a" * 22)
            self.assertEqual(status, 413)

        self.assertEqual(self.request("GET", "segment-000001.ts", on_body=while_sending)[2], b"media")


def preflight(body):
    with MemoryAppServer(8090, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000) as app:
        headers = f"Host: localhost:8090\r\nOrigin: http://localhost:8090\r\nContent-Length: {len(body)}\r\n"
        request = MemoryConnection("/api/session/check", "POST", headers, body)
        Handler(request, ("127.0.0.1", 0), app)
        head, data = request.output.split(b"\r\n\r\n", 1)
        return json.dumps({"status": int(head.split()[1]), "body": data.decode()})


class WindowTimingTest(unittest.TestCase):
    def estimate(self, options):
        response = json.loads(preflight(json.dumps({**options, "estimate": True}).encode()))
        self.assertEqual(response["status"], 200, response)
        return json.loads(response["body"])

    def test_preflight_separates_nominal_hls_from_reserve_without_allocating_a_stream(self):
        with patch("subprocess.Popen") as launch:
            plan = self.estimate({"audioBitsPerSecond": 192000, "playlistSize": 3, "startBufferSeconds": 5})
            launch.assert_not_called()
        self.assertEqual(plan["hls"], {"requestedSeconds": 1.8, "targetSeconds": 4,
                                       "nominalBytes": 71176800, "maximumBytes": 101263756})

    def test_over_budget_explains_the_largest_admissible_rate(self):
        options = {"segmentSeconds": 3, "keyframeMs": 3000, "playlistSize": 4}
        for rate in (89000000, 87500000):
            rejected = json.loads(preflight(json.dumps({**options, "videoBitsPerSecond": rate}).encode()))
            self.assertEqual(rejected["status"], 400)
            self.assertIn("87.4 Mbps", rejected["body"])
            self.assertIn("640 MiB", rejected["body"])
        self.estimate({**options, "videoBitsPerSecond": 87400000})

    def test_rate_advice_also_fits_the_fragment_limit(self):
        options = {"segmentSeconds": 2, "keyframeMs": 6000, "playlistSize": 3}
        denied = json.loads(preflight(json.dumps({**options, "videoBitsPerSecond": 100000000}).encode()))
        self.assertEqual(denied["status"], 400)
        self.assertIn("44.7 Mbps", denied["body"])
        self.estimate({**options, "videoBitsPerSecond": 44700000})
        higher = json.loads(preflight(json.dumps({**options, "videoBitsPerSecond": 44800000}).encode()))
        self.assertEqual(higher["status"], 400)
        self.assertIn("queue", higher["body"])

    def test_queue_and_frame_warnings_are_independent_and_nonblocking(self):
        options = {"segmentSeconds": 1.5, "keyframeMs": 3000, "playlistSize": 4}
        for rate, fps, low, late in [(88800000, 60, True, False), (88000000, 10, False, True),
                                     (89400000, 60, True, True), (20000000, 60, False, False)]:
            with self.subTest(rate=rate, fps=fps):
                plan = self.estimate({**options, "videoBitsPerSecond": rate, "fps": fps})
                self.assertEqual((plan["queueWarning"], plan["frameRisk"]), (low, late))

    def test_queue_suggestion_fits_both_nominal_and_delayed_frames(self):
        options = {"segmentSeconds": 1.5, "keyframeMs": 3000, "playlistSize": 4, "videoBitsPerSecond": 89400000}
        plan = self.estimate(options)
        self.assertEqual(plan["fragmentBytes"], 33525000)
        self.assertEqual(plan["lateFrameBytes"], 33711250)
        self.assertEqual(plan["freeBytes"], 29432)
        self.assertEqual(plan["suggestedKeyframeMs"], 2900)
        corrected = self.estimate({**options, "keyframeMs": plan["suggestedKeyframeMs"]})
        self.assertFalse(corrected["queueWarning"] or corrected["frameRisk"])
        self.assertIsNone(corrected["suggestedKeyframeMs"])
        for extra in ({"audioBitsPerSecond": 192000}, {"fps": 59.94}):
            denied = json.loads(preflight(json.dumps({**options, **extra, "estimate": True}).encode()))
            self.assertEqual(denied["status"], 400)
            self.assertIn("queue", denied["body"])

    def test_invalid_utf8_is_a_client_error(self):
        response = json.loads(preflight(b"\xff"))
        self.assertEqual(response["status"], 400)
        self.assertIn("Invalid stream settings", response["body"])

    def test_queue_budget_includes_audio_for_a_full_keyframe_interval(self):
        from pipeline import HlsSettings
        options = {"segmentSeconds": 1.5, "playlistSize": 4, "keyframeMs": 3000,
                   "videoBitsPerSecond": 89_300_000}
        self.assertEqual(HlsSettings.from_request(options).playlist_size, 4)
        with self.assertRaisesRegex(ValueError, "queue"):
            HlsSettings.from_request({**options, "audioBitsPerSecond": 320000})

    def test_preflight_validates_the_destination_and_memory_without_starting_ffmpeg(self):
        with patch("subprocess.Popen") as process:
            for options, status in (({}, 204), ({"kodiHost": "8.8.8.8"}, 400),
                                    ({"segmentSeconds": 6, "videoBitsPerSecond": 100_000_000}, 400)):
                self.assertEqual(json.loads(preflight(json.dumps(options).encode()))["status"], status)
            process.assert_not_called()

    def test_unaffordable_windows_never_launch_ffmpeg(self):
        from tab_to_kodi import RequestError
        with MemoryAppServer(8090, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000) as app:
            with patch("subprocess.Popen") as process:
                with self.assertRaisesRegex(RequestError, "memory"):
                    app.sessions.start({"segmentSeconds": 6, "playlistSize": 8, "videoBitsPerSecond": 100_000_000})
                process.assert_not_called()

    def test_session_validation_observes_editor_precision_and_types(self):
        from pipeline import HlsSettings
        for key, invalid in (("segmentSeconds", 1.85), ("keyframeMs", 550), ("videoBitsPerSecond", 20_050_000),
                             ("audioBitsPerSecond", True), ("playlistSize", 3.5), ("startBufferSeconds", 5.55)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                HlsSettings.from_request({key: invalid})

    def test_memory_budget_covers_keyframe_rounding_for_the_window_and_segment(self):
        from pipeline import HlsSettings
        options = {"segmentSeconds": 3.5, "playlistSize": 7, "keyframeMs": 3000}
        with self.assertRaisesRegex(ValueError, "memory"):
            HlsSettings.from_request({**options, "videoBitsPerSecond": 92_000_000})
        self.assertEqual(HlsSettings.from_request({**options, "videoBitsPerSecond": 70_000_000}).playlist_size, 7)

    @patch("time.monotonic")
    def test_uneven_keyframes_keep_the_first_segment_for_its_full_lifetime(self, clock):
        buffer = HlsBuffer(7)
        durations = [6, 3, 3, 3, 3, 3] * 3
        elapsed = 0
        for index, seconds in enumerate(durations[:17]):
            elapsed += seconds
            clock.return_value = elapsed
            buffer.receive(f"segment-{index:06d}.ts", lambda reserve: b"media")
            lines = ["#EXTM3U"]
            for n in range(max(0, index - 6), index + 1):
                lines.extend((f"#EXTINF:{durations[n]},", f"segment-{n:06d}.ts"))
            buffer.receive("tab.m3u8", lambda reserve: "\n".join(lines).encode())
        self.assertEqual(elapsed, 60)
        with buffer.read("segment-000000.ts") as first:
            self.assertEqual(first, b"media")
        clock.return_value = 63
        with self.assertRaises(FileNotFoundError), buffer.read("segment-000000.ts"):
            self.fail("Expired segment was served")

    def test_exact_decimal_limit_is_accepted(self):
        from pipeline import HlsSettings
        settings = HlsSettings.from_request({"segmentSeconds": 1.4, "playlistSize": 3, "startBufferSeconds": 4.2})
        self.assertEqual(settings.start_buffer_seconds, 4.2)
        with self.assertRaises(ValueError):
            HlsSettings.from_request({"segmentSeconds": 1.4, "playlistSize": 3, "startBufferSeconds": 4.200001})

    def test_ready_and_play_use_the_same_unrounded_window(self):
        from pipeline import Stream, HlsSettings
        for last, expected in (("1.199999", False), ("1.200000", True)):
            with self.subTest(last=last), patch("subprocess.Popen") as popen:
                popen.return_value.poll.return_value = None
                stream = Stream("ffmpeg", HlsSettings(1.2, 10, 12), Kodi("127.0.0.1", 9090), 8090)
                self.addCleanup(stream.close)
                lines = ["#EXTM3U"]
                for index in range(10):
                    name = f"segment-{index:06d}.ts"
                    stream.hls.receive(name, lambda reserve: b"media")
                    duration = last if index == 9 else "1.200000"
                    lines.extend((f"#EXTINF:{duration},", name))
                stream.hls.receive("tab.m3u8", lambda reserve: "\n".join(lines).encode())
                self.assertEqual(stream.status()["ready"], expected)
                self.assertEqual(stream.has_start_buffer(), expected)


if __name__ == "__main__":
    unittest.main()
