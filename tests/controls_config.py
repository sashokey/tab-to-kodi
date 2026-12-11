import sys
from unittest.mock import patch

from test_head import Handler, Kodi, MemoryAppServer, MemoryConnection, preflight
from preferences import Preferences


def defaults():
    with MemoryAppServer(8090, "ffmpeg", Kodi("127.0.0.1", 9090), 20_000_000) as app:
        connection = MemoryConnection("/api/settings", "GET", "Host: localhost:8090\r\n")
        with patch.object(Preferences, "read", return_value={}):
            Handler(connection, ("127.0.0.1", 0), app)
        return connection.output.split(b"\r\n\r\n", 1)[1].decode()


if __name__ == "__main__":
    print(preflight(sys.stdin.buffer.read()) if sys.argv[1:] == ["check"] else defaults())
