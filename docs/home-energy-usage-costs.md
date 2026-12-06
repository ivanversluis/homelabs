# Home energy usage and estimated costs

## Purpose and source of truth

The GitOps-managed **Home Energy | Usage & Costs** dashboard is at
`platform/observability/grafana/dashboards/home/home-energy-insights.json`,
with UID `home-energy-insights`. The original `dsmr-energy` and `home-energy`
dashboards remain unchanged for instantaneous power, phase data and inverter
diagnostics. This dashboard focuses on metered consumption and **illustrative**
costs; it does not recreate a supplier invoice.

Data uses the existing `observability` Prometheus datasource UID `prometheus`:
- DSMR P1 10-second scrape: four cumulative electricity registers, two import
  (`dsmr_electricity_import_total_kwh_tariff_1/2`) and two export
  (`dsmr_electricity_export_total_kwh_tariff_1/2`), plus
  `dsmr_gas_total_m3`.
- GoodWe 10-second scrape: `goodwe_total_generation_kwh`.
- Data quality: `dsmr_up`, `goodwe_up`, P1 last-telegram timestamp.

## Calendar period selection

Use the dashboard's top links or Grafana time picker:
- Hour: `now/h` to `now`.
- Today: `now/d` to `now`; yesterday: `now-1d/d` to `now/d`.
- This month: `now/M` to `now`; previous month:
  `now-1M/M` to `now/M`.
- This year: `now/y` to `now`; previous year:
  `now-1y/y` to `now/y`.

The dashboard timezone is explicitly `Europe/Amsterdam`. Calendar total
KPI expressions use the meter reading from up to 15 minutes before
`${__from:date:seconds}` and `${__to:date:seconds}`, then subtract.
There is no fabricated zero for unavailable boundary readings. The 15-minute
window accommodates delayed gas telegrams; it may produce a small discrepancy
against the supplier around an hour boundary and should be checked against
the meter's update schedule. In particular, missing data at the *start*
of a selected period means you **cannot** infer that period's consumption.
The start/end meter reading method also assumes a single site and stable
cumulative meter registers. Register replacement, downward resets or
a non-monotonic exporter series require investigation before trusting totals.

Chart panels intentionally show rolling 1-hour / 24-hour / 30-day differences.
The daily graph uses 24-hour windows and therefore **is not an exact local
calendar day** on daylight saving changes. The 30-day trends **are not
calendar months**, nor do they show monthly or yearly category comparisons.
Use the dashboard's calendar picker to obtain exact selected-month/year
totals. If literal year-by-year or month-by-month comparison bars are
required, add calendar-aligned aggregation in a subsequent stage.

Prometheus currently has `--storage.tsdb.retention.time=365d` and
`--storage.tsdb.retention.size=50GB`. Data can expire earlier when the
size limit is reached. Annual historical comparisons beyond retained data,
or supplier historical bills, require longer-term storage or importing
supplier history. **Do not increase retention without planning disk space
and a durable recording/downsampling approach.**

## Monthly usage and heating decisions

The same **Home Energy | Usage & Costs** dashboard now contains additional
monthly, climate, and what-if sections. Existing dashboard UID, links, panel
IDs and exact selected-period KPI queries are unchanged.

### Monthly comparison: measured energy versus approximated monthly bars

The eight monthly table panels use existing cumulative registers:
- DSMR P1 gas consumed (m³)
- Grid electricity imported and exported (kWh) and net grid electricity
- GoodWe photovoltaic production and estimated on-site PV use (kWh)
- Illustrative **variable** gas and net electricity costs (€)

To prevent the rolling-window pitfall seen in the original dashboard,
monthly tables sample the cumulative registers hourly, convert timestamps to
Europe/Amsterdam `YYYY-MM` and calculate **last minus first** within each
calendar-month group. They deliberately display the sample count, exposing
incomplete histories. The default table view requests around 12 months of data.

**Limitations:**
- These tables are hourly-sampled approximations. The first and last readings
  inside a month omit consumption between midnight and the first sample, and
  after the last sample until the next midnight. They are **not exact supplier
  calendar-month totals**, especially for months with gaps. During DST,
  23/25-hour days still map to local months, but the boundary error remains.
- A dropped scrape or reset meter counter can distort the first/last
  difference. **Do not interpret missing, reset, or negative series as zero.**
- For exact month-end validation, choose **Last month** on the existing KPI
  section and compare against meter registers and the utility invoice.
  Select the first day of a completed month at 00:00 until the first day
  of the following month at 00:00 in Europe/Amsterdam. The rolling
  `Gas used · 30 days` chart must **not** be used as a calendar-month total.
- Prometheus is only configured for at most 365 days and can retain less due
  to its 50 GB size cap. Historical months outside retention are unavailable.
- The estimated PV self-consumption assumes GoodWe production and DSMR export
  refer to the same house and period, without a battery. It should not be
  used as revenue or energy-invoice accounting.
- Monthly cost tables use a **flat rate** for their respective selected
  months and exclude standing charges. For 2026, real annual saldering is
  not implemented. From 2027, user-specific feed-in compensation and supplier
  rules require tariff effective dates: these comparisons are planning
  indicators, **not bill reconstruction**.

### Climate context

Select the actual living-room Shelly in the **Living-room Shelly** filter.
The 'All' option averages multiple devices and must not be interpreted as
one room's temperature. The climate section compares:
- Shelly room temperature and relative humidity
- Daikin outdoor sensor
- Open-Meteo outdoor temperature
- A simplified heating-degree index against the editable indoor reference

A mismatch between Daikin and Open-Meteo can reflect placement, solar
exposure, or different locations, not necessarily a faulty sensor.
The Daikin indoor temperature is not used as a thermostat reading.

### How the heating estimates work (illustrative, not calibrated)

Values shown in example formulas and Grafana defaults are generic placeholders;
no private indoor setting or real sensor identity should be committed to Git.

Edit three Grafana variables:
- `heating_reference_c`: assumed living-room setpoint, neutral example default **20 °C** (set the actual value privately in Grafana)
- `hotwater_m3_day`: assumed domestic hot-water/non-heating gas baseline,
  a neutral **0.5 m³/day** example; estimate from summer gas use rather than treating it
  as a measured value
- `setpoint_delta_c`: proposed increase, default **0.5 °C**

The 30-day heating coefficient is approximated as

```text
q = max(0, gas_30d - 30 * hotwater_m3_day)
    / max(1, 30 * (heating_reference_c - avg(outdoor_30d)))
    [m³ per °C-day]
```

The crude extra-gas estimate for holding a higher setpoint for 30 days is:

```text
extra_gas_30d ≈ q * 30 * setpoint_delta_c
extra_cost_30d ≈ extra_gas_30d * gas_eur_m3
```

The 48-hour weather forecast uses 48 individually labelled hourly Open-Meteo
temperatures and degree-hours:

```text
forecast_heating_gas_48h ≈ q * sum(max(0, heating_reference_c - forecast_temp_hour))/24
forecast_total_gas_48h ≈ forecast_heating_gas_48h + 2 * hotwater_m3_day
forecast_variable_cost ≈ forecast_total_gas_48h * gas_eur_m3
```

The live expression uses the editable reference, not a hardcoded temperature.
The delta panel separately computes the additional degree-hours at the new
reference setting.

The forecast only shows values if the weather target is healthy, its last
successful poll was within 35 minutes, and all 48 horizons are available.
It does **not** predict the actual thermostat cycles, wind and solar gains,
building thermal mass, insulation, boiler modulation/efficiency, or bathroom
hot-water events. These inputs affect accuracy materially; the results are
a **scenario estimate, not a fitted model or a guaranteed € saving**.

After collecting several weeks of data at a stable indoor setting, improve the model using
daily gas volume **minus summer-calibrated domestic hot water**, normalized
to local heating degree-days. Compare at least a week at one stable setting and
another at +0.5 °C while checking weather, wind, occupancy and shower/bath use.
Avoid automated thermostat control or pricing decisions from these panels.

### Post-deployment verification checklist

1. Confirm Grafana **Home Energy | Usage & Costs** renders the new panels
   without Prometheus parse errors or missing transformations.
2. Select `Last month` and cross-check the **Gas consumption** stat
   against two precise DSMR meter readings and the supplier portal.
3. Inspect the month tables: months should be labelled locally, with
   sensible `diff` and sample count columns. Compare partial versus full months.
4. Choose the specific living-room Shelly device; compare its measurements
   with the actual thermostat and a second thermometer if available.
5. Compare Daikin and Open-Meteo on a cold night; check sensor staleness.
6. Verify the 48-hour forecast panels turn to **No data** when the weather
   exporter is stale/incomplete, not an invented zero forecast.
7. Enter real contract tariffs and effective dates **before** relying on €.
8. Check the monthly query load in Prometheus (12 months of hourly samples).
   Reduce requested range or add a dedicated durable aggregate store if slow.

## Editable estimates

All prices are Grafana textbox variables, and need to be checked against
the actual contract, with any rate changes split into separate periods:

| Input | Default | Explanation |
| --- | ---: | --- |
| `elec_t1_eur_kwh` | 0.2703 | Approximate electricity import T1, €/kWh |
| `elec_t2_eur_kwh` | 0.2703 | Approximate electricity import T2, €/kWh |
| `credit_t1_eur_kwh` | 0.2703 | Simplified credit for T1 grid return |
| `credit_t2_eur_kwh` | 0.2703 | Simplified credit for T2 grid return |
| `feedin_fee_eur_kwh` | 0 | Optional **linear** return fee, €/kWh |
| `elec_fixed_eur_day` | -0.13 | Example net daily electricity fixed credit |
| `gas_eur_m3` | 1.59 | Example gas variable price, €/m³ |
| `gas_fixed_eur_day` | 1.04 | Example daily gas fixed charge |

The examples were inferred from the **4 November** utility screenshots:
35 kWh net electricity with €9.46 variable cost, -€0.13 fixed cost
and €9.33 daily total; 1 m³ gas with €1.59 variable, €1.04 fixed and
€2.63 total. These numbers are **not a verified tariff sheet or contract**.

- Gross import cost = (T1 import × T1 import price) +
  (T2 import × T2 import price).
- Illustrative electricity net cost = gross import cost -
  (T1 export × credit T1) - (T2 export × credit T2) +
  (total export × feed-in fee) + daily electricity fixed cost.
- Gas cost = (gas m³ × gas price) + daily gas fixed cost.
- Fixed costs for selected periods use elapsed seconds / 86400 days;
  the hourly/rolling 24h/rolling 30d trend uses 1/24, 1 and 30
  assumed fixed-day quantities respectively.
- Estimated locally used solar = max(0, GoodWe lifetime production
  difference minus DSMR grid export difference). Hypothetical avoided
  purchase value is shown **separately**, not added to total bill cost.

**Important supplier differences:** In the Netherlands annual net metering
remains relevant during 2026, and ends on **1 January 2027**. The dashboard's
flat-rate per-period credit is **not** an implementation of annual
saldering, tariff-specific settlement, post-2026 feed-in compensation,
supplier tiered return charges, energy tax credits, VAT rules,
capacity charges or contract changes. The estimated cost is best treated as
a planning/budget figure, not final liability. Compare totals and fees with
monthly/yearly supplier statements and adjust as needed.

## Deployment and validation

Dashboard JSON is provisioned by the existing `observability`
Kustomization. The `grafana-dashboard-home-energy-insights` generated
ConfigMap is mounted as `Home/home-energy-insights.json` via the
existing hashed projected ConfigMap mechanism. The Home folder and other
dashboards stay unchanged.

**Flux postBuild substitution:** This dashboard uses Grafana interpolation
(`${__to:date:seconds}`, `${__from:date:seconds}`, and
`${elec_t1_eur_kwh}` among others). Flux also interprets `${...}`
sequences during strict postBuild substitution. Without an exemption,
the entire observability reconciliation fails before this dashboard
ConfigMap can be applied, leaving Grafana on the previous revision.

The generated `grafana-dashboard-home-energy-insights` ConfigMap therefore
has the **resource-scoped** annotation
`kustomize.toolkit.fluxcd.io/substitute: disabled` in
`platform/observability/kustomization.yaml`. It prevents Flux from
processing *only* this dashboard's JSON; Grafana expands the variables at
query time. The other resources continue using Flux substitutions,
including `${DOMAIN}` for Authentik integration. The dashboard test asserts
that this annotation survives `kubectl kustomize` and that the Grafana
expressions remain intact. Do not remove the annotation or apply it
globally to all observability resources.

After the fix merges, reconcile using:
```bash
flux reconcile kustomization observability -n flux-system --with-source
flux get kustomizations observability -n flux-system
kubectl -n observability rollout status deployment/grafana
kubectl -n observability exec deploy/grafana -- ls -l /var/lib/grafana/dashboards/Home/home-energy-insights.json
```

Run the existing test suite:
```bash
python3 scripts/test-grafana-dashboards.py
python3 scripts/test-grafana-provisioning.py
kubectl kustomize platform/observability >/tmp/observability.yaml
```

After merge and reconciliation:
```bash
kubectl -n observability rollout status deployment/grafana
kubectl -n observability rollout status deployment/prometheus
```

Use Grafana Explore to confirm all six cumulative meter metrics are present
in the `prometheus` datasource. Validate today, yesterday, a full month
and a year in the time picker, ensure any incomplete historical boundary
shows **No data**, and compare import/export/gas against the utility portal.
Verify PV generation is measured by the same GoodWe/DSMR installation.
Costs become reliable only after verified contract prices and settlement
rules have been entered.

## Known follow-ups

1. Calendar-aligned hourly/daily/monthly/yearly comparison bars, ideally
   backed by recording rules or a longer-term time-series backend.
2. Contract-based tariffs with effective dates and actual return-charge
   structure; correctly implement 2026 saldering and post-2026 compensation.
3. Multi-year historical storage, importer/backfill and missing-data
   coverage diagnostics before enabling year-on-year comparisons.
