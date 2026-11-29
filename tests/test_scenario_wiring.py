"""Scenario Builder inputs reach the managers: disk policy, device requests, links, packets and failure events."""

from src.core.controller import RealController
from src.core.controller_api import DeviceConfig, DiskPolicy, NetworkConfig, RunConfig
from src.dashboard.views.comparison import DISK_EXAMPLE, NETWORK_EXAMPLE

LINKS = [{"src": "NodeA", "dst": "NodeB", "bandwidth": 100, "latency": 1, "status": "UP"},
         {"src": "NodeB", "dst": "NodeC", "bandwidth": 50, "latency": 2, "status": "UP"}]
PACKET = {"packet_id": "X1", "source_node": "NodeA", "dest_node": "NodeC", "pid": "P1", "payload_size": 10,
          "ttl": 5, "priority": 0, "creation_time": 3}


def run(config: RunConfig):
    controller = RealController()
    controller.load(config)
    return controller, controller.run(until_tick=200)


def test_sidebar_disk_policy_reaches_the_device_manager():
    controller = RealController()
    controller.load(RunConfig(devices=DeviceConfig(disk_policy=DiskPolicy.SCAN)))
    assert controller.engine.get_manager("Device").disk_policy == "SCAN"


def test_custom_device_requests_are_loaded():
    controller, _ = run(DISK_EXAMPLE)
    cylinders = [move["to"] for move in controller.engine.get_manager("Device").head_movements]
    assert cylinders == [100, 180, 90, 120]  # FCFS order


def test_custom_links_replace_the_default_topology_and_custom_packets_are_sent():
    controller, result = run(RunConfig(network=NetworkConfig(links=LINKS, packets=[PACKET])))
    assert list(controller.engine.get_manager("Network").links) == ["NodeA-NodeB", "NodeB-NodeC"]
    assert [e.entity_id for e in result.events if e.event_type == "PACKET_DELIVERED"] == ["X1"]


def test_failure_events_fail_and_recover_links_and_devices():
    failures = [{"time": 1, "target": "NodeB-NodeC", "event": "fail"},
                {"time": 2, "target": "DISK_1", "event": "fail"},
                {"time": 6, "target": "NodeB-NodeC", "event": "recover"},
                {"time": 4, "target": "NOT_A_DEVICE", "event": "fail"}]
    controller, result = run(RunConfig(network=NetworkConfig(links=LINKS, packets=[PACKET]), failures=failures))
    changes = [(e.timestamp, e.event_type, e.entity_id) for e in result.events
               if e.event_type.endswith(("_FAILED", "_RECOVERED"))]
    assert changes == [(1, "LINK_FAILED", "NodeB-NodeC"), (2, "DEVICE_FAILED", "DISK_1"),
                       (6, "LINK_RECOVERED", "NodeB-NodeC")]
    # The link was down when X1 was sent at 3 ms, so NodeC was unreachable and the packet was dropped.
    assert [e.entity_id for e in result.events if e.event_type == "PACKET_DROPPED"] == ["X1"]
    assert result.snapshot.metrics["Device"]["device_failures"].value == 1


def test_network_example_queues_packets():
    _, result = run(NETWORK_EXAMPLE)
    assert len([e for e in result.events if e.event_type == "PACKET_DELIVERED"]) == 4
