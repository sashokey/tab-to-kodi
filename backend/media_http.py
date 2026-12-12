import re
from io import BytesIO

from hls import HlsLimitExceeded, HlsReorderExceeded, PLAYLIST_NAME, SEGMENT_NAME
from http_transport import CONNECTION_ERRORS, RequestError, content_length


MAX_CHUNK_BYTES = 24 * 1024 * 1024
CHUNK_SIZE = re.compile(rb"[0-9a-fA-F]{1,16}")


def content_type(filename):
    if filename == PLAYLIST_NAME:
        return "application/vnd.apple.mpegurl"
    if SEGMENT_NAME.fullmatch(filename):
        return "video/mp2t"
    raise RequestError(404, "Not found.")


class HlsUpload:
    def __init__(self, headers, source):
        self.headers = headers
        self.source = source

    def receive(self, buffer, filename):
        content_type(filename)
        try:
            buffer.receive(filename, self.read_body)
        except HlsLimitExceeded as error:
            raise RequestError(413, str(error)) from error
        except HlsReorderExceeded as error:
            raise RequestError(409, str(error)) from error
        except FileNotFoundError as error:
            raise RequestError(404, "This capture has ended.") from error
        except ValueError as error:
            raise RequestError(400, str(error)) from error

    def read_body(self, reserve):
        encodings = self.headers.get_all("Transfer-Encoding", [])
        lengths = self.headers.get_all("Content-Length", [])
        body = BytesIO()
        if not lengths and [value.lower() for value in encodings] == ["chunked"]:
            self._read_chunks(body, reserve)
        else:
            length = content_length(self.headers)
            if length is None:
                raise RequestError(400, "Invalid HLS upload framing.")
            reserve(length)
            self._copy(body, length)
        return body.getvalue()

    def _read_chunks(self, body, reserve):
        while True:
            header = self.source.readline(128)
            size = header[:-2].split(b";", 1)[0]
            if not header.endswith(b"\r\n") or not CHUNK_SIZE.fullmatch(size):
                raise RequestError(400, "Invalid HLS chunk size.")
            length = int(size, 16)
            reserve(body.tell() + length)
            self._copy(body, length)
            if self.source.read(2) != b"\r\n":
                raise RequestError(400, "Incomplete HLS chunk.")
            if not length:
                return

    def _copy(self, body, length):
        while length:
            data = self.source.read(min(length, 64 * 1024))
            if not data:
                raise RequestError(400, "Incomplete HLS upload.")
            body.write(data)
            length -= len(data)


def send_hls(stream, filename, peer, method, reply):
    if peer not in ("127.0.0.1", stream.kodi.host):
        raise RequestError(403, "HLS is available to Kodi.")
    media_type = content_type(filename)
    count_segment = method == "GET" and peer == stream.kodi.host and filename != PLAYLIST_NAME
    try:
        with stream.hls.read(filename) as body:
            reply(200, body, media_type)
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


def receive_chunk(stream, headers, source):
    try:
        size = content_length(headers)
    except ValueError as error:
        stream.telemetry.record(uploadErrors=1)
        raise RequestError(400, "Invalid chunk framing.") from error
    if size is None:
        stream.telemetry.record(uploadErrors=1)
        raise RequestError(411, "Invalid chunk size.")
    if not 0 < size <= MAX_CHUNK_BYTES:
        stream.telemetry.record(uploadErrors=1)
        raise RequestError(413, "The capture chunk is too large or empty.")
    try:
        stream.check_upload()
    except ValueError as error:
        stream.telemetry.record(uploadErrors=1)
        raise RequestError(503, str(error)) from error
    try:
        data = source.read(size)
    except CONNECTION_ERRORS:
        stream.telemetry.record(uploadErrors=1)
        raise
    if len(data) != size:
        stream.telemetry.record(uploadErrors=1)
        raise RequestError(400, "The capture chunk was incomplete.")
    try:
        stream.upload(data)
    except (BrokenPipeError, ValueError) as error:
        stream.telemetry.record(uploadErrors=1)
        detail = stream.process_error() or "The HLS process stopped receiving video."
        raise RequestError(503, detail) from error
