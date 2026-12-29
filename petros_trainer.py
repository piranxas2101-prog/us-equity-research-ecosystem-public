from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, roc_auc_score
from sklearn.model_selection import TimeSeriesSplit
from sklearn.preprocessing import StandardScaler

import market_intel_db
import petros_features
import agent_learning_control_plane


DEFAULT_MODEL_PATH = Path("models/petros_model_latest.json")
DEFAULT_REPORT_PATH = Path("output/petros_training_latest.md")
DEFAULT_DATASET_PATH = Path("output/petros_training_dataset_latest.csv")
# owner 2026-11-17: the legacy model mixes trader signals and price data, which Petros may not see; the fundamental-only
# model is trained beside it, registered as its own task and only recorded in shadow by Petros.
FEATURE_SETS = {
    "legacy": {"task_id": "fundamental_synthesis", "model": DEFAULT_MODEL_PATH, "report": DEFAULT_REPORT_PATH,
               "dataset": DEFAULT_DATASET_PATH},
    "fundamental_only": {"task_id": "fundamental_only_synthesis",
                         "model": Path("models/petros_model_fundamental_only.json"),
                         "report": Path("output/petros_training_fundamental_only_latest.md"),
                         "dataset": Path("output/petros_training_fundamental_only_dataset_latest.csv")},
}
POSITIVE_FEEDBACK = {"agree", "interested", "watch"}
NEGATIVE_FEEDBACK = {"disagree", "reject"}
# The check of the fundamental-only model (owner's yes 2026-12-29, RULES_REVIEW section 54).
MARKET_TIMEZONE = ZoneInfo("America/New_York")
MIN_TRAIN_ROWS = 1000  # matured rows before the first test date
MIN_DATE_ROWS = 200  # companies on a date before its AUC counts
MIN_TEST_DATES = 10
MAX_REFITS = 20  # the test dates are split in at most this many consecutive blocks, one fit each
CI_BLOCK_DATES = 10  # neighbouring dates share most of their 20 sessions
CI_DRAWS = 2000


def as_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def load_json_text(value: str) -> dict[str, Any]:
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def init_schema(conn: sqlite3.Connection) -> None:
    market_intel_db.init_db(conn)


def outcome_examples(
    conn: sqlite3.Connection,
    horizon_days: int,
    target_return_pct: float,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            pd.source_run_timestamp,
            pd.ticker,
            pd.payload_json AS petros_payload,
            po.horizon_days,
            po.return_pct,
            po.target_session_date
        FROM petros_decisions pd
        JOIN candidate_setups cs
          ON cs.source_run_timestamp = pd.source_run_timestamp
         AND cs.ticker = pd.ticker
        JOIN price_outcomes po
          ON po.setup_id = cs.id
        WHERE po.horizon_days = ?
          AND po.return_pct IS NOT NULL
        ORDER BY pd.source_run_timestamp, pd.id
        """,
        (horizon_days,),
    ).fetchall()

    examples: list[dict[str, Any]] = []
    for row in rows:
        payload = load_json_text(row["petros_payload"])
        if not payload:
            continue
        return_pct = market_intel_db.to_float(row["return_pct"])
        if return_pct is None:
            continue
        examples.append(
            {
                "ticker": row["ticker"],
                "source_run_timestamp": row["source_run_timestamp"],
                "label_source": "price_outcome",
                "label": 1 if return_pct >= target_return_pct else 0,
                "return_pct": return_pct,
                "horizon_days": row["horizon_days"],
                "target_session_date": row["target_session_date"],
                "payload": payload,
            }
        )
    return examples


def feedback_examples(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            pf.ticker,
            pf.created_at,
            pf.feedback_verdict,
            pf.notes,
            pf.source_run_timestamp,
            pd.payload_json AS petros_payload
        FROM petros_feedback pf
        JOIN petros_decisions pd
          ON pd.ticker = pf.ticker
         AND (
                pf.source_run_timestamp = ''
             OR pf.source_run_timestamp IS NULL
             OR pd.source_run_timestamp = pf.source_run_timestamp
         )
        WHERE pf.feedback_verdict IN ('agree', 'interested', 'watch', 'disagree', 'reject')
        GROUP BY pf.id
        ORDER BY pf.id
        """
    ).fetchall()

    examples: list[dict[str, Any]] = []
    for row in rows:
        verdict = str(row["feedback_verdict"] or "").lower()
        if verdict in POSITIVE_FEEDBACK:
            label = 1
        elif verdict in NEGATIVE_FEEDBACK:
            label = 0
        else:
            continue
        payload = load_json_text(row["petros_payload"])
        if not payload:
            continue
        examples.append(
            {
                "ticker": row["ticker"],
                "source_run_timestamp": row["source_run_timestamp"] or "",
                "label_source": "user_feedback",
                "label": label,
                "feedback_verdict": verdict,
                "notes": row["notes"] or "",
                "payload": payload,
            }
        )
    return examples


def build_training_examples(
    db_path: Path,
    horizon_days: int,
    target_return_pct: float,
    include_feedback: bool,
) -> list[dict[str, Any]]:
    with market_intel_db.connect(db_path) as conn:
        init_schema(conn)
        examples = outcome_examples(conn, horizon_days, target_return_pct)
        if include_feedback:
            examples.extend(feedback_examples(conn))
    examples.sort(key=lambda row: (str(row.get("source_run_timestamp") or ""), str(row.get("ticker") or "")))
    return examples


def matrix_from_examples(examples: list[dict[str, Any]],
                         feature_set: str = "legacy") -> tuple[list[list[float]], list[int], list[str]]:
    payloads = [example["payload"] for example in examples]
    feature_names = petros_features.feature_names_from_rows(payloads, feature_set)
    x_rows = [
        petros_features.vectorize(petros_features.build_features(example["payload"], feature_set), feature_names)
        for example in examples
    ]
    y_rows = [int(example["label"]) for example in examples]
    return x_rows, y_rows, feature_names


def safe_probability(intercept: float, coefficients: list[float], values: list[float]) -> float:
    z = intercept + sum(coef * value for coef, value in zip(coefficients, values))
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1.0 + exp_z)


def evaluate_model(x_rows: list[list[float]], y_rows: list[int]) -> dict[str, Any]:
    counts = Counter(y_rows)
    if len(counts) < 2 or min(counts.values()) < 2 or len(y_rows) < 12:
        return {"status": "too_few_rows_for_walk_forward_validation"}

    splits = min(5, max(2, len(y_rows) // 8))
    probabilities: list[float] = []
    observed: list[int] = []
    valid_folds = 0
    for train_indexes, test_indexes in TimeSeriesSplit(n_splits=splits).split(x_rows):
        train_y = [y_rows[index] for index in train_indexes]
        if len(set(train_y)) < 2:
            continue
        train_x = [x_rows[index] for index in train_indexes]
        test_x = [x_rows[index] for index in test_indexes]
        scaler = StandardScaler()
        train_scaled = scaler.fit_transform(train_x)
        test_scaled = scaler.transform(test_x)
        model = LogisticRegression(class_weight="balanced", max_iter=1000, random_state=42)
        model.fit(train_scaled, train_y)
        probabilities.extend(float(value) for value in model.predict_proba(test_scaled)[:, 1])
        observed.extend(y_rows[index] for index in test_indexes)
        valid_folds += 1
    if not probabilities:
        return {"status": "no_valid_walk_forward_fold"}
    predictions = [1 if prob >= 0.5 else 0 for prob in probabilities]
    metrics: dict[str, Any] = {
        "status": "walk_forward_validated",
        "validation_scheme": "expanding_time_ordered_splits",
        "valid_folds": valid_folds,
        "evaluated_rows": len(observed),
        "accuracy": round(float(accuracy_score(observed, predictions)), 4),
        "balanced_accuracy": round(float(balanced_accuracy_score(observed, predictions)), 4),
    }
    if len(set(observed)) == 2:
        metrics["roc_auc"] = round(float(roc_auc_score(observed, probabilities)), 4)
    return metrics


def market_day(example: dict[str, Any]) -> str:
    """New York date of the example's run."""
    moment = datetime.fromisoformat(str(example["source_run_timestamp"]))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(MARKET_TIMEZONE).date().isoformat()


def unique_rows(examples: list[dict[str, Any]]) -> list[int]:
    """One row per company and target session, the latest run's; a row without a target session is left out.
    ``examples`` are in time order."""
    latest: dict[tuple[str, str], int] = {}
    for index, example in enumerate(examples):
        if example.get("target_session_date"):
            latest[(str(example.get("ticker")), str(example["target_session_date"]))] = index
    return sorted(latest.values())


def matured_splits(examples: list[dict[str, Any]]) -> list[tuple[list[int], list[int]]]:
    """(train, test) index pairs: a label trains only if its target session was before the block's first test day."""
    rows = unique_rows(examples)
    by_target: dict[str, list[int]] = {}
    for index in rows:
        by_target.setdefault(str(examples[index]["target_session_date"]), []).append(index)
    # from each date's earliest run: a Friday, Saturday and Sunday run share one target session
    first_day: dict[str, str] = {}
    for example in examples:
        target = str(example.get("target_session_date") or "")
        if target:
            day = market_day(example)
            first_day[target] = min(first_day.get(target, day), day)
    targets = sorted(by_target)
    testable = [t for t in targets if len(by_target[t]) >= MIN_DATE_ROWS
                and sum(len(by_target[s]) for s in targets if s < first_day[t]) >= MIN_TRAIN_ROWS]
    if not testable:
        return []
    size = math.ceil(len(testable) / MAX_REFITS)
    out = []
    for start in range(0, len(testable), size):
        block = testable[start:start + size]
        limit = min(first_day[t] for t in block)
        out.append(([i for t in targets if t < limit for i in by_target[t]], [i for t in block for i in by_target[t]]))
    return out


def date_block_interval(values: list[float], block: int = CI_BLOCK_DATES, seed: int = 11) -> list[float]:
    """95% interval of the mean from blocks of consecutive dates."""
    rng, size = random.Random(seed), min(block, len(values))
    means = []
    for _ in range(CI_DRAWS):
        sample: list[float] = []
        while len(sample) < len(values):
            start = rng.randrange(len(values) - size + 1)
            sample += values[start:start + size]
        means.append(sum(sample[:len(values)]) / len(values))
    means.sort()
    return [round(means[int(0.025 * CI_DRAWS)], 4), round(means[int(0.975 * CI_DRAWS)], 4)]


def evaluate_matured(examples: list[dict[str, Any]], x_rows: list[list[float]], y_rows: list[int]) -> dict[str, Any]:
    """AUC inside each date, averaged over the dates, from models that saw only labels known on the test day."""
    metrics: dict[str, Any] = {
        "status": "too_few_matured_dates",
        "validation_scheme": "matured_labels_within_date",
        "rows_without_target_session": sum(1 for e in examples if not e.get("target_session_date")),
    }
    by_date: dict[str, float] = {}
    evaluated = refits = 0
    companies: set[str] = set()
    for train, test in matured_splits(examples):
        train_y = [y_rows[i] for i in train]
        if len(set(train_y)) < 2:
            continue
        scaler = StandardScaler()
        model = LogisticRegression(class_weight="balanced", max_iter=1000, random_state=42)
        model.fit(scaler.fit_transform([x_rows[i] for i in train]), train_y)
        scores = model.predict_proba(scaler.transform([x_rows[i] for i in test]))[:, 1]
        refits += 1
        groups: dict[str, list[tuple[int, float]]] = {}
        for index, score in zip(test, scores):
            groups.setdefault(str(examples[index]["target_session_date"]), []).append((y_rows[index], float(score)))
            companies.add(str(examples[index].get("ticker")))
        for target, pairs in groups.items():
            if len({y for y, _ in pairs}) == 2:
                by_date[target] = float(roc_auc_score([y for y, _ in pairs], [p for _, p in pairs]))
                evaluated += len(pairs)
    metrics["test_dates"] = len(by_date)
    if len(by_date) < MIN_TEST_DATES:
        return metrics
    values = [by_date[t] for t in sorted(by_date)]
    return {**metrics, "status": "walk_forward_validated", "refits": refits, "evaluated_rows": evaluated,
            "companies": len(companies), "roc_auc": round(sum(values) / len(values), 4),
            "roc_auc_ci95": date_block_interval(values),
            "dates_below_half": sum(1 for v in values if v < 0.5)}


def train_model(
    examples: list[dict[str, Any]],
    horizon_days: int,
    target_return_pct: float,
    min_rows: int,
    feature_set: str = "legacy",
) -> tuple[dict[str, Any] | None, str]:
    if len(examples) < min_rows:
        return None, f"insufficient_rows: need {min_rows}, have {len(examples)}"

    label_counts = Counter(int(example["label"]) for example in examples)
    if len(label_counts) < 2:
        return None, f"insufficient_classes: labels={dict(label_counts)}"

    x_rows, y_rows, feature_names = matrix_from_examples(examples, feature_set)
    scaler = StandardScaler()
    x_scaled = scaler.fit_transform(x_rows)
    model = LogisticRegression(class_weight="balanced", max_iter=1000, random_state=42)
    model.fit(x_scaled, y_rows)
    metrics = (evaluate_matured(examples, x_rows, y_rows) if feature_set == "fundamental_only"
               else evaluate_model(x_rows, y_rows))

    coefficients = [float(value) for value in model.coef_[0].tolist()]
    intercept = float(model.intercept_[0])
    mean = [float(value) for value in scaler.mean_.tolist()]
    scale = [float(value) if float(value) != 0.0 else 1.0 for value in scaler.scale_.tolist()]

    model_json = {
        "feature_set": feature_set,
        "model_type": "petros_logistic_regression_json_v1",
        "label_objective": (
            "market_outcome"
            if {str(example.get("label_source")) for example in examples} == {"price_outcome"}
            else "mixed_market_outcome_and_user_preference"
        ),
        "safe_format": "json_coefficients_only",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "training_rows": len(examples),
        "label_counts": {str(key): int(value) for key, value in sorted(label_counts.items())},
        "horizon_days": horizon_days,
        "target_return_pct": target_return_pct,
        "feature_names": feature_names,
        "scaler_mean": mean,
        "scaler_scale": scale,
        "coefficients": coefficients,
        "intercept": intercept,
        "metrics": metrics,
        "safety_notes": [
            "This file contains JSON numbers only; Petros does not load pickle/joblib models.",
            "Predictions are research signals, not trade instructions.",
            "No broker/order-execution API is called by this trainer.",
        ],
    }
    return model_json, "trained"


def render_report(
    examples: list[dict[str, Any]],
    model_json: dict[str, Any] | None,
    status: str,
    model_path: Path,
) -> str:
    counts = Counter(int(example["label"]) for example in examples)
    source_counts = Counter(str(example.get("label_source") or "unknown") for example in examples)
    lines = [
        "# Petros Training Report",
        "",
        f"- Status: {status}",
        f"- Training examples found: {len(examples)}",
        f"- Label counts: {dict(counts)}",
        f"- Label sources: {dict(source_counts)}",
        f"- Model path: {model_path}",
        "",
        "## Safety",
        "",
        "- The trainer reads only the local SQLite memory.",
        "- The model is saved as plain JSON coefficients, not pickle/joblib.",
        "- The model cannot place trades.",
        "- The default fundamental-only Petros review does not load this model; it is retained for explicit legacy research comparisons.",
    ]
    if model_json:
        lines.extend(
            [
                "",
                "## Model",
                "",
                f"- Type: {model_json['model_type']}",
                f"- Horizon: {model_json['horizon_days']} days",
                f"- Target return: {model_json['target_return_pct']}%",
                f"- Metrics: {model_json.get('metrics', {})}",
                "",
                "## Strongest Weights",
                "",
            ]
        )
        weights = sorted(
            zip(model_json["feature_names"], model_json["coefficients"]),
            key=lambda item: abs(float(item[1])),
            reverse=True,
        )
        for name, weight in weights[:12]:
            lines.append(f"- {name}: {round(float(weight), 4)}")
    return "\n".join(lines)


def write_dataset(path: Path, examples: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = ["ticker", "source_run_timestamp", "label", "label_source", "return_pct", "feedback_verdict"]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        for example in examples:
            writer.writerow(example)


def command_train(args: argparse.Namespace) -> None:
    db_path = Path(args.db)
    feature_set = getattr(args, "feature_set", "legacy") or "legacy"
    paths = FEATURE_SETS[feature_set]
    model_path = Path(args.model) if feature_set == "legacy" else paths["model"]
    report_path = Path(args.report) if feature_set == "legacy" else paths["report"]
    dataset_path = Path(args.dataset) if feature_set == "legacy" else paths["dataset"]

    examples = build_training_examples(
        db_path=db_path,
        horizon_days=args.horizon_days,
        target_return_pct=args.target_return_pct,
        include_feedback=args.include_feedback,
    )
    write_dataset(dataset_path, examples)
    model_json, status = train_model(
        examples=examples,
        horizon_days=args.horizon_days,
        target_return_pct=args.target_return_pct,
        min_rows=args.min_rows,
        feature_set=feature_set,
    )

    if model_json:
        model_path.parent.mkdir(parents=True, exist_ok=True)
        model_path.write_text(as_json(model_json), encoding="utf-8")
        dataset_hash = hashlib.sha256(
            json.dumps(examples, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        feature_hash = hashlib.sha256(
            json.dumps(model_json["feature_names"], separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        with market_intel_db.connect(db_path) as conn:
            agent_learning_control_plane.init_schema(conn)
            model_id = agent_learning_control_plane.register_model(
                conn, agent_id="petros", task_id=paths["task_id"],
                model_version=str(model_json["trained_at"]),
                model_type=str(model_json["model_type"]), model_path=model_path,
                dataset_sha256=dataset_hash, feature_schema_sha256=feature_hash,
                training_rows=int(model_json["training_rows"]),
                metrics=model_json.get("metrics") or {},
                gates={"minimum_rows": int(args.min_rows), "requires_shadow": True,
                       "manual_promotion_only": True, "execution_authority": False},
            )
        model_json["registry_model_id"] = model_id
        print(f"[PETROS_TRAINER] trained model: {model_path}")
        print(f"[PETROS_TRAINER] registered candidate: {model_id}")
    else:
        print(f"[PETROS_TRAINER] model not trained: {status}")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(examples, model_json, status, model_path), encoding="utf-8")
    print(f"[OUTPUT] report: {report_path}")
    print(f"[OUTPUT] dataset: {dataset_path}")


def command_status(args: argparse.Namespace) -> None:
    examples = build_training_examples(
        db_path=Path(args.db),
        horizon_days=args.horizon_days,
        target_return_pct=args.target_return_pct,
        include_feedback=args.include_feedback,
    )
    counts = Counter(int(example["label"]) for example in examples)
    source_counts = Counter(str(example.get("label_source") or "unknown") for example in examples)
    print(f"Training examples: {len(examples)}")
    print(f"Label counts: {dict(counts)}")
    print(f"Label sources: {dict(source_counts)}")
    model_path = Path(args.model)
    print(f"Model exists: {model_path.exists()} ({model_path})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Safe JSON trainer for Petros decision memory.")
    parser.add_argument("--db", default=str(market_intel_db.DEFAULT_DB_PATH))
    parser.add_argument("--model", default=str(DEFAULT_MODEL_PATH))
    parser.add_argument("--horizon-days", type=int, default=20)
    parser.add_argument("--target-return-pct", type=float, default=2.0)
    parser.add_argument(
        "--include-feedback",
        action="store_true",
        help="Opt in to mixing subjective user-preference labels with market outcomes (off by default).",
    )
    parser.add_argument("--no-feedback", action="store_true", help=argparse.SUPPRESS)
    subparsers = parser.add_subparsers(dest="command", required=True)

    train = subparsers.add_parser("train", help="Train Petros model when enough labels exist.")
    train.add_argument("--min-rows", type=int, default=20)
    train.add_argument("--feature-set", choices=tuple(FEATURE_SETS), default="legacy",
                       help="fundamental_only: no price, technical or trader inputs (owner 2026-11-17, shadow)")
    train.add_argument("--report", default=str(DEFAULT_REPORT_PATH))
    train.add_argument("--dataset", default=str(DEFAULT_DATASET_PATH))
    train.set_defaults(func=command_train)

    status = subparsers.add_parser("status", help="Show available training data.")
    status.set_defaults(func=command_status)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
