"""Find screenshot and video links in markdown/HTML text (ANF-28 collection part)."""
from __future__ import annotations

import re
from urllib.parse import urlparse

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")
# GitHub attachment URLs carry no file extension
IMAGE_HOSTS_NOEXT = (
    ("github.com", "/user-attachments/assets/"),
    ("user-images.githubusercontent.com", "/"),
    ("private-user-images.githubusercontent.com", "/"),
)
VIDEO_HOSTS = ("youtube.com", "www.youtube.com", "youtu.be", "m.youtube.com",
               "streamable.com", "vimeo.com")
# badges and shields are images, but never evidence
IGNORE_HOSTS = ("img.shields.io", "shields.io", "badgen.net", "github.com/badges")

_MD_IMG = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)")
_HTML_IMG = re.compile(r"<img[^>]+src=[\"']([^\"']+)", re.I)
_URL = re.compile(r"https?://[^\s)\]>\"'<]+")


def classify(url: str) -> str | None:
    """Return 'image', 'video' or None."""
    try:
        u = urlparse(url)
    except ValueError:
        return None
    if u.scheme not in ("http", "https"):
        return None
    host, path = u.netloc.lower(), u.path
    if any(h in host + path for h in IGNORE_HOSTS) or "/workflows/" in path and path.endswith("badge.svg"):
        return None
    if host in VIDEO_HOSTS:
        return "video"
    if path.lower().endswith(IMAGE_EXT):
        return "image"
    if any(host == h and path.startswith(p) for h, p in IMAGE_HOSTS_NOEXT):
        return "image"
    return None


def extract(text: str) -> list[tuple[str, str]]:
    """All (url, kind) pairs in order of appearance, deduplicated."""
    seen: dict[str, str] = {}
    candidates = _MD_IMG.findall(text) + _HTML_IMG.findall(text) + _URL.findall(text)
    for url in candidates:
        url = url.rstrip(".,;")
        kind = classify(url)
        if kind and url not in seen:
            seen[url] = kind
    return list(seen.items())
