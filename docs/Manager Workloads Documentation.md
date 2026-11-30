# Manager Workloads Documentation
### This document describes how each manager accepts and processes workloads, including Scenario Builder input schemas and validation rules.

## Scenario Builder & Workload Ingestion
The dashboard's **Scenario Builder** (scenario_builder.py and scenario_inputs.py) collects, validates, and converts custom workloads into the structures expected by RealController and each manager's load() method. Scenarios can be edited interactively in tables, imported from files, or exported as a combined scenario.json bundle.

* **Process Workload Table & Import:**
  * **Columns:** pid (required, unique, must match ^P\d+$ such as P1), arrival_time (required integer >= 0), burst_time (required integer > 0), priority (optional integer, defaults to 1), and owner_id (optional string, defaults to "default_user").
  * **Import Formats:** Accepts .csv or .json files via read_workload_file().
* **Additional Scenario Input Tables (INPUT_KINDS):**
  * **Memory Trace (trace):** Single address column accepting hex (0x...) or non-negative decimal addresses. Imports .txt (one address per non-comment line), .csv, or .json.
  * **File Script (file_script):** Columns arrival_time (int >= 0), op (CREATE, READ, WRITE, DELETE), path (must start with /), content (optional), and is_dir (optional bool). Imports .csv, .json, or .txt scripts using either <arrival_time> <OP> <path> [content] or <OP> <path> [content] (automatically mapping MKDIR/MKFILE $\rightarrow$ CREATE, CAT $\rightarrow$ READ, and RMDIR/RM $\rightarrow$ DELETE).
  * **Users and Policies (users):** Columns user_id (unique), username, role, and permissions (comma-separated list from r, w, x, admin, network). Imports .json or .csv and loads directly into SecurityManager with default credential demo_default_pass.
  * **Device Requests (device_requests):** Columns request_id (unique), device_id (DISK_1, PRINTER_1, KEYBOARD_1), arrival_time (int >= 0), burst_time (int >= 1), and operation_type (e.g., READ:<cylinder>). Imports .json or .csv.
  * **Network Links (links):** Columns src, dst (src != dst), bandwidth (int >= 1), latency (int >= 0), and status (UP or DOWN). Replaces the default 4-node topology when populated; leaving it empty keeps the default network. Imports .json or .csv.
  * **Packets (packets):** Columns packet_id (unique), source_node, dest_node, payload_size (int >= 1), ttl (int >= 1), priority (int >= 0), and creation_time (int >= 0). Imports .json or .csv.
  * **Failure Events (failures):** Columns time (int >= 0), target (link edge like NodeB-NodeC or device ID like DISK_1), and event (fail or recover). Imports .json or .csv and triggers scheduled mid-run failures/recoveries in RealController._apply_failures().
* **Validation & Application:** Clicking **Validate & Apply Scenario** runs validate_workload() and validate_rows(), blocking invalid entries with row-specific error messages. Valid inputs are cleaned (clean_rows()) and stored in st.session_state (pending_scenario = "custom") to be loaded when **Load and reset** is pressed.

---

## Process Manager
* **Accepted Workload Format (load(input_data)):** Accepts a List[Process] (constructed from baseline presets, CSV/JSON files, or validated Scenario Builder custom_workload records).
* **Initialization & Ordering:** Resets each process to ProcessState.NEW with remaining_time = burst_time, clears queues/metrics, and sorts workload chronologically by arrival_time.

## Parallel Manager
* **Accepted Workload Format (load(input_data)):** Accepts a List[Process] (the same workload list used by ProcessManager) and wraps each process into a Job (J1, J2, ...) tracked in self.jobs and self.job_order.
* **Configuration & Core Setup:** Configured via configure(config) with num_cores (1, 2, or 4), distribution_policy (GLOBAL_READY_QUEUE or ROUND_ROBIN), processor_algorithm (FCFS, SJF, SRTF, ROUND_ROBIN, or PRIORITY), quantum, context_switch_cost, aging_interval, and overhead_per_dispatch.
## Memory Manager
* **Accepted Workload Format (load(input_data)):** Accepts a List[Any] representing a virtual memory address trace (hexadecimal strings like "0x0040" or decimal integers/strings from Scenario Builder's trace table or baseline presets), converted into integer addresses in self.trace alongside algorithm (FIFO or LRU), page_size, total_frames, and fault_latency.
* **Initialization:** Clears page_table, fifo_queue, fault_latencies, trace_pointer (0), and resets all PageFrame slots to unallocated (page_number = None).


## File Manager
* **Accepted Workload Format (load(initial_state)):** Accepts a Dict[str, Any] containing:
  * "files": Initial file dictionaries (path, owner_id, permissions, content) populated into the in-memory FileNode tree rooted at /.
  * "io_requests": Scheduled file operation dictionaries (arrival_time, op/operation, path, content, is_dir) supplied by Scenario Builder's file_script table or baseline presets

## Device Manager
* **Accepted Workload Format (load(input_data)):** Accepts either a List[DeviceRequest] or a Dict with "io_requests" (from Scenario Builder's device_requests table or baseline presets), where each entry defines request_id, device_id (DISK_1, PRINTER_1, or KEYBOARD_1), arrival_time, burst_time, and operation_type (e.g., "READ:45", "PRINT", "INPUT"). Service durations are tracked in request_remaining_time.

## Network Manager
* **Accepted Workload Format (load(input_data)):** Accepts either a List[Packet] or a Dict containing optional topology overrides (nodes, links, buffer_capacity) and "packets" (packet_id, source_node/source, dest_node/destination, payload_size/size, ttl/hop_limit, priority, creation_time) from Scenario Builder's links/packets tables or baseline presets.
* **Buffer Admission:** Enqueues incoming packets into packet_buffer (PacketStatus.QUEUED) up to buffer_capacity; packets arriving when len(packet_buffer) >= buffer_capacity are immediately marked PacketStatus.DROPPED and appended to dropped_packets.

## Security Manager
* **Accepted Workload Format (load(input_data)):** Accepts a List[User] (user_id, username, role, permissions) from Scenario Builder's users table or scenario files to register/update users in self.users (alongside built-in u_admin and u_guest accounts) and assigns hashed demonstration credentials in demo_credentials. Scenario configurations also supply "logins" (user_id, demo_secret) executed at load time to establish active SecurityContext sessions.