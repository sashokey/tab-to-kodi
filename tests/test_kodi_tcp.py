import http.client
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from kodi import Kodi


class KodiTCPTest(unittest.TestCase):
    def setUp(self):
        http_patch = patch.object(http.client, "HTTPConnection")
        connect_patch = patch("socket.create_connection")
        self.http = http_patch.start()
        self.connect = connect_patch.start()
        self.addCleanup(http_patch.stop)
        self.addCleanup(connect_patch.stop)

    def test_player_open_connects_directly_to_kodi_tcp(self):
        tcp = self.connect.return_value.__enter__.return_value
        tcp.getsockname.return_value = ("192.0.2.10", 51000)
        tcp.recv.side_effect = [
            b'{"jsonrpc":"2.0","method":"Player.OnPlay"}{"jsonr',
            b'pc":"2.0","id":1,"result":"OK"}',
        ]
        Kodi("192.0.2.42", 9090).play(8090, "/hls/capture/tab.m3u8")
        self.http.assert_not_called()
        self.connect.assert_called_once_with(("192.0.2.42", 9090), timeout=3)
        self.assertEqual(json.loads(tcp.sendall.call_args.args[0]), {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "Player.Open",
            "params": {"item": {"file": "http://192.0.2.10:8090/hls/capture/tab.m3u8"}},
        })

    def test_partial_utf8_after_success_does_not_delay_open(self):
        tcp = self.connect.return_value.__enter__.return_value
        tcp.getsockname.return_value = ("127.0.0.1", 51000)
        tcp.recv.side_effect = [b'{"id":1,"result":"OK"}{"method":"Player.OnPlay","data":"\xc3', TimeoutError()]
        Kodi("127.0.0.1", 9090).play(8090, "/hls/capture/tab.m3u8")
        self.assertEqual(tcp.recv.call_count, 1)

    def test_notification_continuation_does_not_hide_the_next_reply(self):
        tcp = self.connect.return_value.__enter__.return_value
        tcp.recv.side_effect = [
            b'{"id":1,"result":{"item":{"file":"/video"}}}{"method":"Player.OnPlay","data":"\xc3',
            b'\xa9"}{"id":1,"result":{"speed":1}}',
            b'{"id":1,"result":{"Player.Process(videodecoder)":"d\xc3',
            b'\xa9coder"}}',
            b"",
        ]
        stats = Kodi("127.0.0.1", 9090).telemetry("/video")
        self.assertEqual((stats["speed"], stats["videoDecoder"]), (1, "décoder"))

    def test_reports_the_configured_address_if_kodi_is_unreachable(self):
        self.connect.side_effect = ConnectionRefusedError
        with self.assertRaisesRegex(RuntimeError, r"192\.0\.2\.42:9999"):
            Kodi("192.0.2.42", 9999).play(8090, "/hls/capture/tab.m3u8")
        self.http.assert_not_called()

    def test_reads_matching_stream_using_supported_process_labels(self):
        tcp = self.connect.return_value.__enter__.return_value
        tcp.recv.side_effect = [
            json.dumps({"id": 1, "result": {"item": {
                "file": "http://192.0.2.10:8090/hls/capture/tab.m3u8"
            }}}).encode(),
            json.dumps({"id": 1, "result": {
                "speed": 1, "cachepercentage": 100,
                "time": {"seconds": 9}, "currentvideostream": {"codec": "h264", "width": 1920}
            }}).encode(),
            json.dumps({"id": 1, "result": {
                "Player.Process(videofps)": "59.940", "Player.Process(videodecoder)": "amc-h264"
            }}).encode(),
        ]
        stats = Kodi("192.0.2.42", 9090).telemetry("/hls/capture/tab.m3u8")
        self.assertEqual(stats["cachePercent"], 100)
        self.assertEqual(stats["fps"], "59.940")
        self.assertEqual(stats["videoDecoder"], "amc-h264")
        labels = json.loads(tcp.sendall.call_args.args[0])["params"]["labels"]
        self.assertEqual(set(labels), {
            "Player.Process(videofps)", "Player.Process(videodecoder)", "Player.Process(audiodecoder)",
            "Player.Process(audiosamplerate)", "Player.Process(audiochannels)",
        })

    def test_ignores_player_data_for_another_video(self):
        tcp = self.connect.return_value.__enter__.return_value
        tcp.recv.return_value = b'{"id":1,"result":{"item":{"file":"other.mp4"}}}'
        result = Kodi("192.0.2.42", 9090).telemetry("/hls/capture/tab.m3u8")
        self.assertIsNone(result)
        self.assertEqual(tcp.sendall.call_count, 1)

    def test_reads_the_precise_screen_mode_when_no_video_is_playing(self):
        tcp = self.connect.return_value.__enter__.return_value
        tcp.recv.return_value = json.dumps({"id": 1, "result": {
            "System.ScreenMode": "1920x1080 @ 59.940060 - Full Screen",
            "System.ScreenResolution": "1920x1080 @ 59.94 Hz - Full screen",
        }}).encode()
        self.assertEqual(Kodi("192.0.2.42", 9090).display_mode(), {
            "width": 1920, "height": 1080, "fps": 59.94006,
        })
        tcp.sendall.assert_called_once()
        query = json.loads(tcp.sendall.call_args.args[0])
        self.assertEqual(query["method"], "XBMC.GetInfoLabels")
        self.assertEqual(query["params"]["labels"], ["System.ScreenMode", "System.ScreenResolution"])

    def test_falls_back_to_the_screen_resolution_label(self):
        tcp = self.connect.return_value.__enter__.return_value
        tcp.recv.return_value = json.dumps({"id": 1, "result": {
            "System.ScreenMode": "Full Screen",
            "System.ScreenResolution": "1280x720p @ 50,00 Hz - Full screen",
        }}).encode()
        self.assertEqual(Kodi("192.0.2.42", 9090).display_mode(), {"width": 1280, "height": 720, "fps": 50})

    def test_reports_a_missing_display_refresh_rate(self):
        tcp = self.connect.return_value.__enter__.return_value
        tcp.recv.return_value = b'{"id":1,"result":{"System.ScreenResolution":"1920x1080"}}'
        with self.assertRaisesRegex(ValueError, "refresh rate"):
            Kodi("192.0.2.42", 9090).display_mode()


if __name__ == "__main__":
    unittest.main()
