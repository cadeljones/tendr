"""Fixed, bounded media requests over a private Unix stream socket."""

import logging
import os
import socket
from pathlib import Path
from struct import Struct
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO

from tendr.media_formats import FORMATS, MAX_BYTES, convert_media, verify_mp4

SOCKET = Path("/run/tendr-codec/codec.sock")
MODES = ("legacy", ".jpeg", ".jpg", ".heic", ".heif", ".mov", ".mp4")
HEADER = Struct("!BI")
CHUNK = 256 * 1024
TIME_LIMIT = 150
logger = logging.getLogger(__name__)


def set_deadline(peer: socket.socket, deadline: float) -> None:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Codec deadline expired")
    peer.settimeout(remaining)


def send(peer: socket.socket, data: bytes, deadline: float) -> None:
    set_deadline(peer, deadline)
    peer.sendall(data)


def receive(peer: socket.socket, maximum: int, deadline: float) -> bytes:
    set_deadline(peer, deadline)
    data = peer.recv(maximum)
    if not data:
        raise OSError("Incomplete codec exchange")
    return data


def receive_header(peer: socket.socket, deadline: float) -> tuple[int, int]:
    data = b""
    while len(data) < HEADER.size:
        data += receive(peer, HEADER.size - len(data), deadline)
    return HEADER.unpack(data)


def send_file(peer: socket.socket, source: BinaryIO, length: int, deadline: float) -> None:
    while length:
        data = source.read(min(CHUNK, length))
        if not data:
            raise OSError("Incomplete codec file")
        send(peer, data, deadline)
        length -= len(data)


def receive_file(peer: socket.socket, target: BinaryIO, length: int, deadline: float) -> None:
    while length:
        data = receive(peer, min(CHUNK, length), deadline)
        target.write(data)
        length -= len(data)


def request(source: Path, output: Path, *, legacy: bool) -> bool:
    mode = MODES.index("legacy" if legacy else source.suffix)
    length = source.stat().st_size
    if not 0 < length <= MAX_BYTES:
        return False
    deadline = monotonic() + TIME_LIMIT
    with socket.socket(socket.AF_UNIX) as peer, source.open("rb") as media:
        set_deadline(peer, deadline)
        peer.connect(str(SOCKET))
        send(peer, HEADER.pack(mode, length), deadline)
        send_file(peer, media, length, deadline)
        status, size = receive_header(peer, deadline)
        if status == 0 and size == 0:
            return False
        valid_size = size == 0 if legacy else 0 < size <= MAX_BYTES
        if status != 1 or not valid_size:
            raise OSError("Invalid codec response")
        if not legacy:
            with output.open("wb") as target:
                receive_file(peer, target, size, deadline)
        return True


def serve(peer: socket.socket) -> None:
    deadline = monotonic() + 5
    mode, size = receive_header(peer, deadline)
    if mode >= len(MODES) or not 0 < size <= MAX_BYTES:
        raise OSError("Invalid codec request")
    suffix = MODES[mode]
    legacy = suffix == "legacy"
    file_format = FORMATS[".mp4" if legacy else suffix]
    with TemporaryDirectory() as directory:
        source = Path(directory) / ("source.mp4" if legacy else f"source{suffix}")
        output = Path(directory) / f"playback{file_format.output_extension}"
        with source.open("wb") as target:
            receive_file(peer, target, size, monotonic() + 20)
        valid = verify_mp4(str(source)) if legacy else convert_media(source, output, file_format)
        length = output.stat().st_size if valid and not legacy else 0
        deadline = monotonic() + 20
        send(peer, HEADER.pack(int(valid), length), deadline)
        if length:
            with output.open("rb") as media:
                send_file(peer, media, length, deadline)


def main() -> None:
    with socket.socket(socket.AF_UNIX) as listener:
        SOCKET.unlink(missing_ok=True)
        os.umask(0o117)
        listener.bind(str(SOCKET))
        os.umask(0o077)
        listener.listen(2)
        while True:
            peer, _ = listener.accept()
            with peer:
                try:
                    serve(peer)
                except OSError as error:
                    logger.warning("Codec exchange failed: %s", type(error).__name__)


if __name__ == "__main__":
    main()
