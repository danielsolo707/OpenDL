# CLI Reference

All CLI commands share the same centralized state directory (`%LOCALAPPDATA%\OpenDL` on Windows, `~/Library/Application Support/OpenDL` on macOS, `~/.local/state/opendl` on Linux).

## Core Download Commands

```bash
# Queue downloads (starts immediately if daemon is running)
opendl add https://example.com/archive.zip
opendl add --batch urls.txt --sequential --wait

# One-shot fetch with progress, 8 connections, 5 MB/s limit, and SHA-256 check
opendl --connections 8 --max-download-limit 5M fetch https://example.com/iso.img --checksum <SHA256>

# Save to a specific folder (state DB stays in the user state dir)
opendl -o ~/Downloads/ISOs fetch https://example.com/linux.iso

# POST download with browser-fidelity headers
opendl fetch https://example.com/export --data "format=csv" --browser-headers
```

## Managing Jobs

```bash
opendl ls                     # table view
opendl ls --json              # machine-readable JSON
opendl pause <ID>             # pause specific job (or all if omitted)
opendl resume <ID>            # resume paused/failed job
opendl cancel <ID>            # cancel job
opendl limit <ID> 500K        # per-job speed limit (0 = unlimited)
opendl refresh <ID> <NEW_URL> # update expired signed URL & resume
opendl rm <ID> --purge        # remove job and delete files
```

## Queues, Schedules & Traffic Profiles

```bash
# Queues with isolated concurrency and bandwidth pool
opendl queue add nightly --concurrency 2 --speed-limit 2M
opendl queue ls

# Timed schedules
opendl schedule add --kind daily --at 02:00 --url https://example.com/backup.tar.gz
opendl schedule ls

# Traffic profiles & 1-click Snail Mode
opendl snail on && opendl snail off
opendl mode medium            # high | medium | low | snail
```

## Proxies & Domain Limits

```bash
# Proxy modes: system (default), direct, or custom (SOCKS5 / SOCKS4a / HTTP)
opendl --proxy socks5://127.0.0.1:1080 fetch https://example.com/file.bin
opendl --proxy direct fetch https://example.com/file.bin

# Per-domain speed limit and HTTP Basic auth
opendl --domain-limit cdn.example.com=2M --auth private.example.com=user:pass fetch https://private.example.com/a.zip
```

## Daemon, Setup & Diagnostics

```bash
opendl setup                  # register zero-config browser auto-wake
opendl web                    # start daemon + open signed-in Web Dashboard
opendl server start           # start headless daemon on 127.0.0.1:1700
opendl server status          # check daemon status
opendl server stop            # stop daemon gracefully
opendl token                  # show persistent daemon token (`--new` rotates it)
opendl doctor                 # diagnose environment, backends, and permissions
opendl log -n 30              # recent event stream
opendl update                 # check GitHub for newer releases (never auto-installs)
```
