"""Upload the built site to the server over SSH (ANF-48), atomically.

Layout on the server:
    <remote dir>/releases/<timestamp>/   one directory per upload
    <remote dir>/current -> releases/<timestamp>   switched with one rename
Visitors never see a half-uploaded site; the last KEEP releases stay for a rollback.

Settings (.env, never committed):
    PORTWATCH_SSH_HOST=my-server          # host alias from ~/.ssh/config
    PORTWATCH_REMOTE_DIR=/var/www/<name>
    PORTWATCH_SSH_KEY=path/to/key         # optional: use only this key
    PORTWATCH_SSH=path/to/ssh.exe         # optional: another ssh program
"""
from __future__ import annotations

import io
import os
import re
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path

KEEP = 5
SAFE_DIR = re.compile(r"^/var/www/[A-Za-z0-9._-]+$")  # never anywhere else


def settings() -> tuple[str, str]:
    host = os.environ.get("PORTWATCH_SSH_HOST", "").strip()
    remote = os.environ.get("PORTWATCH_REMOTE_DIR", "").strip().rstrip("/")
    if not host:
        raise SystemExit("PORTWATCH_SSH_HOST is not set (put it into .env)")
    if not SAFE_DIR.match(remote):
        raise SystemExit(f"refusing remote dir {remote!r}: must be /var/www/<name>")
    return host, remote


def pack(site_dir: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in sorted(site_dir.rglob("*")):
            if path.is_file():
                info = tar.gettarinfo(str(path), arcname=path.relative_to(site_dir).as_posix())
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                info.mode = 0o644
                with open(path, "rb") as fh:
                    tar.addfile(info, fh)
    return buf.getvalue()


def remote_script(remote: str, release: str) -> str:
    return f"""set -eu
R='{remote}'
mkdir -p "$R/releases/{release}" "$R/acme"
tar xzf - -C "$R/releases/{release}"
test -f "$R/releases/{release}/index.html"
test -f "$R/releases/{release}/data/projects.json"
find "$R/releases/{release}" -type d -exec chmod 755 {{}} +
ln -sfn "releases/{release}" "$R/current.new"
mv -Tf "$R/current.new" "$R/current"
ls -1dt "$R"/releases/*/ | tail -n +{KEEP + 1} | xargs -r rm -rf
echo "live: {release}"
"""


def _ssh() -> str:
    """Prefer Windows OpenSSH over Cygwin/Git ssh on PATH, which ignore %USERPROFILE%\\.ssh\\config."""
    if own := os.environ.get("PORTWATCH_SSH", "").strip():
        if Path(own).name.lower() not in ("ssh", "ssh.exe"):
            raise SystemExit("PORTWATCH_SSH must be an ssh program")
        return own
    if os.name == "nt":
        win = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
        if win.exists():
            return str(win)
    return "ssh"


def _key() -> list[str]:
    key = os.environ.get("PORTWATCH_SSH_KEY", "").strip()
    if key and not Path(key).is_file():
        raise SystemExit("PORTWATCH_SSH_KEY: file not found")
    return ["-i", key, "-o", "IdentitiesOnly=yes"] if key else []


def upload(site_dir: Path) -> str:
    host, remote = settings()
    if not (site_dir / "index.html").exists() or not (site_dir / "data" / "projects.json").exists():
        raise SystemExit(f"{site_dir} is not a built site (run: python -m portwatch build)")
    release = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    cmd = [_ssh(), *_key(), "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", host, remote_script(remote, release)]
    p = subprocess.run(cmd, input=pack(site_dir), capture_output=True, timeout=300)
    if p.returncode != 0:
        raise SystemExit(f"upload failed ({p.returncode}): {p.stderr.decode('utf-8', 'replace')[-500:]}")
    return p.stdout.decode("utf-8", "replace").strip()
