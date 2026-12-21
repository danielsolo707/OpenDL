# Browser Extension Store Submission Checklist & Permission Justifications

> Do **not** submit to Chrome Web Store, Edge Add-ons, or Firefox AMO until manual
> end-to-end tests on Windows + Chrome/Edge and Firefox pass (install, download
> click, native auto-wake, Start Download overlay/dialog, context menu, pause/resume
> fallback).

## Required Companion App Wording (Put in Store Listing Top Summary)

"OpenDL requires the free OpenDL desktop companion app (`opendl-cli`) installed
locally (`pipx install "opendl-cli[all]"` followed by `opendl setup`). The extension
communicates strictly with your local loopback OpenDL daemon (`127.0.0.1`)."

## Permission Justifications

| Permission | Why OpenDL Needs It |
| :--- | :--- |
| `downloads` | Intercepts new `http(s)` downloads (pauses and hands them to OpenDL; automatically resumes in the browser on error or cancellation). |
| `nativeMessaging` | Wakes the local OpenDL daemon on demand and authenticates via `com.opendl.native_host` with zero manual token copying. |
| `http://127.0.0.1/*`, `http://localhost/*`, `http://[::1]/*` | Communicates with the local loopback OpenDL daemon API and runs `content_pair.js` on the local Web Dashboard only. |
| `http://*/*`, `https://*/*` + `scripting` + `overlay_dialog.js` (`all_frames: false`) | Displays OpenDL's in-page **Start Download** confirmation modal inside the active top-level tab when a user initiates a download from any site. No page contents are collected or transmitted remotely. |
| `contextMenus` | Adds "Download with OpenDL" right-click actions for links and media. |
| `storage` | Persists extension preferences (auto-intercept toggle, ignored sites, default queue/folder, fallback loopback URL). |
| `activeTab` | Reads the active tab origin when the user clicks "Don't catch downloads from this site" or sends a link. |
| `alarms` | Periodic local health/connection check against the loopback daemon. |
| `notifications` | Desktop notifications when a download starts or falls back to the browser. |
| `optional_permissions: ["cookies"]` | Off by default; requested only if the user explicitly enables cookie forwarding for login-gated downloads. Forwarded solely to the local daemon, encrypted at rest in SQLite, and stripped on cross-origin redirects. |

## Firefox AMO `data_collection_permissions`

OpenDL collects **no** personal data, analytics, or telemetry remotely. When adding
`browser_specific_settings.gecko.data_collection_permissions` for AMO review, declare:

```json
"data_collection_permissions": {
  "required": ["none"]
}
```

## Pre-Submission Assets Checklist

- [ ] Manual test on Windows + Edge/Chrome (fresh install -> `opendl setup` -> click download -> auto-wake).
- [ ] Manual test on Firefox (install temporary add-on -> click download -> context menu -> Use Browser fallback).
- [ ] 1280×800 screenshots: Start Download modal, popup, options page, Web Dashboard integration.
- [ ] Privacy policy URL pointing to `PRIVACY.md`.
- [ ] Explicit "Companion app required" notice in the first paragraph of every store listing.
