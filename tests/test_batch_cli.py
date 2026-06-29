from __future__ import annotations

import argparse
from datetime import date

from apps.batch import aggregate_tick, derive, evaluate, run_factor
from apps.batch._cli import add_date_range_args, add_version_arg


def test_batch_end_defaults_to_today() -> None:
    before = date.today()

    derive_args = derive._parse_args(
        [
            "--name",
            "stock.1d.ofi_impact",
            "--start",
            "2024-01-02",
        ]
    )
    factor_args = run_factor._parse_args(
        [
            "--name",
            "ofi_expectation_gap",
            "--start",
            "2024-04-01",
        ]
    )
    evaluate_args = evaluate._parse_args(
        [
            "--factor",
            "ofi_expectation_gap",
            "--start",
            "2024-04-01",
        ]
    )
    aggregate_args = aggregate_tick._parse_args(
        [
            "--name",
            "stock.1m.quotation",
            "--start",
            "2024-08-09",
        ]
    )

    after = date.today()

    assert before <= derive_args.end <= after
    assert before <= factor_args.end <= after
    assert before <= evaluate_args.end <= after
    assert before <= aggregate_args.end <= after


def test_batch_version_defaults() -> None:
    derive_args = derive._parse_args(
        ["--name", "stock.1d.ofi_impact", "--start", "2024-01-02"]
    )
    factor_args = run_factor._parse_args(
        ["--name", "ofi_expectation_gap", "--start", "2024-04-01"]
    )
    evaluate_args = evaluate._parse_args(
        ["--factor", "ofi_expectation_gap", "--start", "2024-04-01"]
    )
    aggregate_args = aggregate_tick._parse_args(
        ["--name", "stock.1m.quotation", "--start", "2024-08-09"]
    )

    assert derive_args.version == "1.0"
    assert factor_args.version == "1.0"
    assert evaluate_args.version == "1.0"
    assert aggregate_args.version == "1.1"


def test_batch_end_still_accepts_explicit_date() -> None:
    args = derive._parse_args(
        [
            "--name",
            "stock.1d.ofi_impact",
            "--version",
            "1.0",
            "--start",
            "2024-01-02",
            "--end",
            "2024-01-31",
        ]
    )

    assert args.end == date(2024, 1, 31)


def test_batch_version_still_accepts_explicit_value() -> None:
    args = derive._parse_args(
        [
            "--name",
            "stock.1d.ofi_impact",
            "--version",
            "2.0",
            "--start",
            "2024-01-02",
        ]
    )

    assert args.version == "2.0"


def test_date_range_helper_can_make_start_optional() -> None:
    before = date.today()
    parser = argparse.ArgumentParser()
    add_date_range_args(parser, start_required=False)

    args = parser.parse_args([])
    after = date.today()

    assert args.start is None
    assert before <= args.end <= after


def test_version_helper_defaults_to_1_0() -> None:
    parser = argparse.ArgumentParser()
    add_version_arg(parser)

    args = parser.parse_args([])

    assert args.version == "1.0"
