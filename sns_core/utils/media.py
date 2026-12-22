import os
import shutil
import subprocess
import tempfile
import time
from typing import BinaryIO, Callable
from urllib.parse import urlsplit

import requests

from sns_core.clients.weverse import MAX_BYTES, VideoUnavailable

STREAM_CHUNK_BYTES = 65536
VIDEO_DOWNLOAD_TIMEOUT = (10, 30)
MAX_VIDEO_URL_LENGTH = 1500


class VideoTooLarge(Exception):
    """The downloader verified that the video exceeds its byte limit."""


def _is_safe_https_url(value: str) -> bool:
    if (
        not isinstance(value, str)
        or len(value) > MAX_VIDEO_URL_LENGTH
        or any(c.isspace() or ord(c) < 32 or c in '<>()\\' for c in value)
    ):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme == 'https' and bool(parsed.netloc) and parsed.path.startswith('/')
    except ValueError:
        return False


def download_m3u8_to_mp4(m3u8_url: str, output_path: str) -> str | None:
    command = [
        "ffmpeg",
        "-i",
        m3u8_url,
        "-c",
        "copy",
        "-bsf:a",
        "aac_adtstoasc",
        output_path,
    ]

    try:
        subprocess.run(command, check=True)
        return output_path
    except subprocess.CalledProcessError:
        return None


def download_http_video(
    url: str,
    file: BinaryIO,
    limit: int = MAX_BYTES,
    http_get: Callable[..., requests.Response] | None = None,
    *,
    report_oversize: bool = False,
) -> bool:
    if not _is_safe_https_url(url):
        raise VideoUnavailable('Untrusted video URL')
    get = http_get or requests.get
    try:
        with get(url, stream=True, timeout=VIDEO_DOWNLOAD_TIMEOUT) as response:
            if response.status_code in (404, 410):
                raise VideoUnavailable('Video unavailable')
            response.raise_for_status()
            content_type = (response.headers.get('Content-Type') or '').lower()
            if content_type.startswith('text/'):
                raise VideoUnavailable('Invalid video content type')
            length = response.headers.get('Content-Length')
            if length is not None:
                try:
                    if int(length) > limit:
                        if report_oversize:
                            raise VideoTooLarge()
                        return False
                except ValueError:
                    pass
            total = 0
            for chunk in response.iter_content(chunk_size=STREAM_CHUNK_BYTES):
                if not chunk:
                    continue
                total += len(chunk)
                if total > limit:
                    if report_oversize:
                        raise VideoTooLarge()
                    return False
                file.write(chunk)
            if total == 0:
                raise VideoUnavailable('Empty video')
            file.seek(0)
            return True
    except VideoUnavailable:
        raise
    except requests.RequestException:
        raise RuntimeError('Video download failed') from None


def download_m3u8_video(
    url: str,
    file: BinaryIO,
    limit: int = MAX_BYTES,
    downloader: Callable[[str, str], str | None] = download_m3u8_to_mp4,
) -> bool:
    if not _is_safe_https_url(url):
        raise VideoUnavailable('Untrusted video URL')
    with tempfile.TemporaryDirectory(prefix='sns-video-') as tmp_dir:
        out_path = os.path.join(tmp_dir, 'video.mp4')
        result = downloader(url, out_path)
        if not result or not os.path.exists(result):
            return False
        size = os.path.getsize(result)
        if size == 0:
            raise VideoUnavailable('Empty video')
        if size > limit:
            return False
        with open(result, 'rb') as src:
            shutil.copyfileobj(src, file)
        file.seek(0)
        return True


def download_media_video(url: str, file: BinaryIO, limit: int = MAX_BYTES) -> bool:
    if not _is_safe_https_url(url):
        raise VideoUnavailable('Untrusted video URL')
    if urlsplit(url).path.lower().endswith('.m3u8'):
        return download_m3u8_video(url, file, limit)
    return download_http_video(url, file, limit)


def download_videos_to_local(videos: list[str]) -> list[str | None]:
    """下載多個影片 URL 到本地"""
    if not videos:
        return []

    file_paths = []
    for video in videos:
        file_path = download_m3u8_to_mp4(video, f"{time.time()}.mp4")
        file_paths.append(file_path)

    return file_paths


def download_video_to_local(video_url: str, filename: str | None = None) -> str | None:
    """下載單一影片 URL 到本地"""
    if filename is None:
        filename = f"{time.time()}.mp4"

    file_path = download_m3u8_to_mp4(video_url, filename)
    print(f"下載完成: {file_path}")
    return file_path


def cleanup_local_files(file_paths: list[str]) -> None:
    """清理本地暫存檔案"""
    for file_path in file_paths:
        if file_path and os.path.exists(file_path):
            os.remove(file_path)


__all__ = [
    "download_m3u8_to_mp4",
    "download_http_video",
    "download_m3u8_video",
    "download_media_video",
    "download_video_to_local",
    "download_videos_to_local",
    "cleanup_local_files",
]
