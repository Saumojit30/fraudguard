"""Candidate models: rules, logistic regression, LightGBM, SMOTE ablation.

Every fitted statistic (imputer, scaler, encoder, rules thresholds,
resampling) is fit on Train only, inside pipeline objects saved
whole. Tune is used only for scoring/selection. See design.md.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import lightgbm as lgb
import numpy as np
import pandas as pd
from imblearn.over_sampling import SMOTE
from imblearn.pipeline import Pipeline as ImbPipeline
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from fraudguard.features.definitions import (
    CATEGORICAL_FEATURES,
    FEATURE_COLUMNS,
    NUMERIC_FEATURES,
)
from fraudguard.models.metrics import ranking_metrics

RANDOM_STATE = 42


def xy(df: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray]:
    return df[FEATURE_COLUMNS], df["is_fraud"].to_numpy()


# ---------------------------------------------------------------- rules
@dataclass
class RulesBaseline:
    """Transparent rule score; thresholds from Train quantiles."""

    amount_ratio_threshold: float = 5.0
    log_amount_threshold: float = 6.0
    weights: dict[str, float] = field(
        default_factory=lambda: {
            "amount_ratio": 2.0,
            "velocity_1h": 2.0,
            "night_online_novel": 1.0,
            "geo_velocity": 2.0,
            "large_amount": 1.0,
        }
    )

    def fit(self, train: pd.DataFrame) -> RulesBaseline:
        self.amount_ratio_threshold = float(
            train["amount_ratio_to_prior_median"].quantile(0.99)
        )
        self.log_amount_threshold = float(train["log_amount"].quantile(0.99))
        return self

    def score(self, df: pd.DataFrame) -> np.ndarray:
        w = self.weights
        return (
            w["amount_ratio"] * (df["amount_ratio_to_prior_median"] > self.amount_ratio_threshold)
            + w["velocity_1h"] * (df["velocity_count_1h"] >= 3)
            + w["night_online_novel"]
            * ((df["is_night"] == 1) & (df["channel"] == "online") & (df["merchant_novelty"] == 1))
            + w["geo_velocity"] * (df["geo_velocity_kmh"] > 500)
            + w["large_amount"] * (df["log_amount"] > self.log_amount_threshold)
        ).to_numpy(dtype=float)


# ------------------------------------------------------- logistic regression
def make_preprocessor() -> ColumnTransformer:
    return ColumnTransformer(
        [
            (
                "numeric",
                Pipeline(
                    [("impute", SimpleImputer(strategy="median")), ("scale", StandardScaler())]
                ),
                NUMERIC_FEATURES,
            ),
            (
                "categorical",
                OneHotEncoder(handle_unknown="ignore"),
                CATEGORICAL_FEATURES,
            ),
        ]
    )


def make_logistic(class_weight: str | None = None) -> Pipeline:
    return Pipeline(
        [
            ("prep", make_preprocessor()),
            (
                "model",
                LogisticRegression(
                    C=1.0, max_iter=1000, class_weight=class_weight,
                    random_state=RANDOM_STATE,
                ),
            ),
        ]
    )


def logistic_coefficients(pipeline: Pipeline) -> dict[str, float]:
    names = pipeline.named_steps["prep"].get_feature_names_out()
    coefs = pipeline.named_steps["model"].coef_[0]
    return {str(n): float(c) for n, c in zip(names, coefs, strict=True)}


# ---------------------------------------------------------------- LightGBM
def _lgb_frame(df: pd.DataFrame) -> pd.DataFrame:
    # Features only: prediction must not require the label column
    # (serving/cold-start frames have no is_fraud).
    X = df[FEATURE_COLUMNS].copy()
    for col in CATEGORICAL_FEATURES:
        X[col] = X[col].astype("category")
    return X


@dataclass
class LightGBMCandidate:
    booster: lgb.Booster
    params: dict[str, object]
    best_iteration: int

    def predict_score(self, df: pd.DataFrame) -> np.ndarray:
        return self.booster.predict(_lgb_frame(df), num_iteration=self.best_iteration)


def train_lightgbm(
    train: pd.DataFrame, tune: pd.DataFrame, params: dict[str, object]
) -> tuple[LightGBMCandidate, dict[str, float], float]:
    started = time.perf_counter()
    _, y_train = xy(train)
    _, y_tune = xy(tune)
    dtrain = lgb.Dataset(_lgb_frame(train), label=y_train)
    dtune = lgb.Dataset(_lgb_frame(tune), label=y_tune, reference=dtrain)
    full_params = {
        "objective": "binary",
        "metric": "average_precision",
        "seed": RANDOM_STATE,
        "verbosity": -1,
        **params,
    }
    booster = lgb.train(
        full_params,
        dtrain,
        num_boost_round=600,
        valid_sets=[dtune],
        callbacks=[lgb.early_stopping(50, verbose=False)],
    )
    candidate = LightGBMCandidate(
        booster=booster, params=dict(params), best_iteration=int(booster.best_iteration)
    )
    metrics = ranking_metrics(y_tune, candidate.predict_score(tune))
    return candidate, metrics, time.perf_counter() - started


def sample_search_space(
    n_trials: int, train: pd.DataFrame, seed: int = RANDOM_STATE
) -> list[dict[str, object]]:
    rng = np.random.default_rng(seed)
    _, y = xy(train)
    neg, pos = int((y == 0).sum()), int((y == 1).sum())
    spw_choices = [1.0, float(np.sqrt(neg / pos)), float(neg / pos)]
    trials = []
    for _ in range(n_trials):
        trials.append(
            {
                "num_leaves": int(rng.integers(15, 128)),
                "learning_rate": float(rng.uniform(0.04, 0.15)),
                "min_data_in_leaf": int(rng.integers(20, 201)),
                "feature_fraction": float(rng.uniform(0.7, 1.0)),
                "bagging_fraction": float(rng.uniform(0.7, 1.0)),
                "bagging_freq": 1,
                "lambda_l2": float(10 ** rng.uniform(-3, 1)),
                "scale_pos_weight": float(spw_choices[rng.integers(0, 3)]),
            }
        )
    return trials


# ------------------------------------------------------------------- SMOTE
def make_smote_pipeline(lgb_params: dict[str, object]) -> ImbPipeline:
    """Preprocess -> SMOTE (Train only, inside pipeline) -> LightGBM.

    Uses the winning LightGBM hyperparameters with scale_pos_weight
    forced to 1, isolating the resampling effect (design.md).
    """
    params = {k: v for k, v in lgb_params.items() if k != "scale_pos_weight"}
    return ImbPipeline(
        [
            ("prep", make_preprocessor()),
            (
                "smote",
                SMOTE(sampling_strategy=0.1, k_neighbors=5, random_state=RANDOM_STATE),
            ),
            (
                "model",
                lgb.LGBMClassifier(
                    n_estimators=300,
                    random_state=RANDOM_STATE,
                    verbosity=-1,
                    **params,
                ),
            ),
        ]
    )
