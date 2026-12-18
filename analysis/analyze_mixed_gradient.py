#!/usr/bin/env python3
"""Analyze repeated 16-small-flow congestion-gradient DCP experiments."""

import argparse
import csv
import math
import re
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


SMALL_FLOW_BYTES = 100_000
PAYLOAD_BYTES = 1000
TIME_BIN_NS = 10_000
GROUPS = (
    ("group0", "Group 0", "No-Large", 0),
    ("group1", "Group 1", "Light", 2),
    ("group2", "Group 2", "Medium", 4),
    ("group3", "Group 3", "Heavy", 8),
)
FCT_METRICS = ("mean", "p50", "p95", "p99", "max")


def percentile(values, fraction):
    """Linear-interpolated sample percentile."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = int(math.floor(position))
    high = int(math.ceil(position))
    if low == high:
        return ordered[low]
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def mean(values):
    return sum(values) / len(values) if values else None


def sample_sd(values):
    if len(values) < 2:
        return 0.0 if values else None
    average = mean(values)
    return math.sqrt(sum((value - average) ** 2 for value in values) /
                     (len(values) - 1))


def stats(values):
    return {
        "mean": mean(values),
        "sd": sample_sd(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
    }


def read_events(path):
    events = []
    with path.open("r", errors="replace") as stream:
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
    with path.open("r") as stream:
        for line in stream:
            fields = line.split()
            if not fields:
                continue
            src, dst = ip_to_node(fields[0]), ip_to_node(fields[1])
            size, start_ns, fct_ns, standalone_ns = map(int, fields[4:8])
            rows.append({
                "src": src,
                "dst": dst,
                "src_port": int(fields[2]),
                "dst_port": int(fields[3]),
                "flow_size": size,
                "flow_class": (
                    "small" if size <= SMALL_FLOW_BYTES else "large"
                ),
                "start_ns": start_ns,
                "fct_ns": fct_ns,
                "end_ns": start_ns + fct_ns,
                "standalone_fct_ns": standalone_ns,
                "throughput_gbps": size * 8 / fct_ns,
                "qp": flow_map.get((src, dst, size)),
            })
    return rows


def fct_stats(rows):
    values = [row["fct_ns"] / 1000.0 for row in rows]
    return {
        "count": len(values),
        "mean": mean(values),
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
        "max": max(values) if values else None,
    }


def write_csv(path, fields, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def event_counts(events, name, qp_field="qp"):
    counts = defaultdict(int)
    for event in events:
        if event["name"] == name:
            counts[int(event[qp_field])] += 1
    return counts


def retransmission_send_counts(events):
    counts = defaultdict(int)
    for event in events:
        if event["name"] == "PKT_SEND" and event.get("is_retx") == "1":
            counts[int(event["qp"])] += 1
    return counts


def queue_samples(events):
    samples = defaultdict(list)
    for event in events:
        if event["name"] == "SW_SMALL_DEQ":
            samples[int(event["qp"])].append(event)
    return samples


def queue_delay_summary(events):
    delays = [int(event["queue_delay_ns"]) / 1000.0 for event in events]
    return {
        "samples": len(delays),
        "mean_us": mean(delays),
        "p95_us": percentile(delays, 0.95),
        "p99_us": percentile(delays, 0.99),
        "max_us": max(delays) if delays else None,
    }


def queue_deltas(events, baseline_events, active_bins):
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
        if event["time_ns"] // TIME_BIN_NS not in active_bins:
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
            "delay_delta_ns": (
                int(event["queue_delay_ns"]) - baseline_delay
            ),
        })
    return rows


def build_retransmission_series(events, start_ns, end_bin):
    byte_bins = defaultdict(int)
    for event in events:
        if event["name"] != "RETX_SEND":
            continue
        bin_index = (event["time_ns"] - start_ns) // TIME_BIN_NS
        byte_bins[bin_index] += int(event["packet_bytes"])
    return [
        {
            "bin": index,
            "time_us": index * TIME_BIN_NS / 1000.0,
            "retransmitted_packet_bytes": byte_bins[index],
            "throughput_gbps": byte_bins[index] * 8 / TIME_BIN_NS,
        }
        for index in range(end_bin + 1)
    ]


def make_figure_1(group_summary, path):
    labels = [row["group"] for row in group_summary]
    x = list(range(len(labels)))
    width = 0.18
    figure, axes = plt.subplots(1, 2, figsize=(14, 5.5),
                                constrained_layout=True)
    colors = ("tab:blue", "tab:orange", "tab:red", "tab:purple")
    offsets = (-1.5, -0.5, 0.5, 1.5)
    for index, metric in enumerate(("mean", "p95", "p99", "max")):
        values = [row["small_{}_us_mean".format(metric)]
                  for row in group_summary]
        errors = [row["small_{}_us_sd".format(metric)]
                  for row in group_summary]
        axes[0].bar(
            [value + offsets[index] * width for value in x],
            values, width, yerr=errors, capsize=3,
            label=metric.upper(), color=colors[index],
        )
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(labels)
    axes[0].set_ylabel("Small-flow FCT (us)")
    axes[0].set_title("Small-flow FCT (mean +/- seed SD)")
    axes[0].legend()
    axes[0].grid(axis="y", alpha=0.25)

    throughput = [
        row["aggregate_large_throughput_gbps_mean"]
        for row in group_summary
    ]
    errors = [
        row["aggregate_large_throughput_gbps_sd"]
        for row in group_summary
    ]
    axes[1].bar(x, throughput, yerr=errors, capsize=4, color="tab:green")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(labels)
    axes[1].set_ylabel("Aggregate large-flow payload throughput (Gbps)")
    axes[1].set_title("Large-flow aggregate throughput (mean +/- seed SD)")
    axes[1].grid(axis="y", alpha=0.25)
    figure.suptitle("16 fixed 100-KB small flows; 4-MB large-flow concurrency ladder")
    figure.savefig(path, dpi=180)
    plt.close(figure)


def make_figure_2(series_by_group, queue_rows, path):
    figure, axes = plt.subplots(1, 2, figsize=(14, 5.8),
                                constrained_layout=True)
    colors = ("black", "tab:blue", "tab:orange", "tab:red")
    for index, (_, label, _, _) in enumerate(GROUPS):
        run_series = series_by_group[label]
        if not run_series:
            continue
        times = run_series[0]["times"]
        matrix = [
            [row["throughput_gbps"] for row in series["rows"]]
            for series in run_series
        ]
        averages = [
            mean([values[i] for values in matrix])
            for i in range(len(times))
        ]
        lows = [
            min(values[i] for values in matrix)
            for i in range(len(times))
        ]
        highs = [
            max(values[i] for values in matrix)
            for i in range(len(times))
        ]
        axes[0].plot(times, averages, color=colors[index], label=label)
        axes[0].fill_between(
            times, lows, highs, color=colors[index], alpha=0.12
        )
    axes[0].set_xlabel("Elapsed time from 2-s start (ms)")
    axes[0].set_ylabel("Actual retransmission packet-byte throughput (Gbps)")
    axes[0].set_title(
        "RETX_SEND packet_bytes / fixed 10-us window (mean; seed range)"
    )
    axes[0].legend()
    axes[0].grid(alpha=0.25)

    groups = [label for _, label, _, _ in GROUPS[1:]]
    distributions = []
    for label in groups:
        distributions.append([
            row["delay_delta_ns"] / 1000.0 for row in queue_rows
            if row["group"] == label
        ])
    if any(distributions):
        axes[1].boxplot(distributions, labels=groups, showfliers=False)
        for index, values in enumerate(distributions, 1):
            if not values:
                continue
            axes[1].scatter(
                [index, index, index],
                [
                    mean(values),
                    percentile(values, 0.95),
                    percentile(values, 0.99),
                ],
                marker="o", color="tab:red", zorder=3,
            )
    axes[1].axhline(0, color="black", linewidth=0.8)
    axes[1].set_ylabel("Small-flow queue dwell delta vs. paired baseline (us)")
    axes[1].set_title("Queue delay in 10-us bins with large-flow RETX enqueue")
    axes[1].grid(axis="y", alpha=0.25)
    axes[1].legend(
        [Line2D([0], [0], marker="o", color="tab:red", linestyle="")],
        ["Mean / P95 / P99"], loc="best",
    )
    figure.suptitle("Retransmission activity and matched small-flow queue impact")
    figure.savefig(path, dpi=180)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument(
        "--seeds", nargs="+", type=int, default=[4101, 4102, 4103]
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    run_data = {}
    run_rows = []
    flow_rows = []
    large_flow_rows = []
    for group_id, group_label, congestion, large_count in GROUPS:
        for seed in args.seeds:
            stem = args.input_dir / "{}_seed{}".format(group_id, seed)
            events = read_events(Path(str(stem) + "_events.txt"))
            flows = read_fct(Path(str(stem) + "_fct.txt"), events)
            run_data[(group_id, seed)] = {
                "events": events,
                "flows": flows,
                "group": group_label,
            }

    start_ns = min(
        row["start_ns"]
        for data in run_data.values() for row in data["flows"]
    )
    last_end_ns = max(
        row["end_ns"]
        for data in run_data.values() for row in data["flows"]
    )
    last_bin = max(0, (last_end_ns - start_ns) // TIME_BIN_NS)

    for group_id, group_label, congestion, large_count in GROUPS:
        for seed in args.seeds:
            data = run_data[(group_id, seed)]
            events, flows = data["events"], data["flows"]
            small = [row for row in flows if row["flow_class"] == "small"]
            large = [row for row in flows if row["flow_class"] == "large"]
            small_stats = fct_stats(small)
            retx_counts = event_counts(events, "RETX_SEND")
            small_retx_counts = retransmission_send_counts(events)
            trim_counts = event_counts(events, "HO_TRIM")
            queue_by_qp = queue_samples(events)

            for row in flows:
                qp = row["qp"]
                queue_stats_for_flow = queue_delay_summary(
                    queue_by_qp.get(qp, [])
                )
                if row["flow_class"] == "large":
                    retx_packets = retx_counts.get(qp, 0)
                    original_packets = int(math.ceil(
                        row["flow_size"] / float(PAYLOAD_BYTES)
                    ))
                    large_row = {
                        "group": group_label,
                        "group_id": group_id,
                        "seed": seed,
                        "src": row["src"],
                        "dst": row["dst"],
                        "qp": qp,
                        "flow_size_bytes": row["flow_size"],
                        "start_ns": row["start_ns"],
                        "fct_us": row["fct_ns"] / 1000.0,
                        "throughput_gbps": row["throughput_gbps"],
                        "retransmission_packets": retx_packets,
                        "retransmissions_per_original_packet": (
                            retx_packets / float(original_packets)
                        ),
                        "ho_trim_count": trim_counts.get(qp, 0),
                    }
                    large_flow_rows.append(large_row)
                    retransmissions = retx_packets
                else:
                    retransmissions = small_retx_counts.get(qp, 0)

                flow_rows.append({
                    "group": group_label,
                    "group_id": group_id,
                    "seed": seed,
                    "src": row["src"],
                    "dst": row["dst"],
                    "qp": qp,
                    "flow_class": row["flow_class"],
                    "flow_size_bytes": row["flow_size"],
                    "start_ns": row["start_ns"],
                    "end_ns": row["end_ns"],
                    "fct_us": row["fct_ns"] / 1000.0,
                    "throughput_gbps": row["throughput_gbps"],
                    "retransmission_packets": retransmissions,
                    "ho_trim_count": trim_counts.get(qp, 0),
                    "queue_samples": queue_stats_for_flow["samples"],
                    "queue_mean_us": queue_stats_for_flow["mean_us"],
                    "queue_p95_us": queue_stats_for_flow["p95_us"],
                    "queue_p99_us": queue_stats_for_flow["p99_us"],
                    "queue_max_us": queue_stats_for_flow["max_us"],
                })

            large_packet_count = sum(
                int(math.ceil(row["flow_size"] / float(PAYLOAD_BYTES)))
                for row in large
            )
            large_retx = sum(retx_counts.get(row["qp"], 0) for row in large)
            large_trims = sum(trim_counts.get(row["qp"], 0) for row in large)
            large_start = min(
                (row["start_ns"] for row in large), default=start_ns
            )
            large_end = max(
                (row["end_ns"] for row in large), default=large_start
            )
            aggregate_gbps = (
                sum(row["flow_size"] * 8 for row in large) /
                float(large_end - large_start)
                if large_end > large_start else 0.0
            )
            run_rows.append({
                "group": group_label,
                "group_id": group_id,
                "seed": seed,
                "small_count": len(small),
                "small_mean_us": small_stats["mean"],
                "small_p50_us": small_stats["p50"],
                "small_p95_us": small_stats["p95"],
                "small_p99_us": small_stats["p99"],
                "small_max_us": small_stats["max"],
                "large_count": len(large),
                "mean_large_flow_throughput_gbps": (
                    mean([row["throughput_gbps"] for row in large])
                    if large else 0.0
                ),
                "aggregate_large_throughput_gbps": aggregate_gbps,
                "large_retransmission_packets": large_retx,
                "large_retransmissions_per_original_packet": (
                    large_retx / float(large_packet_count)
                    if large_packet_count else 0.0
                ),
                "large_ho_trim_count": large_trims,
            })

    baseline_by_seed = {
        row["seed"]: row for row in run_rows if row["group_id"] == "group0"
    }
    for row in run_rows:
        baseline = baseline_by_seed[row["seed"]]
        row["small_mean_slowdown"] = (
            row["small_mean_us"] / baseline["small_mean_us"]
        )
        row["small_p99_slowdown"] = (
            row["small_p99_us"] / baseline["small_p99_us"]
        )

    queue_rows = []
    queue_run_summary = []
    for group_id, group_label, _, _ in GROUPS:
        for seed in args.seeds:
            events = run_data[(group_id, seed)]["events"]
            baseline_events = run_data[("group0", seed)]["events"]
            active_bins = {
                event["time_ns"] // TIME_BIN_NS
                for event in events if event["name"] == "SW_RETX_ENQ"
            }
            deltas = (
                queue_deltas(events, baseline_events, active_bins)
                if group_id != "group0" else []
            )
            for row in deltas:
                row.update({"group": group_label, "group_id": group_id,
                            "seed": seed})
            queue_rows.extend(deltas)
            values = [row["delay_delta_ns"] / 1000.0 for row in deltas]
            queue_run_summary.append({
                "group": group_label,
                "group_id": group_id,
                "seed": seed,
                "matched_samples": len(values),
                "mean_delta_us": mean(values),
                "p50_delta_us": percentile(values, 0.50),
                "p95_delta_us": percentile(values, 0.95),
                "p99_delta_us": percentile(values, 0.99),
                "max_delta_us": max(values) if values else None,
            })

    tail_rows = []
    for group_id, group_label, _, _ in GROUPS:
        for seed in args.seeds:
            data = run_data[(group_id, seed)]
            small = [
                row for row in data["flows"]
                if row["flow_class"] == "small"
            ]
            events = data["events"]
            small_retx = retransmission_send_counts(events)
            trims = event_counts(events, "HO_TRIM")
            queues = queue_samples(events)
            for tail_name, selected in (
                ("fastest", min(small, key=lambda row: row["fct_ns"])),
                ("slowest", max(small, key=lambda row: row["fct_ns"])),
            ):
                qp = selected["qp"]
                qstats = queue_delay_summary(queues.get(qp, []))
                tail_rows.append({
                    "group": group_label,
                    "group_id": group_id,
                    "seed": seed,
                    "tail": tail_name,
                    "src": selected["src"],
                    "dst": selected["dst"],
                    "qp": qp,
                    "flow_size_bytes": selected["flow_size"],
                    "start_ns": selected["start_ns"],
                    "end_ns": selected["end_ns"],
                    "fct_us": selected["fct_ns"] / 1000.0,
                    "trim_count": trims.get(qp, 0),
                    "retransmission_packets": small_retx.get(qp, 0),
                    "queue_samples": qstats["samples"],
                    "queue_mean_us": qstats["mean_us"],
                    "queue_p95_us": qstats["p95_us"],
                    "queue_p99_us": qstats["p99_us"],
                    "queue_max_us": qstats["max_us"],
                })

    group_summary = []
    for group_id, group_label, congestion, large_count in GROUPS:
        runs = [row for row in run_rows if row["group_id"] == group_id]
        summary = {
            "group": group_label,
            "group_id": group_id,
            "congestion": congestion,
            "large_flow_count": large_count,
            "large_flow_size_bytes": 4_000_000 if large_count else 0,
            "runs": len(runs),
            "small_count": runs[0]["small_count"],
        }
        metric_sources = {
            "small_{}_us".format(metric): "small_{}_us".format(metric)
            for metric in FCT_METRICS
        }
        metric_sources.update({
            "small_mean_slowdown": "small_mean_slowdown",
            "small_p99_slowdown": "small_p99_slowdown",
            "mean_large_flow_throughput_gbps":
                "mean_large_flow_throughput_gbps",
            "aggregate_large_throughput_gbps":
                "aggregate_large_throughput_gbps",
            "large_retransmission_packets": "large_retransmission_packets",
            "large_retransmissions_per_original_packet":
                "large_retransmissions_per_original_packet",
            "large_ho_trim_count": "large_ho_trim_count",
        })
        for output_name, source_name in metric_sources.items():
            result = stats([row[source_name] for row in runs])
            for statistic, value in result.items():
                summary["{}_{}".format(output_name, statistic)] = value
        group_summary.append(summary)

    queue_summary = []
    for _, group_label, _, _ in GROUPS:
        group_runs = [
            row for row in queue_run_summary if row["group"] == group_label
        ]
        summary = {
            "group": group_label,
            "runs": len(group_runs),
            "matched_samples_total": sum(
                row["matched_samples"] for row in group_runs
            ),
        }
        for metric in ("mean", "p50", "p95", "p99", "max"):
            values = [
                row["{}_delta_us".format(metric)]
                for row in group_runs
                if row["{}_delta_us".format(metric)] is not None
            ]
            for statistic, value in stats(values).items():
                summary["{}_delta_us_{}".format(metric, statistic)] = value
        pooled_values = [
            row["delay_delta_ns"] / 1000.0
            for row in queue_rows if row["group"] == group_label
        ]
        summary.update({
            "pooled_mean_delta_us": mean(pooled_values),
            "pooled_p50_delta_us": percentile(pooled_values, 0.50),
            "pooled_p95_delta_us": percentile(pooled_values, 0.95),
            "pooled_p99_delta_us": percentile(pooled_values, 0.99),
            "pooled_max_delta_us": (
                max(pooled_values) if pooled_values else None
            ),
        })
        queue_summary.append(summary)

    end_bin = max(0, (last_end_ns - start_ns) // TIME_BIN_NS)
    series_by_group = defaultdict(list)
    series_rows = []
    for _, group_label, _, _ in GROUPS:
        for seed in args.seeds:
            events = run_data[(
                next(group_id for group_id, label, _, _ in GROUPS
                     if label == group_label), seed
            )]["events"]
            rows = build_retransmission_series(events, start_ns, end_bin)
            series_by_group[group_label].append({
                "times": [row["time_us"] / 1000.0 for row in rows],
                "rows": rows,
            })
            for row in rows:
                series_rows.append({
                    "group": group_label,
                    "seed": seed,
                    "elapsed_us": row["time_us"],
                    "window_ns": TIME_BIN_NS,
                    "retransmitted_packet_bytes":
                        row["retransmitted_packet_bytes"],
                    "actual_retransmission_throughput_gbps":
                        row["throughput_gbps"],
                })

    output_dir = args.output_dir
    write_csv(output_dir / "flow_details.csv", [
        "group", "group_id", "seed", "src", "dst", "qp", "flow_class",
        "flow_size_bytes", "start_ns", "end_ns", "fct_us",
        "throughput_gbps", "retransmission_packets", "ho_trim_count",
        "queue_samples", "queue_mean_us", "queue_p95_us", "queue_p99_us",
        "queue_max_us",
    ], flow_rows)
    write_csv(output_dir / "large_flow_details.csv", [
        "group", "group_id", "seed", "src", "dst", "qp",
        "flow_size_bytes", "start_ns", "fct_us", "throughput_gbps",
        "retransmission_packets", "retransmissions_per_original_packet",
        "ho_trim_count",
    ], large_flow_rows)
    write_csv(output_dir / "per_run_summary.csv", [
        "group", "group_id", "seed", "small_count", "small_mean_us",
        "small_p50_us", "small_p95_us", "small_p99_us", "small_max_us",
        "small_mean_slowdown", "small_p99_slowdown", "large_count",
        "mean_large_flow_throughput_gbps",
        "aggregate_large_throughput_gbps",
        "large_retransmission_packets",
        "large_retransmissions_per_original_packet",
        "large_ho_trim_count",
    ], run_rows)
    write_csv(output_dir / "group_summary.csv", list(group_summary[0]), group_summary)
    write_csv(output_dir / "tail_attribution.csv", [
        "group", "group_id", "seed", "tail", "src", "dst", "qp",
        "flow_size_bytes", "start_ns", "end_ns", "fct_us", "trim_count",
        "retransmission_packets", "queue_samples", "queue_mean_us",
        "queue_p95_us", "queue_p99_us", "queue_max_us",
    ], tail_rows)
    write_csv(output_dir / "queue_attribution.csv", [
        "group", "group_id", "seed", "time_ns", "node", "out_if", "qp",
        "seq", "mixed_queue_delay_ns", "baseline_queue_delay_ns",
        "delay_delta_ns",
    ], queue_rows)
    write_csv(output_dir / "queue_per_run_summary.csv", [
        "group", "group_id", "seed", "matched_samples", "mean_delta_us",
        "p50_delta_us", "p95_delta_us", "p99_delta_us", "max_delta_us",
    ], queue_run_summary)
    write_csv(output_dir / "queue_summary.csv", list(queue_summary[0]),
              queue_summary)
    write_csv(output_dir / "retransmission_timeseries.csv", [
        "group", "seed", "elapsed_us", "window_ns",
        "retransmitted_packet_bytes",
        "actual_retransmission_throughput_gbps",
    ], series_rows)

    make_figure_1(group_summary, output_dir / "figure1_fct_throughput.png")
    make_figure_2(
        series_by_group, queue_rows,
        output_dir / "figure2_retransmission_queue.png",
    )

    report_path = output_dir / "experiment_summary.txt"
    with report_path.open("w") as stream:
        stream.write("16-small-flow congestion ladder\n")
        stream.write("All groups: 16 fixed 100-KB small flows, start=2s.\n")
        stream.write("Large flows: 4 MB each, start=2s; counts G0/G1/G2/G3 = "
                     "0/2/4/8.\n")
        stream.write("Seeds paired across groups: {}.\n".format(
            ", ".join(str(seed) for seed in args.seeds)
        ))
        stream.write("Percentiles use linear interpolation within each run. "
                     "Across-seed SD is sample SD (n-1).\n")
        stream.write("Large aggregate throughput = total large payload bits "
                     "divided by elapsed time from common start to last "
                     "large-flow completion.\n")
        stream.write("Retransmission rate = RETX_SEND packet count divided "
                     "by ceil(flow bytes / 1000) original data packets.\n")
        stream.write("Figure 2 left: RETX_SEND packet_bytes summed "
                     "per fixed 10-us window; Gbps = bits / window duration. "
                     "Figure 2 right: matched SW_SMALL_DEQ queue-delay "
                     "difference during 10-us bins containing SW_RETX_ENQ.\n\n")
        stream.write(
            "Group-level mean +/- sample SD across seeds; min/max ranges "
            "are in group_summary.csv:\n"
        )
        for row in group_summary:
            stream.write(
                "{} ({} large): small mean={:.3f}+/-{:.3f} us, "
                "P50={:.3f}+/-{:.3f}, P95={:.3f}+/-{:.3f}, "
                "P99={:.3f}+/-{:.3f}, Max={:.3f}+/-{:.3f}; "
                "mean slowdown={:.3f}x, P99 slowdown={:.3f}x; "
                "large mean per-flow throughput={:.3f}+/-{:.3f} Gbps, "
                "aggregate throughput={:.3f}+/-{:.3f} Gbps; "
                "retransmissions={:.1f}+/-{:.1f}, retx/original={:.4f}, "
                "HO trims={:.1f}+/-{:.1f}\n".format(
                    row["group"], row["large_flow_count"],
                    row["small_mean_us_mean"], row["small_mean_us_sd"],
                    row["small_p50_us_mean"], row["small_p50_us_sd"],
                    row["small_p95_us_mean"], row["small_p95_us_sd"],
                    row["small_p99_us_mean"], row["small_p99_us_sd"],
                    row["small_max_us_mean"], row["small_max_us_sd"],
                    row["small_mean_slowdown_mean"],
                    row["small_p99_slowdown_mean"],
                    row["mean_large_flow_throughput_gbps_mean"],
                    row["mean_large_flow_throughput_gbps_sd"],
                    row["aggregate_large_throughput_gbps_mean"],
                    row["aggregate_large_throughput_gbps_sd"],
                    row["large_retransmission_packets_mean"],
                    row["large_retransmission_packets_sd"],
                    row["large_retransmissions_per_original_packet_mean"],
                    row["large_ho_trim_count_mean"],
                    row["large_ho_trim_count_sd"],
                )
            )
        stream.write(
            "\nQueue-delay delta across seeds (each run summarized first; "
            "mean/P95/P99 shown as mean +/- sample SD [min, max]):\n"
        )
        for row in queue_summary:
            stream.write(
                "{}: n={}, mean={:.3f}+/-{:.3f} "
                "[{:.3f},{:.3f}] us; P95={:.3f}+/-{:.3f} "
                "[{:.3f},{:.3f}]; P99={:.3f}+/-{:.3f} "
                "[{:.3f},{:.3f}]\n".format(
                    row["group"], row["matched_samples_total"],
                    row["mean_delta_us_mean"] or 0,
                    row["mean_delta_us_sd"] or 0,
                    row["mean_delta_us_min"] or 0,
                    row["mean_delta_us_max"] or 0,
                    row["p95_delta_us_mean"] or 0,
                    row["p95_delta_us_sd"] or 0,
                    row["p95_delta_us_min"] or 0,
                    row["p95_delta_us_max"] or 0,
                    row["p99_delta_us_mean"] or 0,
                    row["p99_delta_us_sd"] or 0,
                    row["p99_delta_us_min"] or 0,
                    row["p99_delta_us_max"] or 0,
                )
            )
            stream.write(
                "  pooled samples: mean={:.3f}, P95={:.3f}, P99={:.3f} us\n"
                .format(
                    row["pooled_mean_delta_us"] or 0,
                    row["pooled_p95_delta_us"] or 0,
                    row["pooled_p99_delta_us"] or 0,
                )
            )
        stream.write("\nPer-seed run details are in per_run_summary.csv; "
                     "fastest/slowest small-flow comparisons are in "
                     "tail_attribution.csv.\n")

    print("Wrote analysis to {}".format(output_dir))
    print("Summary: {}".format(report_path))
    print("Figures: {}, {}".format(
        output_dir / "figure1_fct_throughput.png",
        output_dir / "figure2_retransmission_queue.png",
    ))


if __name__ == "__main__":
    main()
