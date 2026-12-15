from app.agentlink import protocol
from app.services.nodes import image_mismatch


def test_windows_node_needs_windows_images():
    assert image_mismatch("windows", "epicwing/windows:java21") is None
    assert "Windows egg" in image_mismatch("windows", "ghcr.io/pterodactyl/yolks:java_21")


def test_linux_node_refuses_windows_images():
    assert image_mismatch("linux", "ghcr.io/pterodactyl/yolks:java_21") is None
    assert image_mismatch(None, "ghcr.io/pterodactyl/yolks:java_21") is None
    assert "Linux node" in image_mismatch("linux", "epicwing/windows:java21")


def test_heartbeat_platform_is_optional():
    base = {
        "type": "heartbeat",
        "cpu_total": 4,
        "ram_total_mb": 8000,
        "disk_total_mb": 100000,
        "cpu_percent": 1.0,
        "ram_used_mb": 100,
        "disk_used_mb": 100,
    }
    assert protocol.Heartbeat.model_validate(base).platform is None
    assert protocol.Heartbeat.model_validate({**base, "platform": "windows"}).platform == "windows"
