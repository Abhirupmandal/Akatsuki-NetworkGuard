import os
import sys
import numpy as np
import pandas as pd

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from clean import clean_and_engineer
from model import train_classifier, run_anomaly_detection, get_feature_importances
from scoring import compute_risk_score, recommend_action


def _make_sample_df(n_rows: int = 80) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    half = n_rows // 2
    labels = ["BENIGN"] * half + ["DDoS"] * (n_rows - half)
    return pd.DataFrame({
        "Flow Duration": np.concatenate([rng.uniform(100, 5000, half), rng.uniform(1e6, 5e6, n_rows - half)]),
        "Total Fwd Packets": np.concatenate([rng.integers(1, 10, half), rng.integers(50, 200, n_rows - half)]),
        "Total Backward Packets": rng.integers(0, 20, n_rows),
        "Flow Bytes/s": np.concatenate([rng.uniform(100, 2000, half), rng.uniform(1e5, 5e5, n_rows - half)]),
        "Flow Packets/s": rng.uniform(1, 500, n_rows),
        "SYN Flag Count": np.concatenate([np.zeros(half), np.ones(n_rows - half)]),
        "Total Length of Fwd Packets": rng.uniform(40, 1500, n_rows),
        "Total Length of Bwd Packets": rng.uniform(0, 1500, n_rows),
        " Label ": labels,
    })


def test_clean_and_engineer_strips_and_drops_inf():
    df = _make_sample_df(20)
    df.loc[0, "Flow Bytes/s"] = np.inf
    cleaned = clean_and_engineer(df)
    assert "Label" in cleaned.columns
    assert "Fwd_Payload_Ratio" in cleaned.columns
    assert len(cleaned) == 19


def test_train_classifier_and_scaled_dbscan():
    df = clean_and_engineer(_make_sample_df(80))
    features = [
        "Flow Duration",
        "Total Fwd Packets",
        "Total Backward Packets",
        "Flow Bytes/s",
        "Flow Packets/s",
        "SYN Flag Count",
    ]
    X = df[features]
    y = df["Label"]

    clf, train_time, X_test, y_test, y_pred, confidence = train_classifier(X, y)
    assert train_time >= 0
    assert len(y_pred) == len(X_test)
    assert len(confidence) == len(X_test)

    importances = get_feature_importances(clf, features)
    assert len(importances) == len(features)

    anomalies = run_anomaly_detection(df, features)
    assert len(anomalies) == len(df)
    assert set(np.unique(anomalies)).issubset({0, 1})


def test_scoring_bounds_and_benign_attenuation():
    df_scores = pd.DataFrame({
        "Source IP": ["10.0.0.1", "10.0.0.2"],
        "predicted_label": ["BENIGN", "DDoS"],
        "confidence": [0.95, 0.99],
        "is_anomaly": [0, 1],
    })
    scored = compute_risk_score(df_scores)
    assert (scored["risk_score"] >= 0).all()
    assert (scored["risk_score"] <= 100).all()
    assert scored.loc[0, "risk_score"] < scored.loc[1, "risk_score"]

    action = recommend_action(95, "DDoS", "10.0.0.2")
    assert "REVOKE ACCESS TOKEN" in action
