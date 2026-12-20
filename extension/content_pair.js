// Loopback-only 1-click pairing bridge between the OpenDL Web Dashboard and the extension.
(function () {
  const EXT = globalThis.browser || globalThis.chrome;
  if (!EXT || !EXT.runtime || !EXT.runtime.sendMessage) return;

  function isOpenDLDashboard() {
    return Boolean(
      document.getElementById("pairExtBtn") ||
      document.getElementById("extPairBanner")
    );
  }

  if (!isOpenDLDashboard()) return;

  async function publishStatus() {
    try {
      const res = await EXT.runtime.sendMessage({ type: "OPENDL_GET_PAIR_STATUS" });
      if (!res || typeof res !== "object") return;
      window.postMessage(
        {
          type: "OPENDL_EXT_STATUS",
          installed: true,
          paired: Boolean(res.paired),
          daemonUrl: String(res.daemonUrl || ""),
        },
        location.origin
      );
    } catch (_) {}
  }

  window.addEventListener("message", async (ev) => {
    if (ev.source !== window || ev.origin !== location.origin) return;
    const data = ev.data;
    if (!data || typeof data !== "object") return;

    if (data.type === "OPENDL_EXT_PING") {
      await publishStatus();
      return;
    }

    if (data.type === "OPENDL_PAIR_EXTENSION") {
      const token = String(data.token || "").trim();
      const daemonUrl = String(data.daemonUrl || location.origin).trim();
      if (!token) {
        window.postMessage(
          { type: "OPENDL_PAIR_EXTENSION_ERR", error: "Missing daemon token." },
          location.origin
        );
        return;
      }
      try {
        const res = await EXT.runtime.sendMessage({
          type: "OPENDL_SAVE_PAIR",
          daemonUrl,
          token,
        });
        if (res && res.ok) {
          window.postMessage(
            { type: "OPENDL_PAIR_EXTENSION_OK", daemonUrl: res.daemonUrl || daemonUrl },
            location.origin
          );
        } else {
          window.postMessage(
            {
              type: "OPENDL_PAIR_EXTENSION_ERR",
              error: (res && res.error) || "Could not verify daemon connection.",
            },
            location.origin
          );
        }
      } catch (err) {
        window.postMessage(
          {
            type: "OPENDL_PAIR_EXTENSION_ERR",
            error: (err && err.message) || "Extension pairing failed.",
          },
          location.origin
        );
      }
    }
  });

  publishStatus();
})();
