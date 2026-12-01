# Discrete-Event OS Simulator

An interactive, multi-layered Operating System simulator built for OS class.

## Live Demo

- View the latest, live version of our simulator dashboard here: https://csc-301-os-simulator.streamlit.app
- Deployed using [Streamlit Community Cloud](https://streamlit.io/cloud)

## Managers

| Manager | What it simulates |
|---|---|
| Process | FCFS, SJF, SRTF, Round Robin (quantum and context-switch cost), Priority with aging |
| Memory | Paging with FIFO and LRU replacement and page-fault latency |
| File System | Hierarchical in-memory file system with permissions |
| Security | Users, roles, rwx permissions, login sessions, alerts, append-only audit log |
| Device | Disk, printer and keyboard queues; FCFS, SSTF and SCAN disk scheduling; failure and recovery |
| Network | Nodes, links and packets; FIFO and Priority queues; shortest-path routing with rerouting; buffers and drops |
| Parallel | Planned for the final submission |

## Dashboard

Tabs: Overview, one workspace per manager, Scenario Builder, Testing Center, Comparison, Event Explorer and Export. Each manager tab has its own run, reset and test controls.

## How to Use the Simulator

### 1. How the `baseline` Scenario Works
- Selecting **`baseline`** in the left **Run configuration** sidebar loads a pre-built, deterministic starter workload from `data/` (4 processes, sample memory addresses, `/system.log`, demo users `u_admin` and `u_guest`, 3 hardware devices with 5 queued requests, and a 4-node network with 3 queued packets).
- Set a **Seed** (`0` by default) so repeated runs produce identical results.
- Always click the red **`Load and reset`** button at the bottom of the left sidebar after changing the scenario, seed, or any policy setting.

### 2. Running Each Manager
Use the playback bar at the top of any manager workspace (**Play** `▶`, **Pause** `⏸`, **Step** `>|` for 1 tick, **Fast-Forward** `>>|` to run to completion, or **Reset** `↻`):

- **Process:** In the left **Process** panel, pick a **Scheduling policy** (`FCFS`, `SJF`, `SRTF`, `Round Robin`, or `Priority with aging`), adjust **Time quantum (ms)** or **Context switch cost (ms)**, click **`Load and reset`**, and click `>>|` to view the CPU Gantt chart and wait/turnaround metrics.
- **Memory:** In the left **Memory** panel, set **Page replacement** (`FIFO` or `LRU`), frame count, page size, and fault latency, click **`Load and reset`**, and run `>>|` to inspect page hits, faults, evictions, and frame occupancy.
- **File System:** Click **`Load and reset`**, open the **File System** tab, and click `>>|` to execute queued file operations and inspect the **Live File Hierarchy Tree**, node metadata, and **Operation log**.
- **Security:** Open the **Security** tab and log in using the demo credentials (`u_admin` / `demo_admin_pass` for `ADMIN`, or `u_guest` / `demo_guest_pass` for `GUEST`). Enter a resource path (e.g., `/docs/notes.txt`), pick a permission (`r`, `w`, `x`), and click **`Check access`** to verify allowed/denied decisions, alerts, and the audit log.
- **Device:** In the left **Device** panel, choose a **Disk scheduling policy** (`FCFS`, `SSTF`, or `SCAN`), click **`Load and reset`**, and click `>>|` to compare seek distance (`cyl`), wait times, and the `DISK_1` head-movement plot.
- **Network:** In the left **Network** panel, select a **Network queue policy** (`FIFO` or `Priority queuing`), click **`Load and reset`**, and click `>>|`. Use the **Fail `<Edge>`** buttons (such as **`Fail NodeB-NodeC`**) to test dynamic shortest-path rerouting and packet drops.
- **Comparison & Event Explorer:** Use **Comparison** to run side-by-side `FIFO` vs. `LRU` or all-policy CPU batch benchmarks on identical inputs, and **Event Explorer** to filter cross-manager events or export CSV/JSON reports on the **Export** tab.


## 3. Integrated Acceptance Scenario (`integrated`)
- **What it simulates:** Runs a single scripted end-to-end workload (`data/integrated_scenario.json`) that makes all six OS managers interact simultaneously under a shared virtual clock (`t = 0` to completion).
- **How it functions:**
  - **Security & File System:** Logs in `u_alice`, `u_guest`, and `u_admin` at `t = 0`. Allows `P2` (`u_alice`) to read and write `/report.txt` at `t = 1` and `t = 4`, while blocking and logging `P3` (`u_guest`, read-only) when it attempts an unauthorized write at `t = 9`.
  - **Process & Memory:** Schedules four processes (`P1–P4`) under **Round Robin** (`2 ms` quantum) while resolving virtual memory accesses under **LRU** (`3` frames, `4096`-byte pages), blocking running processes for `2 ms` on each page fault.
  - **Network Link Failure & Rerouting:** Sends packets (`PKT-1` through `PKT-4`) toward `NodeC`. When link `NodeB-NodeC` fails at `t = 6`, `PKT-2` and `PKT-3` dynamically reroute through `NodeD`; once the link recovers at `t = 10`, `PKT-4` resumes using `NodeB-NodeC`.
  - **Device Failure & Recovery:** `P1` starts disk request `REQ-1` on `DISK_1` at `t = 11`. When `DISK_1` fails at `t = 13`, `REQ-1` terminates as `FAILED` and `P1` returns to the ready queue, while `REQ-2` (arriving at `t = 14`) waits until `DISK_1` recovers at `t = 15`.
- **How to use it:** Select **`integrated`** from the **Scenario** dropdown in the left **Run configuration** sidebar, click **`Load and reset`**, and step through tick-by-tick (`>|`) or run to completion (`>>|`) while watching the **Overview** or **Event Explorer** tabs.

### 4. Parallel Computing Engine (`ParallelManager`)
- **What it simulates:** Models multicore job execution across **1, 2, or 4 CPU cores** (`src/managers/parallel_manager.py`), wrapping processes into `Job` units and tracking per-core Gantt timelines, dispatch overhead, and multicore scaling metrics.
- **How it functions:**
  - **Workload Distribution Policies:** Supports **`GLOBAL_READY_QUEUE`** (idle cores pull dynamically from a single shared ready queue) and **`ROUND_ROBIN`** (arriving jobs are assigned statically across cores in round-robin order).
  - **Per-Core Scheduling & Blocking:** Supports `FCFS`, `SJF`, `SRTF`, `ROUND_ROBIN`, and `PRIORITY` (with optional aging and context-switch costs) across cores, and coordinates with the Memory, File, and Device managers to block and unblock individual cores' active jobs on page faults or I/O waits.
  - **Performance Metrics:** Calculates parallel makespan ($T_p$), speedup ($S = T_1 / T_p$ when sequential baseline $T_1$ is provided), parallel efficiency ($E = S / p$), load imbalance ($\max\text{busy} - \text{avg}\text{busy}$), and per-core utilization (`core_0_util`–`core_3_util`).
- **How to use it:** Open the **Parallel** settings in the left sidebar, enable **Parallel Run**, choose **1, 2, or 4 cores** and a **Distribution Policy**, click **`Load and reset`**, and run the simulation in the **Parallel** workspace tab to inspect the multicore Gantt chart and speedup metrics.


### 3. Using the Scenario Builder
1. Open the **Scenario Builder** tab and set **Scenario** to **`custom`** (or edit from the loaded table).
2. Double-click any cell in **1. Process Workload**, **2. Memory Trace**, or **3. Other Scenario Inputs** (file scripts, users/policies, device requests, network links/packets) to edit values, use the bottom empty row to add entries, or upload a CSV/JSON process workload.
3. Click **`Load and reset`** in the left sidebar to validate and load your custom scenario into all manager workspaces.

## Project Structure

- `src/core/`: Shared data model, event schema, base manager, and simulation controller
- `src/managers/`: Subsystem managers (process, memory, file system, device, network, security)
- `src/dashboard/`: Streamlit dashboard, run configuration sidebar, and per-manager views
- `streamlit_app.py`: Dashboard entry point (used locally and by Streamlit Community Cloud)
- `docs/`: Data model and event schema documentation
- `tests/`: Automated unit and integration tests
- `data/`: Baseline input CSV and JSON scenario files
- `expected_results/`: Hand-worked expected values for the tests

## Setup Instructions

1. Clone repository: `git clone https://github.com/OS-Simulator-Organization/os-simulator-project.git`
2. Create virtual environment: `python3 -m venv .venv`
3. Activate virtual environment:
   - Mac/Linux: `source .venv/bin/activate`
   - Windows: `.venv\Scripts\activate`
4. Install dependencies: `pip install -r requirements.txt`
5. Run unit tests: `pytest`
6. Run the dashboard locally: `streamlit run streamlit_app.py`

## Testing

- The dashboard's Testing Center tab runs each manager's suite, the integration tests and the boundary cases, with pass/fail and expected vs. actual values.
- `expected_results/` holds hand-worked values the tests check against. See its README.

## Known Limitations

- The parallel-computing component is not implemented yet.
- The integrated acceptance scenario is not available yet.
- The file manager cannot run a command script and has no `ls` or `rmdir` command yet.
- Loading a workload from a file fails silently.
- The Scenario Builder cannot import memory traces separately.
- The Testing Center shows expected and actual values only for failed tests.


