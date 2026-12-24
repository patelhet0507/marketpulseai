"""Experiment tracking with an MLflow-compatible shape.

Every experiment is stored in ``experiment_runs`` with MLflow-like
params/metrics/artifacts. When MLflow is installed, a run can additionally be
exported to an MLflow tracking server; when it is not, the export reports the
missing dependency instead of pretending to succeed.
"""

from __future__ import annotations

from typing import Any

from app.models.ai import ExperimentRun


def flatten_numeric(prefix: str, value: Any, out: dict[str, float]) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            flatten_numeric(f"{prefix}.{key}" if prefix else str(key), nested, out)
    elif isinstance(value, bool):
        out[prefix] = float(value)
    elif isinstance(value, (int, float)):
        out[prefix[:250]] = float(value)


def export_experiment_to_mlflow(
    experiment: ExperimentRun, tracking_uri: str | None = None
) -> dict[str, Any]:
    """Export one stored run to MLflow. Returns an honest status dict."""
    try:
        import mlflow  # type: ignore
    except ImportError:
        return {
            "exported": False,
            "reason": "mlflow is not installed (pip install mlflow, see requirements-ml.txt)",
        }

    metrics: dict[str, float] = {}
    flatten_numeric("", experiment.metrics or {}, metrics)
    params = {
        key: str(value)[:250]
        for key, value in (experiment.params or {}).items()
        if isinstance(value, (str, int, float, bool))
    }

    mlflow.set_tracking_uri(tracking_uri or "file:./mlruns")
    mlflow.set_experiment("marketpulse-ai")
    with mlflow.start_run(run_name=f"{experiment.name}-{experiment.id[:8]}"):
        if params:
            mlflow.log_params(params)
        if metrics:
            mlflow.log_metrics(metrics)
        mlflow.log_dict(
            {
                "artifacts": experiment.artifacts or {},
                "status": experiment.status,
                "notebook": experiment.notebook,
                "marketpulse_run_id": experiment.id,
            },
            "marketpulse_run.json",
        )
        run_id = mlflow.active_run().info.run_id if mlflow.active_run() else None
    return {"exported": True, "mlflow_run_id": run_id, "metrics_logged": len(metrics)}
