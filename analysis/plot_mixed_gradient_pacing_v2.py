#!/usr/bin/env python3
"""Plot paired-seed P99 FCT and aggregate throughput for pacing variants."""

import argparse
import csv
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


VARIANTS = (
    ("baseline", "Baseline", "#59636e"),
    ("prototype", "v1 (50 ns)", "#e28e2c"),
    ("prototype_v2_w10000ns_n8_p1000ns", "v2 (1 µs)", "#2878b5"),
)
GROUPS = ("group0", "group1", "group2", "group3")
THROUGHPUT_GROUPS = ("group1", "group2", "group3")


def load_summary(path):
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    summary = {}
    for row in rows:
        if row["reference"] != "baseline":
            continue
        key = (row["group_id"], row["metric"])
        summary[key + ("baseline",)] = (
            float(row["reference_mean"]),
            float(row["reference_sd"]),
        )
        summary[key + (row["variant"],)] = (
            float(row["variant_mean"]),
            float(row["variant_sd"]),
        )
    return summary


def values(summary, group, metric, variant):
    try:
        return summary[(group, metric, variant)]
    except KeyError as error:
        raise ValueError(
            "Missing summary row for {}, {}, {}".format(group, metric, variant)
        ) from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_root = Path(__file__).resolve().parents[1]
    parser.add_argument(
        "--summary-csv",
        type=Path,
        default=default_root
        / "simulation/exp/allreduce/mixed_gradient_retx_pacing/analysis_v2/"
        "comparison_summary.csv",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_root
        / "simulation/exp/allreduce/mixed_gradient_retx_pacing/analysis_v2/"
        "baseline_v1_v2_p99_throughput.png",
    )
    args = parser.parse_args()

    summary = load_summary(args.summary_csv)
    fig, (ax_fct, ax_rate) = plt.subplots(
        1, 2, figsize=(15, 6.8), gridspec_kw={"width_ratios": (1.12, 1)}
    )
    width = 0.23
    offsets = (np.arange(len(VARIANTS)) - (len(VARIANTS) - 1) / 2) * width

    x_fct = np.arange(len(GROUPS))
    fct_bars = []
    fct_data = {}
    for index, (variant, label, color) in enumerate(VARIANTS):
        means, sds = zip(*[
            values(summary, group, "small_p99_us", variant)
            for group in GROUPS
        ])
        fct_data[variant] = means
        bars = ax_fct.bar(
            x_fct + offsets[index],
            means,
            width,
            yerr=sds,
            capsize=3,
            color=color,
            edgecolor="white",
            linewidth=0.7,
            error_kw={"elinewidth": 1.1, "capthick": 1.1},
            label=label,
            zorder=3,
        )
        fct_bars.append(bars)

    ax_fct.set_title("Small-flow P99 FCT")
    ax_fct.set_ylabel("P99 FCT (µs)")
    ax_fct.set_xticks(x_fct)
    ax_fct.set_xticklabels(("G0", "G1", "G2", "G3"))
    ax_fct.set_ylim(bottom=0)
    ax_fct.grid(axis="y", color="#d9dde2", linewidth=0.8, zorder=0)
    ax_fct.set_axisbelow(True)

    baseline_g3 = fct_data["baseline"][-1]
    for index, variant in enumerate(("prototype", VARIANTS[2][0]), start=1):
        value = fct_data[variant][-1]
        reduction = (baseline_g3 - value) / baseline_g3 * 100
        bar = fct_bars[index][3]
        ax_fct.annotate(
            "{:.1f}% vs Baseline".format(reduction),
            xy=(bar.get_x() + bar.get_width() / 2, bar.get_height()),
            xytext=(0, 8),
            textcoords="offset points",
            ha="center",
            va="bottom",
            color=VARIANTS[index][2],
            fontsize=9,
            fontweight="bold",
        )

    x_rate = np.arange(len(THROUGHPUT_GROUPS))
    for index, (variant, label, color) in enumerate(VARIANTS):
        means, sds = zip(*[
            values(summary, group, "aggregate_large_throughput_gbps", variant)
            for group in THROUGHPUT_GROUPS
        ])
        ax_rate.bar(
            x_rate + offsets[index],
            means,
            width,
            yerr=sds,
            capsize=3,
            color=color,
            edgecolor="white",
            linewidth=0.7,
            error_kw={"elinewidth": 1.1, "capthick": 1.1},
            label=label,
            zorder=3,
        )

    retransmissions = {
        group: [
            values(summary, group, "large_retransmission_packets", variant)[0]
            for variant, _, _ in VARIANTS
        ]
        for group in THROUGHPUT_GROUPS
    }
    rate_labels = []
    for group in THROUGHPUT_GROUPS:
        counts = "/".join(
            str(round(count)) for count in retransmissions[group]
        )
        rate_labels.append("{}\nRetx {}".format(group.upper(), counts))

    ax_rate.set_title("Large-flow aggregate throughput")
    ax_rate.set_ylabel("Aggregate throughput (Gbps)")
    ax_rate.set_xticks(x_rate)
    ax_rate.set_xticklabels(rate_labels)
    ax_rate.set_ylim(bottom=0)
    ax_rate.grid(axis="y", color="#d9dde2", linewidth=0.8, zorder=0)
    ax_rate.set_axisbelow(True)
    ax_rate.tick_params(axis="x", labelsize=9)

    handles, labels = ax_fct.get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="upper center",
        ncol=3,
        frameon=False,
        bbox_to_anchor=(0.5, 0.98),
    )
    fig.suptitle(
        "Mixed-flow pacing comparison across paired seeds",
        y=1.035,
        fontsize=14,
        fontweight="bold",
    )
    fig.text(
        0.5,
        0.025,
        "Bars show mean across 3 paired seeds; error bars show sample SD. "
        "Retx labels: mean large-flow retransmission packets per run "
        "(Baseline / v1 / v2; rounded).",
        ha="center",
        fontsize=8.5,
        color="#444b53",
    )
    fig.tight_layout(rect=(0.02, 0.09, 0.98, 0.9))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=220, bbox_inches="tight")
    plt.close(fig)
    print("Wrote {}".format(args.output))


if __name__ == "__main__":
    main()
