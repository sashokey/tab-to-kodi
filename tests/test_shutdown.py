import io
import shutil
import subprocess
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from types import SimpleNamespace
from unittest.mock import patch

from kodi import Kodi
from pipeline import HlsSettings, Stream
from sessions import Ended, Sessions
from tab_to_kodi import AppServer


class LoopbackServer(AppServer):
    def server_bind(self):
        self.server_address = ("127.0.0.1", 0)
        super().server_bind()


class ShutdownTest(unittest.TestCase):
    def test_buffered_mp4_survives_a_delayed_http_listener(self):
        ffmpeg = shutil.which("ffmpeg")
        clip = subprocess.check_output([
            ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=size=320x180:rate=10:duration=12",
            "-c:v", "libx264", "-threads:v", "1", "-g", "10", "-sc_threshold", "0",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1",
        ], timeout=5)
        with LoopbackServer(0, ffmpeg, Kodi("127.0.0.1", 9090), 20_000_000) as app:
            stream = app.sessions.start({"segmentSeconds": 1.8, "playlistSize": 3, "startBufferSeconds": 5})
            stream.upload(clip)
            time.sleep(0.15)
            worker = threading.Thread(target=app.serve_forever, args=(0.02,))
            worker.start()
            try:
                deadline = time.monotonic() + 3
                while not stream.process_error() and not stream.has_start_buffer() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertIsNone(stream.process_error())
                self.assertTrue(stream.has_start_buffer())
            finally:
                app.shutdown()
                worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(stream.encoder.returncode, 0)

    def test_application_shutdown_accepts_the_last_large_segment(self):
        ffmpeg = shutil.which("ffmpeg")
        clip = subprocess.check_output([
            ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=10",
            "-t", "2.8", "-c:v", "libx264", "-threads:v", "1", "-preset", "ultrafast",
            "-crf", "15", "-g", "10", "-movflags", "frag_keyframe+empty_moov+default_base_moof",
            "-f", "mp4", "pipe:1",
        ], timeout=10)
        self.assertGreater(len(clip), 512 * 1024)
        with LoopbackServer(0, ffmpeg, Kodi("127.0.0.1", 9090), 20_000_000) as app:
            worker = threading.Thread(target=app.serve_forever, args=(0.05,))
            worker.start()
            try:
                stream = app.sessions.start({"segmentSeconds": 4, "playlistSize": 3})
                stream.upload(clip)
            finally:
                app.shutdown()
                worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
        self.assertEqual(stream.encoder.returncode, 0)

    def test_shutdown_waits_for_an_in_progress_stop_and_rejects_new_sessions(self):
        entered, release = threading.Event(), threading.Event()

        def finish():
            entered.set()
            release.wait(3)

        sessions = Sessions(lambda _: SimpleNamespace(id="old", close=finish), 30)
        sessions.start({})
        with ThreadPoolExecutor(2) as pool:
            stopping = pool.submit(sessions.stop, "old")
            try:
                self.assertTrue(entered.wait(1))
                shutdown = pool.submit(sessions.close)
                with self.assertRaises(TimeoutError):
                    shutdown.result(timeout=0.05)
            finally:
                release.set()
            stopping.result(timeout=1)
            shutdown.result(timeout=1)
        with self.assertRaises(Ended):
            sessions.start({})

    def test_idle_expiry_leaves_the_server_free_to_receive_final_writes(self):
        closing, release, done = threading.Event(), threading.Event(), threading.Event()

        def finish():
            closing.set()
            release.wait(3)
            done.set()

        expired = SimpleNamespace(id="old", last_upload=0, close=finish)
        sessions = Sessions(lambda _: expired, 30, lambda: 31)
        sessions.start({})
        with ThreadPoolExecutor(1) as pool:
            action = pool.submit(AppServer.service_actions, SimpleNamespace(sessions=sessions))
            try:
                self.assertTrue(closing.wait(1))
                action.result(timeout=0.5)
                self.assertIs(sessions.get_for_hls("old"), expired)
            finally:
                release.set()
                self.assertTrue(done.wait(1))

    def test_encoder_owns_input_and_shutdown(self):
        from encoder import FFmpegProcess

        with patch("subprocess.Popen") as launch:
            child = launch.return_value
            child.poll.return_value = None
            child.stdin = io.BytesIO()
            encoder = FFmpegProcess("ffmpeg", HlsSettings(), 8090, "/hls/test/tab.m3u8")
            self.addCleanup(encoder.close)
            encoder.write(b"frame", lambda: None)
            self.assertEqual(child.stdin.getvalue(), b"frame")
            launch.call_args.kwargs["stderr"].write(b"bad input")
            child.poll.return_value = 1
            self.assertIn("bad input", encoder.error())
            encoder.close()
            self.assertTrue(child.stdin.closed)
            self.assertTrue(launch.call_args.kwargs["stderr"].closed)

    def test_idle_process_sees_end_of_input_before_signals(self):
        with patch("subprocess.Popen") as start:
            child = start.return_value
            child.poll.return_value = None
            child.stdin = io.BytesIO()
            observed = []
            child.wait.side_effect = lambda timeout=None: observed.append(child.stdin.closed)
            stream = Stream("ffmpeg", HlsSettings(), Kodi("127.0.0.1", 9090), 8090)
            stream.close()
            self.assertEqual(observed, [True])
            child.terminate.assert_not_called()
            child.kill.assert_not_called()

    def test_blocked_upload_cannot_hold_shutdown_open(self):
        with patch("subprocess.Popen") as start, ThreadPoolExecutor(2) as pool:
            child = start.return_value
            child.poll.return_value = None
            entered, release = threading.Event(), threading.Event()

            def block(_):
                entered.set()
                release.wait(5)
                raise BrokenPipeError

            child.stdin.write.side_effect = block
            child.wait.side_effect = [subprocess.TimeoutExpired("ffmpeg", 1), 0]
            child.kill.side_effect = release.set
            stream = Stream("ffmpeg", HlsSettings(), Kodi("127.0.0.1", 9090), 8090)
            upload = pool.submit(stream.upload, b"data")
            try:
                self.assertTrue(entered.wait(1))
                pool.submit(stream.close).result(timeout=2)
                with self.assertRaises(BrokenPipeError):
                    upload.result(timeout=1)
                with self.assertRaises(ValueError):
                    stream.upload(b"late")
            finally:
                release.set()

    def test_only_final_hls_writes_can_reach_a_draining_stream(self):
        class Draining:
            id = "draining"

            def close(self):
                with case.assertRaises(Ended):
                    sessions.get(self.id)
                case.assertIs(sessions.get_for_hls(self.id), self)

        case = self
        sessions = Sessions(lambda _: Draining(), 30)
        stream = sessions.start({})
        sessions.stop(stream.id)
        with self.assertRaises(Ended):
            sessions.get_for_hls(stream.id)

    def test_real_ffmpeg_exits_on_an_empty_pipe(self):
        stream = Stream(shutil.which("ffmpeg"), HlsSettings(), Kodi("127.0.0.1", 9090), 8090)
        stream.close()
        self.assertGreaterEqual(stream.encoder.returncode, 0)
