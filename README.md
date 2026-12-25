> ⚠️ **Personal project — not a professional developer.** Built for personal use with AI assistance (Claude). Works for my setup; use at your own risk, PRs welcome.

# Central Alabama Water (formerly Birmingham Water Works Board) — Home Assistant Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)

Monthly meter reads, usage, bills, balance and autopay status from the Central Alabama Water customer portal, plus Energy-dashboard statistics with real billed water + sewer cost.

Birmingham Water Works Board became **Central Alabama Water** in 2026 and moved its customer portal to `schedulepayment.com/alabama`. v2.0.0 of this integration talks to that portal directly. **The Playwright sidecar is no longer needed, and the old `auth-service/` directory has been removed.** If you still run a copy of it, stop it: it gave its cached login token to any caller on the network who knew the username.

## Installation

1. HACS → Integrations → ⋮ → Custom repositories → add `https://github.com/Space-C0wboy/ha-bwwb-water` (Integration).
2. Install **Central Alabama Water**, restart Home Assistant.
3. Settings → Devices & services → Add integration → **Central Alabama Water** → enter your portal username and password.

Upgrading from v1: just update and restart. The existing entry migrates automatically, and your sensors keep their entity IDs.

## Sensors

| Sensor | Unit | Notes |
|---|---|---|
| Water Meter | ft³ | Cumulative meter read (CCF × 100), `total_increasing` |
| Water Meter (CCF) | CCF | Same read in CCF |
| Last Read Date | date | Attribute: `previous_read_date` |
| Current Period Usage | CCF | Latest bill's consumption |
| Previous Period Usage | CCF | Prior bill's consumption |
| Current Balance | USD | Negative = credit |
| Last Bill Amount | USD | Attributes: `bill_date`, `due_date` |
| Last Bill Due Date | date | |
| Water Charges | USD | Latest bill's water total; attribute `line_items` |
| Sewer Charges | USD | Latest bill's Jefferson County sewer total, `0` when the bill has no sewer section; attribute `line_items` |
| Scheduled Payment | — | e.g. `Waiting for bill`; last payment in attributes (only payments the portal marks `Complete`) |
| Days Until Due | d | `0` when nothing is owed (attribute `paid: true`); negative when past due |

The two period usage sensors have no long-term statistics: each holds one bill's amount, which Home Assistant cannot sum correctly. If you updated from a version that recorded them, Developer tools → Statistics reports that they no longer have a state class, and you can delete those old statistics there. For usage over time, use the statistics below.

## Energy dashboard

The integration imports two long-term statistics, each with one data point per bill on the actual meter-read date (12 months backfilled on first setup):

- `bwwb_water:water_consumption`: water volume (ft³)
- `bwwb_water:water_cost`: billed water + sewer charges

Settings → Dashboards → Energy → Water consumption → add **Central Alabama Water consumption**, and choose "Use an entity tracking the total costs" → **Central Alabama Water cost**.

The first account you set up uses those two ids. Any other account gets its own pair that ends in its account number, for example `bwwb_water:water_consumption_123456789`, shown as **Central Alabama Water 123456789 consumption**. Add that pair to the Energy dashboard too. This also applies when you move house and replace the old account.

If two accounts already shared the ids before this change, their old rows stay mixed. Delete both statistics under Developer tools → Statistics, then reload the integration to rebuild them from the saved bills. If you removed the old account before updating, the new account takes over the plain ids; delete the old statistics first if you want them separate.

## Data notes

- Reads are monthly; the portal offers no daily or hourly data. Each month shows as one bar on its read date.
- Data comes from the HTML account pages and the text of each statement PDF. Each PDF is downloaded once and cached in `.storage/`.
- Removing the integration keeps its statistics. If you add it again, the totals continue from the recorded history.
- The integration polls every 6 hours and only ever reads. It never makes payments or changes account settings.

## Troubleshooting

- **invalid_auth**: check that you can log in at https://schedulepayment.com/alabama.
- A session that the portal ends right after a good login does not ask for your password again. The update fails and the next poll retries (during setup it shows as **cannot_connect**).
- **portal_changed**: the portal's pages changed; open an issue with debug logs (`custom_components.bwwb_water: debug`).

Not affiliated with Central Alabama Water.
