# FAQ

## Is OpenDL a replacement for FDM or IDM?

Not yet for every desktop workflow. OpenDL focuses on reliable downloads for humans and AI agents: CLI, TUI, web dashboard, MCP, queues, resume, and server monitoring. The browser extension is new and should be treated as alpha.

## Why does the daemon token matter so much?

Because it can control downloads and, when exec hooks or external backends are enabled, can lead to command execution as your user. Keep it secret and keep the daemon on loopback unless you understand the risk.

## Does OpenDL phone home?

No. Telemetry is off by default and local-only when explicitly enabled. Update checks happen when you run `opendl update`.

## What should I run when something is broken?

```bash
opendl doctor
opendl status
opendl log -n 50
```

Include the doctor output in bug reports after removing tokens, private URLs, and personal paths you do not want to share.
