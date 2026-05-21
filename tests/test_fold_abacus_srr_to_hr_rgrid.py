#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "fold_abacus_srr_to_hr_rgrid.py"


def write_matrix_csr(path: Path, label: str, dim: int, blocks: dict[tuple[int, int, int], dict[tuple[int, int], float]]) -> None:
    lines = ["STEP: 0", f"Matrix Dimension of {label}: {dim}", f"Matrix number of {label}: {len(blocks)}"]
    for key, entries in blocks.items():
        values = []
        cols = []
        row_ptr = [0]
        for row in range(dim):
            for col in range(dim):
                value = entries.get((row, col), 0.0)
                if value != 0.0:
                    values.append(value)
                    cols.append(col)
            row_ptr.append(len(values))
        lines.append(f"{key[0]} {key[1]} {key[2]} {len(values)}")
        if values:
            lines.append(" ".join(f"{value:.16e}" for value in values))
            lines.append(" ".join(str(col) for col in cols))
            lines.append(" ".join(str(ptr) for ptr in row_ptr))
    path.write_text("\n".join(lines) + "\n")


def write_rr(path: Path, dim: int, blocks: dict[tuple[int, int, int], list[dict[tuple[int, int], float]]]) -> None:
    lines = ["STEP: 0", f"Matrix Dimension of r(R): {dim}", f"Matrix number of r(R): {len(blocks)}"]
    for key, components in blocks.items():
        lines.append(f"{key[0]} {key[1]} {key[2]}")
        for entries in components:
            values = []
            cols = []
            row_ptr = [0]
            for row in range(dim):
                for col in range(dim):
                    value = entries.get((row, col), 0.0)
                    if value != 0.0:
                        values.append(value)
                        cols.append(col)
                row_ptr.append(len(values))
            lines.append(str(len(values)))
            if values:
                lines.append(" ".join(f"{value:.16e}" for value in values))
                lines.append(" ".join(str(col) for col in cols))
                lines.append(" ".join(str(ptr) for ptr in row_ptr))
    path.write_text("\n".join(lines) + "\n")


def test_fold_preserves_equivalent_nonzero_blocks() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        hr = root / "hrs1_nao.csr"
        srs = root / "srs1_nao.csr"
        rr = root / "rr.csr"
        out_srs = root / "srs1_nao.folded.csr"
        out_rr = root / "rr.folded.csr"
        report = root / "fold-report.json"

        target_keys = {
            (-1, -1, -1): {},
            (0, -1, -1): {},
            (-1, 0, -1): {},
            (0, 0, -1): {},
            (-1, -1, 0): {},
            (0, -1, 0): {},
            (-1, 0, 0): {},
            (0, 0, 0): {(0, 0): 1.0, (1, 1): 1.0},
        }
        write_matrix_csr(hr, "H(R)", 2, target_keys)

        write_matrix_csr(
            srs,
            "S(R)",
            2,
            {
                (0, 0, 0): {(0, 0): 1.0, (1, 1): 1.0},
                (1, 0, 0): {(0, 1): 0.1},
                (-1, 0, 0): {(1, 0): 0.2},
            },
        )
        write_rr(
            rr,
            2,
            {
                (1, 0, 0): [{(0, 1): 2.0}, {}, {}],
                (-1, 0, 0): [{(1, 0): 3.0}, {}, {}],
            },
        )

        subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--hr",
                str(hr),
                "--srs",
                str(srs),
                "--out-srs",
                str(out_srs),
                "--rr",
                str(rr),
                "--out-rr",
                str(out_rr),
                "--report",
                str(report),
                "--validate-overlap",
            ],
            check=True,
        )

        data = json.loads(report.read_text())
        assert data["mp_grid"] == [2, 2, 2]
        assert data["srs"]["input_blocks"] == 3
        assert data["srs"]["output_blocks"] == 8
        assert data["srs"]["fold_collisions"] == 1
        assert data["srs_validation"]["min_overlap_eigenvalue"] > 0.0

        folded_srs = out_srs.read_text()
        assert "-1 0 0 2" in folded_srs
        assert "1.0000000000000001e-01 2.0000000000000001e-01" in folded_srs

        folded_rr = out_rr.read_text()
        assert "-1 0 0" in folded_rr
        assert "2.0000000000000000e+00 3.0000000000000000e+00" in folded_rr


if __name__ == "__main__":
    test_fold_preserves_equivalent_nonzero_blocks()
    print("PASS: fold_abacus_srr_to_hr_rgrid")
