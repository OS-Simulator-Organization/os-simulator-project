import json
import re
import pandas as pd
import streamlit as st
from typing import Any, Dict, List, Tuple
from src.dashboard.manager_view import ManagerView
from src.core.controller_api import RunConfig, Snapshot
from src.core.models import User
from src.dashboard.config_sidebar import SCENARIO
from src.dashboard.scenario_inputs import KINDS as INPUT_KINDS, clean_rows, split_permissions, validate_rows
from src.dashboard.views.security import get_security_manager

DEFAULT_WORKLOAD = [
    {"pid": "P1", "arrival_time": 0, "burst_time": 8, "priority": 3, "owner_id": "user1"},
    {"pid": "P2", "arrival_time": 1, "burst_time": 4, "priority": 1, "owner_id": "user1"},
    {"pid": "P3", "arrival_time": 2, "burst_time": 9, "priority": 4, "owner_id": "user1"},
    {"pid": "P4", "arrival_time": 3, "burst_time": 5, "priority": 2, "owner_id": "user1"},
]
REQUIRED_COLUMNS = ["pid", "arrival_time", "burst_time"]



def validate_workload(df: pd.DataFrame) -> List[str]:
    """Validates custom process workload"""
    if df.empty:
        return ["Workload cannot be empty."]
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        return [f"Missing required column(s): {', '.join(missing)}."]

    errors = []
    if not df["pid"].is_unique:
        errors.append("Process IDs must be unique.")

    pid_format = re.compile(r"^P\d+$")

    arrival = pd.to_numeric(df["arrival_time"], errors="coerce")
    burst = pd.to_numeric(df["burst_time"], errors="coerce")
    for i, pid in enumerate(df["pid"]):
        if pd.isna(pid) or not str(pid).strip():
            errors.append(f"Row {i + 1}: Process ID cannot be empty.")
        else:
            pid_str = str(pid).strip()
            if not pid_format.match(pid_str):
                errors.append(f"Row {i + 1} ('{pid_str}'): Process ID must follow the 'P#' format (e.g., P1, P2).")
                
        if pd.isna(arrival.iloc[i]) or arrival.iloc[i] < 0:
            errors.append(f"P{i + 1}: Arrival time must be >= 0.")
        if pd.isna(burst.iloc[i]) or burst.iloc[i] <= 0:
            errors.append(f"P{i + 1}: Burst time must be > 0.")
    return errors


def to_workload(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """Turns a validated table into the records expected by the controller."""
    workload = df.reindex(columns=[*REQUIRED_COLUMNS, "priority", "owner_id"])
    workload["priority"] = pd.to_numeric(workload["priority"], errors="coerce").fillna(1)
    workload["owner_id"] = workload["owner_id"].astype(object).fillna("default_user")
    return workload.to_dict(orient="records")

def read_workload_file(uploaded_file) -> pd.DataFrame:
    if uploaded_file.name.endswith(".csv"):
        return pd.read_csv(uploaded_file)
    return pd.DataFrame(json.load(uploaded_file))

def render_scenario_builder(snapshot: Snapshot) -> None:
    state = st.session_state
    st.write("Double-click cells to edit. Use the bottom empty row to add. Select rows to delete.")
    
    if "current_workload" not in state:
        state.current_workload = pd.DataFrame(DEFAULT_WORKLOAD)
        state.editor_version = 0

    # Process table builder
    st.markdown("### 1. Process Workload")
    st.write("(Hex or Decimal, Empty cells permitted)")
    edited_workload_df = st.data_editor(
        state.current_workload,
        num_rows="dynamic",
        width="stretch",
        key=f"process_editor_{state.editor_version}",
    )

    # Process import file region
    uploaded_file = st.file_uploader("Import Process Workload (JSON/CSV)", type=["json", "csv"])
    if uploaded_file is not None and uploaded_file.file_id != state.get("imported_file_id"):
        state.imported_file_id = uploaded_file.file_id
        try:
            state.current_workload = read_workload_file(uploaded_file)
            state.editor_version += 1  
            st.success("File imported successfully!")
        except Exception as e:
            st.error(f"Import failed: {e}")

    # Other scenario inputs: file script, users, device requests, links, packets, failure events
    st.markdown("### 2. Other Scenario Inputs")
    other_inputs = {kind.key: render_input_table(kind) for kind in INPUT_KINDS}

    # Button that validates and loads scenario
    if st.button("Validate & Apply Scenario", type="primary"):
        workload_errors = validate_workload(edited_workload_df)
        input_errors = [error for kind in INPUT_KINDS for error in validate_rows(kind, other_inputs[kind.key])]

        all_errors = workload_errors + input_errors
        if all_errors:
            for err in all_errors:
                st.error(err)
        else:
            state["custom_workload"] = to_workload(edited_workload_df)
            apply_other_inputs(other_inputs)
            state["pending_scenario"] = "custom"
            st.success("Scenario validated! Press Load and reset in the sidebar to run it.")

    scenario = {"processes": to_workload(edited_workload_df), **other_inputs}
    st.download_button("Download scenario (JSON)", json.dumps(scenario, indent=2, default=str), "scenario.json",
                       "application/json", key="scenario-download")


def read_input_file(kind, uploaded_file) -> pd.DataFrame:
    """Parses .txt, .csv, or .json into a DataFrame matching kind.fields."""
    columns = [f.name for f in kind.fields]
    name = uploaded_file.name.lower()

    if name.endswith(".txt"):
        lines = [
            line.strip()
            for line in uploaded_file.getvalue().decode("utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if kind.key == "trace":
            rows = [{"address": line} for line in lines]
        elif kind.key == "file_script":
            rows = []
            for idx, line in enumerate(lines, start=1):
                parts = line.split(maxsplit=3)
                # Supports either "<arrival_time> <OP> <path> [content]" or "<OP> <path> [content]"
                if parts[0].isdigit():
                    arrival_time = int(parts[0])
                    op = parts[1].upper()
                    path = parts[2] if len(parts) > 2 else ""
                    rest = parts[3] if len(parts) > 3 else None
                else:
                    arrival_time = idx
                    op = parts[0].upper()
                    path = parts[1] if len(parts) > 1 else ""
                    rest = parts[2] if len(parts) > 2 else None

                is_dir = op == "MKDIR"
                if op == "MKDIR":
                    op = "CREATE"
                elif op == "MKFILE":
                    op = "CREATE"
                elif op == "CAT":
                    op = "READ"
                elif op == "RMDIR":
                    op = "DELETE"
                    is_dir = True
                elif op == "RM":
                    op = "DELETE"

                rows.append({
                    "arrival_time": arrival_time,
                    "op": op,
                    "path": path,
                    "content": rest if not is_dir else None,
                    "is_dir": is_dir,
                })
        else:
            raise ValueError(f".txt import is not supported for {kind.title}.")
        return pd.DataFrame(rows, columns=columns)

    if name.endswith(".csv"):
        df = pd.read_csv(uploaded_file)
        return df.reindex(columns=columns)

    data = json.load(uploaded_file)
    if isinstance(data, dict):
        if kind.key in data:
            data = data[kind.key]
        elif kind.key == "device_requests" and "requests" in data:
            data = data["requests"]
        else:
            raise ValueError(f"JSON object must contain a '{kind.key}' list.")
    if not isinstance(data, list):
        raise ValueError("JSON root must be a list of records or an object containing the target list.")

    df = pd.DataFrame(data)
    return df.reindex(columns=columns)


def render_input_table(kind) -> List[Dict[str, Any]]:
    """An editable table for one input type, filled with its example rows the first time."""
    state = st.session_state
    table_key = f"scenario-{kind.key}"
    version_key = f"{table_key}-version"
    import_id_key = f"{table_key}-imported-id"
    columns = [f for f in kind.fields]


    if table_key not in state:
        state[table_key] = pd.DataFrame(list(kind.defaults), columns=[f.name for f in kind.fields])
    if version_key not in state:
        state[version_key] = 0

    with st.expander(f"{kind.title} ({len(state[table_key])} rows)"):
        st.caption(kind.note)

        edited = st.data_editor(
            state[table_key],
            num_rows="dynamic",
            width="stretch",
            key=f"{table_key}-editor-{state.get('editor_version', 0)}",
        )

        uploaded = st.file_uploader(
            f"Import {kind.title} ({kind.file_types.upper()})",
            type=kind.file_types,
            key=f"{table_key}-uploader",
        )
        if uploaded is not None and uploaded.file_id != state.get(import_id_key):
            state[import_id_key] = uploaded.file_id
            try:
                state[table_key] = read_input_file(kind, uploaded)
                state[version_key] += 1
                st.rerun()
            except Exception as e:
                st.error(f"Import failed: {e}")
        elif uploaded is None and state.get(import_id_key) is not None:
            # File was cleared via the uploader's 'x' button; restore defaults
            state[import_id_key] = None
            state[table_key] = pd.DataFrame(list(kind.defaults), columns=columns)
            state[version_key] += 1
            st.rerun()

    return clean_rows(edited.to_dict("records"))

def apply_other_inputs(other_inputs: Dict[str, List[Dict[str, Any]]]) -> None:
    """Hands each validated input to where it's used. read_config() passes the file script, device
    requests, links, packets and failure events to the controller; users go to the Security manager."""
    state = st.session_state

    def without_blanks(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [{key: value for key, value in row.items() if value is not None} for row in rows]

    state["custom_file_requests"] = without_blanks(other_inputs["file_script"])
    security = get_security_manager()
    security.load([
        User(user_id=row["user_id"], username=row["username"], role=str(row["role"]).upper(),
             permissions=split_permissions(row["permissions"]))
        for row in other_inputs["users"]
    ])
    for key in ("device_requests", "links", "packets", "failures"):
        state[f"custom_{key}"] = without_blanks(other_inputs[key])

def describe_config(config: RunConfig) -> str:
    return ("Add, edit, remove, import, and validate custom workloads, memory traces, file scripts, users, "
            "device requests, network links, packets and failure events.")

VIEW = ManagerView(
    name="Scenario Builder",
    manager="None",
    describe_config=describe_config,
    render_content=render_scenario_builder,
)