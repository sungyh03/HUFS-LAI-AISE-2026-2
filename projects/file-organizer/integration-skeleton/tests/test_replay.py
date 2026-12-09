import json
import sys
import unittest
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from journal import read_entries
from replay import replay_steps, visible_files


def entry(seq_no, status, source, destination, *, action="move", message=""):
    return {
        "job_id": "job_01",
        "seq_no": seq_no,
        "plan_id": f"plan_{seq_no}",
        "file_id": f"f_{seq_no}",
        "src_abs_path": str(source),
        "dst_abs_path": str(destination),
        "action": action,
        "status": status,
        "timestamp": "2026-12-08T17:30:00Z",
        "created_dirs": [],
        "message": message,
    }


class ReplayTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.journal = self.root / "job.jsonl"

    def save(self, *entries):
        self.journal.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in entries),
            encoding="utf-8",
        )

    def test_reader_returns_log_order_and_empty_log(self):
        row = entry(1, "PENDING", self.root / "a", self.root / "b")
        final = {**row, "status": "COMMITTED"}
        self.save(row, final)
        self.assertEqual(read_entries(str(self.journal)), [row, final])
        self.save()
        self.assertEqual(read_entries(str(self.journal)), [])

    def test_reader_reports_bad_line_and_inconsistent_identity(self):
        row = entry(1, "PENDING", self.root / "a", self.root / "b")
        self.save(row)
        with self.journal.open("a", encoding="utf-8") as stream:
            stream.write("{bad json}\n")
        with self.assertRaisesRegex(ValueError, "2"):
            read_entries(str(self.journal))
        self.save(row, {**row, "dst_abs_path": str(self.root / "other")})
        with self.assertRaisesRegex(ValueError, "2"):
            read_entries(str(self.journal))
        self.save({**row, "created_dirs": [123]})
        with self.assertRaisesRegex(ValueError, "1"):
            read_entries(str(self.journal))

    def test_uses_final_record_order_and_shows_only_success(self):
        source = PureWindowsPath("C:/원본")
        output = PureWindowsPath("C:/정리")
        link = entry(30, "PENDING", source / "보고서.pdf", output / "문서/보고서.pdf", action="symlink")
        move = entry(10, "PENDING", source / "메모.txt", output / "텍스트/메모.txt")
        failed = entry(20, "FAILED", source / "잠김.txt", output / "잠김.txt", message="잠겨 있어 건너뜀")
        rolled_back = entry(40, "COMMITTED", source / "복구.txt", output / "복구.txt")
        pending = entry(50, "PENDING", source / "중단.txt", output / "중단.txt")
        self.save(
            move,
            link,
            {**link, "status": "COMMITTED"},
            failed,
            {**move, "status": "COMMITTED"},
            rolled_back,
            {**rolled_back, "status": "ROLLED_BACK"},
            pending,
        )
        steps = replay_steps(read_entries(str(self.journal)))
        self.assertEqual([step["seq_no"] for step in steps], [30, 20, 10, 40, 50])
        self.assertEqual(
            [step["status"] for step in steps],
            ["COMMITTED", "FAILED", "COMMITTED", "ROLLED_BACK", "PENDING"],
        )
        self.assertEqual(steps[1]["message"], failed["message"])
        self.assertEqual(visible_files(steps, 0), {})
        link_path, move_path = output / "문서/보고서.pdf", output / "텍스트/메모.txt"
        self.assertEqual(visible_files(steps, 1), {link_path: "symlink"})
        self.assertEqual(visible_files(steps, 2), {link_path: "symlink"})
        self.assertEqual(
            visible_files(steps, len(steps)), {link_path: "symlink", move_path: "move"}
        )

    def test_move_removes_a_source_previously_seen_as_a_target(self):
        source = self.root / "a"
        middle = self.root / "first" / "a"
        last = self.root / "second" / "a"
        steps = replay_steps(
            [
                entry(1, "COMMITTED", source, middle),
                entry(2, "COMMITTED", middle, last),
            ]
        )
        self.assertEqual(set(visible_files(steps, 1)), {middle})
        self.assertEqual(set(visible_files(steps, 2)), {last})

    def test_replay_leaves_real_files_and_journal_unchanged(self):
        source = self.root / "source"
        source.mkdir()
        (source / "보고서.pdf").write_bytes(b"report")
        (source / "메모.txt").write_bytes(b"memo")
        output = self.root / "output"
        output.mkdir()
        (output / "keep.txt").write_bytes(b"existing")
        self.save(
            entry(1, "COMMITTED", source / "보고서.pdf", output / "보고서.pdf", action="symlink"),
            entry(2, "COMMITTED", source / "메모.txt", output / "메모.txt"),
        )

        def snapshot():
            return {
                path.relative_to(self.root): path.read_bytes()
                for path in self.root.rglob("*")
                if path.is_file()
            }

        before = snapshot()
        steps = replay_steps(read_entries(str(self.journal)))
        for position in (0, 1, 2, 1, 0, 2):
            visible_files(steps, position)
        self.assertEqual(snapshot(), before)
        self.assertEqual([path.name for path in output.iterdir()], ["keep.txt"])


if __name__ == "__main__":
    unittest.main()
