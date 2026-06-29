from __future__ import annotations

import argparse
from datetime import date


def add_date_range_args(
    parser: argparse.ArgumentParser,
    *,
    start_required: bool = True,
) -> None:
    parser.add_argument("--start", required=start_required, type=date.fromisoformat)
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        default=date.today(),
        help="End date, inclusive. Defaults to today.",
    )


def add_version_arg(parser: argparse.ArgumentParser, *, default: str = "1.0") -> None:
    parser.add_argument(
        "--version",
        default=default,
        help=f"Manifest version. Defaults to {default}.",
    )
