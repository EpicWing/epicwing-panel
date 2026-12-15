"""Answers the enroll call of the agent like the panel does. Used by the Windows CI
job that tests install-windows.ps1."""

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = self.path == "/api/agent/enroll" and body.get("token") == "ci-token"
        self.send_response(201 if ok else 403)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        answer = {"node_id": "00000000-0000-4000-8000-000000000001", "node_name": "ci"}
        self.wfile.write(json.dumps(answer if ok else {"detail": "bad token"}).encode())

    def log_message(self, *args):
        sys.stderr.write("fake panel: " + (args[0] % args[1:]) + "\n")


HTTPServer(("127.0.0.1", 8010), Handler).serve_forever()
