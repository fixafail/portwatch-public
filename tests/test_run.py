"""ANF-47: the scheduled job and writing commands never run twice at the same time."""
import contextlib
import io
import msvcrt
import unittest

from portwatch.__main__ import main
from portwatch.config import load


class TestRunLock(unittest.TestCase):
    def setUp(self):
        load().data_dir.mkdir(parents=True, exist_ok=True)  # missing in a fresh clone

    def test_second_run_is_skipped_while_first_holds_the_lock(self):
        cfg = load()
        with open(cfg.data_dir / ".run.lock", "a+") as fh:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main(["run"])
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        self.assertEqual(rc, 0)
        self.assertIn("still active - skipped", out.getvalue())

    def test_manual_writers_wait_for_the_lock(self):
        cfg = load()
        with open(cfg.data_dir / ".run.lock", "a+") as fh:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            for cmd in (["crawl"], ["evaluate"], ["build"], ["approve", "x"], ["upload"]):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    main(cmd)
                self.assertIn("still active - skipped", out.getvalue(), cmd)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

    def test_read_only_commands_never_blocked(self):
        cfg = load()
        with open(cfg.data_dir / ".run.lock", "a+") as fh:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main(["status"])
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        self.assertNotIn("skipped", out.getvalue())


if __name__ == "__main__":
    unittest.main()
