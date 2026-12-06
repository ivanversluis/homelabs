# Home Energy | Monthly Insights

This dashboard is a separate monthly summary of energy meters, not a supplier
invoice. No private address, domain, account number, sensor ID, meter reading
or consumption example is committed.

## What appears

- Gas (m3) by calendar month, monthly net grid import/export (kWh), PV production
  and estimated local solar consumption (kWh)
- Two wide tables with the `Maand` field: measured volumes and contract-based
  billing estimates. Tables can be scrolled horizontally on phones.
- Billing model columns: gas variable cost, gas fixed delivery and network fees,
  electricity purchased, feed-in compensation (negative), feed-in charges,
  electricity fixed delivery/network fees, electricity tax reduction (negative),
  electricity/gas subtotals and combined estimated cost
- Shelly room temperature/humidity selection, Daikin/Open-Meteo outdoors,
  rough +0.5 C heating what-if and 48-hour weather-based gas forecast

## Source metrics and semantics

DSMR P1:
- `dsmr_gas_total_m3`
- `dsmr_electricity_import_total_kwh_tariff_1/2`
- `dsmr_electricity_export_total_kwh_tariff_1/2`

GoodWe: `goodwe_total_generation_kwh`. Other sources reuse existing
`shelly_*`, `daikin_*`, `weather_*` names from already provisioned exporters.

A single PromQL query labels each cumulative series with `bill_item`. A Grafana
transform pipeline merges the table frames, renders each timestamp in the
Europe/Amsterdam `YYYY-MM` calendar month, groups by (month, bill_item),
calculates the **difference** of first and last register samples, pivots into
a month-by-metric table and labels each field explicitly. **No sample count
column is shown.** Charts reuse the same transformation.

Monthly totals are *approximations*: the source is sampled hourly and can miss
up to approximately one hour at either calendar boundary. Starting/ending
months may be partial; gaps, counter resets and failed scrapes make values
unreliable. Use the existing selected-period exact meter-boundary KPIs to
reconcile any specific month against utility statements. Timezone: Europe/Amsterdam.
A 365-day/time-or-size capped Prometheus retention may prevent 12 full months
from being available.

Electricity balance (no battery assumed):
```text
grid_net_kWh     = grid_import_kWh - grid_export_kWh
direct_pv_kWh    = pv_generation_kWh - grid_export_kWh
home_demand_kWh  = grid_import_kWh + direct_pv_kWh
```
If PV measurement and grid export are not from the same household/period, do
not use these derived metrics. This is a grid/PV analysis, **not bill settlement**.

## Editable tariff inputs

All tariffs in this new dashboard intentionally default to `0`:
`gas_eur_m3`, `elec_t1_eur_kwh`, `elec_t2_eur_kwh`,
`credit_t1_eur_kwh`, `credit_t2_eur_kwh`,
`feedin_fee_eur_kwh`, `elec_supply_eur_day`,
`elec_network_eur_day`, `gas_supply_eur_day`,
`gas_network_eur_day`, `tax_reduction_eur_day`.

Fill in **verified** contract amounts privately in Grafana. Both gas and
electricity variable prices are intended to be **all-in** (including VAT/tax);
do not add the same tax twice. Electric standing charges, grid management and
tax reduction are independent signed price components. Standing charges
are represented as pseudo-cumulative daily costs based on `time()`,
and their month grouping has the same sample-boundary error as meter totals.

```text
gas_variable    = gas_m3 * gas_eur_m3
electric_gross  = T1_import * tariff_T1 + T2_import * tariff_T2
feed_in_credit  = -(T1_export * credit_T1 + T2_export * credit_T2)
feed_in_fee     = total_export * feedin_fee_eur_kwh
standing_eur    = elapsed_days * (fixed_delivery_and_network_rates)
tax_reduction   = -(elapsed_days * tax_reduction_eur_day)
modelled_total  = sum(all bill components)
```

**Important:** In 2026 actual annual net metering (saldering) is NOT captured
by a simple monthly export credit. In 2027 supplier feed-in compensation and
fees can differ, especially under tiered schedules. Fixed network/standing
and reduction amounts are illustrative until the user inputs actual values.
Costs shown here are **planning estimates**, not the exact supplier invoice.
No automatic import of supplier prices, supplier statement or contract effective
dates has been implemented. Production/PV self-use is not a supplier billing row.

## Deployment and verification

Provisioning is through the existing observability Kustomization and Grafana
Home folder. The dashboard's generated ConfigMap has a **resource-scoped**
`kustomize.toolkit.fluxcd.io/substitute: disabled` annotation to preserve
Grafana macros (notably `${__from:date:seconds}`). This must not be applied
globally to observability resources.

```bash
python3 scripts/test-grafana-dashboards.py
python3 scripts/test-grafana-provisioning.py
kubectl kustomize platform/observability >/tmp/monthly-observability.yaml
```

After merging/reconciliation, compare:
1. One exact full month from the existing `home-energy-insights` KPI to the
   corresponding approximate bar/table value, noting the hourly edge offset.
2. The new `Maand` column, without any `Value (count)` / sample count column,
   using landscape/mobile horizontal scroll.
3. Electricity T1/T2 import/export against DSMR and GoodWe daily totals.
4. Monthly estimated costs against verified supplier line-item rates, once
   entered privately; check 2026 versus 2027 separately.
5. Shelly sensor selection and weather exporter freshness; never treat an
   unavailable source as a legitimate zero.
6. Grafana query latency, peak panel memory, counter resets and scrape gaps.
