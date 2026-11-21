/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */
browser.webRequest.onBeforeRequest.addListener(
  (details) => ({ cancel: details.url.includes("/ad-wr.js") }),
  { urls: ["http://127.0.0.1/*"], types: ["script"] },
  ["blocking"],
);
browser.runtime.onMessage.addListener((m) => Promise.resolve({ mv2: typeof browser.browserAction === "object", url: browser.runtime.getURL("") }));
