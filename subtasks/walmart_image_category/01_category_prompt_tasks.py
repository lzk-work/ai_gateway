"""Generate one category-routed image-plan task per Walmart product."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = TASK_ROOT.parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(TASK_ROOT))

from category_routing import load_router
from category_stages import (
    REQUIRED_ROLES,
    build_prompt_tasks,
    load_category_stage_config,
    validate_source,
)
from category_workflow_common import (
    GET_PROMPT_CONFIG,
    PROMPT_PROFILES_CONFIG,
    apply_batch_to_prompt_config,
    batch_paths,
    load_stage_data,
    print_batch_info,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="01 按类目生成提示词任务")
    parser.add_argument("--stage-config", default=str(GET_PROMPT_CONFIG), help="第 01 阶段配置 JSON")
    parser.add_argument("--routing-config", default=str(PROMPT_PROFILES_CONFIG), help="类目提示词套件配置 JSON")
    parser.add_argument("--snapshot", default=None, help="当前批次路由快照路径")
    parser.add_argument("--dry-run", action="store_true", help="只做完整预检和路由统计")
    args = parser.parse_args()

    config = apply_batch_to_prompt_config(
        load_category_stage_config(args.stage_config, config_data=load_stage_data(args.stage_config))
    )
    router = load_router(args.routing_config, required_roles=REQUIRED_ROLES)
    rows = validate_source(config, router)
    counts, unmatched = router.counts(row for _, row in rows)

    print("\n=== 01 按类目生成提示词任务 ===")
    print_batch_info()
    print(f"有效 SKU: {len(rows)}")
    print(f"类目字段: {router.category_column}")
    for suite_name, count in counts.items():
        print(f"命中 {suite_name}: {count}")
    print(f"未匹配: {unmatched}")
    if args.dry_run:
        print("试运行: 校验通过，不写任务和批次快照")
        return

    snapshot = args.snapshot or str(batch_paths()["prompt_profile_snapshot"])
    records = build_prompt_tasks(config, router, snapshot_path=snapshot)
    print(f"路由快照: {snapshot}")
    print(f"已生成任务: {len(records)}")


if __name__ == "__main__":
    main()
