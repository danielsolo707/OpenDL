// Chrome MV3 service worker loads shared.js via importScripts; Firefox MV3
// event pages load it through manifest background.scripts instead.
if (typeof importScripts === "function") importScripts("shared.js");
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({id: "opendl-link", title: "Download with OpenDL", contexts: ["link"]});
  chrome.contextMenus.create({id: "opendl-page", title: "Send page URL to OpenDL", contexts: ["page"]});
});
chrome.contextMenus.onClicked.addListener(async (info) => {
  const url = info.linkUrl || info.pageUrl;
  if (!url) return;
  try {
    await sendToOpenDL(url);
    chrome.action.setBadgeText({text: "OK"});
    chrome.action.setBadgeBackgroundColor({color: "#137333"});
  } catch (error) {
    chrome.action.setBadgeText({text: "!"});
    chrome.action.setBadgeBackgroundColor({color: "#b3261e"});
    console.error("OpenDL:", error.message);
  }
  setTimeout(() => chrome.action.setBadgeText({text: ""}), 4000);
});
