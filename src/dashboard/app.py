import streamlit as st

from src.core.controller_api import ControllerAPI
from src.dashboard.config_sidebar import render_global_settings, render_load_panel
from src.dashboard.manager_view import render_manager_tab, render_sidebar_section, ManagerView
#from src.dashboard.mock_controller import MockController
from src.core.controller import RealController
from src.dashboard.views import VIEWS
from src.dashboard.views.comparison import render_comparison
from src.dashboard.event_explorer import render_event_explorer
from src.dashboard.export import render_export
from src.dashboard.overview import render_overview
from src.dashboard.run_controls import render_simulation_settings
from src.dashboard.testing_center import render_testing_center

TABS = [
    "Overview",
    *[view.name for view in VIEWS],
    "Testing Center",
    "Comparison",
    "Event Explorer",
    "Export",
]


def get_controller() -> ControllerAPI:
    if "controller" not in st.session_state:
        st.session_state.controller = RealController()
    return st.session_state.controller


def render_sidebar(controller: ControllerAPI) -> None:
    with st.sidebar:
        st.header("Run configuration")
        with st.expander("Global", expanded=True):
            render_global_settings()
        for view in VIEWS:
            if view.name != "Scenario Builder": # Don't render scenario builder in config sidebar
                render_sidebar_section(view)
        st.divider()
        render_load_panel(controller)

def render_placeholder(name: str) -> None:
    st.subheader(name)
    st.info(f"The {name} view is coming soon.")


def main() -> None:
    st.set_page_config(page_title="OS Simulator", layout="wide")
    controller = get_controller()
    render_sidebar(controller)
    snapshot = controller.snapshot()
    events = st.session_state.get("events", [])

    st.title("OS Simulator")
    render_simulation_settings()

    views = {view.name: view for view in VIEWS}
    for tab, name in zip(st.tabs(TABS), TABS):
        with tab:
            if name == "Overview":
                render_overview(controller, snapshot, events)
            elif name in views:
                render_manager_tab(views[name], snapshot, events)
            elif name == "Testing Center":
                render_testing_center()
            elif name == "Comparison":
                render_comparison()
            elif name == "Event Explorer":
                render_event_explorer(events)
            elif name == "Export":
                render_export(snapshot, events)
            else:
                render_placeholder(name)
