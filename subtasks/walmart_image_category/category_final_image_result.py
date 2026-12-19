"""Build final image result workbook from OSS upload results.

Each SKU's target is its own ``desired_count`` from stage-01 prompt tasks;
output columns cover up to ``MAX_SUB_IMAGES`` (10) sub images identified by
``image_number`` rather than any fixed image-type list.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook


TASK_ROOT = Path(__file__).resolve().parent
MAX_SUB_IMAGES = 10
OUTPUT_COLUMNS = [
    "SKU",
    "处理后主图",
    *[f"处理后附图{index}" for index in range(1, MAX_SUB_IMAGES + 1)],
]


def _targets_for_batch_path(path: str | Path) -> dict[str, dict[str, int]]:
    from category_workflow_common import find_batch_prompt_tasks, load_prompt_task_targets

    prompt_tasks = find_batch_prompt_tasks(path)
    return load_prompt_task_targets(prompt_tasks) if prompt_tasks else {}


def _desired_for(targets: dict[str, dict[str, int]], sku: str) -> int | None:
    target = targets.get(sku)
    return int(target["desired_count"]) if target else None


@dataclass(slots=True)
class FinalImageResultSummary:
    input_path: Path
    output_path: Path
    source_rows: int
    eligible_rows: int
    sku_count: int
    complete_sku_count: int
    sku_targets: dict[str, int] | None = None
    missing_by_sku: dict[str, list[str]] | None = None


def build_final_image_result(input_path: str | Path, output_path: str | Path) -> FinalImageResultSummary:
    input_path = Path(input_path)
    output_path = Path(output_path)
    targets = _targets_for_batch_path(input_path)
    sku_targets = {sku: int(target["desired_count"]) for sku, target in targets.items()}
    rows = read_source_rows(input_path)
    grouped: dict[str, dict[str, Any]] = {}
    eligible_rows = 0

    for row in rows:
        sku = row.get("SKU", "").strip()
        image_name = row.get("图片命名", "").strip()
        upload_url = row.get("OSS上传URL", "").strip()
        main_image = row.get("参考图片链接", "").strip()
        download_status = row.get("下载结果", "").strip()
        upload_status = row.get("OSS上传状态", "").strip()
        image_index = get_sub_index(image_name)

        if not sku or not upload_url or image_index is None:
            continue
        if download_status and download_status != "成功":
            continue
        if upload_status and upload_status not in {"成功", "跳过"}:
            continue

        eligible_rows += 1
        item = grouped.setdefault(
            sku,
            {
                "SKU": sku,
                "处理后主图": main_image,
                **{f"处理后附图{index}": "" for index in range(1, MAX_SUB_IMAGES + 1)},
            },
        )
        if main_image and not item["处理后主图"]:
            item["处理后主图"] = main_image
        target_column = f"处理后附图{image_index}"
        if not item[target_column]:
            item[target_column] = upload_url

    ordered_rows = [compact_sub_images(row) for row in grouped.values()]
    write_result(output_path, ordered_rows)
    complete_sku_count = count_complete_skus(ordered_rows, targets)
    return FinalImageResultSummary(
        input_path=input_path,
        output_path=output_path,
        source_rows=len(rows),
        eligible_rows=eligible_rows,
        sku_count=len(ordered_rows),
        complete_sku_count=complete_sku_count,
        sku_targets=sku_targets,
    )


def build_final_image_result_from_logs(
    oss_results_path: str | Path,
    image_results_path: str | Path,
    output_path: str | Path,
) -> FinalImageResultSummary:
    oss_results_path = Path(oss_results_path)
    image_results_path = Path(image_results_path)
    output_path = Path(output_path)
    targets = _targets_for_batch_path(image_results_path)
    sku_targets = {sku: int(target["desired_count"]) for sku, target in targets.items()}
    oss_rows = read_jsonl(oss_results_path)
    valid_image_keys = {
        row_key(row)
        for row in read_jsonl(image_results_path)
        if row.get("status") == "success" and row.get("sku") and row.get("image_name")
    }
    reference_map = {
        row_key(row): primary_reference(row.get("reference_image"))
        for row in read_jsonl(image_results_path)
        if row_key(row) in valid_image_keys
    }
    grouped: dict[str, dict[str, Any]] = {}
    eligible_rows = 0
    seen_keys: set[str] = set()

    for row in oss_rows:
        status = str(row.get("status") or "").strip()
        if status not in {"success", "skipped"}:
            continue
        sku = str(row.get("sku") or "").strip()
        image_name = str(row.get("image_name") or "").strip()
        key = f"{sku}::{image_name}"
        if key not in valid_image_keys or key in seen_keys:
            continue
        upload_url = str(row.get("oss_url") or "").strip()
        image_index = get_sub_index(image_name)
        if not sku or not upload_url or image_index is None:
            continue
        seen_keys.add(key)
        eligible_rows += 1
        item = grouped.setdefault(
            sku,
            {
                "SKU": sku,
                "处理后主图": "",
                **{f"处理后附图{index}": "" for index in range(1, MAX_SUB_IMAGES + 1)},
            },
        )
        reference_image = reference_map.get(f"{sku}::{image_name}", "")
        if reference_image and not item["处理后主图"]:
            item["处理后主图"] = reference_image
        target_column = f"处理后附图{image_index}"
        if not item[target_column]:
            item[target_column] = upload_url

    ordered_rows = [compact_sub_images(row) for row in grouped.values()]
    write_result(output_path, ordered_rows)
    complete_sku_count = count_complete_skus(ordered_rows, targets)
    return FinalImageResultSummary(
        input_path=oss_results_path,
        output_path=output_path,
        source_rows=len(oss_rows),
        eligible_rows=eligible_rows,
        sku_count=len(ordered_rows),
        complete_sku_count=complete_sku_count,
        sku_targets=sku_targets,
        missing_by_sku=collect_missing_image_numbers(image_results_path),
    )


def preview_final_image_result_from_logs(
    oss_results_path: str | Path,
    image_results_path: str | Path,
    output_path: str | Path,
) -> FinalImageResultSummary:
    oss_results_path = Path(oss_results_path)
    image_results_path = Path(image_results_path)
    output_path = Path(output_path)
    targets = _targets_for_batch_path(image_results_path)
    sku_targets = {sku: int(target["desired_count"]) for sku, target in targets.items()}
    if not oss_results_path.exists():
        return FinalImageResultSummary(
            input_path=oss_results_path,
            output_path=output_path,
            source_rows=0,
            eligible_rows=0,
            sku_count=0,
            complete_sku_count=0,
            sku_targets=sku_targets,
        )
    valid_image_keys = {
        row_key(row)
        for row in read_jsonl(image_results_path)
        if row.get("status") == "success" and row.get("sku") and row.get("image_name")
    }
    grouped: dict[str, set[int]] = {}
    eligible_rows = 0
    seen_keys: set[str] = set()
    for row in read_jsonl(oss_results_path):
        status = str(row.get("status") or "").strip()
        if status not in {"success", "skipped"}:
            continue
        sku = str(row.get("sku") or "").strip()
        image_name = str(row.get("image_name") or "")
        key = f"{sku}::{image_name}"
        if key not in valid_image_keys or key in seen_keys:
            continue
        upload_url = str(row.get("oss_url") or "").strip()
        image_index = get_sub_index(image_name)
        if not sku or not upload_url or image_index is None:
            continue
        seen_keys.add(key)
        eligible_rows += 1
        grouped.setdefault(sku, set()).add(image_index)
    complete_sku_count = count_complete_indexes(grouped, targets)
    return FinalImageResultSummary(
        input_path=oss_results_path,
        output_path=output_path,
        source_rows=len(read_jsonl(oss_results_path)),
        eligible_rows=eligible_rows,
        sku_count=len(grouped),
        complete_sku_count=complete_sku_count,
        sku_targets=sku_targets,
        missing_by_sku=collect_missing_image_numbers(image_results_path),
    )


def preview_final_image_result(input_path: str | Path, output_path: str | Path) -> FinalImageResultSummary:
    input_path = Path(input_path)
    output_path = Path(output_path)
    targets = _targets_for_batch_path(input_path)
    sku_targets = {sku: int(target["desired_count"]) for sku, target in targets.items()}
    rows = read_source_rows(input_path) if input_path.exists() else []
    grouped: dict[str, set[int]] = {}
    eligible_rows = 0
    for row in rows:
        sku = row.get("SKU", "").strip()
        upload_url = row.get("OSS上传URL", "").strip()
        image_index = get_sub_index(row.get("图片命名", ""))
        download_status = row.get("下载结果", "").strip()
        upload_status = row.get("OSS上传状态", "").strip()
        if not sku or not upload_url or image_index is None:
            continue
        if download_status and download_status != "成功":
            continue
        if upload_status and upload_status not in {"成功", "跳过"}:
            continue
        eligible_rows += 1
        grouped.setdefault(sku, set()).add(image_index)
    complete_sku_count = count_complete_indexes(grouped, targets)
    return FinalImageResultSummary(
        input_path=input_path,
        output_path=output_path,
        source_rows=len(rows),
        eligible_rows=eligible_rows,
        sku_count=len(grouped),
        complete_sku_count=complete_sku_count,
        sku_targets=sku_targets,
    )


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def primary_reference(value: Any) -> str:
    if isinstance(value, list):
        return str(value[0] or "").strip() if value else ""
    return str(value or "").strip()


def row_key(row: dict[str, Any]) -> str:
    return f"{row.get('sku')}::{row.get('image_name')}"


def count_filled_images(row: dict[str, Any]) -> int:
    return sum(1 for index in range(1, MAX_SUB_IMAGES + 1) if row.get(f"处理后附图{index}"))


def compact_sub_images(row: dict[str, Any]) -> dict[str, Any]:
    """左移成功副图，保持原 image_number 的相对顺序且不留中间空列。"""
    compacted = dict(row)
    urls = [
        row.get(f"处理后附图{index}")
        for index in range(1, MAX_SUB_IMAGES + 1)
        if row.get(f"处理后附图{index}")
    ]
    for index in range(1, MAX_SUB_IMAGES + 1):
        compacted[f"处理后附图{index}"] = urls[index - 1] if index <= len(urls) else ""
    return compacted


def count_complete_skus(rows: list[dict[str, Any]], targets: dict[str, dict[str, int]]) -> int:
    total = 0
    for row in rows:
        sku = str(row.get("SKU") or "").strip()
        desired = _desired_for(targets, sku)
        if desired is not None and count_filled_images(row) >= desired:
            total += 1
    return total


def count_complete_indexes(grouped: dict[str, set[int]], targets: dict[str, dict[str, int]]) -> int:
    total = 0
    for sku, indexes in grouped.items():
        desired = _desired_for(targets, sku)
        if desired is not None and len(indexes) >= desired:
            total += 1
    return total


def collect_missing_image_numbers(image_results_path: str | Path) -> dict[str, list[str]]:
    """按 SKU 列出尚未成功的候选附图编号（如 附图2、附图5）。"""
    targets = _targets_for_batch_path(image_results_path)
    rows = read_jsonl(Path(image_results_path))
    success_numbers: dict[str, set[int]] = {}
    seen_skus: set[str] = set()
    for row in rows:
        sku = str(row.get("sku") or "").strip()
        if not sku:
            continue
        image_index = get_sub_index(str(row.get("image_name") or ""))
        if image_index is None:
            continue
        seen_skus.add(sku)
        if row.get("status") == "success":
            success_numbers.setdefault(sku, set()).add(image_index)
    missing: dict[str, list[str]] = {}
    for sku in sorted(seen_skus):
        target = targets.get(sku)
        if not target:
            continue
        done = success_numbers.get(sku, set())
        if len(done) >= int(target["desired_count"]):
            continue
        absent = [
            f"附图{index}"
            for index in range(1, int(target["expected_count"]) + 1)
            if index not in done
        ]
        if absent:
            missing[sku] = absent
    return missing


def read_source_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise RuntimeError(f"最终结果输入 Excel 不存在: {path}")
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook["Sheet1"] if "Sheet1" in workbook.sheetnames else workbook.active
    header_values = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
    headers = [
        str(value).strip() if value is not None and str(value).strip() else ""
        for value in header_values
    ]
    required = {"SKU", "参考图片链接", "图片命名", "OSS上传URL"}
    missing = [name for name in required if name not in headers]
    if missing:
        raise RuntimeError("最终结果输入缺少列: " + ", ".join(missing))

    rows: list[dict[str, str]] = []
    for values in sheet.iter_rows(min_row=2, max_col=len(headers), values_only=True):
        row = {
            name: "" if values[index] is None else str(values[index]).strip()
            for index, name in enumerate(headers)
            if name
        }
        if any(row.values()):
            rows.append(row)
    return rows


def write_result(path: Path, rows: list[dict[str, str]]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    sheet.append(OUTPUT_COLUMNS)
    for row in rows:
        sheet.append([row.get(column, "") for column in OUTPUT_COLUMNS])
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)


def get_sub_index(name: str) -> int | None:
    match = re.search(r"(?:new_)?sub(\d+)", str(name), re.IGNORECASE)
    if not match:
        return None
    index = int(match.group(1))
    return index if 1 <= index <= MAX_SUB_IMAGES else None
