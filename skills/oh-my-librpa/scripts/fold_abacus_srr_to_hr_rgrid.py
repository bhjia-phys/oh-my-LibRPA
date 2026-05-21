#!/usr/bin/env python3
"""Skill-package wrapper for scripts/fold_abacus_srr_to_hr_rgrid.py."""

from __future__ import annotations

import runpy
from pathlib import Path


def main() -> None:
    here = Path(__file__).resolve()
    candidates = [
        here.parents[3] / "scripts" / "fold_abacus_srr_to_hr_rgrid.py",
        here.parents[1] / "references" / "scripts" / "fold_abacus_srr_to_hr_rgrid.py",
    ]
    for candidate in candidates:
        if candidate.is_file() and candidate != here:
            runpy.run_path(str(candidate), run_name="__main__")
            return
    raise SystemExit(
        "Cannot locate canonical fold_abacus_srr_to_hr_rgrid.py; "
        "use the repository-level scripts/fold_abacus_srr_to_hr_rgrid.py."
    )


if __name__ == "__main__":
    main()
