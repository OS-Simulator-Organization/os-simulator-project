from src.core.events import EventRecord
from src.core.models import JobState, Process
from src.managers.parallel_manager import ParallelManager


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
    pm = ParallelManager()
    assert pm.is_configured is False
    assert pm.is_finished() is True

    pm.configure({
        "num_cores": 2,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "FCFS",
    })
    assert pm.is_configured is True
    assert pm.num_cores == 2
    assert len(pm.cores) == 2
    assert pm.validate() == []


def test_load_and_validate_workload():
    pm = ParallelManager()
    pm.configure({"num_cores": 2, "distribution_policy": "GLOBAL_READY_QUEUE"})
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=3),
        make_proc("P2", arrival_time=1, burst_time=2),
    ])

    assert pm.job_order == ["J1", "J2"]
    assert all(j.state == JobState.NEW for j in pm.jobs.values())
    assert pm.validate() == []


def test_validate_catches_invalid_cores_and_policy():
    pm = ParallelManager()
    pm.configure({"num_cores": 3, "distribution_policy": "RANDOM_CORE"})

    errors = pm.validate()
    assert len(errors) == 2


def test_global_ready_queue_parallel_execution():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 2,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "FCFS",
        "sequential_time_t1": 6.0,
    })
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=3),
        make_proc("P2", arrival_time=0, burst_time=3),
    ])

    pm.run()
    assert pm.is_finished() is True
    assert pm.completed_job_ids == ["J1", "J2"]
    assert pm.jobs["J1"].completion_time == 3
    assert pm.jobs["J2"].completion_time == 3

    m = pm.metrics()
    assert m["parallel_time_tp"] == 3.0
    assert m["speedup"] == 2.0


def test_round_robin_distribution_assigns_local_queues():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 2,
        "distribution_policy": "ROUND_ROBIN",
        "processor_algorithm": "FCFS",
    })
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=2),
        make_proc("P2", arrival_time=0, burst_time=2),
    ])

    pm.step(0)
    assert pm.jobs["J1"].assigned_core == 0
    assert pm.jobs["J2"].assigned_core == 1


def test_sjf_selects_shorter_job_when_core_frees():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 1,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "SJF",
    })
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=4),
        make_proc("P2", arrival_time=1, burst_time=3),
        make_proc("P3", arrival_time=1, burst_time=1),
    ])

    pm.run()
    assert pm.completed_job_ids == ["J1", "J3", "J2"]


def test_srtf_preempts_running_job_for_shorter_arrival():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 1,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "SRTF",
    })
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=5),
        make_proc("P2", arrival_time=1, burst_time=2),
    ])

    events = pm.run()
    assert any(e.event_type == "JOB_PREEMPT" and e.entity_id == "J1" for e in events)
    assert pm.completed_job_ids == ["J2", "J1"]


def test_priority_scheduling_order():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 1,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "PRIORITY",
    })
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=2, priority=3),
        make_proc("P2", arrival_time=0, burst_time=2, priority=1),
        make_proc("P3", arrival_time=0, burst_time=2, priority=2),
    ])

    pm.run()
    assert pm.completed_job_ids == ["J2", "J3", "J1"]


def test_round_robin_quantum_expiration_requeues_job():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 1,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "ROUND_ROBIN",
        "quantum": 2,
    })
    pm.load([
        make_proc("P1", arrival_time=0, burst_time=3),
        make_proc("P2", arrival_time=0, burst_time=2),
    ])

    pm.step(0)
    assert pm.cores[0].current_job_id == "J1"
    events = pm.step(1)
    assert any(e.action == "QUANTUM_EXPIRED" and e.entity_id == "J1" for e in events)
    assert pm.jobs["J1"].state == JobState.READY


def test_block_and_unblock_job_lifecycle():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 1,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "FCFS",
    })
    p1 = make_proc("P1", arrival_time=0, burst_time=4)
    pm.load([p1])

    pm.step(0)
    assert pm.jobs["J1"].state == JobState.RUNNING

    block_evt = EventRecord(
        timestamp=1.0,
        manager="IO",
        event_type="IO_REQUEST",
        entity_id="P1",
        action="BLOCK",
        previous_state="RUNNING",
        new_state="WAITING",
        outcome="SUCCESS",
        explanatory_message="Waiting on disk",
    )
    pm.block_job(block_evt)
    assert pm.jobs["J1"].state == JobState.WAITING
    assert pm.cores[0].current_job_id is None

    unblock_events = pm.unblock_job(block_evt)
    assert pm.jobs["J1"].state == JobState.READY
    assert "J1" in pm.global_ready_queue
    assert any(e.event_type == "JOB_UNBLOCKED" for e in unblock_events)


def test_reset_restores_jobs_and_cores():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 2,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "FCFS",
    })
    pm.load([make_proc("P1", arrival_time=0, burst_time=2)])
    pm.run()
    assert pm.is_finished() is True

    pm.reset()
    assert pm.current_time == 0
    assert pm.completed_job_ids == []
    assert pm.jobs["J1"].state == JobState.NEW
    assert pm.jobs["J1"].remaining_time == 2
    assert pm.cores[0].execution_time == 0


def test_snapshot_and_export_contain_expected_keys():
    pm = ParallelManager()
    pm.configure({
        "num_cores": 2,
        "distribution_policy": "GLOBAL_READY_QUEUE",
        "processor_algorithm": "FCFS",
    })
    pm.load([make_proc("P1", arrival_time=0, burst_time=2)])
    pm.run()

    snap = pm.snapshot()
    assert snap["num_cores"] == 2
    assert len(snap["jobs"]) == 1

    exported = pm.export("json")
    assert "metrics" in exported
    assert "snapshot" in exported
    assert "gantt_chart_csv" in exported
    assert "0,0,2,J1" in exported["gantt_chart_csv"]