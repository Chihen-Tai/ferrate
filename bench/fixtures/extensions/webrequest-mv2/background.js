/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */
browser.webRequest.onBeforeRequest.addListener(
  (details) => ({ cancel: details.url.includes("/ad-wr.js") }),
  { urls: ["http://127.0.0.1/*"], types: ["script"] },
  ["blocking"],
);
browser.runtime.onMessage.addListener((m) => Promise.resolve({ mv2: typeof browser.browserAction === "object", url: browser.runtime.getURL("") }));
// Filters are per listener: this guard (the pattern uBlock Origin uses for its own resources)
// must never see the page's requests.
browser.webRequest.onBeforeRequest.addListener(() => ({ cancel: true }), { urls: ["http://127.0.0.1/never-requested/*"] }, ["blocking"]);
// Blocking request-header changes.
browser.webRequest.onBeforeSendHeaders.addListener((details) => {
  if (!details.url.includes("/echo-headers")) return;
  return { requestHeaders: details.requestHeaders.concat([{ name: "X-Ferrate-Ext", value: "added" }]) };
}, { urls: ["http://127.0.0.1/*"] }, ["blocking", "requestHeaders"]);
// Blocking response-header changes.
browser.webRequest.onHeadersReceived.addListener((details) => {
  if (!details.url.includes("/echo-headers")) return;
  return { responseHeaders: details.responseHeaders.concat([{ name: "X-Ferrate-Seen", value: String(details.statusCode) }]) };
}, { urls: ["http://127.0.0.1/*"] }, ["blocking", "responseHeaders"]);
