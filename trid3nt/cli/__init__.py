"""Command line access to the SDK."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from trid3nt.errors import DeclarativeError
from trid3nt.settings import reader
from trid3nt.workspace import cases
from trid3nt.workspace.runs import Runs, event_line


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trid3nt")
    commands = parser.add_subparsers(dest="command", required=True)
    case_parser = commands.add_parser("cases", help="List and manage cases")
    actions = case_parser.add_subparsers(dest="action")
    new = actions.add_parser("new")
    new.add_argument("title")
    rename = actions.add_parser("rename")
    rename.add_argument("case")
    rename.add_argument("title")
    for action in ("rm", "show", "export"):
        sub = actions.add_parser(action)
        sub.add_argument("case")
        if action == "export":
            sub.add_argument("--light", action="store_true")
    for command in ("models", "runs", "logs", "cancel"):
        sub = commands.add_parser(command)
        sub.add_argument("case")
        if command in ("logs", "cancel"):
            sub.add_argument("run")
        if command == "logs":
            sub.add_argument("-v", type=int, choices=(0, 1, 2), default=2)
        if command == "cancel":
            sub.add_argument("--force", action="store_true")
    settings = commands.add_parser("settings")
    settings.add_argument("name", nargs="?")
    settings.add_argument("value", nargs="?")
    return parser


def _print(value: Any) -> None:
    def encode(item: Any) -> Any:
        if hasattr(item, "model_dump"):
            return item.model_dump(mode="json")
        return str(item)

    print(json.dumps(value, default=encode, indent=2, ensure_ascii=True))


def _runs(where: str) -> Runs:
    root = cases.find_case(where)
    if root is None:
        raise DeclarativeError(f"No case found: {where}", error_code="CASE_NOT_FOUND")
    return Runs(root)


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "cases":
            if args.action is None:
                _print(cases.list_cases())
            elif args.action == "new":
                _print(cases.create_case(args.title))
            elif args.action == "rename":
                _print(cases.rename_case(args.case, args.title))
            elif args.action == "rm":
                cases.delete_case(args.case)
            elif args.action == "show":
                _print(cases.case_overview(args.case))
            else:
                print(cases.export_case(args.case, data=not args.light))
        elif args.command == "models":
            _print(cases.case_overview(args.case)["models"])
        elif args.command == "runs":
            _print([run.record for run in _runs(args.case)])
        elif args.command == "logs":
            for event in _runs(args.case).log(args.run, level=args.v):
                print(event_line(event))
        elif args.command == "cancel":
            _print(_runs(args.case).cancel(args.run, force=args.force))
        elif args.value is not None:
            token = reader.bind_person()
            try:
                print(reader.write_user(args.name, _value(args.value)))
            finally:
                reader.reset_person(token)
        else:
            rows = reader.listing()
            if args.name is not None:
                rows = [row for row in rows if row["name"] == args.name.upper()]
                if not rows:
                    raise DeclarativeError(f"No setting found: {args.name}")
            _print(rows)
    except DeclarativeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
