#!/usr/bin/env python3
"""Run the four mixed-flow experiment groups three times."""

import argparse
import subprocess
from pathlib import Path


GROUPS = {
    "group0": ("mixed_100k_only.flow", 0),
    "group1": ("mixed_100k_1mb.flow", 1),
    "group2": ("mixed_100k_4mb.flow", 2),
    "group3": ("mixed_100k_4x8mb.flow", 3),
}


def config_text(flow_name, output_stem, seed):
    return """ENABLE_QCN 1
USE_DYNAMIC_PFC_THRESHOLD 1
PACKET_PAYLOAD_SIZE 1000
DATA_RATE 100Gbps
LINK_DELAY 1us
TOPOLOGY_FILE exp/allreduce/topo_8server.txt
FLOW_FILE exp/allreduce/{flow}
TRACE_FILE mix/trace.txt
TRACE_OUTPUT_FILE {stem}_trace.tr
FCT_OUTPUT_FILE {stem}_fct.txt
PFC_OUTPUT_FILE {stem}_pfc.txt
DCP_EVENT_OUTPUT_FILE {stem}_events.txt
SIMULATOR_STOP_TIME 20.00
RNG_SEED {seed}
RPS_SEED {seed}
CC_MODE 1
PFC_ENABLE 0
ALPHA_RESUME_INTERVAL 1
RATE_DECREASE_INTERVAL 4
CLAMP_TARGET_RATE 0
RP_TIMER 900
EWMA_GAIN 0.00390625
FAST_RECOVERY_TIMES 1
RATE_AI 50Mb/s
RATE_HAI 100Mb/s
MIN_RATE 100Mb/s
DCTCP_RATE_AI 1000Mb/s
ERROR_RATE_PER_LINK 0.0000
L2_CHUNK_SIZE 4000
L2_ACK_INTERVAL 1
L2_BACK_TO_ZERO 0
HAS_WIN 0
GLOBAL_T 1
VAR_WIN 0
FAST_REACT 1
U_TARGET 0.95
MI_THRESH 0
INT_MULTI 1
MULTI_RATE 0
SAMPLE_FEEDBACK 0
PINT_LOG_BASE 1.05
PINT_PROB 1.0
RESPONSE_HT 1
RATE_BOUND 1
ACK_HIGH_PRIO 1
LINK_DOWN 0 0 0
ENABLE_TRACE 0
ROUTE_MODE 1
TIMEOUT 0.008
KMAX_MAP 3 25000000000 400 50000000000 800 100000000000 1600
KMIN_MAP 3 25000000000 100 50000000000 200 100000000000 400
PMAX_MAP 3 25000000000 0.2 50000000000 0.2 100000000000 0.2
BUFFER_SIZE 1
""".format(flow=flow_name, stem=output_stem, seed=seed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="exp/allreduce/mixed_groups")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--groups", nargs="+",
                        choices=sorted(GROUPS), default=sorted(GROUPS))
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    for group_name in args.groups:
        flow_name, group_index = GROUPS[group_name]
        for run in range(1, args.runs + 1):
            stem = output_dir / "{}_run{}".format(group_name, run)
            config_path = Path(str(stem) + "_config.txt")
            seed = 1000 + run
            config_path.write_text(
                config_text(flow_name, str(stem), seed),
                encoding="utf-8",
            )
            command = "./waf --run 'scratch/third {}'".format(config_path)
            print("Running {}".format(command))
            with open(str(stem) + "_run.log", "w") as log:
                subprocess.check_call(
                    command, shell=True, stdout=log, stderr=subprocess.STDOUT
                )


if __name__ == "__main__":
    main()
