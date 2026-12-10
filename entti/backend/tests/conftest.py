"""测试环境：把所有数据路径指到临时目录，绝不碰真实卷。

必须在导入 app.config 之前设置环境变量——settings 是模块级实例化的。
"""

import os
import shutil
import subprocess
import tempfile
from urllib.parse import quote

import pytest

_TMP = tempfile.mkdtemp(prefix="entti-test-")

# 必须强制覆盖，不能用 setdefault：镜像里已经预设了 ENTTI_DATA_DIR=/data 等，
# setdefault 会让容器的值胜出，测试就会写进真实挂载点（还会因为 db 父目录
# 没被创建而直接连不上）。测试必须完全掌控自己的数据路径。
for _k, _v in (("ENTTI_INBOX_DIR", "inbox"), ("ENTTI_VIDEOS_DIR", "videos"),
               ("ENTTI_DATA_DIR", "data"), ("ENTTI_EXPORT_DIR", "export")):
    os.environ[_k] = os.path.join(_TMP, _v)
os.environ["ENTTI_DB_PATH"] = os.path.join(_TMP, "data", "test.db")
os.environ["ENTTI_ADMIN_TOKEN"] = "test-token"


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(scope="session")
def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


@pytest.fixture
def make_video(has_ffmpeg):
    """在 inbox 里造一个真实的测试视频，用 ffmpeg 合成。

    默认 1280x720 @30fps H.264 —— 正好符合采集规范，质检应当通过。
    """
    from app.config import settings

    def _make(name: str, seconds: int = 6, size: str = "1280x720",
              rate: int = 30, vcodec: str = "libx264", subdir: str = "") -> str:
        if not has_ffmpeg:
            pytest.skip("容器内没有 ffmpeg")
        d = settings.inbox_dir / subdir if subdir else settings.inbox_dir
        d.mkdir(parents=True, exist_ok=True)
        out = d / name
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y",
             "-f", "lavfi", "-i", "testsrc=size=%s:rate=%d" % (size, rate),
             "-t", str(seconds), "-c:v", vcodec, "-pix_fmt", "yuv420p", str(out)],
            check=True, capture_output=True, timeout=120)
        rel = out.relative_to(settings.inbox_dir).as_posix()
        return rel

    return _make


@pytest.fixture
def client():
    """接口测试用。用完清空业务表，保持用例互不影响。

    清理只挂在这个 fixture 上，不设 autouse——纯逻辑测试（命名、评分、表单）
    根本不碰数据库，给它们挂上只会在表还没建时报错。
    """
    from fastapi.testclient import TestClient
    from sqlalchemy import delete

    from app.main import app

    from app.config import settings

    def _wipe():
        """数据库和文件系统必须一起清。

        只清库不清盘会让下一个用例撞上同名的归档文件——所有用例都用同一位
        患者（张天宇/123456/今天），文件名按规则必然相同。
        """
        from app.db import engine
        from app.models import AuditLog, Case, Schedule, Video, PortalLink, PortalIdentity, ScheduleDraft, SchedulePoolOrder
        with engine.begin() as conn:
            # 顺序按外键：登记行引用病例，必须先删登记再删病例
            for model in (SchedulePoolOrder, ScheduleDraft, PortalLink, PortalIdentity, Video, Schedule, Case, AuditLog):
                conn.execute(delete(model))
        for d in (settings.inbox_dir, settings.videos_dir,
                  settings.thumbs_dir, settings.data_dir / "trash"):
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True, exist_ok=True)

    with TestClient(app) as c:      # 进入 TestClient 才会触发 lifespan → init_db
        # HTTP 头只能是 ASCII，中文姓名必须百分号编码——前端同样这么做
        c.headers.update({"X-Operator": quote("测试录入员")})
        _wipe()
        try:
            yield c
        finally:
            _wipe()
