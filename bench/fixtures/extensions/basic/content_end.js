/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */
// Isolated world: builtins are the sandbox's own, so the page's Array.prototype edits don't show.
document.documentElement.setAttribute("data-cs-end", document.readyState);
document.documentElement.setAttribute("data-cs-builtins-isolated", String([].ferrousPoison === undefined));
document.documentElement.setAttribute("data-cs-sees-dom", String(!!document.getElementById("cs-css-target")));
document.documentElement.setAttribute("data-cs-shared-secret", typeof csSecret);
let evalBlocked = "no";
try { (0, eval)("1"); } catch (e) { evalBlocked = "yes"; }
document.documentElement.setAttribute("data-cs-eval-blocked", evalBlocked);
