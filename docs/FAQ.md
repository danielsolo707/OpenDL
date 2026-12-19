# FAQ

## Is OpenDL a replacement for FDM or IDM?

Not yet for every desktop workflow. OpenDL focuses on reliable downloads for humans and AI agents: CLI, TUI, web dashboard, MCP, queues, resume, and server monitoring. The browser extension is new and should be treated as alpha.

## Why is the PyPI package called `opendl-cli`?

The `opendl` name on PyPI belongs to an unrelated SDK, so when OpenDL is published it will be as **`opendl-cli`**; the installed commands will still be **`opendl`** and **`opendl-mcp`**. It is not on PyPI yet — install from source for now: `git clone https://github.com/danielsolo707/OpenDL.git`, then `pip install -e ".[all]"`.

## How do I sign in to the web dashboard?

Run `opendl web`: it opens the dashboard in your browser and signs in automatically with a single-use pairing link. If you open the dashboard manually, paste the token printed by `opendl token` into the sign-in dialog. Use `opendl web --no-open` on headless machines. Sessions live in memory, so restarting the daemon asks you to sign in again.

## Why are my downloads not sorted into Movies/Music folders?

Auto-categorization is off by default so files land directly in your selected download folder. Enable it with `--categorize` on a command or the Auto Categorize toggle in TUI/Web settings.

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
