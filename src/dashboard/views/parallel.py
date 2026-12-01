import io
from typing import List
import copy
from dataclasses import replace
import altair as alt
import pandas as pd
import streamlit as st

from src.core.controller_api import RunConfig, Snapshot
from src.core.events import EventRecord
from src.dashboard.config_sidebar import render_parallel_settings
from src.dashboard.manager_view import ManagerView
from src.dashboard.run_controls import render_run_controls


def describe_config(config: RunConfig) -> str:
    parallel = config.parallel
    policy = f"{parallel.distribution_policy.value}"
    policy_name = "Global Ready Queue"
    if "ROUND" in policy:
         policy_name = "Round Robin"

    cores = f"{parallel.num_cores}"
    d_overhead = f"{parallel.overhead_per_dispatch}"
    s_overhead = f"{parallel.overhead_per_sync_wait}"

    return f"Parallel Mode: {f"ON" if config.parallel.parallel_run else "OFF"} · Distribution: {policy_name} · Cores: {cores} · Dispatch Overhead: {d_overhead} ms · Safe Mode: {"On" if parallel.sync_enabled else "Off"}{f" · Synchronization Overhead: {s_overhead}" if parallel.sync_enabled else ""}"

def render_parallel_content(snapshot: Snapshot) -> str:
    controller = st.session_state.get("controller")
    par_mgr = None
    if controller and hasattr(controller, "engine"):
        par_mgr = controller.engine.get_manager("Parallel")
    else:
        st.warning("Controller not initialized.")

    if par_mgr and snapshot.config.parallel.parallel_run:
        _compute_sequential_t1(controller, par_mgr, snapshot)

    if par_mgr and snapshot.config.parallel.parallel_run:
        cache_key = f"seq_t1_{snapshot.run_id}"
        if cache_key in st.session_state:
            par_mgr.sequential_time_t1 = float(st.session_state[cache_key])
        par_mgr.t1_provider = _make_t1_provider(controller, par_mgr, snapshot)
    
    if controller and hasattr(controller, "engine") and snapshot.config.parallel.parallel_run:
            render_run_controls(controller, snapshot, prefix="parallel")


    # Region 1: Multicore Gantt Chart
    with st.container(border=True):
        st.markdown("**Multicore Gantt Chart**")
        if par_mgr and hasattr(par_mgr, "gantt_ticks") and par_mgr.gantt_ticks:
            intervals = pd.read_csv(io.StringIO(par_mgr._gantt_chart()), dtype={"label": str})
            intervals["mid"] = (intervals.start + intervals.end) / 2
            intervals["lane"] = intervals["core_id"].apply(lambda cid: f"Core {cid}")

            lane_order = [f"Core {c.core_id}" for c in sorted(par_mgr.cores, key=lambda x: x.core_id)]
            overhead = intervals.label.isin(["idle", "cs"]) | intervals.label.str.startswith("blocked:")
            jobs = sorted(intervals.label[~overhead].unique())

            y = alt.Y("lane:N", title="Core", sort=lane_order)

            intervals["is_blocked"] = intervals["label"].str.startswith("blocked:")

            bars = alt.Chart(intervals).mark_bar(stroke="white", strokeWidth=1).encode(
                x=alt.X("start:Q", title="Time (ms)", scale=alt.Scale(domainMin=0)),
                x2="end:Q",
                y=y,
                color=alt.condition(
                    alt.FieldOneOfPredicate("label", ["idle", "cs"]),
                    alt.value("#A0A8B4"),
                    alt.condition(
                        alt.datum.is_blocked,
                        alt.value("#E07A5F"),
                        alt.Color(
                            "label:N",
                            scale=alt.Scale(domain=jobs),
                            legend=alt.Legend(title="Job", orient="bottom", direction="horizontal"),
                        ),
                    ),
                ),
                opacity=alt.condition(alt.datum.label == "idle", alt.value(0.4), alt.value(1.0)),
                tooltip=["lane", "label", "start", "end"],
            )

            labels = alt.Chart(intervals[~overhead]).mark_text(color="white", fontWeight="bold").encode(
                x="mid:Q",
                y=y,
                text="label:N",
            )

            now = alt.Chart(pd.DataFrame({"t": [snapshot.tick]})).mark_rule(
                strokeDash=[4, 4], color="#D33"
            ).encode(x="t:Q")

            chart_height = max(90, 45 * max(1, len(lane_order)))
            st.altair_chart(
                (bars + labels + now).properties(
                    title="Multicore timeline (grey = cs/idle, coral = blocked, red line = now)",
                    height=chart_height,
                    autosize=alt.AutoSizeParams(type="fit-x", contains="padding"),
                ),
                width="stretch",
            )

            with st.expander("Data table: Multicore Gantt chart"):
                st.dataframe(intervals[["core_id", "start", "end", "label"]], hide_index=True)
        else:
            st.caption("No multicore execution recorded yet. Enable Parallel Mode and press Step or Run.")

    col1, col2 = st.columns(2)
    # Region 2: Per-Core Utilization Chart
    with col1:
        with st.container(border=True):
            st.markdown("**Per-Core Utilization**")
            if par_mgr and getattr(par_mgr, "cores", None) and (par_mgr.gantt_ticks or snapshot.tick > 0):
                util_df = _core_utilization_df(par_mgr, snapshot)
                core_order = util_df["core"].tolist()

                core_palette = ["#2a78d6", "#2e7d32", "#7b5ea7", "#e07a5f"]

                util_bars = alt.Chart(util_df).mark_bar(cornerRadiusEnd=4).encode(
                    x=alt.X(
                        "utilization_pct:Q",
                        title="Utilization (%)",
                        scale=alt.Scale(domain=[0, 100]),
                    ),
                    y=alt.Y("core:N", title="Core", sort=core_order),
                    color=alt.Color(
                        "core:N",
                        scale=alt.Scale(domain=core_order, range=core_palette[: len(core_order)]),
                        legend=None,
                    ),
                    tooltip=[
                        alt.Tooltip("core:N", title="Core"),
                        alt.Tooltip("utilization_pct:Q", title="Utilization (%)", format=".2f"),
                        alt.Tooltip("busy_ticks:Q", title="Active Ticks"),
                        alt.Tooltip("overhead_ticks:Q", title="Overhead Ticks"),
                        alt.Tooltip("idle_ticks:Q", title="Idle Ticks"),
                        alt.Tooltip("completed_jobs:Q", title="Completed Jobs"),
                    ],
                )

                util_labels = alt.Chart(util_df).mark_text(
                    align="left",
                    dx=6,
                    fontWeight="bold",
                    color="#111111",
                ).encode(
                    x=alt.X("utilization_pct:Q", scale=alt.Scale(domain=[0, 100])),
                    y=alt.Y("core:N", title="Core", sort=core_order),
                    text=alt.Text("utilization_pct:Q", format=".1f"),
                )

                chart_height = max(90, 42 * max(1, len(core_order)))
                st.altair_chart(
                    (util_bars + util_labels).properties(
                        title="Active execution utilization by core (%)",
                        height=chart_height,
                        autosize=alt.AutoSizeParams(type="fit-x", contains="padding"),
                    ),
                    width="stretch",
                )

                with st.expander("Data table: Per-core utilization"):
                    st.dataframe(
                        util_df[[
                            "core",
                            "utilization_pct",
                            "busy_ticks",
                            "overhead_ticks",
                            "idle_ticks",
                            "completed_jobs",
                        ]],
                        hide_index=True,
                        width="stretch",
                    )
            else:
                st.caption("No core utilization recorded yet. Enable Parallel Mode and press Step or Run.")

    # Region 3: Load Balance Chart
    with col2:
        with st.container(border=True):
            st.markdown("**Load Balance**")
            if par_mgr and getattr(par_mgr, "cores", None) and (par_mgr.gantt_ticks or snapshot.tick > 0):
                util_df = _core_utilization_df(par_mgr, snapshot)
                mgr_metrics = par_mgr.metrics() if hasattr(par_mgr, "metrics") else {}
                core_order = util_df["core"].tolist()
                avg_ticks = float(util_df["busy_ticks"].mean()) if not util_df.empty else 0.0
                imbalance_val = float(mgr_metrics.get("load_imbalance", 0.0))

                st.caption(f"Load Imbalance (max − avg busy ticks): **{imbalance_val:.2f} ticks**")
                st.caption(f"Mean Active Work: **{avg_ticks:.2f} ticks**")

                def _load_status(ticks: float, mean_ticks: float) -> str:
                    if mean_ticks <= 0:
                        return "Balanced"
                    ratio = (ticks - mean_ticks) / mean_ticks
                    if ratio > 0.15:
                        return "Overloaded"
                    if ratio < -0.15:
                        return "Underutilized"
                    return "Balanced"

                util_df["load_status"] = util_df["busy_ticks"].apply(
                    lambda t: _load_status(float(t), avg_ticks)
                )

                lb_bars = alt.Chart(util_df).mark_bar(cornerRadiusEnd=4).encode(
                    x=alt.X("busy_ticks:Q", title="Active Execution Ticks", scale=alt.Scale(domainMin=0)),
                    y=alt.Y("core:N", title="Core", sort=core_order),
                    color=alt.Color(
                        "load_status:N",
                        scale=alt.Scale(
                            domain=["Underutilized", "Balanced", "Overloaded"],
                            range=["#2a78d6", "#2a9d8f", "#e07a5f"],
                        ),
                        legend=alt.Legend(title="Load Status", orient="bottom", direction="horizontal"),
                    ),
                    tooltip=[
                        alt.Tooltip("core:N", title="Core"),
                        alt.Tooltip("load_status:N", title="Load Status"),
                        alt.Tooltip("busy_ticks:Q", title="Active Ticks"),
                        alt.Tooltip("utilization_pct:Q", title="Utilization (%)", format=".2f"),
                        alt.Tooltip("completed_jobs:Q", title="Completed Jobs"),
                    ],
                )

                lb_labels = alt.Chart(util_df).mark_text(
                    align="left",
                    dx=6,
                    fontWeight="bold",
                    color="#111111",
                ).encode(
                    x=alt.X("busy_ticks:Q", scale=alt.Scale(domainMin=0)),
                    y=alt.Y("core:N", title="Core", sort=core_order),
                    text=alt.Text("busy_ticks:Q", format="d"),
                )

                avg_rule = alt.Chart(pd.DataFrame({"avg_ticks": [avg_ticks]})).mark_rule(
                    strokeDash=[4, 4],
                    color="#D33",
                ).encode(x="avg_ticks:Q")

                chart_height = max(90, 42 * max(1, len(core_order)))
                st.altair_chart(
                    (lb_bars + lb_labels + avg_rule).properties(
                        title="Active execution ticks per core vs. mean (red dashed = average)",
                        height=chart_height,
                        autosize=alt.AutoSizeParams(type="fit-x", contains="padding"),
                    ),
                    width="stretch",
                )

                with st.expander("Data table: Load balance"):
                    lb_table = util_df[["core", "busy_ticks", "utilization_pct", "completed_jobs"]].copy()
                    lb_table["delta_from_mean_ticks"] = (lb_table["busy_ticks"] - avg_ticks).round(2)
                    st.dataframe(lb_table, hide_index=True, width="stretch")
            else:
                st.caption("No load-balance data recorded yet. Enable Parallel Mode and press Step or Run.")  

    col1, col2 = st.columns(2) 
    # Region 4: Synchronization Timeline
    with col1:
        with st.container(border=True):
            st.markdown("**Synchronization Timeline**")
            all_events = st.session_state.get("events", [])
            sync_df = _sync_timeline_df(all_events)

            if not sync_df.empty:
                pts = alt.Chart(sync_df).mark_circle(size=90).encode(
                    x=alt.X("timestamp:Q", title="Time (ms)", scale=alt.Scale(domainMin=0)),
                    y=alt.Y("entity_id:N", title="Job / Entity"),
                    color=alt.Color("event_type:N", legend=alt.Legend(title="Sync Event", orient="bottom")),
                    shape=alt.Shape("outcome:N"),
                    tooltip=["timestamp", "entity_id", "event_type", "action", "outcome", "message"],
                )
                now = alt.Chart(pd.DataFrame({"t": [snapshot.tick]})).mark_rule(
                    strokeDash=[4, 4], color="#D33"
                ).encode(x="t:Q")

                st.altair_chart(
                    (pts + now).properties(
                        title="Synchronization events over simulation time",
                        height=180,
                        autosize=alt.AutoSizeParams(type="fit-x", contains="padding"),
                    ),
                    width="stretch",
                )
                with st.expander("Data table: Synchronization events"):
                    st.dataframe(sync_df, hide_index=True)
            else:
                st.caption("No synchronization events recorded yet. Step or run with Parallel Mode enabled.")

            if par_mgr:
                counter = getattr(par_mgr, "shared_counter", {})
                prims = getattr(par_mgr, "primitives", {})
                if counter:
                    c1, c2, c3 = st.columns(3)
                    c1.metric("Shared Counter Value", counter.get("value", 0))
                    c2.metric("Expected Value", counter.get("expected", 0))
                    c3.metric("Total Sync Errors", sum(p.get("errors", 0) for p in prims.values()))
                if prims:
                    prim_rows = [
                        {
                            "primitive": pid,
                            "type": p.get("type"),
                            "locked": p.get("locked"),
                            "permits": p.get("permits"),
                            "owner_or_holders": p.get("owner") or ", ".join(p.get("holders", [])),
                            "waiters": ", ".join(p.get("waiters", [])),
                            "errors": p.get("errors", 0),
                        }
                        for pid, p in prims.items()
                    ]
                    st.dataframe(prim_rows, hide_index=True)
    
    # Region 5: Task Dependency Graph
    with col2:
        with st.container(border=True):
            st.markdown("**Task Dependency Graph**")
            if par_mgr and getattr(par_mgr, "jobs", None):
                #st.graphviz_chart(_build_dependency_graph(par_mgr))

                leg_col1, leg_col2 = st.columns(2)
                with leg_col1:
                    st.caption("Nodes")
                    st.caption("Blue = Running, Blocked, Waiting, Deadlock")
                    st.caption("Light blue = Ready, Completed. Other")
                with leg_col2:
                    st.caption("Edges (`parent -> job`):")
                    st.caption("Thick blue = Active wait")
                    st.caption("Dashed red = Deadlock · Gray = Satisfied / Other")

def _sync_timeline_df(events: List[EventRecord]) -> pd.DataFrame:
    sync_types = {"SYNC_WAIT", "JOB_UNBLOCKED_SYNC", "DEADLOCK_DETECTED"}
    rows = []
    for e in events:
        if e.manager != "Parallel":
            continue
        if e.event_type in sync_types or e.action in {"ACQUIRE", "RELEASE", "INC"}:
            rows.append({
                "timestamp": float(e.timestamp),
                "entity_id": e.entity_id,
                "event_type": e.event_type,
                "action": e.action,
                "outcome": e.outcome,
                "message": e.explanatory_message,
            })
    return pd.DataFrame(rows)


def is_parallel_enabled(snapshot: Snapshot) -> bool:
    return bool(snapshot.config.parallel.parallel_run)


def render_parallel_warning(snapshot: Snapshot) -> None:
    if not is_parallel_enabled(snapshot):
        st.warning("Parallel mode is off. Enable it in the sidebar to run parallel simulation and view metrics.")
        return
    controller = st.session_state.get("controller")
    par_mgr = controller.engine.get_manager("Parallel") if controller and hasattr(controller, "engine") else None
    if par_mgr and getattr(par_mgr, "deadlock_info", {}).get("detected"):
        involved = ", ".join(par_mgr.deadlock_info.get("involved_jobs", []))
        st.error(f"Deadlock detected among blocked parallel jobs: {involved}")


def _build_dependency_graph(par_mgr) -> str:
    """Graphviz DOT text for task dependencies matching topology_dot's style."""
    deadlocked_jobs = set(getattr(par_mgr, "deadlock_info", {}).get("involved_jobs", []))
    job_order = getattr(par_mgr, "job_order", list(par_mgr.jobs.keys()))
    active_states = {"RUNNING", "BLOCKED", "WAITING"}

    lines = [
        "digraph dependencies {",
        "  rankdir=LR;",
        '  node [shape=circle, style=filled, fillcolor="#e8f0fb"];',
    ]

    for jid in job_order:
        job = par_mgr.jobs[jid]
        state_val = job.state.value if hasattr(job.state, "value") else str(job.state)
        state_upper = state_val.upper()
        highlighted = (state_upper in active_states) or (jid in deadlocked_jobs)
        fill = "#2a78d6" if highlighted else "#e8f0fb"
        font = "white" if highlighted else "black"
        lines.append(f'  "{jid}" [fillcolor="{fill}", fontcolor="{font}"];')

    for jid in job_order:
        job = par_mgr.jobs[jid]
        state_val = job.state.value if hasattr(job.state, "value") else str(job.state)
        state_upper = state_val.upper()

        for dep_id in job.dependencies:
            dep_job = par_mgr.jobs.get(dep_id)
            dep_state = (
                (dep_job.state.value if hasattr(dep_job.state, "value") else str(dep_job.state)).upper()
                if dep_job
                else "UNKNOWN"
            )
            is_deadlock = (jid in deadlocked_jobs) and (dep_id in deadlocked_jobs)
            is_satisfied = dep_state in {"COMPLETED", "TERMINATED", "DONE"}
            is_active_wait = not is_satisfied and (state_upper in {"BLOCKED", "WAITING", "READY"} or is_deadlock)

            label = f"{dep_state} -> {state_upper}"
            style = 'color="#555555"'
            if is_deadlock:
                style = 'style=dashed, color="#d03b3b"'
                label += " · DEADLOCK"
            elif is_active_wait:
                style = 'color="#2a78d6", penwidth=4'
                label += " · wait"
            elif is_satisfied:
                label += " · done"

            lines.append(f'  "{dep_id}" -> "{jid}" [label="{label}", {style}];')

    lines.append("}")
    return "\n".join(lines)


def _compute_sequential_t1(controller, par_mgr, snapshot: Snapshot) -> float:
    """Computes and caches T1 once per run_id using a sequential RealController run."""
    if not par_mgr or not getattr(par_mgr, "jobs", None):
        return 0.0

    # If already explicitly set on par_mgr and cached for this run_id, reuse it
    cache_key = f"seq_t1_{snapshot.run_id}"
    if cache_key in st.session_state:
        t1 = float(st.session_state[cache_key])
        par_mgr.sequential_time_t1 = t1
        return t1

    if not controller or not getattr(controller, "current_config", None):
        return float(par_mgr.sequential_time_t1 or 0.0)

    from src.core.controller import RealController
    from src.core.controller_api import RunStatus

    base_cfg = copy.deepcopy(controller.current_config)
    seq_parallel = replace(base_cfg.parallel, parallel_run=False)
    seq_cfg = replace(base_cfg, parallel=seq_parallel)

    seq_ctrl = RealController()
    seq_ctrl.load(seq_cfg)

    max_ticks = 1000
    ticks = 0
    while seq_ctrl.status != RunStatus.FINISHED and ticks < max_ticks:
        if not seq_ctrl.engine.event_queue and all(
            getattr(m, "is_idle", lambda: True)() for m in seq_ctrl.engine.managers.values()
        ):
            break
        seq_ctrl.step()
        ticks += 1

    t1 = float(seq_ctrl.engine.clock)
    st.session_state[cache_key] = t1
    par_mgr.sequential_time_t1 = t1
    return t1


def _make_t1_provider(controller, par_mgr, snapshot: Snapshot):
    """Returns a cached T1 provider callback for the current run_id."""
    cache_key = f"seq_t1_{snapshot.run_id}"

    def _provider() -> float:
        if cache_key in st.session_state:
            return float(st.session_state[cache_key])
        if not controller or not getattr(controller, "current_config", None):
            return 0.0

        from src.core.controller import RealController
        from src.core.controller_api import RunStatus

        base_cfg = copy.deepcopy(controller.current_config)
        seq_parallel = replace(base_cfg.parallel, parallel_run=False)
        seq_cfg = replace(base_cfg, parallel=seq_parallel)

        seq_ctrl = RealController()
        seq_ctrl.load(seq_cfg)

        max_ticks = 1000
        ticks = 0
        while seq_ctrl.status != RunStatus.FINISHED and ticks < max_ticks:
            if not seq_ctrl.engine.event_queue and all(
                getattr(m, "is_idle", lambda: True)() for m in seq_ctrl.engine.managers.values()
            ):
                break
            seq_ctrl.step()
            ticks += 1

        t1 = float(seq_ctrl.engine.clock)
        st.session_state[cache_key] = t1
        return t1

    return _provider

def _core_utilization_df(par_mgr, snapshot: Snapshot) -> pd.DataFrame:
    """Builds per-core utilization (%) and tick breakdown from ParallelManager state."""
    mgr_metrics = par_mgr.metrics() if hasattr(par_mgr, "metrics") else {}
    horizon = max(1.0, float(mgr_metrics.get("parallel_time_tp") or snapshot.tick or 1))

    rows = []
    for core in sorted(par_mgr.cores, key=lambda c: c.core_id):
        exec_ticks = float(getattr(core, "execution_time", 0))
        idle_ticks = float(getattr(core, "idle_time", 0))
        overhead_ticks = float(getattr(core, "overhead_time", 0))

        # Use manager's reported core_{id}_util when available, clamped to [0, 100]
        reported_util = mgr_metrics.get(f"core_{core.core_id}_util")
        if reported_util is not None:
            util_pct = max(0.0, min(100.0, float(reported_util)))
        else:
            util_pct = max(0.0, min(100.0, (exec_ticks / horizon) * 100.0))

        idle_pct = max(0.0, min(100.0, (idle_ticks / horizon) * 100.0))
        overhead_pct = max(0.0, min(100.0, (overhead_ticks / horizon) * 100.0))

        rows.append({
            "core_id": core.core_id,
            "core": f"Core {core.core_id}",
            "utilization_pct": round(util_pct, 2),
            "overhead_pct": round(overhead_pct, 2),
            "idle_pct": round(idle_pct, 2),
            "busy_ticks": int(exec_ticks),
            "overhead_ticks": int(overhead_ticks),
            "idle_ticks": int(idle_ticks),
            "completed_jobs": int(getattr(core, "completed_jobs", 0)),
        })

    return pd.DataFrame(rows)


VIEW = ManagerView(
    name="Parallel",
    manager="Parallel",
    regions=("Multicore Gantt Chart", "Synchronization Timeline", "Task Dependency Graph"),
    describe_config=describe_config,
    render_sidebar=render_parallel_settings,
    render_content=render_parallel_content,
    render_warning=render_parallel_warning,
    show_metrics=is_parallel_enabled,
    test_files=("tests/test_parallel_manager.py"),
)

