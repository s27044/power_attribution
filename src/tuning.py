from __future__ import annotations

import numpy as np
import optuna
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_squared_error

from .evaluation import time_block_split


def make_objective(df, target, features, k: int = 5):
    feats = list(features)

    def objective(trial):
        params = dict(n_estimators=trial.suggest_int("n_estimators", 100, 800, step=100),
                      max_depth=trial.suggest_int("max_depth", 4, 24),
                      max_features=trial.suggest_float("max_features", 0.2, 1.0),
                      min_samples_split=trial.suggest_int("min_samples_split", 2, 32),
                      min_samples_leaf=trial.suggest_int("min_samples_leaf", 1, 16), n_jobs=-1, random_state=42, )
        rmses = []
        for fold, (tr, va) in enumerate(time_block_split(df, k=k)):
            x_tr, y_tr = df.loc[tr, feats].values, df.loc[tr, target].values
            x_va, y_va = df.loc[va, feats].values, df.loc[va, target].values
            rf = RandomForestRegressor(**params)
            rf.fit(x_tr, y_tr)
            rmses.append(np.sqrt(mean_squared_error(y_va, rf.predict(x_va))))
            trial.report(rmses[-1], step=fold)
            if trial.should_prune():
                raise optuna.TrialPruned()
        return float(np.mean(rmses))

    return objective


def run_study(df, target, features, n_trials: int = 80, study_name: str = "rf_power", storage=None):
    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=42, multivariate=True),
                                pruner=optuna.pruners.HyperbandPruner(min_resource=1, max_resource=5,
                                                                      reduction_factor=3), study_name=study_name,
                                storage=storage, load_if_exists=True)
    study.optimize(make_objective(df, target, features), n_trials=n_trials, n_jobs=1)
    return study
