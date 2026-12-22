# Web Dashboard & TUI Control Center

OpenDL gives you two live visual control centers backed by the same SQLite database (`opendl.db`).

## Dark Sea Glass Web Dashboard

The **Dark Sea Glass** UI is built with Daniel's own design language. If you'd like to explore or reuse the same visual style in your own projects, check out the reference repository **[sea-glass-ui](https://github.com/danielsolo707/sea-glass-ui)** on GitHub.

Start from the CLI (or click **Dashboard** in the browser extension):

```bash
opendl web                # starts on http://127.0.0.1:1700 and opens signed in
opendl web --no-open      # headless start without launching a browser
opendl web --port 1701    # custom loopback port
```

### Key Features
- **6 Sea Glass Themes:** *Abyssal*, *Obsidian Reef*, *Amethyst*, *Volcanic*, *Lunar Slate*, and *Sea Glass Light* (press `G` to cycle).
- **Power-User Table:** global `Ctrl+V` URL paste, Drag-and-Drop URLs or `.txt` batch files, multi-select checkboxes + `Shift+Click` range select + `Ctrl+A`, floating Bulk Action Bar, sortable columns, and Right-Click context menu.
- **Smart Inspector:** Overview + Job Events tabs, real-time per-segment completion bars, **Download First** preemption, speed cap presets, checksum verification, and **Open Folder** reveal button on loopback.
- **Bottom Status Bar:** live speed sparkline, peak/session stats, clickable missing-file alert, 1-click **SEQ 1-BY-1** toggle, **Snail Mode**, and global speed cap.

### Web Dashboard Shortcuts
| Key | Action |
| :--- | :--- |
| `N` | New Download modal |
| `Ctrl+V` | Paste URL(s) anywhere |
| `/` | Focus search bar |
| `Q` | Toggle Sequential (1-by-1) mode |
| `G` | Cycle Sea Glass theme |
| `S` | Open Settings |
| `F` | Toggle Fullscreen |
| `[` or `B` | Collapse/expand sidebar |
| `Esc` | Close modal / inspector / clear selection |

---

## Interactive TUI Control Center

Launch with `opendl` (or `opendl tui`). If a daemon is already running on your DB, the TUI automatically attaches to it via `RemoteMgr` so both UIs stay in sync.

- Inside **Settings → Local Web Dashboard**, pressing `Enter` starts the embedded daemon on canonical port **`1700`** (matching the browser extension).
- Inside **Settings → Daemon Token & Extension**, pressing `Enter` shows the active daemon URL and bearer token with `[y]` Copy Token, `[u]` Copy URL, and `[o]` Open Dashboard.

### TUI Shortcuts
| Key | Action |
| :--- | :--- |
| `a` / `f` | Add URL(s) or batch / Save Folder Picker |
| `Space` / `Enter` | Pause or Resume selected / Focus Inspector |
| `s` / `+` / `-` | Toggle Sequential mode / Adjust concurrency |
| `e` / `c` / `d` / `R` | Edit / Cancel / Delete (Keep or Purge) / Retry |
| `P` / `!` | Cycle Priority / Download First (preempt) |
| `v` / `V` / `A` | Mark / Visual range select / Select all |
| `/` / `o` / `1..6` | Search / Sort / Filter by status |
| `Tab` / `q` | Switch views (Downloads · Queues · Schedules · Events · Settings) / Quit |
