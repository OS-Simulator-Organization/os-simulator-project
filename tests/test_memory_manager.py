from src.core.models import Process, ProcessState
from src.managers.memory_manager import MemoryManager



def make_proc(
    pid: str = "P1",
    arrival_time: int = 0,
    burst_time: int = 4,
    priority: int = 1,
    owner_id: str = "user1",
) -> Process:
    return Process(
        pid=pid,
        owner_id=owner_id,
        arrival_time=arrival_time,
        burst_time=burst_time,
        priority=priority,
        remaining_time=burst_time,
        state=ProcessState.RUNNING
    )


def run_with_process(mm: MemoryManager, proc: Process, events_out=None, max_ticks: int = 1000):
    ticks = 0
    while not mm.is_finished():
        if ticks >= max_ticks:
            raise RuntimeError("Exceeded max_ticks; check process state and trace progress")
        step_events = mm.step(mm.current_time, proc)
        if events_out is not None:
            events_out.extend(step_events)
        mm.current_time += 1
        ticks += 1

def test_initial_state_and_configure():
    mm = MemoryManager()
    assert mm.is_configured is False
    assert mm.is_finished() is True
    assert mm.run() == []

    mm.configure({
        "algorithm": "FIFO",
        "page_size": 4096,
        "total_frames": 4,
        "fault_latency": 2,
    })
    assert mm.is_configured is True
    assert mm.algorithm == "FIFO"
    assert mm.page_size == 4096
    assert mm.total_frames == 4
    assert len(mm.frames) == 4
    assert mm.validate() == []


def test_configure_empty_raises_error():
    mm = MemoryManager()
    try:
        mm.configure({})
        assert False, "Expected ValueError for empty config"
    except ValueError:
        assert True


def test_validate_catches_invalid_config():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "INVALID",
        "page_size": 3000,
        "total_frames": 0,
        "fault_latency": 0,
    })

    errors = mm.validate()
    assert len(errors) == 3


def test_load_hex_and_decimal_trace():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 2,
        "fault_latency": 0,
    })
    mm.load(["0x0040", 16, "32"])

    assert mm.trace == [64, 16, 32]
    assert mm.trace_pointer == 0
    assert mm.is_finished() is False


def test_page_fault_and_page_hit_with_zero_latency():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 2,
        "fault_latency": 0,
    })
    mm.load([0, 4])
    proc = make_proc("P1")
    events = []

    run_with_process(mm, proc, events)

    assert mm.page_fault_count == 1
    assert mm.hit_count == 1
    assert mm.trace_pointer == 2
    assert any(e.event_type == "PAGE_FAULT" and e.entity_id == "P1" for e in events)
    assert any(e.event_type == "PAGE_HIT" and e.entity_id == "P1" for e in events)
    assert mm.is_finished() is True


def test_page_fault_blocks_and_resolves_with_latency():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 2,
        "fault_latency": 2,
    })
    mm.load([0])
    proc = make_proc("P1")
    events = []

    run_with_process(mm, proc, events)

    assert mm.page_fault_count == 1
    assert mm.fault_latencies == {}
    assert any(e.event_type == "PAGE_FAULT" for e in events)
    assert any(e.event_type == "PAGE_FAULT_RESOLVED" and e.timestamp == 2 for e in events)
    assert mm.is_finished() is True


def test_fifo_eviction_order():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "FIFO",
        "page_size": 10,
        "total_frames": 2,
        "fault_latency": 0,
    })

    mm.load([0, 10, 20, 30])
    proc = make_proc("P1")

    run_with_process(mm, proc)

    assert mm.eviction_count == 2
    assert 0 not in mm.page_table
    assert 1 not in mm.page_table
    assert 2 in mm.page_table
    assert 3 in mm.page_table
    assert mm.is_finished() is True


def test_lru_evicts_least_recently_used_page():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "LRU",
        "page_size": 10,
        "total_frames": 3,
        "fault_latency": 0,
    })

    mm.load([0, 10, 0, 20, 40, 30])
    proc = make_proc("P1")

    run_with_process(mm, proc)

    assert mm.eviction_count == 2
    assert 0 not in mm.page_table
    assert 1 not in mm.page_table
    assert 2 in mm.page_table
    assert 3 in mm.page_table
    assert 4 in mm.page_table
    assert mm.is_finished() is True


def test_metrics_snapshot_export_and_reset():

    mm = MemoryManager()
    mm.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 2,
        "fault_latency": 0,
    })
    mm.load([0, 0])
    proc = make_proc("P1")
    run_with_process(mm, proc)

    m = mm.metrics()
    assert m["total_memory_references"] == 2
    assert m["page_faults"] == 1
    assert m["page_hits"] == 1
    assert m["allocated_frames"] == 1
    assert m["free_frames"] == 1

    snap = mm.snapshot()
    assert snap["algorithm"] == "FIFO"
    assert snap["total_requests"] == 2

    exported_json = mm.export("json")
    assert exported_json["manager"] == "Memory"

    exported_csv = mm.export("csv")
    assert "frame_id,page_number,is_modified,last_accessed,load_tick" in exported_csv

    mm.reset()
    assert mm.current_time == 0.0
    assert mm.total_requests == 0
    assert mm.page_fault_count == 0
    assert mm.hit_count == 0
    assert mm.trace == []
    assert mm.page_table == {}
    assert all(f.page_number is None for f in mm.frames)


def test_boundary_addresses():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 4,
        "fault_latency": 0,
    })

    mm.load([0, 15, 16, "0x20"])
    proc = make_proc("P1")

    run_with_process(mm, proc)

    assert mm.trace == [0, 15, 16, 32]
    assert mm.page_fault_count == 3
    assert mm.hit_count == 1
    assert mm.page_table == {0: 0, 1: 1, 2: 2}


def test_baseline_trace_with_different_configs():
    baseline_trace = ["0x0040", "0x10A0", "0x0044", "0x20B0"]

    mm_large = MemoryManager()
    mm_large.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 4,
        "fault_latency": 0,
    })
    mm_large.load(baseline_trace)
    run_with_process(mm_large, make_proc("P1"))
    assert mm_large.page_fault_count == 3
    assert mm_large.hit_count == 1
    assert mm_large.eviction_count == 0
    assert mm_large.page_table == {4: 0, 266: 1, 523: 2}


    mm_small = MemoryManager()
    mm_small.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 2,
        "fault_latency": 0,
    })
    mm_small.load(baseline_trace)
    run_with_process(mm_small, make_proc("P1"))
    assert mm_small.page_fault_count == 3
    assert mm_small.hit_count == 1
    assert mm_small.eviction_count == 1
    assert mm_small.page_table == {266: 1, 523: 0}


def test_fifo_vs_lru_differences_on_same_trace():
    trace = [0, 10, 20, 0, 30]

    mm_fifo = MemoryManager()
    mm_fifo.configure({
        "algorithm": "FIFO",
        "page_size": 10,
        "total_frames": 3,
        "fault_latency": 0,
    })
    mm_fifo.load(trace)
    run_with_process(mm_fifo, make_proc("P1"))

    mm_lru = MemoryManager()
    mm_lru.configure({
        "algorithm": "LRU",
        "page_size": 10,
        "total_frames": 3,
        "fault_latency": 0,
    })
    mm_lru.load(trace)
    run_with_process(mm_lru, make_proc("P1"))

    assert 0 not in mm_fifo.page_table
    assert 1 in mm_fifo.page_table

    assert 0 in mm_lru.page_table
    assert 1 not in mm_lru.page_table


def test_cost_and_average_access_math():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 2,
        "fault_latency": 3,
    })

    mm.load([0, 0])
    proc = make_proc("P1")

    run_with_process(mm, proc)
    m = mm.metrics()

    assert m["total_memory_references"] == 2
    assert m["page_faults"] == 1
    assert m["page_hits"] == 1
    assert m["total_cost"] == 5
    assert m["avg_access_time"] == 2.5
    assert m["page_fault_rate"] == 50.0
    assert m["page_hit_rate"] == 50.0


def test_blocked_process_does_not_advance_trace_during_latency():
    mm = MemoryManager()
    mm.configure({
        "algorithm": "FIFO",
        "page_size": 16,
        "total_frames": 2,
        "fault_latency": 2,
    })
    mm.load([0, 15])
    proc = make_proc("P1")


    mm.step(0, proc)
    assert mm.trace_pointer == 1
    assert mm.total_requests == 1
    assert mm.fault_latencies["P1"] == 2

    mm.step(1, proc)
    assert mm.trace_pointer == 1
    assert mm.total_requests == 1
    assert mm.fault_latencies["P1"] == 1

    events_t2 = mm.step(2, proc)
    assert "P1" not in mm.fault_latencies
    assert mm.trace_pointer == 2
    assert mm.total_requests == 2
    assert any(e.event_type == "PAGE_FAULT_RESOLVED" for e in events_t2)