"""Manifest-verified, journaled source-tree update. Python 3.11+; stdlib only.

The manifest detects corruption of a *trusted* distribution, not authorship.
The updater never copies user data, configuration, projects, ASR caches or venv.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from instance_lock import InstanceLock
from version import VERSION

MANIFEST = "release-manifest.json"
TXN = ".smartagent_update_transaction"
LOCK = ".smartagent.lock"
BACKUPS = ".smartagent_update_backups"
# Explicit release-owned root files. New modules must be added here before release.
ROOT_FILES = {
    "agent_core.py", "agent_tools.py", "chat_store.py", "web_ui.py",
    "workflow_engine.py", "workspace_files.py", "security_paths.py",
    "tool_results.py", "instance_lock.py", "paths.py", "version.py",
    "process_guard.py", "public_http.py", "skill_agents.py", "restore_backup.py",
    "voice_engine.py", "voice_setup.py", "prepare_offline_voice.py",
    "main.py", "ui_text.py", "keyboard_shortcuts.py", "check_ollama.py",
    "update_safe.py", "update_existing.bat", "install.bat", "run.bat",
    "install_offline_voice.bat", "prepare_offline_voice.bat", "repair_whisper.bat",
    "requirements.txt", "requirements-build.txt", "prepare_windows_lock.py",
    "build_windows.bat", "build_setup.bat", "README_AR.md", "README_UPDATE_FIX_AR.md",
    "workflow_preview.png",
    "webui/index.html", "webui/app.js", "webui/style.css",
    "packaging/SmartAgent.spec", "packaging/SmartAgent.iss", "packaging/SmartAgent.ico",
}
OPTIONAL_FILES = {"EXECUTION_REPORT_AR.md", "tests/ui_regression_node.js"}
APP_FILES = tuple(sorted(ROOT_FILES))
_HASH = re.compile(r"^[a-f0-9]{64}$")
_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def allowed(rel: str) -> bool:
    return rel in ROOT_FILES or rel in OPTIONAL_FILES or bool(re.fullmatch(r"tests/test_[A-Za-z0-9_]+\.(?:py|js)", rel))


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _no_links(path: Path) -> None:
    """Check every existing path component, including Windows reparse points."""
    path = Path(os.path.abspath(path))
    for part in reversed((path, *path.parents)):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        ):
            raise ValueError(f"Linked or redirected path rejected: {part}")


def _safe(root: Path, rel: str) -> Path:
    # Only caller-known relative path components; never normalize a traversal.
    parts = rel.split("/")
    if not parts or any(p in ("", ".", "..") or not _NAME.fullmatch(p) for p in parts):
        raise ValueError(f"Invalid relative path: {rel!r}")
    path = root.joinpath(*parts)
    _no_links(path)
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Outside update directory: {path}")
    return path


def _sync_dir(path: Path) -> None:
    if os.name != "nt":
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            # Not all filesystems support directory flush; Windows recovery is
            # verified by reading the journal, not by claiming power-loss ACID.
            pass


def _atomic_bytes(path: Path, data: bytes) -> None:
    _no_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".smartagent_", suffix=".new", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        _sync_dir(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _json_write(path: Path, obj: dict) -> None:
    _atomic_bytes(path, (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))


def _atomic_copy(src: Path, dst: Path, expected: str) -> None:
    _no_links(src)
    _no_links(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".smartagent_", suffix=".new", dir=dst.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
            shutil.copyfileobj(inp, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        if digest(temp) != expected:
            raise ValueError(f"SHA-256 mismatch while staging {dst.name}")
        os.replace(temp, dst)
        _sync_dir(dst.parent)
        if digest(dst) != expected:
            raise ValueError(f"SHA-256 mismatch after copying {dst.name}")
    finally:
        temp.unlink(missing_ok=True)


def generate_manifest(root: Path) -> Path:
    root = Path(os.path.abspath(root))
    _no_links(root)
    names = set(ROOT_FILES) | {name for name in OPTIONAL_FILES if (root / name).is_file()}
    tests_dir = _safe(root, "tests")
    names.update(f"tests/{p.name}" for p in tests_dir.glob("test_*.*") if allowed(f"tests/{p.name}"))
    files = {}
    for rel in sorted(names):
        path = _safe(root, rel)
        if not path.is_file():
            raise ValueError(f"Missing release file: {rel}")
        files[rel] = {"sha256": digest(path), "size": path.stat().st_size}
    path = _safe(root, MANIFEST)
    _json_write(path, {"schema": 1, "product": "SmartAgent", "version": VERSION, "files": files})
    return path


def verify_manifest(source: Path) -> dict:
    path = _safe(source, MANIFEST)
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("schema") != 1 or doc.get("product") != "SmartAgent" or doc.get("version") != VERSION:
        raise ValueError("Unsupported release manifest or version")
    files = doc.get("files")
    if not isinstance(files, dict) or not ROOT_FILES.issubset(files):
        raise ValueError("Incomplete release manifest")
    for rel, info in files.items():
        if not isinstance(rel, str) or not allowed(rel) or not isinstance(info, dict):
            raise ValueError("Unexpected manifest path")
        checksum = info.get("sha256")
        size = info.get("size")
        if not isinstance(checksum, str) or not _HASH.fullmatch(checksum) or type(size) is not int or size < 0:
            raise ValueError(f"Invalid manifest entry: {rel}")
        src = _safe(source, rel)
        if not src.is_file() or src.stat().st_size != size or digest(src) != checksum:
            raise ValueError(f"Release file failed integrity check: {rel}")
    return files


def _validate_journal(journal: dict) -> list:
    if not isinstance(journal, dict) or journal.get("schema") != 1 or journal.get("phase") not in ("prepared", "committed"):
        raise ValueError("Invalid update journal")
    entries = journal.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Empty update journal")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid update journal entry")
        rel, old, new = entry.get("path"), entry.get("old"), entry.get("new")
        if not isinstance(rel, str) or not (allowed(rel) or rel == MANIFEST) or rel in seen:
            raise ValueError("Invalid path in update journal")
        if old is not None and (not isinstance(old, str) or not _HASH.fullmatch(old)):
            raise ValueError("Invalid old checksum in journal")
        if not isinstance(new, str) or not _HASH.fullmatch(new):
            raise ValueError("Invalid new checksum in journal")
        seen.add(rel)
    return entries


def _checked_tree(root: Path) -> None:
    _no_links(root)
    for directory, folders, files in os.walk(root, followlinks=False):
        for name in [*folders, *files]:
            _no_links(Path(directory) / name)


def _finish_committed(target: Path, txn: Path, stream) -> None:
    backup_root = _safe(target, BACKUPS)
    backup_root.mkdir(exist_ok=True)
    backup_name = "release_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup = _safe(backup_root, backup_name)
    # Archive the complete transaction atomically. The committed journal also
    # records newly introduced files (old:null), so a manual rollback is auditable.
    _checked_tree(txn)
    os.replace(txn, backup)
    _sync_dir(target)
    _sync_dir(backup_root)
    stream(f"Backup and receipt: {backup}")


def recover_transaction(target: Path, stream=print) -> None:
    """Call only under the target instance lock."""
    txn = _safe(target, TXN)
    if not txn.exists():
        return
    _checked_tree(txn)
    journal_path = _safe(txn, "journal.json")
    if not journal_path.is_file():
        # Nothing may be written to installed files before prepared journal.
        shutil.rmtree(txn)
        _sync_dir(target)
        stream("Removed incomplete staging from previous update.")
        return
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    entries = _validate_journal(journal)
    if journal["phase"] == "committed":
        for row in entries:
            dst = _safe(target, row["path"])
            if not dst.is_file() or digest(dst) != row["new"]:
                raise ValueError(f"Committed update failed verification: {row['path']}")
        _finish_committed(target, txn, stream)
        stream("Verified and finalized previous committed update.")
        return
    # Validate *all* backups before any rollback write. Refuse external changes
    # rather than overwriting them; the application cannot run during recovery.
    for row in entries:
        rel, old, new = row["path"], row["old"], row["new"]
        dst = _safe(target, rel)
        if dst.exists() and not dst.is_file():
            raise ValueError(f"Unexpected destination during recovery: {rel}")
        observed = digest(dst) if dst.is_file() else None
        if observed not in (old, new):
            raise ValueError(f"Destination changed since backup: {rel}")
        if old is not None:
            backup = _safe(txn, "old/" + rel)
            if not backup.is_file() or digest(backup) != old:
                raise ValueError(f"Recovery backup failed verification: {rel}")
    for row in reversed(entries):
        rel, old = row["path"], row["old"]
        dst = _safe(target, rel)
        if old is None:
            dst.unlink(missing_ok=True)
            _sync_dir(dst.parent)
        elif not dst.is_file() or digest(dst) != old:
            _atomic_copy(_safe(txn, "old/" + rel), dst, old)
    # Journal remains until rollback completed. A second interruption can retry.
    shutil.rmtree(txn)
    _sync_dir(target)
    stream("Rolled back previous interrupted update; existing user data preserved.")


def sync_files(source: Path, target: Path, *, stream=print) -> int:
    source, target = Path(os.path.abspath(source)), Path(os.path.abspath(target))
    try:
        _no_links(source)
        _no_links(target)
        if not target.is_dir() or not _safe(target, "agent_core.py").is_file():
            raise ValueError(f"Target is not a SmartAgent source folder: {target}")
        if source == target:
            verify_manifest(source)
            stream("ALREADY IN PLACE: Source and target are the same folder.")
            return 0
        if source.is_relative_to(target) or target.is_relative_to(source):
            raise ValueError("Extract the update into a separate folder, not inside installation.")
        files = verify_manifest(source)
        with InstanceLock(_safe(target, LOCK)):
            recover_transaction(target, stream)
            source_manifest = _safe(source, MANIFEST)
            mapping = {name: info["sha256"] for name, info in files.items()}
            mapping[MANIFEST] = digest(source_manifest)
            entries = []
            for rel, new in mapping.items():
                dst = _safe(target, rel)
                if dst.exists() and not dst.is_file():
                    raise ValueError(f"Destination is not a file: {rel}")
                old = digest(dst) if dst.is_file() else None
                if old != new:
                    entries.append({"path": rel, "old": old, "new": new})
            if not entries:
                stream("ALREADY UP TO DATE: All release checksums match.")
                return 0
            txn = _safe(target, TXN)
            txn.mkdir(exist_ok=False)
            try:
                # Nothing in the installed source tree is altered until all
                # replacements and original bytes have passed staging checks.
                for row in entries:
                    rel = row["path"]
                    _atomic_copy(_safe(source, rel), _safe(txn, "new/" + rel), row["new"])
                    if row["old"] is not None:
                        _atomic_copy(_safe(target, rel), _safe(txn, "old/" + rel), row["old"])
                journal = {"schema": 1, "phase": "prepared", "version": VERSION, "entries": entries}
                _json_write(_safe(txn, "journal.json"), journal)
                for row in entries:
                    rel = row["path"]
                    dst = _safe(target, rel)
                    current = digest(dst) if dst.is_file() else None
                    if current != row["old"]:
                        raise ValueError(f"Destination changed after staging: {rel}")
                    _atomic_copy(_safe(txn, "new/" + rel), dst, row["new"])
                    stream("UPDATED: " + rel)
                for rel, expected in mapping.items():
                    if digest(_safe(target, rel)) != expected:
                        raise ValueError(f"Post-update verification failed: {rel}")
                journal["phase"] = "committed"
                _json_write(_safe(txn, "journal.json"), journal)
                _finish_committed(target, txn, stream)
            except Exception as exc:
                stream(f"ERROR updating: {type(exc).__name__}: {exc}")
                try:
                    recover_transaction(target, stream)
                except Exception as recovery_error:
                    stream(f"RECOVERY REQUIRED: {recovery_error}; do not start old application.")
                return 5
        stream(f"SUCCESS: SmartAgent v{VERSION} installed; SHA-256 checks passed.")
        stream("Existing config.json, data, voice_models, .venv and projects were not replaced.")
        return 0
    except Exception as exc:
        stream(f"ERROR: {type(exc).__name__}: {exc}")
        return 2


def rollback_backup(target: Path, name: str, stream=print) -> None:
    """Rollback a named committed code update, under the instance lock.

    This does not restore user data or downgrade its schema. Refuse modified
    release files rather than overwriting local changes.
    """
    if not re.fullmatch(r"release_[0-9_]+", name):
        raise ValueError("Invalid backup name")
    backup = _safe(target, BACKUPS + "/" + name)
    _checked_tree(backup)
    journal = json.loads(_safe(backup, "journal.json").read_text(encoding="utf-8"))
    if journal.get("phase") != "committed":
        raise ValueError("Select a completed update backup")
    entries = _validate_journal(journal)
    txn = _safe(target, TXN)
    if txn.exists():
        raise ValueError("Recover existing interrupted transaction first")
    for row in entries:
        rel, old, new = row["path"], row["old"], row["new"]
        dst = _safe(target, rel)
        if not dst.is_file() or digest(dst) != new:
            raise ValueError(f"Current release file changed: {rel}")
        if old is not None and digest(_safe(backup, "old/" + rel)) != old:
            raise ValueError(f"Backup corrupted: {rel}")
    txn.mkdir()
    for row in entries:
        rel, old = row["path"], row["old"]
        if old is not None:
            _atomic_copy(_safe(backup, "old/" + rel), _safe(txn, "old/" + rel), old)
    journal["phase"] = "prepared"
    _json_write(_safe(txn, "journal.json"), journal)
    recover_transaction(target, stream)

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--generate-manifest", action="store_true")
    parser.add_argument("--verify-manifest", action="store_true")
    parser.add_argument("--recover-only", action="store_true")
    parser.add_argument("--rollback", metavar="BACKUP_NAME", help="Restore release-owned code from named backup; data unaffected")
    opts = parser.parse_args()
    source = Path(__file__).absolute().parent
    try:
        if opts.generate_manifest:
            print(generate_manifest(source))
            return 0
        if opts.verify_manifest:
            print(f"PASS: verified {len(verify_manifest(source))} release files")
            return 0
        if not opts.target:
            parser.error("--target is required for update or recovery")
        if opts.recover_only or opts.rollback:
            target = Path(os.path.abspath(opts.target))
            if not target.is_dir():
                raise ValueError("Invalid target directory")
            with InstanceLock(_safe(target, LOCK)):
                recover_transaction(target)
                if opts.rollback:
                    rollback_backup(target, opts.rollback)
            return 0
        return sync_files(source, opts.target)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
