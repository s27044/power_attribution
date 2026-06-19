from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from .influx import query_df, metrics_endpoint, pve_endpoint

TELEGRAF_TO_PVESTATD = {"pve01": "s27044", "serverb": "pve-soyo", }


def _iso(t):
    if isinstance(t, datetime):
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return t


def _utc_timestamp(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if pd.isna(ts):
        raise ValueError(f"invalid timestamp {value!r}")
    if ts.tzinfo is None:
        return ts.tz_localize("UTC")
    return ts.tz_convert("UTC")


# --- metrics bucket templates (host tag = Telegraf-side: pve01 / serverb) -----

FLUX_HOST_CPU = """
from(bucket:"{bucket}") |> range(start:{start}, stop:{stop})
  |> filter(fn:(r) => r.host == "{host}")
  |> filter(fn:(r) => r._measurement == "cpu" and r.cpu == "cpu-total")
  |> filter(fn:(r) => r._field == "usage_user" or r._field == "usage_system"
                   or r._field == "usage_iowait" or r._field == "usage_active"
                   or r._field == "usage_idle")
  |> aggregateWindow(every: 10s, fn: mean, createEmpty: false)
  |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")
"""

FLUX_HOST_MEM = """
from(bucket:"{bucket}") |> range(start:{start}, stop:{stop})
  |> filter(fn:(r) => r.host == "{host}")
  |> filter(fn:(r) => r._measurement == "mem")
  |> filter(fn:(r) => r._field == "used_percent" or r._field == "available_percent"
                   or r._field == "used" or r._field == "cached")
  |> aggregateWindow(every: 10s, fn: mean, createEmpty: false)
  |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")
"""

FLUX_HOST_DISKIO = """
from(bucket:"{bucket}") |> range(start:{start}, stop:{stop})
  |> filter(fn:(r) => r.host == "{host}")
  |> filter(fn:(r) => r._measurement == "diskio")
  |> filter(fn:(r) => r._field == "read_bytes" or r._field == "write_bytes"
                   or r._field == "reads" or r._field == "writes"
                   or r._field == "io_time")
  |> drop(columns:["name"])
  |> group(columns:["_field"])
  |> aggregateWindow(every: 10s, fn: sum, createEmpty: false)
  |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")
"""

FLUX_HOST_NET = """
from(bucket:"{bucket}") |> range(start:{start}, stop:{stop})
  |> filter(fn:(r) => r.host == "{host}")
  |> filter(fn:(r) => r._measurement == "net")
  |> filter(fn:(r) => r._field == "bytes_sent" or r._field == "bytes_recv"
                   or r._field == "packets_sent" or r._field == "packets_recv")
  |> filter(fn:(r) => r.interface != "lo" and r.interface != "all")
  |> drop(columns:["interface"])
  |> group(columns:["_field"])
  |> aggregateWindow(every: 10s, fn: sum, createEmpty: false)
  |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")
"""

FLUX_RAPL_PACKAGE = """
from(bucket:"{bucket}") |> range(start:{start}, stop:{stop})
  |> filter(fn:(r) => r.host == "{host}")
  |> filter(fn:(r) => r._measurement == "powerstat_package")
  |> filter(fn:(r) => r._field == "current_power_consumption_watts")
  |> aggregateWindow(every: 10s, fn: mean, createEmpty: false)
  |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")
"""

FLUX_TAPO = """
from(bucket:"{bucket}") |> range(start:{start}, stop:{stop})
  |> filter(fn:(r) => r.host == "{host}")
  |> filter(fn:(r) => r._measurement == "tapo_power")
  |> filter(fn:(r) => r._field == "current_power_w")
  |> aggregateWindow(every: 10s, fn: mean, createEmpty: false)
  |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")
"""

FLUX_GUEST_TELEGRAF = """
from(bucket:"{bucket}") |> range(start:{start}, stop:{stop})
  |> filter(fn:(r) => r.host == "{host}")
  |> filter(fn:(r) => r._measurement == "proxmox")
  |> filter(fn:(r) => exists r.vm_name)
  |> filter(fn:(r) => r._field == "cpuload" or r._field == "mem_used"
                   or r._field == "mem_total" or r._field == "disk_used"
                   or r._field == "disk_used_percentage")
  |> aggregateWindow(every: 10s, fn: mean, createEmpty: false)
  |> pivot(rowKey:["_time","vm_name","vm_type"], columnKey:["_field"], valueColumn:"_value")
"""

# pvestatd 'system' measurement: it carries the I/O counters
# (diskread, diskwrite, netin, netout) and the current CPU/memory
# The host tag in pvestatd is set to the *guest's* hostname; we filter on
# nodename ('s27044' or 'pve-soyo') to split it by physical host.
FLUX_GUEST_PVE = """
from(bucket:"{bucket}") |> range(start:{start}, stop:{stop})
  |> filter(fn:(r) => r._measurement == "system")
  |> filter(fn:(r) => r.nodename == "{pve_host}")
  |> filter(fn:(r) => r.object == "qemu" or r.object == "lxc")
  |> filter(fn:(r) => r._field == "cpu" or r._field == "cpus"
                   or r._field == "mem" or r._field == "maxmem"
                   or r._field == "disk" or r._field == "maxdisk"
                   or r._field == "diskread" or r._field == "diskwrite"
                   or r._field == "netin" or r._field == "netout"
                   or r._field == "uptime")
  |> aggregateWindow(every: 10s, fn: mean, createEmpty: false)
  |> pivot(rowKey:["_time","vmid","object"], columnKey:["_field"], valueColumn:"_value")
"""

_CHANNELS_METRICS = (("host_cpu", FLUX_HOST_CPU), ("host_mem", FLUX_HOST_MEM), ("host_diskio", FLUX_HOST_DISKIO),
                     ("host_net", FLUX_HOST_NET), ("rapl_package", FLUX_RAPL_PACKAGE), ("tapo", FLUX_TAPO))


def load_window(start, stop, host: str = "pve01") -> dict[str, pd.DataFrame]:
    """Load every channel for one host across a single, time window.

    Per-guest data ('guests') is sourced from pvestatd's 'system' measurement
    rather than Telegraf's `inputs.proxmox`: the latter only exposes
    allocation fields (cpuload, mem_used, disk_used) and lacks the I/O
    counters (diskread, diskwrite, netin, netout) that the per-guest power
    model needs.

    For windows longer than ~1 h, use load_window_chunked, which slices the
    window into pieces small enough not to overload mon01's InfluxDB.

    host: Telegraf-side tag, either "pve01" (Server A) or "serverb"
          (Server B). The corresponding pvestatd nodename is looked up via
          TELEGRAF_TO_PVESTATD.
    """
    if host not in TELEGRAF_TO_PVESTATD:
        raise ValueError(f"unknown host {host!r}; expected one of "
                         f"{list(TELEGRAF_TO_PVESTATD)}")
    m = metrics_endpoint()
    p = pve_endpoint()
    s, e = _iso(start), _iso(stop)
    fmt_metrics = dict(bucket=m.bucket, start=s, stop=e, host=host)
    fmt_pve = dict(bucket=p.bucket, start=s, stop=e, pve_host=TELEGRAF_TO_PVESTATD[host])
    out = {name: query_df(flux.format(**fmt_metrics), m) for name, flux in _CHANNELS_METRICS}
    out["guests"] = query_df(FLUX_GUEST_PVE.format(**fmt_pve), p)
    return out


def load_window_chunked(start, stop, host: str = "pve01", chunk: str = "1h", verbose: bool = True) -> dict[
    str, pd.DataFrame]:
    """Load every channel by issuing many short queries instead of one big one.

    For multi-hour windows on a memory-constrained InfluxDB (the
    mon01-on-Server-A setup in chapter 5.2.3), a single 38-hour aggregate
    query can exhaust the container's RAM. This loader slices the window
    into `chunk`-sized intervals (default 1 hour), queries each, and
    concatenates the per-channel results on the Python side.

    start, stop : pandas-parseable timestamps (UTC).
    host        : "pve01" or "serverb".
    chunk       : frequency string.
    verbose     : print one progress line per chunk.

    """
    if host not in TELEGRAF_TO_PVESTATD:
        raise ValueError(f"unknown host {host!r}; expected one of "
                         f"{list(TELEGRAF_TO_PVESTATD)}")
    start_ts = _utc_timestamp(start)
    stop_ts = _utc_timestamp(stop)
    edges = pd.date_range(start_ts, stop_ts, freq=chunk, inclusive="both")
    if edges[-1] < stop_ts:
        edges = edges.append(pd.DatetimeIndex([stop_ts]))

    bins = list(zip(edges[:-1], edges[1:]))
    accum: dict[str, list[pd.DataFrame]] = {name: [] for name, _ in _CHANNELS_METRICS}
    accum["guests"] = []
    accum["pve_guests"] = []

    for i, (a, b) in enumerate(bins, start=1):
        if verbose:
            print(f"[{i:>3}/{len(bins)}] {host}  {a}  ->  {b}", flush=True)
        win = load_window(a, b, host=host)
        for k, v in win.items():
            if v is not None and not v.empty:
                accum[k].append(v)

    out: dict[str, pd.DataFrame] = {}
    for k, frames in accum.items():
        out[k] = (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame())
    return out
