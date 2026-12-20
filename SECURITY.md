# Security Policy

Please report vulnerabilities privately and do not open a public issue.

**Contact:** security@epicwing.de

Include what you found, how to reproduce it and the version or commit. We aim to
answer within a few days. Please give us a reasonable time to fix the problem
before you publish details.

## Supported versions

| Version | Security fixes |
|---|---|
| 1.0.x | yes |
| 0.x (beta) | no, please update to 1.0 |

## Scope notes

- On Linux nodes the agent has access to the Docker socket. Run nodes on dedicated
  machines.
- On Windows nodes there is no Docker: game servers run as normal programs under the
  agent's service account (LocalSystem). They are limited in memory and CPU but not
  isolated from the machine. A plugin or mod on a Windows node can do anything there.
  This is documented and not a vulnerability; use Linux nodes for servers of people
  you do not trust.
- Egg install scripts run as code in an installer container (on Windows as a normal
  process). Only administrators can create or change eggs. Only import eggs you trust.
- Known open points that need a decision are listed in
  [docs/SECURITY-REVIEW-2026-12.md](docs/SECURITY-REVIEW-2026-12.md).
