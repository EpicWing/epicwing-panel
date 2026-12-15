"""End-to-end test of a Windows node against a real panel, run by the Windows CI job.

The panel runs on the same Windows machine (127.0.0.1:8010). This script does what an
administrator does in the web interface: add a node, run the Windows install command,
create a server from the bundled "Paper for Windows" egg, install and start it, and
check that players could connect. It talks to the same API as the browser.

Usage: python windows_e2e.py <path of install-windows.ps1> <path of epicwing-agent.exe>
"""

import base64
import os
import socket
import subprocess
import sys
import time

import httpx

PANEL = "http://127.0.0.1:8010"
EMAIL = "admin@example.com"
PASSWORD = os.environ["E2E_PASSWORD"]
PORT = 25050


def step(text: str) -> None:
    print(f"\n==> {text}", flush=True)


def wait(what: str, check, timeout: float, every: float = 2.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = check()
        if last:
            return last
        time.sleep(every)
    raise SystemExit(f"timed out after {timeout:.0f}s waiting for {what} (last: {last!r})")


class Panel:
    def __init__(self) -> None:
        self.http = httpx.Client(base_url=PANEL, headers={"Origin": PANEL}, timeout=60)
        r = self.http.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
        r.raise_for_status()
        self.http.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        self.user_id = r.json()["user"]["id"]

    def call(self, method: str, path: str, **kw):
        r = self.http.request(method, path, **kw)
        if r.status_code >= 400:
            raise SystemExit(f"{method} {path} -> {r.status_code}: {r.text}")
        return r.json() if r.content else None


def main() -> None:
    script, agent = sys.argv[1], sys.argv[2]
    panel = Panel()

    step("Adding the node in the panel")
    created = panel.call(
        "POST",
        "/api/nodes",
        json={"name": "Windows CI", "port_range_start": 25000, "port_range_end": 25100},
    )
    node_id = created["node"]["id"]
    token = created["enrollment"]["token"]

    step("Running the Windows install command")
    env = {
        **os.environ,
        "EPICWING_PANEL": PANEL,
        "EPICWING_ENROLL_TOKEN": token,
        "EPICWING_PORTS": "25000-25100",
        "EPICWING_AGENT_FILE": agent,
    }
    # Like a user who opens Windows PowerShell: no module path of PowerShell 7.
    env.pop("PSModulePath", None)
    command = f"Get-Content -Raw '{script}' | Invoke-Expression"
    subprocess.run(["powershell", "-NoProfile", "-Command", command], env=env, check=True)

    step("Waiting until the node is online as a Windows node")

    def node_ready():
        n = panel.call("GET", f"/api/nodes/{node_id}")
        return n if n["status"] == "online" and n.get("platform") == "windows" else None

    node = wait("the node", node_ready, 90)
    print(f"node online: agent {node['agent_version']}, {node['ram_total_mb']} MB RAM")

    step("Adding a port and creating a server from 'Paper for Windows'")
    panel.call(
        "POST", f"/api/nodes/{node_id}/allocations", json={"ip": "127.0.0.1", "port_start": PORT}
    )
    allocation = next(
        a for a in panel.call("GET", f"/api/nodes/{node_id}/allocations") if a["port"] == PORT
    )
    eggs = panel.call("GET", "/api/eggs")
    egg = next(e for e in eggs if e["name"] == "Paper for Windows")
    linux_egg = next(e for e in eggs if not e["docker_image"].startswith("epicwing/windows:"))
    r = panel.http.post(
        "/api/servers",
        json={
            "name": "wrong egg",
            "owner_id": panel.user_id,
            "node_id": node_id,
            "egg_id": linux_egg["id"],
            "allocation_id": allocation["id"],
        },
    )
    if r.status_code != 409:
        raise SystemExit(f"a Linux egg on a Windows node must be refused, got {r.status_code}")
    print(f"Linux egg refused: {r.json()['detail']}")
    server = panel.call(
        "POST",
        "/api/servers",
        json={
            "name": "Paper on Windows",
            "owner_id": panel.user_id,
            "node_id": node_id,
            "egg_id": egg["id"],
            "allocation_id": allocation["id"],
            "memory_mb": 2048,
            "cpus": 2,
        },
    )
    sid = server["id"]

    step("Installing (downloads Java and Paper)")
    panel.call("POST", f"/api/servers/{sid}/install")

    def installed():
        s = panel.call("GET", f"/api/servers/{sid}")
        if s["status"] == "error":
            raise SystemExit(f"install failed: {s.get('last_error')}")
        return s if s["status"] == "offline" else None

    wait("the install", installed, 600, 5)

    step("Accepting the EULA through the file manager, then starting")
    data = base64.b64encode(b"eula=true\n").decode()
    panel.call("PUT", f"/api/servers/{sid}/files/content", json={"path": "eula.txt", "data": data})
    panel.call("POST", f"/api/servers/{sid}/power", json={"action": "start"})

    def reachable():
        s = panel.call("GET", f"/api/servers/{sid}")
        if s["status"] in ("error", "offline"):
            raise SystemExit(f"server stopped: {s['status']} {s.get('last_error')}")
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=3):
                return s
        except OSError:
            return None

    s = wait(f"Minecraft on port {PORT}", reachable, 600, 5)
    print(f"server status {s['status']}, port {PORT} answers")

    raw = panel.call(
        "GET", f"/api/servers/{sid}/files/content", params={"path": "server.properties"}
    )
    props = base64.b64decode(raw["data"]).decode()
    if f"server-port={PORT}" not in props:
        raise SystemExit(f"the panel did not write the port into server.properties:\n{props}")
    print("server.properties has the port from the panel")

    step("Stopping and deleting the server")
    panel.call("POST", f"/api/servers/{sid}/power", json={"action": "stop"})
    wait(
        "the stop",
        lambda: panel.call("GET", f"/api/servers/{sid}")["status"] == "offline",
        120,
    )
    panel.http.delete(f"/api/servers/{sid}").raise_for_status()
    print("\nWindows end-to-end test passed")


if __name__ == "__main__":
    main()
