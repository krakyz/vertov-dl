"""Volume-backed tools. Only the API process writes the active manifest."""

import asyncio
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

NAMES = ("yt-dlp", "deno", "ffmpeg")


def fetch(url, proxy, target=None):
    command = [
        "curl",
        "-q",
        "-fsSL",
        "--proto",
        "=https",
        "--proxy",
        proxy,
        "--noproxy",
        "",
        "--retry",
        "2",
        "--retry-all-errors",
        "--connect-timeout",
        "15",
        "--max-time",
        "240",
        "--max-filesize",
        "268435456" if target else "8388608",
    ]
    if target:
        command.extend(["-o", str(target)])
    result = subprocess.run([*command, url], capture_output=True, timeout=750, check=True)
    if not target:
        return json.loads(result.stdout)


def wheel(name, proxy, version=None):
    suffix = f"/{version}" if version else ""
    data = fetch(f"https://pypi.org/pypi/{name}{suffix}/json", proxy)
    file = next(
        x for x in data["urls"] if x["filename"].endswith("-none-any.whl") and not x["yanked"]
    )
    if not file["url"].startswith("https://files.pythonhosted.org/"):
        raise ValueError("Unexpected package host")
    return data["info"], (file["url"], file["digests"]["sha256"])


def release(name, proxy):
    # StopIteration cannot cross the asyncio.to_thread boundary.
    try:
        return _release(name, proxy)
    except StopIteration as exc:
        raise ValueError("Missing release asset or dependency") from exc


def _release(name, proxy):
    if name == "yt-dlp":
        info, package = wheel(name, proxy)
        requirements = [Requirement(value) for value in info["requires_dist"]]
        dependency = next(r for r in requirements if r.name.replace("_", "-") == "yt-dlp-ejs")
        version = next(s.version for s in dependency.specifier if s.operator == "==")
        ejs, script = wheel("yt-dlp-ejs", proxy, version)
        return {"version": info["version"], "ejs": ejs["version"], "files": [package, script]}
    arch = {"x86_64": "x86_64", "aarch64": "aarch64"}[platform.machine()]
    if name == "deno":
        repo = "denoland/deno"
        file = f"deno-{arch}-unknown-linux-gnu.zip"
    else:
        repo = "FFmpeg-Builds/FFmpeg-Builds"
        system = "linux64" if arch == "x86_64" else "linuxarm64"
        file = f"ffmpeg-n8.1-latest-{system}-gpl-8.1.tar.xz"
    data = fetch(f"https://api.github.com/repos/{repo}/releases/latest", proxy)
    asset = next(x for x in data["assets"] if x["name"] == file)
    digest = asset["digest"].removeprefix("sha256:")
    version = (
        data["tag_name"].lstrip("v") if name == "deno" else "8.1 · " + asset["updated_at"][:10]
    )
    return {"version": version, "files": [(asset["browser_download_url"], digest)]}


def unpack(name, archive, folder):
    if name == "yt-dlp":
        with zipfile.ZipFile(archive) as package:
            package.extractall(folder)
        return
    if name == "deno":
        with (
            zipfile.ZipFile(archive) as package,
            package.open("deno") as src,
            (folder / "deno").open("wb") as dst,
        ):
            shutil.copyfileobj(src, dst)
    else:
        with tarfile.open(archive, "r:xz") as package:
            for member in package:
                path = Path(member.name)
                if (
                    member.isfile()
                    and path.parent.name == "bin"
                    and path.name in ("ffmpeg", "ffprobe")
                ):
                    with package.extractfile(member) as src, (folder / path.name).open("wb") as dst:
                        shutil.copyfileobj(src, dst)
    for binary in ["deno"] if name == "deno" else ["ffmpeg", "ffprobe"]:
        (folder / binary).chmod(0o755)


def verify(name, folder):
    if name == "yt-dlp":
        code = "import sys;sys.path.insert(0,sys.argv[1]);import yt_dlp,yt_dlp_ejs,media_loader.task;assert all(m.__file__.startswith(sys.argv[1]+'/') for m in (yt_dlp,yt_dlp_ejs))"
        subprocess.run(
            [sys.executable, "-c", code, str(folder)], check=True, capture_output=True, timeout=20
        )
        return
    for binary in ["deno"] if name == "deno" else ["ffmpeg", "ffprobe"]:
        result = subprocess.run(
            [str(folder / binary), "--version" if name == "deno" else "-version"],
            check=True,
            capture_output=True,
            timeout=15,
        )
        if name == "ffmpeg":
            match = re.search(rb"version n?(\d+)\.(\d+)\.(\d+)", result.stdout)
            if not match or tuple(map(int, match.groups())) < (8, 1, 2):
                raise ValueError("Unsupported FFmpeg build")


def install(root, name, item, proxy):
    files = item["files"]
    key = name + "-" + hashlib.sha256(json.dumps(files).encode()).hexdigest()
    destination = root / key
    if not destination.exists():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            folder = Path(tmp)
            for url, digest in files:
                archive = folder / "package"
                fetch(url, proxy, archive)
                with archive.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                        raise ValueError("Checksum mismatch")
                unpack(name, archive, folder)
                archive.unlink()
            verify(name, folder)
            folder.rename(destination)
    else:
        verify(name, destination)
    return {**item, "path": key}


class Tools:
    def __init__(self, root, port, cache=None):
        self.cache = cache
        self.root = root
        self.proxy = f"socks5h://127.0.0.1:{port}"
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "manifest.json"
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {}
        # At startup no child process can still be using a retired version.
        keep = {
            item["path"]
            for state in self.state.values()
            for item in (state.get("active"), state.get("previous"))
            if item
        }
        for folder in root.iterdir():
            if (
                folder.name not in keep
                and re.fullmatch(r"(yt-dlp|deno|ffmpeg)-[a-f0-9]{64}", folder.name)
                and not folder.is_symlink()
            ):
                shutil.rmtree(folder, ignore_errors=True)
        self.latest = {}
        self.errors = {}
        self.busy = None
        self.task = None

    def save(self, name, value):
        state = {**self.state, name: value}
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(state))
        temp.replace(self.path)
        self.state = state
        if self.cache and name in {"yt-dlp", "deno"}:
            self.cache.invalidate()

    def current(self, name):
        item = self.state.get(name, {}).get("active")
        if item and (self.root / item["path"]).is_dir():
            return item

    def environment(self):
        if not all(self.current(name) for name in NAMES):
            return None
        paths = {name: str(self.root / self.current(name)["path"]) for name in NAMES}
        return {
            **os.environ,
            "PYTHONPATH": paths["yt-dlp"],
            "PATH": paths["deno"] + os.pathsep + os.environ["PATH"],
            "MEDIA_NATIVE_BIN": paths["ffmpeg"],
        }

    def snapshot(self):
        items = []
        for name in NAMES:
            state = self.state.get(name, {})
            active = self.current(name) or {}
            latest = self.latest.get(name, {})
            items.append(
                {
                    "name": name,
                    "version": active.get("version"),
                    "ejs": active.get("ejs"),
                    "latest": latest.get("version"),
                    "latest_ejs": latest.get("ejs"),
                    "update": bool(latest and latest["files"] != active.get("files")),
                    "auto": state.get("auto", name == "yt-dlp"),
                    "previous": (state.get("previous") or {}).get("version"),
                    "error": self.errors.get(name),
                }
            )
        return {"items": items, "busy": self.busy}

    async def operate(self, action, target=None):
        try:
            for name in NAMES:
                if target and target != name:
                    continue
                state = self.state.get(name, {})
                active = self.current(name)
                auto = state.get("auto", name == "yt-dlp")
                if action == "auto" and active and not auto:
                    continue
                self.busy = name
                self.errors.pop(name, None)
                try:
                    if action == "toggle":
                        self.save(name, {**state, "auto": not auto})
                        continue
                    if action == "rollback":
                        previous = state["previous"]
                        await asyncio.to_thread(verify, name, self.root / previous["path"])
                        self.save(name, {"active": previous, "previous": active, "auto": False})
                        continue
                    item = await asyncio.to_thread(release, name, self.proxy)
                    item["files"] = [list(pair) for pair in item["files"]]
                    self.latest[name] = item
                    if action == "check" or (active and active["files"] == item["files"]):
                        continue
                    if (
                        name != "ffmpeg"
                        and active
                        and Version(item["version"]) < Version(active["version"])
                    ):
                        raise ValueError("Automatic downgrade")
                    new = await asyncio.to_thread(install, self.root, name, item, self.proxy)
                    self.save(name, {"active": new, "previous": active, "auto": auto})
                except subprocess.CalledProcessError as error:
                    self.errors[name] = (
                        f"Ошибка загрузки (curl {error.returncode})"
                        if error.cmd[0] == "curl"
                        else "Утилита не прошла проверку запуска"
                    )
                except (
                    OSError,
                    ValueError,
                    LookupError,
                    TypeError,
                    AttributeError,
                    subprocess.SubprocessError,
                    tarfile.TarError,
                    zipfile.BadZipFile,
                ):
                    self.errors[name] = "Операция не удалась. Проверьте прокси и свободное место."
        finally:
            self.busy = None

    def start(self, action, target=None):
        if self.task and not self.task.done():
            return False
        self.busy = target or "all"
        self.task = asyncio.create_task(self.operate(action, target))
        return True

    async def schedule(self):
        while True:
            if self.start("auto"):
                await self.task
            await asyncio.sleep(86400 if self.environment() else 300)
