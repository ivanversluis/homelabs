# Home Energy | Monthly Insights

A compact energy overview in the Home folder, UID `home-energy-monthly`.
The original technical dashboards remain available for diagnostics and
meter-boundary reconciliation.

## Overview

The dashboard opens on six calendar months (current partial month plus
the five previous months). Navigation from Homelab Overview uses this
default rather than carrying a previous dashboard's time range.

- Gas, photovoltaic production/self-use and estimated costs are monthly bars.
- The electricity chart combines stacked positive bars (grid import and
  estimated directly used PV), negative export bars and a distinct total
  household-consumption line.
- One graph compares the selected Shelly room temperature, Daikin outdoor
  temperature and Open-Meteo outdoor temperature. The 30-minute lookback
  accommodates the weather exporter's 15-minute scrape interval.
- Two monthly tables retain meter/contract detail. Important totals appear
  first; horizontal scrolling reveals the additional columns.
- Heating scenarios are collapsed by default. Long guides, exporter
  diagnostics and selected-range boundary cards are not in this overview.

## Configuration and privacy

All variables are in the Grafana **Controls menu** (legacy JSON `hide: 3`,
supported by the deployed Grafana version), not in the dashboard toolbar.
The gas and electricity rates reuse the existing illustrative defaults
from `home-energy-insights`. They are not verified contract rates. Enter
actual values privately. Price/scenario inputs are excluded from URL sync.

For the room graph, select the desired Shelly device in Controls.
The default All option deliberately matches no real sensor; it must never
average unrelated rooms. The sensor selector alone supports URL sync so
an authenticated user can keep the selected sensor in a **private**
browser bookmark. Do not copy that URL into a public issue or repository.
A site-specific default sensor cannot be provisioned from this public
dashboard without a separate private configuration source.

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
to named columns. The electricity combo converts the month label into a
local month-start time for the time-series visualization.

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
are unchanged. Run the existing Grafana dashboard and provisioning tests.
After reconciliation:
1. Open from Home and confirm the six calendar months and compact controls.
2. Check bars and household line against the full-month meter totals.
3. Select the private room sensor and compare all three temperature lines.
4. Verify the illustrative tariffs, fixed-cost mode and cost-table subtotals.
5. Check on a narrow phone screen; wide detail tables scroll horizontally.

No private device ID, address, actual meter reading or home URL should be
committed to Git.
