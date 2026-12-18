# Analysis
This folder includes code and scripts for analysis.

## FCT analysis
`fct_analysis.py` is used to analyze fct. It reads multiple fct files (simulation's output), and prints data that can produce figures like Figure 11 (a) and (c) in [HPCC paper](https://liyuliang001.github.io/publications/hpcc.pdf).

Usage: please check `python fct_analysis.py -h` and read line 20-26 in `fct_analysis.py`

## DCP FCT comparison
`analyze_fct.py` compares the 11-column FCT output produced by
`simulation/scratch/ring-allreduce.cc` for CC_MODE=0 and CC_MODE=1. It reports
mean and P99 FCT and slowdown, plus per-flow retransmission-byte distribution
statistics and the retransmission-byte total. It also saves an FCT CDF plot.

Usage:

```sh
python3 analysis/analyze_fct.py --cc0 path/to/cc0_fct.txt \
  --cc1 path/to/cc1_fct.txt --output fct_cdf.png
```

Install `matplotlib` if it is not already available.

## One-shot HT-src loss experiment
Set `DROP_HT_SRC_ONCE 1` to drop the first HT-src received by a NIC, or
`DROP_HT_SRC_TARGET <qp_id> <seq>` to select one HT-src by QP and sequence.
The event log records `HT_SRC_DROP` and `TIMEOUT` timestamps. The paired 8-server configs
`simulation/exp/allreduce/ho_loss_baseline.cfg` and
`simulation/exp/allreduce/ho_loss_once.cfg` differ only in this setting and
their output paths.

## Mixed small/large flow experiment
The repeated four-group experiment uses the same eight 100-KB small flows in
every group: no large flows, 2x1-MB, 2x4-MB, and 4x8-MB. All flows start at
2 seconds. The runner sets the same RNG/RPS seed across groups for each repeat,
and runs three repeats:

```sh
cd simulation
python3 exp/allreduce/run_mixed_groups.py \
  --output-dir exp/allreduce/mixed_groups --runs 3
cd ..
python3 analysis/analyze_mixed_flow.py \
  --input-dir simulation/exp/allreduce/mixed_groups \
  --output-dir simulation/exp/allreduce/mixed_groups/analysis --runs 3
```

Run the Python scripts with `python3` (the legacy simulator's default
`python` may be Python 2). The analysis writes per-flow and per-run FCT data,
large-flow retransmission/HO counts, retransmission-rate/queue samples,
matched small-flow queue-delay deltas, group summaries, and two figures.
Matplotlib is required.

## Mixed-flow congestion-gradient experiment
This follow-up workload keeps the same 16 100-KB small flows in every group
(8 cross-leaf and 8 same-leaf) and varies only the number of concurrent
cross-leaf 4-MB large flows:
Group 0 has 0, Group 1 has 2, Group 2 has 4, and Group 3 has 8. All flows
start at 2 seconds. Three seeds (4101, 4102, 4103) are paired across groups.

Run inside the simulation container:

```sh
cd simulation
python3 exp/allreduce/run_mixed_gradient.py \
  --output-dir exp/allreduce/mixed_gradient_balanced
cd ..
python3 analysis/analyze_mixed_gradient.py \
  --input-dir simulation/exp/allreduce/mixed_gradient_balanced \
  --output-dir simulation/exp/allreduce/mixed_gradient_balanced/analysis
```

The analysis reports per-run FCT percentiles and seed-level mean/standard
deviation/range, large-flow goodput and HO/retransmission counts, fastest and
slowest small-flow attribution, and matched queue-delay deltas with
per-seed and across-seed summaries. Figure 2's
left panel measures actual retransmitted packet bytes per fixed 10-us window;
it does not use the packet-tagged congestion-control rate snapshot.
Percentiles use linear interpolation; P95/P99 from 16 flows per run are still
tail estimates with limited resolution.

### Retransmission/CC pacing prototypes

The optional prototype leaves the retransmission queue ordering and CC
algorithm unchanged. V1 adds an extra interval after large-QP retransmissions
once cumulative retries reach a threshold while the current rate is below the
QP maximum. V2 instead requires a configurable number of large-QP retries in a
rolling time window; old entries expire automatically and rate recovery turns
the pacing off. The default switch is disabled.

```sh
cd simulation
python3 exp/allreduce/run_mixed_gradient.py \
  --output-dir exp/allreduce/mixed_gradient_retx_pacing
python3 exp/allreduce/run_mixed_gradient.py \
  --output-dir exp/allreduce/mixed_gradient_retx_pacing \
  --retx-cc-pacing 1 --retx-pacing-threshold 32 \
  --retx-pacing-interval-ns 50
for interval in 250 500 1000; do
  python3 exp/allreduce/run_mixed_gradient.py \
    --output-dir exp/allreduce/mixed_gradient_retx_pacing \
    --retx-cc-pacing 1 --retx-pacing-version 2 \
    --retx-pacing-window-ns 10000 \
    --retx-pacing-window-threshold 8 \
    --retx-pacing-interval-ns $interval
done
cd ..
for variant in baseline prototype \
  prototype_v2_w10000ns_n8_p250ns \
  prototype_v2_w10000ns_n8_p500ns \
  prototype_v2_w10000ns_n8_p1000ns; do
  python3 analysis/analyze_mixed_gradient.py \
    --input-dir simulation/exp/allreduce/mixed_gradient_retx_pacing/$variant \
    --output-dir simulation/exp/allreduce/mixed_gradient_retx_pacing/$variant/analysis
done
python3 analysis/compare_mixed_gradient_pacing_v2.py \
  --root simulation/exp/allreduce/mixed_gradient_retx_pacing
```

The comparison produces per-group mean/standard-deviation and paired-seed
changes for FCT/slowdown, throughput, trims, retransmissions, and repeated
trims. Repeated trims are measured as HO_TRIM records minus unique
`(QP, sequence)` pairs; they are not a unique lost-packet count.

## Trace reader
`trace_reader` is used to parse the .tr files output by the simulation.

### Usage: 
1. `make trace_reader`

2. `./trace_reader <.tr file> [filter_expr]`. The filter_expr is used to filter events. For example, `time > 2000010000` will display only events after 2000010000, `sip=0x0b000101&dip=0x0b000201` will display only events with sip=0x0b000101 and dip=0x0b000201. Feel free to play with it (we may come up with more detailed descriptions in the future. For now, please read trace_filter.hpp for more details).

### Output:
Each line is like:

`2000055540 n:338 4:3 100608 Enqu ecn:0 0b00d101 0b012301 10000 100 U 161000 0 3 1048(1000)`

It means: at time 2000055540ns, at node 338, port 4, queue #3, the queue length is 100608B, and a packet is enqueued; the packet does not have ECN marked, is from 11.0.209.1:10000 to 11.1.35.1:100, is a data packet (U), sequence number 161000, tx timestamp 0, priority group 3, packet size 1048B, payload 1000B.

There are other types of packets. Please refer to print_trace() in utils.hpp for details.
