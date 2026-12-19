// Chrome MV3 service worker loads shared.js via importScripts; Firefox MV3
// event pages load it through manifest background.scripts instead.
if (typeof importScripts === "function") importScripts("shared.js");
EXT.runtime.onInstalled.addListener(() => {
  EXT.contextMenus.create({id: "opendl-link", title: "Download with OpenDL", contexts: ["link"]});
  EXT.contextMenus.create({id: "opendl-page", title: "Send page URL to OpenDL", contexts: ["page"]});
});
EXT.contextMenus.onClicked.addListener(async (info) => {
  const url = info.linkUrl || info.pageUrl;
  if (!url) return;
  try {
    await sendToOpenDL(url);
    EXT.action.setBadgeText({text: "OK"});
    EXT.action.setBadgeBackgroundColor({color: "#137333"});
  } catch (error) {
    EXT.action.setBadgeText({text: "!"});
    EXT.action.setBadgeBackgroundColor({color: "#b3261e"});
    console.error("OpenDL:", error.message);
  }
  setTimeout(() => EXT.action.setBadgeText({text: ""}), 4000);
});
