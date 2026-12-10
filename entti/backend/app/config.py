"""运行配置。

所有路径都从环境变量读，本地开发默认落在仓库的 ./devdata 下模拟 NAS 卷；
NAS 上由 compose 挂载到 /inbox /videos /data /export。
"""

import os
from pathlib import Path
from .media_types import IMAGE_EXTENSIONS

_HERE = Path(__file__).resolve().parent.parent          # backend/
_DEV_ROOT = _HERE / "devdata"


def _path(env: str, default: Path) -> Path:
    p = Path(os.environ.get(env) or default)
    p.mkdir(parents=True, exist_ok=True)
    return p


class Settings:
    def __init__(self) -> None:
        self.inbox_dir = _path("ENTTI_INBOX_DIR", _DEV_ROOT / "inbox")
        self.videos_dir = _path("ENTTI_VIDEOS_DIR", _DEV_ROOT / "videos")
        self.data_dir = _path("ENTTI_DATA_DIR", _DEV_ROOT / "data")
        self.export_dir = _path("ENTTI_EXPORT_DIR", _DEV_ROOT / "export")
        self.thumbs_dir = _path("ENTTI_THUMBS_DIR", self.data_dir / "thumbs")
        self.backup_dir = _path("ENTTI_BACKUP_DIR", self.data_dir / "backup")

        # 数据库可以被指到 data 目录之外，父目录不一定已经建好
        self.db_path = Path(os.environ.get("ENTTI_DB_PATH") or (self.data_dir / "entti.db"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.form_schema_path = Path(
            os.environ.get("ENTTI_FORM_SCHEMA")
            or (_HERE.parent / "form-schema" / "form_v9.16.json"))

        # 一期不做登录：危险操作（删除、批量导出、改字典与命名模板）用这个口令兜底
        self.admin_token = os.environ.get("ENTTI_ADMIN_TOKEN", "")
        self.tz = os.environ.get("TZ", "Asia/Shanghai")

        # Browser preview capability only; no video compliance rules.
        self.playable_codecs = {"h264", "avc1"}
        self.playable_containers = {".mp4", ".m4v", ".webm"}
        # 网页直传：单文件上限与写盘后必须保留的最低剩余空间
        self.upload_max_bytes = int(os.environ.get("ENTTI_UPLOAD_MAX_MB", "8192")) * 1024 * 1024
        self.upload_min_free_bytes = int(os.environ.get("ENTTI_UPLOAD_MIN_FREE_GB", "20")) * 1024 ** 3
        self.video_extensions = {".mp4", ".m4v", ".mov", ".avi", ".mkv", ".mts",
                                 ".m2ts", ".ts", ".wmv", ".webm", ".mpg", ".mpeg"}
        self.image_extensions = IMAGE_EXTENSIONS
        self.media_extensions = self.video_extensions | self.image_extensions
        self.image_upload_max_bytes = 32 * 1024 * 1024

    @property
    def db_url(self) -> str:
        return "sqlite:///%s" % self.db_path


settings = Settings()
