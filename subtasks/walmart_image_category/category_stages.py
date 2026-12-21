"""Category-specific adapters around the stable Walmart image workflow."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

TASK_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = TASK_ROOT.parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from ai_gateway.models import ImageInput
from ai_gateway.subtasks.template_renderer import list_placeholders, render_template
from ai_gateway.subtasks.walmart_get_pic_prompt import (
    WalmartPromptConfig,
    _is_empty_row,
    collect_reference_images,
    precheck_task,
    read_excel_headers,
    read_excel_rows,
    required_columns,
)
from ai_gateway.validators.result_validator import extract_json
from ai_gateway.subtasks.walmart_call_prompt_model import inspect_result_text

from category_routing import CategoryRouter, freeze_or_validate


IMAGE_PLAN_ROLE = "image_plan"
MAIN_IMAGE_ROLE = "main_image"
REQUIRED_ROLES = (IMAGE_PLAN_ROLE, MAIN_IMAGE_ROLE)


def load_category_stage_config(
    path: str | Path,
    *,
    config_data: dict[str, Any] | None = None,
) -> WalmartPromptConfig:
    """Load stage-01 settings without requiring the legacy single template path."""
    data = config_data if config_data is not None else json.loads(Path(path).read_text(encoding="utf-8-sig"))
    columns = data.get("columns", {})
    input_config = data.get("input", {})
    output_config = data.get("output", {})
    return WalmartPromptConfig(
        name=str(data.get("name") or "walmart_image_category"),
        input_excel=str(input_config.get("excel_path") or ""),
        sheet_name=input_config.get("sheet_name"),
        prompt_template_path="",
        output_path=str(output_config.get("prompt_tasks_path") or ""),
        batch_id=data.get("batch_id"),
        task_id_column=str(columns.get("task_id") or "SKU"),
        title_column=str(columns.get("title") or "标题"),
        bullet_column=str(columns.get("bullets") or "五点"),
        image_columns=list(columns.get("images") or ["主图"]),
        sub_reference_columns=list(columns.get("sub_reference_images") or []),
        sub_image_count=int(data.get("sub_image_count") or 0),
        context_policy=dict(data.get("context_policy") or {}),
        limits=dict(data.get("limits") or {}),
        placeholder_mapping=dict(data.get("placeholder_mapping") or {}),
        include_row_metadata=bool(data.get("include_row_metadata", True)),
    )


def validate_source(config: WalmartPromptConfig, router: CategoryRouter) -> list[tuple[int, dict[str, Any]]]:
    headers = set(read_excel_headers(config.input_excel, config.sheet_name))
    required = [*required_columns(config), router.primary_category_column, router.category_column]
    missing = [name for name in dict.fromkeys(required) if name not in headers]
    if missing:
        raise RuntimeError("Excel 缺少必需列: " + ", ".join(missing))
    rows = [
        (row_number, row)
        for row_number, row in read_excel_rows(config.input_excel, config.sheet_name)
        if not _is_empty_row(row)
    ]
    _validate_unique_skus(rows, config.task_id_column)
    unmatched = router.unmatched(row for _, row in rows)
    if unmatched and router.unmatched_policy == "error":
        raise RuntimeError("存在未匹配类目，未生成任务: " + ", ".join(unmatched))
    _validate_placeholders(headers, config.placeholder_mapping, router, {router.resolve_row(row).name for _, row in rows})
    return rows


def build_prompt_tasks(
    config: WalmartPromptConfig,
    router: CategoryRouter,
    *,
    snapshot_path: str | Path,
) -> list[dict[str, Any]]:
    """Create exactly one text-model task per product using its category suite."""
    rows = validate_source(config, router)
    freeze_or_validate(router, snapshot_path)
    batch_id = config.batch_id or datetime.now().strftime("walmart_image_category_%Y%m%d_%H%M%S")
    records: list[dict[str, Any]] = []
    for row_number, row in rows:
        suite = router.resolve_row(row)
        asset = suite.prompts[IMAGE_PLAN_ROLE]
        rendered, missing = render_template(asset.text, row, placeholder_mapping=config.placeholder_mapping)
        images = collect_reference_images(
            row, config.image_columns, config.sub_reference_columns, config.sub_image_count
        )
        status, warnings, errors = precheck_task(rendered, images, config.limits)
        sku = str(row.get(config.task_id_column) or f"row-{row_number}").strip()
        task_id = f"{batch_id}:{sku}"
        metadata = {
            "subtask": "walmart_image_category",
            "sku": sku,
            "source_row_number": row_number,
            "source_category": str(row.get(router.category_column) or "").strip(),
            "source_primary_category": str(row.get(router.primary_category_column) or "").strip(),
            "prompt_suite": suite.name,
            "prompt_version": suite.version,
            "prompt_role": IMAGE_PLAN_ROLE,
            "prompt_template_path": asset.path.as_posix(),
            "prompt_template_sha256": asset.sha256,
            "expected_image_plan_count": suite.expected_image_plan_count,
            "desired_count": suite.desired_count,
        }
        source_payload: dict[str, Any] = {
            **metadata,
            "title": row.get(config.title_column),
            "bullets": row.get(config.bullet_column),
            "placeholder_names": list_placeholders(asset.text),
        }
        if config.include_row_metadata:
            source_payload["row"] = row
        records.append(
            {
                "task_id": task_id,
                "batch_id": batch_id,
                "sku": sku,
                "row_number": row_number,
                "source_category": metadata["source_category"],
                "prompt_suite": suite.name,
                "prompt_version": suite.version,
                "prompt_template_path": metadata["prompt_template_path"],
                "prompt_template_sha256": asset.sha256,
                "prompt_text": rendered,
                "image_urls": images,
                "missing_placeholders": missing,
                "precheck_status": status,
                "precheck_warnings": warnings,
                "precheck_errors": errors,
                "source_payload": source_payload,
                "next_task_payload": {
                    "task_id": task_id,
                    "batch_id": batch_id,
                    "prompt": rendered,
                    "images": [asdict(ImageInput(type="url", value=url)) for url in images],
                    "metadata": metadata,
                    "context_policy": config.context_policy,
                    "limits": config.limits,
                    "precheck_status": status,
                    "precheck_warnings": warnings,
                    "precheck_errors": errors,
                },
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
    _write_jsonl(records, config.output_path)
    return records


def main_prompt_by_sku(
    rows: list[tuple[int, dict[str, Any]]],
    router: CategoryRouter,
    sku_column: str,
) -> dict[str, dict[str, str]]:
    """Return per-SKU fixed main prompts for the category main-image adapter."""
    result: dict[str, dict[str, str]] = {}
    for row_number, row in rows:
        if _is_empty_row(row):
            continue
        sku = str(row.get(sku_column) or f"row-{row_number}").strip()
        suite = router.resolve_row(row)
        asset = suite.prompts[MAIN_IMAGE_ROLE]
        result[sku] = {
            "prompt": asset.text,
            "source_category": str(row.get(router.category_column) or "").strip(),
            "prompt_suite": suite.name,
            "prompt_version": suite.version,
            "prompt_template_path": asset.path.as_posix(),
            "prompt_template_sha256": asset.sha256,
        }
    return result


def validate_image_plan_contract(result_text: str, router: CategoryRouter, category: Any, primary_category: Any = None) -> dict[str, Any]:
    """Validate model output against the matched category suite before image generation.

    Image identity is ``image_number`` (1..expected_image_plan_count); ``image_type``
    is an optional display label and is neither required nor checked against any
    category-wide type list.
    """
    suite = router.resolve(category, primary_category)
    _, _, validation_error = inspect_result_text(result_text, suite.expected_image_plan_count)
    if validation_error:
        raise ValueError(f"{suite.name}: {validation_error}")
    parsed, parse_error = extract_json(result_text)
    if parse_error or not isinstance(parsed, dict):
        raise ValueError(parse_error or "模型结果不是 JSON 对象")
    for index, item in enumerate(parsed["image_plan"], start=1):
        image_type = item.get("image_type")
        if image_type is not None and not isinstance(image_type, str):
            raise ValueError(f"{suite.name}: image_plan 第 {index} 项 image_type 应为字符串")
    return parsed


def _validate_unique_skus(rows: list[tuple[int, dict[str, Any]]], sku_column: str) -> None:
    occurrences: dict[str, list[tuple[int, str]]] = {}
    for row_number, row in rows:
        sku = str(row.get(sku_column) or "").strip()
        if sku:
            occurrences.setdefault(sku.casefold(), []).append((row_number, sku))
    duplicates = [items for items in occurrences.values() if len(items) > 1]
    if duplicates:
        detail = "; ".join(
            f"SKU={items[0][1]!r}，Excel行={','.join(str(number) for number, _ in items)}"
            for items in duplicates
        )
        raise RuntimeError("Excel 存在重复 SKU，已停止生成任务: " + detail)


def _validate_placeholders(
    headers: set[str],
    mapping: dict[str, str],
    router: CategoryRouter,
    active_suites: set[str],
) -> None:
    failures: list[str] = []
    for suite_name, suite in router.suites.items():
        if suite_name not in active_suites:
            continue
        asset = suite.prompts[IMAGE_PLAN_ROLE]
        missing = [
            placeholder
            for placeholder in list_placeholders(asset.text)
            if mapping.get(placeholder, placeholder) not in headers
        ]
        if missing:
            failures.append(f"{suite_name}: {', '.join(missing)}")
    if failures:
        raise RuntimeError("提示词占位符缺少对应 Excel 列: " + "; ".join(failures))


def _write_jsonl(records: list[dict[str, Any]], path: str | Path) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
