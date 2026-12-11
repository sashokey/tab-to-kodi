import unittest
from types import SimpleNamespace

from sessions import Busy, Ended, Sessions


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.closed = []
        self.created = []

        def start(options):
            stream = SimpleNamespace(
                id=str(len(self.created)), last_upload=self.now,
                close=lambda: self.closed.append(options),
            )
            self.created.append(stream)
            return stream

        self.sessions = Sessions(start, idle_seconds=30, clock=lambda: self.now)
        self.addCleanup(self.sessions.close)

    def test_only_one_capture_runs_until_stopped(self):
        stream = self.sessions.start("first")
        self.assertIs(self.sessions.get(stream.id), stream)
        with self.assertRaises(Busy):
            self.sessions.start("second")
        self.sessions.stop(stream.id)
        self.sessions.stop(stream.id)
        with self.assertRaises(Ended):
            self.sessions.get(stream.id)
        self.assertEqual(self.closed, ["first"])
        self.assertIsNot(self.sessions.start("second"), stream)

    def test_availability_includes_draining_and_closed_sessions(self):
        pending = []
        self.sessions.start("capture")
        self.now = 31
        self.sessions.expire(pending.append)
        try:
            with self.assertRaises(Busy):
                self.sessions.check_available()
        finally:
            pending[0]()
        self.sessions.check_available()
        self.sessions.close()
        with self.assertRaises(Ended):
            self.sessions.check_available()

    def test_an_active_upload_renews_the_expiry(self):
        stream = self.sessions.start("capture")
        stream.last_upload = 20
        self.now = 31
        self.sessions.expire()
        self.assertIs(stream, self.sessions.get(stream.id))
        self.now = 51
        self.sessions.expire()
        with self.assertRaises(Ended):
            self.sessions.get(stream.id)
        self.assertEqual(self.closed, ["capture"])

    def test_closing_the_server_releases_the_active_capture(self):
        self.sessions.start("capture")
        self.sessions.close()
        self.sessions.close()
        self.assertEqual(self.closed, ["capture"])


if __name__ == "__main__":
    unittest.main()
