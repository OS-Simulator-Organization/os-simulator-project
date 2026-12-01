# Process Blocking & Unblocking Documentation

This document describes how processes (and parallel jobs) are blocked, accounted for, and unblocked across the simulation managers and central SimulationController.

---

## 1. Execution & Tick Accounting Semantics

Within a single simulation tick (SimulationController.step()), managers are stepped sequentially in a fixed order:
1. ProcessManager (or ParallelManager when parallel_run is enabled)
2. MemoryManager
3. FileManager
4. DeviceManager
5. NetworkManager
6. SecurityManager

### The Blocking Tick Counts as Useful Execution
The tick on which a process triggers a blocking event **counts as a useful execution tick** for that process.

* ProcessManager.step() (and ParallelManager.step()) runs *before* MemoryManager, FileManager, and DeviceManager in the controller's step loop. During that step:
  * The running process has its remaining_time (and Round-Robin time slice) decremented by 1.
  * The tick is recorded in gantt_ticks under the process's pid (or job_id), which directly contributes to useful_execution and CPU utilization metrics.
  * If remaining_time reaches 0 on that tick, the process terminates normally before  managers can block it.
* **When blocking takes effect:** When a  manager (Memory, File, or Device) generates a blocking event later in that same tick, SimulationController._handle_event() immediately invokes block_process() (or block_job()). The process transitions from RUNNING to WAITING and relinquishes the CPU/core so that on the next tick, the scheduler can dispatch another process (or initiate a context switch if context_switch_cost > 0 and the ready queue is non-empty).

---

## 2. Central Event Routing (SimulationController)

Managers do not mutate process states directly when blocking occurs. Instead, they emit standardized EventRecord objects, which SimulationController._handle_event() intercepts and routes to ProcessManager (sequential mode) or ParallelManager (parallel mode):


 * **Memory Manager**  
     * PAGE_FAULT
         * block_process() / block_job()  
         * RUNNING -> WAITING 
     * PAGE_FAULT_RESOLVED  
        * unblock_process() / unblock_job()
        * WAITING -> READY 
* **File Manager**  
    * FILE_OP_ERROR
        * block_process() -> immediate unblock_process() 
        * RUNNING -> WAITING -> READY 
 * **Device Manager**
    * DEVICE_BLOCKED
        * block_process() / block_job()
        * RUNNING -> WAITING 
    * DEVICE_COMPLETED 
        * unblock_process() / unblock_job()    
         * WAITING $\rightarrow$ READY 

*(Note: NetworkManager and SecurityManager do not emit process-blocking events; security denials drop requests or prevent device dispatch before execution, and network packets operate independently of CPU process states.)*

---

## 3. Manager-by-Manager Blocking Behavior

### Process Manager & Parallel Manager
* **Blocking (block_process / block_job):**
  * Verifies the target pid matches the currently RUNNING process (or running job on a core).
  * Sets state to WAITING and records blocked_at = current_time.
  * Clears running_process (or core.current_job_id and job.assigned_core).
  * Emits PROCESS_PREEMPT (action="PROCESS_BLOCK") or JOB_BLOCKED (action="JOB_BLOCK").
  * If context_switch_cost > 0 and the relevant ready queue is non-empty, initializes cs_ticks_remaining (or core.core_cs_remaining) to begin a context switch on the following tick.
* **Unblocking (unblock_process / unblock_job):**
  * Finds the process/job in WAITING state matching pid.
  * Transitions state from WAITING to READY and appends it back to ready_queue (or enqueues via _enqueue_ready_job() according to GLOBAL_READY_QUEUE or ROUND_ROBIN core assignment).
  * Emits PROCESS_REQUEUE (action="PROCESS_UNBLOCK") or JOB_UNBLOCKED (action="JOB_UNBLOCK").

### Memory Manager
* **Blocking Trigger:** On a virtual address lookup for a RUNNING process (_process_page_requests), if page_number is not in page_table, a page fault occurs:
  * A free physical frame is allocated (or a victim frame is evicted via FIFO or LRU), the page table is updated, and trace_pointer advances.
  * Emits PAGE_FAULT (action="BLOCK", duration_or_cost=fault_latency).
  * **Zero-Latency Edge Case:** If fault_latency == 0, MemoryManager immediately emits PAGE_FAULT_RESOLVED on the same tick. However, because PAGE_FAULT was handled first, the process is still preempted/blocked and immediately requeued to READY (incurring a context switch if configured).
  * **Non-Zero Latency:** Sets fault_latencies[pid] = fault_latency.
* **Unblocking Trigger:** At the start of each subsequent tick (_update_fault_latency, guarded by _last_step_tick so multi-core runs only decrement once per tick), active entries in fault_latencies are decremented by 1. When a process's countdown reaches 0, it is removed from fault_latencies and MemoryManager emits PAGE_FAULT_RESOLVED (action="UNBLOCK").

### File Manager
* **Blocking Trigger:** File operations (READ, WRITE, CREATE, DELETE) execute synchronously within a single tick (_execute_io_operation).
  * **Successful operations** emit FILE_*_SUCCESS and do **not** block the running process.
  * **Failed operations** (e.g., file not found, directory mismatch, permission error, duplicate name) emit FILE_OP_ERROR.
* **Unblocking Trigger:** Upon receiving FILE_OP_ERROR, SimulationController immediately calls block_process() followed by unblock_process() on the same tick. This forces the running process to yield the CPU (RUNNING $\rightarrow$ WAITING $\rightarrow$ READY), requeue, and incur context-switch overhead if other processes are waiting.

### Device Manager
* **Blocking Trigger:** When step() schedules a ready request (arrival_time <= current_time) onto an AVAILABLE device while a RUNNING process is present:
  * The request moves from request_queue to active_requests[device_id], binds req.process_id = running_process.pid, adds pid to blocked_processes, and marks the device BUSY.
  * Emits DEVICE_BLOCKED (action="REQUEST_DEVICE", duration_or_cost=rem_burst).
* **Unblocking Trigger:**
  * **Normal Completion:** Each tick (guarded by _last_step_tick), active requests decrement request_remaining_time by 1. When rem_time <= 0, the device returns to AVAILABLE, pid is removed from blocked_processes, and DeviceManager emits DEVICE_COMPLETED (action="COMPLETE_IO", outcome="SUCCESS").
  * **Device Failure:** If a device transitions to OFFLINE or ERROR during step(), or fails mid-tick via SimulationController._apply_failures() (fail_device()), the active request is marked FAILED, pid is removed from blocked_processes, and DEVICE_COMPLETED (outcome="FAILED") is emitted to return the waiting process to the READY queue.