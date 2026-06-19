from __future__ import annotations

from typing import Iterator, Callable

import numpy as np
import pandas as pd
from sklearn.metrics import mean_squared_error, mean_absolute_error


def time_block_split(df: pd.DataFrame, k: int = 5) -> Iterator[tuple[pd.Index, pd.Index]]:
    n = len(df)
    if n < k:
        raise ValueError(f"need at least {k} samples for {k}-fold split")
    bounds = np.linspace(0, n, k + 1, dtype=int)
    for i in range(k):
        va = df.index[bounds[i]:bounds[i + 1]]
        yield df.index.difference(va), va


def mape(y_true, y_pred, eps: float = 1e-6) -> float:
    denom = np.maximum(np.abs(y_true), eps)
    return float(np.mean(np.abs((y_true - y_pred) / denom)))


def regression_metrics(y_true, y_pred) -> dict:
    rmse = float(np.sqrt(mean_squared_error(y_true, y_pred)))
    return dict(rmse=rmse, mae=float(mean_absolute_error(y_true, y_pred)),
                mape=mape(np.asarray(y_true), np.asarray(y_pred)), bias=float(np.mean(y_pred - y_true)))


def cross_validate(df: pd.DataFrame, target: str, features, fit_fn: Callable, k: int = 5) -> pd.DataFrame:
    rows = []
    for fold, (tr, va) in enumerate(time_block_split(df, k=k)):
        model = fit_fn(df.loc[tr], target, features)
        pred = model.predict(df.loc[va])
        m = regression_metrics(df.loc[va, target].values, pred)
        m.update(fold=fold, n_train=len(tr), n_val=len(va))
        rows.append(m)
    return pd.DataFrame(rows)


def cross_host_eval(model, df_test: pd.DataFrame, target: str) -> dict:
    pred = model.predict(df_test)
    m = regression_metrics(df_test[target].values, pred)
    m["n_test"] = len(df_test)
    return m
