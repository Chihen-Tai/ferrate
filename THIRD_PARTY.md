# Third-party code

| Component | Source repo | Revision | License | Use |
|---|---|---|---|---|
| Servo | https://github.com/servo/servo | 2c70a27b1 (2026-11-20) | MPL-2.0 | Engine base (fork, branch `ferrule`) |
| adblock-rust (`adblock` crate) | https://github.com/brave/adblock-rust | 0.13.6 | MPL-2.0 | Network filter engine (ETP/adblock) |

## Data downloaded at runtime (not shipped)
| List | Source | License |
|---|---|---|
| EasyList, EasyPrivacy | https://easylist.to | GPL-3.0 / CC BY-SA 3.0 (dual) |
| Disconnect tracking protection | https://github.com/disconnectme/disconnect-tracking-protection | GPL-3.0 |

## Reference only (not linked)
| Source | License | Note |
|---|---|---|
| Pryancito/eclipse PR #2417 (SilverSurfer MSE) | MIT | Vendored Servo 0.7 copies, untested on real YouTube; design reference for MSE |
| servo/servo PR #40423, #47269 (MSE drafts) | MPL-2.0 | Candidate bases for M2 MSE |
