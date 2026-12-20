"""End-to-end test of a Windows node against a real panel, run by the Windows CI job.

The panel runs on the same Windows machine (127.0.0.1:8010). This script does what an
administrator does in the web interface: add a node, run the Windows install command,
create a server from the bundled "Paper for Windows" egg, install and start it, and
check that players could connect. Then the live console, the file manager and a backup
with restore. It talks to the same API as the browser.

Usage: python windows_e2e.py <path of install-windows.ps1> <path of epicwing-agent.exe>
"""

import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import time

import httpx
from websockets.sync.client import connect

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


def check_console(panel: "Panel", sid: str) -> None:
    """Opens the live console like the browser does and runs a command in it."""
    ticket = panel.call("POST", f"/api/servers/{sid}/console/ticket")["ticket"]
    url = f"{PANEL.replace('http', 'ws', 1)}/api/servers/{sid}/console?ticket={ticket}"
    marker = "e2e-console-check"
    with connect(url, additional_headers={"Origin": PANEL}, open_timeout=30) as ws:
        ws.send(json.dumps({"type": "input", "data": f"say {marker}"}))
        deadline = time.monotonic() + 60
        seen = ""
        while time.monotonic() < deadline:
            try:
                msg = json.loads(ws.recv(timeout=5))
            except TimeoutError:
                continue
            if msg.get("type") == "error":
                raise SystemExit(f"console error: {msg.get('message')}")
            if msg.get("type") == "output":
                seen = (seen + msg.get("data", ""))[-20000:]
                if marker in seen:
                    print("the console shows output and runs commands")
                    return
    raise SystemExit(f"{marker!r} did not show up in the console:\n{seen[-2000:]}")


def write_text(panel: "Panel", sid: str, path: str, text: str) -> None:
    data = base64.b64encode(text.encode()).decode()
    panel.call("PUT", f"/api/servers/{sid}/files/content", json={"path": path, "data": data})


def read_text(panel: "Panel", sid: str, path: str) -> str:
    raw = panel.call("GET", f"/api/servers/{sid}/files/content", params={"path": path})
    return base64.b64decode(raw["data"]).decode()


def names(panel: "Panel", sid: str, path: str) -> set[str]:
    listing = panel.call("GET", f"/api/servers/{sid}/files", params={"path": path})
    return {e["name"] for e in listing["entries"]}


def check_files(panel: "Panel", sid: str) -> None:
    """Folder, write, list, rename and delete through the file manager."""
    panel.call("POST", f"/api/servers/{sid}/files/folder", json={"path": "e2e"})
    write_text(panel, sid, "e2e/a.txt", "hello from the file manager\n")
    if names(panel, sid, "e2e") != {"a.txt"}:
        raise SystemExit(f"unexpected listing of e2e: {names(panel, sid, 'e2e')}")
    panel.call(
        "POST", f"/api/servers/{sid}/files/rename", json={"path": "e2e/a.txt", "to": "e2e/b.txt"}
    )
    if read_text(panel, sid, "e2e/b.txt") != "hello from the file manager\n":
        raise SystemExit("the renamed file has the wrong content")
    panel.call("POST", f"/api/servers/{sid}/files/delete", json={"path": "e2e", "recursive": True})
    if "e2e" in names(panel, sid, ""):
        raise SystemExit("the folder e2e is still there after deleting it")
    print("folder, write, list, rename and delete work")


def check_backup(panel: "Panel", sid: str) -> None:
    """Creates a backup, changes a file, restores the backup and checks the file."""
    panel.call("PATCH", f"/api/servers/{sid}", json={"backup_limit": 2})
    write_text(panel, sid, "marker.txt", "before\n")
    backup = panel.call("POST", f"/api/servers/{sid}/backups", json={"name": "e2e"})
    bid = backup["id"]

    def finished():
        b = panel.call("GET", f"/api/servers/{sid}/backups/{bid}")
        if b["status"] == "failed":
            raise SystemExit(f"backup failed: {b['error']}")
        return b if b["status"] == "ok" else None

    b = wait("the backup", finished, 300, 3)
    print(f"backup done, {b['size_bytes']} bytes")

    write_text(panel, sid, "marker.txt", "after\n")
    panel.call("POST", f"/api/servers/{sid}/files/delete", json={"path": "eula.txt"})
    panel.call("POST", f"/api/servers/{sid}/backups/{bid}/restore")

    def restored():
        r = panel.call("GET", f"/api/servers/{sid}/backups/{bid}/restore")
        if r["state"] == "failed":
            raise SystemExit(f"restore failed: {r['error']}")
        return r if r["state"] == "ok" else None

    wait("the restore", restored, 300, 3)
    if read_text(panel, sid, "marker.txt") != "before\n":
        raise SystemExit("marker.txt does not have the content from the backup")
    if "eula.txt" not in names(panel, sid, ""):
        raise SystemExit("eula.txt did not come back with the restore")
    panel.http.delete(f"/api/servers/{sid}/backups/{bid}").raise_for_status()
    print("restore brought back the old files, backup deleted")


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
        # A test build: its own checksum instead of the one of the release.
        "EPICWING_AGENT_SHA256": hashlib.sha256(open(agent, "rb").read()).hexdigest(),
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
    write_text(panel, sid, "eula.txt", "eula=true\n")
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

    props = read_text(panel, sid, "server.properties")
    if f"server-port={PORT}" not in props:
        raise SystemExit(f"the panel did not write the port into server.properties:\n{props}")
    print("server.properties has the port from the panel")

    step("Live console: a command and its output")
    check_console(panel, sid)

    step("Stopping the server")
    panel.call("POST", f"/api/servers/{sid}/power", json={"action": "stop"})
    wait(
        "the stop",
        lambda: panel.call("GET", f"/api/servers/{sid}")["status"] == "offline",
        120,
    )

    step("File manager")
    check_files(panel, sid)

    step("Backup and restore")
    check_backup(panel, sid)

    step("Deleting the server")
    panel.http.delete(f"/api/servers/{sid}").raise_for_status()
    print("\nWindows end-to-end test passed")


if __name__ == "__main__":
    main()
