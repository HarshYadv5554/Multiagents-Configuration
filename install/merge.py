"""Safe merge helpers for installer — never overwrite without asking."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

try:  # Python 3.11+
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None  # type: ignore[assignment]


LESSONS_MARKER = "## Lessons (multi-agent workflow)"
WORKFLOW_MARKER = "## Multi-agent engineering workflow"
CODEX_AGENTS_TABLE = "agents"
CODEX_THREAD_KEY = "max_concurrent_threads_per_session"


def prompt_yes_no(message: str, *, default: bool = False, non_interactive: bool = False) -> bool:
    if non_interactive:
        return default
    suffix = " [Y/n] " if default else " [y/N] "
    try:
        answer = input(message + suffix).strip().lower()
    except EOFError:
        return default
    if not answer:
        return default
    return answer in {"y", "yes"}


def write_file_safe(
    path: Path,
    content: str,
    *,
    non_interactive: bool = False,
    force: bool = False,
) -> str:
    """Write content to path. Returns 'wrote' | 'skipped' | 'replaced'."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(content, encoding="utf-8", newline="\n")
        return "wrote"
    existing = path.read_text(encoding="utf-8")
    if existing == content:
        return "skipped"
    if force or prompt_yes_no(
        f"Overwrite differing file {path}?",
        default=False,
        non_interactive=non_interactive,
    ):
        backup = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, backup)
        path.write_text(content, encoding="utf-8", newline="\n")
        return "replaced"
    return "skipped"


def merge_agents_md(
    target: Path,
    template: str,
    *,
    non_interactive: bool = False,
) -> str:
    """Merge workflow sections into existing AGENTS.md without clobbering."""
    path = target / "AGENTS.md"
    if not path.exists():
        path.write_text(template, encoding="utf-8", newline="\n")
        return "wrote"

    existing = path.read_text(encoding="utf-8")
    if WORKFLOW_MARKER in existing and LESSONS_MARKER in existing:
        return "skipped"

    additions: list[str] = []
    if WORKFLOW_MARKER not in existing:
        # Extract workflow section from template (through lessons heading exclusive)
        additions.append(_section_until(template, WORKFLOW_MARKER, LESSONS_MARKER))
    if LESSONS_MARKER not in existing:
        additions.append(_section_from(template, LESSONS_MARKER))

    if not additions:
        return "skipped"

    if not prompt_yes_no(
        f"Merge multi-agent workflow sections into existing {path}?",
        default=True,
        non_interactive=non_interactive,
    ):
        return "skipped"

    backup = path.with_suffix(".md.bak")
    shutil.copy2(path, backup)
    merged = existing.rstrip() + "\n\n" + "\n\n".join(a.strip() for a in additions) + "\n"
    path.write_text(merged, encoding="utf-8", newline="\n")
    return "merged"


def merge_codex_config(
    path: Path,
    generated: str,
    *,
    non_interactive: bool = False,
    force: bool = False,
) -> str:
    """Safely merge the Codex worker cap into an existing `.codex/config.toml`.

    Unrelated settings and comments are preserved; only the `[agents]`
    concurrency key is added or lowered. Returns 'wrote' | 'merged' | 'skipped'.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(generated, encoding="utf-8", newline="\n")
        return "wrote"

    existing = path.read_text(encoding="utf-8")
    if existing == generated:
        return "skipped"

    target = _codex_cap_from_generated(generated)
    merged = merge_codex_config_text(existing, target)
    if merged is None:
        print(
            f"  warning: could not safely merge {path}; left unchanged. "
            f"Set [{CODEX_AGENTS_TABLE}] {CODEX_THREAD_KEY} = {target} manually."
        )
        return "skipped"
    if merged == existing:
        return "skipped"

    if not (
        force
        or prompt_yes_no(
            f"Merge Codex [agents] cap into existing {path} (backup first)?",
            default=True,
            non_interactive=non_interactive,
        )
    ):
        return "skipped"

    backup = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, backup)
    path.write_text(merged, encoding="utf-8", newline="\n")
    return "merged"


def merge_codex_config_text(existing: str, target_cap: int = 3) -> str | None:
    """Return existing TOML with the Codex worker cap merged, or None if unsafe.

    The result is never higher than 3. An existing stricter cap is preserved.
    Comments, unrelated keys and later tables are left intact.
    """
    target = max(1, min(3, int(target_cap)))
    lines = existing.splitlines()
    code_lines: list[str] = []
    state: str | None = None
    for line in lines:
        code, state = _scan_toml_line(line, state)
        code_lines.append(code)
    if state is not None:  # unterminated multiline string
        return None

    current_table: str | None = None
    seen_table = False
    agents_header: int | None = None
    agents_cap_line: int | None = None
    agents_cap_value: int | None = None
    dotted_cap_line: int | None = None
    dotted_cap_value: int | None = None
    dotted_agents_lines: list[int] = []
    root_inline_agents = False

    for idx, code in enumerate(code_lines):
        stripped = code.strip()
        if not stripped:
            continue

        if stripped.startswith("["):
            is_array = stripped.startswith("[[")
            if is_array:
                if not stripped.endswith("]]"):
                    continue
                inner = stripped[2:-2].strip()
            elif stripped.endswith("]"):
                inner = stripped[1:-1].strip()
            else:
                continue
            name = _normalise_table_name(inner)
            if is_array and name == CODEX_AGENTS_TABLE:
                return None
            if name == CODEX_AGENTS_TABLE:
                if agents_header is not None:
                    return None
                agents_header = idx
            current_table = name
            seen_table = True
            continue

        if current_table == CODEX_AGENTS_TABLE:
            if "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            key = key.strip()
            if key == CODEX_THREAD_KEY:
                if agents_cap_line is not None:
                    return None
                parsed = _parse_toml_int(value.strip())
                if parsed is None:
                    return None
                agents_cap_line = idx
                agents_cap_value = parsed
            continue

        if not seen_table:
            if "=" not in stripped:
                return None
            key_part, value_part = stripped.split("=", 1)
            key_part = key_part.strip()
            if key_part == CODEX_AGENTS_TABLE:
                root_inline_agents = True
            elif key_part.startswith(CODEX_AGENTS_TABLE + "."):
                dotted_agents_lines.append(idx)
                rest = key_part[len(CODEX_AGENTS_TABLE) + 1 :]
                if rest == CODEX_THREAD_KEY:
                    if dotted_cap_line is not None:
                        return None
                    parsed = _parse_toml_int(value_part.strip())
                    if parsed is None:
                        return None
                    dotted_cap_line = idx
                    dotted_cap_value = parsed

    if root_inline_agents:
        return None

    if agents_header is not None:
        # Mixing root dotted `agents.*` keys with an `[agents]` table is invalid TOML.
        if dotted_agents_lines or dotted_cap_line is not None:
            return None
        if agents_cap_line is not None:
            assert agents_cap_value is not None
            if agents_cap_value <= target:
                return existing
            replaced = _replace_table_cap_line(lines[agents_cap_line], target)
            if replaced is None:
                return None
            new_lines = list(lines)
            new_lines[agents_cap_line] = replaced
            return _validated_toml(_join_toml_lines(new_lines))
        new_lines = (
            lines[: agents_header + 1]
            + [f"{CODEX_THREAD_KEY} = {target}"]
            + lines[agents_header + 1 :]
        )
        return _validated_toml(_join_toml_lines(new_lines))

    if dotted_cap_line is not None:
        assert dotted_cap_value is not None
        if dotted_cap_value <= target:
            return existing
        replaced = _replace_dotted_cap_line(lines[dotted_cap_line], target)
        if replaced is None:
            return None
        new_lines = list(lines)
        new_lines[dotted_cap_line] = replaced
        return _validated_toml(_join_toml_lines(new_lines))

    if dotted_agents_lines:
        insert_at = dotted_agents_lines[-1] + 1
        new_lines = (
            lines[:insert_at]
            + [f"{CODEX_AGENTS_TABLE}.{CODEX_THREAD_KEY} = {target}"]
            + lines[insert_at:]
        )
        return _validated_toml(_join_toml_lines(new_lines))

    block = [
        "# multi-agent-workflow: cap concurrent worker threads (max 3)",
        f"[{CODEX_AGENTS_TABLE}]",
        f"{CODEX_THREAD_KEY} = {target}",
    ]
    new_lines = list(lines)
    if new_lines and new_lines[-1].strip() != "":
        new_lines.append("")
    new_lines.extend(block)
    return _validated_toml(_join_toml_lines(new_lines))


def _codex_cap_from_generated(generated: str) -> int:
    match = re.search(
        r"^\s*" + re.escape(CODEX_THREAD_KEY) + r"\s*=\s*(\d+)\s*(?:#.*)?$",
        generated,
        flags=re.MULTILINE,
    )
    if not match:
        return 3
    return max(1, min(3, int(match.group(1))))


def _normalise_table_name(inner: str) -> str:
    name = inner.strip()
    if len(name) >= 2 and name[0] == name[-1] and name[0] in {'"', "'"}:
        name = name[1:-1].strip()
    return name


def _parse_toml_int(value: str) -> int | None:
    if not re.fullmatch(r"\d+", value):
        return None
    return int(value)


def _replace_table_cap_line(line: str, new_value: int) -> str | None:
    pattern = (
        r"^(\s*"
        + re.escape(CODEX_THREAD_KEY)
        + r"\s*=\s*)(\d+)(\s*(?:#.*)?)$"
    )
    match = re.match(pattern, line)
    if not match:
        return None
    return f"{match.group(1)}{new_value}{match.group(3)}"


def _replace_dotted_cap_line(line: str, new_value: int) -> str | None:
    dotted = re.escape(f"{CODEX_AGENTS_TABLE}.{CODEX_THREAD_KEY}")
    pattern = r"^(\s*" + dotted + r"\s*=\s*)(\d+)(\s*(?:#.*)?)$"
    match = re.match(pattern, line)
    if not match:
        return None
    return f"{match.group(1)}{new_value}{match.group(3)}"


def _join_toml_lines(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def _validated_toml(text: str) -> str | None:
    if tomllib is not None:
        try:
            tomllib.loads(text)
        except Exception:
            return None
    return text


def _find_triple_close(line: str, delim: str, start: int) -> int:
    if delim == "'''":
        return line.find("'''", start)
    pos = start
    while True:
        idx = line.find('"""', pos)
        if idx < 0:
            return -1
        backslashes = 0
        j = idx - 1
        while j >= 0 and line[j] == "\\":
            backslashes += 1
            j -= 1
        if backslashes % 2 == 0:
            return idx
        pos = idx + 1


def _scan_toml_line(line: str, state: str | None) -> tuple[str, str | None]:
    """Return (code before strings/comments, multiline state at end of line).

    `state` is an open triple-quote delimiter or None. A line that starts
    inside a multiline string is never treated as a table header or key.
    """
    if state is not None:
        close = _find_triple_close(line, state, 0)
        if close < 0:
            return "", state
        _, next_state = _scan_toml_fragment(line[close + 3 :])
        return "", next_state
    return _scan_toml_fragment(line)


def _scan_toml_fragment(line: str) -> tuple[str, str | None]:
    n = len(line)
    i = 0
    code: list[str] = []
    while i < n:
        if line.startswith('"""', i) or line.startswith("'''", i):
            delim = line[i : i + 3]
            close = _find_triple_close(line, delim, i + 3)
            if close < 0:
                return "".join(code), delim
            i = close + 3
            continue
        ch = line[i]
        if ch == "#":
            break
        if ch == '"':
            j = i + 1
            while j < n:
                if line[j] == "\\":
                    j += 2
                    continue
                if line[j] == '"':
                    break
                j += 1
            if j >= n:
                return "".join(code), None
            i = j + 1
            continue
        if ch == "'":
            close = line.find("'", i + 1)
            if close < 0:
                return "".join(code), None
            i = close + 1
            continue
        code.append(ch)
        i += 1
    return "".join(code), None


def _section_until(text: str, start: str, end: str) -> str:
    i = text.find(start)
    if i < 0:
        return ""
    j = text.find(end, i)
    if j < 0:
        return text[i:].strip()
    return text[i:j].strip()


def _section_from(text: str, start: str) -> str:
    i = text.find(start)
    if i < 0:
        return ""
    return text[i:].strip()
