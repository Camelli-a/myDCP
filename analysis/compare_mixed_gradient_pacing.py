#!/usr/bin/env python3
"""Compare baseline and retransmission-pacing mixed-gradient experiments."""

import argparse
import csv
import math
import re
from collections import Counter, defaultdict
from pathlib import Path


GROUPS = ("group0", "group1", "group2", "group3")
VARIANTS = ("baseline", "prototype")
FCT_METRICS = (
    "small_mean_us",
    "small_p50_us",
    "small_p95_us",
    "small_p99_us",
    "small_max_us",
)
METRICS = FCT_METRICS + (
    "small_mean_slowdown",
    "small_p50_slowdown",
    "small_p95_slowdown",
    "small_p99_slowdown",
    "small_max_slowdown",
    "small_trim_count",
    "small_retransmission_packets",
    "small_repeated_trim_count",
    "large_ho_trim_count",
    "large_retransmission_packets",
    "large_repeated_trim_count",
    "large_retransmissions_per_original_packet",
    "mean_large_flow_throughput_gbps",
    "aggregate_large_throughput_gbps",
)


def read_csv(path):
    with path.open("r", newline="") as stream:
        return list(csv.DictReader(stream))


def read_events(path):
    with path.open("r", errors="replace") as stream:
        for line in stream:
            fields = line.split()
            if len(fields) < 2 or not fields[1].isdigit():
                continue
            event = {"name": fields[0]}
            for field in fields[2:]:
                match = re.match(r"([^=]+)=(.+)", field)
                if match:
                    event[match.group(1)] = match.group(2)
            yield event


def trim_counts(run_dir, group_id, seed, flow_classes):
    totals = Counter()
    sequences = defaultdict(Counter)
    path = run_dir / "{}_seed{}_events.txt".format(group_id, seed)
    for event in read_events(path):
        if event["name"] != "HO_TRIM":
            continue
        qp = int(event.get("qp", -1))
        flow_class = flow_classes.get(qp)
        if flow_class not in ("small", "large"):
            continue
        totals[flow_class] += 1
        sequences[flow_class][(qp, event.get("seq", ""))] += 1
    repeated = Counter()
    for flow_class, counts in sequences.items():
        repeated[flow_class] = sum(count - 1 for count in counts.values())
    return totals, repeated


def average(values):
    return sum(values) / len(values) if values else None


def sample_sd(values):
    if len(values) < 2:
        return 0.0 if values else None
    avg = average(values)
    return math.sqrt(sum((value - avg) ** 2 for value in values) /
                     (len(values) - 1))


def write_csv(path, fields, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def load_variant(root, variant):
    run_dir = root / variant
    analysis_dir = run_dir / "analysis"
    run_rows = read_csv(analysis_dir / "per_run_summary.csv")
    flow_rows = read_csv(analysis_dir / "flow_details.csv")
    flows_by_run = defaultdict(list)
    for row in flow_rows:
        key = (row["group_id"], int(row["seed"]))
        row["qp"] = int(row["qp"])
        row["flow_size_bytes"] = int(row["flow_size_bytes"])
        row["ho_trim_count"] = int(row["ho_trim_count"])
        row["retransmission_packets"] = int(row["retransmission_packets"])
        flows_by_run[key].append(row)

    summaries = {
        (row["group_id"], int(row["seed"])): row for row in run_rows
    }
    per_run = {}
    for group_id in GROUPS:
        for seed in sorted(set(int(row["seed"]) for row in run_rows)):
            key = (group_id, seed)
            summary = summaries[key]
            flows = flows_by_run[key]
            flow_classes = {
                row["qp"]: row["flow_class"] for row in flows
            }
            trims, repeated = trim_counts(
                run_dir, group_id, seed, flow_classes
            )
            metrics = {
                metric: float(summary[metric]) for metric in FCT_METRICS
            }
            for metric in FCT_METRICS:
                baseline = float(summaries[("group0", seed)][metric])
                metrics[metric.replace("_us", "_slowdown")] = (
                    metrics[metric] / baseline if baseline else None
                )
            for flow_class in ("small", "large"):
                selected = [
                    row for row in flows
                    if row["flow_class"] == flow_class
                ]
                trim_metric = (
                    "small_trim_count" if flow_class == "small"
                    else "large_ho_trim_count"
                )
                metrics[trim_metric] = trims[flow_class]
                metrics["{}_retransmission_packets".format(flow_class)] = sum(
                    row["retransmission_packets"] for row in selected
                )
                metrics["{}_repeated_trim_count".format(flow_class)] = (
                    repeated[flow_class]
                )
            metrics["large_retransmissions_per_original_packet"] = float(
                summary["large_retransmissions_per_original_packet"]
            )
            metrics["mean_large_flow_throughput_gbps"] = float(
                summary["mean_large_flow_throughput_gbps"]
            )
            metrics["aggregate_large_throughput_gbps"] = float(
                summary["aggregate_large_throughput_gbps"]
            )
            per_run[key] = metrics
    return per_run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()

    root = args.root.resolve()
    output_dir = args.output_dir.resolve() if args.output_dir else root / "analysis"
    output_dir.mkdir(parents=True, exist_ok=True)
    variants = {
        variant: load_variant(root, variant) for variant in VARIANTS
    }
    seeds = sorted({
        seed for group_id, seed in variants["baseline"]
        if group_id == "group0"
    })

    paired_rows = []
    summary_rows = []
    for group_id in GROUPS:
        for metric in METRICS:
            values_by_variant = {}
            for variant in VARIANTS:
                values_by_variant[variant] = [
                    variants[variant][(group_id, seed)][metric]
                    for seed in seeds
                ]
            baseline_values = values_by_variant["baseline"]
            prototype_values = values_by_variant["prototype"]
            baseline_mean = average(baseline_values)
            prototype_mean = average(prototype_values)
            delta = prototype_mean - baseline_mean
            summary_rows.append({
                "group_id": group_id,
                "metric": metric,
                "baseline_mean": baseline_mean,
                "baseline_sd": sample_sd(baseline_values),
                "prototype_mean": prototype_mean,
                "prototype_sd": sample_sd(prototype_values),
                "delta_prototype_minus_baseline": delta,
                "delta_percent": (
                    100.0 * delta / baseline_mean
                    if baseline_mean else None
                ),
            })
            for index, seed in enumerate(seeds):
                baseline = baseline_values[index]
                prototype = prototype_values[index]
                paired_rows.append({
                    "group_id": group_id,
                    "seed": seed,
                    "metric": metric,
                    "baseline": baseline,
                    "prototype": prototype,
                    "delta_prototype_minus_baseline": prototype - baseline,
                    "delta_percent": (
                        100.0 * (prototype - baseline) / baseline
                        if baseline else None
                    ),
                })

    write_csv(
        output_dir / "comparison_summary.csv",
        [
            "group_id", "metric", "baseline_mean", "baseline_sd",
            "prototype_mean", "prototype_sd",
            "delta_prototype_minus_baseline", "delta_percent",
        ],
        summary_rows,
    )
    write_csv(
        output_dir / "paired_seed_comparison.csv",
        [
            "group_id", "seed", "metric", "baseline", "prototype",
            "delta_prototype_minus_baseline", "delta_percent",
        ],
        paired_rows,
    )

    report_path = output_dir / "comparison_report.txt"
    with report_path.open("w") as stream:
        stream.write("Retransmission/CC pacing prototype comparison\n")
        stream.write(
            "Seeds are paired by group. Means and sample SDs are across "
            "the three seeds.\n"
        )
        stream.write(
            "Prototype: large-flow retransmissions only; eligible after "
            "the cumulative retry threshold while current rate is below "
            "the QP maximum rate. The extra interval is applied after "
            "normal packet serialization.\n"
        )
        stream.write(
            "Repeated trims = HO_TRIM event count minus the number of "
            "unique (QP, sequence) pairs; this is a retry-event proxy, "
            "not a unique-packet-loss count.\n\n"
        )
        for group_id in GROUPS:
            stream.write("{}\n".format(group_id))
            for metric in (
                "small_mean_us", "small_p50_us", "small_p95_us",
                "small_p99_us", "small_max_us", "small_mean_slowdown",
                "small_p99_slowdown", "small_trim_count",
                "small_retransmission_packets",
                "small_repeated_trim_count", "large_ho_trim_count",
                "large_retransmission_packets",
                "large_repeated_trim_count",
                "mean_large_flow_throughput_gbps",
                "aggregate_large_throughput_gbps",
            ):
                row = next(
                    item for item in summary_rows
                    if item["group_id"] == group_id and item["metric"] == metric
                )
                stream.write(
                    "  {}: baseline={:.4f} +/- {:.4f}; "
                    "prototype={:.4f} +/- {:.4f}; delta={:.4f}\n".format(
                        metric, row["baseline_mean"], row["baseline_sd"],
                        row["prototype_mean"], row["prototype_sd"],
                        row["delta_prototype_minus_baseline"],
                    )
                )
            stream.write("\n")

    print("Wrote {}".format(output_dir / "comparison_summary.csv"))
    print("Wrote {}".format(output_dir / "paired_seed_comparison.csv"))
    print("Wrote {}".format(report_path))


if __name__ == "__main__":
    main()
