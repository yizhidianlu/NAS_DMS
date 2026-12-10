"""视频参数探测、哈希与预览兼容性。

ffprobe / ffmpeg 通过子进程调用；缺失时不抛异常，而是把 meta 标成 unavailable，
让入库照常进行并在面板上提示——宁可入库成功而元数据待补，也不能因为
探测工具没装就把临床数据挡在门外。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import settings
from ..media_types import IMAGE_FORMATS, is_image_name

FFPROBE = os.environ.get("ENTTI_FFPROBE", "ffprobe")
FFMPEG = os.environ.get("ENTTI_FFMPEG", "ffmpeg")

_TIMEOUT = 60


def tools_available() -> Dict[str, bool]:
    return {"ffprobe": shutil.which(FFPROBE) is not None,
            "ffmpeg": shutil.which(FFMPEG) is not None}


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _fps(rate: Optional[str]) -> Optional[float]:
    """ffprobe 给的是 '30000/1001' 这种分数，化成小数。"""
    if not rate or rate in ("0/0", "0"):
        return None
    try:
        if "/" in rate:
            num, den = rate.split("/", 1)
            den_f = float(den)
            return round(float(num) / den_f, 3) if den_f else None
        return round(float(rate), 3)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def probe_image(path: Path, suffix: Optional[str] = None) -> Dict[str, Any]:
    """Decode raster contents, including JPEGs with MPF auxiliary images."""
    from PIL import Image, ImageOps
    try:
        if path.stat().st_size > settings.image_upload_max_bytes:
            raise ValueError("图片不能超过 32 MB")
        with Image.open(path) as im:
            supplied_suffix = (suffix or path.suffix).lower()
            if supplied_suffix not in IMAGE_FORMATS:
                raise ValueError("不支持的图片扩展名")
            # Pillow identifies JPEGs carrying an MPF index as MPO. The first
            # frame is still a normal JPEG; retain all original bytes/metadata
            # and use that primary image for dimensions and thumbnails.
            source_format = im.format
            fmt = 'JPEG' if source_format == 'MPO' else source_format
            if fmt not in IMAGE_FORMATS.values():
                raise ValueError("图片实际格式 %s 不支持，仅支持 JPG、PNG、WebP、BMP" % source_format)
            # Keep original bytes. Correct only the archive extension, never transcode.
            actual_suffix = supplied_suffix if IMAGE_FORMATS[supplied_suffix] == fmt else {
                'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp', 'BMP': '.bmp'}[fmt]
            if im.width * im.height > 40_000_000:
                raise ValueError("图片超过 4000 万像素，请缩小后上传")
            im.verify()
        with Image.open(path) as im:
            im.load()
            oriented = ImageOps.exif_transpose(im)
            return {"available": True, "media_type": "image", "codec": fmt.lower(),
                    "source_format": source_format,
                    "actual_suffix": actual_suffix,
                    "suffix_mismatch": actual_suffix != supplied_suffix,
                    "width": oriented.width, "height": oriented.height,
                    "duration": None, "fps": None}
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        return {"available": False, "media_type": "image",
                "error": "无法读取图片：%s" % exc}


def probe(path: Path) -> Dict[str, Any]:
    """读时长、分辨率、帧率、编码。失败时返回 {'available': False, 'error': ...}。"""
    if is_image_name(path.name):
        return probe_image(path)
    if shutil.which(FFPROBE) is None:
        return {"available": False, "error": "ffprobe 未安装"}
    try:
        out = subprocess.run(
            [FFPROBE, "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, timeout=_TIMEOUT, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"available": False, "error": "ffprobe 调用失败：%s" % exc}
    if out.returncode != 0:
        msg = (out.stderr or b"").decode("utf-8", "replace").strip()[:200]
        return {"available": False, "error": msg or "ffprobe 返回非零"}

    try:
        data = json.loads(out.stdout.decode("utf-8", "replace"))
    except ValueError as exc:
        return {"available": False, "error": "ffprobe 输出无法解析：%s" % exc}

    video = next((s for s in data.get("streams", [])
                  if s.get("codec_type") == "video"), None)
    fmt = data.get("format", {})
    duration = fmt.get("duration") or (video or {}).get("duration")
    try:
        duration = round(float(duration), 2) if duration else None
    except (TypeError, ValueError):
        duration = None

    return {
        "available": True,
        "duration": duration,
        "width": (video or {}).get("width"),
        "height": (video or {}).get("height"),
        "fps": _fps((video or {}).get("avg_frame_rate")
                    or (video or {}).get("r_frame_rate")),
        "codec": (video or {}).get("codec_name"),
        "format_name": fmt.get("format_name"),
    }


def inspect_media(meta: Dict[str, Any], suffix: str) -> Tuple[List[Dict[str, str]], bool]:
    """Retain image decode errors and preview capability; video QC is retired."""
    if is_image_name('file' + suffix):
        if meta.get("available"):
            return [], False
        return [{"code": "image_invalid", "message": meta.get("error", "图片无法读取")}], False
    playable = (bool(meta.get("available"))
                and (meta.get("codec") or "").lower() in settings.playable_codecs
                and suffix.lower() in settings.playable_containers)
    return [], playable


def make_thumbnail(src: Path, dest: Path, at_seconds: float = 1.0) -> Optional[Path]:
    """抽一帧做缩略图。失败返回 None——缩略图缺失不影响入库。"""
    if is_image_name(src.name):
        from PIL import Image, ImageOps
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(src) as im:
                im = ImageOps.exif_transpose(im)
                im.thumbnail((640, 640))
                im.convert("RGB").save(dest, "JPEG", quality=85)
            return dest
        except (OSError, ValueError):
            return None
    if shutil.which(FFMPEG) is None:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(
            [FFMPEG, "-v", "error", "-y", "-ss", str(at_seconds), "-i", str(src),
             "-frames:v", "1", "-vf", "scale=320:-2", str(dest)],
            capture_output=True, timeout=_TIMEOUT, check=False)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return dest if r.returncode == 0 and dest.exists() else None
