from typing import Any, Dict, List, Optional, Tuple, Callable
import random

from src.core.base_manager import BaseManager
from src.core.events import EventRecord
from src.core.models import Job, Core, ProcessState, JobState




class ParallelManager(BaseManager):
    """
    Simulates multi-core execution of Jobs, workload distribution policies
    """

    def __init__(self):
        super().__init__("Parallel")
        self.parallel_run: bool = False
        self.num_cores: int = 2
        self.cores: List[Core] = []
        self.distribution_policy: str = "GLOBAL_READY_QUEUE"
        self.dispatch_overhead: int = 0
        self.current_time: int = 0
        
        self.processor_algorithm: str = "FCFS"
        self.aging_interval: int = 0
        self.quantum: int = 0
        self.context_switch_cost: int = 0

        self.jobs: Dict[str, Job] = {}
        self.job_order: List[str] = []
        self.global_ready_queue: List[str] = []
        self.rr_next_core: int = 0
        self.completed_job_ids: List[str] = []
                     
        self.gantt_ticks: List[Dict[str, Any]] = []

        # Baseline sequential runtime (T1) if recorded for speedup/efficiency comparison
        self.sequential_time_t1: Optional[float] = None
        self.t1_provider: Optional[Callable[[], float]] = None

    def configure(self, config: Dict[str, Any]) -> None:
        """
        Configures the parallel managers settings.
        """
        self.num_cores = config.get("num_cores", 2)
        self._init_cores(self.num_cores)
        self.distribution_policy = config.get("distribution_policy", "GLOBAL_READY_QUEUE")
        self.dispatch_overhead = config.get("overhead_per_dispatch", 0)        
        self.processor_algorithm = config.get("processor_algorithm", "FCFS")
        self.aging_interval = config.get("aging_interval", 0)
        self.parallel_run = config.get("parallel_run", False)
        self.quantum = config.get("quantum", 0)
        self.context_switch_cost = config.get("context_switch_cost", 0)

        if "sequential_time_t1" in config:
            self.sequential_time_t1 = config["sequential_time_t1"]
        if "t1_provider" in config:
            self.t1_provider = config["t1_provider"]

        
        self.is_configured = True


    def load(self, input_data: Any) -> None:
        """
        Accepts a list of Job objects or a dict with 'jobs', 'primitives', 'resources'.
        """
        self.reset()

        for i, p in enumerate(input_data):
            j = Job(
                job_id=f"J{i+1}",
                process=p,
                arrival_time=p.arrival_time,
                work_burst=p.burst_time,
                remaining_time=p.remaining_time,
                start_time=None,
                completion_time=None,
                queue_wait_time=0,
                overhead_time=0,
                state=JobState.NEW,
                priority=p.priority,
                assigned_core=None,
            )
        
            self.jobs[j.job_id] = j
            self.job_order.append(j.job_id)

    def reset(self) -> None:
        """
        Resets all manager attributes and workload objects.
        """
        self.current_time = 0
        self.global_ready_queue.clear()
        self.rr_next_core = 0
        self.completed_job_ids.clear()
        self.gantt_ticks.clear()
        self._init_cores(self.num_cores)

        for job in self.jobs.values():
            job.state = JobState.NEW
            job.assigned_core = None
            job.start_time = None
            job.completion_time = None
            job.remaining_time = job.work_burst
            job.queue_wait_time = 0
            job.overhead_time = 0
            job.process.state = ProcessState.NEW
            job.process.remaining_time = job.work_burst

    def step(self, current_time: int) -> List[EventRecord]:
        self.current_time = int(current_time)
        events: List[EventRecord] = []

        # 1. Admit arrived jobs & promote jobs 
        events.extend(self._update_ready_jobs())

        # 2. Distribute / assign ready jobs to cores based on distribution policy
        events.extend(self._dispatch_from_queue())

        # 3. Execute 1 tick across each core in deterministic core_id order
        events.extend(self._execute_cores())
        return events

    def run(self, stop_condition: Any = None) -> List[EventRecord]:
        all_events: List[EventRecord] = []
        while not self.is_finished():
            if stop_condition is not None and callable(stop_condition) and stop_condition(self):
                break
            all_events.extend(self.step(self.current_time))
            self.current_time += 1
        return all_events

    def is_finished(self) -> bool:
        if not self.jobs:
            return True
        return all(job.state == JobState.COMPLETED for job in self.jobs.values())

    def is_idle(self) -> bool:
        has_unstarted = any(job.state in (JobState.NEW, JobState.READY, JobState.RUNNING, JobState.WAITING) for job in self.jobs.values())
        any_running = any(core.current_job_id is not None for core in self.cores)
        return not has_unstarted and not any_running

    def snapshot(self) -> Dict[str, Any]:
        return {
            "current_time": self.current_time,
            "num_cores": self.num_cores,
            "distribution_policy": self.distribution_policy,
            "cores": [
                {
                    "core_id": c.core_id,
                    "current_job_id": c.current_job_id,
                    "local_queue": list(c.local_queue),
                    "execution_time": c.execution_time,
                    "idle_time": c.idle_time,
                    "completed_jobs": c.completed_jobs,
                }
                for c in self.cores
            ],
            "jobs": [
                {
                    "job_id": self.jobs[jid].job_id,
                    "pid": self.jobs[jid].process.pid,
                    "state": self.jobs[jid].state.value,
                    "assigned_core": self.jobs[jid].assigned_core,
                    "remaining_time": self.jobs[jid].remaining_time,
                    "start_time": self.jobs[jid].start_time,
                    "completion_time": self.jobs[jid].completion_time,
                }
                for jid in self.job_order
            ],
    
            "gantt_ticks": list(self.gantt_ticks),
        }

    def metrics(self) -> Dict[str, Any]:
        completed_jobs = [self.jobs[jid] for jid in self.job_order if self.jobs[jid].state == JobState.COMPLETED]
        parallel_time_tp = max((j.completion_time for j in completed_jobs if j.completion_time is not None), default=self.current_time)
        t1 = self.sequential_time_t1 if (self.sequential_time_t1 and self.sequential_time_t1 > 0) else None
        speedup = (t1 / parallel_time_tp) if (t1 and parallel_time_tp > 0) else 0.0
        efficiency = (speedup / self.num_cores) * 100 if (speedup > 0 and self.num_cores > 0) else 0.0

        busy_list = [c.execution_time for c in self.cores]
        max_busy = max(busy_list, default=0)
        avg_busy = (sum(busy_list) / len(busy_list)) if busy_list else 0.0
        load_imbalance = max_busy - avg_busy

        per_core_util = {
            f"core_{c.core_id}_util": round((c.execution_time / max(1, parallel_time_tp)) * 100.0, 2)
            for c in self.cores
        }

        return {
            "num_cores": self.num_cores,
            "sequential_time_t1": float(t1) if t1 is not None else 0.0,
            "parallel_time_tp": float(parallel_time_tp),
            "speedup": round(speedup, 4),
            "efficiency": round(efficiency, 4),
            "load_imbalance": round(load_imbalance, 4),
            "total_overhead_time": sum(j.overhead_time for j in self.jobs.values()),
            **per_core_util,
        }

    def validate(self) -> List[str]:
        errors: List[str] = []
        if self.num_cores not in (1, 2, 4):
            errors.append(f"Unsupported core count: {self.num_cores}. Expected 1, 2, or 4.")
        if self.distribution_policy not in ("GLOBAL_READY_QUEUE", "ROUND_ROBIN"):
            errors.append(f"Unsupported distribution policy: {self.distribution_policy}.")
        return errors

    def export(self, export_format: str = "json") -> Any:
        return {
            "metrics": self.metrics(),
            "snapshot": self.snapshot(),
            "gantt_chart_csv": self._gantt_chart()
        }

    # Helper methods

    def _init_cores(self, count: int) -> None:
        self.cores.clear()
        for i in range(count):
            core = Core(
                core_id = i,
                current_job_id = None,
                local_queue = [],
                execution_time = 0,
                idle_time = 0,
                overhead_time = 0,
                completed_jobs = 0,
                core_slice = 0,
                core_cs_remaining=0,
            )
            self.cores.append(core)


    def _update_ready_jobs(self) -> List[EventRecord]:
        events: List[EventRecord] = []
        for jid in self.job_order:
            job = self.jobs[jid]
            if job.state == JobState.NEW and job.arrival_time <= self.current_time:
                self._enqueue_ready_job(job, events)

        return events


    def _enqueue_ready_job(self, job: Job, events: Optional[List[EventRecord]]) -> None:
        prev_state = job.state.value
        job.state = JobState.READY
        job.process.state = ProcessState.READY

        if self.distribution_policy == "GLOBAL_READY_QUEUE":
            if job.job_id not in self.global_ready_queue:
                self.global_ready_queue.append(job.job_id)
        else:
            target_core = self.cores[self.rr_next_core]
            target_core.local_queue.append(job.job_id)
            job.assigned_core = target_core.core_id
            self.rr_next_core = (self.rr_next_core + 1) % self.num_cores
        events.append(
            EventRecord(
                timestamp=float(self.current_time),
                manager=self.name,
                event_type="JOB_READY",
                entity_id=job.job_id,
                action="ENQUEUE_JOB",
                previous_state=prev_state,
                new_state=JobState.READY.value,
                outcome="SUCCESS",
                explanatory_message=f"Job {job.job_id} ready under {self.distribution_policy}.",
            )
        )


    def _sort_ready_queue(self, queue: List[str], events: List[EventRecord]) -> None:
        if not queue:
            return
        
        if self.processor_algorithm == "SJF" or self.processor_algorithm == "SRTF":
            queue.sort(key=lambda j: (self.jobs[j].remaining_time, self.jobs[j].arrival_time, j)) # Second and third sorting criterea arrival time to break ties
        
        elif self.processor_algorithm == "PRIORITY":
            # Age Waiting Processes
            if self.aging_interval > 0:
                for jid in queue:
                    j = self.jobs[jid]
                    current_time_waiting = j.queue_wait_time
                    if current_time_waiting > 0 and current_time_waiting % self.aging_interval == 0 and j.priority > 0:
                        j.priority -= 1
                        # Create event
                        events.append(EventRecord(
                            timestamp=self.current_time,
                            manager="Process",
                            event_type="JOB_AGE",
                            entity_id=j.process.pid,
                            action="AGE_PRIORITY",
                            previous_state="READY",
                            new_state=f"READY",
                            outcome="SUCCESS"
                        ))
            queue.sort(key=lambda j: (self.jobs[j].priority, self.jobs[j].arrival_time, j)) # Second and third sorting criterea arrival time to break ties

        
    def _dispatch_from_queue(self) -> List[EventRecord]:
        events: List[EventRecord] = []
        if self.processor_algorithm in ["SJF", "FCFS", "PRIORITY"]:  # Non-preemptive work selection
            for core in self.cores:
                if core.core_cs_remaining > 0:
                    continue

                if core.current_job_id is None:  # If the core is idle, select next job
                    chosen_jid: Optional[str] = None

                    if self.distribution_policy == "GLOBAL_READY_QUEUE":
                        self._sort_ready_queue(self.global_ready_queue, events)
                        if self.global_ready_queue:
                            chosen_jid = self.global_ready_queue.pop(0)
                    else:
                        self._sort_ready_queue(core.local_queue, events)
                        if core.local_queue:
                            chosen_jid = core.local_queue.pop(0)

                    if chosen_jid is not None:
                        job = self.jobs[chosen_jid]
                        prev_state = job.state.value
                        job.state = JobState.RUNNING
                        job.process.state = ProcessState.RUNNING

                        core.current_job_id = job.job_id
                        job.assigned_core = core.core_id

                        if job.start_time is None:
                            job.start_time = self.current_time
                        if job.process.first_start == -1:
                            job.process.first_start = self.current_time
                        job.process.dispatches += 1

                        if self.dispatch_overhead > 0:
                            job.overhead_time += self.dispatch_overhead
                            core.overhead_time += self.dispatch_overhead

                        events.append(
                            EventRecord(
                                timestamp=float(self.current_time),
                                manager=self.name,
                                event_type="JOB_DISPATCHED",
                                entity_id=job.job_id,
                                action="DISPATCH_JOB",
                                previous_state=prev_state,
                                new_state=JobState.RUNNING.value,
                                duration_or_cost=self.dispatch_overhead,
                                outcome="SUCCESS",
                                explanatory_message=f"Job {job.job_id} dispatched to Core {core.core_id}.",
                            )
                        )

        elif self.processor_algorithm == "SRTF":  # Preemptive SRTF work selection
            for core in self.cores:
                queue = self.global_ready_queue if self.distribution_policy == "GLOBAL_READY_QUEUE" else core.local_queue
                self._sort_ready_queue(queue, events)

                if core.current_job_id is not None and queue:  # Preemption check
                    preempt = False
                    current_job = self.jobs[core.current_job_id]
                    next_job = self.jobs[queue[0]]

                    next_tuple = (next_job.remaining_time, next_job.arrival_time, next_job.job_id)
                    running_tuple = (current_job.remaining_time, current_job.arrival_time, current_job.job_id)

                    if next_tuple < running_tuple:
                        preempt = True

                    if preempt:
                        current_job.state = JobState.READY
                        current_job.process.state = ProcessState.READY
                        current_job.assigned_core = None
                        core.current_job_id = None
                        current_job.process.preemptions += 1

                        if current_job.job_id not in queue:
                            queue.append(current_job.job_id)
                        self._sort_ready_queue(queue, events)

                        if self.context_switch_cost > 0:
                            core.core_cs_remaining = self.context_switch_cost
                        if self.dispatch_overhead > 0:
                            current_job.overhead_time += self.dispatch_overhead
                            core.overhead_time += self.dispatch_overhead

                        events.append(
                            EventRecord(
                                timestamp=float(self.current_time),
                                manager=self.name,
                                event_type="JOB_PREEMPT",
                                entity_id=current_job.job_id,
                                action="REQUEUE",
                                previous_state="RUNNING",
                                new_state="READY",
                                duration_or_cost=self.dispatch_overhead,
                                outcome="SUCCESS",
                                explanatory_message=f"Job {current_job.job_id} preempted on Core {core.core_id}",
                            )
                        )
                if core.current_job_id is None and core.core_cs_remaining == 0: # Select next job for empty core
                    if queue:
                        job = self.jobs[queue.pop(0)]
                        prev_state = job.state.value
                        job.state = JobState.RUNNING
                        job.process.state = ProcessState.RUNNING

                        core.current_job_id = job.job_id
                        job.assigned_core = core.core_id

                        if job.start_time is None:
                            job.start_time = self.current_time
                        if job.process.first_start == -1:
                            job.process.first_start = self.current_time
                        job.process.dispatches += 1

                        if self.dispatch_overhead > 0:
                            job.overhead_time += self.dispatch_overhead
                            core.overhead_time += self.dispatch_overhead

                        events.append(
                            EventRecord(
                                timestamp=float(self.current_time),
                                manager=self.name,
                                event_type="JOB_DISPATCHED",
                                entity_id=job.job_id,
                                action="DISPATCH_JOB",
                                previous_state=prev_state,
                                new_state=JobState.RUNNING.value,
                                duration_or_cost=self.dispatch_overhead,
                                outcome="SUCCESS",
                                explanatory_message=f"Job {job.job_id} dispatched to Core {core.core_id}.",
                            )
                        )

        elif self.processor_algorithm == "ROUND_ROBIN":  # Per-core RR selection
            for core in self.cores:
                if core.current_job_id is None and core.core_cs_remaining == 0:
                    queue = self.global_ready_queue if self.distribution_policy == "GLOBAL_READY_QUEUE" else core.local_queue
                    if queue:
                        job = self.jobs[queue.pop(0)]
                        prev_state = job.state.value
                        job.state = JobState.RUNNING
                        job.process.state = ProcessState.RUNNING

                        core.current_job_id = job.job_id
                        job.assigned_core = core.core_id
                        core.core_slice = self.quantum

                        if job.start_time is None:
                            job.start_time = self.current_time
                        if job.process.first_start == -1:
                            job.process.first_start = self.current_time
                        job.process.dispatches += 1

                        if self.dispatch_overhead > 0:
                            job.overhead_time += self.dispatch_overhead
                            core.overhead_time += self.dispatch_overhead

                        events.append(
                            EventRecord(
                                timestamp=float(self.current_time),
                                manager=self.name,
                                event_type="JOB_DISPATCHED",
                                entity_id=job.job_id,
                                action="DISPATCH_JOB",
                                previous_state=prev_state,
                                new_state=JobState.RUNNING.value,
                                duration_or_cost=self.dispatch_overhead,
                                outcome="SUCCESS",
                                explanatory_message=f"Job {job.job_id} dispatched to Core {core.core_id}.",
                            )
                        )
        return events


    def _execute_cores(self) -> List[EventRecord]:
        events: List[EventRecord] = []
        for core in self.cores:

            # Handle active context switch on this core
            if core.core_cs_remaining > 0:
                core.core_cs_remaining -= 1
                core.overhead_time += 1
                self.gantt_ticks.append({
                    "core_id": core.core_id,
                    "start": self.current_time,
                    "end": self.current_time + 1,
                    "label": "cs",
                })

                if core.core_cs_remaining == self.context_switch_cost - 1:
                    events.append(
                        EventRecord(
                            timestamp=float(self.current_time),
                            manager=self.name,
                            event_type="START_CONTEXT_SWITCH",
                            entity_id=f"CORE_{core.core_id}",
                            action="SWITCH",
                            previous_state="RUNNING",
                            new_state="CONTEXT_SWITCH",
                            duration_or_cost=self.context_switch_cost,
                            outcome="SUCCESS",
                            explanatory_message=f"Context switch started on Core {core.core_id} (cost {self.context_switch_cost}).",
                        )
                    )
                elif core.core_cs_remaining == 0:
                    events.append(
                        EventRecord(
                            timestamp=float(self.current_time + 1),
                            manager=self.name,
                            event_type="END_CONTEXT_SWITCH",
                            entity_id=f"CORE_{core.core_id}",
                            action="SWITCH",
                            previous_state="CONTEXT_SWITCH",
                            new_state="RUNNING",
                            outcome="SUCCESS",
                            explanatory_message=f"Context switch finished on Core {core.core_id}.",
                        )
                    )
                continue

            # Idle core
            if core.current_job_id is None:
                core.idle_time += 1
                self.gantt_ticks.append({
                    "core_id": core.core_id,
                    "start": self.current_time,
                    "end": self.current_time + 1,
                    "label": "idle",
                })
                continue

            job = self.jobs[core.current_job_id]

            # Execute 1 tick of work and decrement RR slice if active
            job.remaining_time -= 1
            job.process.remaining_time = job.remaining_time
            if self.processor_algorithm == "ROUND_ROBIN" and core.core_slice > 0:
                core.core_slice -= 1

            core.execution_time += 1
            self.gantt_ticks.append({
                "core_id": core.core_id,
                "start": self.current_time,
                "end": self.current_time + 1,
                "label": job.job_id,
            })

            # Job completion
            if job.remaining_time <= 0:
                job.remaining_time = 0
                job.process.remaining_time = 0
                job.state = JobState.COMPLETED
                job.process.state = ProcessState.TERMINATED
                job.completion_time = self.current_time + 1
                job.process.completion_time = self.current_time + 1
                if job.process.first_start != -1:
                    job.process.turnaround_time = job.process.completion_time - job.process.arrival_time
                    job.process.response_time = job.process.first_start - job.process.arrival_time
                    job.process.wait_time = job.process.turnaround_time - job.process.burst_time

                job.assigned_core = None
                core.current_job_id = None
                core.core_slice = 0
                core.completed_jobs += 1
                self.completed_job_ids.append(job.job_id)

                queue = self.global_ready_queue if self.distribution_policy == "GLOBAL_READY_QUEUE" else core.local_queue
                if self.context_switch_cost > 0 and queue:
                    core.core_cs_remaining = self.context_switch_cost

                events.append(
                    EventRecord(
                        timestamp=float(self.current_time + 1),
                        manager=self.name,
                        event_type="JOB_COMPLETED",
                        entity_id=job.job_id,
                        action="COMPLETE",
                        previous_state=JobState.RUNNING.value,
                        new_state=JobState.COMPLETED.value,
                        outcome="SUCCESS",
                        explanatory_message=f"Job {job.job_id} completed on Core {core.core_id}.",
                    )
                )

            # Round-Robin quantum expiration
            elif self.processor_algorithm == "ROUND_ROBIN" and core.core_slice <= 0:
                queue = self.global_ready_queue if self.distribution_policy == "GLOBAL_READY_QUEUE" else core.local_queue
                if queue:
                    job.state = JobState.READY
                    job.process.state = ProcessState.READY
                    job.assigned_core = None
                    core.current_job_id = None
                    core.core_slice = 0
                    job.process.preemptions += 1

                    if job.job_id not in queue:
                        queue.append(job.job_id)

                    if self.context_switch_cost > 0:
                        core.core_cs_remaining = self.context_switch_cost

                    events.append(
                        EventRecord(
                            timestamp=float(self.current_time),
                            manager=self.name,
                            event_type="JOB_PREEMPT",
                            entity_id=job.job_id,
                            action="QUANTUM_EXPIRED",
                            previous_state=JobState.RUNNING.value,
                            new_state=JobState.READY.value,
                            outcome="SUCCESS",
                            explanatory_message=f"Job {job.job_id} quantum expired on Core {core.core_id}.",
                        )
                    )
                else:
                    core.core_slice = self.quantum

        return events


    def _gantt_chart(self) -> str:
        """
        Compresses tick records per core into [start, end) intervals and returns
        a CSV string with columns: core_id,start,end,label
        """
        csv_lines = ["core_id,start,end,label"]
        if not self.gantt_ticks:
            return "\n".join(csv_lines)

        core_ids = sorted({tick["core_id"] for tick in self.gantt_ticks})

        for cid in core_ids:
            ticks = [t for t in self.gantt_ticks if t["core_id"] == cid]
            ticks.sort(key=lambda t: (t["start"], t["end"]))

            compressed: List[Dict[str, Any]] = []
            current_interval = ticks[0].copy()

            for tick in ticks[1:]:
                if (
                    tick["label"] == current_interval["label"]
                    and tick["start"] == current_interval["end"]
                ):
                    current_interval["end"] = tick["end"]
                else:
                    compressed.append(current_interval)
                    current_interval = tick.copy()

            compressed.append(current_interval)

            for interval in compressed:
                csv_lines.append(
                    f"{cid},{interval['start']},{interval['end']},{interval['label']}"
                )

        return "\n".join(csv_lines)


    def block_job(self, evt: EventRecord) -> List[EventRecord]:
        """Blocks a running job due to an external manager event and frees its core."""
        pid = evt.entity_id
        manager = evt.manager
        message = evt.explanatory_message
        cost = evt.duration_or_cost
        events: List[EventRecord] = []

        for job in self.jobs.values():
            if job.process.pid == pid and job.state == JobState.RUNNING:
                prev_state = job.state.value
                job.state = JobState.WAITING
                job.process.state = ProcessState.WAITING
                job.process.blocked_at = self.current_time

                core_id = job.assigned_core
                if core_id is not None and 0 <= core_id < len(self.cores):
                    core = self.cores[core_id]
                    if core.current_job_id == job.job_id:
                        core.current_job_id = None
                job.assigned_core = None

                events.append(
                    EventRecord(
                        timestamp=float(self.current_time),
                        manager=self.name,
                        event_type="JOB_BLOCKED",
                        entity_id=job.job_id,
                        action="JOB_BLOCK",
                        previous_state=prev_state,
                        new_state=JobState.WAITING.value,
                        outcome="SUCCESS",
                        explanatory_message=(
                            f"{manager} manager: {message}"
                            if message
                            else f"Blocked by {manager} manager"
                        ),
                        duration_or_cost=cost,
                    )
                )
                queue = self.global_ready_queue if self.distribution_policy == "GLOBAL_READY_QUEUE" else core.local_queue
                if self.context_switch_cost > 0 and queue:
                    core.core_cs_remaining = self.context_switch_cost
                break
                
        return events


    def unblock_job(self, evt: EventRecord) -> List[EventRecord]:
        """Unblocks a waiting job and re-enqueues it according to distribution policy."""
        pid = evt.entity_id
        manager = evt.manager
        events: List[EventRecord] = []
        for job in self.jobs.values():
            if job.process.pid == pid and job.state == JobState.WAITING:
                prev_state = job.state.value
                job.state = JobState.READY
                job.process.state = ProcessState.READY

                events.append(
                    EventRecord(
                        timestamp=float(self.current_time),
                        manager=self.name,
                        event_type="JOB_UNBLOCKED",
                        entity_id=job.job_id,
                        action="JOB_UNBLOCK",
                        previous_state=prev_state,
                        new_state=JobState.READY.value,
                        outcome="SUCCESS",
                        explanatory_message=f"Unblocked by {manager} manager",
                    )
                )

                self._enqueue_ready_job(job, events)
                break

        return events
