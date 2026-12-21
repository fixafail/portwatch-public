"""DEC-044: the public copy of this repository must not contain access data or private paths."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = {
    "private key": r"-----BEGIN [A-Z ]*PRIVATE",
    "access token": r"\b(?:gh[pousr]_[A-Za-z0-9]{20}|github_pat_\w{20}|sk-[\w-]{20}|AKIA[0-9A-Z]{16}|xox[abpr]-\w)",
    "password": r"(?i)\b(?:password|passwd|passwort|secret)\s*[=:]\s*[\"'][^\"']+[\"']",
    "home folder": r"(?i)(?:[a-z]:[\\/]+|/[a-z]/|/)(?:users|home)[\\/]+\w",
    "server path": r"/root/|/etc/(?:letsencrypt|nginx|ssh)|/var/www/\w",
    "address in the local network or on the internet": r"\b(?:\d{1,3}\.){3}\d{1,3}\b(?!\.zip)",
    "mail address": r"\b[\w.+-]+@(?!example\.com)[\w-]+\.[a-z]{2,}\b",
}
ALLOWED = {"no@mail.com", "noreply@anthropic.com", "127.0.0.1"}


def private_folders():
    """Folders that leave themselves out of the public copy. They exist in the working repository only."""
    return [f.parent.name for f in ROOT.glob("*/.gitattributes") if "* export-ignore" in f.read_text(encoding="utf-8")]


def public_files():
    ignored = [ln.split()[0] for ln in (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
               if ln.endswith("export-ignore")] + [f"{name}/" for name in private_folders()]
    for f in sorted(ROOT.rglob("*")):
        rel = f.relative_to(ROOT).as_posix()
        if f.is_file() and not rel.startswith((".git/", "data/", ".env", *ignored)) and "__pycache__" not in rel:
            yield rel, f


class TestPublicCopy(unittest.TestCase):
    def test_no_access_data_or_private_paths(self):
        seen = 0
        for rel, f in public_files():
            if rel == "tests/test_public.py":
                continue
            text = f.read_text(encoding="utf-8")   # every public file is text: a picture would fail here
            seen += 1
            for name, pattern in PATTERNS.items():
                found = {m.group(0) for m in re.finditer(pattern, text)} - ALLOWED
                self.assertFalse(found, f"{rel}: {name}")
        self.assertGreater(seen, 30)

    def test_private_folders_are_not_even_mentioned(self):
        for name in private_folders():
            for rel, f in public_files():
                self.assertNotIn(name.lower(), f.read_text(encoding="utf-8").lower(), rel)

    def test_patterns_find_what_they_are_for(self):
        samples = {"private key": "-----BEGIN OPENSSH PRIVATE KEY", "access token": "ghp_" + "a" * 36,
                   "password": 'password = "x1"', "home folder": r"C:\Users\someone", "server path": "/root/x",
                   "address in the local network or on the internet": "10.0.0.7", "mail address": "a.b@mail.org"}
        for name, sample in samples.items():
            self.assertRegex(sample, PATTERNS[name])


if __name__ == "__main__":
    unittest.main()
