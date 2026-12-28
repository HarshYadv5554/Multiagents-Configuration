"""Executable eval mirror — run from examples/tiny-todo or via project tests."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "tiny-todo"
sys.path.insert(0, str(EXAMPLE))

from tiny_todo import cli  # noqa: E402


class ClearEval(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / ".todos.json"
        self.patcher = mock.patch.object(cli, "store_path", return_value=self.path)
        self.patcher.start()

    def tearDown(self) -> None:
        self.patcher.stop()
        self.tmp.cleanup()

    def test_clear_removes_only_done(self) -> None:
        cli.cmd_add("keep")
        cli.cmd_add("drop")
        cli.cmd_done(2)
        self.assertEqual(cli.cmd_clear(), 0)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["text"], "keep")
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
