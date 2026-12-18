#!/usr/bin/env python3
"""Compare FCT and retransmission statistics for two 11-column FCT files."""

import argparse
import math
import statistics
from pathlib import Path
from typing import Dict, List


# FCT rows are emitted by simulation/scratch/ring-allreduce.cc::qp_finish.
COLUMNS = {
    "src": 0,
    "dst": 1,
    "sport": 2,
    "dport": 3,
    "flow_size_bytes": 4,
    "start_time_ns": 5,
    "fct_ns": 6,
    "standalone_fct_ns": 7,
    "retx_bytes": 8,
    "timeout_count": 9,
    "qp_id": 10,
}


def read_fct_file(path: Path) -> List[List[int]]:
    rows = []
    with path.open(encoding="utf-8") as fct_file:
        for line_no, line in enumerate(fct_file, 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            fields = line.split()
            if len(fields) != len(COLUMNS):
                raise ValueError(
                    f"{path}:{line_no}: expected {len(COLUMNS)} columns, "
                    f"got {len(fields)}"
                )
            try:
                row = [int(field) for field in fields]
            except ValueError as exc:
                raise ValueError(f"{path}:{line_no}: all columns must be integers") from exc
            if row[COLUMNS["standalone_fct_ns"]] <= 0:
                raise ValueError(f"{path}:{line_no}: standalone FCT must be positive")
            rows.append(row)
    if not rows:
        raise ValueError(f"{path}: no FCT records found")
    return rows


def percentile(values: List[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


def summarize(label: str, rows: List[List[int]]) -> None:
    fct = [row[COLUMNS["fct_ns"]] for row in rows]
    slowdown = [
        row[COLUMNS["fct_ns"]] / row[COLUMNS["standalone_fct_ns"]]
        for row in rows
    ]
    retx = [row[COLUMNS["retx_bytes"]] for row in rows]

    print(f"\n{label} (n={len(rows)})")
    print(
        "  FCT (ns): "
        f"mean={statistics.mean(fct):.2f}, P99={percentile(fct, 0.99):.2f}"
    )
    print(
        "  Slowdown (FCT / standalone FCT): "
        f"mean={statistics.mean(slowdown):.4f}, "
        f"P99={percentile(slowdown, 0.99):.4f}"
    )
    print(
        "  Retransmission bytes per flow: "
        f"total={sum(retx)}, mean={statistics.mean(retx):.2f}, "
        f"median={statistics.median(retx):.2f}, "
        f"P95={percentile(retx, 0.95):.2f}, "
        f"P99={percentile(retx, 0.99):.2f}, max={max(retx)}"
    )


def plot_fct_cdf(
    datasets: Dict[str, List[List[int]]], output: Path
) -> None:
    try:
        import matplotlib
    except ImportError as exc:
        raise RuntimeError(
            "matplotlib is required to draw the CDF; install it with "
            "'python3 -m pip install matplotlib'"
        ) from exc

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    for label, rows in datasets.items():
        fct = sorted(row[COLUMNS["fct_ns"]] for row in rows)
        cdf = [(i + 1) / len(fct) for i in range(len(fct))]
        plt.plot(fct, cdf, label=label)

    plt.xlabel("Flow Completion Time (ns)")
    plt.ylabel("CDF")
    plt.title("FCT CDF: CC_MODE=0 vs CC_MODE=1")
    plt.grid(True, linestyle="--", alpha=0.5)
    plt.legend()
    plt.tight_layout()
    plt.savefig(output, dpi=200)
    plt.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare FCT and retransmission statistics for CC_MODE=0 and 1."
    )
    parser.add_argument("--cc0", required=True, type=Path, help="CC_MODE=0 FCT file")
    parser.add_argument("--cc1", required=True, type=Path, help="CC_MODE=1 FCT file")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("fct_cdf.png"),
        help="output CDF image (default: fct_cdf.png)",
    )
    args = parser.parse_args()

    datasets = {
        "CC_MODE=0 (no closed-loop retransmission)": read_fct_file(args.cc0),
        "CC_MODE=1 (with closed-loop control)": read_fct_file(args.cc1),
    }
    for label, rows in datasets.items():
        summarize(label, rows)

    plot_fct_cdf(datasets, args.output)
    print(f"\nFCT CDF saved to {args.output}")


if __name__ == "__main__":
    main()
