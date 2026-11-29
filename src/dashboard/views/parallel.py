from src.dashboard.manager_view import ManagerView

# Layout for the spec 4.7 visuals; each region fills in once a Parallel manager is registered with the controller.
VIEW = ManagerView(
    name="Parallel",
    manager="Parallel",
    regions=("Multicore Gantt chart", "Task-dependency graph", "Per-core utilization", "Synchronization timeline",
             "Speedup and efficiency", "Load balance"),
)
