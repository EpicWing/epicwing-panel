# Security review 2026-12

Scope: the whole repository at commit `2713c04` (panel 0.4.0-beta): Python backend,
Go agent, Vue/TypeScript frontend, installers and the commit history.

Result: no finding of the highest severity. Auth, sessions, permissions, the agent
protocol and file access were checked path by path and hold. Below is what was found,
what changed in this branch, and what stays open with a reason.

Severity here means: **high** = usable without an account or stolen credentials and
leading to data loss or a privilege escalation; **medium** = needs a certain network
position or configuration, effect is an outage or a wrong attribution; **low** =
hygiene, defence in depth, supply chain.

## Fixed in this branch

### Real client address behind a CDN or a second proxy (medium)

`nginx` forwarded its own peer address as `X-Forwarded-For`, and the panel read the peer
address of the connection. Directly behind the shipped nginx that is the real client
(uvicorn trusts `127.0.0.1`). With Cloudflare or another proxy in front, it is the
address of the CDN: the per-IP limit for sign-in (20 failures per 15 minutes) then is one
bucket for all users, so 20 wrong passwords lock out everybody for 15 minutes, and the
audit log records the CDN instead of the attacker.

- `scripts/install-panel.sh` gained `--real-ip-from` and `--real-ip-header` (or
  `EPICWING_REAL_IP_FROM` / `EPICWING_REAL_IP_HEADER`). It writes `set_real_ip_from` and
  `real_ip_header` for the given networks, checks every value against a character set and
  against a list of known header names before it reaches the file.
- `docs/INSTALL.md` documents it, with the Cloudflare example.
- The client address now comes from one function, `app/services/client_ip.py`, instead of
  five local copies (`auth.py`, `password_reset.py`, `two_factor.py`, `api_keys.py`,
  `audit.py`, and the two WebSocket modules). One rule, one place to change it.

### Password reset used its IP budget for successful requests (medium)

Every request counted against the per-IP budget of 10 per 15 minutes, whether it sent a
mail or not. Behind NAT, an office or a CDN, one address ran out of budget for all of its
users at once.

- Requests for an unknown or disabled address now count as probes (same 10 per 15
  minutes), requests that really send a mail have their own budget (20 per 15 minutes),
  and the per-address limit (3 per 15 minutes) stays as it was. Nothing of this is
  visible in the answer: every input still gets the same 202.

### Security headers for the API, Content-Security-Policy (low)

`/api/` answers had no HSTS, `X-Frame-Options`, `nosniff` or `Referrer-Policy`, and the
app shipped without a CSP. Both nginx variants (installer and the sample in the docs) now
send the full set for `/api/` and for the pages, plus a CSP that allows only same-origin
scripts, inline styles (Vue and CodeMirror need them), `data:`/`blob:` images and
`https:`/`wss:` connections (the direct file transfers run against the node hostnames).

### Short encryption key (low)

`EPICWING_SECRET_KEY` had a minimum length of 32 characters, `EPICWING_ENCRYPTION_KEY`
had none, although it protects the stored SMTP password, database passwords and TOTP
secrets. The panel now writes a warning to its log at every start if the key is shorter.
It does not refuse to start on purpose: a new key cannot decrypt the old data, so the
operator has to re-enter those secrets, and a container restart must not turn into a
broken panel.

### Reproducible dependency set (low)

`backend/requirements.lock` pins every package of the run that passed the test suite.
The installer keeps installing from `pyproject.toml`, so a pin without a wheel for a
target system cannot block an installation.

### Limits in process memory (low, documented)

The counters for sign-in attempts and the one-time tickets live in the memory of the
backend process. `docs/INSTALL.md` now says why the service must run as one process and
that a restart clears the counters.

## Checked and clean

- Passwords: Argon2 with rehash, imported bcrypt hashes are replaced at the next login,
  a dummy hash keeps the answer time equal for unknown addresses.
- Sessions: 256 bit random token, only its SHA-256 in the database, CSRF header compared
  in constant time, origin check for writing methods, `samesite=lax`, 7 days absolute and
  12 hours idle, all sessions end on password change and reset.
- Two factor: secret encrypted with HKDF and Fernet, single use codes with an atomic time
  step, recovery codes stored as hashes only, the 5 minute challenge is signed and bound
  to the password hash, limits on codes and password.
- Permissions: one dependency for every server route, 404 instead of 403 for strangers,
  API keys may not manage access or delete, nobody can hand out permissions they do not
  hold, `is_admin` only through administrators.
- Agent: Ed25519 login over a nonce challenge, public key in the database, enrollment
  token 32 bytes random, stored as a hash, single use with an expiry; the agent opens no
  incoming port, SFTP is optional and key-only with an IP limiter, systemd unit with
  `NoNewPrivileges` and `ProtectSystem`.
- Files: `os.Root` against traversal and symlinks, `fs.ValidPath`, depth limit for
  recursion, backup restore rejects links and absolute paths, the direct transfer server
  uses one-time tickets (60 seconds) bound to the origin with a SHA-256 stored token.
- Web hosting: domains normalised with IDNA and a label regex, reserved suffixes and the
  panel/node names blocked, Caddy admin API only on localhost, routes as JSON, no text
  building.
- Marketplace: allowlist in the admin, sha256 pinning for manifest and egg, no redirects,
  size limits.
- Uploads: detected by magic bytes, SVG refused, served with `nosniff` and a sandbox CSP,
  pixel limit against decompression bombs.
- Audit export escapes spreadsheet formulas.
- No secrets in the history: 546 commits checked, hits only in `backend/tests`.
- Semgrep (`p/python`, `p/secrets`, `p/golang`, `p/owasp-top-ten`): 16 hits, all read and
  benign (log line without a secret, `text()` with constant table names, eleven movable
  action tags in CI workflows, `math/rand` for backoff jitter only).

## Open, needs a decision

- **Signature of the installer downloads.** The archive comes from a fixed tag and the
  agent checksum is pinned in the script, but both live in the same repository: whoever
  can write there gets root on every installation. A signature (minisign or GPG) over the
  release assets would close this, and it needs a key that the maintainer holds.
- **Web domain target port.** A domain may point at any port of the container. Checked
  and ruled out: the route always addresses the server's own container, so no server can
  reach another one. Restricting the port to the allocations would break eggs that serve
  on a port inside the container, so this stays as it is until web hosting has its own
  port field per egg.
- **`ssh-rsa` keys.** Allowed with at least 2048 bits. Go negotiates `rsa-sha2`, so this
  is not a broken signature, but ed25519 would be the better default.
- **No lockout per account.** Only the combination of IP and address is limited, so a
  distributed attempt against one account is not slowed down. The alternative locks
  users out on purpose, which is the reason it is not built in.

## Evidence

- `pytest`: 1050 passed, 1 skipped.
- `go build`, `go vet`, `go test ./...`: clean.
- `ruff check app tests`: clean.
- The generated nginx configuration passes `nginx -t` both without a proxy and with
  Cloudflare networks and `CF-Connecting-IP`.
- `backend/requirements.lock` installs into an empty virtual environment and the packages
  import.
