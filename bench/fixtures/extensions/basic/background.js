/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */
// Runs as an MV3 service worker (a hidden page in Ferrate).
// Counts starts in session storage, which outlives a suspended service worker.
const started = chrome.storage.session.get("starts").then((r) => chrome.storage.session.set({ starts: (r.starts || 0) + 1 }));
chrome.runtime.onInstalled.addListener((details) => chrome.storage.local.set({ installReason: details.reason }));
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === "ping") {
    started.then(() => chrome.storage.session.get(["starts", "wokeFor", "created"])).then((r) =>
      sendResponse({ pong: "pong-" + (sender.tab ? "tab" : "notab"), starts: r.starts, wokeFor: r.wokeFor, created: r.created }));
    return true;
  } else if (message.type === "popup") {
    chrome.storage.local.get(null).then((all) => sendResponse({ keys: Object.keys(all).sort().join(","), registration: typeof registration }));
    return true;
  } else if (message.type === "message-tab") {
    chrome.tabs.query({ url: "http://127.0.0.1/*" }).then(async (tabs) => {
      const tab = tabs[0];
      const reply = await chrome.tabs.sendMessage(tab.id, { type: "to-tab", value: "hello-tab" });
      const exec = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: (a) => document.title + a, args: ["!"] });
      await chrome.scripting.insertCSS({ target: { tabId: tab.id }, css: "#inserted-css { color: rgb(4, 5, 6) !important; }" });
      chrome.action.setBadgeText({ text: "7" });
      sendResponse({ reply: reply && reply.ok, exec: exec[0].result, badge: await chrome.action.getBadgeText({}) });
    });
    return true;
  }
});
chrome.runtime.onConnect.addListener((port) => {
  port.onMessage.addListener((m) => port.postMessage({ echo: m.value }));
});
// Tab events must wake a suspended service worker (test: wake.html has no content script).
chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  if (change.status === "complete" && (tab.url || "").includes("wake.html")) chrome.storage.session.set({ wokeFor: "tabs.onUpdated" });
});
chrome.tabs.onCreated.addListener((tab) => chrome.storage.session.set({ created: typeof tab.id }));
