"""Prepare and optionally install a Windows Codex conversation backup."""

import argparse
from collections import Counter
from contextlib import ExitStack, closing
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile


GLOBAL_JSON = ".codex-global-state.json"
GLOBAL_DB = ".codex-global-state.sqlite"
DIRECTORIES = ("sessions", "archived_sessions", "attachments", "generated_images")
FILES = ("session_index.jsonl",)
HISTORY_DB = "thread_history_1.sqlite"
JSON_KEYS = {
    "local-projects", "project-appearances", "project-order",
    "sidebar-project-thread-orders", "projectless-thread-ids",
    "thread-project-assignments", "thread-project-membership-host-ids",
    "electron-saved-workspace-roots", "electron-workspace-root-order",
}
SETTING_PREFIXES = (
    "sidebar-custom-sections-", "sidebar-collapsed-sections-",
    "sidebar-project-expanded-", "sidebar-project-list-expanded-",
    "flat-project-sidebar-preferences-",
)
DB_COLUMNS = {
    "threads": {"cwd", "rollout_path", "agent_path"},
    "project_roots": {"path"},
    "projects": {"metadata"},
    "thread_attachments": {"identity_key", "payload"},
    "rollout_migration_skipped_rollouts": {"rollout_path"},
}


class Paths:
    def __init__(self, old_profile, old_codex, new_profile, new_codex, project_paths=()):
        self.count = 0
        self.rules = []
        self.roots = set()
        rules = ((old_codex, new_codex), *project_paths, (old_profile, new_profile))
        for source, target in sorted(rules, key=lambda rule: len(rule[0]), reverse=True):
            normalized = source.replace("\\", "/")
            parts = normalized.strip("/").split("/")
            prefix = r"[/\\]{2}" if normalized.startswith("//") else ""
            self.roots.add(parts[0].lower())
            pattern = r"(?<![\w])" + prefix + r"([/\\]+)".join(map(re.escape, parts))
            pattern += r"""(?=$|[/\\\s"'<>\x60?#,;:)\]}])"""
            self.rules.append((re.compile(pattern, re.IGNORECASE), target))
        self.combined = re.compile("|".join(
            f"(?P<root{i}>{pattern.pattern})"
            for i, (pattern, _) in enumerate(self.rules)
        ), re.IGNORECASE)

    def text(self, value):
        if not any(root in value.lower() for root in self.roots):
            return value

        def substitute(match, target):
            separator = match.group(1)
            replacement = separator.join(target.replace("\\", "/").split("/"))
            self.count += replacement != match.group()
            return replacement

        # Apply once so that a destination under the old profile cannot be remapped.
        def replace(match):
            index = int(match.lastgroup[4:])
            pattern, target = self.rules[index]
            return substitute(pattern.fullmatch(match.group()), target)

        return self.combined.sub(replace, value)

    def json(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.json(item) for item in value]
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                new_key = self.text(key)
                if new_key in result:
                    raise ValueError("Path rewrite caused duplicate JSON keys")
                result[new_key] = self.json(item)
            return result
        return value


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")


def copy_file(source, target, paths):
    compressed = source.name.lower().endswith(".jsonl.zst")
    if source.suffix.lower() != ".jsonl" and not compressed:
        shutil.copy2(source, target)
        return
    with ExitStack() as stack:
        input_bytes = stack.enter_context(source.open("rb"))
        output_bytes = stack.enter_context(target.open("wb"))
        if compressed:
            try:
                import zstandard
            except ImportError as error:
                raise ValueError("Compressed sessions require zstandard. Run: py -3 -m pip install zstandard") from error
            input_bytes = stack.enter_context(zstandard.ZstdDecompressor().stream_reader(input_bytes, closefd=False))
            output_bytes = stack.enter_context(zstandard.ZstdCompressor().stream_writer(output_bytes, closefd=False))
        reader = stack.enter_context(io.TextIOWrapper(input_bytes, encoding="utf-8-sig"))
        writer = io.TextIOWrapper(output_bytes, encoding="utf-8", newline="\n")
        stack.callback(writer.detach)
        stack.callback(writer.flush)
        for number, line in enumerate(reader, 1):
            try:
                if line.strip():
                    record = json.loads(line)
                    previous_count = paths.count
                    updated = paths.json(record)
                    if paths.count != previous_count:
                        line = json.dumps(updated, ensure_ascii=False) + "\n"
                writer.write(line)
            except ValueError as error:
                raise ValueError(f"Invalid JSONL in {source.name}, line {number}") from error


def read_db(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def snapshot(source, destination):
    with read_db(source) as old, closing(sqlite3.connect(destination)) as new:
        old.backup(new)
        new.execute("PRAGMA journal_mode=DELETE")


def rewrite_database(path, paths, stage, destination):
    counts = Counter()
    with closing(sqlite3.connect(path)) as db, db:
        for table, wanted in DB_COLUMNS.items():
            columns = {row[1] for row in db.execute("SELECT * FROM pragma_table_info(?)", (table,))}
            for column in sorted(columns & wanted):
                rows = db.execute(f'SELECT rowid, "{column}" FROM "{table}"').fetchall()
                for rowid, original in rows:
                    if not isinstance(original, str):
                        continue
                    updated = paths.text(original)
                    if table == "threads" and column == "rollout_path" and updated:
                        try:
                            relative = Path(updated.removeprefix("\\\\?\\")).relative_to(destination)
                            rollout = stage / relative
                            if not rollout.is_file() and not Path(str(rollout) + ".zst").is_file():
                                counts["missing_rollouts"] += 1
                        except ValueError:
                            counts["missing_rollouts"] += 1
                    if updated != original:
                        db.execute(f'UPDATE "{table}" SET "{column}"=? WHERE rowid=?', (updated, rowid))
            if columns and table in {"threads", "projects"}:
                counts[table] = db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='remote_control_enrollments'").fetchone():
            db.execute("DELETE FROM remote_control_enrollments")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError(f"SQLite integrity check failed for {path.name}")
    return counts


def prepare(source, destination, stage, paths):
    if (source / ".codex").is_dir():
        source = source / ".codex"
    if not source.is_dir():
        raise ValueError(f"Backup directory not found: {source}")
    databases = sorted(
        (item for item in source.glob("state_*.sqlite") if re.fullmatch(r"state_\d+\.sqlite", item.name)),
        key=lambda item: int(item.stem.split("_")[1]),
    )
    if not databases and not any((source / name).is_dir() for name in DIRECTORIES[:2]):
        raise ValueError("Backup contains neither a state database nor session directories")
    if databases:
        current = {item.name for item in destination.glob("state_*.sqlite")}
        if current and databases[-1].name not in current:
            raise ValueError("State database versions differ. Use matching Codex versions before restoring.")

    history = source / HISTORY_DB
    if history.is_file():
        snapshot(history, stage / HISTORY_DB)
        with read_db(stage / HISTORY_DB) as db:
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError(f"SQLite integrity check failed for {HISTORY_DB}")

    for name in DIRECTORIES:
        folder = source / name
        if folder.is_dir():
            (stage / name).mkdir()
            for item in folder.rglob("*"):
                if item.is_symlink() or getattr(item.lstat(), "st_file_attributes", 0) & 1024:
                    raise ValueError(f"Linked backup entry: {item.name}")
                target = stage / item.relative_to(source)
                if item.is_dir():
                    target.mkdir(exist_ok=True)
                elif item.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if history.is_file() and name in DIRECTORIES[:2]:
                        # The history projection stores byte offsets into these rollouts.
                        shutil.copy2(item, target)
                    else:
                        copy_file(item, target, paths)
    for name in FILES:
        if (source / name).is_file():
            copy_file(source / name, stage / name, paths)

    if (source / GLOBAL_JSON).is_file():
        existing = destination / GLOBAL_JSON
        merged = read_json(existing) if existing.is_file() else {}
        old = read_json(source / GLOBAL_JSON)
        merged.update(paths.json({key: old[key] for key in JSON_KEYS if key in old}))
        write_json(stage / GLOBAL_JSON, merged)

    if (source / GLOBAL_DB).is_file():
        with read_db(source / GLOBAL_DB) as old:
            selected = [row for row in old.execute("SELECT scope,key,value FROM settings")
                        if row[1].startswith(SETTING_PREFIXES)]
        if selected:
            selected = [(scope, paths.text(key), paths.text(value) if isinstance(value, str) else value)
                        for scope, key, value in selected]
            existing = destination / GLOBAL_DB
            if existing.is_file():
                snapshot(existing, stage / GLOBAL_DB)
            else:
                snapshot(source / GLOBAL_DB, stage / GLOBAL_DB)
            with closing(sqlite3.connect(stage / GLOBAL_DB)) as db, db:
                if not existing.is_file():
                    db.execute("DELETE FROM settings")
                for scope, key, value in selected:
                    db.execute("DELETE FROM settings WHERE scope IS ? AND key=?", (scope, key))
                    db.execute("INSERT INTO settings(scope,key,value) VALUES(?,?,?)", (scope, key, value))

    if databases:
        name = databases[-1].name
        snapshot(databases[-1], stage / name)
        counts = rewrite_database(stage / name, paths, stage, destination)
        with read_db(stage / name) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
            paginated = set()
            if "history_mode" in columns:
                paginated = {row[0] for row in db.execute(
                    "SELECT id FROM threads WHERE history_mode = 'paginated'"
                )}
        if paginated:
            if not history.is_file():
                raise ValueError(f"Backup has paginated chats but is missing {HISTORY_DB}")
            with read_db(stage / HISTORY_DB) as db:
                projected = {row[0] for row in db.execute(
                    "SELECT thread_id FROM thread_history_projection_state"
                )}
            counts["missing_history"] = len(paginated - projected)
            counts["paginated"] = len(paginated)
        return counts
    return Counter()


def install(stage, destination, report=print):
    destination.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="codex-before-restore-", dir=destination.parent))
    report(f"Rollback data: {backup}")
    moved = []
    installed = []
    try:
        for item in sorted(stage.iterdir()):
            target = destination / item.name
            names = [target]
            if target.suffix == ".sqlite":
                names.extend(Path(str(target) + suffix) for suffix in ("-wal", "-shm", "-journal"))
            if item.name == GLOBAL_JSON:
                names.append(destination / (GLOBAL_JSON + ".bak"))
            for original in names:
                if original.exists():
                    saved = backup / original.name
                    original.rename(saved)
                    moved.append((saved, original))
            item.rename(target)
            installed.append((target, item))
    except (OSError, KeyboardInterrupt):
        for target, original in reversed(installed):
            target.rename(original)
        for saved, original in reversed(moved):
            saved.rename(original)
        raise


def resolve_directories(source, destination):
    source, destination = source.resolve(), destination.resolve()
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("Backup and destination must be separate directories")
    return source, destination


def restore(source, destination, old_profile, old_codex, new_profile, apply,
            report=print, before_install=None, project_paths=()):
    source, destination = resolve_directories(source, destination)
    old_codex = old_codex or old_profile.rstrip("/\\") + r"\.codex"
    paths = Paths(old_profile, old_codex, new_profile, str(destination), project_paths)
    stage_parent = destination.parent if apply else Path(__file__).resolve().parent

    with tempfile.TemporaryDirectory(prefix="codex-restore-", dir=stage_parent) as temp:
        stage = Path(temp)
        counts = prepare(source, destination, stage, paths)
        report(f"Files prepared: {sum(item.is_file() for item in stage.rglob('*'))}")
        report(f"Path replacements: {paths.count}")
        report(f"Indexed chats: {counts['threads']}; projects: {counts['projects']}")
        report(f"Indexed chats with missing session files: {counts['missing_rollouts']}")
        report(f"Paginated chats: {counts['paginated']}; missing history projections: {counts['missing_history']}")
        if apply:
            if counts["missing_history"]:
                raise ValueError("Restore stopped because paginated chat history is incomplete")
            if counts["missing_rollouts"]:
                raise ValueError("Restore stopped because indexed session files are missing")
            if before_install is not None:
                before_install()
            install(stage, destination, report)
            report("Restore applied.")
        else:
            report("Preview complete. The destination was not changed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).parent / "CodexBackup")
    parser.add_argument("--destination", type=Path, default=Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))))
    parser.add_argument("--old-profile", default=r"C:\Users\X")
    parser.add_argument("--old-codex-home")
    parser.add_argument("--new-profile", default=str(Path.home()))
    parser.add_argument("--apply", action="store_true", help="Install prepared files. Fully exit Codex first.")
    args = parser.parse_args()
    source, destination = resolve_directories(args.source, args.destination)
    if args.apply and input(
        f"Codex must be closed. Replace selected local data in {destination}? Type RESTORE: "
    ) != "RESTORE":
        parser.exit(message="Cancelled.\n")
    restore(source, destination, args.old_profile, args.old_codex_home, args.new_profile, args.apply)


def add_local_dependencies():
    local_dependencies = Path(__file__).resolve().parent / ".codex-restore-deps"
    if local_dependencies.is_dir():
        sys.path.append(str(local_dependencies))


if __name__ == "__main__":
    add_local_dependencies()
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as error:
        sys.exit(f"Restore error: {error}")
