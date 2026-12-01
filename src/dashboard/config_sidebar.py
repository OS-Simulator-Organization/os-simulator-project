"""Run configuration sidebar (#14).

Sidebar widgets store their values in session state under the keys below;
read_config() turns them into a RunConfig, which the Load panel compares with
the loaded run's config.
"""

import json
from pathlib import Path
from typing import List

import streamlit as st

from src.core.controller_api import(
    ControllerAPI,
    ProcessConfig,
    MemoryConfig,
    RunConfig,
    RunStatus,
    Snapshot,
    SchedulingPolicy,
    ReplacementAlgorithm,
    DiskPolicy,
    DeviceConfig,
    FileConfig,
    NetworkPolicy,
    NetworkConfig,
    DistributionPolicy,
    ParallelConfig,
    SecurityConfig
)

SEED = "seed"
SCENARIO = "scenario"

SCENARIOS = ["baseline", "custom", "integrated"]

# Scripted acceptance scenario (spec 9.1). Its settings come from this file, not from the sidebar.
INTEGRATED_SCENARIO = Path(__file__).resolve().parents[2] / "data" / "integrated_scenario.json"

# Process Config Keys
POLICY = "process_policy"
QUANTUM = "process_quantum_ms"
CONTEXT_SWITCH = "process_context_switch_ms"
AGING_INTERVAL = "process_aging_interval"

POLICY_LABELS = {
    SchedulingPolicy.FCFS: "First come, first served",
    SchedulingPolicy.SJF: "Shortest job first",
    SchedulingPolicy.SRTF: "Shortest remaining time first",
    SchedulingPolicy.ROUND_ROBIN: "Round Robin",
    SchedulingPolicy.PRIORITY: "Priority with aging",
}
POLICIES_BY_LABEL = {label: policy for policy, label in POLICY_LABELS.items()}

# Memory Config Keys
MEM_ALGORITHM = "memory_algorithm"
PAGE_SIZE = "page_size"
TOTAL_FRAMES = "total_frames"
FAULT_LATENCY = "fault_latency"

REPLACEMENT_ALGORITHMS = ["FIFO", "LRU"]
PAGE_SIZE_OPTIONS = [256, 512, 1024, 2048, 4096, 8192]

DISK_POLICY = "disk_policy"
DISK_POLICY_LABELS = {
    DiskPolicy.FCFS: "First come, first served",
    DiskPolicy.SSTF: "Shortest seek time first",
    DiskPolicy.SCAN: "SCAN (Elevator)",
}
DISK_POLICIES_BY_LABEL = {label: policy for policy, label in DISK_POLICY_LABELS.items()}

NETWORK_POLICY = "network_policy"
NETWORK_POLICY_LABELS = {
    NetworkPolicy.FIFO: "FIFO (First in, first out)",
    NetworkPolicy.PRIORITY: "Priority queuing",
}
NETWORK_POLICIES_BY_LABEL = {label: policy for policy, label in NETWORK_POLICY_LABELS.items()}

DISTRO = "distribution"
DISTRIBUTION_POLICIES_LABELS = {
    DistributionPolicy.GLOBAL_READY_QUEUE: "Global Ready Queue",
    DistributionPolicy.ROUND_ROBIN: "Round Robin Assignment",
}
DISTRIBUTION_POLICIES_BY_LABEL = {label: policy for policy, label in DISTRIBUTION_POLICIES_LABELS.items()}
CORE_NUM_OPTIONS = [1, 2, 4]
CORE_COUNT = "core_count"
SYNC_ENABLED = "sync_enabled"
DISPATCH_OVERHEAD = "dispatch_overhead"
SYNC_OVERHEAD = "sync_overhead"
PAR_RUN = "parallel_run"

def render_network_settings() -> None:
    st.selectbox("Network queue policy", list(NETWORK_POLICIES_BY_LABEL), key=NETWORK_POLICY)

def render_network_sidebar() -> None:
    render_network_settings()


def describe_network_config(config: RunConfig) -> str:
    policy = config.network.queue_policy.value
    return f"Queue policy: {policy} · Buffer capacity: {config.network.buffer_capacity}"

def render_global_settings() -> None:
    if "pending_scenario" in st.session_state:
        st.session_state[SCENARIO] = st.session_state.pop("pending_scenario")

    st.number_input("Seed", min_value=0, value=0, step=1, key=SEED)
    st.selectbox("Scenario", SCENARIOS, key=SCENARIO)
    if st.session_state.get(SCENARIO) == "integrated":
        render_integrated_notes()


def read_integrated_file() -> dict:
    with open(INTEGRATED_SCENARIO, encoding="utf-8") as f:
        return json.load(f)


def render_integrated_notes() -> None:
    data = read_integrated_file()
    st.caption(f"{data['description']} Settings come from data/integrated_scenario.json; "
               "the manager settings below are not used, except Parallel, which can run it on 2 or 4 cores.")
    with st.expander("Scenario script and recovery rules"):
        for line in data["script"]:
            st.markdown(f"- {line}")
        st.markdown("**Recovery rules**")
        for rule in data["recovery_rules"]:
            st.markdown(f"- {rule}")


def load_integrated_scenario(seed: int = 0, parallel: ParallelConfig = ParallelConfig()) -> RunConfig:
    """Builds the RunConfig for the integrated acceptance scenario from its JSON file.
    The parallel settings come from the sidebar so the same scenario can run sequentially or on several cores."""
    data = read_integrated_file()
    process = data["process"]
    memory = data["memory"]
    devices = data["devices"]
    network = data["network"]

    return RunConfig(
        seed=seed,
        scenario_id="integrated",
        process=ProcessConfig(
            policy=SchedulingPolicy(process["policy"]),
            quantum_ms=process.get("quantum_ms"),
            context_switch_ms=process.get("context_switch_ms", 0),
            aging_interval=process.get("aging_interval", 0),
            custom_workload=process["workload"],
        ),
        memory=MemoryConfig(
            algorithm=ReplacementAlgorithm(memory["algorithm"]),
            page_size=memory["page_size"],
            total_frames=memory["total_frames"],
            fault_latency=memory["fault_latency"],
            trace=memory["trace"],
        ),
        files=FileConfig(
            initial_files=data["files"]["initial_files"],
            io_requests=data["files"]["io_requests"],
        ),
        devices=DeviceConfig(
            disk_policy=DiskPolicy(devices["disk_policy"]),
            io_requests=devices["io_requests"],
        ),
        network=NetworkConfig(
            queue_policy=NetworkPolicy(network["queue_policy"]),
            buffer_capacity=network["buffer_capacity"],
            links=network.get("links", []),
            packets=network["packets"],
        ),
        security=SecurityConfig(
            users=data["security"]["users"],
            logins=data["security"]["logins"],
        ),
        failures=data["failures"],
        parallel=parallel,
    )

def render_device_settings() -> None:
    st.selectbox("Disk scheduling policy", list(DISK_POLICIES_BY_LABEL), key=DISK_POLICY)


def render_process_settings() -> None:
    label = st.selectbox("Scheduling policy", list(POLICIES_BY_LABEL), key=POLICY)
    if POLICIES_BY_LABEL[label] is SchedulingPolicy.ROUND_ROBIN:
        st.number_input("Time quantum (ms)", min_value=1, value=4, step=1, key=QUANTUM)
    elif POLICIES_BY_LABEL[label] is SchedulingPolicy.PRIORITY:
        st.number_input("Aging interval (ms)", min_value=0, value=10, step=1, key=AGING_INTERVAL)

    st.number_input("Context switch cost (ms)", min_value=0, value=0, step=1, key=CONTEXT_SWITCH)

def render_memory_settings() -> None:
    """Renders memory manager configuration widgets in the sidebar."""
    st.selectbox("Replacement algorithm", REPLACEMENT_ALGORITHMS, key=MEM_ALGORITHM)
    st.selectbox("Page size (bytes)", PAGE_SIZE_OPTIONS, index=4, key=PAGE_SIZE)
    st.number_input("Total frames", min_value=1, value=4, step=1, key=TOTAL_FRAMES)
    st.number_input("Fault latency (ticks)", min_value=0, value=2, step=1, key=FAULT_LATENCY)

def render_parallel_settings() -> None:
    parallel_enabled = st.radio("Parallel Run", [True, False], index=1, horizontal=True, key=PAR_RUN)
    disabled = not parallel_enabled

    st.selectbox("Number of Cores", CORE_NUM_OPTIONS, disabled=disabled, key=CORE_COUNT)
    st.selectbox("Distribution Policy", list(DISTRIBUTION_POLICIES_BY_LABEL), disabled=disabled, key=DISTRO)
    st.number_input("Dispatch Overhead (ticks)", min_value=0, value=0, step=1, disabled=disabled, key=DISPATCH_OVERHEAD)
    safe_mode = st.radio("Synchronization Enabled (Safe Mode)", [True, False], horizontal=True, disabled=disabled, key=SYNC_ENABLED)
    disabled = not parallel_enabled or not safe_mode
    st.number_input("Synchronization Overhead (ticks)", min_value=0, value=0, disabled=disabled, step=1, key=SYNC_OVERHEAD)

def read_parallel_config() -> ParallelConfig:
    state = st.session_state
    distribution_label = state.get(DISTRO, DISTRIBUTION_POLICIES_LABELS[DistributionPolicy.GLOBAL_READY_QUEUE])
    return ParallelConfig(
        num_cores=state.get(CORE_COUNT, 1),
        distribution_policy=DISTRIBUTION_POLICIES_BY_LABEL[distribution_label],
        sync_enabled=state.get(SYNC_ENABLED, True),
        overhead_per_dispatch=state.get(DISPATCH_OVERHEAD, 0),
        overhead_per_sync_wait=state.get(SYNC_OVERHEAD, 0),
        parallel_run=state.get(PAR_RUN, False)
    )


def read_config() -> RunConfig:
    state = st.session_state
    if state.get(SCENARIO) == "integrated":
        return load_integrated_scenario(seed=state.get(SEED, 0), parallel=read_parallel_config())

    policy = POLICIES_BY_LABEL[state.get(POLICY, POLICY_LABELS[SchedulingPolicy.FCFS])]
    round_robin = policy is SchedulingPolicy.ROUND_ROBIN

    alg_str = state.get(MEM_ALGORITHM, ReplacementAlgorithm.FIFO.value)
    replacement_alg = ReplacementAlgorithm(alg_str)

    # In read_config()
    disk_label = state.get(DISK_POLICY, DISK_POLICY_LABELS[DiskPolicy.FCFS])
    disk_policy = DISK_POLICIES_BY_LABEL[disk_label]

    net_label = state.get(NETWORK_POLICY, NETWORK_POLICY_LABELS[NetworkPolicy.FIFO])
    network_policy = NETWORK_POLICIES_BY_LABEL[net_label]

    # Device requests, links, packets and failure events from the Scenario Builder only apply to custom runs
    custom = state.get(SCENARIO) == "custom"
    device_requests = state.get("custom_device_requests", []) if custom else []
    links = state.get("custom_links", []) if custom else []
    packets = state.get("custom_packets", []) if custom else []
    failures = state.get("custom_failures", []) if custom else []


    return RunConfig(
        seed=state.get(SEED, 0),
        scenario_id=state.get(SCENARIO, SCENARIOS[0]),
        process=ProcessConfig(
            policy=policy,
            quantum_ms=state.get(QUANTUM, 4) if round_robin else None,
            context_switch_ms=state.get(CONTEXT_SWITCH, 0),
            aging_interval=state.get(AGING_INTERVAL, 0),
            custom_workload=state.get("custom_workload", []),
        ),
        memory=MemoryConfig(
            algorithm=replacement_alg,
            page_size=state.get(PAGE_SIZE, 4096),
            total_frames=state.get(TOTAL_FRAMES, 4),
            fault_latency=state.get(FAULT_LATENCY, 2),
            trace=state.get("custom_trace", []),
        ),
        files=FileConfig(io_requests=state.get("custom_file_requests", [])),
        devices=DeviceConfig(disk_policy=disk_policy, io_requests=device_requests),
        network=NetworkConfig(queue_policy=network_policy, links=links, packets=packets),
        failures=failures,
        parallel=read_parallel_config()
    )


def config_errors(config: RunConfig) -> List[str]:
    errors = config.validate()
    return errors



def render_load_panel(controller: ControllerAPI) -> None:
    config = read_config()
    errors = config_errors(config)
    for error in errors:
        st.error(error)

    snapshot = controller.snapshot()
    if snapshot.status is RunStatus.NOT_LOADED:
        st.info("No run loaded. Press Load and reset to start.")
    elif config != snapshot.config:
        st.warning("Settings changed. Press Load and reset to apply them.")

    if st.button("Load and reset", type="primary", disabled=bool(errors), width="stretch"):
        controller.load(config)
        st.session_state.events = []
        st.rerun()
