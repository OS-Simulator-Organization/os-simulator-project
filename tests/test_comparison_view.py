from pathlib import Path

from streamlit.testing.v1 import AppTest

from src.core.controller_api import ProcessConfig, MemoryConfig, RunConfig
from src.dashboard.views.comparison import (DISK_EXAMPLE, NETWORK_EXAMPLE, compare_disk_policies,
                                            compare_network_policies, compare_replacement_policies,
                                            network_delivery_table, side_by_side)

ENTRYPOINT = Path(__file__).parent.parent / "streamlit_app.py"

# Pages 1 2 3 1 4 1 (256-byte pages) with 3 frames, worked by hand:
#   FIFO: F F F H F(evicts 1) F(evicts 2)  -> 5 faults, 1 hit, 2 evictions
#   LRU:  F F F H F(evicts 2) H            -> 4 faults, 2 hits, 1 eviction
LOCALITY = RunConfig(
    scenario_id="custom",
    process=ProcessConfig(
        custom_workload=[
            {"pid": "P1", "arrival_time": 0, "burst_time": 20, "priority": 1}
        ]
    ),
    memory=MemoryConfig(
        page_size=256,
        total_frames=3,
        fault_latency=0,
        trace=[256, 512, 768, 256, 1024, 256]))


def by_policy(config: RunConfig) -> dict:
    return {row["policy"]: row for row in compare_replacement_policies(config)}


def test_fifo_and_lru_match_the_hand_calculation():
    rows = by_policy(LOCALITY)
    assert (rows["FIFO"]["Faults"], rows["FIFO"]["Hits"], rows["FIFO"]["Evictions"]) == (5, 1, 2)
    assert (rows["LRU"]["Faults"], rows["LRU"]["Hits"], rows["LRU"]["Evictions"]) == (4, 2, 1)


def test_both_policies_see_the_same_references():
    rows = by_policy(LOCALITY)
    assert rows["FIFO"]["References"] == rows["LRU"]["References"] == 6


def test_comparison_is_reproducible():
    assert compare_replacement_policies(LOCALITY) == compare_replacement_policies(LOCALITY)


def test_baseline_without_custom_traces_uses_the_baseline_trace():
    rows = by_policy(RunConfig())
    assert rows["FIFO"]["References"] == rows["LRU"]["References"] == 4


def test_side_by_side_has_a_column_per_policy():
    table = side_by_side(compare_replacement_policies(LOCALITY))
    assert table[2] == {"metric": "Faults", "FIFO": 5, "LRU": 4}


def test_comparison_tab_runs_and_shows_table_and_chart():
    app = AppTest.from_file(str(ENTRYPOINT), default_timeout=30).run()
    app.button(key="run-memory-comparison").click().run()
    assert not app.exception
    assert [r["policy"] for r in app.session_state["memory-comparison"]] == ["FIFO", "LRU"]
    assert app.get("vega_lite_chart")


def test_disk_policies_match_the_hand_calculation():
    # Head starts at 0; 100 is serviced first while 180, 90, 120 queue.
    rows = {row["policy"]: row for row in compare_disk_policies(DISK_EXAMPLE)}
    assert {p: rows[p]["Total head movement (cylinders)"] for p in rows} == {"FCFS": 300, "SSTF": 200, "SCAN": 270}
    assert rows["SSTF"]["Head order (cylinders)"] == "100 → 90 → 120 → 180"
    assert rows["SCAN"]["Head order (cylinders)"] == "100 → 120 → 180 → 90"


def test_priority_queueing_sends_low_priority_numbers_first():
    # K1..K4 have priorities 0, 3, 1, 2 and all wait on the same route.
    table = {row["packet"]: row for row in network_delivery_table(compare_network_policies(NETWORK_EXAMPLE))}
    assert [table[p]["FIFO delivered at (ms)"] for p in ("K1", "K2", "K3", "K4")] == [0, 1, 2, 3]
    assert [table[p]["PRIORITY delivered at (ms)"] for p in ("K1", "K2", "K3", "K4")] == [0, 3, 1, 2]


def test_comparison_tab_runs_disk_and_network_comparisons():
    app = AppTest.from_file(str(ENTRYPOINT), default_timeout=60).run()
    app.button(key="run-disk-comparison").click().run()
    app.button(key="run-network-comparison").click().run()
    assert not app.exception
    assert [r["policy"] for r in app.session_state["disk-comparison"]] == ["FCFS", "SSTF", "SCAN"]
    assert [r["policy"] for r in app.session_state["network-comparison"]] == ["FIFO", "PRIORITY"]
