"""Accepted upload formats and private playback conversion (docs/domains/visit.md)."""

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 64 * 1024 * 1024
MAX_DURATION = 120
MAX_VIDEO_PIXELS = 4096 * 2304
HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx"}
STILL_BRANDS = HEIF_BRANDS | {b"mif1", b"msf1", b"avif", b"avis"}
MOV_INPUT = ["-protocol_whitelist", "file", "-f", "mov", "-max_streams", "64"]
CODEC_ERRORS = (subprocess.CalledProcessError, subprocess.TimeoutExpired)


@dataclass(frozen=True)
class MediaFormat:
    upload_types: frozenset[str]
    output_extension: str
    output_type: str


JPEG = MediaFormat(frozenset({"image/jpeg", "image/jpg", "image/pjpeg"}), ".jpg", "image/jpeg")
HEIF = MediaFormat(
    frozenset({"image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"}),
    ".jpg",
    "image/jpeg",
)
VIDEO = MediaFormat(
    frozenset(
        {"video/mp4", "video/quicktime", "video/x-quicktime", "video/x-m4v", "application/mp4"}
    ),
    ".mp4",
    "video/mp4",
)
FORMATS = {".jpeg": JPEG, ".jpg": JPEG, ".heic": HEIF, ".heif": HEIF, ".mov": VIDEO, ".mp4": VIDEO}


def extension(filename: str) -> str:
    return Path(filename).suffix.lower()


def media_format(filename: str) -> MediaFormat | None:
    if any(
        character in "/\\" or ord(character) < 32 or ord(character) == 127 for character in filename
    ):
        return None
    return FORMATS.get(extension(filename))


def brands(source: Path) -> set[bytes]:
    with source.open("rb") as media:
        header = media.read(4096)
    size = int.from_bytes(header[:4], "big")
    if header[4:8] != b"ftyp" or not 16 <= size <= len(header) or size % 4:
        return set()
    return {header[8:12]} | {header[index : index + 4] for index in range(16, size, 4)}


def codec(command: list[str], directory: Path, timeout: int, *, probe: bool = False) -> bytes:
    return subprocess.run(
        ["prlimit", "--as=1610612736", f"--fsize={MAX_BYTES}", "--core=0", "--", *command],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if probe else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=directory,
        env={
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C",
            "TMPDIR": str(directory),
            "OMP_NUM_THREADS": "2",
        },
        timeout=timeout,
        check=True,
    ).stdout


def video_tracks(source: Path, *, legacy: bool = False) -> tuple[int, int | None]:
    file_brands = brands(source)
    if not file_brands or file_brands & STILL_BRANDS:
        raise ValueError("Not a supported video container")
    data = json.loads(
        codec(
            [
                "ffprobe",
                "-v",
                "error",
                *MOV_INPUT,
                "-show_entries",
                "format=duration:stream=index,codec_type,codec_name,pix_fmt,width,height,duration:"
                "stream_disposition=attached_pic",
                "-of",
                "json",
                str(source),
            ],
            source.parent,
            10,
            probe=True,
        )
    )
    streams = data["streams"]
    video = [
        track
        for track in streams
        if track["codec_type"] == "video" and not track["disposition"]["attached_pic"]
    ]
    audio = [track for track in streams if track["codec_type"] == "audio"]
    if len(video) != 1 or not 0 < float(data["format"]["duration"]) <= MAX_DURATION:
        raise ValueError("Unsupported video tracks or duration")
    track = video[0]
    width, height = track["width"], track["height"]
    if (
        track["codec_name"] not in {"h264", "hevc"}
        or not (0 < width <= 4096 and 0 < height <= 4096 and width * height <= MAX_VIDEO_PIXELS)
        or not 0 < float(track.get("duration", data["format"]["duration"])) <= MAX_DURATION
    ):
        raise ValueError("Unsupported video codec, duration or dimensions")
    if legacy and (
        len(audio) > 1
        or len(streams) != len(video) + len(audio)
        or any(item["codec_name"] != "aac" for item in audio)
        or track["codec_name"] != "h264"
        or track["pix_fmt"] != "yuv420p"
        or max(width, height) > 1920
    ):
        raise ValueError("Not a browser-compatible legacy MP4")
    return track["index"], audio[0]["index"] if audio else None


def ffmpeg_input(source: Path) -> list[str]:
    return [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-filter_threads",
        "2",
        *MOV_INPUT,
        "-threads",
        "2",
        "-max_pixels",
        str(MAX_VIDEO_PIXELS),
        "-i",
        str(source),
    ]


def stream_maps(tracks: tuple[int, int | None]) -> list[str]:
    video, audio = tracks
    return ["-map", f"0:{video}", *([] if audio is None else ["-map", f"0:{audio}"])]


def verify_mp4(filename: str) -> bool:
    source = Path(filename).absolute()
    try:
        tracks = video_tracks(source, legacy=True)
        codec([*ffmpeg_input(source), *stream_maps(tracks), "-f", "null", "-"], source.parent, 45)
    except (*CODEC_ERRORS, ValueError, KeyError, TypeError):
        return False
    return True


def convert_media(source: Path, output: Path, file_format: MediaFormat) -> bool:
    try:
        if file_format == VIDEO:
            tracks = video_tracks(source)
            codec(
                [
                    *ffmpeg_input(source),
                    *stream_maps(tracks),
                    "-vf",
                    "scale=w='min(1920,iw)':h='min(1920,ih)':"
                    "force_original_aspect_ratio=decrease:force_divisible_by=2,sidedata=mode=delete",
                    "-c:v",
                    "libx264",
                    "-threads:v",
                    "2",
                    "-pix_fmt",
                    "yuv420p",
                    "-preset",
                    "veryfast",
                    "-fpsmax",
                    "60",
                    "-maxrate",
                    "3500k",
                    "-bufsize",
                    "7000k",
                    "-c:a",
                    "aac",
                    "-ac",
                    "2",
                    "-ar",
                    "48000",
                    "-b:a",
                    "128k",
                    "-map_metadata",
                    "-1",
                    "-map_metadata:s",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-t",
                    str(MAX_DURATION),
                    "-movflags",
                    "+faststart",
                    str(output),
                ],
                source.parent,
                100,
            )
            video_tracks(output, legacy=True)
        else:
            if file_format == JPEG:
                with source.open("rb") as media:
                    if media.read(3) != b"\xff\xd8\xff":
                        return False
                decoder = "JPEG"
            else:
                file_brands = brands(source)
                if not file_brands & HEIF_BRANDS or file_brands & {b"avif", b"avis"}:
                    return False
                decoder = "HEIC"
            codec(
                [
                    "convert",
                    "-regard-warnings",
                    "-limit",
                    "thread",
                    "2",
                    "-limit",
                    "width",
                    "8192",
                    "-limit",
                    "height",
                    "8192",
                    "-limit",
                    "memory",
                    "448MiB",
                    "-limit",
                    "map",
                    "0",
                    "-limit",
                    "disk",
                    "0",
                    f"{decoder}:{source}[0]",
                    "-auto-orient",
                    "-strip",
                    "-resize",
                    "1920x1920>",
                    "-colorspace",
                    "sRGB",
                    "-quality",
                    "88",
                    f"JPEG:{output}",
                ],
                source.parent,
                35,
            )
    except (*CODEC_ERRORS, ValueError, KeyError, TypeError):
        return False
    return 0 < output.stat().st_size <= MAX_BYTES
