"""Per-guest power decomposition via marginal measurement.

The host-level Random Forest in src.rf_model predicts total wall-plug power for a
Proxmox host from a feature set that includes per-guest columns. It answers P_host = f(features)
but leaves P_guest_g = ? unresolved for each guest g.
This module addresses that gap through the marginal-measurement formulation.

The controlled load matrix on Server A runs one workload on one guest at a time.
For each such cell, the marginal power contribution of the active guest is the wall-plug
reading minus the idle baseline measured on the C00 cells. Those marginal readings, paired
with the active guest's own features, form a training set whose target is a per-guest quantity.

The trained model is guest-agnostic: each training row contains only the active guest's own
features (CPU load, memory usage, byte counters and their derived rates), stripped of the vmid
prefix used in the host matrix.

This pipeline is kept separate from the host-level RF in src.rf_model. The two models serve different
purposes and are held to different ground truth: the host-level model fits total power against wall-plug
readings, while the per-guest model is evaluated against marginal-cell deltas. Both share the
feature builder and metric helpers in src.evaluation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

from .features import TARGET_COL

GUEST_NAME_TO_VMID = {"vm01": "200", "lxc01": "201", }

GUEST_TYPE_BY_VMID = {"100": "lxc", "102": "qemu", "200": "qemu", "201": "lxc", }

GUEST_FEATURE_FIELDS = ("cpu", "diskread_rate", "diskwrite_rate", "netin_rate", "netout_rate",)

_GUEST_COL_PATTERN = re.compile(r"^guest_(\d+)_(.+)$")


def _vmid_for_cell(guest_label: str) -> Optional[str]:
    """Map the cells.csv `guest` value to a Proxmox vmid string.
    """
    return GUEST_NAME_TO_VMID.get(guest_label)


def discover_vmids(matrix: pd.DataFrame, exclude: Iterable[str] = ()) -> list[str]:
    """List the vmids that have per-guest columns in `matrix`.
    """
    seen: set[str] = set()
    excl = set(exclude)
    for col in matrix.columns:
        m = _GUEST_COL_PATTERN.match(col)
        if m:
            vmid = m.group(1)
            if vmid not in excl:
                seen.add(vmid)
    return sorted(seen, key=int)


def guest_feature_columns(matrix: pd.DataFrame, vmid: str) -> list[str]:
    """Return the existing `guest_<vmid>_<field>` columns in `matrix`.

    The list is ordered to match GUEST_FEATURE_FIELDS where present, so
    downstream models see a stable column ordering across guests.
    """
    available = {f"guest_{vmid}_{f}" for f in GUEST_FEATURE_FIELDS}
    return [f"guest_{vmid}_{f}" for f in GUEST_FEATURE_FIELDS if
            f"guest_{vmid}_{f}" in matrix.columns and f"guest_{vmid}_{f}" in available]


def _slice_cell(matrix: pd.DataFrame, start, stop) -> pd.DataFrame:
    """Inclusive slice of a UTC-indexed matrix by [start, stop]."""
    start = pd.Timestamp(start, tz="UTC") if pd.Timestamp(start).tz is None else pd.Timestamp(start).tz_convert("UTC")
    stop = pd.Timestamp(stop, tz="UTC") if pd.Timestamp(stop).tz is None else pd.Timestamp(stop).tz_convert("UTC")
    return matrix.loc[start:stop]


def compute_idle_baseline(matrix: pd.DataFrame, cells: pd.DataFrame, target: str = TARGET_COL) -> float:
    """Median wall-plug power across all C00 idle cells.
    """
    idle = cells[cells["category"] == "idle"]
    if idle.empty:
        raise ValueError("no idle cells (category == 'idle') in cells.csv")
    per_cell_means = []
    for _, row in idle.iterrows():
        sub = _slice_cell(matrix, row["start"], row["stop"])[target]
        if not sub.empty:
            per_cell_means.append(sub.mean())
    if not per_cell_means:
        raise ValueError("idle cells did not overlap the feature matrix")
    return float(np.median(per_cell_means))


@dataclass(frozen=True)
class PerGuestDataset:
    """Container for the marginal-measurement training set.

    x : feature DataFrame, columns named by GUEST_FEATURE_FIELDS.
    y : Series of marginal power in watts, index aligned with x.
    meta : DataFrame of bookkeeping columns (cell_id, vmid, category,
        guest_type, timestamp), index aligned with x.
    idle_baseline : the watts value subtracted from the raw wall-plug
        reading to produce y.
    """
    x: pd.DataFrame
    y: pd.Series
    meta: pd.DataFrame
    idle_baseline: float

    def __len__(self) -> int:
        return len(self.x)


def build_per_guest_dataset(matrix: pd.DataFrame, cells: pd.DataFrame, idle_baseline: Optional[float] = None,
                            target: str = TARGET_COL, exclude_categories: Iterable[str] = ("net",),
                            exclude_vmids: Iterable[str] = ("100",), ) -> PerGuestDataset:
    """Assemble the marginal-measurement training set from cells + matrix.

    Every cell contributes a row per active guest, with the marginal
    target attributed by the single-guest assumption of the load matrix:

    * The active guest in an active cell receives the full marginal
      target (`wall_plug − idle_baseline`).
    * Any other guest in the same cell is treated as idle and receives
      a target of zero, because the load matrix runs exactly one
      workload at a time.
    * Idle cells (`category == "idle"`) split the residual marginal
      target evenly across all non-excluded guests. The residual is
      near zero by definition (the idle baseline is itself derived
      from these cells) so the split values are small.
    """
    if idle_baseline is None:
        idle_baseline = compute_idle_baseline(matrix, cells, target=target)

    excl_cat = set(exclude_categories)
    excl_vm = set(exclude_vmids)
    active_vmids = [v for v in discover_vmids(matrix) if v not in excl_vm]
    if not active_vmids:
        raise ValueError("matrix error")

    rows_x: list[pd.DataFrame] = []
    rows_y: list[pd.Series] = []
    rows_meta: list[pd.DataFrame] = []

    for _, cell in cells.iterrows():
        if cell["category"] in excl_cat:
            continue
        sub = _slice_cell(matrix, cell["start"], cell["stop"])
        if sub.empty or target not in sub.columns:
            continue

        active_vmid = _vmid_for_cell(cell["guest"])

        for vmid in active_vmids:
            gcols = guest_feature_columns(matrix, vmid)
            if not gcols:
                continue
            feats = sub[gcols].rename(columns={f"guest_{vmid}_{f}": f for f in GUEST_FEATURE_FIELDS})
            feats = feats.dropna(how="any")
            if feats.empty:
                continue

            if active_vmid is None:
                marginal = (sub.loc[feats.index, target] - idle_baseline) / len(active_vmids)
            elif vmid == active_vmid:
                marginal = sub.loc[feats.index, target] - idle_baseline
            else:
                marginal = pd.Series(0.0, index=feats.index)

            meta = pd.DataFrame({"cell_id": cell["cell_id"], "vmid": vmid, "category": cell["category"],
                                 "guest_type": GUEST_TYPE_BY_VMID.get(vmid, "unknown"),
                                 "active": bool(active_vmid is not None and vmid == active_vmid), }, index=feats.index)

            rows_x.append(feats)
            rows_y.append(marginal)
            rows_meta.append(meta)

    if not rows_x:
        raise ValueError("no cells produced training samples")
    x = pd.concat(rows_x, axis=0)
    y = pd.concat(rows_y, axis=0).rename("marginal_power_w")
    meta = pd.concat(rows_meta, axis=0)
    return PerGuestDataset(x=x, y=y, meta=meta, idle_baseline=idle_baseline)


@dataclass
class PerGuestModel:
    """Trained guest-agnostic Random Forest with metadata.

    The feature_names tuple records the column order established during training;
    inference uses it to re-align an incoming guest's feature matrix deterministically.
    idle_baseline is bundled with the model, so a single .joblib file suffices to reproduce
    per-guest and additivity predictions on a fresh dataset.
    """
    estimator: RandomForestRegressor
    feature_names: tuple[str, ...]
    idle_baseline: float

    def predict(self, x: pd.DataFrame) -> np.ndarray:
        return self.estimator.predict(x[list(self.feature_names)].values)

    def save(self, path) -> None:
        import joblib
        joblib.dump(self, path)

    @staticmethod
    def load(path) -> "PerGuestModel":
        import joblib
        return joblib.load(path)


def fit_per_guest(dataset: PerGuestDataset, params: Optional[dict] = None, random_state: int = 42) -> PerGuestModel:
    """Train the guest-agnostic RF on the marginal-measurement dataset."""
    p = dict(n_estimators=500, max_depth=None, max_features=1.0, min_samples_split=2, min_samples_leaf=1,
             bootstrap=True, oob_score=True, n_jobs=-1, random_state=random_state)
    p.update(params or {})
    feature_names = tuple(dataset.x.columns)
    rf = RandomForestRegressor(**p)
    rf.fit(dataset.x.values, dataset.y.values)
    return PerGuestModel(estimator=rf, feature_names=feature_names, idle_baseline=dataset.idle_baseline)


def predict_per_guest(model: PerGuestModel, matrix: pd.DataFrame, vmid: str) -> pd.Series:
    """Predict guest `vmid`'s marginal power at every row of `matrix`.

    Returns a Series indexed by the matrix's timestamps. Rows where the
    guest has missing features are returned as NaN.
    """
    gcols = guest_feature_columns(matrix, vmid)
    if not gcols:
        return pd.Series(np.nan, index=matrix.index, name=f"pred_guest_{vmid}")
    feats = matrix[gcols].rename(columns={f"guest_{vmid}_{f}": f for f in GUEST_FEATURE_FIELDS})
    feats_aligned = feats.reindex(columns=list(model.feature_names))
    mask = feats_aligned.notna().all(axis=1)
    out = pd.Series(np.nan, index=matrix.index, name=f"pred_guest_{vmid}", dtype=float)
    if mask.any():
        preds = model.estimator.predict(feats_aligned.loc[mask].values)
        out.loc[mask] = preds
    return out


def predict_host_total(model: PerGuestModel, matrix: pd.DataFrame, vmids: Optional[Iterable[str]] = None,
                       idle_baseline: Optional[float] = None, ) -> pd.DataFrame:
    """Sum per-guest predictions + idle baseline = predicted host total.

    model  : PerGuestModel
    matrix : feature matrix for one host (Server A or Server B).
    vmids  : guests to sum over.
    idle_baseline : watts to add to the sum. Default: the value bundled
             with the trained model. Override when applying a model
             trained on Server A to Server B, where the platform's
             idle envelope differs.
    """
    if vmids is None:
        vmids = discover_vmids(matrix)
    base = float(idle_baseline) if idle_baseline is not None else model.idle_baseline
    per = {f"pred_guest_{v}": predict_per_guest(model, matrix, v) for v in vmids}
    out = pd.DataFrame(per)
    out["pred_marginal_sum"] = out.sum(axis=1, skipna=True)
    out["pred_host_total"] = out["pred_marginal_sum"] + base
    return out


def solve_idle_baseline(model: PerGuestModel, matrix: pd.DataFrame, target: str = TARGET_COL,
                        vmids: Optional[Iterable[str]] = None, method: str = "median", ) -> float:
    """Estimate a host-specific idle baseline from per-guest predictions.

    On Server A, the idle baseline is measured directly from the C00 cells.
    On Server B (and any other host without a controlled load matrix), it must be inferred.
    The function returns either the median or the lower-decile of implied_idle over the full window.
    The median assumes the model is unbiased on average; the lower-decile is a more conservative choice,
    targeting the platform's power floor and offering some resilience against systematic under-prediction.
    """
    if vmids is None:
        vmids = discover_vmids(matrix)
    pred_sum = predict_host_total(model, matrix, vmids=vmids, idle_baseline=0.0)["pred_marginal_sum"]
    implied = matrix[target] - pred_sum
    implied = implied.dropna()
    if implied.empty:
        raise ValueError("no rows with both predictions and target available")
    if method == "median":
        return float(implied.median())
    if method == "lower_decile":
        return float(implied.quantile(0.1))
    raise ValueError(f"unknown method {method!r}; use 'median' or 'lower_decile'")


def additivity_diagnostics(model: PerGuestModel, matrix: pd.DataFrame, target: str = TARGET_COL,
                           vmids: Optional[Iterable[str]] = None, idle_baseline: Optional[float] = None, ) -> dict:
    """Quality metrics for the per-guest decomposition on one host.

    Returns RMSE, MAE, MAPE, mean bias of (predicted host total) vs.
    (measured wall-plug), plus the predictions DataFrame for plotting.
    """
    from .evaluation import regression_metrics
    pred = predict_host_total(model, matrix, vmids=vmids, idle_baseline=idle_baseline)
    aligned = matrix[[target]].join(pred[["pred_host_total"]], how="inner").dropna()
    metrics = regression_metrics(aligned[target].values, aligned["pred_host_total"].values)
    metrics["n_test"] = int(len(aligned))
    return {"metrics": metrics, "predictions": pred}


def cell_block_split(meta: pd.DataFrame, k: int = 5, shuffle: bool = True, random_state: int = 42):
    """k-fold cross-validation that partitions by cell.
    Within a single experimental cell, consecutive 10-second samples are
    temporally correlated (the same workload runs throughout), so a random
    per-sample split would leak training information into the validation set;
    a cell-level split avoids this.

    shuffle=True (the default) randomises cell order before partitioning, breaking
    any alignment with the natural ordering in cells.csv, which clusters cells
    by category within each pass.

    """
    if "cell_id" not in meta.columns:
        raise ValueError("meta must include a 'cell_id' column")
    cell_order = meta["cell_id"].drop_duplicates().tolist()
    n = len(cell_order)
    if n < k:
        raise ValueError(f"need at least {k} cells for {k}-fold split, got {n}")
    if shuffle:
        rng = np.random.default_rng(random_state)
        cell_order = list(cell_order)
        rng.shuffle(cell_order)
    bounds = np.linspace(0, n, k + 1, dtype=int)
    for i in range(k):
        va_cells = set(cell_order[bounds[i]:bounds[i + 1]])
        is_val = meta["cell_id"].isin(va_cells)
        yield meta.index[~is_val], meta.index[is_val]
