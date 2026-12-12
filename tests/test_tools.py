import hashlib
import json
from pathlib import Path

from media_loader import tools


async def test_missing_release_asset_does_not_block_manager(tmp_path, monkeypatch):
    manager = tools.Tools(tmp_path, 1234)
    monkeypatch.setattr(tools, "fetch", lambda *_: {"assets": []})
    monkeypatch.setattr(tools.platform, "machine", lambda: "x86_64")
    await manager.operate("check", "deno")
    assert manager.busy is None
    assert "deno" in manager.errors
    assert not manager.current("deno")


async def test_install_switch_rollback_and_bad_digest(tmp_path, monkeypatch):
    manager = tools.Tools(tmp_path, 1234)
    version = "1.0"

    def release(name, proxy):
        return {
            "version": version,
            "files": [
                ("https://example.org/" + version, hashlib.sha256(version.encode()).hexdigest())
            ],
        }

    def fetch(url, proxy, target):
        target.write_bytes(version.encode())

    def unpack(name, archive, folder):
        (folder / name).write_bytes(archive.read_bytes())

    monkeypatch.setattr(tools, "fetch", fetch)
    monkeypatch.setattr(tools, "release", release)
    monkeypatch.setattr(tools, "unpack", unpack)
    monkeypatch.setattr(tools, "verify", lambda *_: None)
    assert manager.environment() is None
    assert manager.start("auto")
    assert not manager.start("check")
    await manager.task
    first = manager.environment()
    assert first and Path(first["PYTHONPATH"]).is_dir()
    version = "2.0"
    await manager.operate("auto")
    assert manager.environment()["PYTHONPATH"] != first["PYTHONPATH"]
    assert manager.current("deno")["version"] == "1.0"
    assert Path(first["PYTHONPATH"]).is_dir()
    await manager.operate("rollback", "yt-dlp")
    assert manager.environment() == first
    assert not manager.state["yt-dlp"]["auto"]
    saved = json.loads(manager.path.read_text())
    version = "3.0"
    monkeypatch.setattr(tools, "fetch", lambda url, proxy, target: target.write_bytes(b"wrong"))
    await manager.operate("install", "yt-dlp")
    assert manager.errors and manager.state == saved
    assert tools.Tools(tmp_path, 1234).environment() == first
