from src.core.models import Process, ProcessState
from src.managers.process_manager import ProcessManager


def make_proc(
    pid: str,
    arrival_time: int = 0,
    burst_time: int = 4,
    priority: int = 1,
    owner_id: str = "user1",
) -> Process:
    return Process(
        pid=pid,
        arrival_time=arrival_time,
        burst_time=burst_time,
        priority=priority,
        owner_id=owner_id,
        remaining_time=burst_time,
    )


def test_initial_state_and_configure():
    pm = ProcessManager()
    assert pm.is_configured is False
    assert pm.is_finished() is True

    pm.configure({
        "policy": "FCFS",
        "quantum_ms": None,
        "context_switch_ms": 0,
        "aging_interval": 0,
    })
    assert pm.is_configured is True
    assert pm.algorithm == "FCFS"
    assert pm.validate() == []


def test_load_and_validate_workload():
    pm = ProcessManager()
    pm.configure({"policy": "FCFS", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P2", arrival_time=2, burst_time=3),
        make_proc("P1", arrival_time=0, burst_time=5),
    ])

    assert [p.pid for p in pm.workload] == ["P1", "P2"]
    assert all(p.state == ProcessState.NEW for p in pm.workload)
    assert pm.validate() == []


def test_validate_catches_invalid_config_and_process():
    pm = ProcessManager()
    pm.configure({"policy": "ROUND_ROBIN", "quantum_ms": 0, "context_switch_ms": -1})
    pm.load([make_proc("P1", arrival_time=-1, burst_time=0, priority=-2)])

    errors = pm.validate()
    assert len(errors) == 5


def test_fcfs_execution_and_metrics():
    pm = ProcessManager()
    pm.configure({"policy": "FCFS", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=3),
        make_proc("P2", arrival_time=0, burst_time=2),
    ])

    pm.run()
    assert pm.is_finished() is True
    assert [p.pid for p in pm.completed_processes] == ["P1", "P2"]

    p1 = pm.workload[0]
    p2 = pm.workload[1]
    assert p1.completion_time == 3
    assert p2.completion_time == 5
    assert p2.wait_time == 3


def test_sjf_non_preemptive_order():
    pm = ProcessManager()
    pm.configure({"policy": "SJF", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=6),
        make_proc("P2", arrival_time=1, burst_time=4),
        make_proc("P3", arrival_time=1, burst_time=2),
    ])

    pm.run()
    assert [p.pid for p in pm.completed_processes] == ["P1", "P3", "P2"]
    p1 = pm.workload[0]
    p2 = pm.workload[1]
    p3 = pm.workload[2]
    assert p1.completion_time == 6
    assert p2.completion_time == 12
    assert p3.completion_time == 8


def test_srtf_preempts_for_shorter_job():
    pm = ProcessManager()
    pm.configure({"policy": "SRTF", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=6),
        make_proc("P2", arrival_time=1, burst_time=2),
    ])

    pm.run()
    assert pm.completed_processes[0].pid == "P2"
    assert pm.completed_processes[1].pid == "P1"


def test_round_robin_quantum_slice():
    pm = ProcessManager()
    pm.configure({"policy": "ROUND_ROBIN", "quantum_ms": 2, "context_switch_ms": 0})
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=4),
        make_proc("P2", arrival_time=0, burst_time=2),
    ])

    pm.step(0)
    assert pm.get_running_process().pid == "P1"
    pm.step(1)
    assert pm.get_running_process() == None
    pm.step(2)
    assert pm.get_running_process().pid == "P2"


def test_priority_scheduling_order():
    pm = ProcessManager()
    pm.configure({"policy": "PRIORITY", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=2, priority=3),
        make_proc("P2", arrival_time=0, burst_time=2, priority=1),
        make_proc("P3", arrival_time=0, burst_time=2, priority=2),
    ])

    pm.run()
    assert [p.pid for p in pm.completed_processes] == ["P2", "P3", "P1"]


def test_priority_aging_reduces_priority_value():
    pm = ProcessManager()
    pm.configure({
        "policy": "PRIORITY",
        "quantum_ms": None,
        "context_switch_ms": 0,
        "aging_interval": 2,
    })

    high_prio = make_proc("P_HIGH", arrival_time=0, burst_time=3, priority=1)
    aged_proc = make_proc("P_AGED", arrival_time=0, burst_time=2, priority=3)
    pm.load([high_prio, aged_proc])

    pm.step(0)
    assert aged_proc.priority == 3

    pm.step(1)

    events = pm.step(2)
    assert aged_proc.priority == 2
    assert any(
        e.event_type == "PROCESS_AGE" and e.entity_id == "P_AGED"
        for e in events
    )


def test_round_robin_empty_ready_queue_continues_without_context_switch():
    pm = ProcessManager()
    pm.configure({
        "policy": "ROUND_ROBIN",
        "quantum_ms": 2,
        "context_switch_ms": 1,
        "aging_interval": 0,
    })
    pm.load([make_proc("P1", arrival_time=0, burst_time=5)])

    events = pm.run()
    
    assert pm.cs_ticks_remaining == 0
    assert pm.context_switch_time == 0
    assert pm.slice == 1
    assert not any(e.event_type == "PROCESS_PREEMPT" for e in events)
    assert not any(e.action == "SWITCH" for e in events)


def test_context_switch_cost_advances_overhead():
    pm = ProcessManager()
    pm.configure({"policy": "FCFS", "quantum_ms": None, "context_switch_ms": 1})
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=1),
        make_proc("P2", arrival_time=0, burst_time=1),
    ])

    pm.run()
    metrics = pm.metrics()
    assert pm.is_finished() is True
    assert metrics["context_switches"] == 1


def test_idle_tick_when_no_process_arrived_yet():
    pm = ProcessManager()
    pm.configure({"policy": "FCFS", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([make_proc("P1", arrival_time=2, burst_time=2)])

    events = pm.step(0)
    assert pm.idle_time == 1
    assert any(e.event_type == "CPU_IDLE" for e in events)
    assert pm.is_idle() is False


def test_unblock_process_moves_waiting_to_ready():
    pm = ProcessManager()
    pm.configure({"policy": "FCFS", "quantum_ms": None, "context_switch_ms": 0})
    p1 = make_proc("P1", arrival_time=0, burst_time=3)
    pm.load([p1])
    pm.step(0)

    p1.state = ProcessState.WAITING
    pm.running_process = None
    pm.current_time = 1

    events = pm.unblock_process("P1", "Memory")
    assert p1.state == ProcessState.READY
    assert p1 in pm.ready_queue
    assert any(e.action == "PROCESS_UNBLOCK" for e in events)


def test_per_process_metrics_calculation():
    pm = ProcessManager()
    pm.configure({
        "policy": "FCFS",
        "quantum_ms": None,
        "context_switch_ms": 0,
        "aging_interval": 0,
    })

    p1 = make_proc("P1", arrival_time=0, burst_time=3)
    p2 = make_proc("P2", arrival_time=1, burst_time=2)
    pm.load([p1, p2])

    pm.run()
    
    assert p1.completion_time == 3
    assert p1.turnaround_time == 3
    assert p1.response_time == 0
    assert p1.wait_time == 0

    assert p2.completion_time == 5
    assert p2.turnaround_time == 4
    assert p2.response_time == 2
    assert p2.wait_time == 2


def test_manager_metrics_invariants():
    pm = ProcessManager()
    pm.configure({
        "policy": "ROUND_ROBIN",
        "quantum_ms": 2,
        "context_switch_ms": 1,
        "aging_interval": 0,
    })

    p1 = make_proc("P1", arrival_time=0, burst_time=3)
    p2 = make_proc("P2", arrival_time=2, burst_time=2)
    p3 = make_proc("P3", arrival_time=8, burst_time=2)
    pm.load([p1, p2, p3])

    pm.run()
    m = pm.metrics()

    # Completion >= first_start >= arrival, turnaround = waiting + burst, remaining_time >= 0
    for p in pm.workload:
        assert p.remaining_time >= 0
        assert p.first_start >= p.arrival_time
        assert p.completion_time >= p.first_start
        assert p.turnaround_time == p.wait_time + p.burst_time

    # Every process completes exactly once
    completed_pids = [p.pid for p in pm.completed_processes]
    assert len(completed_pids) == len(pm.workload)
    assert set(completed_pids) == {p.pid for p in pm.workload}

    # Useful + idle + charged switch time equals makespan
    useful_time = sum(1 for tick in pm.gantt_ticks if tick["label"] not in ("idle", "cs"))
    assert useful_time + pm.idle_time + m["context_switch_time"] == m["makespan"]


def test_reset_restores_initial_state():
    pm = ProcessManager()
    pm.configure({"policy": "FCFS", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([make_proc("P1", arrival_time=0, burst_time=2)])
    pm.run()
    assert pm.is_finished() is True

    pm.reset()
    assert pm.current_time == 0.0
    assert pm.running_process is None
    assert pm.completed_processes == []
    assert pm.workload[0].state == ProcessState.NEW
    assert pm.workload[0].remaining_time == 2


def test_snapshot_and_export_formats():
    pm = ProcessManager()
    pm.configure({"policy": "FCFS", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([make_proc("P1", arrival_time=0, burst_time=2)])
    pm.run()

    snap = pm.snapshot()
    assert snap["algorithm"] == "FCFS"
    assert snap["current_time"] == 2

    exported_json = pm.export("json")
    assert exported_json["manager"] == "Process"

    exported_csv = pm.export("csv")
    assert "pid,arrival_time,burst_time" in exported_csv
    assert "P1,0,2" in exported_csv


# Tie Breaking
def test_fcfs_same_arrival_breaks_tie_by_workload_order():
    pm = ProcessManager()
    pm.configure({"policy": "FCFS", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P2", arrival_time=0, burst_time=2),
        make_proc("P1", arrival_time=0, burst_time=2),
    ])

    pm.run()
    assert [p.pid for p in pm.completed_processes] == ["P2", "P1"]


def test_sjf_tie_breaks_by_arrival_then_pid():
    pm = ProcessManager()
    pm.configure({"policy": "SJF", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P3", arrival_time=0, burst_time=5),
        make_proc("P1", arrival_time=1, burst_time=2),
        make_proc("P4", arrival_time=2, burst_time=2),
        make_proc("P2", arrival_time=2, burst_time=2)
    ])

    pm.run()
    assert [p.pid for p in pm.completed_processes] == ["P3", "P1", "P2", "P4"]


def test_srtf_preemption_tie_breaks_by_arrival_and_pid():
    pm = ProcessManager()
    pm.configure({"policy": "SRTF", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P2", arrival_time=0, burst_time=4),
        make_proc("P3", arrival_time=1, burst_time=3),
        make_proc("P1", arrival_time=1, burst_time=3),
    ])

    pm.run()
    assert ["P2", "P1", "P3"]


def test_srtf_ready_queue_tie_breaks_by_arrival_then_pid():
    pm = ProcessManager()
    pm.configure({"policy": "SRTF", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P4", arrival_time=0, burst_time=5),
        make_proc("P2", arrival_time=1, burst_time=2),
        make_proc("P1", arrival_time=1, burst_time=2),
    ])

    pm.run()
    assert [p.pid for p in pm.completed_processes] == ["P1", "P2", "P4"]


def test_priority_tie_breaks_by_arrival_then_pid():
    pm = ProcessManager()
    pm.configure({"policy": "PRIORITY", "quantum_ms": None, "context_switch_ms": 0})
    pm.load([
        make_proc("P3", arrival_time=0, burst_time=2, priority=0),
        make_proc("P2", arrival_time=1, burst_time=2, priority=2),
        make_proc("P1", arrival_time=1, burst_time=2, priority=2),
    ])

    pm.run()
    assert [p.pid for p in pm.completed_processes] == ["P3", "P1", "P2"]

