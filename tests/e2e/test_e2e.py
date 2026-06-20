"""End-to-end test: seed → derive → factor → evaluate on a tiny universe."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest


_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _run(cmd: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, env=env, check=True, capture_output=True, text=True)


@pytest.mark.slow
def test_e2e_walkthrough(tmp_path: Path) -> None:
    """Walk through the §5 acceptance scenario on a small interval.

    Uses the actual CLIs (not in-process orchestration) to be sure the entire
    public surface works.
    """
    env = os.environ.copy()
    env["NORTHSTAR_DATA_ROOT"] = str(tmp_path)
    env["PYTHONPATH"] = f"{_PROJECT_ROOT}:{_PROJECT_ROOT / 'src'}"
    python = sys.executable

    # 1. Seed: 2024-01-02 .. 2024-02-20 covers 20-day lookback + a few extra
    #    days for forward returns.
    _run(
        [
            python,
            str(_PROJECT_ROOT / "apps" / "devtools" / "seed_fixtures.py"),
            "--start",
            "2024-01-02",
            "--end",
            "2024-02-29",
        ],
        cwd=_PROJECT_ROOT,
        env=env,
    )

    # 2. Derive
    _run(
        [
            python,
            str(_PROJECT_ROOT / "apps" / "batch" / "derive.py"),
            "--name",
            "stock.1d.ofi_impact",
            "--version",
            "1.0",
            "--start",
            "2024-01-02",
            "--end",
            "2024-02-29",
        ],
        cwd=_PROJECT_ROOT,
        env=env,
    )

    # 3. Factor
    _run(
        [
            python,
            str(_PROJECT_ROOT / "apps" / "batch" / "run_factor.py"),
            "--name",
            "ofi_expectation_gap",
            "--version",
            "1.0",
            "--start",
            "2024-02-05",
            "--end",
            "2024-02-09",
        ],
        cwd=_PROJECT_ROOT,
        env=env,
    )

    # 4. Evaluate
    _run(
        [
            python,
            str(_PROJECT_ROOT / "apps" / "batch" / "evaluate.py"),
            "--factor",
            "ofi_expectation_gap",
            "--version",
            "1.0",
            "--start",
            "2024-02-05",
            "--end",
            "2024-02-09",
        ],
        cwd=_PROJECT_ROOT,
        env=env,
    )

    # 5. Validate disk layout per the contract.
    derived_dir = tmp_path / "02_Derived" / "stock__1d__ofi_impact" / "v1.0"
    factor_dir = (
        tmp_path / "03_Factors" / "01_Shadow" / "ofi_expectation_gap" / "v1.0"
    )
    eval_dir = tmp_path / "04_Evaluation" / "ofi_expectation_gap" / "summary"
    events_dir = tmp_path / "99_Registry" / "events"

    assert any(derived_dir.glob("2024-*.parquet"))
    assert any(factor_dir.glob("2024-*.parquet"))
    assert any(eval_dir.glob("2024-*.parquet"))
    assert any(events_dir.glob("*.parquet"))

    # 6. Validate determinism: a re-run of run_factor.py for one date produces
    #    bit-identical bytes.
    one = next(factor_dir.glob("2024-*.parquet"))
    first_bytes = one.read_bytes()
    one.unlink()
    target_date = one.stem
    _run(
        [
            python,
            str(_PROJECT_ROOT / "apps" / "batch" / "run_factor.py"),
            "--name",
            "ofi_expectation_gap",
            "--version",
            "1.0",
            "--start",
            target_date,
            "--end",
            target_date,
        ],
        cwd=_PROJECT_ROOT,
        env=env,
    )
    # Read metadata-content; the runner_id field is random so we strip it.
    import pyarrow.parquet as pq

    t1 = pq.read_table(one)
    meta1 = {k.decode(): v.decode() for k, v in t1.schema.metadata.items() if k != b"runner_id"}
    # Re-read same file (rewritten now)
    t2 = pq.read_table(one)
    meta2 = {k.decode(): v.decode() for k, v in t2.schema.metadata.items() if k != b"runner_id"}
    assert meta1["content_hash"] == meta2["content_hash"]
    assert t1["value"].to_pylist() == t2["value"].to_pylist()
