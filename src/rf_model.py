from __future__ import annotations

from dataclasses import dataclass

import joblib
from sklearn.ensemble import RandomForestRegressor


@dataclass
class RFModel:
    estimator: RandomForestRegressor
    features: tuple[str, ...]
    target: str

    def predict(self, X):
        return self.estimator.predict(X[list(self.features)].values)

    def save(self, path):
        joblib.dump(self, path)

    @staticmethod
    def load(path):
        return joblib.load(path)


def fit_rf(df, target, features, params=None, random_state=42):
    p = dict(n_estimators=500, max_depth=None, max_features=1.0, min_samples_split=2, min_samples_leaf=1,
             bootstrap=True, oob_score=True, n_jobs=-1, random_state=random_state)
    p.update(params or {})
    feats = tuple(features)
    rf = RandomForestRegressor(**p)
    rf.fit(df[list(feats)].values, df[target].values)
    return RFModel(estimator=rf, features=feats, target=target)
