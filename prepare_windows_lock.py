"""Prepare a complete, hashed Windows wheelhouse/lock for one Python ABI.

Run explicitly on Windows. This uses the host's pip index configuration to
obtain/build wheels; it does not install packages in the running interpreter.
Use an approved index. Hashes secure subsequent installs against drift, not
the provenance of the initial resolution.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from email.parser import BytesParser
from pathlib import Path

from instance_lock import InstanceLock

ROOT = Path(__file__).resolve().parent


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def lock_wheels(wheels: Path, output: Path):
    names = {}
    for wheel in sorted(wheels.glob("*.whl")):
        with zipfile.ZipFile(wheel) as archive:
            metas = [name for name in archive.namelist() if re.fullmatch(r"[^/]+\.dist-info/METADATA", name)]
            if len(metas) != 1:
                raise ValueError(f"Malformed wheel metadata: {wheel.name}")
            metadata = BytesParser().parsebytes(archive.read(metas[0]))
        name = re.sub("[-_.]+", "-", str(metadata["Name"]).lower())
        version = str(metadata["Version"])
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) or not re.fullmatch(r"[A-Za-z0-9.!+_-]+", version):
            raise ValueError(f"Bad wheel name/version: {wheel.name}")
        if name in names:
            raise ValueError(f"Multiple wheels for {name}: clean the wheelhouse")
        names[name] = f"{name}=={version} --hash=sha256:{file_hash(wheel)}"
    if not names:
        raise ValueError("No wheels obtained")
    output.write_text("# Complete per-platform wheel resolution.\n" + "\n".join(names[key] for key in sorted(names)) + "\n", encoding="utf-8")


def install_profile(folder: Path, profile: str) -> int:
    if sys.prefix == sys.base_prefix:
        print("ERROR: activate a dedicated virtual environment; global Python is not supported.")
        return 2
    cmd = [sys.executable, "-m", "pip", "install", "--require-hashes", "--no-index", "--find-links", str(folder / "wheels"), "-r", str(folder / "requirements.lock")]
    for command in (cmd, [sys.executable, "-m", "pip", "check"]):
        result = subprocess.run(command, cwd=ROOT)
        if result.returncode:
            return result.returncode
    env = dict(os.environ)
    if profile == "build":
        env["PLAYWRIGHT_BROWSERS_PATH"] = "0"
    return subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], cwd=ROOT, env=env).returncode


def prepare(args):
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64") or sys.version_info[:2] not in ((3, 11), (3, 12)):
        print("ERROR: run on Windows x64 with CPython 3.11 or 3.12.")
        return 2
    # This directory stores generated local dependencies and is not in update manifest.
    base = ROOT / ".smartagent_wheels"
    base.mkdir(exist_ok=True)
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}-win-amd64-{args.profile}"
    out = base / tag
    requirements = ROOT / "requirements.txt"
    build_requirements = ROOT / "requirements-build.txt"
    inputs = {"requirements.txt": file_hash(requirements)}
    if args.profile == "build":
        inputs["requirements-build.txt"] = file_hash(build_requirements)
    if out.exists() and not args.refresh:
        try:
            if json.loads((out / "inputs.json").read_text(encoding="utf-8")) == inputs and (out / "requirements.lock").is_file():
                print(f"REUSE: {out}")
                return install_profile(out, args.profile) if args.install else 0
            print("ERROR: stale or incomplete lock. Run explicitly with --refresh to resolve updated requirements.")
        except (OSError, ValueError):
            print("ERROR: unreadable lock. Run explicitly with --refresh to resolve updated requirements.")
        return 3
    with tempfile.TemporaryDirectory(prefix="prepare_", dir=base) as tmp:
        staging = Path(tmp) / tag
        wheels = staging / "wheels"
        wheels.mkdir(parents=True)
        cmd = [sys.executable, "-m", "pip", "wheel", "--wheel-dir", str(wheels), "-r", str(requirements)]
        if args.profile == "build":
            cmd += ["-r", str(build_requirements)]
        completed = subprocess.run(cmd, cwd=ROOT)
        if completed.returncode:
            return completed.returncode
        try:
            lock_wheels(wheels, staging / "requirements.lock")
            (staging / "inputs.json").write_text(json.dumps(inputs, sort_keys=True), encoding="utf-8")
            previous = base / (tag + ".previous")
            if previous.exists():
                shutil.rmtree(previous)
            if out.exists():
                os.replace(out, previous)
            try:
                os.replace(staging, out)
            except OSError:
                if previous.exists():
                    os.replace(previous, out)
                raise
            print(f"READY: {out}")
            return install_profile(out, args.profile) if args.install else 0
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            print(f"ERROR: {exc}")
            return 4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=["runtime", "build"], default="runtime")
    parser.add_argument("--refresh", action="store_true", help="Explicitly replace an earlier wheelhouse")
    parser.add_argument("--install", action="store_true", help="Install locked wheels and Chromium into current venv")
    args = parser.parse_args()
    try:
        with InstanceLock(ROOT / ".smartagent.lock"):
            return prepare(args)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
