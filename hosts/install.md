# Proxmox host deployment - Telegraf and pvestatd (Server A and Server B)

Companion to `../mon01/install.md`. That guide builds the monitoring container (InfluxDB, Grafana, Mosquitto, and the
Tapo bridges). **This** guide deploys the two collectors that run directly on each Proxmox host:

- **Telegraf** - host CPU/mem/disk/net, Intel RAPL package power, per-guest counters from the Proxmox REST API, and the
  plug stream from MQTT.
- **pvestatd** - Proxmox's native per-guest exporter.

Both physical machines are full Proxmox VE hosts, so per-guest data comes from `inputs.proxmox`. Replace every `REPLACE`
placeholder with the real token/password.

| Host     | OS hostname / IP           | Telegraf `host` tag | Configs to deploy                                      |
|----------|----------------------------|---------------------|--------------------------------------------------------|
| Server A | `s27044` / 192.168.1.220   | `pve01`             | `telegraf/servera.conf`, `pvestatd/servera-status.cfg` |
| Server B | `pve-soyo` / 192.168.1.112 | `serverb`           | `telegraf/serverb.conf`, `pvestatd/serverb-status.cfg` |

---

## 1. RAPL prerequisites

Without these, `inputs.intel_powerstat` silently reports **0 W**.

```bash
# on each Proxmox host
lsmod | grep -E 'rapl|msr'          # expect intel_rapl_msr, intel_rapl_common, msr
# if any are missing, load and persist them:
modprobe intel_rapl_common intel_rapl_msr msr
printf 'intel_rapl_common\nintel_rapl_msr\nmsr\n' > /etc/modules-load.d/rapl.conf

# confirm the powercap tree is populated
ls /sys/devices/virtual/powercap/intel-rapl/
#   Server A (i5-8265U): package-0 + psys
#   Server B (N150):     package-0 only
```

The `intel_powerstat` plugin reads `MSR_RAPL_POWER_UNIT` through perf, which the default paranoia level forbids. Lower
it (runtime + persistent):

```bash
sysctl -w kernel.perf_event_paranoid=0
echo "kernel.perf_event_paranoid=0" > /etc/sysctl.d/99-telegraf-perf.conf
```

---

## 2. Proxmox API token for Telegraf (one per host)

`inputs.proxmox` authenticates with a read-only token (`PVEAuditor` role):

```bash
# on each Proxmox host
pveum user add telegraf@pve --comment "Telegraf metrics scraper"
pveum aclmod / --user telegraf@pve --role PVEAuditor
pveum user token add telegraf@pve metrics --privsep 0
```

The token id is `telegraf@pve!metrics`; paste the printed value into the `api_token = "REPLACE"` line of that host's
Telegraf config (_paragraph 4_).

---

## 3. Install Telegraf and run it as root

```bash
# on each Proxmox host
wget -qO- https://repos.influxdata.com/influxdata-archive.key \
  | gpg --dearmor | tee /usr/share/keyrings/influxdata-archive-keyring.gpg >/dev/null
echo "deb [signed-by=/usr/share/keyrings/influxdata-archive-keyring.gpg] \
https://repos.influxdata.com/debian stable main" \
  > /etc/apt/sources.list.d/influxdata.list
apt update && apt -y install telegraf
systemctl enable telegraf          # do NOT start yet
```

Telegraf must run as **root**: the RAPL sysfs counters are root-only since Linux 5.10, and the local Proxmox API call is
simplest as root.

```bash
mkdir -p /etc/systemd/system/telegraf.service.d
cat <<'EOF' > /etc/systemd/system/telegraf.service.d/override.conf
[Service]
User=root
Group=root
EOF
systemctl daemon-reload
```

---

## 4. Deploy the per-host config

Copy the matching config from this repo onto the host:

```bash
# Server A:
cp telegraf/servera.conf /etc/telegraf/telegraf.conf
# Server B:
cp telegraf/serverb.conf /etc/telegraf/telegraf.conf
```

Fill the three `REPLACE` placeholders in `/etc/telegraf/telegraf.conf`:

- `outputs.influxdb_v2` token = the host's `*-telegraf-write` token (`mon01/install.md`).
- `inputs.proxmox` `api_token` = the Proxmox token from §2.
- `inputs.mqtt_consumer` password = the **`telegraf`** MQTT user's password (`mon01/install.md`).

> The `mqtt_consumer` block subscribes as the `telegraf` MQTT user on **both**
> hosts. The bridges publish as `tapo`; `telegraf` only subscribes.

Validate, then start:

```bash
telegraf --config /etc/telegraf/telegraf.conf --test 2>&1 | head -40
# expect: cpu/mem/diskio/net/system, powerstat_package (non-zero watts),
#         proxmox (per guest), tapo_power. host tag = pve01 (A) / serverb (B).
systemctl restart telegraf
```

---

## 5. pvestatd

`/etc/pve/status.cfg` is managed by the Proxmox cluster filesystem. Drop in the host's target file and fill its
`REPLACE` token (the host's `pvestatd-*-write` token from `mon01/install.md`):

```bash
# Server A:
cp pvestatd/servera-status.cfg /etc/pve/status.cfg
# Server B:
cp pvestatd/serverb-status.cfg /etc/pve/status.cfg
# edit /etc/pve/status.cfg, replace the token, then:
systemctl restart pvestatd
```

Both hosts' pvestatd write into the same `pve` bucket; the target names differ (`influxdb-mon01` vs
`influxdb-mon01-serverb`) so they stay distinguishable.

---

## 6. Verify both hosts are flowing

Confirm the four expected `host` tags appear: `pve01` + `serverb` in the `metrics` bucket (Telegraf), and `s27044` +
`pve-soyo` in the `pve` bucket (pvestatd). The analytical pipeline's `TELEGRAF_TO_PVESTATD` map in `src/datasets.py`
depends on exactly this four-tag layout.
