from contextlib import nullcontext
from ipaddress import IPv4Address, IPv4Network
import codecs
import json
import re
import socket
import time
from urllib.parse import urlsplit

REQUEST_TIMEOUT = 3
MAX_REPLY_BYTES = 65536
REQUEST_ID = 1
VIDEO_PLAYER = 1
KODI_NETWORKS = (
    IPv4Network("10.0.0.0/8"),
    IPv4Network("127.0.0.0/8"),
    IPv4Network("169.254.0.0/16"),
    IPv4Network("172.16.0.0/12"),
    IPv4Network("192.168.0.0/16"),
)
DISPLAY_LABELS = ("System.ScreenMode", "System.ScreenResolution")
DISPLAY_MODE = re.compile(
    r"^\s*([1-9]\d*)\s*[x×]\s*([1-9]\d*)p?\s*@\s*(\d+(?:[.,]\d+)?)\s*(?:Hz)?\s*(?:-|$)",
    re.IGNORECASE,
)
PLAYER_LABELS = {
    "fps": "Player.Process(videofps)",
    "videoDecoder": "Player.Process(videodecoder)",
    "audioDecoder": "Player.Process(audiodecoder)",
    "audioSampleRate": "Player.Process(audiosamplerate)",
    "audioLayout": "Player.Process(audiochannels)",
}


def local_kodi_host(host):
    address = IPv4Address(str(host))
    if not any(address in network for network in KODI_NETWORKS):
        raise ValueError("Kodi requires a local IPv4 address.")
    return str(address)


class Kodi:
    def __init__(self, host, port):
        self.host = host
        self.port = port

    def display_mode(self):
        with socket.create_connection((self.host, self.port), timeout=REQUEST_TIMEOUT) as connection:
            labels = RpcConnection(connection).request("XBMC.GetInfoLabels", {"labels": list(DISPLAY_LABELS)})
        if isinstance(labels, dict):
            for label in DISPLAY_LABELS:
                text = labels.get(label)
                match = DISPLAY_MODE.match(text) if isinstance(text, str) else None
                if match is None:
                    continue
                width, height, refresh = match.groups()
                fps = float(refresh.replace(",", "."))
                if fps > 0:
                    return {"width": int(width), "height": int(height), "fps": fps}
        raise ValueError("Kodi did not report a display size and refresh rate.")

    def play(self, hls_port, playlist_path, send_guard=nullcontext):
        address = (self.host, self.port)
        try:
            with socket.create_connection(address, timeout=REQUEST_TIMEOUT) as connection:
                mac_ip = connection.getsockname()[0]
                url = f"http://{mac_ip}:{hls_port}{playlist_path}"
                result = RpcConnection(connection).request("Player.Open", {"item": {"file": url}}, send_guard)
        except OSError as error:
            raise RuntimeError(f"Kodi did not answer at {self.host}:{self.port}. Select Play on Kodi to retry.") from error
        if result != "OK":
            raise RuntimeError("Kodi could not start the HLS stream.")

    def telemetry(self, playlist_path):
        with socket.create_connection((self.host, self.port), timeout=REQUEST_TIMEOUT) as connection:
            rpc = RpcConnection(connection)
            player = {"playerid": VIDEO_PLAYER}
            item = rpc.request("Player.GetItem", {**player, "properties": ["file"]})
            file = (item or {}).get("item", {}).get("file", "")
            if urlsplit(file).path != playlist_path:
                return None
            properties = [
                "speed", "cachepercentage", "time", "currentvideostream", "currentaudiostream",
            ]
            playback = rpc.request("Player.GetProperties", {**player, "properties": properties})
            if playback is None:
                return None
            labels = rpc.request("XBMC.GetInfoLabels", {"labels": list(PLAYER_LABELS.values())}) or {}
            return {
                "speed": playback.get("speed"),
                "cachePercent": playback.get("cachepercentage"),
                "time": playback.get("time"),
                "video": playback.get("currentvideostream"),
                "audio": playback.get("currentaudiostream"),
                **{name: labels.get(label) or None for name, label in PLAYER_LABELS.items()},
            }


class RpcConnection:
    def __init__(self, connection):
        self._connection = connection
        self._utf8 = codecs.getincrementaldecoder("utf-8")()
        self._pending = ""

    def request(self, method, params, send_guard=nullcontext):
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": REQUEST_ID,
            "method": method,
            "params": params,
        }).encode("utf-8")
        with send_guard():
            self._connection.sendall(body)
        return self._read_reply().get("result")

    def _read_reply(self):
        decoder = json.JSONDecoder()
        bytes_left = MAX_REPLY_BYTES
        deadline = time.monotonic() + REQUEST_TIMEOUT
        while bytes_left > 0:
            seconds_left = deadline - time.monotonic()
            if seconds_left <= 0:
                break
            self._connection.settimeout(seconds_left)
            chunk = self._connection.recv(min(bytes_left, 4096))
            if not chunk:
                break
            bytes_left -= len(chunk)
            try:
                self._pending += self._utf8.decode(chunk)
            except UnicodeDecodeError as error:
                raise OSError("Kodi sent invalid UTF-8.") from error
            self._pending = self._pending.lstrip()
            while self._pending:
                try:
                    reply, end = decoder.raw_decode(self._pending)
                except json.JSONDecodeError:
                    break
                self._pending = self._pending[end:].lstrip()
                if isinstance(reply, dict) and reply.get("id") == REQUEST_ID:
                    return reply
        raise TimeoutError("Kodi did not return a complete JSON-RPC response.")
