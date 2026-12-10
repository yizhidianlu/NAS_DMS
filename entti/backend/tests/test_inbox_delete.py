"""Recoverable inbox deletion; all files are synthetic."""
from pathlib import Path
import pytest
from sqlalchemy import select
from app.config import settings
from app.models import AuditLog
from app.db import engine

@pytest.mark.parametrize("name", ["extra.mov", "nested/synthetic image.jpg"])
def test_delete_keeps_bytes_and_updates_inbox(client, name):
    src = settings.inbox_dir / name
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"synthetic media")
    keep = settings.inbox_dir / "keep.mp4"
    keep.write_bytes(b"keep")
    response = client.delete("/api/inbox", params={"rel_path": name})
    assert response.status_code == 200, response.text
    dest = Path(response.json()["moved_to"])
    assert not src.exists()
    assert dest.read_bytes() == b"synthetic media"
    assert dest.is_relative_to(settings.inbox_dir / ".trash")
    listing = client.get("/api/inbox", params={"probe": False}).json()
    assert [item["rel_path"] for item in listing["items"]] == ["keep.mp4"]
    assert client.delete("/api/inbox", params={"rel_path": name}).status_code == 400
    assert keep.read_bytes() == b"keep"
    with engine.connect() as conn:
        assert conn.execute(select(AuditLog.action).where(AuditLog.action == "inbox.delete")).scalar_one() == "inbox.delete"

@pytest.mark.parametrize("path", ["../outside.mov", ".uploading/test.mov", ".trash/test.mov", "@eaDir/test.mov", "folder", "test.txt"])
def test_reject_unsafe_target(client, path):
    target = settings.inbox_dir / path
    if path == "folder":
        target.mkdir()
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"preserve")
    assert client.delete("/api/inbox", params={"rel_path": path}).status_code == 400
    assert target.exists()
    if target.is_file(): assert target.read_bytes() == b"preserve"

def test_audit_failure_restores_file(client, monkeypatch):
    import app.api.videos as api
    src = settings.inbox_dir / "restore.mov"
    src.write_bytes(b"restore")
    def fail(*args, **kwargs): raise RuntimeError("synthetic audit failure")
    monkeypatch.setattr(api, "audit", fail)
    assert client.delete("/api/inbox", params={"rel_path": src.name}).status_code == 500
    assert src.read_bytes() == b"restore"

def test_move_failure_preserves_file(client, monkeypatch):
    from pathlib import Path
    src = settings.inbox_dir / "preserve.mov"
    src.write_bytes(b"preserve")
    def fail(*args, **kwargs): raise PermissionError("synthetic read-only")
    monkeypatch.setattr(Path, "rename", fail)
    assert client.delete("/api/inbox", params={"rel_path": src.name}).status_code == 409
    assert src.read_bytes() == b"preserve"

def test_symlink_escape(client):
    src = settings.inbox_dir / "escape.mov"
    outside = settings.data_dir / "outside.mov"
    outside.write_bytes(b"outside")
    try: src.symlink_to(outside)
    except OSError: pytest.skip("symlinks unavailable")
    assert client.delete("/api/inbox", params={"rel_path": src.name}).status_code == 400
    assert outside.read_bytes() == b"outside"


def test_commit_failure_restores_file(client, monkeypatch):
    from sqlalchemy.orm import Session
    src = settings.inbox_dir / "commit.mov"
    src.write_bytes(b"commit")
    def fail(*args, **kwargs): raise RuntimeError("synthetic commit failure")
    monkeypatch.setattr(Session, "commit", fail)
    assert client.delete("/api/inbox", params={"rel_path": src.name}).status_code == 500
    assert src.read_bytes() == b"commit"

def test_same_name_round_trips_keep_both(client):
    src = settings.inbox_dir / "repeat.mov"
    destinations = []
    for value in [b"first", b"second"]:
        src.write_bytes(value)
        response = client.delete("/api/inbox", params={"rel_path": src.name})
        assert response.status_code == 200
        destinations.append(Path(response.json()["moved_to"]))
    assert destinations[0] != destinations[1]
    assert [p.read_bytes() for p in destinations] == [b"first", b"second"]

def test_archived_path_untouched(client):
    src = settings.videos_dir / "archive.mov"
    src.write_bytes(b"archived")
    assert client.delete("/api/inbox", params={"rel_path": str(src)}).status_code == 400
    assert src.read_bytes() == b"archived"
