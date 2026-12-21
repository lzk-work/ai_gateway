"""Build sub-image generation input workbook for successful Walmart category SKUs.

Each successful model plan is consumed by ``image_number`` (1..N, N <= 10):
  - candidate rows are emitted as new_sub{image_number}_{sku};
  - image_type is only written as an optional display label;
  - 目标张数 carries the SKU's desired successful count into the image engine.
"""

from __future__ import annotations

import json
import sys
from copy import copy
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from ai_gateway.subtasks.walmart_call_prompt_model import inspect_result_text
from ai_gateway.validators.result_validator import extract_json
from category_routing import load_router
from category_stages import REQUIRED_ROLES, validate_image_plan_contract
from category_workflow_common import load_prompt_task_targets, find_batch_prompt_tasks

TASK_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = TASK_ROOT / "stages" / "build_sub_image_download_input" / "config.json"


def header_map(worksheet) -> dict[str, int]:
    return {
        str(cell.value).strip(): cell.column
        for cell in worksheet[1]
        if cell.value is not None and str(cell.value).strip()
    }


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    path = Path(path)
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_sku_targets(results_path: str | Path) -> dict[str, dict[str, int]]:
    prompt_tasks = find_batch_prompt_tasks(results_path)
    return load_prompt_task_targets(prompt_tasks) if prompt_tasks else {}


def successful_skus(results_path: str | Path, expected_by_sku: dict[str, int]) -> set[str]:
    skus: set[str] = set()
    for row in read_jsonl(results_path):
        sku = str(row.get("sku") or "").strip()
        expected_count = expected_by_sku.get(sku)
        full_output_path = row.get("full_output_path")
        if row.get("status") != "success" or row.get("validation_status") != "passed":
            continue
        if full_output_path:
            text_path = Path(full_output_path)
            if not text_path.exists() or expected_count is None:
                continue
            _, _, validation_error = inspect_result_text(
                text_path.read_text(encoding="utf-8", errors="replace"), expected_count
            )
            if validation_error:
                continue
        else:
            continue
        if sku:
            skus.add(sku)
    return skus


def load_sku_image_plans(results_path: str | Path) -> dict[str, list[tuple[int, str]]]:
    """Return sku -> [(image_number, image_type_or_empty)] sorted by image_number."""
    plans: dict[str, list[tuple[int, str]]] = {}
    for row in read_jsonl(results_path):
        if row.get("status") != "success" or row.get("validation_status") != "passed":
            continue
        sku = str(row.get("sku") or "").strip()
        full_output_path = row.get("full_output_path")
        if not sku or not full_output_path or not Path(full_output_path).exists():
            continue
        try:
            parsed, parse_error = extract_json(Path(full_output_path).read_text(encoding="utf-8"))
        except Exception:
            continue
        if parse_error or not isinstance(parsed, dict):
            continue
        items: list[tuple[int, str]] = []
        for item in parsed.get("image_plan", []) or []:
            if not isinstance(item, dict):
                continue
            try:
                number = int(item.get("image_number"))
            except (TypeError, ValueError):
                continue
            if number <= 0:
                continue
            items.append((number, str(item.get("image_type") or "").strip()))
        if items:
            items.sort(key=lambda pair: pair[0])
            plans[sku] = items
    return plans


def validate_category_model_outputs(
    results_path: str | Path,
    router,
    category_by_sku: dict[str, tuple[str, str]],
) -> None:
    for row in read_jsonl(results_path):
        if row.get("status") != "success" or row.get("validation_status") != "passed":
            continue
        sku = str(row.get("sku") or "").strip()
        full_output_path = row.get("full_output_path")
        if not sku or not full_output_path or not Path(full_output_path).exists():
            continue
        category = category_by_sku.get(sku)
        if category is None:
            raise RuntimeError(f"模型结果 SKU 在源 Excel 中不存在: {sku}")
        try:
            validate_image_plan_contract(
                Path(full_output_path).read_text(encoding="utf-8"),
                router,
                category[1],
                category[0],
            )
        except ValueError as exc:
            raise RuntimeError(f"SKU={sku} 的模型图片方案不符合类目契约: {exc}") from exc


def copy_row_style(worksheet, source_row: int, target_row: int) -> None:
    for col_idx in range(1, worksheet.max_column + 1):
        source_cell = worksheet.cell(source_row, col_idx)
        target_cell = worksheet.cell(target_row, col_idx)
        if source_cell.has_style:
            target_cell._style = copy(source_cell._style)
        if source_cell.number_format:
            target_cell.number_format = source_cell.number_format
        if source_cell.alignment:
            target_cell.alignment = copy(source_cell.alignment)
        if source_cell.font:
            target_cell.font = copy(source_cell.font)
        if source_cell.fill:
            target_cell.fill = copy(source_cell.fill)
        if source_cell.border:
            target_cell.border = copy(source_cell.border)


def require_headers(headers: dict[str, int], names: list[str], label: str) -> None:
    missing = [name for name in names if name not in headers]
    if missing:
        raise RuntimeError(f"Missing {label} headers: {', '.join(missing)}")


def ensure_column(
    worksheet,
    headers: dict[str, int],
    column_name: str,
    anchor_header: str,
) -> tuple[dict[str, int], int | None]:
    """Ensure the template contains ``column_name``; insert it after ``anchor_header``."""
    if column_name in headers:
        return headers, headers[column_name]
    if anchor_header in headers:
        anchor = headers[anchor_header]
    elif headers:
        anchor = max(headers.values())
    else:
        anchor = 1
    worksheet.insert_cols(anchor + 1)
    worksheet.cell(1, anchor + 1, column_name)
    new_headers = header_map(worksheet)
    return new_headers, new_headers.get(column_name)


def run(config: dict[str, Any]) -> None:
    input_config = config["input"]
    output_config = config["output"]
    columns = config["columns"]

    prompt_profiles_path = input_config.get("prompt_profiles_path") or str(TASK_ROOT / "prompt_profiles.json")
    router = load_router(prompt_profiles_path, required_roles=REQUIRED_ROLES)
    targets = load_sku_targets(input_config["model_results_path"])

    source_wb = load_workbook(input_config["source_excel_path"], read_only=True, data_only=True)
    source_ws = source_wb[input_config["source_sheet_name"]]
    source_headers = header_map(source_ws)
    require_headers(
        source_headers,
        [columns["source_sku"], columns["source_main_image"], router.primary_category_column, router.category_column],
        "source Excel",
    )
    sku_source_col = source_headers[columns["source_sku"]]
    category_source_col = source_headers[router.category_column]
    primary_source_col = source_headers[router.primary_category_column]
    category_by_sku = {
        str(source_ws.cell(row_idx, sku_source_col).value).strip(): (
            str(source_ws.cell(row_idx, primary_source_col).value or "").strip(),
            str(source_ws.cell(row_idx, category_source_col).value or "").strip(),
        )
        for row_idx in range(2, source_ws.max_row + 1)
        if source_ws.cell(row_idx, sku_source_col).value not in (None, "")
    }
    expected_by_sku = {
        sku: int(targets.get(sku, {}).get("expected_count") or 0)
        for sku, category in category_by_sku.items()
    }
    success_skus = successful_skus(input_config["model_results_path"], expected_by_sku)
    if not success_skus:
        raise RuntimeError("No successful SKUs found in model results.")
    validate_category_model_outputs(input_config["model_results_path"], router, category_by_sku)
    plans = load_sku_image_plans(input_config["model_results_path"])

    template_wb = load_workbook(input_config["template_path"])
    template_ws = template_wb[input_config["template_sheet_name"]]
    template_headers = header_map(template_ws)
    require_headers(
        template_headers,
        [
            columns["template_sku"],
            columns["template_reference_image"],
            columns["template_image_name"],
            columns["template_download_result"],
            columns["template_task_id"],
        ],
        "template Excel",
    )
    remove_columns_by_header(template_ws, ["OSS上传结果", "结果确认"])
    template_headers = header_map(template_ws)
    image_name_header = columns["template_image_name"]
    type_header = columns.get("template_image_type", "图片类型")
    number_header = columns.get("template_image_number", "图片编号")
    desired_header = columns.get("template_desired_count", "目标张数")
    ensure_column(template_ws, template_headers, type_header, image_name_header)
    template_headers = header_map(template_ws)
    ensure_column(template_ws, template_headers, number_header, image_name_header)
    template_headers = header_map(template_ws)
    ensure_column(template_ws, template_headers, desired_header, number_header)
    template_headers = header_map(template_ws)
    # Resolve final column indexes only after all insertions; earlier indexes shift.
    type_col = template_headers.get(type_header)
    number_col = template_headers.get(number_header)
    desired_col = template_headers.get(desired_header)
    reference_columns = columns.get("source_sub_reference_images", [])
    for index in range(1, len(reference_columns) + 1):
        name = f"副图参考链接{index}"
        if name not in template_headers:
            template_ws.cell(1, template_ws.max_column + 1, name)
    template_headers = header_map(template_ws)

    if template_ws.max_row > 1:
        template_ws.delete_rows(2, template_ws.max_row - 1)

    sku_col = source_headers[columns["source_sku"]]
    main_image_col = source_headers[columns["source_main_image"]]
    category_col = source_headers[router.category_column]
    style_row = 2
    output_row = 2
    generated_skus: list[str] = []
    empty_sku_streak = 0
    stop_after_empty_sku_rows = int(config.get("stop_after_empty_sku_rows", 200))

    def write_row(
        sku: str,
        main_image: str,
        image_name: str,
        image_type: str,
        references: list[str],
        image_number: int,
        desired_count: int,
    ) -> None:
        nonlocal output_row
        copy_row_style(template_ws, style_row, output_row)
        template_ws.cell(output_row, template_headers[columns["template_sku"]]).value = sku
        template_ws.cell(output_row, template_headers[columns["template_reference_image"]]).value = main_image
        for index, url in enumerate(references, start=1):
            template_ws.cell(output_row, template_headers[f"副图参考链接{index}"]).value = url
        template_ws.cell(output_row, template_headers[columns["template_image_name"]]).value = image_name
        template_ws.cell(output_row, template_headers[columns["template_download_result"]]).value = None
        template_ws.cell(output_row, template_headers[columns["template_task_id"]]).value = None
        if type_col is not None:
            template_ws.cell(output_row, type_col).value = image_type
        if number_col is not None:
            template_ws.cell(output_row, number_col).value = image_number
        if desired_col is not None:
            template_ws.cell(output_row, desired_col).value = desired_count
        output_row += 1

    for row_idx in range(2, source_ws.max_row + 1):
        raw_sku = source_ws.cell(row_idx, sku_col).value
        if raw_sku is None:
            empty_sku_streak += 1
            if empty_sku_streak >= stop_after_empty_sku_rows:
                break
            continue
        sku = str(raw_sku).strip()
        if not sku:
            empty_sku_streak += 1
            if empty_sku_streak >= stop_after_empty_sku_rows:
                break
            continue
        empty_sku_streak = 0
        if sku not in success_skus:
            continue
        main_image = source_ws.cell(row_idx, main_image_col).value
        main_image = "" if main_image is None else str(main_image).strip()
        references = []
        for column in reference_columns:
            if column not in source_headers:
                continue
            value = source_ws.cell(row_idx, source_headers[column]).value
            url = str(value).strip() if value is not None else ""
            if url and url != main_image and url not in references:
                references.append(url)
        generated_skus.append(sku)

        category = source_ws.cell(row_idx, category_col).value
        plan_items = plans.get(sku)
        if not plan_items:
            raise RuntimeError(f"SKU={sku} 缺少已通过校验的图片方案")
        target = targets.get(sku)
        if target is None:
            raise RuntimeError(f"SKU={sku} 缺少批次冻结的图片数量")
        desired_count = int(target["desired_count"])
        for image_no, image_type in plan_items:
            image_name = f"new_sub{image_no}_{sku}"
            write_row(sku, main_image, image_name, image_type, references, image_no, desired_count)

    output_path = Path(output_config["excel_path"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    template_wb.save(output_path)
    source_wb.close()
    template_wb.close()
    print("选图模式=按 image_plan 的 image_number 生成候选行")
    print(f"successful_skus={len(generated_skus)}")
    print(f"generated_rows={output_row - 2}")
    print(f"output_path={output_path}")


def remove_columns_by_header(worksheet, header_names: list[str]) -> None:
    headers = header_map(worksheet)
    columns = sorted(
        [headers[name] for name in header_names if name in headers],
        reverse=True,
    )
    for column in columns:
        worksheet.delete_cols(column)


def main() -> None:
    from category_workflow_common import build_image_input_config_for_batch
    config = build_image_input_config_for_batch()
    run(config)


if __name__ == "__main__":
    main()
