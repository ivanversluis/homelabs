# Grafana dashboard catalogue

Start with **Homelab Overview** (`homelab-overview`), the provisioned home page.
It links to five folders. Dashboard navigation keeps the selected time range;
shared variables such as the Firewall Manager environment namespace are carried
between related dashboards.

| Folder | Entry point | Drill-downs |
| --- | --- | --- |
| Kubernetes | Kubernetes Platform Overview | Workloads, Node Health, Node Resource Capacity, PVC Capacity, Longhorn Scheduling & Disk Capacity, Time Sync |
| DNS | DNS Overview | CoreDNS, Pi-hole visibility and client drill-down, Unbound |
| Home | **Home Energy Usage & Costs** / Home Climate / **Home Weather & Solar Forecast** | DSMR Smart Meter & Solar, Home Energy Verbruiksanalyse, GoodWe inverter, Shelly sensors |
| Firewall Manager | Firewall Manager - Overview | Golden Signals, RED service signals, USE resource signals |
| Platform Services | Prometheus Storage & Scrapers | HashiCorp Vault |

## Home Energy | Verbruiksanalyse

The [energy consumption dashboard](../platform/observability/grafana/dashboards/home/home-energy-consumption.json)
(`home-energy-consumption`) uses the cumulative DSMR tariff import/export registers
and GoodWe lifetime PV generation, not a sum of instantaneous power. The five
stat panels compare the registers at the selected time-picker boundaries and reject
missing readings, negative deltas and observed resets. The minute/hour/day/week/month
selector controls non-overlapping chart buckets in Europe/Amsterdam time (weeks
start on Monday); the first/last bucket can be partial. Day/week/month boundaries
follow the local calendar including daylight saving time.

The household stack is grid import plus PV used locally (generation minus export).
The PV stack is direct PV use plus export. The grid-only chart remains independent
of the PV exporter. The total label is a transparent scatter point, not another
stack component. Missing PV, inconsistent deltas and unavailable boundaries are not
converted to zero. Calendar PV buckets (day/week/month) use the GoodWe cumulative
register even across internal observation gaps when both boundary readings are
available and no reset is observed. On an unsuccessful inverter poll the exporter
retains its last register; the fallback requires a successful Prometheus scrape
and a last successful inverter poll no more than 24 hours before the evaluation
time. Estimated PV boundaries are labelled in the summary and tooltip. Interpolation
over a long gap is only accepted for an unchanged cumulative register. Minute/hour
buckets and DSMR gaps keep the stricter checks. All energy displays use two decimal
places; the underlying values are not rounded before aggregation. Select a shorter
range for minute analysis. The 10-second scrape interval
is not a guarantee of equally fine meter register resolution. The chart uses a
maximum of 1000 buckets and 6000 range-query data points per target.

These calculations assume a single site without a battery. Household consumption
is not a device-level meter. The selected-range KPI is an endpoint difference;
its observed reset check does not guarantee complete telemetry coverage between
the endpoints. Chart totals can be unavailable or differ from the KPI when
observations are incomplete or interpolated. No additional plugin or exporter is
introduced; the existing signed Business Charts plugin is reused.

Regression test: `node scripts/test-home-energy-consumption.cjs` (synthetic
DataFrames, including partial intervals, missing readings, reset and DST cases).
Also run `python3 scripts/test-grafana-dashboards.py` and
`python3 scripts/test-grafana-provisioning.py` before deployment.

## Home Weather & Solar Forecast

The [Home Weather & Solar Forecast](../platform/observability/grafana/dashboards/home/home-weather.json) dashboard reads **Open-Meteo exporter** metrics from the standalone `observability` Prometheus job `weather-prometheus-exporter`. The exporter calls the API every 10 minutes; Prometheus intentionally scrapes **every 15 minutes**. Every weather current/forecast query uses `last_over_time(…[30m])` so Grafana does not show 5-minute default lookback gaps between samples. The dashboard exposes `weather_up`, scrape target health and `time() - weather_last_success_timestamp_seconds` for error/freshness visibility; stale cached values must never authorize automated heating or EV charging.

The next 48 hours appear as a **forecast snapshot table**, with 48 bounded `horizon_hours` series joined across temperature, rain, cloud cover and solar radiation, plus the valid-at UTC timestamp converted to milliseconds for Grafana date formatting. These are *future forecast validity timestamps*, not historical Prometheus sample timestamps. GoodWe current PV power in W and Open-Meteo solar irradiance in W/m² are deliberately labelled differently: radiation alone is not an electricity-generation prediction. No home coordinates appear in the dashboard, metrics labels or source files. The public Amsterdam default may be changed securely through Vault as documented under `services/telemetry/home-exporters/weather-prometheus-exporter/`.

### Forecast visualisations and EV solar charging outlook

Inspired by [Weather - Forecast (Grafana dashboard 2315)](https://grafana.com/grafana/dashboards/2315-weather-forecast-en/) but **not** imported from the legacy Grafana 4/InfluxDB template. Four new Prometheus-backed bar charts show hourly temperature, solar irradiance, cloud cover and precipitation at the **forecast validity timestamp**, not at the scrape time. Grafana transforms join each metric with `weather_forecast_valid_timestamp_seconds`, convert seconds to milliseconds and show the chart in Europe/Amsterdam time. The original 48-hour table remains as a detail view, with literal `mm` and `W/m²` units to prevent Grafana auto-scaling rainfall to micrometres or showing `wattm2`.

Two **rolling 24-hour** EV-weather opportunity gauges use the existing bounded hourly solar irradiance forecast, one for horizons `0..23` and one for `24..47`. Each hourly W/m² forecast is an hourly average; the sum divided by 1000 approximates horizontal solar irradiation in **kWh/m² per 24 hours** (one-hour intervals). The gauges show a capped percentage of the adjustable `Solar goal · 24h (kWh/m²)` variable (default **1.0**), not vehicle charge percentage or predicted rooftop PV electricity. A categorical stat suggests the brighter eligible 24-hour window when that goal is met, or `Wait for more sun` if neither reaches it. It is only a *weather-based advisory*; EV SOC, electricity tariffs, house demand, PV roof orientation/efficiency, charger characteristics and grid-price optimization are **not included**.

The EV panels require `weather_up=1`, successful target scraping, last successful external API poll within **35 minutes** and **24 horizon series in the latest effective scrape** per window. Completeness uses the most recent instant-vector count over 30 minutes *at an actual successful or failed scrape*: `(count(...) or vector(0)) and on() up{job="weather-prometheus-exporter"}` records **0** when an entire 24-hour window disappears, without inventing missing samples during the normal 15-minute scrape gap. The 30-minute lookback must not reuse an older complete count or blend older forecast values into a current charging recommendation. Missing or stale data yields `Forecast unavailable`, not an invented green/red recommendation. No changes to the exporter polling (600 seconds), Prometheus scraping (900 seconds), network policies or Vault location settings. All coordinates remain outside Git.

## Home Energy Monthly Insights

The dedicated [Home Energy Monthly Insights](../platform/observability/grafana/dashboards/home/home-energy-monthly.json)
dashboard (UID `home-energy-monthly`) is a compact six-calendar-month view.
It shows six observed-period totals, four monthly bar charts (including
total household use and estimated costs), a three-source temperature graph
with cold/warm background bands and a separate hourly gas-rate axis, and two
monthly detail tables with totals. The solar chart uses the pinned signed
Business Charts plugin to label the total above the stack and components
inside it; the measured total is never stacked a second time.
The KPI cards use the first and last available hourly samples, so a missing
reading at the start of a long period does not blank otherwise available data.
Tariffs reuse the technical dashboard's illustrative defaults and all inputs
live in Grafana's Controls menu. The room selector retains the explicitly
approved existing default and remains selectable. The existing diagnostic dashboards are
unchanged. See [monthly billing and energy model](home-energy-monthly-insights.md)
for configuration and accuracy limits.

## Home Energy Usage & Costs

The [Home Energy Usage & Costs](../platform/observability/grafana/dashboards/home/home-energy-insights.json)
dashboard reads DSMR's cumulative four electricity tariff registers, gas meter
and GoodWe cumulative generation to provide **calendar time-picker totals**
for an hour/day/month/year and hourly/daily/rolling-30-day trends. It uses
boundary register differences instead of scanning 365 days of 10-second raw
samples or interpreting a power graph as energy consumption. All monetary
amounts are estimates derived from editable tariff fields. See
[energy dashboard accounting and validation](home-energy-usage-costs.md) for
rates, limitations (including Dutch net metering ending in 2027),
time-zone/DST caveats and validation steps.

The Home Energy dashboard also includes **calendar-month comparison tables** for
gas, electricity import/export, PV generation/estimated local use and variable
costs; **Shelly room temperature/humidity**, **Daikin versus Open-Meteo outdoor
temperatures**, and editable **+0.5 °C / 48-hour weather what-if estimates**.
These additions use the existing `prometheus` datasource and do not add
exporters, credentials, or Kubernetes workloads. Month tables sample register
values hourly; check the existing selected-month KPI for meter-boundary
reconciliation. Details, accuracy limits, data availability, and validation are
in [energy dashboard accounting and validation](home-energy-usage-costs.md).

## Source and provisioning

Editable definitions are ordinary JSON under
`platform/observability/grafana/dashboards/`, organized in the same five domains.
The top-level `homelab-overview.json` provides the home page. There is one JSON
document per file. Edit these files and open a PR; managed dashboards are read-only
in Grafana, so UI edits cannot silently diverge from Git.

`platform/observability/kustomization.yaml` generates one ConfigMap per dashboard.
The existing logical ConfigMap names, dashboard UIDs and alert-linked panel IDs are
preserved. Content hashes are enabled, and Kustomize rewrites the Deployment's
projected ConfigMap references. A dashboard edit therefore updates the Grafana pod
template and triggers a rollout. Five folder projections replace individual
dashboard `subPath` mounts, which previously required manual restarts to update.
The root home-page JSON uses a single hashed `subPath` mount; its changes also
trigger a rollout.

Grafana's file provider reads `/var/lib/grafana/dashboards` with
`foldersFromFilesStructure: true`. Each folder is mounted separately with
file-level symlinks. A single projection with nested folder symlinks does not work
with Grafana's folder traversal; the smoke test reproduces Kubernetes's actual
AtomicWriter symlink layout. Mount paths use readable folder names;
the provider YAML itself stays under `/etc/grafana/provisioning/dashboards`.
These are different directories: provider YAML must not be scanned as dashboard
JSON. All resources remain in the existing observability Flux ownership boundary.
The Grafana PVC, security settings, secrets and alert rules are unchanged.

When adding a dashboard, add its JSON file, a ConfigMap generator and a projection
item. Use an explicit `{"type": "prometheus", "uid": "prometheus"}` datasource,
unique panel IDs and target `refId`s. Add navigation to its domain and the home page.
Use instant queries for current values and range queries for history. Keep missing
telemetry visible; do not make an unavailable target look healthy with invented
zero values. Preserve the UID and any panel ID referenced by an alert.

## Metrics contracts and repaired issues

Grafana uses the standalone `observability` Prometheus (`http://prometheus:9090`,
UID `prometheus`). It does not automatically use the separate Prometheus Operator
server in `monitoring`, and its static scrape configuration does not consume
ServiceMonitors.

- **Kubernetes Workloads** uses kube-state-metrics for scheduling state, requests
  and restarts, and cAdvisor for observed container usage and pod traffic.
  The new `kubernetes-cadvisor` scrape job uses verified HTTPS to the Kubernetes
  API server and the existing ServiceAccount token and `nodes/proxy` permission.
  It keeps only the four needed metric families. CPU/memory exclude empty and
  `POD` containers; pod network traffic deliberately includes the infra container.
  Namespace and pod selectors use metrics actually collected here.
- **Platform CPU** compares used host cores with total logical cores. Allocatable
  CPU is a Kubernetes scheduling budget and was an inconsistent denominator for
  host-wide usage. Node detail queries restrict the `node-exporter` job and label
  results by node, rather than exposing only IP addresses.
- **Home Climate** converts Unix seconds to milliseconds for Grafana's date units.
  It compares actual room temperatures with setpoints, shows operating mode/fan
  codes as states, and provides a room filter and API-poll age. `0` fan setting
  means a nonnumeric/automatic setting, not proof that the fan is off. Missing fan
  series remain missing and require exporter/device investigation.
- **Daikin collection** reads cached exporter metrics every 30 seconds. The prior
  ten-minute scrape interval exceeded Prometheus's five-minute default lookback,
  causing alternating instant-query gaps. The exporter still polls Onecta every
  600 seconds; this does not increase vendor API requests. Temperature lines use
  step interpolation, appropriate for these sampled readings.
- **Home Energy** contained two concatenated dashboard documents. Only the newer,
  complete definition is retained, with its existing UID.
- **Solar balance** aggregates single-site GoodWe and DSMR totals before
  subtraction: their `instance`/`job` labels differ, so direct subtraction returned
  an empty vector. Self-consumption is bounded to 0–100%, with no ratio at zero PV
  production. Multiple sites would require an explicit shared site label.
- **Pi-hole** uses the exporter's native `pihole_request_rate` gauge for queries/s.
  Daily and top-client reporting-window gauges are not monotonic counters. Client
  history displays reported counts, and a five-minute delta is labeled as a count
  change, including possible negative changes, rather than new queries.
- **Firewall Manager** shares an environment-namespace selector across all four
  dashboards to avoid mixing development, staging and production signals.
- **Prometheus storage** distinguishes scrape target counts, last-scrape samples,
  concurrent scrape durations and total active series. Its 50 GB comparison uses
  the configured decimal retention budget; it is not PVC/filesystem utilization
  or per-job disk accounting. Vault's mean latency uses a recent rate window.

Exporter contracts were checked against their source repositories:
Daikin `a9ca3ec48ce86426445f5ca0ca232cff8cf80678`, GoodWe
`cb88e74127e534a7a1779ae89942048bbe8643aa`, and Pi-hole exporter `v1.2.0`.
The deployed Daikin/GoodWe images use mutable `main` tags; these source checks do
not establish the exact binary currently running in the homelab.

## Imported and UI-created dashboards

The screenshots' **Cluster Monitoring for Kubernetes**, **K8S Dashboard** and
**Home Climate - ClickOps** are absent from the repository. Their complete JSON
and live errors cannot be reviewed here. A PR can provide the managed replacements
and fixes above, but cannot safely edit or remove unknown dashboards in Grafana's
database. Other root-level Grafana/Prometheus dashboards in the screenshot are
also outside the managed catalogue.

After deployment, compare the managed Platform Overview and Workloads dashboards
with the two imported Kubernetes dashboards, and managed Home Climate with the
ClickOps copy. Export any UI-only changes you want to keep before archiving or
deleting redundant copies. Preserve any valuable imported panels by submitting
their JSON through a later PR. Do not delete the `Homelab` folder automatically:
it can contain unmanaged dashboards and provisioned alert rules. Node-resource
and time-sync alert groups keep their existing alert folder and IDs.

## Validation and rollout

Local checks:

```bash
python3 scripts/test-longhorn-alerting.py
python3 scripts/test-grafana-dashboards.py
python3 scripts/test-node-resource-alerting.py
python3 scripts/test-grafana-provisioning.py  # Docker required
bash scripts/validate-kustomizations.sh
```

The dashboard test checks every JSON document, datasource UID, panel/target ID,
navigation link, generated ConfigMap and projected mount. Promtool parses every
panel expression and tests representative metric fixtures, including timestamp
conversion, room/pod selection, cross-exporter solar arithmetic, nighttime and
missing telemetry. The Docker smoke test loads the rendered definitions in the
repository's configured Grafana image, checks all dashboard/folder API responses,
and verifies the home page. It has no network connectivity, published ports or
homelab credentials, and always removes its own test container.

After merge and Flux reconciliation, the hashed dashboard references roll Grafana.
The existing generated Prometheus ConfigMap also changes its hash, rolling
Prometheus to load the new cAdvisor job and cached Daikin scrape interval. Check
both rollouts before evaluating dashboard data:

```bash
kubectl rollout status deployment/prometheus -n observability
kubectl rollout status deployment/grafana -n observability
```

Verify live Prometheus target health for `kube-state-metrics`, `node-exporter`,
`kubernetes-cadvisor` and `daikin-prometheus-exporter`. Compare cAdvisor's up-target
count with cluster nodes, then test CPU/memory data and namespace/pod selection in
Kubernetes Workloads. Check all five folders, preserved alert links, climate poll
age/date, and UI-only dashboards before retiring duplicates. Containerd must expose
the expected cAdvisor families; an absent family is a live collection problem,
not a reason to make a panel display fabricated zeroes. These live checks cannot
be claimed from an isolated development environment.
