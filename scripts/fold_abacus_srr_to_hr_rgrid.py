#!/usr/bin/env python3
"""Fold ABACUS S(R)/r(R) files onto a QSGW-exported H(R) MP grid.

LibRPA qsgw_band0 may export H(R) on the finite Monkhorst-Pack R grid used
for PyATB head/wing refresh.  ABACUS S(R) and r(R) files can have a larger
real-space support than that grid.  Do not truncate those files to the H(R)
R-list: on coarse grids this can make S(k) non-positive and corrupt PyATB
eigenvectors.  This helper folds all source blocks modulo the target MP grid
and sums equivalent blocks, preserving the matrices seen on that MP k-grid.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

RKey = Tuple[int, int, int]
SparseBlock = Dict[Tuple[int, int], float]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fold ABACUS S(R)/r(R) onto the MP R-list from a QSGW H(R) CSR file."
    )
    parser.add_argument("--hr", required=True, help="QSGW H(R) CSR file defining target R-list")
    parser.add_argument("--srs", help="Input ABACUS S(R) CSR file")
    parser.add_argument("--rr", help="Input ABACUS r(R) CSR file")
    parser.add_argument("--out-srs", help="Output folded S(R) CSR file")
    parser.add_argument("--out-rr", help="Output folded r(R) CSR file")
    parser.add_argument("--report", help="Optional JSON report path")
    parser.add_argument(
        "--drop-threshold",
        type=float,
        default=0.0,
        help="Drop folded sparse entries with |value| <= threshold",
    )
    parser.add_argument(
        "--validate-overlap",
        action="store_true",
        help="Check folded S(k) positive definiteness on the target MP grid",
    )
    parser.add_argument(
        "--min-overlap-eigenvalue",
        type=float,
        default=1.0e-10,
        help="Minimum allowed S(k) eigenvalue when --validate-overlap is set",
    )
    return parser.parse_args()


def read_lines(path: str | Path) -> List[str]:
    return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()


def parse_header(lines: Sequence[str], matrix_label: str) -> Tuple[int, int, int]:
    dim = None
    nblocks = None
    data_start = 0
    for idx, line in enumerate(lines[:40]):
        if "Matrix Dimension" in line:
            dim = int(line.rsplit(":", 1)[1])
        elif "Matrix number" in line:
            nblocks = int(line.rsplit(":", 1)[1])
            data_start = idx + 1
            break
    if dim is None or nblocks is None:
        raise RuntimeError(f"failed to parse {matrix_label} CSR header")
    return dim, nblocks, data_start


def parse_hr_rlist(path: str | Path) -> Tuple[int, List[RKey]]:
    lines = read_lines(path)
    dim, nblocks, idx = parse_header(lines, "H(R)")
    keys: List[RKey] = []
    while idx < len(lines) and len(keys) < nblocks:
        fields = lines[idx].split()
        idx += 1
        if len(fields) != 4:
            continue
        rx, ry, rz, nnz = map(int, fields)
        keys.append((rx, ry, rz))
        if nnz > 0:
            idx += 3
    if len(keys) != nblocks:
        raise RuntimeError(f"expected {nblocks} H(R) blocks, parsed {len(keys)}")
    return dim, keys


def csr_arrays_to_sparse(dim: int, values: Sequence[float], cols: Sequence[int], row_ptr: Sequence[int]) -> SparseBlock:
    if len(row_ptr) != dim + 1:
        raise RuntimeError(f"CSR row pointer has length {len(row_ptr)}, expected {dim + 1}")
    block: SparseBlock = {}
    for row in range(dim):
        for pos in range(row_ptr[row], row_ptr[row + 1]):
            block[(row, cols[pos])] = block.get((row, cols[pos]), 0.0) + values[pos]
    return block


def parse_matrix_csr(path: str | Path) -> Tuple[int, List[Tuple[RKey, SparseBlock]]]:
    lines = read_lines(path)
    dim, nblocks, idx = parse_header(lines, "matrix")
    blocks: List[Tuple[RKey, SparseBlock]] = []
    while idx < len(lines) and len(blocks) < nblocks:
        fields = lines[idx].split()
        idx += 1
        if len(fields) != 4:
            continue
        rx, ry, rz, nnz = map(int, fields)
        block: SparseBlock = {}
        if nnz > 0:
            if idx + 2 >= len(lines):
                raise RuntimeError(f"truncated CSR block in {path}: {(rx, ry, rz)}")
            values = [float(x) for x in lines[idx].split()]
            cols = [int(x) for x in lines[idx + 1].split()]
            row_ptr = [int(x) for x in lines[idx + 2].split()]
            idx += 3
            if len(values) != nnz or len(cols) != nnz:
                raise RuntimeError(f"CSR nnz mismatch in {path}: {(rx, ry, rz)}")
            block = csr_arrays_to_sparse(dim, values, cols, row_ptr)
        blocks.append(((rx, ry, rz), block))
    if len(blocks) != nblocks:
        raise RuntimeError(f"expected {nblocks} blocks in {path}, parsed {len(blocks)}")
    return dim, blocks


def parse_rr(path: str | Path) -> Tuple[int, List[Tuple[RKey, List[SparseBlock]]]]:
    lines = read_lines(path)
    dim, nblocks, idx = parse_header(lines, "r(R)")
    blocks: List[Tuple[RKey, List[SparseBlock]]] = []
    while idx < len(lines) and len(blocks) < nblocks:
        fields = lines[idx].split()
        idx += 1
        if len(fields) != 3:
            continue
        rx, ry, rz = map(int, fields)
        components: List[SparseBlock] = []
        for _ in range(3):
            if idx >= len(lines):
                raise RuntimeError(f"truncated r(R) component in {path}: {(rx, ry, rz)}")
            nnz_fields = lines[idx].split()
            idx += 1
            if not nnz_fields:
                raise RuntimeError(f"empty r(R) nnz line in {path}: {(rx, ry, rz)}")
            nnz = int(nnz_fields[0])
            block: SparseBlock = {}
            if nnz > 0:
                if idx + 2 >= len(lines):
                    raise RuntimeError(f"truncated sparse r(R) data in {path}: {(rx, ry, rz)}")
                values = [float(x) for x in lines[idx].split()]
                cols = [int(x) for x in lines[idx + 1].split()]
                row_ptr = [int(x) for x in lines[idx + 2].split()]
                idx += 3
                if len(values) != nnz or len(cols) != nnz:
                    raise RuntimeError(f"r(R) nnz mismatch in {path}: {(rx, ry, rz)}")
                block = csr_arrays_to_sparse(dim, values, cols, row_ptr)
            components.append(block)
        blocks.append(((rx, ry, rz), components))
    if len(blocks) != nblocks:
        raise RuntimeError(f"expected {nblocks} r(R) blocks in {path}, parsed {len(blocks)}")
    return dim, blocks


def infer_axis_values(target_keys: Sequence[RKey]) -> Tuple[List[int], List[int], List[int]]:
    axes = tuple(sorted({key[axis] for key in target_keys}) for axis in range(3))
    expected = len(axes[0]) * len(axes[1]) * len(axes[2])
    if expected != len(target_keys):
        raise RuntimeError(
            f"target H(R) R-list is not a full MP grid: {len(target_keys)} blocks vs {expected} axis product"
        )
    target_set = set(target_keys)
    missing = [key for key in itertools.product(*axes) if key not in target_set]
    if missing:
        raise RuntimeError(f"target H(R) R-list misses MP-grid keys, first missing key: {missing[0]}")
    return axes  # type: ignore[return-value]


def fold_coord(coord: int, axis_values: Sequence[int]) -> int:
    period = len(axis_values)
    candidates = [value for value in axis_values if (coord - value) % period == 0]
    if len(candidates) != 1:
        raise RuntimeError(f"could not fold coordinate {coord} into axis {list(axis_values)}")
    return candidates[0]


def fold_key(key: RKey, axes: Sequence[Sequence[int]]) -> RKey:
    return tuple(fold_coord(key[axis], axes[axis]) for axis in range(3))  # type: ignore[return-value]


def add_sparse(dest: SparseBlock, src: SparseBlock) -> None:
    for entry, value in src.items():
        dest[entry] = dest.get(entry, 0.0) + value


def sparse_to_csr_arrays(dim: int, block: SparseBlock, threshold: float) -> Tuple[List[float], List[int], List[int]]:
    values: List[float] = []
    cols: List[int] = []
    row_ptr = [0]
    for row in range(dim):
        entries = sorted((col, value) for (irow, col), value in block.items() if irow == row)
        for col, value in entries:
            if abs(value) <= threshold:
                continue
            values.append(value)
            cols.append(col)
        row_ptr.append(len(values))
    return values, cols, row_ptr


def write_matrix_csr(
    path: str | Path,
    label: str,
    dim: int,
    target_keys: Sequence[RKey],
    blocks: Dict[RKey, SparseBlock],
    threshold: float,
) -> Tuple[int, int]:
    written_nnz = 0
    zero_blocks = 0
    out_lines = [
        "STEP: 0",
        f"Matrix Dimension of {label}: {dim}",
        f"Matrix number of {label}: {len(target_keys)}",
    ]
    for key in target_keys:
        values, cols, row_ptr = sparse_to_csr_arrays(dim, blocks.get(key, {}), threshold)
        if not values:
            zero_blocks += 1
            out_lines.append(f"{key[0]} {key[1]} {key[2]} 0")
            continue
        written_nnz += len(values)
        out_lines.append(f"{key[0]} {key[1]} {key[2]} {len(values)}")
        out_lines.append(" ".join(f"{value:.16e}" for value in values))
        out_lines.append(" ".join(str(col) for col in cols))
        out_lines.append(" ".join(str(ptr) for ptr in row_ptr))
    Path(path).write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return written_nnz, zero_blocks


def write_rr(
    path: str | Path,
    dim: int,
    target_keys: Sequence[RKey],
    blocks: Dict[RKey, List[SparseBlock]],
    threshold: float,
) -> Tuple[int, int]:
    written_nnz = 0
    zero_components = 0
    out_lines = [
        "STEP: 0",
        f"Matrix Dimension of r(R): {dim}",
        f"Matrix number of r(R): {len(target_keys)}",
    ]
    for key in target_keys:
        out_lines.append(f"{key[0]} {key[1]} {key[2]}")
        components = blocks.get(key, [{}, {}, {}])
        for component in components:
            values, cols, row_ptr = sparse_to_csr_arrays(dim, component, threshold)
            if not values:
                zero_components += 1
                out_lines.append("0")
                continue
            written_nnz += len(values)
            out_lines.append(str(len(values)))
            out_lines.append(" ".join(f"{value:.16e}" for value in values))
            out_lines.append(" ".join(str(col) for col in cols))
            out_lines.append(" ".join(str(ptr) for ptr in row_ptr))
    Path(path).write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return written_nnz, zero_components


def fold_srs(
    srs_path: str | Path,
    out_path: str | Path,
    dim: int,
    target_keys: Sequence[RKey],
    axes: Sequence[Sequence[int]],
    threshold: float,
) -> dict:
    s_dim, source_blocks = parse_matrix_csr(srs_path)
    if s_dim != dim:
        raise RuntimeError(f"S(R) dim {s_dim} does not match H(R) dim {dim}")
    folded: Dict[RKey, SparseBlock] = {key: {} for key in target_keys}
    collisions = 0
    for source_key, block in source_blocks:
        target_key = fold_key(source_key, axes)
        if folded[target_key]:
            collisions += 1
        add_sparse(folded[target_key], block)
    written_nnz, zero_blocks = write_matrix_csr(out_path, "S(R)", dim, target_keys, folded, threshold)
    return {
        "input_blocks": len(source_blocks),
        "output_blocks": len(target_keys),
        "fold_collisions": collisions,
        "written_nnz": written_nnz,
        "zero_blocks": zero_blocks,
    }


def fold_rr(
    rr_path: str | Path,
    out_path: str | Path,
    dim: int,
    target_keys: Sequence[RKey],
    axes: Sequence[Sequence[int]],
    threshold: float,
) -> dict:
    r_dim, source_blocks = parse_rr(rr_path)
    if r_dim != dim:
        raise RuntimeError(f"r(R) dim {r_dim} does not match H(R) dim {dim}")
    folded: Dict[RKey, List[SparseBlock]] = {key: [{}, {}, {}] for key in target_keys}
    collisions = 0
    for source_key, components in source_blocks:
        target_key = fold_key(source_key, axes)
        if any(folded[target_key]):
            collisions += 1
        for component_idx in range(3):
            add_sparse(folded[target_key][component_idx], components[component_idx])
    written_nnz, zero_components = write_rr(out_path, dim, target_keys, folded, threshold)
    return {
        "input_blocks": len(source_blocks),
        "output_blocks": len(target_keys),
        "fold_collisions": collisions,
        "written_nnz": written_nnz,
        "zero_components": zero_components,
    }


def validate_overlap(path: str | Path, target_keys: Sequence[RKey], axes: Sequence[Sequence[int]], min_allowed: float) -> dict:
    try:
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("--validate-overlap requires numpy") from exc

    dim, blocks_raw = parse_matrix_csr(path)
    blocks = {key: block for key, block in blocks_raw}
    min_eval = math.inf
    max_condition = 0.0
    worst_key = None
    k_axes = [[idx / len(axis_values) for idx in range(len(axis_values))] for axis_values in axes]
    for kpt in itertools.product(*k_axes):
        dense = np.zeros((dim, dim), dtype=np.complex128)
        for rkey in target_keys:
            block = blocks.get(rkey, {})
            if not block:
                continue
            phase = np.exp(2j * np.pi * sum(kpt[axis] * rkey[axis] for axis in range(3)))
            for (row, col), value in block.items():
                dense[row, col] += phase * value
        dense = 0.5 * (dense + dense.conj().T)
        eigvals = np.linalg.eigvalsh(dense).real
        current_min = float(eigvals[0])
        current_max = float(eigvals[-1])
        if current_min < min_eval:
            min_eval = current_min
            worst_key = kpt
        if current_min > 0.0:
            max_condition = max(max_condition, current_max / current_min)
        else:
            max_condition = math.inf
    result = {
        "min_overlap_eigenvalue": min_eval,
        "max_overlap_condition": max_condition,
        "worst_kpoint": list(worst_key) if worst_key is not None else None,
    }
    if min_eval < min_allowed:
        raise RuntimeError(
            f"folded S(k) failed positive-definite check: min eigenvalue {min_eval:.6e} < {min_allowed:.6e}"
        )
    return result


def main() -> int:
    args = parse_args()
    if bool(args.srs) != bool(args.out_srs):
        raise SystemExit("--srs and --out-srs must be provided together")
    if bool(args.rr) != bool(args.out_rr):
        raise SystemExit("--rr and --out-rr must be provided together")
    if not args.srs and not args.rr:
        raise SystemExit("provide --srs/--out-srs, --rr/--out-rr, or both")

    dim, target_keys = parse_hr_rlist(args.hr)
    axes = infer_axis_values(target_keys)
    report = {
        "hr": str(args.hr),
        "dimension": dim,
        "target_blocks": len(target_keys),
        "mp_grid": [len(axis) for axis in axes],
        "axis_values": [list(axis) for axis in axes],
    }

    if args.srs:
        report["srs"] = fold_srs(args.srs, args.out_srs, dim, target_keys, axes, args.drop_threshold)
        if args.validate_overlap:
            report["srs_validation"] = validate_overlap(
                args.out_srs, target_keys, axes, args.min_overlap_eigenvalue
            )

    if args.rr:
        report["rr"] = fold_rr(args.rr, args.out_rr, dim, target_keys, axes, args.drop_threshold)

    text = json.dumps(report, indent=2, sort_keys=True)
    if args.report:
        Path(args.report).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
