"""Pure-Python evaluation metrics for 3-class direction predictions.

Kept dependency-free (no scikit-learn) so the API and notebooks can compute
identical metrics anywhere. Multi-class Brier score and expected calibration
error are computed from stored probabilities - never from self-reported model
confidence.
"""

from __future__ import annotations

CLASSES = ("bullish", "bearish", "neutral")


def _argmax(probs: dict[str, float]) -> str:
    return max(CLASSES, key=lambda c: probs.get(c, 0.0))


def confusion_matrix(y_true: list[str], y_pred: list[str]) -> dict[str, dict[str, int]]:
    matrix = {actual: {pred: 0 for pred in CLASSES} for actual in CLASSES}
    for actual, pred in zip(y_true, y_pred):
        if actual in matrix and pred in matrix[actual]:
            matrix[actual][pred] += 1
    return matrix


def accuracy(y_true: list[str], y_pred: list[str]) -> float | None:
    if not y_true:
        return None
    return sum(1 for a, p in zip(y_true, y_pred) if a == p) / len(y_true)


def balanced_accuracy(y_true: list[str], y_pred: list[str]) -> float | None:
    matrix = confusion_matrix(y_true, y_pred)
    recalls = []
    for cls in CLASSES:
        total = sum(matrix[cls].values())
        if total:
            recalls.append(matrix[cls][cls] / total)
    return sum(recalls) / len(recalls) if recalls else None


def per_class_precision_recall(y_true: list[str], y_pred: list[str], cls: str) -> tuple[float | None, float | None]:
    tp = sum(1 for a, p in zip(y_true, y_pred) if a == cls and p == cls)
    fp = sum(1 for a, p in zip(y_true, y_pred) if a != cls and p == cls)
    fn = sum(1 for a, p in zip(y_true, y_pred) if a == cls and p != cls)
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    return precision, recall


def macro_f1(y_true: list[str], y_pred: list[str]) -> float | None:
    f1s = []
    for cls in CLASSES:
        precision, recall = per_class_precision_recall(y_true, y_pred, cls)
        if precision is None or recall is None or (precision + recall) == 0:
            continue
        f1s.append(2 * precision * recall / (precision + recall))
    return sum(f1s) / len(f1s) if f1s else None


def binary_prf(y_true: list[str], y_pred: list[str], positive: str = "bullish") -> tuple[float | None, float | None, float | None]:
    """One-vs-rest precision/recall/F1 for the positive class."""
    precision, recall = per_class_precision_recall(y_true, y_pred, positive)
    f1 = None
    if precision is not None and recall is not None and (precision + recall) > 0:
        f1 = 2 * precision * recall / (precision + recall)
    return precision, recall, f1


def brier_score(y_true: list[str], prob_rows: list[dict[str, float]]) -> float | None:
    """Multiclass Brier: mean squared error across all class probabilities."""
    if not y_true:
        return None
    total = 0.0
    for actual, probs in zip(y_true, prob_rows):
        for cls in CLASSES:
            target = 1.0 if actual == cls else 0.0
            total += (probs.get(cls, 0.0) - target) ** 2
    return total / (len(y_true) * len(CLASSES))


def expected_calibration_error(
    y_true: list[str], prob_rows: list[dict[str, float]], n_bins: int = 10
) -> tuple[float | None, list[dict]]:
    """ECE over the predicted (max-probability) class, one-vs-rest style bins."""
    if not y_true:
        return None, []
    bins: list[list[tuple[float, float]]] = [[] for _ in range(n_bins)]
    for actual, probs in zip(y_true, prob_rows):
        conf = max(probs.values())
        pred = _argmax(probs)
        correct = 1.0 if pred == actual else 0.0
        idx = min(int(conf * n_bins), n_bins - 1)
        bins[idx].append((conf, correct))
    total = len(y_true)
    ece = 0.0
    summary = []
    for idx, entries in enumerate(bins):
        if not entries:
            continue
        avg_conf = sum(c for c, _ in entries) / len(entries)
        avg_acc = sum(a for _, a in entries) / len(entries)
        weight = len(entries) / total
        ece += weight * abs(avg_acc - avg_conf)
        summary.append(
            {
                "bin": f"{idx / n_bins:.1f}-{(idx + 1) / n_bins:.1f}",
                "count": len(entries),
                "avg_confidence": round(avg_conf, 4),
                "accuracy": round(avg_acc, 4),
            }
        )
    return round(ece, 6), summary


def roc_auc_binary(y_true: list[str], scores: list[float], positive: str = "bullish") -> float | None:
    """Rank-based AUC for one-vs-rest; ties handled by average rank."""
    labelled = [
        (1 if actual == positive else 0, score)
        for actual, score in zip(y_true, scores)
    ]
    positives = sum(label for label, _ in labelled)
    negatives = len(labelled) - positives
    if positives == 0 or negatives == 0:
        return None
    ordered = sorted(labelled, key=lambda item: item[1])
    ranks: list[float] = [0.0] * len(ordered)
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        avg_rank = (i + j + 2) / 2  # 1-based ranks
        for k in range(i, j + 1):
            ranks[k] = avg_rank
        i = j + 1
    rank_sum = sum(rank for (label, _), rank in zip(ordered, ranks) if label == 1)
    return (rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


def pr_auc_binary(y_true: list[str], scores: list[float], positive: str = "bullish") -> float | None:
    """Average precision (step-wise) for one-vs-rest."""
    labelled = sorted(
        [(1 if actual == positive else 0, score) for actual, score in zip(y_true, scores)],
        key=lambda item: item[1],
        reverse=True,
    )
    positives = sum(label for label, _ in labelled)
    if positives == 0:
        return None
    tp = fp = 0
    prev_recall = 0.0
    ap = 0.0
    for label, _ in labelled:
        if label:
            tp += 1
        else:
            fp += 1
        recall = tp / positives
        precision = tp / (tp + fp)
        ap += (recall - prev_recall) * precision
        prev_recall = recall
    return ap


def mae(values: list[float], estimates: list[float]) -> float | None:
    if not values:
        return None
    return sum(abs(v - e) for v, e in zip(values, estimates)) / len(values)
