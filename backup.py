#!/usr/bin/env python3
"""Daily consistent snapshot of the live SQLite DBs, gzip'd, keeping the last 7 days."""
import gzip
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from datetime import date
from pathlib import Path

HOME = Path.home()
DBS = {
    "9router": HOME / "9router" / "data" / "db" / "data.sqlite",
    "hermes-state": HOME / ".hermes" / "state.db",
    "jobs-state": HOME / "hermes_automation" / "state.sqlite",  # job tracker, read-later, monitor state
    "tasks": HOME / "hermes_automation" / "tasks.sqlite",
    "ntfy-users": HOME / "ntfy" / "data" / "user.db",
    "klip": HOME / ".local" / "state" / "modelhub" / "klip.sqlite",  # Klip Studio queue and review state
}
DEST = HOME / "backups"
KEEP = 7
# Non-DB files 9router needs to come back with the same identity and logins.
ROUTER_FILES = ["docker-compose.yml", ".env", "data/jwt-secret", "data/machine-id", "data/auth"]


def snapshot(name: str, src: Path, day_dir: Path) -> Path:
    tmp = day_dir / f"{name}.sqlite"
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as s, sqlite3.connect(tmp) as d:
        s.backup(d)
    out = tmp.with_suffix(".sqlite.gz")
    with open(tmp, "rb") as fi, gzip.open(out, "wb") as fo:
        shutil.copyfileobj(fi, fo)
    tmp.unlink()
    verify(out)
    return out
def verify(gz: Path) -> None:
    """Restore the snapshot to a temp file and check it opens cleanly."""
    tmp = gz.with_suffix(".verify")
    try:
        with gzip.open(gz, "rb") as fi, open(tmp, "wb") as fo:
            shutil.copyfileobj(fi, fo)
        # immutable: read without creating -wal/-shm files next to the copy
        with sqlite3.connect(f"file:{tmp}?immutable=1", uri=True) as db:
            result = db.execute("pragma quick_check").fetchone()[0]
        if result != "ok":
            raise sqlite3.DatabaseError(f"quick_check: {result}")
    finally:
        tmp.unlink(missing_ok=True)


def router_config(day_dir: Path) -> Path:
    out = day_dir / "9router-config.tar.gz"
    with tarfile.open(out, "w:gz") as tar:
        for rel in ROUTER_FILES:
            tar.add(HOME / "9router" / rel, arcname=rel)
    out.chmod(0o600)
    with tarfile.open(out) as tar:  # verify: every file is readable back
        for member in tar.getmembers():
            if member.isfile():
                tar.extractfile(member).read()
    return out
OWUI = "open-webui"  # chat portal container; its data lives in a root-owned Docker volume
OWUI_SNAPSHOT = """
import shutil, sqlite3
from pathlib import Path
out = Path('/tmp/owui-backup'); shutil.rmtree(out, ignore_errors=True); out.mkdir()
with sqlite3.connect('file:/app/backend/data/webui.db?mode=ro', uri=True) as s, sqlite3.connect(out / 'webui.sqlite') as d:
    s.backup(d)
"""


def open_webui(day_dir: Path) -> Path:
    """Chats, accounts, notes and uploaded files of the chat portal, copied out through docker exec."""
    docker = ["docker", "exec", OWUI]
    subprocess.run([*docker, "python3", "-c", OWUI_SNAPSHOT], check=True, capture_output=True, timeout=300)
    out = day_dir / "open-webui.tar.gz"
    try:
        with open(out, "wb") as f:
            subprocess.run([*docker, "tar", "czf", "-", "-C", "/tmp/owui-backup", "webui.sqlite",
                            "-C", "/app/backend/data", "uploads"], stdout=f, check=True, timeout=600)
    finally:
        subprocess.run([*docker, "rm", "-rf", "/tmp/owui-backup"], capture_output=True, timeout=60)
    out.chmod(0o600)
    tmp = day_dir / "webui.verify"
    try:  # verify: every member reads back and the database passes quick_check
        with tarfile.open(out) as tar:
            for member in tar.getmembers():
                if member.isfile():
                    data = tar.extractfile(member).read()
                    if member.name.endswith("webui.sqlite"):
                        tmp.write_bytes(data)
        with sqlite3.connect(f"file:{tmp}?immutable=1", uri=True) as db:
            result = db.execute("pragma quick_check").fetchone()[0]
        if result != "ok":
            raise sqlite3.DatabaseError(f"quick_check: {result}")
    finally:
        tmp.unlink(missing_ok=True)
    return out


def main() -> int:
    day_dir = DEST / date.today().isoformat()
    day_dir.mkdir(parents=True, exist_ok=True)
    DEST.chmod(0o700)
    (day_dir / "OK").unlink(missing_ok=True)  # a rerun that fails must not keep the earlier run marker
    failed = 0
    for name, src in DBS.items():
        try:
            print(f"{name}: {snapshot(name, src, day_dir)}")
        except (sqlite3.Error, OSError) as err:
            print(f"{name}: GAGAL {err}", file=sys.stderr)
            failed += 1
    try:
        print(f"9router-config: {router_config(day_dir)}")
    except OSError as err:
        print(f"9router-config: GAGAL {err}", file=sys.stderr)
        failed += 1
    try:
        print(f"open-webui: {open_webui(day_dir)}")
    except (OSError, subprocess.SubprocessError, sqlite3.Error, tarfile.TarError) as err:
        print(f"open-webui: GAGAL {err}", file=sys.stderr)
        failed += 1
    # failed days must not push complete backups out of the retention window
    complete = sorted(p for p in DEST.iterdir() if p.is_dir() and (p / "OK").exists())
    keep = set(complete[-KEEP:]) | {day_dir}
    for old in (p for p in DEST.iterdir() if p.is_dir() and p not in keep):
        shutil.rmtree(old)
    if failed:
        from digest import load_env  # only needed on failure
        from hub import notify
        from tg import send
        env = load_env()
        notify.publish(env, "alerts", "Backup VPS gagal", f"{failed} item. Cek: journalctl -u db-backup",
                       "high", fallback=False)
        send(env, f"<b>Backup VPS gagal</b> ({failed} item). Cek: journalctl -u db-backup")
        return 1
    (day_dir / "OK").write_text("")  # the Hub widget trusts this marker, not the mere presence of files
    return 0


if __name__ == "__main__":
    sys.exit(main())
