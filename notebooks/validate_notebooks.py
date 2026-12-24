"""Execute notebook code cells locally against the synthetic sample data.

This is a lightweight smoke test, not a replacement for running notebooks in
Jupyter/Colab: it skips shell magics and provides a `display` shim. It is useful
to catch Python errors in the shared setup and data-preparation paths.

Usage:
    python validate_notebooks.py 02_dataset_preparation.ipynb 03_baseline_models.ipynb
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run_notebook(name: str, output_dir: Path) -> bool:
    os.environ["MARKETPULSE_OUTPUT"] = str(output_dir)
    # Force the offline sample-data path (connection is refused quickly).
    os.environ.setdefault("MARKETPULSE_API_URL", "http://127.0.0.1:59999/api")
    os.environ.setdefault("MARKETPULSE_API_KEY", "")
    os.environ.setdefault("MARKETPULSE_TOKEN", "")

    notebook = json.loads((HERE / name).read_text(encoding="utf-8"))
    namespace: dict = {"__name__": "__main__", "display": lambda *args, **kwargs: print(*args)}
    for index, cell in enumerate(notebook["cells"]):
        if cell["cell_type"] != "code":
            continue
        source = "".join(cell["source"])
        if source.strip().startswith(("!", "%")):
            continue
        try:
            exec(compile(source, f"{name}:cell{index}", "exec"), namespace)
        except Exception:
            print(f"\nFAILED in {name}, code cell {index}")
            traceback.print_exc()
            return False
    print(f"\nOK: {name}")
    return True


def main(argv: list[str]) -> int:
    names = argv or [
        "02_dataset_preparation.ipynb",
        "03_baseline_models.ipynb",
        "07_ensemble_comparison.ipynb",
        "08_historical_backtesting.ipynb",
    ]
    output_dir = Path(tempfile.mkdtemp(prefix="marketpulse-notebook-output-"))
    failures = 0
    original_cwd = os.getcwd()
    os.chdir(HERE)
    try:
        for name in names:
            if not run_notebook(name, output_dir):
                failures += 1
    finally:
        os.chdir(original_cwd)
    print(f"\n{len(names) - failures}/{len(names)} notebooks executed cleanly")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
