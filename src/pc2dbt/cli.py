"""Command line entry point: pc2dbt convert XML --out DIR [--strict] [--mapping NAME ...]."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from xml.etree.ElementTree import ParseError

from .convert import convert
from .emit import write_project
from .parser import parse_file
from .report import count_by_level, has_errors

EXIT_OK = 0
EXIT_STRICT_ERRORS = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pc2dbt", description="Convert a PowerCenter XML export into a dbt project."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("convert", help="convert an XML export")
    cmd.add_argument("xml", help="PowerCenter repository export (XML)")
    cmd.add_argument("--out", required=True, help="output directory of the dbt project")
    cmd.add_argument("--strict", action="store_true", help="exit with 1 on any error-level issue")
    cmd.add_argument(
        "--mapping",
        action="append",
        nargs="+",
        default=[],
        metavar="NAME",
        help="convert only these mappings (default: all)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        folder = parse_file(args.xml)
    except (OSError, ParseError) as error:
        print(f"pc2dbt: cannot read {args.xml}: {error}", file=sys.stderr)
        return EXIT_USAGE

    wanted = [name for group in args.mapping for name in group]
    missing = [name for name in wanted if name not in folder.mappings]
    if missing:
        print(f"pc2dbt: mapping not found: {', '.join(missing)}", file=sys.stderr)
        return EXIT_USAGE
    if wanted:
        selected = {name: m for name, m in folder.mappings.items() if name in wanted}
        folder = replace(folder, mappings=selected)

    result = convert(folder)
    write_project(result, args.out)
    counts = count_by_level(result.issues)
    print(
        f"{len(result.models)} models written to {args.out} "
        f"({counts['error']} errors, {counts['warning']} warnings, {counts['info']} info)"
    )
    if args.strict and has_errors(result.issues):
        return EXIT_STRICT_ERRORS
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
