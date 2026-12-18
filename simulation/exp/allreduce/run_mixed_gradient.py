#!/usr/bin/env python3
"""Generate and run a seed-paired 16-small-flow congestion ladder."""

import argparse
import os
import subprocess
from pathlib import Path

from run_mixed_groups import config_text


SMALL_CROSS_PAIRS = (
    (0, 4), (1, 5), (2, 6), (3, 7),
    (4, 0), (5, 1), (6, 2), (7, 3),
)

SMALL_LOCAL_PAIRS = (
    (0, 1), (1, 0), (2, 3), (3, 2),
    (4, 5), (5, 4), (6, 7), (7, 6),
)

SMALL_PAIRS = SMALL_CROSS_PAIRS + SMALL_LOCAL_PAIRS

LARGE_PAIRS = (
    (0, 4), (4, 0), (1, 5), (5, 1),
    (2, 6), (6, 2), (3, 7), (7, 3),
)

GROUPS = {
    "group0": 0,
    "group1": 2,
    "group2": 4,
    "group3": 8,
}

LARGE_FLOW_BYTES = 4_000_000


def write_flow_file(path, large_count):
    flows = [
        (src, dst, 100_000)
        for src, dst in SMALL_PAIRS
    ]
    flows.extend(
        (src, dst, LARGE_FLOW_BYTES)
        for src, dst in LARGE_PAIRS[:large_count]
    )
    with path.open("w", encoding="ascii") as stream:
        stream.write("{}\n".format(len(flows)))
        for src, dst, size in flows:
            stream.write("{} {} 3 100 {} 2\n".format(src, dst, size))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        default="exp/allreduce/mixed_gradient_retx_pacing",
        help="Output directory relative to the simulation directory",
    )
    parser.add_argument(
        "--seeds", nargs="+", type=int, default=[4101, 4102, 4103],
        help="Seed values paired across all groups",
    )
    parser.add_argument(
        "--groups", nargs="+", choices=sorted(GROUPS),
        default=sorted(GROUPS),
    )
    parser.add_argument(
        "--generate-only", action="store_true",
        help="Write flow/config files without starting simulations",
    )
    parser.add_argument(
        "--retx-cc-pacing", type=int, choices=(0, 1), default=0,
        help="Enable the experimental retransmission/CC pacing prototype",
    )
    parser.add_argument(
        "--retx-pacing-threshold", type=int, default=32,
        help="Cumulative retransmissions before v1 pacing is eligible",
    )
    parser.add_argument(
        "--retx-pacing-interval-ns", type=int, default=50,
        help="Extra interval after each eligible retransmission, in ns",
    )
    parser.add_argument(
        "--retx-pacing-version", type=int, choices=(1, 2), default=1,
        help="Pacing trigger: 1=cumulative retransmissions, 2=sliding window",
    )
    parser.add_argument(
        "--retx-pacing-window-ns", type=int, default=10000,
        help="v2 sliding-window duration, in ns",
    )
    parser.add_argument(
        "--retx-pacing-window-threshold", type=int, default=8,
        help="v2 retransmissions required within the sliding window",
    )
    args = parser.parse_args()
    if args.retx_pacing_threshold < 1:
        parser.error("--retx-pacing-threshold must be at least 1")
    if args.retx_pacing_interval_ns < 0:
        parser.error("--retx-pacing-interval-ns cannot be negative")
    if args.retx_pacing_window_ns < 1:
        parser.error("--retx-pacing-window-ns must be at least 1")
    if args.retx_pacing_window_threshold < 1:
        parser.error("--retx-pacing-window-threshold must be at least 1")

    output_dir = Path(args.output_dir).resolve()
    if not args.retx_cc_pacing:
        variant = "baseline"
    elif args.retx_pacing_version == 1:
        variant = "prototype"
    else:
        variant = "prototype_v2_w{}ns_n{}_p{}ns".format(
            args.retx_pacing_window_ns,
            args.retx_pacing_window_threshold,
            args.retx_pacing_interval_ns,
        )
    output_dir = output_dir / variant
    output_dir.mkdir(parents=True, exist_ok=True)

    flow_paths = {}
    flow_names = {}
    allreduce_dir = (Path.cwd() / "exp" / "allreduce").resolve()
    for group_name, large_count in GROUPS.items():
        if group_name not in args.groups:
            continue
        flow_path = output_dir / "{}.flow".format(group_name)
        write_flow_file(flow_path, large_count)
        flow_paths[group_name] = flow_path
        flow_names[group_name] = os.path.relpath(flow_path, allreduce_dir)

    for group_name in args.groups:
        for seed in args.seeds:
            stem = output_dir / "{}_seed{}".format(group_name, seed)
            config_path = Path(str(stem) + "_config.txt")
            config = config_text(
                flow_names[group_name],
                str(stem),
                seed,
            )
            config += (
                "RETX_CC_PACING_ENABLE {}\n"
                "RETX_CC_PACING_VERSION {}\n"
                "RETX_CC_PACING_THRESHOLD {}\n"
                "RETX_CC_PACING_INTERVAL_NS {}\n"
                "RETX_CC_PACING_WINDOW_NS {}\n"
                "RETX_CC_PACING_WINDOW_THRESHOLD {}\n"
            ).format(
                args.retx_cc_pacing,
                args.retx_pacing_version,
                args.retx_pacing_threshold,
                args.retx_pacing_interval_ns,
                args.retx_pacing_window_ns,
                args.retx_pacing_window_threshold,
            )
            config_path.write_text(config, encoding="utf-8")
            if args.generate_only:
                print("Generated {} and {}".format(
                    flow_paths[group_name], config_path
                ))
                continue

            command = [
                "./waf",
                "--run",
                "scratch/third {}".format(config_path),
            ]
            log_path = Path(str(stem) + "_run.log")
            print("Running {} seed={}".format(group_name, seed), flush=True)
            with log_path.open("w") as log:
                subprocess.check_call(
                    command, stdout=log, stderr=subprocess.STDOUT
                )
            fct_path = Path(str(stem) + "_fct.txt")
            with fct_path.open("r") as stream:
                flow_records = sum(1 for line in stream if line.strip())
            expected_records = 16 + GROUPS[group_name]
            if flow_records != expected_records:
                raise RuntimeError(
                    "{} produced {} FCT records; expected {}".format(
                        stem, flow_records, expected_records
                    )
                )


if __name__ == "__main__":
    main()
