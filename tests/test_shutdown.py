import io
import shutil
import subprocess
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from kodi import Kodi
from pipeline import HlsSettings, Stream
from sessions import Ended, Sessions
from tab_to_kodi import AppServer


class ShutdownTest(unittest.TestCase):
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

    def test_idle_process_sees_end_of_input_before_signals(self):
        with patch("pipeline.subprocess.Popen") as start:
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
        with patch("pipeline.subprocess.Popen") as start, ThreadPoolExecutor(2) as pool:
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
        self.assertGreaterEqual(stream._process.returncode, 0)
