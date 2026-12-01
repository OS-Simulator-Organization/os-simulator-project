"""Integrated acceptance scenario (spec 9.1): one scripted run from data/integrated_scenario.json
that makes all six managers interact, sequentially or on several cores. Expected values were
traced from the script in the JSON file."""

from src.core.controller import RealController
from src.core.controller_api import ParallelConfig, RunStatus
from src.dashboard.config_sidebar import load_integrated_scenario

TWO_CORES = ParallelConfig(num_cores=2, parallel_run=True)


def run_integrated(parallel=ParallelConfig()):
    controller = RealController()
    controller.load(load_integrated_scenario(parallel=parallel))
    events = controller.run().events
    return controller, events


def find(events, manager, event_type, entity=None):
    found = []
    for e in events:
        if e.manager == manager and e.event_type == event_type:
            if entity is None or e.entity_id == entity:
                found.append(e)
    return found


def test_integrated_scenario_is_valid_and_finishes():
    config = load_integrated_scenario()
    assert config.validate() == []
    controller, _ = run_integrated()
    assert controller.status is RunStatus.FINISHED
    assert controller.snapshot().tick == 32


def test_users_authenticate():
    _, events = run_integrated()
    logged_in = [e.entity_id for e in find(events, "Security", "LOGIN_SUCCESS")]
    assert logged_in == ["u_alice", "u_guest", "u_admin"]


def test_processes_compete_for_cpu():
    _, events = run_integrated()
    dispatched = [e.entity_id for e in find(events, "Process", "PROCESS_DISPATCH")]
    assert dispatched[:4] == ["P1", "P2", "P3", "P2"]
    assert len(find(events, "Process", "PROCESS_TERMINATE")) == 4


def test_page_fault_blocks_and_unblocks_process():
    controller, events = run_integrated()
    assert find(events, "Memory", "PAGE_FAULT", "P1")[0].timestamp == 0
    assert find(events, "Memory", "PAGE_FAULT_RESOLVED", "P1")[0].timestamp == 2
    assert controller.snapshot().metrics["Memory"]["page_faults"].value == 4


def test_authorized_file_access_and_denied_write():
    controller, events = run_integrated()
    assert find(events, "File", "FILE_READ_SUCCESS", "P2")[0].timestamp == 1
    assert find(events, "File", "FILE_WRITE_SUCCESS", "P2")[0].timestamp == 4

    denied = find(events, "Security", "ACCESS_DENIED", "u_guest")
    assert len(denied) == 1
    assert denied[0].timestamp == 9
    # The denied write did not change the file: it still holds P2's 11-byte write
    tree = controller.engine.get_manager("File").snapshot()["file_tree"]
    assert tree["children"]["report.txt"]["size"] == 11


def test_device_request_blocks_and_device_failure_releases_process():
    controller, events = run_integrated()
    assert find(events, "Device", "DEVICE_BLOCKED", "P2")[0].timestamp == 8
    assert find(events, "Device", "DEVICE_FAILED", "DISK_1")[0].timestamp == 9

    released = find(events, "Device", "DEVICE_COMPLETED", "P2")[0]
    assert (released.timestamp, released.outcome) == (9, "FAILED")
    assert find(events, "Process", "PROCESS_REQUEUE", "P2")

    assert find(events, "Device", "DEVICE_RECOVERED", "DISK_1")[0].timestamp == 11
    completed = find(events, "Device", "DEVICE_COMPLETED", "P1")[0]
    assert (completed.timestamp, completed.outcome) == (13, "SUCCESS")
    assert controller.snapshot().metrics["Device"]["device_failures"].value == 1


def test_packets_reroute_around_failed_link_and_one_is_dropped():
    _, events = run_integrated()
    assert find(events, "Network", "LINK_FAILED", "NodeB-NodeC")[0].timestamp == 6
    assert find(events, "Network", "LINK_RECOVERED", "NodeB-NodeC")[0].timestamp == 10

    routes = {}
    for e in find(events, "Network", "PACKET_DELIVERED"):
        routes[e.entity_id] = e.explanatory_message
    assert "NodeA -> NodeB -> NodeC" in routes["PKT-1"]   # before the failure
    assert "NodeA -> NodeD -> NodeC" in routes["PKT-2"]   # rerouted while NodeB-NodeC is down
    assert "NodeB -> NodeA -> NodeD -> NodeC" in routes["PKT-3"]
    assert "NodeA -> NodeB -> NodeC" in routes["PKT-4"]   # after recovery

    # PKT-5 has a TTL of 1 but its route needs 2 hops
    assert find(events, "Network", "PACKET_EXPIRED", "PKT-5")[0].timestamp == 3


def test_events_share_the_run_correlation_id():
    controller, events = run_integrated()
    managers = set()
    for e in events:
        assert e.correlation_id == controller.run_id
        managers.add(e.manager)
    assert {"Process", "Memory", "File", "Security", "Device", "Network"} <= managers


def test_final_statistics_from_all_managers():
    controller, _ = run_integrated()
    metrics = controller.snapshot().metrics
    assert metrics["Process"]["completed_processes"].value == 4
    assert metrics["File"]["writes_count"].value == 1
    assert metrics["Security"]["denied_accesses"].value == 1
    assert metrics["Device"]["completed_requests"].value == 2
    assert metrics["Network"]["delivered_packets"].value == 4
    assert metrics["Network"]["dropped_packets"].value == 1


def test_integrated_scenario_is_reproducible():
    _, first = run_integrated()
    _, second = run_integrated()
    first_rows = [(e.timestamp, e.manager, e.event_type, e.entity_id, e.outcome) for e in first]
    second_rows = [(e.timestamp, e.manager, e.event_type, e.entity_id, e.outcome) for e in second]
    assert first_rows == second_rows


def test_reset_replays_the_same_run():
    controller, first = run_integrated()
    controller.reset()
    second = controller.run().events
    assert len(first) == len(second)


def test_same_scenario_runs_on_two_cores():
    controller, events = run_integrated(TWO_CORES)
    assert controller.status is RunStatus.FINISHED
    assert controller.snapshot().metrics["Parallel"]["parallel_time_tp"].value == 18

    # Every cross-manager step still happens on two cores
    assert len(find(events, "Security", "LOGIN_SUCCESS")) == 3
    assert find(events, "Memory", "PAGE_FAULT")
    assert find(events, "File", "FILE_WRITE_SUCCESS", "P2")
    assert len(find(events, "Security", "ACCESS_DENIED", "u_guest")) == 1
    assert find(events, "Device", "DEVICE_FAILED", "DISK_1")
    outcomes = [e.outcome for e in find(events, "Device", "DEVICE_COMPLETED")]
    assert outcomes == ["FAILED", "SUCCESS"]
    assert find(events, "Network", "PACKET_EXPIRED", "PKT-5")
    assert len(find(events, "Parallel", "JOB_COMPLETED")) == 4


def test_two_cores_are_faster_than_sequential():
    sequential, _ = run_integrated()
    parallel, _ = run_integrated(TWO_CORES)
    t1 = sequential.snapshot().tick
    tp = parallel.snapshot().metrics["Parallel"]["parallel_time_tp"].value
    assert (t1, tp) == (32, 18)
    assert round(t1 / tp, 2) == 1.78   # speedup T1/Tp
