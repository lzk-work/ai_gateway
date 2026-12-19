"""Build Walmart image prompt tasks from an Excel file and prompt template."""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ai_gateway.models import ImageInput
from ai_gateway.subtasks.template_renderer import list_placeholders, render_template

MAX_IMAGE_PLAN_COUNT = 10


@dataclass(slots=True)
class WalmartPromptConfig:
    name: str
    input_excel: str
    prompt_template_path: str
    output_path: str
    sheet_name: str | None = None
    batch_id: str | None = None
    task_id_column: str = "开发SKU"
    title_column: str = "标题"
    bullet_column: str = "五点"
    image_columns: list[str] = field(default_factory=lambda: ["主图"])
    # 副图参考列（可选，最多 10 个，如「副图参考1」…「副图参考10」）。文本模型调用时在主图之外，
    # 额外把前 sub_image_count 张非空的副图参考图作为参考图传给模型（n 由参数配置）。
    sub_reference_columns: list[str] = field(default_factory=list)
    sub_image_count: int = 0
    context_policy: dict[str, Any] = field(
        default_factory=lambda: {
            "mode": "stateless",
            "include_history": False,
            "history_turns": 0,
        }
    )
    limits: dict[str, Any] = field(
        default_factory=lambda: {
            "max_prompt_chars": 60000,
            "warn_prompt_chars": 40000,
            "max_images_per_task": 1,
            "allowed_image_types": ["jpg", "jpeg", "png", "webp"],
            "image_detail": "auto",
        }
    )
    placeholder_mapping: dict[str, str] = field(
        default_factory=lambda: {"产品标题": "标题", "产品五点": "五点"}
    )
    include_row_metadata: bool = True
    # Required contract for the prompt-model stage: number of image_plan items.
    expected_image_plan_count: int | None = None
    # Per-SKU successful target carried from stage 01 to every downstream stage.
    desired_count: int | None = None


@dataclass(slots=True)
class WalmartPromptRecord:
    task_id: str
    batch_id: str
    sku: str
    row_number: int
    prompt_text: str
    image_urls: list[str]
    missing_placeholders: list[str]
    precheck_status: str
    precheck_warnings: list[str]
    precheck_errors: list[str]
    source_payload: dict[str, Any]
    next_task_payload: dict[str, Any]
    created_at: str


def load_config(path: str | Path, *, config_data: dict[str, Any] | None = None) -> WalmartPromptConfig:
    data = config_data if config_data is not None else json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if "input" in data or "output" in data or "columns" in data:
        data = {
            "name": data["name"],
            "input_excel": data["input"]["excel_path"],
            "sheet_name": data["input"].get("sheet_name"),
            "prompt_template_path": data["input"]["prompt_template_path"],
            "output_path": data["output"]["prompt_tasks_path"],
            "batch_id": data.get("batch_id"),
            "task_id_column": data.get("columns", {}).get("task_id", "开发SKU"),
            "title_column": data.get("columns", {}).get("title", "标题"),
            "bullet_column": data.get("columns", {}).get("bullets", "五点"),
            "image_columns": data.get("columns", {}).get("images", ["主图"]),
            "sub_reference_columns": data.get("columns", {}).get("sub_reference_images", []),
            "context_policy": data.get("context_policy", {}),
            "limits": data.get("limits", {}),
            "placeholder_mapping": data.get("placeholder_mapping", {}),
            "include_row_metadata": data.get("include_row_metadata", True),
            "expected_image_plan_count": data.get("expected_image_plan_count"),
            "desired_count": data.get("desired_count"),
        }
    config = WalmartPromptConfig(**data)
    validate_plan_targets(config.expected_image_plan_count, config.desired_count)
    return config


def validate_plan_targets(expected_count: Any, desired_count: Any) -> tuple[int | None, int | None]:
    """Validate the stage-01 plan-count contract (candidates 1..10, target 1..candidates)."""
    expected = _optional_positive_int(expected_count, "expected_image_plan_count")
    desired = _optional_positive_int(desired_count, "desired_count")
    if expected is not None and expected > MAX_IMAGE_PLAN_COUNT:
        raise ValueError(f"expected_image_plan_count 必须在 1..{MAX_IMAGE_PLAN_COUNT} 之间")
    if desired is not None:
        if expected is None:
            raise ValueError("配置 desired_count 时必须同时配置 expected_image_plan_count")
        if desired > expected:
            raise ValueError(f"desired_count 必须在 1..{expected} 之间（不能超过 expected_image_plan_count）")
    return expected, desired


def _optional_positive_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} 必须是正整数")
    return value


def collect_reference_images(
    row: dict[str, Any],
    image_columns: list[str],
    sub_reference_columns: list[str],
    sub_image_count: int,
) -> list[str]:
    """收集文本模型参考图 URL：先主图列（image_columns），再追加前 sub_image_count 张非空的副图参考列。

    副图参考列可选、可不全：某 SKU 副图参考不足 n 张时，用实际有的即可，不报错。
    顺序保证主图在前，副图参考按列顺序（副图参考1、副图参考2…）在后。
    """
    urls: list[str] = [
        str(row.get(column)).strip()
        for column in image_columns
        if row.get(column)
    ]
    if sub_image_count and sub_image_count > 0:
        for column in sub_reference_columns:
            if len(urls) - len([c for c in image_columns if row.get(c)]) >= sub_image_count:
                break
            value = row.get(column)
            if value:
                urls.append(str(value).strip())
    return urls


def run(config: WalmartPromptConfig) -> list[WalmartPromptRecord]:
    validate_plan_targets(config.expected_image_plan_count, config.desired_count)
    rows = read_validated_rows(config)
    template = Path(config.prompt_template_path).read_text(encoding="utf-8-sig")
    placeholders = list_placeholders(template)
    records: list[WalmartPromptRecord] = []
    batch_id = config.batch_id or datetime.now().strftime("walmart_pic_prompt_%Y%m%d_%H%M%S")

    for row_number, row in rows:
        if _is_empty_row(row):
            continue
        rendered_prompt, missing = render_template(
            template,
            row,
            placeholder_mapping=config.placeholder_mapping,
        )
        image_urls = collect_reference_images(
            row,
            config.image_columns,
            config.sub_reference_columns,
            config.sub_image_count,
        )
        precheck_status, warnings, errors = precheck_task(
            rendered_prompt,
            image_urls,
            config.limits,
        )
        sku = str(row.get(config.task_id_column) or f"row-{row_number}").strip()
        task_id = f"{batch_id}:{sku}"
        source_payload = {
            "sku": sku,
            "title": row.get(config.title_column),
            "bullets": row.get(config.bullet_column),
            "placeholder_names": placeholders,
        }
        if config.include_row_metadata:
            source_payload["row"] = row

        metadata: dict[str, Any] = {
            "subtask": config.name,
            "sku": sku,
            "source_row_number": row_number,
        }
        if config.expected_image_plan_count is not None:
            metadata["expected_image_plan_count"] = config.expected_image_plan_count
            source_payload["expected_image_plan_count"] = config.expected_image_plan_count
        if config.desired_count is not None:
            metadata["desired_count"] = config.desired_count
            source_payload["desired_count"] = config.desired_count

        records.append(
            WalmartPromptRecord(
                task_id=task_id,
                batch_id=batch_id,
                sku=sku,
                row_number=row_number,
                prompt_text=rendered_prompt,
                image_urls=image_urls,
                missing_placeholders=missing,
                precheck_status=precheck_status,
                precheck_warnings=warnings,
                precheck_errors=errors,
                source_payload=source_payload,
                next_task_payload={
                    "task_id": task_id,
                    "batch_id": batch_id,
                    "prompt": rendered_prompt,
                    "images": [
                        asdict(ImageInput(type="url", value=url)) for url in image_urls
                    ],
                    "metadata": metadata,
                    "context_policy": config.context_policy,
                    "limits": config.limits,
                    "precheck_status": precheck_status,
                    "precheck_warnings": warnings,
                    "precheck_errors": errors,
                },
                created_at=datetime.now().isoformat(timespec="seconds"),
            )
        )

    write_records(records, config.output_path)
    return records


def find_batch_prompt_tasks(path: str | Path) -> Path | None:
    """Locate the batch's stage-01 ``generated_prompt_tasks.jsonl`` from any artifact path."""
    current = Path(path).resolve()
    for parent in [current.parent, *current.parents][:6]:
        candidate = parent / "01_get_pic_prompt" / "generated_prompt_tasks.jsonl"
        if candidate.exists():
            return candidate
    return None


def load_prompt_task_targets(prompt_tasks_path: str | Path | None) -> dict[str, dict[str, int]]:
    """Read per-SKU ``expected_count`` / ``desired_count`` stamped by stage 01.

    Only complete, valid targets are returned: a legacy task without an explicit
    ``desired_count`` has no reliable per-SKU target and must not silently fall
    back to a global candidate count.
    """
    if not prompt_tasks_path:
        return {}
    path = Path(prompt_tasks_path)
    if not path.exists():
        return {}
    targets: dict[str, dict[str, int]] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            task = json.loads(line)
            sku = str(task.get("sku") or "").strip()
            payload = task.get("source_payload") or {}
            if not sku or not isinstance(payload, dict):
                continue
            expected = payload.get("expected_image_plan_count")
            desired = payload.get("desired_count")
            if isinstance(expected, bool) or not isinstance(expected, int):
                continue
            if isinstance(desired, bool) or not isinstance(desired, int):
                continue
            if not 1 <= expected <= MAX_IMAGE_PLAN_COUNT:
                continue
            if not 1 <= desired <= expected:
                continue
            targets[sku] = {"expected_count": expected, "desired_count": desired}
    return targets


def validate_unique_skus(
    rows: list[tuple[int, dict[str, Any]]],
    config: WalmartPromptConfig,
) -> None:
    """Reject duplicate business SKUs before any task or paid request is created.

    Downstream artifacts use SKU as a business key and as part of a Windows
    filename.  Comparison is therefore whitespace-trimmed and case-insensitive.
    Fully empty rows are ignored. A non-empty business row must have a SKU.
    """
    occurrences: dict[str, list[tuple[int, str]]] = {}
    missing_rows: list[int] = []
    for row_number, row in rows:
        if _is_empty_row(row):
            continue
        raw_sku = row.get(config.task_id_column)
        sku = str(raw_sku).strip() if raw_sku is not None else ""
        if not sku:
            missing_rows.append(row_number)
            continue
        occurrences.setdefault(sku.casefold(), []).append((row_number, sku))

    duplicates = [items for items in occurrences.values() if len(items) > 1]
    if not missing_rows and not duplicates:
        return
    problems: list[str] = []
    if missing_rows:
        problems.append("SKU为空，Excel行=" + ",".join(map(str, missing_rows)))
    problems.extend(
        f"SKU={items[0][1]!r}，Excel行={','.join(str(row_number) for row_number, _ in items)}"
        for items in duplicates
    )
    raise RuntimeError(
        "Excel SKU 唯一性校验失败，已停止生成任务: " + "; ".join(problems)
    )


def read_validated_rows(config: WalmartPromptConfig) -> list[tuple[int, dict[str, Any]]]:
    """Single input boundary used by execution, previews, and summaries."""
    validate_required_columns(config)
    rows = read_excel_rows(config.input_excel, config.sheet_name)
    validate_unique_skus(rows, config)
    return rows


def validate_required_columns(config: WalmartPromptConfig) -> None:
    required = required_columns(config)
    available = set(read_excel_headers(config.input_excel, config.sheet_name))
    missing = [column for column in required if column not in available]
    if missing:
        raise RuntimeError(
            "Excel 缺少必需列: "
            + ", ".join(missing)
            + f"。请检查文件 {config.input_excel} 的第一行表头。"
        )


def required_columns(config: WalmartPromptConfig) -> list[str]:
    columns = [
        config.task_id_column,
        config.title_column,
        config.bullet_column,
        *config.image_columns,
        *config.placeholder_mapping.values(),
    ]
    return list(dict.fromkeys(column for column in columns if column))


def read_excel_rows(
    path: str | Path,
    sheet_name: str | None = None,
) -> list[tuple[int, dict[str, Any]]]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Install openpyxl to read Excel files.") from exc

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook[sheet_name] if sheet_name else workbook.active
        row_iter = sheet.iter_rows(values_only=True)
        try:
            header_values = next(row_iter)
        except StopIteration:
            return []

        headers = [str(value).strip() if value is not None else "" for value in header_values]
        rows: list[tuple[int, dict[str, Any]]] = []
        for row_number, values in enumerate(row_iter, start=2):
            row = {
                headers[index]: value
                for index, value in enumerate(values)
                if index < len(headers) and headers[index]
            }
            rows.append((row_number, row))
        return rows
    finally:
        workbook.close()


def read_excel_headers(path: str | Path, sheet_name: str | None = None) -> list[str]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Install openpyxl to read Excel files.") from exc

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook[sheet_name] if sheet_name else workbook.active
        row_iter = sheet.iter_rows(values_only=True)
        try:
            header_values = next(row_iter)
        except StopIteration:
            return []
        return [str(value).strip() for value in header_values if value is not None and str(value).strip()]
    finally:
        workbook.close()


def precheck_task(
    prompt_text: str,
    image_urls: list[str],
    limits: dict[str, Any],
) -> tuple[str, list[str], list[str]]:
    warnings: list[str] = []
    errors: list[str] = []
    prompt_len = len(prompt_text)
    warn_prompt_chars = int(limits.get("warn_prompt_chars", 0) or 0)
    max_prompt_chars = int(limits.get("max_prompt_chars", 0) or 0)
    max_images = int(limits.get("max_images_per_task", 0) or 0)
    allowed_types = {
        str(item).lower().lstrip(".")
        for item in limits.get("allowed_image_types", [])
    }

    if warn_prompt_chars and prompt_len > warn_prompt_chars:
        warnings.append(f"prompt length {prompt_len} exceeds warning threshold {warn_prompt_chars}")
    if max_prompt_chars and prompt_len > max_prompt_chars:
        errors.append(f"prompt length {prompt_len} exceeds max {max_prompt_chars}")
    if max_images and len(image_urls) > max_images:
        errors.append(f"image count {len(image_urls)} exceeds max {max_images}")
    if not image_urls:
        errors.append("missing image url")

    for url in image_urls:
        suffix = url.split("?", 1)[0].rsplit(".", 1)[-1].lower() if "." in url else ""
        if allowed_types and suffix and suffix not in allowed_types:
            warnings.append(f"image url extension '{suffix}' is not in allowed types")

    return ("failed" if errors else "passed"), warnings, errors


def write_records(records: list[WalmartPromptRecord], output_path: str | Path) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".csv":
        _write_csv(records, path)
    else:
        _write_jsonl(records, path)


def _write_jsonl(records: list[WalmartPromptRecord], path: Path) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")


def _write_csv(records: list[WalmartPromptRecord], path: Path) -> None:
    rows = []
    for record in records:
        row = asdict(record)
        for key in ("image_urls", "missing_placeholders", "source_payload", "next_task_payload"):
            row[key] = json.dumps(row[key], ensure_ascii=False)
        rows.append(row)
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _is_empty_row(row: dict[str, Any]) -> bool:
    return not any(value not in (None, "") for value in row.values())


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Walmart image prompt tasks.")
    parser.add_argument("--config", required=True, help="Path to subtask config JSON.")
    args = parser.parse_args()
    records = run(load_config(args.config))
    print(f"generated={len(records)}")
    if records:
        print(f"batch_id={records[0].batch_id}")


if __name__ == "__main__":
    main()
