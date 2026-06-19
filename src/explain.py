from __future__ import annotations

import os

import matplotlib.pyplot as plt
import pandas as pd
import shap

from .rf_model import RFModel

plt.style.use("bmh")


def explain(model: RFModel, x: pd.DataFrame, n_background: int = 200) -> shap.Explanation:
    xf = x[list(model.features)]
    background = xf.sample(min(n_background, len(xf)), random_state=42)
    explainer = shap.TreeExplainer(model.estimator, data=background, feature_perturbation="interventional")
    sv = explainer(xf, check_additivity=False)
    sv.feature_names = list(model.features)
    return sv


def _save_white(out_path: str | os.PathLike[str]) -> None:
    fig = plt.gcf()
    fig.set_facecolor("white")
    for ax in fig.axes:
        ax.set_facecolor("white")
        ax.tick_params(colors="black")
        ax.xaxis.label.set_color("black")
        ax.yaxis.label.set_color("black")
        ax.title.set_color("black")
        for t in ax.get_xticklabels() + ax.get_yticklabels():
            t.set_color("black")
    plt.tight_layout()
    plt.savefig(out_path, dpi=180, facecolor="white", bbox_inches="tight")
    plt.close()


def plot_global_importance(sv: shap.Explanation, out_path: str | os.PathLike[str], top_n: int = 20) -> None:
    plt.figure(figsize=(11, max(4, top_n * 0.35)), facecolor="white")
    shap.plots.bar(sv, max_display=top_n, show=False)
    _save_white(out_path)


def plot_beeswarm(sv: shap.Explanation, out_path: str | os.PathLike[str], top_n: int = 15) -> None:
    plt.figure(figsize=(11, max(4, top_n * 0.4)), facecolor="white")
    shap.plots.beeswarm(sv, max_display=top_n, show=False)
    _save_white(out_path)
