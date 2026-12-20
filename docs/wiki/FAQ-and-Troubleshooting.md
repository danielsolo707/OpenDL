# FAQ & Troubleshooting

## Clicking a download link in Chrome doesn't open OpenDL — why?

1. Make sure you ran **`opendl setup`** once (or launched `opendl web` / `opendl tui` once) so Chrome/Edge/Brave/Firefox knows where OpenDL's Native Messaging host lives.
2. Make sure the extension is loaded from the latest release zip (`opendl-extension-chrome.zip` or `dist/extension/extension-chrome`) and click **Reload** in `chrome://extensions` after updating.
3. Check the extension popup to confirm **"Pause catching downloads from all sites"** is not checked and the current site is not ignored.

## Do I need to manually start a server or copy a token?

**No.** With `opendl setup` registered, clicking any download link automatically starts the OpenDL daemon silently in the background, syncs credentials behind the scenes, and opens the **Start Download** window immediately. Clicking **Dashboard** in the extension popup also opens the Web Dashboard already signed in.

## Why did a download behind a login or Cloudflare fail?

Open **Extension Options** and enable **Forward site cookies (for logged-in downloads)**, then approve the browser's optional `cookies` prompt and click **Save settings**. OpenDL will then forward your browser session cookie and exact `User-Agent` to your local daemon (encrypted at rest in SQLite and stripped on cross-origin redirects).

## Why is the PyPI package named `opendl-cli`?

The plain `opendl` name on PyPI belongs to an unrelated package. Installing `opendl-cli` provides the `opendl`, `opendl-mcp`, and `opendl-native-host` commands.

## Where are my downloads and database stored?

- **Downloads:** your OS `Downloads` folder by default (override with `-o <folder>` or in Settings).
- **State (`opendl.db`, `.opendl.key`, `opendl.token`):** always kept in your per-user state directory (`%LOCALAPPDATA%\OpenDL` on Windows, `~/Library/Application Support/OpenDL` on macOS, `~/.local/state/opendl` on Linux).

## Diagnostic Commands

When filing a bug report, include the output of:

```bash
opendl doctor
opendl status
opendl log -n 50
```

*(Remove any private URLs or personal paths before posting publicly.)*
