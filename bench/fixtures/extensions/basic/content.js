/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */
// Runs at document_start in the isolated world.
var csSecret = "content-script-only";
const root = document.documentElement;
const mark = (key, value) => {
  const set = () => document.documentElement.setAttribute("data-" + key, String(value));
  if (document.documentElement) set(); else new MutationObserver((_, o) => { if (document.documentElement) { o.disconnect(); set(); } }).observe(document, { childList: true });
};
mark("cs-start", "yes");
mark("cs-has-chrome", typeof chrome === "object" && typeof chrome.runtime.sendMessage === "function");
mark("cs-no-tabs-api", typeof chrome.tabs === "undefined");
chrome.runtime.sendMessage({ type: "ping" }, (reply) => { mark("cs-starts", reply && reply.starts); mark("cs-reply", reply && reply.pong); mark("cs-woke", reply && reply.wokeFor); mark("cs-created", reply && reply.created); });
chrome.storage.local.set({ fromContent: "stored" }).then(() => chrome.storage.local.get("fromContent")).then((r) => mark("cs-storage", r.fromContent));
const port = chrome.runtime.connect({ name: "echo" });
port.onMessage.addListener((m) => mark("cs-port", m.echo));
port.postMessage({ value: "via-port" });
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === "to-tab") { mark("cs-from-bg", message.value); sendResponse({ ok: "tab-ack" }); }
});
mark("cs-i18n", chrome.i18n.getMessage("greeting", ["world"]));
mark("cs-url", chrome.runtime.getURL("x.txt"));
fetch(chrome.runtime.getURL("war.txt")).then((r) => r.text()).then((t) => mark("cs-war", t.trim()), () => mark("cs-war", "error"));
