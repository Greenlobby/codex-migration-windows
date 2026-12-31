"""Discover Windows Codex locations and export a portable conversation backup."""

from collections import deque
import ctypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

import restore_codex

MANIFEST = "codex-migration.json"


def data_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def backup_contents(source):
    databases = [path for path in source.glob("state_*.sqlite")
                 if re.fullmatch(r"state_\d+\.sqlite", path.name) and path.is_file()]
    directories = [source / name for name in restore_codex.DIRECTORIES if (source / name).is_dir()]
    if databases or any(path.name in restore_codex.DIRECTORIES[:2] for path in directories):
        return databases, directories
    return None


def automatic_backup_source():
    candidates = (data_home(), Path.home() / ".codex")
    for candidate in dict.fromkeys(candidates):
        if candidate.is_absolute() and backup_contents(candidate):
            return candidate
    return None


def fixed_drives():
    kernel = ctypes.windll.kernel32
    mask = kernel.GetLogicalDrives()
    for index in range(26):
        if mask & (1 << index):
            drive = f"{chr(65 + index)}:\\"
            if kernel.GetDriveTypeW(drive) == 3:
                yield Path(drive)


def search_backup_sources(roots=None, max_depth=5, time_limit=8):
    """Search common folder layouts on local drives without following junctions."""
    pending = deque((path, 0) for path in (fixed_drives() if roots is None else roots))
    skipped = {"windows", "program files", "program files (x86)", "programdata", "appdata",
               "node_modules", ".git", "$recycle.bin", "system volume information",
               "sessions", "archived_sessions", "attachments", "generated_images"}
    matches = []
    deadline = time.monotonic() + time_limit
    while pending and time.monotonic() < deadline:
        folder, depth = pending.popleft()
        try:
            if folder.name.casefold() not in skipped and (
                folder.name.casefold() == ".codex" or "codex" in folder.name.casefold()
            ) and backup_contents(folder):
                matches.append(folder)
                continue
            if depth >= max_depth or folder.name.casefold() in skipped:
                continue
            with os.scandir(folder) as entries:
                for entry in entries:
                    if time.monotonic() >= deadline:
                        break
                    try:
                        if (entry.name.casefold() not in skipped and entry.is_dir(follow_symlinks=False)
                                and not getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & 1024):
                            pending.append((Path(entry.path), depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    return matches


def installations():
    locations = []
    system = Path(os.environ["SystemRoot"])
    powershell = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
             "Get-AppxPackage -Name 'OpenAI.Codex' | Select-Object -ExpandProperty InstallLocation"],
            capture_output=True, encoding="utf-8", errors="replace", check=True, timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        locations.extend(line.strip() for line in result.stdout.splitlines() if line.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    cli = shutil.which("codex")
    if cli:
        locations.append(str(Path(cli).parent))
    for base in (Path(os.environ["LOCALAPPDATA"]) / "Programs", Path(os.environ["ProgramFiles"])):
        for name in ("Codex", "OpenAI/Codex"):
            candidate = base / name
            if (candidate / "Codex.exe").is_file():
                locations.append(str(candidate))
    return list(dict.fromkeys(locations))


def read_manifest(folder):
    for path in (folder / MANIFEST, folder.parent / MANIFEST if folder.name.lower() == ".codex" else folder / MANIFEST):
        if path.is_file():
            value = restore_codex.read_json(path)
            if not isinstance(value, dict) or value.get("version") != 1:
                raise ValueError("无法读取此备份的路径信息，请手动填写原电脑路径。")
            return value
    return {}


def check_entry(path):
    if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 1024:
        raise ValueError(f"备份数据中包含链接，无法安全复制：{path}")


def backup(source, destination, profile, ensure_closed, report):
    source, destination = restore_codex.resolve_directories(source, destination)
    if destination.exists() or not destination.parent.is_dir():
        raise ValueError("请选择一个尚不存在的备份目录，且其上一级目录已存在。")
    if not source.is_dir():
        raise ValueError(f"找不到 Codex 数据目录：{source}")
    ensure_closed()
    contents = backup_contents(source)
    if contents is None:
        raise ValueError("目录中没有找到 Codex 聊天数据库或会话文件夹。")
    databases, directories = contents


    with tempfile.TemporaryDirectory(prefix="codex-backup-", dir=destination.parent) as temp:
        package = Path(temp) / "package"
        payload = package / ".codex"
        payload.mkdir(parents=True)
        for directory in directories:
            check_entry(directory)
            (payload / directory.name).mkdir()
            for path in directory.rglob("*"):
                check_entry(path)
                target = payload / path.relative_to(source)
                if path.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                elif path.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
            report(f"已备份 {directory.name}")

        for name in (restore_codex.GLOBAL_JSON, *restore_codex.FILES):
            path = source / name
            if path.is_file():
                check_entry(path)
                shutil.copy2(path, payload / name)
        for path in [*databases, source / restore_codex.HISTORY_DB, source / restore_codex.GLOBAL_DB]:
            if path.is_file():
                check_entry(path)
                restore_codex.snapshot(path, payload / path.name)
                with restore_codex.read_db(payload / path.name) as db:
                    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                        raise ValueError(f"数据库完整性检查失败：{path.name}")
                report(f"已备份 {path.name}")

        restore_codex.write_json(package / MANIFEST, {
            "version": 1, "old_profile": profile, "old_codex_home": str(source),
        })
        ensure_closed()
        package.rename(destination)
    report(f"备份目录：{destination}")


def project_directories(folder):
    from pathlib import PureWindowsPath

    if (folder / ".codex").is_dir():
        folder = folder / ".codex"
    if not folder.is_dir():
        raise ValueError("找不到备份目录。")

    roots = {}
    def add(value):
        if isinstance(value, str):
            path = PureWindowsPath(value)
            if path.is_absolute() and path != PureWindowsPath(path.anchor):
                roots.setdefault(str(path).casefold(), str(path))

    global_state = folder / restore_codex.GLOBAL_JSON
    if global_state.is_file():
        settings = restore_codex.read_json(global_state)
        for key in ("electron-saved-workspace-roots", "electron-workspace-root-order", "local-projects"):
            values = settings.get(key, [])
            if isinstance(values, list):
                for value in values:
                    add(value)
    databases = sorted(
        (path for path in folder.glob("state_*.sqlite") if re.fullmatch(r"state_\d+\.sqlite", path.name)),
        key=lambda path: int(path.stem.split("_")[1]),
    )
    if databases:
        with restore_codex.read_db(databases[-1]) as db:
            if "path" in {row[1] for row in db.execute("PRAGMA table_info(project_roots)")}:
                for (path,) in db.execute("SELECT DISTINCT path FROM project_roots"):
                    add(path)
    return sorted(roots.values(), key=str.casefold)
