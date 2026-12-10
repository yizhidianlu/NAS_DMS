"""Shared media classification; existing video rows need no schema migration."""
from pathlib import Path

IMAGE_FORMATS = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG',
                 '.webp': 'WEBP', '.bmp': 'BMP'}
IMAGE_EXTENSIONS = frozenset(IMAGE_FORMATS)


def is_image_name(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXTENSIONS
