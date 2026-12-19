"""List models exposed by the configured category text gateway."""

from __future__ import annotations

import json
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK_ROOT))

from category_workflow_common import CALL_MODEL_CONFIG, PROJECT_ROOT, load_stage_data
from ai_gateway.config.loader import load_app_config
from ai_gateway.subtasks.walmart_call_prompt_model import fetch_gateway_models


def main() -> None:
    app_config = load_app_config(PROJECT_ROOT / "configs/gateways.yaml", PROJECT_ROOT / "configs/models.yaml")
    stage = load_stage_data(CALL_MODEL_CONFIG)
    gateway_name = stage.get("execution", {}).get("gateway", {}).get("name") or app_config.default_gateway
    models = fetch_gateway_models(app_config.gateways[gateway_name])
    output = TASK_ROOT / "scripts" / "output" / f"available_{gateway_name}_models.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(models, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"gateway={gateway_name} | available_model_count={len(models)} | saved_to={output}")
    for model in models:
        print(model)


if __name__ == "__main__":
    main()
