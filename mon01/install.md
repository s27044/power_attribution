# Monitoring container (`mon01`) - install guide

This is the consolidated build for the observability stack running inside the mon01 LXC container on Server A, covering
thesis sections 5.2.3–5.2.5. It comprises the Debian 13 container itself, InfluxDB v2 (with its tokens and the two
buckets), Grafana OSS, and the Mosquitto MQTT broker. All commands run inside mon01 unless otherwise noted. Replace
every CHANGE_ME_* placeholder with a real secret, and record it somewhere safe.

Network: `mon01` is `192.168.1.223`; the Proxmox host (Server A) is
`192.168.1.220`. Adjust if your LAN differs.

## 1. Container (CTID 100, on the Proxmox host)

```bash
# on the Proxmox host
pveam update
pveam download local debian-13-standard_13.1-2_amd64.tar.zst

pct create 100 \
  local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst \
  --hostname mon01 \
  --cores 2 --memory 2048 --swap 512 \
  --rootfs local-lvm:16 \
  --net0 name=eth0,bridge=vmbr0,ip=192.168.1.223/24,gw=192.168.1.1 \
  --nameserver 1.1.1.1 \
  --features nesting=1 --unprivileged 1 --onboot 1 --start 1

pct exec 100 -- passwd
pct enter 100
```

```bash
# inside mon01
apt update && apt -y full-upgrade
apt -y install curl wget gnupg lsb-release ca-certificates apt-transport-https \
               software-properties-common openssh-server vim less htop tmux \
               net-tools iputils-ping jq
systemctl enable --now ssh
```

## 2. InfluxDB v2 (2.9.0)

```bash
# inside mon01
wget -qO- https://repos.influxdata.com/influxdata-archive.key \
  | gpg --dearmor | tee /usr/share/keyrings/influxdata-archive-keyring.gpg >/dev/null
echo "deb [signed-by=/usr/share/keyrings/influxdata-archive-keyring.gpg] \
https://repos.influxdata.com/debian stable main" \
  > /etc/apt/sources.list.d/influxdata.list
apt update && apt -y install influxdb2 influxdb2-cli
systemctl enable --now influxdb

influx setup --host http://localhost:8086 \
  --org proxmox-energy --bucket metrics \
  --username admin --password 'CHANGE_ME_ADMIN_PASSWORD' \
  --retention 30d --force
```

Create the second bucket (`pve`, for the pvestatd streams) and the scoped
tokens. The operator token is kept only for admin tasks via the web UI.

```bash
# inside mon01
influx bucket create --org proxmox-energy --name pve --retention 30d

ORG_ID=$(influx org list --name proxmox-energy --hide-headers | awk '{print $1}')
M_ID=$(influx bucket list --org proxmox-energy --name metrics --hide-headers | awk '{print $1}')
P_ID=$(influx bucket list --org proxmox-energy --name pve     --hide-headers | awk '{print $1}')

influx auth create --org-id "$ORG_ID" --description "telegraf-write"          --write-bucket "$M_ID"
influx auth create --org-id "$ORG_ID" --description "serverb-telegraf-write"  --write-bucket "$M_ID"
influx auth create --org-id "$ORG_ID" --description "pvestatd-write"          --write-bucket "$P_ID"
influx auth create --org-id "$ORG_ID" --description "pvestatd-serverb-write"  --write-bucket "$P_ID"
influx auth create --org-id "$ORG_ID" --description "ml-read"                 --read-bucket  "$M_ID"
influx auth create --org-id "$ORG_ID" --description "pve-read"                --read-bucket  "$P_ID"
```

### Token summary

| Token description        | Scope           | Consumer                                               |
|--------------------------|-----------------|--------------------------------------------------------|
| `telegraf-write`         | write `metrics` | Telegraf on Server A (`telegraf/servera.conf`)         |
| `serverb-telegraf-write` | write `metrics` | Telegraf on Server B (`telegraf/serverb.conf`)         |
| `pvestatd-write`         | write `pve`     | pvestatd on Server A (`pvestatd/servera-status.cfg`)   |
| `pvestatd-serverb-write` | write `pve`     | pvestatd on Server B (`pvestatd/serverb-status.cfg`)   |
| `ml-read`                | read `metrics`  | analytical pipeline + Grafana (`INFLUX_TOKEN_METRICS`) |
| `pve-read`               | read `pve`      | analytical pipeline + Grafana (`INFLUX_TOKEN_PVE`)     |

## 3. Grafana OSS (13.0.1)

```bash
# inside mon01
mkdir -p /etc/apt/keyrings/
wget -qO- https://apt.grafana.com/gpg.key \
  | gpg --dearmor | tee /etc/apt/keyrings/grafana.gpg >/dev/null
echo "deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main" \
  > /etc/apt/sources.list.d/grafana.list
apt update && apt -y install grafana
systemctl enable --now grafana-server
```

Open `http://192.168.1.223:3000/`, set the admin password, then add two
InfluxDB data sources (Flux, URL `http://localhost:8086`, org `proxmox-energy`):
one named `InfluxDB-metrics` (default bucket `metrics`, `ml-read` token) and one
named `InfluxDB-pve` (default bucket `pve`, `pve-read` token).

## 4. Mosquitto MQTT broker

```bash
# inside mon01
apt -y install mosquitto mosquitto-clients

mosquitto_passwd -c -b /etc/mosquitto/passwd tapo         'CHANGE_ME_TAPO_PASSWORD'
mosquitto_passwd    -b /etc/mosquitto/passwd telegraf     'CHANGE_ME_TELEGRAF_PASSWORD'
mosquitto_passwd    -b /etc/mosquitto/passwd tapo_serverb 'CHANGE_ME_SERVERB_PASSWORD'
chown root:mosquitto /etc/mosquitto/passwd
chmod 0640           /etc/mosquitto/passwd

cat <<'EOF' > /etc/mosquitto/conf.d/local.conf
listener 1883 0.0.0.0
allow_anonymous false
password_file /etc/mosquitto/passwd
persistence true
persistence_location /var/lib/mosquitto/
log_dest file /var/log/mosquitto/mosquitto.log
EOF

systemctl restart mosquitto
```

MQTT users: `tapo` (both bridge instances publish) and `telegraf` (Telegraf on
**both** Server A and Server B subscribes — this matches the live
`telegraf/serverb.conf`, which authenticates as `telegraf`). The `tapo_serverb`
user created above is a carry-over from the earlier Server-B-as-Docker design;
the shipped systemd-on-`mon01` bridge publishes as `tapo`, so `tapo_serverb` is
**optional** in this deployment. Confirm against your live broker before relying
on either — and see the note below on keeping the thesis text consistent.

## 5. Tapo bridges

Both bridge instances run here on `mon01` from `../bridge/`.

> **Two one-time requirements that otherwise cause silent failures** (learned
> during the build): (1) in the Tapo phone app enable **Settings → Third-party
> compatibility** for *both* plugs, or the KLAP handshake refuses every
> authenticated request regardless of credentials; (2) pin each plug to a
> **static DHCP lease** on your router, or the bridge silently stops publishing
> the next time the plug's address changes.

```bash
# inside mon01
apt -y install python3 python3-venv python3-pip
mkdir -p /opt/tapo-bridge
cp ../bridge/bridge.py /opt/tapo-bridge/

python3 -m venv /opt/tapo-bridge/venv
/opt/tapo-bridge/venv/bin/pip install --upgrade pip
/opt/tapo-bridge/venv/bin/pip install tapo paho-mqtt python-dotenv

# Two env files - one per plug. Use the bridge-specific template:
cp ../bridge/.env.example /opt/tapo-bridge/.env          # plug-A
cp ../bridge/.env.example /opt/tapo-bridge/.env-serverb  # plug-B
chmod 0600 /opt/tapo-bridge/.env /opt/tapo-bridge/.env-serverb
# Fill in TAPO_EMAIL, TAPO_PASSWORD, TAPO_HOST, MQTT_USER, MQTT_PASS in both.
# For /opt/tapo-bridge/.env-serverb you MUST additionally set:
#   HOST_TAG=serverb
#   MQTT_TOPIC=energy/serverb/tapo_p115
#   TAPO_HOST=<plug-B IP>
# (bridge.py defaults HOST_TAG to "pve01" if unset, so plug-A needs nothing
# extra; plug-B must override it or its samples will be tagged as Server A.)

# Install the three systemd units and start the two bridge services.
cp ../bridge/tapo-bridge.service          /etc/systemd/system/
cp ../bridge/tapo-bridge-serverb.service  /etc/systemd/system/
cp ../bridge/tapo-restart.service         /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now tapo-bridge tapo-bridge-serverb
```

`tapo-restart.service` is a oneshot helper that restarts both bridge units
together; run it (or wire it to a timer) when plug handles need refreshing.
