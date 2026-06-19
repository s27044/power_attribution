# Per-Guest Energy Estimation on Proxmox VE

This repository holds the companion code and configuration for the engineering thesis. Two Proxmox VE hosts feed host
metrics, Intel RAPL package power, per-guest Proxmox REST-API counters, and a TP-Link Tapo P115 wall-plug reference into
a single InfluxDB v2 instance on the monitoring container mon01: Server A (s27044, an i5-8265U laptop) and Server B (
pve-soyo, an Intel N150 mini-PC running production services). Data lands in two buckets (metrics from Telegraf, pve from
pvestatd). A Python pipeline builds feature matrices and trains a Random Forest to estimate per-guest power; the
resulting model is then evaluated across both hosts. See thesis Figure 5.1 for the data-flow diagram this layout
mirrors.

## Repository layout

- `bridge/` - shared Tapo→MQTT bridge (`bridge.py`); two per-plug service units (`tapo-bridge.service` for plug-A,
  `tapo-bridge-serverb.service` for plug-B); a oneshot `tapo-restart.service` that bounces both at once; and the
  bridge-side env template (`.env.example`)
- `telegraf/` - per-host Telegraf configs (`servera.conf`, `serverb.conf`); secrets are `REPLACE` placeholders
- `pvestatd/` - per-host pvestatd InfluxDB targets (`servera-status.cfg`, `serverb-status.cfg`); tokens are `REPLACE`
  placeholders
- `mon01/` - `install.md`, the consolidated monitoring-container build (InfluxDB, Grafana, Mosquitto)
- `hosts/` - `install.md`, on-host Telegraf + pvestatd deployment for the two Proxmox hosts
- `scripts/` - load-matrix drivers (`run_cell.sh`, `run_pass.sh`)
- `src/` - analytical Python package (InfluxDB access, datasets, features, models, tuning, evaluation, SHAP, reports)
- `notebooks/` - analysis notebooks `00_verification` → `11_schema`
- `figures/` - `figure_5_1_data_flow.png`
- `.env.example` - workstation env template (analytical pipeline)
- `requirements.txt` - pinned Python dependencies for the analytical pipeline
- `LICENSE` - MIT licence
- `.gitignore` - keeps `.env` files and generated `data/`/`model/` out of the repo

## Reproduce

1. `cp .env.example .env` and fill in your tokens and credentials.
2. `python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt`
3. Deploy the collection stack: build the monitoring container with `mon01/install.md`, then deploy the on-host
   collectors (Telegraf + pvestatd) with `hosts/install.md`. The Tapo bridges run on `mon01` (see its guide).
4. Run the notebooks `00_verification` → `11_schema` in order. `07_servera_train_and_test` can be skipped - it was a
   standalone train/test verification cross-check used during development, and its `rf_servera_standalone.joblib` is not
   consumed by any later notebook (the canonical Server A model comes from `03_rf_tuning` + `04_evaluation`).

Configuration files in this repository are published with credentials replaced by placeholders; supply real values
locally (never commit `.env`). See thesis chapter 5, especially section 5.3.6, for the full design rationale.

## Licence

Released under the MIT License - see `LICENSE`.
