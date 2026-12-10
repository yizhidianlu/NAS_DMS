"""Content checks for archived media, cached only while filesystem identity is stable."""
from functools import lru_cache
from pathlib import Path
from .media import sha256_of


def stamp(path: Path):
    s = path.stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


@lru_cache(maxsize=256)
def _digest(path: str, identity: tuple) -> str:
    p = Path(path)
    digest = sha256_of(p)
    if stamp(p) != identity:
        raise ValueError('文件在核对期间发生变化，请重试')
    return digest


def file_digest(path: Path, fresh=False) -> str:
    identity = stamp(path)
    if not fresh:
        return _digest(str(path.resolve()), identity)
    digest = sha256_of(path)
    if stamp(path) != identity:
        raise ValueError('文件在核对期间发生变化，请重试')
    return digest
