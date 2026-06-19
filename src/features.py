from __future__ import annotations

import numpy as np
import pandas as pd

TAPO_LAG_SECONDS = 5
TARGET_COL = "tapo_current_power_w"


def _to_index(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.copy()
    df = df.drop(columns=[c for c in ("result", "table", "_start", "_stop", "_measurement") if c in df.columns])
    df["_time"] = pd.to_datetime(df["_time"], utc=True)
    return df.set_index("_time").sort_index()


def _resample10(df: pd.DataFrame) -> pd.DataFrame:
    return df.resample("10s").mean(numeric_only=True) if not df.empty else df


def _diff_rate(s: pd.Series, dt_s: int = 10) -> pd.Series:
    d = s.diff()
    d[d < 0] = np.nan
    return d / dt_s


def build_host_frame(channels: dict[str, pd.DataFrame]) -> pd.DataFrame:
    cpu = _resample10(_to_index(channels["host_cpu"]))
    mem = _resample10(_to_index(channels["host_mem"]))
    dio = _resample10(_to_index(channels["host_diskio"]))
    net = _resample10(_to_index(channels["host_net"]))
    rapl = _resample10(_to_index(channels["rapl_package"]))
    tapo = _resample10(_to_index(channels["tapo"]))

    if not tapo.empty:
        # Chapter 5.1.6: shift backward by 5 s, then re-bin
        tapo = tapo.shift(periods=-TAPO_LAG_SECONDS, freq="s").resample("10s").mean(numeric_only=True)

    frame = pd.concat([cpu.add_prefix("host_cpu_"), mem.add_prefix("host_mem_"), dio.add_prefix("host_dio_"),
                       net.add_prefix("host_net_"), rapl.add_prefix("rapl_"), tapo.add_prefix("tapo_"), ], axis=1,
                      join="outer")

    # Convert counter fields to per-second rates (chapter 5.1.6)
    for col in ("host_dio_read_bytes", "host_dio_write_bytes", "host_net_bytes_sent", "host_net_bytes_recv"):
        if col in frame.columns:
            frame[col + "_rate"] = _diff_rate(frame[col])
    return frame


def pivot_guests(channels: dict[str, pd.DataFrame], source: str = "telegraf") -> pd.DataFrame:
    """Pivot the per-guest channel into wide columns: one column per (vmid, field).

    source: "telegraf" (10 s grid, more fields) or "pvestatd" (60 s grid, JSON-encoded fields ignored).
    """
    key = "guests" if source == "telegraf" else "pve_guests"
    g = channels.get(key, pd.DataFrame())
    if g is None or g.empty:
        return pd.DataFrame()
    g = g.copy()
    g["_time"] = pd.to_datetime(g["_time"], utc=True)
    g["vmid"] = g["vmid"].astype(str)
    skip = {"_time", "vmid", "type", "name", "host", "result", "table", "_start", "_stop", "_measurement", "object"}
    fields = [c for c in g.columns if c not in skip and pd.api.types.is_numeric_dtype(g[c])]
    rows: list[pd.DataFrame] = []
    for vmid, sub in g.groupby("vmid"):
        sub = sub.set_index("_time").sort_index()[fields]
        sub = sub.resample("10s").mean(numeric_only=True)
        sub.columns = [f"guest_{vmid}_{c}" for c in sub.columns]
        rows.append(sub)
    if not rows:
        return pd.DataFrame()
    out: pd.DataFrame = pd.concat(rows, axis=1, join="outer")
    for col in out.columns.to_list():
        if col.endswith(("_disk_read", "_disk_write", "_netin", "_netout", "_diskread", "_diskwrite")):
            out[col + "_rate"] = _diff_rate(out.loc[:, col])
    return out


def build_feature_matrix(channels: dict[str, pd.DataFrame], host: str = "pve01",
                         include_pvestatd: bool = True) -> pd.DataFrame:
    """Combine host metrics + per-guest pivot into one wide feature matrix.

    host: Telegraf-side tag of the source machine.
    include_pvestatd: if True, also merge in pvestatd's per-guest stream
    """
    host_df = build_host_frame(channels)
    guests = pivot_guests(channels, source="telegraf")
    if not guests.empty:
        host_df = host_df.join(guests, how="outer")
    if include_pvestatd:
        pve = pivot_guests(channels, source="pvestatd")
        if not pve.empty:
            pve = pve.add_prefix("pvestatd_")
            host_df = host_df.join(pve, how="outer")
    host_df["host"] = host
    return host_df


def drop_long_gaps(df: pd.DataFrame, max_consecutive: int = 1) -> pd.DataFrame:
    """Interpolate short gaps (≤ max_consecutive samples), drop rows in longer ones."""
    if df.empty:
        return df
    out = df.copy()
    numeric = out.select_dtypes("number").columns
    for col in numeric:
        s = out[col]
        gaps = s.isna().astype(int).groupby(s.notna().cumsum()).cumsum()
        s = s.interpolate(limit=max_consecutive, limit_direction="both")
        s[gaps > max_consecutive] = np.nan
        out[col] = s
    return out.dropna(subset=numeric, how="any")


def host_intersection_features(df_a: pd.DataFrame, df_b: pd.DataFrame) -> list[str]:
    """Columns common to two host matrices, excluding per-guest columns, the
    host tag, and the prediction target. Excluding TARGET_COL is essential:
    leaving the wall-plug reading in the cross-host feature set lets the model
    predict the target from the target, which collapses the transfer error to
    a near-zero value."""
    a = {c for c in df_a.columns if not c.startswith(("guest_", "pvestatd_"))}
    b = {c for c in df_b.columns if not c.startswith(("guest_", "pvestatd_"))}
    return sorted((a & b) - {"host", TARGET_COL})
