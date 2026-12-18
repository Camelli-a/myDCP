#!/usr/bin/env python3
"""Compare baseline, v1, and v2 pacing parameter sweeps."""

import argparse
from pathlib import Path

from compare_mixed_gradient_pacing import (
    GROUPS,
    METRICS,
    average,
    load_variant,
    sample_sd,
    write_csv,
)


DEFAULT_V2_VARIANTS = (
    "prototype_v2_w10000ns_n8_p250ns",
    "prototype_v2_w10000ns_n8_p500ns",
    "prototype_v2_w10000ns_n8_p1000ns",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument(
        "--v2-variants", nargs="+", default=list(DEFAULT_V2_VARIANTS),
        help="Output subdirectory names for the v2 parameter variants",
    )
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()

    root = args.root.resolve()
    output_dir = (
        args.output_dir.resolve()
        if args.output_dir else root / "analysis_v2"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    variant_names = ["baseline", "prototype"] + args.v2_variants
    data = {
        variant: load_variant(root, variant) for variant in variant_names
    }
    seeds = sorted({
        seed for group_id, seed in data["baseline"]
        if group_id == "group0"
    })
    comparisons = [("baseline", "prototype")]
    comparisons.extend(
        ("baseline", variant) for variant in args.v2_variants
    )
    comparisons.extend(
        ("prototype", variant) for variant in args.v2_variants
    )

    summary_rows = []
    paired_rows = []
    for reference, variant in comparisons:
        for group_id in GROUPS:
            for metric in METRICS:
                reference_values = [
                    data[reference][(group_id, seed)][metric]
                    for seed in seeds
                ]
                variant_values = [
                    data[variant][(group_id, seed)][metric]
                    for seed in seeds
                ]
                reference_mean = average(reference_values)
                variant_mean = average(variant_values)
                delta = variant_mean - reference_mean
                summary_rows.append({
                    "group_id": group_id,
                    "metric": metric,
                    "reference": reference,
                    "variant": variant,
                    "reference_mean": reference_mean,
                    "reference_sd": sample_sd(reference_values),
                    "variant_mean": variant_mean,
                    "variant_sd": sample_sd(variant_values),
                    "delta_variant_minus_reference": delta,
                    "delta_percent": (
                        100.0 * delta / reference_mean
                        if reference_mean else None
                    ),
                })
                for index, seed in enumerate(seeds):
                    reference_value = reference_values[index]
                    variant_value = variant_values[index]
                    paired_rows.append({
                        "group_id": group_id,
                        "seed": seed,
                        "metric": metric,
                        "reference": reference,
                        "variant": variant,
                        "reference_value": reference_value,
                        "variant_value": variant_value,
                        "delta_variant_minus_reference":
                            variant_value - reference_value,
                        "delta_percent": (
                            100.0 * (variant_value - reference_value) /
                            reference_value
                            if reference_value else None
                        ),
                    })

    write_csv(
        output_dir / "comparison_summary.csv",
        [
            "group_id", "metric", "reference", "variant",
            "reference_mean", "reference_sd", "variant_mean", "variant_sd",
            "delta_variant_minus_reference", "delta_percent",
        ],
        summary_rows,
    )
    write_csv(
        output_dir / "paired_seed_comparison.csv",
        [
            "group_id", "seed", "metric", "reference", "variant",
            "reference_value", "variant_value",
            "delta_variant_minus_reference", "delta_percent",
        ],
        paired_rows,
    )

    report_path = output_dir / "comparison_report.txt"
    with report_path.open("w") as stream:
        stream.write(
            "Baseline / v1 / v2 retransmission pacing comparison\n"
        )
        stream.write(
            "Paired seeds: {}. Means and sample SDs are across seeds.\n"
            .format(", ".join(str(seed) for seed in seeds))
        )
        stream.write(
            "v2 trigger: at least 8 large-flow retransmissions in a rolling "
            "10-us window while current rate is below QP maximum; the "
            "window is evaluated on each retransmission, so expired entries "
            "stop triggering automatically.\n\n"
        )
        selected_metrics = (
            "small_mean_us", "small_p50_us", "small_p95_us",
            "small_p99_us", "small_max_us", "small_mean_slowdown",
            "small_p99_slowdown", "small_trim_count",
            "small_retransmission_packets", "small_repeated_trim_count",
            "large_ho_trim_count", "large_retransmission_packets",
            "large_repeated_trim_count",
            "mean_large_flow_throughput_gbps",
            "aggregate_large_throughput_gbps",
        )
        for group_id in GROUPS:
            stream.write("{}\n".format(group_id))
            for reference, variant in comparisons:
                stream.write("  {} -> {}\n".format(reference, variant))
                for metric in selected_metrics:
                    row = next(
                        item for item in summary_rows
                        if item["group_id"] == group_id
                        and item["metric"] == metric
                        and item["reference"] == reference
                        and item["variant"] == variant
                    )
                    stream.write(
                        "    {}: {:.4f} +/- {:.4f} -> "
                        "{:.4f} +/- {:.4f}; delta={:.4f}\n".format(
                            metric, row["reference_mean"],
                            row["reference_sd"], row["variant_mean"],
                            row["variant_sd"],
                            row["delta_variant_minus_reference"],
                        )
                    )
            stream.write("\n")

    print("Wrote {}".format(output_dir / "comparison_summary.csv"))
    print("Wrote {}".format(output_dir / "paired_seed_comparison.csv"))
    print("Wrote {}".format(report_path))


if __name__ == "__main__":
    main()
