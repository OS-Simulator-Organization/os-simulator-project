"""Comparison tab (spec 4.2 and 5): run policies on identical input and compare
them side by side.

- Page replacement: FIFO vs LRU on the same trace and frames.
- CPU scheduling: a batch run of every scheduling policy on the same workload.

Each policy runs on a fresh controller with the identical config; only the
policy differs, so the results are directly comparable and reproducible.
"""

from dataclasses import replace
from typing import Any, Callable, Dict, List, Optional

import altair as alt
import pandas as pd
import streamlit as st

from src.core.controller import RealController
from src.core.controller_api import (DeviceConfig, DiskPolicy, MemoryConfig, NetworkConfig, NetworkPolicy,
                                     ProcessConfig, ReplacementAlgorithm, RunConfig, SchedulingPolicy)
from src.dashboard.config_sidebar import read_config

RESULTS = "memory-comparison"
SCHEDULING_RESULTS = "scheduling-comparison"
USE_LOCALITY = "comparison-use-locality"
MAX_TICKS = 10_000
BASELINE_TRACE = ["0x0040", "0x10A0", "0x0044", "0x20B0"]
POLICY_COLORS = {"FIFO": "#2a78d6", "LRU": "#eb6834"}

# Reproducible trace where FIFO and LRU differ. Pages 1 2 3 1 4 1 (256-byte pages, 3 frames), by hand:
#   FIFO: F F F H F(evicts 1) F(evicts 2) -> 5 faults, 1 hit, 2 evictions
#   LRU:  F F F H F(evicts 2) H           -> 4 faults, 2 hits, 1 eviction
LOCALITY_EXAMPLE = RunConfig(
    scenario_id="custom",
    process=ProcessConfig(custom_workload=[{"pid": "P1", "arrival_time": 0, "burst_time": 20, "priority": 1}]),
    memory=MemoryConfig(page_size=256, total_frames=3, fault_latency=0, trace=[256, 512, 768, 256, 1024, 256]),
)

DISK_RESULTS = "disk-comparison"
NETWORK_RESULTS = "network-comparison"
ONE_PROCESS = [{"pid": "P1", "arrival_time": 0, "burst_time": 30, "priority": 1}]


def _disk_request(request_id: str, arrival: int, burst: int, cylinder: int) -> Dict[str, Any]:
    return {"request_id": request_id, "device_id": "DISK_1", "pid": "P1", "arrival_time": arrival,
            "burst_time": burst, "operation_type": f"READ:{cylinder}"}


# Reproducible disk example. The head starts at cylinder 0; the request for 100 takes 2 ticks, so 180, 90, 120 queue up. By hand:
#   FCFS: 0-100-180-90-120 = 300   SSTF: 0-100-90-120-180 = 200   SCAN (moving up): 0-100-120-180-90 = 270
DISK_EXAMPLE = RunConfig(
    scenario_id="custom",
    process=ProcessConfig(custom_workload=ONE_PROCESS),
    devices=DeviceConfig(io_requests=[_disk_request("D1", 0, 2, 100), _disk_request("D2", 1, 1, 180),
                                      _disk_request("D3", 1, 1, 90), _disk_request("D4", 1, 1, 120)]),
)
DISK_METRICS = [
    ("total_seek_distance", "Total head movement (cylinders)"),
    ("avg_device_wait", "Average queue wait (ms)"),
    ("completed_requests", "Completed requests (count)"),
]

# Reproducible network example: four packets created at 0 ms on the same route, so they have to queue.
# Lower priority numbers are sent first under PRIORITY.
NETWORK_EXAMPLE = RunConfig(
    scenario_id="custom",
    process=ProcessConfig(custom_workload=ONE_PROCESS),
    network=NetworkConfig(packets=[
        {"packet_id": f"K{number}", "source_node": "NodeA", "dest_node": "NodeC", "pid": "P1", "payload_size": 64,
         "ttl": 5, "priority": priority, "creation_time": 0}
        for number, priority in enumerate([0, 3, 1, 2], start=1)
    ]),
)
NETWORK_METRICS = [
    ("delivered_packets", "Delivered (count)"),
    ("dropped_packets", "Dropped (count)"),
    ("delivery_rate", "Delivery rate (%)"),
    ("avg_network_latency", "Average route latency (ms)"),
]

SCHEDULING_METRICS = [
    ("avg_waiting_time", "Average waiting time (ms)"),
    ("avg_turnaround_time", "Average turnaround time (ms)"),
    ("avg_response_time", "Average response time (ms)"),
    ("utilization", "CPU utilization (%)"),
    ("throughput", "Throughput (processes/s)"),
    ("context_switches", "Context switches (count)"),
    ("makespan", "Makespan (ms)"),
]
COMPARED_METRICS = [
    ("total_memory_references", "References"),
    ("page_hits", "Hits"),
    ("page_faults", "Faults"),
    ("eviction_count", "Evictions"),
    ("page_fault_rate", "Fault rate (%)"),
    ("page_hit_rate", "Hit rate (%)"),
    ("avg_access_time", "Average access time (ms)"),
]


def compare_replacement_policies(config: RunConfig) -> List[Dict[str, Any]]:
    """Runs FIFO and LRU to completion on the same config and returns one row of memory metrics per policy."""
    trace = config.memory.trace or BASELINE_TRACE
    rows = []
    
    for algorithm in ReplacementAlgorithm:
        controller = RealController()
        controller.load(replace(config, memory=replace(config.memory, algorithm=algorithm, trace=trace)))
        metrics = controller.run(until_tick=MAX_TICKS).snapshot.metrics.get("Memory", {})
        rows.append({"policy": algorithm.value, **{label: metrics[key].value for key, label in COMPARED_METRICS}})
    return rows


def side_by_side(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per metric, one column per policy."""
    return [{"metric": label, **{row["policy"]: row[label] for row in rows}} for _, label in COMPARED_METRICS]


def comparison_chart(rows: List[Dict[str, Any]]) -> alt.Chart:
    counts = pd.DataFrame([
        {"policy": row["policy"], "measure": measure, "count": row[measure]}
        for row in rows for measure in ("Hits", "Faults", "Evictions")
    ])
    return alt.Chart(counts).mark_bar().encode(
        x=alt.X("measure:N", title="Measure", sort=["Hits", "Faults", "Evictions"], axis=alt.Axis(labelAngle=0)),
        xOffset=alt.XOffset("policy:N", sort=["FIFO", "LRU"]),
        y=alt.Y("count:Q", title="Count (memory references)"),
        color=alt.Color("policy:N", title="Policy",
                        scale=alt.Scale(domain=list(POLICY_COLORS), range=list(POLICY_COLORS.values()))),
        tooltip=["policy", "measure", "count"],
    ).properties(title="FIFO vs LRU on the same trace", height=280)


def compare_scheduling_policies(config: RunConfig,
                                on_progress: Optional[Callable[[int, int, str], None]] = None) -> List[Dict[str, Any]]:
    """Batch experiment: runs every scheduling policy on the same workload and returns one row of process metrics each."""
    rows = []
    policies = list(SchedulingPolicy)
    for index, policy in enumerate(policies):
        if on_progress:
            on_progress(index, len(policies), policy.value)
        quantum = (config.process.quantum_ms or 4) if policy is SchedulingPolicy.ROUND_ROBIN else None
        process = replace(config.process, policy=policy, quantum_ms=quantum)
        controller = RealController()
        controller.load(replace(config, process=process))
        metrics = controller.run(until_tick=MAX_TICKS).snapshot.metrics.get("Process", {})
        rows.append({"policy": policy.value, **{label: metrics[key].value for key, label in SCHEDULING_METRICS
                                                if key in metrics}})
    return rows


def scheduling_table(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per metric, one column per scheduling policy."""
    return [{"metric": label, **{row["policy"]: row.get(label) for row in rows}} for _, label in SCHEDULING_METRICS]


def scheduling_chart(rows: List[Dict[str, Any]], metric: str) -> alt.Chart:
    data = pd.DataFrame([{"policy": row["policy"], "value": row.get(metric, 0)} for row in rows])
    return alt.Chart(data).mark_bar(color="#2a78d6").encode(
        x=alt.X("policy:N", title="Scheduling policy", sort=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("value:Q", title=metric),
        tooltip=["policy", alt.Tooltip("value:Q", title=metric, format=".2f")],
    ).properties(title=f"{metric} by scheduling policy", height=260)


def compare_disk_policies(config: RunConfig) -> List[Dict[str, Any]]:
    """Runs FCFS, SSTF and SCAN on the same disk requests; returns metrics and the order the head visited cylinders."""
    rows = []
    for policy in DiskPolicy:
        controller = RealController()
        controller.load(replace(config, devices=replace(config.devices, disk_policy=policy)))
        metrics = controller.run(until_tick=MAX_TICKS).snapshot.metrics.get("Device", {})
        head_order = [str(move["to"]) for move in controller.engine.get_manager("Device").head_movements]
        rows.append({"policy": policy.value, **{label: metrics[key].value for key, label in DISK_METRICS},
                     "Head order (cylinders)": " → ".join(head_order) or "–"})
    return rows


def compare_network_policies(config: RunConfig) -> List[Dict[str, Any]]:
    """Runs FIFO and PRIORITY on the same packets; returns metrics and the tick each packet was delivered."""
    rows = []
    for policy in NetworkPolicy:
        controller = RealController()
        controller.load(replace(config, network=replace(config.network, queue_policy=policy)))
        result = controller.run(until_tick=MAX_TICKS)
        metrics = result.snapshot.metrics.get("Network", {})
        delivered = {e.entity_id: e.timestamp for e in result.events if e.event_type == "PACKET_DELIVERED"}
        rows.append({"policy": policy.value, **{label: metrics[key].value for key, label in NETWORK_METRICS},
                     "delivered_at": delivered})
    return rows


def network_delivery_table(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per packet, one column per policy: the tick the packet was delivered."""
    packets = sorted({packet for row in rows for packet in row["delivered_at"]})
    return [{"packet": packet, **{f"{row['policy']} delivered at (ms)": row["delivered_at"].get(packet) for row in rows}}
            for packet in packets]


def delivery_chart(rows: List[Dict[str, Any]]) -> alt.Chart:
    data = pd.DataFrame([{"packet": packet, "policy": row["policy"], "tick": tick}
                         for row in rows for packet, tick in row["delivered_at"].items()])
    return alt.Chart(data).mark_bar().encode(
        x=alt.X("packet:N", title="Packet", axis=alt.Axis(labelAngle=0)),
        xOffset=alt.XOffset("policy:N"),
        y=alt.Y("tick:Q", title="Delivered at (ms)", axis=alt.Axis(tickMinStep=1)),
        color=alt.Color("policy:N", title="Queue policy"),
        tooltip=["packet", "policy", alt.Tooltip("tick:Q", title="Delivered at (ms)")],
    ).properties(title="Packet delivery time by queue policy", height=240)


def policy_table(rows: List[Dict[str, Any]], metrics: List[tuple]) -> List[Dict[str, Any]]:
    """One row per metric, one column per policy."""
    return [{"metric": label, **{row["policy"]: row[label] for row in rows}} for _, label in metrics]


def bar_by_policy(rows: List[Dict[str, Any]], metric: str, title: str) -> alt.Chart:
    data = pd.DataFrame([{"policy": row["policy"], "value": row[metric]} for row in rows])
    return alt.Chart(data).mark_bar(color="#2a78d6").encode(
        x=alt.X("policy:N", title="Policy", sort=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("value:Q", title=metric),
        tooltip=["policy", alt.Tooltip("value:Q", title=metric)],
    ).properties(title=title, height=240)


def csv_of(table: List[Dict[str, Any]]) -> str:
    return pd.DataFrame(table).to_csv(index=False)


def render_comparison() -> None:
    st.subheader("Comparison")
    render_memory_comparison()
    st.divider()
    render_scheduling_comparison()
    st.divider()
    render_disk_comparison()
    st.divider()
    render_network_comparison()


def render_disk_comparison() -> None:
    st.markdown("**Disk scheduling: FCFS vs SSTF vs SCAN**")
    use_example = st.checkbox("Use the reproducible disk example (cylinders 100, then 180, 90, 120 queued)",
                              value=True, key="comparison-disk-example")
    if use_example:
        config = DISK_EXAMPLE
        st.caption("Hand-worked head movement: FCFS 300, SSTF 200, SCAN 270 cylinders (head starts at 0).")
    else:
        config = read_config()
        st.caption("Runs the disk requests from the sidebar scenario. If only one request is ever waiting, "
                   "every policy services them in the same order.")
    if st.button("Run disk comparison", type="primary", key="run-disk-comparison"):
        with st.spinner("Running all three disk policies..."):
            st.session_state[DISK_RESULTS] = compare_disk_policies(config)

    rows = st.session_state.get(DISK_RESULTS)
    if not rows:
        st.caption("No comparison yet.")
        return
    table = policy_table(rows, [*DISK_METRICS, (None, "Head order (cylinders)")])
    st.dataframe(table, hide_index=True)
    st.download_button("Download disk table (CSV)", csv_of(table), "disk_comparison.csv", "text/csv",
                       key="disk-comparison-csv")
    st.altair_chart(bar_by_policy(rows, "Total head movement (cylinders)", "Total disk head movement by policy"),
                    width="stretch")


def render_network_comparison() -> None:
    st.markdown("**Network queueing: FIFO vs Priority**")
    use_example = st.checkbox("Use the reproducible congestion example (4 packets queued on one route)",
                              value=True, key="comparison-network-example")
    config = NETWORK_EXAMPLE if use_example else read_config()
    if st.button("Run network comparison", type="primary", key="run-network-comparison"):
        with st.spinner("Running both queue policies..."):
            st.session_state[NETWORK_RESULTS] = compare_network_policies(config)

    rows = st.session_state.get(NETWORK_RESULTS)
    if not rows:
        st.caption("No comparison yet.")
        return
    table = policy_table(rows, NETWORK_METRICS)
    st.dataframe(table, hide_index=True)
    st.markdown("##### Delivery time per packet")
    deliveries = network_delivery_table(rows)
    st.dataframe(deliveries, hide_index=True)
    if deliveries:
        st.altair_chart(delivery_chart(rows), width="stretch")
    st.download_button("Download network tables (CSV)", csv_of(table + deliveries), "network_comparison.csv",
                       "text/csv", key="network-comparison-csv")
    st.caption("The Network manager sends one packet per tick, so Priority changes which packets go first. "
               "Its average latency counts route latency only, not time spent queued, so the averages match.")


def render_memory_comparison() -> None:
    st.markdown("**Page replacement: FIFO vs LRU**")
    config = read_config()
    use_example = st.checkbox("Use the reproducible locality example (pages 1 2 3 1 4 1, 3 frames, 256-byte pages)",
                              key=USE_LOCALITY)
    if use_example:
        config = LOCALITY_EXAMPLE
        st.caption("Hand-worked result: FIFO 5 faults / 1 hit / 2 evictions, LRU 4 faults / 2 hits / 1 eviction.")
    else:
        memory = config.memory
        source = "custom trace from the Scenario Builder" if memory.trace else "the baseline trace (0x0040, 0x10A0, 0x0044, 0x20B0)"
        st.caption(f"Both policies run on {source} with {memory.total_frames} frames, {memory.page_size}-byte pages "
                   f"and {memory.fault_latency}-tick fault latency, taken from the sidebar.")

    if st.button("Run FIFO vs LRU", type="primary", key="run-memory-comparison"):
        with st.spinner("Running both policies..."):
            st.session_state[RESULTS] = compare_replacement_policies(config)

    rows = st.session_state.get(RESULTS)
    if not rows:
        st.caption("No comparison yet.")
        return
    table = side_by_side(rows)
    st.dataframe(table, hide_index=True)
    st.download_button("Download FIFO vs LRU table (CSV)", csv_of(table), "fifo_vs_lru.csv", "text/csv",
                       key="memory-comparison-csv")
    st.altair_chart(comparison_chart(rows), width="stretch")
    st.caption("If no page is ever evicted, both policies give the same result. To see them differ, use the "
               "locality example or a trace in the Scenario Builder that uses more pages than there are frames.")


def render_scheduling_comparison() -> None:
    st.markdown("**CPU scheduling: batch experiment over every policy**")
    config = read_config()
    quantum = config.process.quantum_ms or 4
    st.caption(f"Runs FCFS, SJF, SRTF, Round Robin (q = {quantum} ms) and Priority on the same workload "
               f"(scenario '{config.scenario_id}', seed {config.seed}, context switch {config.process.context_switch_ms} ms).")

    if st.button("Run scheduling batch", type="primary", key="run-scheduling-comparison"):
        progress = st.progress(0.0, text="Starting batch...")

        def show(index: int, total: int, name: str) -> None:
            progress.progress(index / total, text=f"Running {name} ({index + 1} of {total})...")

        st.session_state[SCHEDULING_RESULTS] = compare_scheduling_policies(config, on_progress=show)
        progress.empty()

    rows = st.session_state.get(SCHEDULING_RESULTS)
    if not rows:
        st.caption("No batch run yet.")
        return
    table = scheduling_table(rows)
    st.dataframe(table, hide_index=True)
    st.download_button("Download scheduling table (CSV)", csv_of(table), "scheduling_comparison.csv", "text/csv",
                       key="scheduling-comparison-csv")
    metric = st.selectbox("Chart metric", [label for _, label in SCHEDULING_METRICS], key="scheduling-chart-metric")
    st.altair_chart(scheduling_chart(rows, metric), width="stretch")
