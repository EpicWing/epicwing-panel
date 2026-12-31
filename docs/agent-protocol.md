# Agent protocol (version 1)

The agent connects **outbound** to the panel, so a node needs no open port.
Endpoint: `ws://<panel>/api/agent/ws` (use `wss://` behind a reverse proxy for remote nodes).

## Enrollment (once)

`POST /api/agent/enroll` with `{"token", "public_key", "agent_version"}`.
`public_key` is the raw 32-byte Ed25519 public key, base64 encoded. The private key never
leaves the node. The token is single use and valid for one hour.

## Connection

1. Panel to agent: `{"type": "challenge", "nonce": "<base64, 32 random bytes>"}`
2. Agent to panel: `{"type": "auth", "node_id": "<uuid>", "signature": "<base64>"}`
   - `signature` is the Ed25519 signature over the bytes
     `"epicwing-agent-auth-v1\n" + node_id + "\n" + nonce`
   - `node_id` is the lowercase UUID string returned by the enrollment, `nonce` the decoded bytes
3. Panel to agent: `{"type": "auth_ok"}`. On failure the panel closes with code 1008.
   The node is already marked online when `auth_ok` is sent.
4. Agent to panel, every 10 seconds:
   `{"type": "heartbeat", "cpu_total", "ram_total_mb", "disk_total_mb",
   "cpu_percent", "ram_used_mb", "disk_used_mb", "agent_version"}`
5. Panel to agent: `{"type": "heartbeat_ack"}`, or `{"type": "error", ...}` for an invalid message.

## Rules

- Messages are text frames with at most 16 KiB.
- The panel must receive the auth message within 10 seconds and a message at least every
  30 seconds, otherwise it closes the connection.
- One connection per node, a newer connection replaces the older one (close code 1012).
- A node counts as online while its last heartbeat is at most 30 seconds old.
- After 10 failed authentications from one IP within 15 minutes the panel refuses that IP.

## Commands (panel to agent)

1. Panel to agent: `{"type": "command", "id": "<hex>", "action": "<action>", "params": {...}}`
   with `action` one of `container.create`, `container.start`, `container.stop`,
   `container.remove`, `proxy.apply`, `proxy.status` (see below). The agent validates `params` itself and never runs anything else.
2. Agent to panel: `{"type": "result", "id": "<same id>", "ok": true, "data": {...}}`
   or `{"type": "result", "id": "...", "ok": false, "error": "<reason>", "code": "<CODE>"}`.
   `code` is optional and stable (`PORT_IN_USE`, `CONTAINER_MISSING`, `BACKUP_RUNNING`,
   `NODE_BUSY`, `NETWORK_MISSING`); the panel turns it into a short message for users and keeps `error` (the raw
   text) for the logs and for admins. The panel does not acknowledge results.

- The panel accepts a result only from the node the command was sent to and waits at most
  90 seconds, 32 minutes for `container.create` and `container.install`. A closed or
  replaced connection fails all open commands of that node.
- `container.create` checks first whether the image (by digest when it is pinned in
  `image_digests`) is on the node and pulls it when it is not, with a timeout of 30 minutes.
  `docker create` itself never pulls under its short timeout.
- Commands and heartbeats share the connection, so the agent must read while it waits.
- Containers are only created, installed and started while the server network
  `epicwing-servers` exists (Docker network with `enable_icc=false`). The agent tries to
  create it when it is missing and otherwise fails with `NETWORK_MISSING`, so no server
  ever runs in Docker's default bridge.

## Web hosting (agent 0.4.0 and newer)

The panel sends these actions only to agents that report `agent_version` 0.4.0 or newer.
Web hosting is off unless the node's `policy.json` has a `web` section with
`"enabled": true`. While it is off, `proxy.apply` and web servers fail and
`proxy.status` answers `{"enabled": false}`.

Each node runs one reverse proxy (Caddy) in the container `epicwing-proxy`. It publishes
host ports 80 and 443 on the web `bind_ip`, gets certificates from Let's Encrypt via
HTTP-01 or TLS-ALPN-01 and only for the domains the panel sent. Each web server gets its
own internal network `ew-web-<name>` (a /29 from the web subnet, no route out), which
only the server and the proxy join. Web servers stay in `epicwing-servers` for outgoing
traffic and publish no ports.

- `container.create` takes `"web": true` for a web server. `ports` must be empty then.
  `container.remove` also removes the server's internal network.
- `proxy.apply` with `{"domains": [{"domain", "server", "port"}, ...]}` is the complete
  list of domains of this node. It replaces the previous list, so the panel sends it after
  every change and after every reconnect. Sending the same list again changes nothing.
  - `domain`: lowercase host name, IDN in punycode, no wildcard, no IP address, unique.
  - `server`: the container name of the web server, `port`: the port it listens on.
  - At most 2000 domains. Unknown fields are rejected.
  - Result: `{"domains": <count>, "reloaded": <bool>}`. A running proxy loads the new
    config through Caddy's admin API without dropping connections; it is only created
    again when the web section of the policy changed (image, address, ports).
- `proxy.status` with `{}` or `{"offset": <n>}` reports the proxy and one page of domains:
  `{"enabled", "running", "current", "acme_ca", "image", "total", "offset", "next",
  "domains": [{"domain", "server", "state", "not_after", "issuer", "staging", "error"}]}`.
  - `state` is `active`, `expired` or `pending` (no certificate yet). `not_after` is
    RFC 3339 in UTC. `error` is the last certificate error from the proxy log and only
    set while the domain has no valid certificate.
  - `current` is false when the running proxy does not match the policy yet; the next
    `proxy.apply` fixes that.
  - A page has at most 20 domains, so the result stays below the 16 KiB frame limit.
    `next` is the offset of the next page or -1.

`policy.json`, optional section (defaults shown, `bind_ip` falls back to the policy's
`bind_ip` and must be a public address of the node):

```json
"web": {
  "enabled": true,
  "bind_ip": "203.0.113.10",
  "http_port": 8080,
  "https_port": 8443,
  "subnet": "10.213.0.0/16",
  "proxy_image": "caddy:2.11.9-alpine@sha256:<digest>",
  "proxy_caps": ["NET_BIND_SERVICE"],
  "acme_email": "ops@example.com",
  "acme_ca": "production",
  "data_dir": "/var/lib/epicwing/proxy"
}
```

`http_port` and `https_port` are the ports inside the proxy container. `proxy_caps` may
only contain `NET_BIND_SERVICE`; the official Caddy image needs it because its binary
carries that file capability, an image without it can use `[]`. `acme_ca` is
`production` or `staging`. A broken web section turns web hosting off and is logged,
game servers keep working.

## Console and state

- Panel to agent (commands): `console.watch` and `console.unwatch` with `{"name"}`, and
  `console.input` with `{"name", "data"}` (one line, no control characters).
- Panel to agent (installation): `container.install` with the server name, exact runtime
  image, installer image and entrypoint, environment, resource limits and the egg's
  installation script. The agent runs the script in a short-lived installer container
  with the server data directory mounted at `/home/container`; the server container
  remains stopped until installation succeeds. Both images must be explicitly allowed
  by the node policy.
- Agent to panel, unprompted and not acknowledged:
  `{"type": "console", "name", "data"}` with output chunks of at most 2000 bytes, and
  `{"type": "state", "name", "state", "exit_code"}` with `state` one of `running`, `exited`,
  `removed`, `created`. The agent also sends the state of all managed containers once after
  connecting.
- The panel accepts these frames only for containers of the node that sent them.
- While a console is watched, the agent also sends `stats` frames every two seconds:
  `{"type":"stats","name","cpu_percent","memory_used_bytes","memory_limit_bytes",
  "disk_used_bytes","network_rx_bytes","network_tx_bytes"}`. Network values are
  cumulative Docker counters; the panel calculates the current rate.

## SFTP login (agent asks the panel)

The agent runs an SFTP server and never decides alone who may log in.

1. Agent to panel: `{"type": "sftp_auth", "id": "<any>", "fingerprint": "SHA256:...", "server": "<id prefix>"}`
   where `server` is the SFTP user name: the first 4 to 36 hex characters of the server ID.
2. Panel to agent: `{"type": "sftp_auth_result", "id": "<same>", "ok": true, "server": "<full id>", "write": false}`.
   On `ok: false` there is no reason. `write` is true only with the `files.write` permission.
- The key must belong to an active account that has `files.read` on exactly one server of this node.
- SFTP needs the node's SFTP port reachable from outside, unlike the rest of the protocol.

3. Agent to panel, after the SSH login completed: `{"type": "sftp_login", "fingerprint": "SHA256:...", "server": "<full id>"}`.
   The panel writes the audit entry `sftp.login` and sets "last used" on the key. Rejected checks
   are audited by the panel itself as `sftp.login_rejected`, without a reason.
