import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop.engine.logs import LogBook


class LogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.book = LogBook(self.base)

    def files(self):
        return "".join(p.read_text(encoding="utf-8") for p in self.base.glob("engine*.log"))

    def test_secrets_never_reach_memory_or_disk(self):
        self.book.redact("s3cret-value")
        self.book.write("info", "x s3cret-value y " + "aB" * 20 + " " + "0f" * 32)
        text = self.book.read()["lines"][0]["text"]
        for output in [text, self.files()]:
            self.assertNotIn("s3cret-value", output)
            self.assertNotIn("aBaB", output)
            self.assertNotIn("0f0f", output)
        self.book.write("info", "client " + "ab" * 16)
        self.assertIn("ab" * 16, self.book.read()["lines"][1]["text"])

    def test_reading_after_a_number_and_per_server(self):
        self.book.write("info", "one")
        self.book.write("warn", "two", "abc")
        self.book.write("error", "three", "abc")
        everything = self.book.read()
        self.assertEqual([line["n"] for line in everything["lines"]], [1, 2, 3])
        self.assertEqual(everything["next"], 3)
        self.assertEqual(self.book.read(after=3), {"next": 3, "lines": []})
        later = self.book.read(server="abc", after=2)
        self.assertEqual([line["text"] for line in later["lines"]], ["three"])
        self.assertEqual(set(later["lines"][0]), {"n", "ts", "level", "server", "text"})
        self.assertEqual(len(self.book.read(server="abc")["lines"]), 2)

    def test_numbers_from_an_older_engine_start_over(self):
        self.book.write("info", "one")
        self.assertEqual(len(self.book.read(after=900)["lines"]), 1)

    def test_lines_and_control_characters(self):
        self.book.write("info", "a\r\n\x1b[31mred\x1b[0m\x07\n\n")
        self.assertEqual([line["text"] for line in self.book.read()["lines"]], ["a", "red"])

    def test_memory_is_limited(self):
        for number in range(5010):
            self.book.write("info", str(number))
        lines = self.book.read()["lines"]
        self.assertEqual((len(lines), lines[0]["text"]), (5000, "10"))

    def test_rotation_keeps_three_files(self):
        with patch("desktop.engine.logs.MAX_BYTES", 2000):
            for number in range(200):
                self.book.write("info", f"line {number} " + "x" * 50)
        names = sorted(p.name for p in self.base.glob("engine*.log"))
        self.assertEqual(names, ["engine.1.log", "engine.2.log", "engine.log"])
        for path in self.base.glob("engine*.log"):
            self.assertLessEqual(path.stat().st_size, 2200)
        self.assertIn("line 199", (self.base / "engine.log").read_text(encoding="utf-8"))

    def test_disk_errors_do_not_stop_the_engine(self):
        with patch("desktop.engine.logs.open", side_effect=OSError("full"), create=True):
            self.book.write("info", "kept in memory")
        self.assertEqual(self.book.read()["lines"][0]["text"], "kept in memory")


if __name__ == "__main__":
    unittest.main()
