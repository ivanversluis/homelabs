# Home Energy | Monthly Insights

A compact energy overview in the Home folder, UID `home-energy-monthly`.
The original technical dashboards remain available for diagnostics and
meter-boundary reconciliation.

## Overview

The dashboard opens on six calendar months (current partial month plus
the five previous months). Navigation from Homelab Overview uses this
default rather than carrying a previous dashboard's time range.

- Six summary cards show gas, household electricity use, grid import, PV
  generation, grid export and estimated energy cost over the observed interval.
- Four monthly bar charts show gas, electricity (including total household
  use), PV self-consumption/export, and estimated costs. Solar bars are stacked;
  the electricity and cost totals are distinct grouped bars. The solar
  panel uses Grafana Business Charts (Apache ECharts) to place direct-use
  and export labels inside their segments and the measured production total
  above the stack. The independent total marker is not a third stacked bar.
  Missing, negative or inconsistent values are omitted rather than replaced
  with zero. The tooltip retains the more precise component values.
- One graph compares the selected Shelly room temperature, Daikin outdoor
  temperature and Open-Meteo outdoor temperature. The 30-minute lookback
  accommodates the weather exporter's 15-minute scrape interval. A subtle
  red background marks temperatures below 5 C; pale yellow marks 5 C and above,
  including when the room sensor is unavailable. A gas-use line on the right
  axis (m3/h) uses the selected time resolution, at least one hour, to correlate
  heating demand with outdoor and room temperatures. It also includes domestic
  hot water, so it is not direct evidence of burner state.
- Two monthly tables retain meter/contract detail and a totals footer.
  Important totals appear first; horizontal scrolling reveals additional fields.
- Long guides, diagnostics and heating scenarios remain in the technical
  dashboards rather than this compact overview.

## Configuration and privacy

All variables are in the Grafana **Controls menu** (legacy JSON `hide: 3`,
supported by the deployed Grafana version), not in the dashboard toolbar.
The gas and electricity rates reuse the existing illustrative defaults
from `home-energy-insights`. They are not verified contract rates. Enter
actual values privately. Price/scenario inputs are excluded from URL sync.

The room selector retains the owner's explicitly approved existing default.
Select a different device in Controls if needed. The sensor selector alone
supports URL sync. Do not copy private dashboard URLs, other device IDs,
addresses, or live measurements into issues or the public repository.

The default fixed-cost mode uses the existing aggregate gas daily rate
and net electricity daily rate. Switch **Vaste kosten uitsplitsen** to
Uitgesplitst only after entering the five actual daily supply, network
and tax-reduction amounts. The two modes are mutually exclusive; the
summary never adds the aggregate and detailed fixed costs together.
Inactive cost breakdown columns are not emitted. Default values and
monthly cost estimates are illustrative, not supplier settlement.

## Monthly meter calculations

The existing single PromQL query labels cumulative series with `bill_item`.
Grafana merges frames, formats sample timestamps in Europe/Amsterdam,
groups by (month, bill_item), reduces first-to-last difference and pivots
to named columns. Grafana's Organize fields transformation sets the visible
month label to `Maand` while retaining the internal `Time\\bill_item` field
name. The solar renderer accepts either the raw matrix key or the renamed
label; regression tests cover both, including displayName metadata.
The electricity and cost charts use the same grouped categorical month labels.

The six summary cards query the same cumulative register/cost expressions as
the tables over the chosen range, with a one-hour minimum sampling interval.
Grafana reduces each available series to its first-to-last non-null
difference and count, discards results with fewer than two observations,
then hides the count. A missing reading at the time picker's exact start
no longer blanks a multi-month result. If collection began later, totals
cover only the observed interval and do not estimate the missing portion.
Fixed charges in the cost card accrue over that observed span. Monthly bar
sums can differ slightly because each month has its own sampling boundaries.
Gaps, resets and mismatched meter coverage still limit interpretation;
the summary is not a full-period invoice if historical coverage is partial.

```text
grid_net_kWh    = grid_import_kWh - grid_export_kWh
direct_pv_kWh   = pv_generation_kWh - grid_export_kWh
home_demand_kWh = grid_import_kWh + direct_pv_kWh
```

This balance assumes no battery and comparable grid/PV register coverage.
Missing PV input must leave the derived household consumption unavailable,
not silently replace it with import. Monthly totals are hourly-sampled
approximations; partial months, outages, mismatched source coverage, resets
and retention affect results. Use the existing technical dashboard's
selected-calendar-period boundary KPIs and supplier records to reconcile
full months. No sample count is presented as consumption.

Variable prices are all-in (including taxes and VAT); avoid counting tax
twice. The model uses configured tariff values throughout the displayed
range, not historical tariff-effective dates. It includes a simple export
credit and linear feed-in fee, not annual saldering or supplier-specific
settlement/tiers. Fixed costs use elapsed days, so hourly sampling and DST
can produce small differences. The heating estimate is a scenario, not
an experimentally validated prediction.

## Deployment and verification

The existing Grafana UID, Home projection and Flux substitution exemption
are unchanged. The solar panel adds one signed catalog dependency:
`volkovlabs-echarts-panel@7.3.0`, pinned via `GF_PLUGINS_PREINSTALL`.
Grafana downloads it asynchronously at startup using the existing HTTPS
egress. No new egress permission or unsigned-plugin exception is required.
The deployment uses a Recreate strategy, so applying the change restarts
Grafana. Verify the signed plugin is present in Administration > Plugins;
the solar panel is unavailable until installation succeeds. The existing
offline provisioning test checks dashboard loading, not plugin execution.
Run the existing dashboard/provisioning tests and
`node scripts/test-grafana-solar-chart.cjs` for synthetic chart logic.
Review the pinned catalog version and plugin trust before merging.
After reconciliation:
1. Open from Home and confirm the six calendar months and compact controls.
2. Check summary totals and bars for both the default range and a completed month. Select a range starting before telemetry collection to confirm the cards show the observed interval, and an entirely empty range to confirm no fake zero.
3. Verify the three temperature lines and the separate gas-rate axis. Compare
   a 24-hour view with the hourly gas chart; on longer ranges gas values are
   normalized over wider sample intervals. Confirm the temperature bands
   remain visible when room measurements are missing.
4. Check the solar labels on desktop and mobile: component values inside the
   stack, bold production total above it. Hover/tap to compare the values
   with the monthly table. The chart hides overlapping labels in narrow
   views, and tiny segments may require the tooltip. Missing PV/export must
   not invent a split. If the plugin cannot load, revert this change to
   restore the native solar bar chart; all other panels are unchanged.
5. Verify the illustrative tariffs, fixed-cost mode and cost-table subtotals.
6. Check on a narrow phone screen; wide detail tables scroll horizontally.

Apart from the specifically approved room selector already in use, no private
device ID, address, actual meter reading or home URL should be committed to Git.
