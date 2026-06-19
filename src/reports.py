from __future__ import annotations

import os
import textwrap
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

mpl.rcdefaults()
plt.style.use('bmh')


def fig_load_matrix(df_meta: pd.DataFrame, out_path: str | os.PathLike[str]) -> None:
    fig, ax = plt.subplots(figsize=(10, 4))
    sns.scatterplot(data=df_meta, x="start", y="cell_id", hue="category", s=60, ax=ax)
    ax.set_xlabel("Wall-clock time")
    ax.set_ylabel("Load cell")
    ax.set_title("Figure 6.1 — Load matrix execution timeline")
    fig.tight_layout()
    fig.savefig(out_path, dpi=180)
    plt.close(fig)


def fig_power_vs_cpu(df: pd.DataFrame, out_path: str | os.PathLike[str], hue_col: str = "host") -> dict:
    fig, ax = plt.subplots(figsize=(6, 5))
    fits = {}
    for host, sub in df.groupby(hue_col):
        x = sub["host_cpu_usage_active"].to_numpy(dtype=float)
        y = sub["tapo_current_power_w"].to_numpy(dtype=float)
        ok = np.isfinite(x) & np.isfinite(y)
        x, y = x[ok], y[ok]
        ax.scatter(x, y, s=4, alpha=0.4, label=str(host))
        if x.size >= 2:
            slope, intercept = np.polyfit(x, y, 1)
            fits[str(host)] = {"slope_w_per_cpu_pct": float(slope), "intercept_w": float(intercept)}
            xs = np.array([float(x.min()), float(x.max())])
            ax.plot(xs, slope * xs + intercept, lw=1.5,
                    label=f"{host} fit: {slope:.3f} W/% (intercept {intercept:.1f} W)")
    ax.legend()
    ax.set_xlabel("Host CPU usage (%)")
    ax.set_ylabel("Wall-plug power (W)")
    ax.set_title("Figure 6.2 — Power vs. host CPU usage, by host")
    fig.tight_layout()
    fig.savefig(out_path, dpi=180)
    plt.close(fig)
    return fits


def fig_pred_vs_true(y_true, y_pred, title: str, out_path: str | os.PathLike[str]) -> None:
    fig, ax = plt.subplots(figsize=(5.5, 5.5))
    ax.scatter(y_true, y_pred, s=6, alpha=0.4)
    lo = float(min(y_true.min(), y_pred.min()))
    hi = float(max(y_true.max(), y_pred.max()))
    ax.plot([lo, hi], [lo, hi], "k--", lw=1)
    ax.set_xlabel("Measured (W)")
    ax.set_ylabel("Predicted (W)")
    ax.set_title("\n".join(textwrap.wrap(title, 40)), fontsize=10)
    fig.tight_layout()
    fig.savefig(out_path, dpi=180, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def table_metrics(rows, out_path: str | os.PathLike[str]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_path, index=False)
    return df
