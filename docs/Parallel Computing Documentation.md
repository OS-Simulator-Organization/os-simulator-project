# Parallel Computing Documentation

This document describes how the parallel computing component and ParallelManager simulate multi-core job execution, workload distribution, scheduling, synchronization/blocking interactions, and performance metrics within the operating system simulator.

## Overview and Core Model
ParallelManager (src/managers/parallel_manager.py) subclasses BaseManager and models multi-core execution across simulated Core units (1, 2, or 4 cores). Instead of spawning host threads or using a parallel library to run the dashboard, it advances simulated time deterministically on a shared discrete-event clock managed by SimulationController / RealController.

Each incoming Process loaded via load(input_data) is wrapped in a Job (J1, J2, ...) with its own job ID, arrival time, work burst, remaining time, priority, start/completion times, queue wait time, overhead time, assigned core, and JobState (NEW, READY, RUNNING, WAITING, COMPLETED), while keeping the underlying Process state and metrics synchronized.

## Configuration and Validation
configure(config) initializes core structures and runtime parameters, and marks the manager as configured:
* **Core & Run Settings:** num_cores (default 2), parallel_run (bool, switches SimulationController into parallel execution mode), and overhead_per_dispatch (int, charged per dispatch/preemption).
* **Distribution & Scheduling Settings:** distribution_policy (GLOBAL_READY_QUEUE or ROUND_ROBIN), processor_algorithm (FCFS, SJF, SRTF, ROUND_ROBIN, or PRIORITY), quantum (int), context_switch_cost (int), and aging_interval (int).
* **Baseline Comparison Inputs:** sequential_time_t1 (Optional[float]) and t1_provider (Optional[Callable]) for computing speedup and efficiency against sequential execution.

validate() checks that num_cores is in (1, 2, 4) and distribution_policy is in ("GLOBAL_READY_QUEUE", "ROUND_ROBIN"), returning a list of error strings for any invalid values.

## Workload Distribution Policies
ParallelManager supports two ready-job distribution policies during _enqueue_ready_job:
* **Global Ready Queue (GLOBAL_READY_QUEUE):** Newly arrived READY jobs are appended to a shared global_ready_queue. Idle cores pull from this shared queue according to processor_algorithm, helping balance work dynamically when job bursts vary.
* **Round-Robin (ROUND_ROBIN):** Ready jobs are pushed onto per-core local_queue lists in rotating order using rr_next_core = (rr_next_core + 1) % self.num_cores, assigning job.assigned_core and running each core from its own local queue.

## Per-Core Scheduling and Tick Execution
Each call to step(current_time) runs three deterministic phases at self.current_time:
1. **Admit Ready Jobs (_update_ready_jobs):** Transitions NEW jobs with arrival_time <= current_time to READY, enqueues them under the active distribution policy, and emits JOB_READY events.
2. **Dispatch and Preempt (_dispatch_from_queue):** Iterates through self.cores in core_id order and applies processor_algorithm:
   * **Non-preemptive (FCFS, SJF, PRIORITY):** When a core is idle and has no remaining context-switch ticks (core_cs_remaining == 0), sorts the applicable queue (SJF by (remaining_time, arrival_time, job_id); PRIORITY by (priority, arrival_time, job_id) with optional aging_interval priority aging) and dispatches the next job.
   * **Preemptive (SRTF):** Checks whether the head of the queue has a strictly smaller (remaining_time, arrival_time, job_id) tuple than the core's currently running job; if so, preempts the running job back to READY, applies context_switch_cost and dispatch_overhead if configured, and emits JOB_PREEMPT.
   * **Round-Robin (ROUND_ROBIN):** Dispatches queued jobs onto available cores with core.core_slice = self.quantum.
3. **Execute Cores (_execute_cores):** Steps each core in core_id order for 1 tick:
   * **Context Switch Tick:** If core.core_cs_remaining > 0, decrements it, adds 1 to core.overhead_time, records a "cs" Gantt tick, and emits START_CONTEXT_SWITCH / END_CONTEXT_SWITCH events.
   * **Idle Tick:** If core.current_job_id is None, increments core.idle_time and records an "idle" Gantt tick.
   * **Active Execution:** Decrements job.remaining_time and core.core_slice (for ROUND_ROBIN), increments core.execution_time, and appends a Gantt tick labeled with job.job_id. When job.remaining_time <= 0, marks the job COMPLETED (ProcessState.TERMINATED), records completion/turnaround/response/wait metrics on job.process, appends to completed_job_ids, and emits JOB_COMPLETED. When a ROUND_ROBIN quantum expires and jobs are waiting, requeues the job, starts context_switch_cost if > 0, and emits JOB_PREEMPT.

## Cross-Manager Interactions and Lifecycle Helpers
When parallel_run is enabled in SimulationController, _step_parallel_managers steps external managers (Memory, File, Device, Network, Security) for jobs active on cores in core_id order:
* **Blocking & Unblocking:** block_job(evt) transitions a RUNNING job matching evt.entity_id (process.pid) to JobState.WAITING (ProcessState.WAITING), records blocked_at, frees the core (current_job_id = None), emits JOB_BLOCKED, and starts a context switch if context_switch_cost > 0 and queue items exist. unblock_job(evt) transitions a WAITING job back to JobState.READY, emits JOB_UNBLOCKED, and re-enqueues it via _enqueue_ready_job.
* **State & Export Methods:** run(stop_condition) steps until is_finished() is True or stop_condition triggers; is_idle() checks that no jobs are NEW/READY/RUNNING/WAITING and no core has an active job; reset() restores jobs, queues, Gantt ticks, and cores to initial state; snapshot() returns core, job, and Gantt state; export() bundles metrics(), snapshot(), and _gantt_chart() CSV output.

## Metrics Reported
metrics() computes and returns:
* num_cores, sequential_time_t1, and parallel_time_tp (maximum completion_time among completed jobs, or current_time fallback).
* speedup (T1 / Tp when T1 > 0 and Tp > 0, else 0.0) and efficiency (speedup / num_cores).
* load_imbalance (max(core.execution_time) - mean(core.execution_time) across cores).
* total_overhead_time (sum of job.overhead_time across all jobs) and per-core utilization keys core_<id>_util as percentages of parallel_time_tp?