from typing import Dict, List, Any, Optional
from src.core.base_manager import BaseManager
from src.core.models import PageFrame, Process
from src.core.events import EventRecord



class MemoryManager(BaseManager):
    def __init__(self):
        """
        Initializes all object fields to defaults
        Might change later depening on what bahavior we want
        """
        super().__init__("Memory")
        self.is_configured: bool = False
        self.algorithm: str = ""
        self.page_size: int = 0
        self.total_frames: int = 0
        self.fault_latency: float = 0.0 # Penalty for page fault

        self.current_time: float = 0.0
        self.frames: List[PageFrame] = [] # List of all frames
        self.fault_latencies: Dict[str, int] = {} # Each process that is in a fault latency and the duration left
        self.fifo_queue: List[str] = []
        self.page_table: Dict[int, int] = {} # Stores page table
        
        self.trace: List[int] = [] # Stores trace list
        self.trace_pointer: int = 0 # Keeps track of the trace address that each process is on

        # Metrics
        self.total_requests: int = 0
        self.page_fault_count: int = 0
        self.hit_count: int = 0
        self.eviction_count: int = 0

        self._last_step_tick: Optional[int] = None



    # Exposed manager API methods
    def configure(self, config: Dict[str, Any]) -> None:
        """Initialize memory settings from configuration dictionary"""
        if not config:
            raise ValueError("Configuration dictionary is empty")
        
        # Extract configuration fields with default fallback values
        self.algorithm = config.get("algorithm", "FIFO")
        self.page_size = config.get("page_size", 0)
        self.fault_latency = config.get("fault_latency", 0)
        self.total_frames = config.get("total_frames", 0)
        
        # Initialize empty physical frames
        self.frames = [
        PageFrame(
            frame_id=i, 
            page_number=None,
            is_modified=False,
            last_accessed=0,
            load_tick=0
        )for i in range(self.total_frames)]

        # Mark manager as configured for the controller
        self.is_configured = True

    def load(self, input_data: List[Any]) -> None:
        """Pre-populates memory frames, initializes per-process page tables, and loads address traces before simulation begins"""
        self.current_time = 0.0
        self.page_fault_count = 0
        
        # Reset all physical frames to empty state
        for frame in self.frames:
            frame.pid = None
            frame.page_number = None
            frame.is_modified = False
            frame.last_accessed = 0
            frame.load_tick = 0    

        # Load trace addresses
        raw_addrs = input_data
        if raw_addrs:
            for address in raw_addrs:
                # Convert hex string to int, else convert regular int string to int
                addr = int(address, 16) if isinstance(address, str) and address.startswith("0x") else int(address)
                self.trace.append(addr)

    def reset(self) -> None:
        """
        Return the manager to initial state without discarding the workload
        Resets the clock, fault metrics, physical frames, page tables, and trace pointers
        """
        self.current_time = 0.0
        self.page_fault_count = 0
        self.total_requests = 0
        self.hit_count = 0
        self.eviction_count = 0
        self.trace_pointer = 0
        self.fifo_queue.clear()
        self.fault_latencies.clear()
        self.page_table.clear()
        self.trace.clear()
        self._last_step_tick = None
        
        # Clear all physical frames back to an unallocated state
        for frame in self.frames:
            frame.pid = None
            frame.page_number = None
            frame.is_modified = False
            frame.last_accessed = 0
            frame.load_tick = 0

    def step(self, current_time: float, running_process: Optional[Process] = None) -> List[EventRecord]:
        """
        Advance memory simulation by one tick
        Updates the internal clock and processes memory requests or active fault latencies for this tick
        """
        self.current_time = current_time
        events: List[EventRecord] = []
        # Unallocated memory of recently terminated processes
        # if terminated_processes:
        #     events.extend(self._unallocate_frames(terminated_processes))
        
        # Gaurds against multi core runs decrementing counters multiple times per step
        if self._last_step_tick != current_time:
            self._last_step_tick = current_time
            # Decrment fault latency countdowns
            events.extend(self._update_fault_latency())

        # Process virtual address lookups, hits, faults, and replacements
        events.extend(self._process_page_requests(running_process))

        return events

    def run(self, stop_condition: Optional[Any] = None) -> List[EventRecord]:
        """
        Continuously execute simulation steps until all process address traces 
        are fully consumed, fault penalties are resolved, or a stop condition is met
        """
        all_events: List[EventRecord] = []
        
        if not self.is_configured:
            return all_events

        while not self.is_finished():
            # Check stop condition if provided
            if stop_condition is not None:
                if callable(stop_condition) and stop_condition(self):
                    break

            # Advance simulation by 1 tick
            step_events = self.step(self.current_time)
            all_events.extend(step_events)
            self.current_time += 1

        return all_events
    
    def snapshot(self) -> Dict[str, Any]:
        """
        Capture a snapshot of the current physical memory state, 
        per-process page tables, trace progress, and fault metrics
        """
        return {
            "current_time": self.current_time,
            "algorithm": self.algorithm,
            "page_size": self.page_size,
            "total_frames": self.total_frames,
            "total_requests": self.total_requests,
            "hit_count": self.hit_count,
            "page_fault_count": self.page_fault_count,
            "eviction_count": self.eviction_count,
            # Capture global physical frame table state
            "frames": [
                {
                    "frame_id": frame.frame_id,
                    "page_number": frame.page_number,
                    "is_modified": frame.is_modified,
                    "last_accessed": frame.last_accessed,
                    "load_tick": frame.load_tick,
                }
                for frame in self.frames
            ],
            # Capture page table mappings
            "page_table": self.page_table,
            # Capture current progress of per-process address traces
            "trace_pointer": self.trace_pointer,
            "trace": self.trace,
            # Capture active fault latencies if any processes are currently blocked
            "fault_latencies": self.fault_latencies
        }

    def metrics(self) -> Dict[str, Any]:
        """
        Return comprehensive memory subsystem performance metrics, 
        including hit/fault counts, operational rates, and physical frame utilization
        """
        
        # Calculate hit/fault rates based on request counts
        hit_rate = 0.0
        fault_rate = 0.0
        if self.total_requests > 0:
            fault_rate = ((self.page_fault_count * 1.0) / self.total_requests) * 100
            hit_rate = ((self.hit_count * 1.0) / self.total_requests)  * 100

        # Gather other metrics
        allocated_frames = sum(1 for f in self.frames if f.page_number is not None)
        free_frames = self.total_frames - allocated_frames
        utilization = (allocated_frames / self.total_frames) if self.total_frames > 0 else 0.0

        hit_cost = 1
        fault_cost = hit_cost + self.fault_latency
        total_cost = (self.hit_count * hit_cost) + (self.page_fault_count * fault_cost)
        avg_access_time = (total_cost / self.total_requests) if self.total_requests > 0 else 0.0
        return {
            "total_memory_references": self.total_requests,
            "avg_access_time": round(avg_access_time, 4),
            "total_frames": self.total_frames,
            "frame_utilization": round(utilization, 4),

            "page_hits": self.hit_count,
            "page_hit_rate": round(hit_rate, 4),
            "page_faults": self.page_fault_count,
            "page_fault_rate": round(fault_rate, 4),
            
            "total_cost": total_cost,
            "eviction_count": self.eviction_count,
            "allocated_frames": allocated_frames,
            "free_frames": free_frames,
            
        }

    def validate(self) -> List[str]:
        """
        Validate memory manager configuration parameters
        Returns a list of error messages if validation fails or an empty list if valid
        """
        errors: List[str] = []

        # Validate replacement algorithm selection
        algorithm = self.algorithm
        supported_algorithms = {"FIFO", "LRU"}
        if not algorithm:
            errors.append(f"No algorithm given: Must be one of {supported_algorithms}")
        else:
            if algorithm not in supported_algorithms:
                errors.append(f"Unsupported replacement algorithm: '{algorithm}': Must be one of {supported_algorithms}")

        # Validate page size: must be a positive integer and standard power of 2
        page_size = self.page_size
        if not page_size:
            errors.append(f"No page size given")
        else:
            if not isinstance(page_size, int) or page_size <= 0:
                errors.append(f"Invalid page_size: '{page_size}': Must be a positive integer")
            elif (page_size & (page_size - 1)) != 0:
                errors.append(f"Invalid page_size: '{page_size}': Must be a power of 2")

        # Validate total frames count
        total_frames = self.total_frames
        if not total_frames:
            errors.append(f"No frame count given")
        else:
            if not isinstance(total_frames, int) or total_frames <= 0:
                errors.append(f"Invalid total_frames: '{total_frames}': Must be a positive integer greater than 0")

        return errors
    
    def export(self, export_format: str = "json") -> Any:
        """
        Produce results, event metrics, and state data
        """
        format_lower = export_format.lower()
        
        # Compile export json
        export_data = {
            "manager": self.name,
            "configuration": {
                "algorithm": self.algorithm,
                "page_size": self.page_size,
                "total_frames": self.total_frames,
                "fault_latency": self.fault_latency,
            },
            "metrics": self.metrics(),
            "snapshot": self.snapshot(),
            "frames": [
                {
                    "frame_id": f.frame_id,
                    "page_number": f.page_number,
                    "is_modified": f.is_modified,
                    "last_accessed": f.last_accessed,
                    "load_tick": f.load_tick,
                }
                for f in self.frames
            ]
        }

        if format_lower == "json":
            return export_data
        elif format_lower == "csv":
            # CSV formatting for physical frames
            csv_lines = ["frame_id,page_number,is_modified,last_accessed,load_tick"]
            for f in self.frames:
                csv_lines.append(
                    f"{f.frame_id},{f.page_number},{f.is_modified},{f.last_accessed},{f.load_tick}"
                )
            return "\n".join(csv_lines)
        else:
            raise ValueError(f"Unsupported export format: {export_format}. Use 'json' or 'csv'.")

    def is_finished(self) -> bool:
        """
        Returns True when all addresses have been fully consumed 
        and there are no pending page fault latencies
        """
        # Check if traces exist and pointer has reached the end
        if self.trace and self.trace_pointer < len(self.trace):
            return False
        
        # Continue if any processes are still blocked on fault latencies
        if self.fault_latencies:
            if any(remaining > 0 for remaining in self.fault_latencies.values()):
                return False

        return True

    # Manager helper functions
    def _unallocate_frames(self, terminated_processes: List[Process] ) -> List[EventRecord]:
        events: List[EventRecord] = []

        if not terminated_processes:
            return events

        terminated_pids = {p.pid for p in terminated_processes}

        for f in self.frames:
            if f.pid in terminated_pids:
                t_pid = f.pid
                f.pid = None
                f.page_number = None
                f.is_modified = False
                f.last_accessed = 0
                f.load_tick = 0
                
                events.append(EventRecord(
                    timestamp=self.current_time,
                    manager="Memory",
                    event_type="FRAME_UNALLOCATED",
                    entity_id=f.frame_id,
                    action="FREE",
                    previous_state="ALLOCATED",
                    new_state="FREE",
                    outcome="SUCCESS"
                ))

                if f.frame_id in self.fifo_queue:
                    self.fifo_queue.remove(f.frame_id)
        return events

    def _update_fault_latency(self) -> List[EventRecord]:
        """
        Decrement active page fault countdowns for blocked processes, 
        handle fault resolution when penalties expire, and generate shared event records.
        """
        events: List[EventRecord] = []
        resolved_pids: List[str] = []

        if not self.trace:
            return events

        # Decrement fault latency countdown for each process currently blocked on a page fault
        for pid, remaining_ticks in self.fault_latencies.items():
            if remaining_ticks > 0:
                self.fault_latencies[pid] = remaining_ticks - 1
                
                # Check if the fault latency penalty has completed
                if self.fault_latencies[pid] <= 0:
                    resolved_pids.append(pid)

        # Clean up resolved latencies and emit fault resolution events
        for pid in resolved_pids:
            del self.fault_latencies[pid]

            events.append(EventRecord(
                timestamp=(self.current_time),
                manager="Memory",
                event_type="PAGE_FAULT_RESOLVED",
                entity_id=pid,
                action="UNBLOCK",
                previous_state="WAITING",
                new_state="READY",
                outcome="SUCCESS"
            ))

        return events
    
    def _process_page_requests(self, running_process: Optional[Process]) -> List[EventRecord]:
        """
        Process virtual address lookups for active processes, handling hits,
        page faults, FIFO/LRU replacements, and fault latency blocking.
        """
        events: List[EventRecord] = []

        if not self.trace:
            return events
        
        if not running_process or running_process.state.value != "RUNNING":
            return events
    
        pid = running_process.pid
        trace = self.trace

        # Skip blocked processes
        if pid in self.fault_latencies and self.fault_latencies[pid] > 0:
            return events

        # Skip processed all traces
        if self.trace_pointer >= len(trace):
            return events

        address = trace[self.trace_pointer]
        page_number = address // self.page_size
        self.total_requests += 1


        # Page hit
        if page_number in self.page_table:
            self.hit_count += 1
            frame_id = self.page_table[page_number]
            
            # Update frame access timestamp for LRU
            for f in self.frames:
                if f.frame_id == frame_id:
                    f.last_accessed = self.current_time
                    break

            # Advance trace pointer on hit
            self.trace_pointer += 1

            events.append(EventRecord(
                timestamp=self.current_time,
                manager="Memory",
                event_type="PAGE_HIT",
                entity_id=pid,
                action="ACCESS",
                previous_state="RUNNING",
                new_state="RUNNING",
                outcome="SUCCESS"
            ))
        
        # Page fault
        else:
            self.page_fault_count += 1
            target_frame = None

            # Search for an unallocated physical frame first
            target_frame = next((f for f in self.frames if f.page_number is None), None)
            
            # Evict a victim frame if memory is full
            if target_frame is None:
                # LRU Policy
                if self.algorithm == "LRU":
                    target_frame = min(self.frames, key=lambda f: (f.last_accessed, f.load_tick, f.frame_id))
                    self.eviction_count += 1

                # FIFO Policy
                else:
                    frame_ids = {f.frame_id for f in self.frames}
                    self.fifo_queue = [fid for fid in self.fifo_queue if fid in frame_ids]
                    if self.fifo_queue:
                        victim_fid = self.fifo_queue.pop(0)
                        target_frame = next(f for f in self.frames if f.frame_id == victim_fid)
                    else:
                        # Fallback if queue desyncs
                        target_frame = min(self.frames, key=lambda f: (f.load_tick, f.frame_id))
                    self.eviction_count += 1

                # Remove old page mapping from the page table
                if target_frame.page_number is not None:
                    old_page = target_frame.page_number
                    if old_page in self.page_table:
                        del self.page_table[old_page]

            # Load new virtual page into the target physical frame
            target_frame.page_number = page_number
            target_frame.is_modified = False
            target_frame.last_accessed = self.current_time
            target_frame.load_tick = self.current_time

            # Map page in the process page table
            self.page_table[page_number] = target_frame.frame_id

            # Track frame load order for FIFO
            if self.algorithm == "FIFO":
                if target_frame.frame_id not in self.fifo_queue:
                    self.fifo_queue.append(target_frame.frame_id)

            # Advance trace pointer and trigger fault latency blocking state
            self.trace_pointer = self.trace_pointer + 1
            if self.fault_latency != 0:
                self.fault_latencies[pid] = self.fault_latency
            events.append(EventRecord(
                timestamp=self.current_time,
                manager="Memory",
                event_type="PAGE_FAULT",
                entity_id=pid,
                action="BLOCK",
                previous_state="READY",
                new_state="WAITING",
                outcome="SUCCESS",
                duration_or_cost=self.fault_latency,
                explanatory_message=f"Process {pid} blocked referencing {address} in page {page_number}"
            ))

            if self.fault_latency == 0:
                events.append(EventRecord(
                    timestamp=(self.current_time),
                    manager="Memory",
                    event_type="PAGE_FAULT_RESOLVED",
                    entity_id=pid,
                    action="UNBLOCK",
                    previous_state="WAITING",
                    new_state="READY",
                    outcome="SUCCESS"
                ))


        return events



    
