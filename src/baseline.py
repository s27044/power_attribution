from __future__ import annotations

from dataclasses import dataclass

import joblib
from sklearn.linear_model import LinearRegression


@dataclass
class BaselineModel:
    estimator: LinearRegression
    features: tuple[str, ...]

    def predict(self, X):
        return self.estimator.predict(X[list(self.features)].values)

    def save(self, path):
        joblib.dump(self, path)

    @staticmethod
    def load(path):
        return joblib.load(path)


def fit_baseline(df, target, features=("host_cpu_usage_active",)):
    feats = tuple(features)
    lr = LinearRegression()
    lr.fit(df[list(feats)].values, df[target].values)
    return BaselineModel(estimator=lr, features=feats)
