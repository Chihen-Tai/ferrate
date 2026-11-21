/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */
chrome.runtime.sendMessage({ type: "popup" }).then((r) => {
  document.getElementById("out").textContent = r.keys + "|" + r.registration;
  document.title = "popup:" + r.keys;
});
