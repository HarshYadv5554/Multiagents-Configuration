"""Minimal todo CLI — stack-agnostic example for the workflow loop."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def store_path() -> Path:
    return Path(__file__).resolve().parent.parent / ".todos.json"


def load_items() -> list[dict]:
    path = store_path()
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save_items(items: list[dict]) -> None:
    store_path().write_text(json.dumps(items, indent=2), encoding="utf-8")


def cmd_add(text: str) -> int:
    text = text.strip()
    if not text:
        print("error: empty todo", flush=True)
        return 1
    items = load_items()
    items.append({"id": len(items) + 1, "text": text, "done": False})
    save_items(items)
    print(f"added {items[-1]['id']}: {text}")
    return 0


def cmd_list() -> int:
    items = load_items()
    if not items:
        print("(empty)")
        return 0
    for item in items:
        mark = "x" if item["done"] else " "
        print(f"[{mark}] {item['id']}: {item['text']}")
    return 0


def cmd_done(item_id: int) -> int:
    items = load_items()
    for item in items:
        if item["id"] == item_id:
            item["done"] = True
            save_items(items)
            print(f"done {item_id}")
            return 0
    print(f"error: id {item_id} not found", flush=True)
    return 1


def cmd_clear() -> int:
    items = load_items()
    kept = [item for item in items if not item.get("done")]
    removed = len(items) - len(kept)
    save_items(kept)
    print(f"cleared {removed}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tiny-todo")
    sub = parser.add_subparsers(dest="cmd", required=True)

    add_p = sub.add_parser("add")
    add_p.add_argument("text")

    sub.add_parser("list")

    done_p = sub.add_parser("done")
    done_p.add_argument("id", type=int)

    sub.add_parser("clear")

    args = parser.parse_args(argv)
    if args.cmd == "add":
        return cmd_add(args.text)
    if args.cmd == "list":
        return cmd_list()
    if args.cmd == "done":
        return cmd_done(args.id)
    if args.cmd == "clear":
        return cmd_clear()
    return 2
