"""Fail when checked-in generated adapter files drift from /core."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PLATFORMS = [
    ("cursor", ".cursor"),
    ("claude-code", ".claude"),
    ("openai-codex", ".codex"),
    ("google-antigravity", ".agents"),
    ("opencode", ".opencode"),
]


def load_generate(platform_dir: str):
    path = ROOT / "adapters" / platform_dir / "generate.py"
    spec = importlib.util.spec_from_file_location(f"sync_{platform_dir}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.generate


class GeneratedFilesSyncTests(unittest.TestCase):
    def test_checked_in_generated_files_match_adapters(self) -> None:
        for platform_dir, top in PLATFORMS:
            with self.subTest(platform=platform_dir), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                load_generate(platform_dir)(tmp_path)
                generated = {
                    path.relative_to(tmp_path).as_posix(): path.read_bytes()
                    for path in tmp_path.rglob("*")
                    if path.is_file()
                }
                checked_in_dir = ROOT / top
                checked_in = {
                    path.relative_to(ROOT).as_posix(): path.read_bytes()
                    for path in checked_in_dir.rglob("*")
                    if path.is_file()
                }
                if generated == checked_in:
                    continue
                missing = sorted(set(generated) - set(checked_in))
                extra = sorted(set(checked_in) - set(generated))
                changed = sorted(
                    rel
                    for rel in set(generated) & set(checked_in)
                    if generated[rel] != checked_in[rel]
                )
                self.fail(
                    f"{platform_dir} generated files are stale "
                    f"(missing={missing}, extra={extra}, changed={changed}). "
                    f"Regenerate with: python adapters/{platform_dir}/generate.py --target ."
                )


if __name__ == "__main__":
    unittest.main()
