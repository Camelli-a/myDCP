#!/usr/bin/env python3
"""Aggregate repeated mixed-flow DCP experiments."""

import argparse
import csv
import math
import re
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


SMALL_FLOW_BYTES = 100_000
TIME_BIN_NS = 10_000
GROUPS = (
    ("Group 0", "No-Large", 0, 0),
    ("Group 1", "Light Large", 2, 1_000_000),
    ("Group 2", "Medium Large", 2, 4_000_000),
    ("Group 3", "Heavy Large", 4, 8_000_000),
)


def percentile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    return values[max(0, math.ceil(fraction * len(values)) - 1)]


def mean(values):
    return sum(values) / len(values) if values else None


def read_events(path):
    events = []
    with open(path, errors="replace") as stream:
        for line in stream:
            fields = line.split()
            if len(fields) < 2 or not fields[1].isdigit():
                continue
            event = {"name": fields[0], "time_ns": int(fields[1])}
            for field in fields[2:]:
                match = re.match(r"([^=]+)=(.+)", field)
                if match:
                    event[match.group(1)] = match.group(2)
            events.append(event)
    return events


def ip_to_node(ip_hex):
    return (int(ip_hex, 16) >> 8) & 0xffff


def read_fct(path, events):
    flow_map = {}
    for event in events:
        if event["name"] == "FLOW_START":
            flow_map[(int(event["src"]), int(event["dst"]),
                      int(event["flow_size"]))] = int(event["qp"])

    rows = []
    with open(path, newline="") as stream:
        for line in stream:
            fields = line.split()
            if not fields:
                continue
            src, dst = ip_to_node(fields[0]), ip_to_node(fields[1])
            size, start_ns, fct_ns, standalone_ns = map(
                int, fields[4:8]
            )
            rows.append({
                "src": src,
                "dst": dst,
                "src_port": int(fields[2]),
                "dst_port": int(fields[3]),
                "flow_size": size,
                "flow_class": "small" if size <= SMALL_FLOW_BYTES else "large",
                "start_ns": start_ns,
                "fct_ns": fct_ns,
                "standalone_fct_ns": standalone_ns,
                "throughput_gbps": size * 8 / fct_ns,
                "qp": flow_map.get((src, dst, size)),
            })
    return rows


def fct_stats(rows):
    values = [row["fct_ns"] for row in rows]
    return {
        "count": len(values),
        "mean_us": mean(values) / 1000 if values else None,
        "p50_us": percentile(values, 0.50) / 1000 if values else None,
        "p90_us": percentile(values, 0.90) / 1000 if values else None,
        "p99_us": percentile(values, 0.99) / 1000 if values else None,
        "max_us": max(values) / 1000 if values else None,
    }


def write_csv(path, fieldnames, rows):
    with open(path, "w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def get_retransmission_counts(events):
    counts = defaultdict(int)
    for event in events:
        if event["name"] == "RETX_SEND":
            counts[int(event["qp"])] += 1
    return counts


def get_trim_counts(events):
    counts = defaultdict(int)
    for event in events:
        if event["name"] == "HO_TRIM":
            counts[int(event["qp"])] += 1
    return counts


def queue_deltas(events, baseline_events):
    burst_bins = {
        int(event["time_ns"]) // TIME_BIN_NS
        for event in events if event["name"] == "SW_RETX_ENQ"
    }
    baseline = defaultdict(list)
    for event in baseline_events:
        if event["name"] != "SW_SMALL_DEQ":
            continue
        key = (
            int(event["node"]), int(event["out_if"]),
            int(event["qp"]), int(event["seq"]),
        )
        baseline[key].append(int(event["queue_delay_ns"]))

    rows = []
    for event in events:
        if event["name"] != "SW_SMALL_DEQ":
            continue
        if event["time_ns"] // TIME_BIN_NS not in burst_bins:
            continue
        key = (
            int(event["node"]), int(event["out_if"]),
            int(event["qp"]), int(event["seq"]),
        )
        if key not in baseline:
            continue
        baseline_delay = mean(baseline[key])
        rows.append({
            "time_ns": event["time_ns"],
            "node": key[0],
            "out_if": key[1],
            "qp": key[2],
            "seq": key[3],
            "mixed_queue_delay_ns": int(event["queue_delay_ns"]),
            "baseline_queue_delay_ns": baseline_delay,
            "delay_delta_ns": int(event["queue_delay_ns"]) - baseline_delay,
        })
    return rows


def queue_stats(values):
    return {
        "count": len(values),
        "mean_us": mean(values) / 1000 if values else None,
        "p95_us": percentile(values, 0.95) / 1000 if values else None,
        "p99_us": percentile(values, 0.99) / 1000 if values else None,
    }


def nice(value):
    return "n/a" if value is None else "{:.3f}".format(value)


def make_figure_1(group_summary, output_path):
    labels = [row["group"] for row in group_summary]
    mean_fct = [row["small_mean_us"] for row in group_summary]
    p99_fct = [row["small_p99_us"] for row in group_summary]
    max_fct = [row["small_max_us"] for row in group_summary]
    aggregate_throughput = [
        row["aggregate_large_throughput_gbps"] or 0
        for row in group_summary
    ]

    figure, axes = plt.subplots(1, 2, figsize=(13, 5), constrained_layout=True)
    x = list(range(len(labels)))
    width = 0.22
    axes[0].bar([value - width for value in x], mean_fct, width,
                label="Mean", color="tab:blue")
    axes[0].bar(x, p99_fct, width, label="P99", color="tab:orange")
    axes[0].bar([value + width for value in x], max_fct, width,
                label="Max", color="tab:red")
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(labels)
    axes[0].set_ylabel("Small-flow FCT (us)")
    axes[0].set_title("Small-flow FCT statistics")
    axes[0].legend()
    axes[0].grid(axis="y", alpha=0.25)

    axes[1].bar(x, aggregate_throughput, color="tab:green")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(labels)
    axes[1].set_ylabel("Aggregate large-flow throughput (Gbps)")
    axes[1].set_title("Large-flow throughput")
    axes[1].grid(axis="y", alpha=0.25)
    figure.suptitle("Mixed-flow experiment: FCT and large-flow throughput")
    figure.savefig(output_path, dpi=180)
    plt.close(figure)


def make_figure_2(retransmission_rows, queue_rows, output_path):
    figure, axes = plt.subplots(1, 2, figsize=(13, 5.5),
                                constrained_layout=True)
    colors = ["tab:blue", "tab:orange", "tab:green", "tab:red"]
    for index, (group_name, _, _, _) in enumerate(GROUPS):
        points = [
            row for row in retransmission_rows
            if row["group"] == group_name
        ]
        if points:
            axes[0].scatter(
                [row["queue_kib"] for row in points],
                [row["rate_gbps"] for row in points],
                s=14, alpha=0.25, color=colors[index],
                label=group_name,
            )
    axes[0].set_xlabel("Switch queue before large-flow retransmission (KiB)")
    axes[0].set_ylabel("Large-flow retransmission rate (Gbps)")
    axes[0].set_title("Retransmission rate vs. ingress queue")
    axes[0].legend()
    axes[0].grid(alpha=0.25)

    distributions = []
    labels = []
    for group_name, _, _, _ in GROUPS[1:]:
        values = [
            row["delay_delta_ns"] / 1000
            for row in queue_rows if row["group"] == group_name
        ]
        if values:
            distributions.append(values)
            labels.append(group_name)
    if distributions:
        axes[1].boxplot(distributions, labels=labels, showfliers=False)
        for index, values in enumerate(distributions, 1):
            axes[1].scatter(
                [index, index, index],
                [
                    mean(values),
                    percentile(values, 0.95),
                    percentile(values, 0.99),
                ],
                marker="o", color="tab:red", zorder=3,
            )
        axes[1].legend(
            [Line2D([0], [0], marker="o", color="tab:red", linestyle="")],
            ["Mean / P95 / P99"],
            loc="best",
        )
    axes[1].axhline(0, color="black", linewidth=0.8)
    axes[1].set_ylabel("Matched small-flow queue delay delta (us)")
    axes[1].set_title("Queue delay delta distribution (mean/P95/P99)")
    axes[1].grid(axis="y", alpha=0.25)
    figure.suptitle("Large-flow retransmissions and small-flow queue impact")
    figure.savefig(output_path, dpi=180)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    all_flow_rows = []
    run_rows = []
    large_flow_rows = []
    retransmission_rows = []
    queue_rows = []
    group_events = defaultdict(dict)

    for group_name, group_label, large_count, large_size in GROUPS:
        group_token = group_name.lower().replace(" ", "")
        for run in range(1, args.runs + 1):
            stem = args.input_dir / "{}_run{}".format(group_token, run)
            events = read_events(Path(str(stem) + "_events.txt"))
            rows = read_fct(Path(str(stem) + "_fct.txt"), events)
            group_events[group_name][run] = events

            for row in rows:
                row.update({
                    "group": group_name,
                    "group_label": group_label,
                    "run": run,
                })
            all_flow_rows.extend(rows)

            small_rows = [row for row in rows if row["flow_class"] == "small"]
            large_rows = [row for row in rows if row["flow_class"] == "large"]
            small_stats = fct_stats(small_rows)
            retx_counts = get_retransmission_counts(events)
            trim_counts = get_trim_counts(events)
            large_throughputs = [
                row["throughput_gbps"] for row in large_rows
            ]
            for row in large_rows:
                retx_packets = retx_counts.get(row["qp"], 0)
                original_packets = int(math.ceil(
                    row["flow_size"] / 1000.0
                ))
                large_flow_rows.append({
                    "group": group_name,
                    "group_label": group_label,
                    "run": run,
                    "src": row["src"],
                    "dst": row["dst"],
                    "qp": row["qp"],
                    "flow_size": row["flow_size"],
                    "fct_us": row["fct_ns"] / 1000,
                    "throughput_gbps": row["throughput_gbps"],
                    "retransmission_packets": retx_packets,
                    "retransmission_rate": (
                        retx_packets / original_packets
                        if original_packets else None
                    ),
                    "ho_trim_count": trim_counts.get(row["qp"], 0),
                })
            run_rows.append({
                "group": group_name,
                "group_label": group_label,
                "run": run,
                "small_count": len(small_rows),
                "small_mean_us": small_stats["mean_us"],
                "small_p50_us": small_stats["p50_us"],
                "small_p90_us": small_stats["p90_us"],
                "small_p99_us": small_stats["p99_us"],
                "small_max_us": small_stats["max_us"],
                "large_count": len(large_rows),
                "mean_large_throughput_gbps": mean(large_throughputs),
                "aggregate_large_throughput_gbps": sum(large_throughputs),
                "large_retransmission_packets": sum(
                    retx_counts.get(row["qp"], 0) for row in large_rows
                ),
                "large_retransmission_rate": (
                    sum(retx_counts.get(row["qp"], 0) for row in large_rows)
                    / sum(
                        int(math.ceil(row["flow_size"] / 1000.0))
                        for row in large_rows
                    )
                    if large_rows else None
                ),
                "ho_trim_count": sum(
                    trim_counts.get(row["qp"], 0)
                    for row in large_rows
                ),
            })

            for event in events:
                if event["name"] == "SW_RETX_ENQ":
                    retransmission_rows.append({
                        "group": group_name,
                        "run": run,
                        "time_ns": event["time_ns"],
                        "qp": int(event["qp"]),
                        "flow_size": int(event["flow_size"]),
                        "rate_gbps": int(event["rate_bps"]) / 1e9,
                        "queue_kib": int(event["queue_total_bytes"]) / 1024,
                    })

    for group_name, _, _, _ in GROUPS[1:]:
        for run in range(1, args.runs + 1):
            deltas = queue_deltas(
                group_events[group_name][run],
                group_events["Group 0"][run],
            )
            for row in deltas:
                row.update({"group": group_name, "run": run})
            queue_rows.extend(deltas)

    flow_fields = [
        "group", "group_label", "run", "src", "dst", "src_port",
        "dst_port", "flow_size", "flow_class", "start_ns", "fct_ns",
        "standalone_fct_ns", "throughput_gbps", "qp",
    ]
    run_fields = [
        "group", "group_label", "run", "small_count", "small_mean_us",
        "small_p50_us", "small_p90_us", "small_p99_us", "small_max_us",
        "large_count", "mean_large_throughput_gbps",
        "aggregate_large_throughput_gbps", "large_retransmission_packets",
        "large_retransmission_rate", "ho_trim_count",
    ]
    large_fields = [
        "group", "group_label", "run", "src", "dst", "qp", "flow_size",
        "fct_us", "throughput_gbps", "retransmission_packets",
        "retransmission_rate", "ho_trim_count",
    ]
    queue_fields = [
        "group", "run", "time_ns", "node", "out_if", "qp", "seq",
        "mixed_queue_delay_ns", "baseline_queue_delay_ns", "delay_delta_ns",
    ]
    write_csv(args.output_dir / "flow_details.csv", flow_fields,
              all_flow_rows)
    write_csv(args.output_dir / "run_details.csv", run_fields, run_rows)
    write_csv(args.output_dir / "large_flow_details.csv", large_fields,
              large_flow_rows)
    write_csv(args.output_dir / "queue_attribution.csv", queue_fields,
              queue_rows)
    retransmission_fields = [
        "group", "run", "time_ns", "qp", "flow_size", "rate_gbps",
        "queue_kib",
    ]
    write_csv(
        args.output_dir / "retransmission_queue.csv",
        retransmission_fields, retransmission_rows,
    )

    baseline_fct = fct_stats([
        row for row in all_flow_rows
        if row["group"] == "Group 0" and row["flow_class"] == "small"
    ])
    group_summary = []
    queue_summary = []
    for group_name, group_label, large_count, large_size in GROUPS:
        group_runs = [
            row for row in run_rows if row["group"] == group_name
        ]
        small_stats = {
            key: mean([row["small_{}_us".format(key)] for row in group_runs])
            for key in ("mean", "p50", "p90", "p99", "max")
        }
        queue_values = [
            row["delay_delta_ns"] for row in queue_rows
            if row["group"] == group_name
        ]
        queue_stat = queue_stats(queue_values)
        group_summary.append({
            "group": group_name,
            "group_label": group_label,
            "large_flow_count": large_count,
            "large_flow_size": large_size,
            "runs": len(group_runs),
            "small_count": group_runs[0]["small_count"],
            "small_mean_us": small_stats["mean"],
            "small_p50_us": small_stats["p50"],
            "small_p90_us": small_stats["p90"],
            "small_p99_us": small_stats["p99"],
            "small_max_us": small_stats["max"],
            "small_mean_slowdown": (
                small_stats["mean"] / baseline_fct["mean_us"]
                if baseline_fct["mean_us"] else None
            ),
            "small_p99_slowdown": (
                small_stats["p99"] / baseline_fct["p99_us"]
                if baseline_fct["p99_us"] else None
            ),
            "mean_large_throughput_gbps": (
                mean([
                    row["mean_large_throughput_gbps"] for row in group_runs
                    if row["mean_large_throughput_gbps"] is not None
                ]) if large_count else 0.0
            ),
            "aggregate_large_throughput_gbps": mean([
                row["aggregate_large_throughput_gbps"] for row in group_runs
                if row["aggregate_large_throughput_gbps"] is not None
            ]),
            "large_retransmission_packets": sum(
                row["large_retransmission_packets"] for row in group_runs
            ) / args.runs,
            "large_retransmission_rate": (
                mean([
                    row["large_retransmission_rate"] for row in group_runs
                    if row["large_retransmission_rate"] is not None
                ]) if large_count else 0.0
            ),
            "ho_trim_count": sum(
                row["ho_trim_count"] for row in group_runs
            ) / args.runs,
        })
        queue_summary.append({
            "group": group_name,
            "group_label": group_label,
            "matched_samples": queue_stat["count"],
            "mean_delta_us": queue_stat["mean_us"],
            "p95_delta_us": queue_stat["p95_us"],
            "p99_delta_us": queue_stat["p99_us"],
        })

    summary_fields = [
        "group", "group_label", "large_flow_count", "large_flow_size",
        "runs", "small_count", "small_mean_us", "small_p50_us",
        "small_p90_us", "small_p99_us", "small_max_us",
        "small_mean_slowdown", "small_p99_slowdown",
        "mean_large_throughput_gbps", "aggregate_large_throughput_gbps",
        "large_retransmission_packets", "large_retransmission_rate",
        "ho_trim_count",
    ]
    queue_fields = [
        "group", "group_label", "matched_samples", "mean_delta_us",
        "p95_delta_us", "p99_delta_us",
    ]
    write_csv(args.output_dir / "group_summary.csv", summary_fields,
              group_summary)
    write_csv(args.output_dir / "queue_summary.csv", queue_fields,
              queue_summary)

    figure1 = args.output_dir / "figure1_fct_throughput.png"
    figure2 = args.output_dir / "figure2_retx_queue.png"
    make_figure_1(group_summary, figure1)
    make_figure_2(retransmission_rows, queue_rows, figure2)

    summary_path = args.output_dir / "experiment_summary.txt"
    with open(summary_path, "w") as stream:
        stream.write("Mixed-flow experiment ({} runs per group)\n".format(
            args.runs
        ))
        stream.write("Group 0: 8x100KB; Group 1: 8x100KB+2x1MB; ")
        stream.write("Group 2: 8x100KB+2x4MB; ")
        stream.write("Group 3: 8x100KB+4x8MB\n")
        stream.write("All flows start at 2s. RNG/RPS seed is identical ")
        stream.write("across groups within each repeat.\n\n")
        stream.write("Small-flow FCT and large-flow throughput ")
        stream.write("(mean of per-run statistics):\n")
        for row in group_summary:
            stream.write(
                "{} {}: small n={} mean={:.3f}us p50={:.3f}us "
                "p90={:.3f}us p99={:.3f}us max={:.3f}us "
                "mean_slowdown={:.3f}x p99_slowdown={:.3f}x; "
                "large mean_throughput={:.3f}Gbps aggregate={:.3f}Gbps "
                "retx_packets={:.1f} retx_rate={:.4f} HO_trims={:.1f}\n".format(
                    row["group"], row["group_label"], row["small_count"],
                    row["small_mean_us"], row["small_p50_us"],
                    row["small_p90_us"], row["small_p99_us"],
                    row["small_max_us"], row["small_mean_slowdown"],
                    row["small_p99_slowdown"],
                    row["mean_large_throughput_gbps"] or 0,
                    row["aggregate_large_throughput_gbps"] or 0,
                    row["large_retransmission_packets"],
                    row["large_retransmission_rate"] or 0,
                    row["ho_trim_count"],
                )
            )
        stream.write("\nMatched small-flow queue-delay delta:\n")
        for row in queue_summary:
            mean_delta = (
                "n/a" if row["mean_delta_us"] is None
                else "{:.3f}".format(row["mean_delta_us"])
            )
            p95_delta = (
                "n/a" if row["p95_delta_us"] is None
                else "{:.3f}".format(row["p95_delta_us"])
            )
            p99_delta = (
                "n/a" if row["p99_delta_us"] is None
                else "{:.3f}".format(row["p99_delta_us"])
            )
            stream.write(
                "{} {}: n={} mean={} p95={} p99={} (us)\n".format(
                    row["group"], row["group_label"], row["matched_samples"],
                    mean_delta, p95_delta, p99_delta,
                )
            )

    print(summary_path.read_text())
    print("Figures: {} {}".format(figure1, figure2))


if __name__ == "__main__":
    main()
