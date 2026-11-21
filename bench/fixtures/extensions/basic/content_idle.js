/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */
document.documentElement.setAttribute("data-cs-idle", "yes");
// Isolation hardening: the page (test_extensions.py PAGE) replaced window.atob and
// EventTarget.prototype.dispatchEvent before this runs; the sandbox has its own copies.
const isolated = (key, value) => document.documentElement.setAttribute("data-" + key, String(value));
isolated("cs-atob-isolated", atob("eA==") === "x");
let dispatched = false;
addEventListener("cs-own-event", () => { dispatched = true; });
dispatchEvent(new Event("cs-own-event"));
isolated("cs-dispatch-isolated", dispatched);
// `window` is this world's global: writes stay private, identities hold.
window.csWindowProp = "private";
isolated("cs-window-is-global", window === globalThis && self === window && window.top === window && document.defaultView === window);
addEventListener("message", (e) => { if (e.data === "cs-ping") isolated("cs-source-is-window", e.source === window); });
postMessage("cs-ping", "*");
