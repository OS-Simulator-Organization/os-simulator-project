import heapq
import uuid
import random

from typing import Dict, List, Any, Optional, Set
from src.core.base_manager import BaseManager
from src.core.events import EventRecord
from src.core.models import Process, Job
from src.core.importers import load_and_validate_processes



from src.core.controller_api import (
    # Eventually, we can import all the necessary classes from controller_api.py here. For now, we will import the ones we need.
    ControllerAPI,
    ControllerStateError,
    Metric,
    METRIC_UNITS,
    RunConfig,
    RunStatus,
    SchedulingPolicy,
    Snapshot,
    StepResult,
)



class SimulationController:
    """
    Central Discrete-Event Engine maintaining simulation clock, global run state,
    and event synchronization across all manager modules.
    """

    def __init__(self, seed: int = 42):
        self.clock: int = 0 # Simulation clock in milliseconds set to int to match the requirement that one tick is one simulated millisecond
        self.seed: int = seed
        self.is_running: bool = False
        self.event_queue: List[EventRecord] = []
        self.managers: Dict[str, BaseManager] = {}
        self.global_event_log: List[EventRecord] = []

    def schedule_event(self, event: EventRecord) -> None:
        """Pushes an event onto the priority queue (ordered by timestamp)."""
        heapq.heappush(self.event_queue, event)

    def set_seed(self, seed: int) -> None:
        """Sets the random seed for reproducibility of stochastic events."""
        self.seed = seed
        random.seed(seed)
    
    def register_manager(self, manager: BaseManager) -> None:
        """Registers an OS Manager module adhering to the BaseManager interface."""
        self.managers[manager.name] = manager

    def get_manager(self, name: str) -> Optional[BaseManager]:
        """Retrieves a registered manager instance by name."""
        return self.managers.get(name)

    def configure_all(self, configs: Dict[str, Dict[str, Any]]) -> None:
        """Configures all registered managers using a mapped configuration dictionary."""
        for manager_name, config in configs.items():
            if manager_name in self.managers:
                self.managers[manager_name].configure(config)

    def authorize_action(self, context_id: str, required_perm: str, resource_id: str) -> bool:
        """Checks SecurityManager before allowing file, device, or network state changes."""
        sec_mgr = self.get_manager("Security")
        if not sec_mgr:
            return True
        return sec_mgr.authorize(context_id, required_perm, resource_id, float(self.clock))


    def step(self) -> List[EventRecord]:
        """
        Advances simulation clock by 1 tick per step call and executes step()
        across all registered managers. Gathers and returns newly generated EventRecords.
        """
        step_events: List[EventRecord] = []

        # Process scheduled events whose timestamp matches current clock
        while self.event_queue and self.event_queue[0].timestamp <= self.clock:
            evt = heapq.heappop(self.event_queue)
            self.global_event_log.append(evt)
            step_events.append(evt)      

        # Get process manager reference and running process
        proc_mgr = self.get_manager("Process")
        mem_mgr = self.get_manager("Memory")
        file_mgr = self.get_manager("File")
        dev_mgr = self.get_manager("Device")
        sec_mgr = self.get_manager("Security")
        net_mgr = self.get_manager("Network")

        par_mgr = self.get_manager("Parallel")

        if par_mgr and par_mgr.parallel_run:
            if par_mgr:
                new_events = par_mgr.step(self.clock)
                for evt in new_events:
                    self._handle_event(evt, step_events)
                self._step_parallel_managers(step_events)
                self.clock += 1
                return step_events

        # Step Process Manager
        if proc_mgr:
            new_events = proc_mgr.step(self.clock)
            for evt in new_events:
                self._handle_event(evt, step_events)
        
        running_proc = proc_mgr.get_running_process() if proc_mgr else None

        # Step Memory Manager
        if mem_mgr:
            new_events = mem_mgr.step(self.clock, running_proc)
            for evt in new_events:
                self._handle_event(evt, step_events)


        # Step File Manager
        if file_mgr:
            new_events = file_mgr.step(self.clock, running_proc)
            for evt in new_events:
                self._handle_event(evt, step_events)
        # Step Device Manager
        if dev_mgr:
            new_events = dev_mgr.step(self.clock, running_proc)
            for evt in new_events:
                self._handle_event(evt, step_events)
        # Step Network manager
        if net_mgr:
            new_events = net_mgr.step(self.clock)
            for evt in new_events:
                self._handle_event(evt, step_events)
        # Step Security Manager
        if sec_mgr:
            new_events = sec_mgr.step(self.clock)
            for evt in new_events:
                self._handle_event(evt, step_events)

        self.clock += 1
        return step_events

    def _handle_event(self, evt: EventRecord, step_events: List[EventRecord]) -> None:
        """Helper to route cross-manager events and record logs."""

        new_events: List[EventRecord] = []
        proc_mgr = self.get_manager("Process")
        if not proc_mgr:
            return
        
        par_run = False
        par_mgr = self.get_manager("Parallel")
        if par_mgr:
            par_run = par_mgr.parallel_run
            
        
        
        if evt.manager == "Memory":
            if evt.event_type == "PAGE_FAULT":
                if not par_run:
                    new_events.extend(proc_mgr.block_process(evt))
                else:
                    new_events.extend(par_mgr.block_job(evt))
            elif evt.event_type == "PAGE_FAULT_RESOLVED":
                if not par_run:
                    print(f"{"unblocking the process at tick 6" if self.clock == 6 else ""}")
                    new_events.extend(proc_mgr.unblock_process(evt))
                else:
                    new_events.extend(par_mgr.unblock_job(evt))
        
        elif evt.manager == "File":
            if evt.event_type == "FILE_OP_ERROR":   
                if not par_run:
                    new_events.extend(proc_mgr.block_process(evt))
                    # Immediately unblock after blocking to requeue
                    new_events.extend(proc_mgr.unblock_process(evt))
                else:
                    new_events.extend(par_mgr.block_job(evt))
                    new_events.extend(par_mgr.unblock_job(evt))
        
        elif evt.manager == "Device":
            if evt.event_type == "DEVICE_BLOCKED":
                if not par_run:
                    new_events.extend(proc_mgr.block_process(evt))
                else:
                    new_events.extend(par_mgr.block_job(evt))
            elif evt.event_type == "DEVICE_COMPLETED":
                if not par_run:
                    new_events.extend(proc_mgr.unblock_process(evt))
                else:
                    new_events.extend(par_mgr.unblock_job(evt))
        
        if evt.timestamp > self.clock:
            self.schedule_event(evt)
        else:
            self.global_event_log.append(evt)
            step_events.append(evt)

        # Handle, schedule, and log all triggered cross-manager events
        for new in new_events:
            if new.timestamp > self.clock:
                self.schedule_event(new)
            else:
                self.global_event_log.append(new)
                step_events.append(new)

    def _step_parallel_managers(self, step_events: List[EventRecord]) -> None:
        """
        Steps external managers for each job currently running on a core
        in core_id order, routing generated events through _handle_event.
        """
        par_mgr = self.get_manager("Parallel")
        if not par_mgr:
            return

        mem_mgr = self.get_manager("Memory")
        file_mgr = self.get_manager("File")
        dev_mgr = self.get_manager("Device")
        net_mgr = self.get_manager("Network")
        sec_mgr = self.get_manager("Security")

        active_jobs = []
        for core in sorted(par_mgr.cores, key=lambda c: c.core_id):
            if core.current_job_id is not None:
                job = par_mgr.jobs.get(core.current_job_id)
            else:
                job = None
            active_jobs.append(job)
                

        for job in active_jobs:
            proc = job.process if job else None

            if mem_mgr:
                for evt in mem_mgr.step(self.clock, proc):
                    self._handle_event(evt, step_events)


            if file_mgr:
                for evt in file_mgr.step(self.clock, proc):
                    self._handle_event(evt, step_events)


            if dev_mgr:
                for evt in dev_mgr.step(self.clock, proc):
                    self._handle_event(evt, step_events)
            

        if net_mgr:
            for evt in net_mgr.step(self.clock):
                self._handle_event(evt, step_events)

        if sec_mgr:
            for evt in sec_mgr.step(self.clock):
                self._handle_event(evt, step_events)


    def run(self, max_ticks: int = 100) -> List[EventRecord]:
        """Runs the simulation continuously until max ticks or empty queue."""
        self.is_running = True
        all_run_events: List[EventRecord] = []
        start_tick = self.clock
        while self.is_running and (self.clock - start_tick) < max_ticks:
            if not self.event_queue and all(getattr(m, 'is_idle', lambda: True)() for m in self.managers.values()):
                # Engine stopping condition if all managers are idle and queue is empty
                break
            events = self.step()
            all_run_events.extend(events)

        self.is_running = False
        return all_run_events
    
    def pause(self) -> None:
        self.is_running =False

    def reset(self) -> None:
        """Resets the simulation engine clock, event queue, logs, and manager states."""
        self.clock = 0
        self.is_running = False
        self.event_queue.clear()
        self.global_event_log.clear()
        self.set_seed(self.seed)
        
        for manager in self.managers.values():
            manager.reset()

    def get_system_snapshot(self) -> Dict[str, Any]:
        """Compiles a complete snapshot of all managers for dashboard updates."""
        return {
            "clock": self.clock,
            "queue_length": len(self.event_queue),
            "managers": {
                name: manager.snapshot() for name, manager in self.managers.items()
            }
        }

    def get_system_metrics(self) -> Dict[str, Any]:
        """Gathers runtime metrics across all managers for analytics and export."""
        return {
            name: manager.metrics() for name, manager in self.managers.items()
        }

class RealController:
    """
    Adapter class fulfilling the ControllerAPI protocol for the Streamlit Dashboard,
    wrapping the underlying SimulationController discrete event engine.
    """

    supported_policies: Set[SchedulingPolicy] = {
        SchedulingPolicy.FCFS,
        SchedulingPolicy.SJF,
        SchedulingPolicy.SRTF,
        SchedulingPolicy.ROUND_ROBIN,
        SchedulingPolicy.PRIORITY,
    }

    def __init__(self, engine: Optional[SimulationController] = None):
        self.engine = engine if engine else SimulationController()

        

        # imported here instead of top of file to avoid circular import issues with src.core
        from src.managers.process_manager import ProcessManager
        from src.managers.memory_manager import MemoryManager
        from src.managers.file_manager import FileManager
        from src.managers.DeviceManager import DeviceManager
        from src.managers.SecurityManager import SecurityManager
        from src.managers.NetworkManager import NetworkManager
        from src.managers.parallel_manager import ParallelManager

        self.engine.register_manager(ProcessManager())
        self.engine.register_manager(MemoryManager())
        self.engine.register_manager(FileManager())
        self.engine.register_manager(DeviceManager())
        self.engine.register_manager(SecurityManager())
        self.engine.register_manager(NetworkManager())
        self.engine.register_manager(ParallelManager())

        self.current_config: Optional[RunConfig] = None
        self.run_id: Optional[str] = None
        self.status: RunStatus = RunStatus.NOT_LOADED

    def load(self, config: RunConfig) -> Snapshot:
        """Loads a new configuration, validates it, and resets simulation state."""
        errors = config.validate()
        if errors:
            raise ValueError(f"Invalid RunConfig: {', '.join(errors)}")

        if config.process.policy not in self.supported_policies:
            raise ValueError(f"Unsupported scheduling policy: {config.process.policy}")

        self.current_config = config
        self.run_id = f"run-{uuid.uuid4().hex[:8]}"
        self.engine.reset()
        self.engine.set_seed(config.seed)

        # Configure managers with new run settings

        # Load process manager workload based on scenario
        proc_mgr = self.engine.get_manager("Process")
        proc_mgr.configure({
                "policy": config.process.policy.value,
                "quantum_ms": config.process.quantum_ms,
                "context_switch_ms": config.process.context_switch_ms,
                "aging_interval": config.process.aging_interval,
            })
        if proc_mgr and config.scenario_id == "custom":
            if config.process.custom_workload:
                processes = []
                for p_dict in config.process.custom_workload:
                    processes.append(Process(
                        pid=str(p_dict["pid"]),
                        arrival_time=int(p_dict["arrival_time"]),
                        burst_time=int(p_dict["burst_time"]),
                        priority=int(p_dict.get("priority", 1)),
                        owner_id=str(p_dict.get("owner_id", "default_user")),
                        remaining_time=int(p_dict["burst_time"])
                    ))
                proc_mgr.load(processes)
        elif proc_mgr and config.scenario_id == "baseline":
            baseline_workload = [
                {"pid": "P1", "arrival_time": 0, "burst_time": 8, "priority": 3, "owner_id": "user1"},
                {"pid": "P2", "arrival_time": 1, "burst_time": 4, "priority": 1, "owner_id": "user1"},
                {"pid": "P3", "arrival_time": 2, "burst_time": 9, "priority": 4, "owner_id": "user1"},
                {"pid": "P4", "arrival_time": 3, "burst_time": 5, "priority": 2, "owner_id": "user1"},
            ]
            processes = [
                Process(
                    pid=str(p["pid"]),
                    arrival_time=int(p["arrival_time"]),
                    burst_time=int(p["burst_time"]),
                    priority=int(p.get("priority", 1)),
                    owner_id=str(p.get("owner_id", "default_user")),
                    remaining_time=int(p["burst_time"])
                ) for p in baseline_workload
            ]
            proc_mgr.load(processes)
        else:
            # ProcessConfig has no attribute "workload file"
            workload_file = getattr(config.process, "workload_file", "data/processes.csv")
            try:
                processes = load_and_validate_processes(workload_file)
                if hasattr(proc_mgr, "load_processes"):
                    proc_mgr.load(processes)
            except Exception:
                pass
            
        # Load memory manager workload based on scenario id
        mem_mgr = self.engine.get_manager("Memory")
        mem_mgr.configure({
                "algorithm": config.memory.algorithm.value,
                "page_size": config.memory.page_size,
                "total_frames": config.memory.total_frames,
                "fault_latency": config.memory.fault_latency,
            })
        if mem_mgr and config.scenario_id == "custom":
            if config.memory.trace:
                mem_mgr.load(config.memory.trace)
        elif mem_mgr and config.scenario_id == "baseline":
            mem_mgr.load([0x0040, 0x10A0, 0x0044, 0x20B0])


        # FILE MANAGER TEST CONFIGURATION WITH DEFAULT VALUES
        file_mgr = self.engine.get_manager("File")
        if file_mgr and (config.files.io_requests or config.files.initial_files):
            file_mgr.configure({})
            file_mgr.load({
                "files": config.files.initial_files,
                "io_requests": config.files.io_requests,
            })
        elif file_mgr and config.scenario_id == "baseline":
            file_mgr.configure({})
            file_mgr.load({
                "files": [
                    {"path": "/system.log", "owner_id": "root", "permissions": "rw-", "content": "Init OS"}
                ],
                "io_requests": [
                    {"arrival_time": 1, "op": "READ", "path": "/system.log", },
                    {"arrival_time": 3, "op": "WRITE", "path": "/system.log", "content": " - P1 access",}
                ]
            })

        # DEVICE MANAGER CONFIGURATION: custom requests from the Scenario Builder, otherwise the baseline requests
        dev_mgr = self.engine.get_manager("Device")
        if dev_mgr and config.devices.io_requests:
            dev_mgr.configure({"disk_policy": config.devices.disk_policy.value})
            dev_mgr.load({"io_requests": config.devices.io_requests})
        elif dev_mgr and config.scenario_id == "baseline":
            dev_mgr.configure({"disk_policy": config.devices.disk_policy.value})
            dev_mgr.load({
                "io_requests": [
                    {"request_id": "REQ-1", "device_id": "DISK_1", "arrival_time": 1, "burst_time": 3, "operation_type": "READ:45"},
                    {"request_id": "REQ-2", "device_id": "PRINTER_1", "arrival_time": 2, "burst_time": 4, "operation_type": "PRINT"},
                    {"request_id": "REQ-3", "device_id": "KEYBOARD_1", "arrival_time": 3, "burst_time": 2, "operation_type": "INPUT"},
                    {"request_id": "REQ-4", "device_id": "DISK_1", "arrival_time": 4, "burst_time": 1, "operation_type": "READ:120"},
                    {"request_id": "REQ-5", "device_id": "DISK_1", "arrival_time": 5, "burst_time": 2, "operation_type": "READ:15"}
                ]
            })

        net_mgr = self.engine.get_manager("Network")
        if net_mgr:
            net_mgr.configure({
                "queue_policy": config.network.queue_policy.value,
                "buffer_capacity": config.network.buffer_capacity,
                "links": config.network.links,
            })
            if config.network.packets:
                net_mgr.load(config.network.packets)
            elif config.scenario_id == "baseline":
                net_mgr.load([
                    {"packet_id": "PKT-1", "source_node": "NodeA", "dest_node": "NodeC", "payload_size": 128, "ttl": 5, "priority": 1, "creation_time": 0},
                    {"packet_id": "PKT-2", "source_node": "NodeA", "dest_node": "NodeD", "payload_size": 64, "ttl": 4, "priority": 0, "creation_time": 0},
                    {"packet_id": "PKT-3", "source_node": "NodeB", "dest_node": "NodeC", "payload_size": 256, "ttl": 1, "priority": 2, "creation_time": 0},
                ])

        # Security manager baseline configuration
        sec_mgr = self.engine.get_manager("Security")
        if sec_mgr:
            sec_mgr.configure({"failed_login_threshold": 3})

        # Parallel manager configuration
        par_mgr = self.engine.get_manager("Parallel")
        par_mgr.configure({
            "parallel_run": config.parallel.parallel_run,
            "num_cores": config.parallel.num_cores,
            "distribution_policy": config.parallel.distribution_policy.value,
            "sync_enabled": config.parallel.sync_enabled,
            "overhead_per_dispatch": config.parallel.overhead_per_dispatch,
            "overhead_per_sync_wait": config.parallel.overhead_per_sync_wait,
           
            "processor_algorithm": config.process.policy.value,
            "aging_interval": config.process.aging_interval,
            "quantum": config.process.quantum_ms,
            "context_switch_cost": config.process.context_switch_ms,
            "sync_seed": config.seed
        })
        if par_mgr and config.scenario_id == "custom":
            processes = []
            for p_dict in config.process.custom_workload:
                processes.append(Process(
                    pid=str(p_dict["pid"]),
                    arrival_time=int(p_dict["arrival_time"]),
                    burst_time=int(p_dict["burst_time"]),
                    priority=int(p_dict.get("priority", 1)),
                    owner_id=str(p_dict.get("owner_id", "default_user")),
                    remaining_time=int(p_dict["burst_time"])
                ))
            par_mgr.load(processes)
        elif par_mgr and config.scenario_id == "baseline":
            baseline_workload = [
                {"pid": "P1", "arrival_time": 0, "burst_time": 8, "priority": 3, "owner_id": "user1"},
                {"pid": "P2", "arrival_time": 1, "burst_time": 4, "priority": 1, "owner_id": "user1"},
                {"pid": "P3", "arrival_time": 2, "burst_time": 9, "priority": 4, "owner_id": "user1"},
                {"pid": "P4", "arrival_time": 3, "burst_time": 5, "priority": 2, "owner_id": "user1"},
            ]
            processes = [
                Process(
                    pid=str(p["pid"]),
                    arrival_time=int(p["arrival_time"]),
                    burst_time=int(p["burst_time"]),
                    priority=int(p.get("priority", 1)),
                    owner_id=str(p.get("owner_id", "default_user")),
                    remaining_time=int(p["burst_time"])
                ) for p in baseline_workload
            ]
            par_mgr.load(processes)


        
        self.status = RunStatus.READY
        return self.snapshot()


    def step(self) -> StepResult:
        """Advances simulation by 1 step/tick. Requires status READY."""
        if self.status not in (RunStatus.READY, RunStatus.PAUSED, RunStatus.RUNNING):
            raise ControllerStateError("Cannot step simulation unless status is READY or PAUSED.")

        step_events = self._apply_failures() + self.engine.step()

        # Check if all work across managers is completed
        proc_mgr = self.engine.get_manager("Process")
        par_mgr = self.engine.get_manager("Parallel")
        if par_mgr.parallel_run == False:
            if proc_mgr and proc_mgr.is_finished():
                self.status = RunStatus.FINISHED
        else:
            if par_mgr and par_mgr.is_finished():
                self.status = RunStatus.FINISHED

        

        return StepResult(snapshot=self.snapshot(), events=step_events)

    def _apply_failures(self) -> List[EventRecord]:
        """Applies the failure/recovery events scheduled for the current tick to a device or a network link."""
        events: List[EventRecord] = []
        dev_mgr = self.engine.get_manager("Device")
        net_mgr = self.engine.get_manager("Network")
        for failure in self.current_config.failures:
            if int(failure["time"]) != self.engine.clock:
                continue
            target, failing = str(failure["target"]), failure["event"] == "fail"
            if net_mgr and target in net_mgr.links:
                manager, kind, states = "Network", "LINK", ("UP", "DOWN")
                change = net_mgr.fail_link if failing else net_mgr.recover_link
            elif dev_mgr and target in dev_mgr.devices:
                manager, kind, states = "Device", "DEVICE", ("AVAILABLE", "ERROR")
                change = dev_mgr.fail_device if failing else dev_mgr.recover_device
            else:
                continue  # unknown target: nothing to fail
            change(target)
            before, after = states if failing else states[::-1]
            events.append(EventRecord(
                timestamp=self.engine.clock,
                manager=manager,
                event_type=f"{kind}_{'FAILED' if failing else 'RECOVERED'}",
                entity_id=target,
                action=failure["event"].upper(),
                previous_state=before,
                new_state=after,
                outcome="SUCCESS",
                explanatory_message=f"Scheduled {failure['event']} of {target} at {self.engine.clock} ms",
            ))
        return events

    def run(self, until_tick: Optional[int] = None) -> StepResult:
        """Steps simulation until finished or target tick reached."""
        if self.status not in (RunStatus.READY, RunStatus.PAUSED, RunStatus.RUNNING):
            raise ControllerStateError("Cannot run simulation unless status is READY.")

        self.status = RunStatus.RUNNING
        accumulated_events: List[EventRecord] = []
        while self.status == RunStatus.RUNNING:
            if until_tick is not None and self.engine.clock >= until_tick:
                self.status = RunStatus.PAUSED
                break
            res = self.step()
            accumulated_events.extend(res.events)
            if self.status == RunStatus.FINISHED:
                break

        return StepResult(snapshot=self.snapshot(), events=accumulated_events)

    def pause(self) -> Snapshot:
        if self.status == RunStatus.RUNNING:
            self.status = RunStatus.PAUSED
        self.engine.pause()
        return self.snapshot()
    
    def reset(self) -> Snapshot:
        """Restarts current config at tick 0. Requires loaded run."""
        if self.current_config is None:
            raise ControllerStateError("No configuration loaded to reset.")
        return self.load(self.current_config)

    def snapshot(self) -> Snapshot:
        """Builds a UI-compatible Snapshot structure for the dashboard."""
        if not self.current_config or not self.run_id:
            return Snapshot(
                run_id="",
                tick=0,
                status=RunStatus.NOT_LOADED,
                config=RunConfig(),
                metrics={},
            )

        # Gather metrics from managers and wrap into Metric dataclasses
        raw_metrics = self.engine.get_system_metrics()
        formatted_metrics: Dict[str, Dict[str, Metric]] = {}

        for mgr_name, mgr_metrics in raw_metrics.items():
            formatted_metrics[mgr_name] = {}
            for metric_key, val in mgr_metrics.items():
                formatted_metrics[mgr_name][metric_key] = Metric(
                    value=float(val),
                    unit=METRIC_UNITS.get(metric_key) or ("ms" if "time" in metric_key else ("%" if "utilization" in metric_key else "")),
                )

        return Snapshot(
            run_id=self.run_id,
            tick=self.engine.clock,
            status=self.status,
            config=self.current_config,
            metrics=formatted_metrics,
        )