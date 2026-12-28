import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tiny_todo import cli


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / ".todos.json"
        self.patcher = mock.patch.object(cli, "store_path", return_value=self.path)
        self.patcher.start()

    def tearDown(self) -> None:
        self.patcher.stop()
        self.tmp.cleanup()

    def test_add_and_list(self) -> None:
        self.assertEqual(cli.cmd_add("ship workflow"), 0)
        self.assertEqual(cli.cmd_list(), 0)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data[0]["text"], "ship workflow")
        self.assertFalse(data[0]["done"])

    def test_reject_empty(self) -> None:
        self.assertEqual(cli.cmd_add("  "), 1)

    def test_done(self) -> None:
        cli.cmd_add("a")
        self.assertEqual(cli.cmd_done(1), 0)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertTrue(data[0]["done"])

    def test_done_missing(self) -> None:
        self.assertEqual(cli.cmd_done(99), 1)

    def test_clear_mixed(self) -> None:
        cli.cmd_add("keep")
        cli.cmd_add("drop")
        cli.cmd_done(2)
        self.assertEqual(cli.cmd_clear(), 0)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual([d["text"] for d in data], ["keep"])
        self.assertEqual(data[0]["id"], 1)

    def test_clear_empty(self) -> None:
        self.assertEqual(cli.cmd_clear(), 0)

    def test_clear_none_done(self) -> None:
        cli.cmd_add("a")
        self.assertEqual(cli.cmd_clear(), 0)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 1)


if __name__ == "__main__":
    unittest.main()
