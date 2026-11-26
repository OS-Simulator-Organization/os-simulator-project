import altair as alt
import pandas as pd
import streamlit as st
from src.core.controller_api import RunConfig, RunStatus, Snapshot
from src.dashboard.config_sidebar import render_memory_settings
from src.dashboard.manager_view import ManagerView
from src.dashboard.memory_history import memory_history
from src.dashboard.run_controls import render_run_controls

HISTORY = "memory-history"

PAGE_COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
FREE_COLOR = "#d5d5d0"
HIT_COLOR = "#1baf7a"
FAULT_COLOR = "#e34948"

def _get_val(metrics_dict: dict, key: str) -> int:
    """Helper to safely extract metric values whether they are ints or Metric objects."""
    val = metrics_dict.get(key, 0)
    if hasattr(val, "value"):
        return int(val.value)
    return int(val) if val is not None else 0

def describe_config(config: RunConfig) -> str:
    mem = config.memory
    return f"Algorithm: {mem.algorithm.value} · Page size: {mem.page_size} bytes · Frames: {mem.total_frames} · Fault latency: {mem.fault_latency} ticks"


def render_memory_content(snapshot: Snapshot) -> None:
    controller = st.session_state.get("controller")
    mem_mgr = None
    if controller and hasattr(controller, "engine"):
        mem_mgr = controller.engine.get_manager("Memory")
    else:
        st.warning("Controller not initialized.")
    
    # Simulation Execution Controls (matching process view style)
    if controller and hasattr(controller, "engine"):
        render_run_controls(controller, snapshot, prefix="memory")

    # Pull memory manager snapshot state
    mgr_state = mem_mgr.snapshot() if mem_mgr and hasattr(mem_mgr, "snapshot") else {}

    # Region 1: Live Operational Metrics
    memory_metrics = snapshot.metrics.get("Memory", {})

    m1, m2, m3, m4 = st.columns(4)
    hits = _get_val(memory_metrics, "page_hits")
    faults = _get_val(memory_metrics, "page_faults")
    evicts = _get_val(memory_metrics, "eviction_count")
    cost = _get_val(memory_metrics, "total_cost")

    m1.metric("Page Hits", hits)
    m2.metric("Page Faults", faults)
    m3.metric("Page Evictions", evicts)
    m4.metric("Total Cost", cost)

    st.divider()


    st.divider()


    # Region 1: Physical Frames Table
    with st.container(border=True):
        st.markdown("**Physical Frames**")
        frames_data = mgr_state.get("frames", [])
        if frames_data:
            df_frames = pd.DataFrame(frames_data)
            st.dataframe(df_frames, hide_index=True)
            st.download_button("Download frames (CSV)", mem_mgr.export("csv"), "memory_frames.csv", "text/csv",
                               key="memory-frames-csv")
        else:
            st.caption("No physical frames allocated yet.")

    # Region 2: Page Tables, Fault Latencies, and Trace Pointers
    col1, col2 = st.columns(2)
    
    with col1:
        with st.container(border=True):
            st.markdown("**Page Table**")
            page_table = mgr_state.get("page_table", {})
            if page_table:
                pt_df = pd.DataFrame(list(page_table.items()), columns=["Virtual Page", "Physical Frame"])
                st.dataframe(pt_df, hide_index=True)
            else:
                st.caption("Page table not initialized.")

    with col2:
        with st.container(border=True):
            st.markdown("**Fault Latencies & Trace Progress**")
            fault_latencies = mgr_state.get("fault_latencies", {})

            trace = mgr_state.get("trace", [])
            trace_pointer = mgr_state.get("trace_pointer", None)
            
            st.markdown("##### Active Fault Penalties")
            if fault_latencies:
                fl_df = pd.DataFrame(list(fault_latencies.items()), columns=["Process ID", "Remaining Ticks"])
                st.dataframe(fl_df, hide_index=True)
            else:
                st.caption("No active page fault latencies.")

            st.markdown("##### Trace")
            if trace:

                st.markdown(trace)
                if trace_pointer < len(trace):
                    st.markdown(f"Current Pointer: Index {trace_pointer} -> {trace[trace_pointer]}")
                else:
                    st.markdown(f"Current Pointer: End of trace")
    
            else:
                st.caption("No trace intialized")

    
    history = _history(snapshot)

    # Region 3: Frame occupancy over time
    with st.container(border=True):
        st.markdown("**Frame occupancy over time**")
        if history["frames"]:
            frames = pd.DataFrame(history["frames"])
            st.altair_chart(occupancy_chart(frames), width="stretch")
            st.caption("Each cell is one frame at one tick, labeled with its page number. Grey cells are free.")
            with st.expander("Data table: frame occupancy"):
                st.dataframe(frames, hide_index=True)
            st.markdown("##### Evictions")
            if history["evictions"]:
                st.dataframe(history["evictions"], hide_index=True)
            else:
                st.caption("No pages evicted yet.")
        else:
            st.caption("No ticks run yet. Press Step or Run.")

    # Region 4: Hit/fault timeline
    with st.container(border=True):
        st.markdown("**Page hits and faults over time**")
        if history["accesses"]:
            accesses = pd.DataFrame(history["accesses"])
            st.altair_chart(access_chart(accesses), width="stretch")
            with st.expander("Data table: hits and faults"):
                st.dataframe(accesses, hide_index=True)
        else:
            st.caption("No memory references yet.")


def _history(snapshot: Snapshot) -> dict:
    """Replays the loaded run up to the current tick, reusing the last replay while the tick hasn't changed."""
    if snapshot.status is RunStatus.NOT_LOADED or snapshot.tick == 0:
        return {"frames": [], "accesses": [], "evictions": []}
    key = (snapshot.run_id, snapshot.tick)
    cached = st.session_state.get(HISTORY)
    if cached is None or cached[0] != key:
        cached = (key, memory_history(snapshot.config, snapshot.tick))
        st.session_state[HISTORY] = cached
    return cached[1]


def occupancy_chart(frames: pd.DataFrame) -> alt.LayerChart:
    unique_contents = sorted(c for c in frames["contents"].unique() if c != "free")
    colors = PAGE_COLORS[:len(unique_contents)] if len(unique_contents) <= len(PAGE_COLORS) else [PAGE_COLORS[0]] * len(unique_contents)
    
    base = alt.Chart(frames).encode(
        x=alt.X("tick:O", title="Simulation time (ms)", axis=alt.Axis(labelAngle=0)),
        y=alt.Y("frame:O", title="Physical frame"),
    )
    
    cells = base.mark_rect(stroke="white", strokeWidth=1).encode(
        color=alt.Color("contents:N", title="Contents",
                        scale=alt.Scale(domain=[*unique_contents, "free"], range=[*colors, FREE_COLOR])),
        tooltip=[alt.Tooltip("tick:O", title="Tick (ms)"), alt.Tooltip("frame:O", title="Frame"),
                 alt.Tooltip("contents:N", title="Contents")],
    )
    
    text_labels = base.transform_filter(alt.datum.contents != "free").mark_text(fontSize=10, color="white").encode(
        text=alt.Text("page:Q", format="d"))
        
    return (cells + text_labels).properties(title="Frame occupancy over time (label = page number)")


def access_chart(accesses: pd.DataFrame) -> alt.Chart:
    return alt.Chart(accesses).mark_point(size=90, filled=True).encode(
        x=alt.X("tick:Q", title="Simulation time (ms)", axis=alt.Axis(tickMinStep=1)),
        y=alt.Y("result:N", title="Reference result", sort=["Hit", "Fault"]),
        color=alt.Color("result:N", title="Result", scale=alt.Scale(domain=["Hit", "Fault"], range=[HIT_COLOR, FAULT_COLOR])),
        shape=alt.Shape("result:N", scale=alt.Scale(domain=["Hit", "Fault"], range=["circle", "cross"])),
        tooltip=[alt.Tooltip("tick:Q", title="Tick (ms)"), alt.Tooltip("result:N", title="Result")],
    ).properties(title="Page hits and faults over time", height=140)


VIEW = ManagerView(
    name="Memory",
    manager="Memory",
    regions=("Physical Frames", "Page Tables"),
    actions=("Dump stats",),
    describe_config=describe_config,
    render_sidebar=render_memory_settings,
    render_content=render_memory_content,
    test_files=("tests/test_memory_manager.py", "tests/test_memory_history.py", "tests/test_file_memory_integration.py"),
)