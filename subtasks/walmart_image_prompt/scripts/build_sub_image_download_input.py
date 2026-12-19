"""Build sub-image generation input workbook for successful Walmart SKUs.

Image identity is ``image_number`` (1..expected_image_plan_count, max 10):
  - candidate rows are emitted as new_sub{image_number}_{sku};
  - image_type is written only as an optional display label;
  - 图片编号 carries the identity, and 目标张数 carries the SKU's own
    desired_count from the stage-01 prompt task into the image engine.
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
from ai_gateway.subtasks.walmart_get_pic_prompt import (
    MAX_IMAGE_PLAN_COUNT,
    find_batch_prompt_tasks,
    load_prompt_task_targets,
)
from ai_gateway.validators.result_validator import extract_json


TASK_ROOT = Path(__file__).resolve().parents[1]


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
    """Read per-SKU expected/desired counts from the batch's stage-01 tasks."""
    prompt_tasks = find_batch_prompt_tasks(results_path)
    return load_prompt_task_targets(prompt_tasks)


def successful_skus(results_path: str | Path, targets: dict[str, dict[str, int]]) -> set[str]:
    skus: set[str] = set()
    for row in read_jsonl(results_path):
        sku = str(row.get("sku") or "").strip()
        target = targets.get(sku)
        full_output_path = row.get("full_output_path")
        if full_output_path:
            text_path = Path(full_output_path)
            if not text_path.exists():
                continue
            if target is None:
                raise RuntimeError(
                    f"SKU={sku} 的阶段01任务缺少有效的 expected_image_plan_count/desired_count，"
                    "请使用当前版本重新运行 01 生成新批次"
                )
            _, _, validation_error = inspect_result_text(
                text_path.read_text(encoding="utf-8", errors="replace"),
                int(target["expected_count"]),
            )
            if validation_error:
                continue
        elif row.get("status") != "success" or row.get("validation_status") != "passed":
            continue
        elif target is None:
            raise RuntimeError(
                f"SKU={sku} 的阶段01任务缺少有效的 expected_image_plan_count/desired_count，"
                "请使用当前版本重新运行 01 生成新批次"
            )
        if sku:
            skus.add(sku)
    return skus


def load_sku_image_plans(
    results_path: str | Path,
    targets: dict[str, dict[str, int]],
) -> dict[str, list[tuple[int, str]]]:
    """Return sku -> [(image_number, image_type_or_empty)] sorted by image_number."""
    plans: dict[str, list[tuple[int, str]]] = {}
    for row in read_jsonl(results_path):
        if row.get("status") != "success" or row.get("validation_status") != "passed":
            continue
        sku = str(row.get("sku") or "").strip()
        target = targets.get(sku)
        full_output_path = row.get("full_output_path")
        if not sku or target is None or not full_output_path or not Path(full_output_path).exists():
            continue
        expected = int(target["expected_count"])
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
            number = item.get("image_number")
            if isinstance(number, bool):
                continue
            try:
                number = int(number)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= MAX_IMAGE_PLAN_COUNT:
                items.append((number, str(item.get("image_type") or "").strip()))
        items.sort(key=lambda pair: pair[0])
        numbers = [number for number, _ in items]
        if numbers != list(range(1, expected + 1)):
            raise RuntimeError(
                f"SKU={sku} 的 image_plan 编号应为 1..{expected}，实际 {numbers}"
            )
        if items:
            plans[sku] = items
    return plans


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

    targets = load_sku_targets(input_config["model_results_path"])
    success_skus = successful_skus(input_config["model_results_path"], targets)
    if not success_skus:
        raise RuntimeError("No successful SKUs found in model results.")
    plans = load_sku_image_plans(input_config["model_results_path"], targets)

    source_wb = load_workbook(input_config["source_excel_path"], read_only=True, data_only=True)
    source_ws = source_wb[input_config["source_sheet_name"]]
    source_headers = header_map(source_ws)
    require_headers(
        source_headers,
        [columns["source_sku"], columns["source_main_image"]],
        "source Excel",
    )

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

    if template_ws.max_row > 1:
        template_ws.delete_rows(2, template_ws.max_row - 1)

    sku_col = source_headers[columns["source_sku"]]
    main_image_col = source_headers[columns["source_main_image"]]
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
        image_number: int,
        desired_count: int,
    ) -> None:
        nonlocal output_row
        copy_row_style(template_ws, style_row, output_row)
        template_ws.cell(output_row, template_headers[columns["template_sku"]]).value = sku
        template_ws.cell(output_row, template_headers[columns["template_reference_image"]]).value = main_image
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
        generated_skus.append(sku)

        target = targets[sku]
        desired = int(target["desired_count"])
        plan_items = plans.get(sku)
        if not plan_items:
            raise RuntimeError(f"SKU={sku} 缺少已通过校验的图片方案")
        for image_no, image_type in plan_items:
            image_name = f"new_sub{image_no}_{sku}"
            write_row(sku, main_image, image_name, image_type, image_no, desired)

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
    from workflow_common import build_image_input_config_for_batch
    config = build_image_input_config_for_batch()
    run(config)


if __name__ == "__main__":
    main()
