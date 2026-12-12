from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

from ai_gateway.config.loader import load_app_config
from ai_gateway.retry_policy import gateway_max_attempts, is_retryable_error

from .config import TaskDefinition
from .excel_io import export_results, read_excel, snapshot_input
from .models import BatchPaths, CallResult, InputRecord
from .response import load_validator, parse_response
from .state_store import StateStore
from .template import PromptTemplate, normalize_name, render_inline, request_hash, stringify
from .tuzi import TuziTextGateway
from .key_pool import TextKeyPool


def safe_name(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", value.strip()).strip("._-") or "batch"


def make_batch_id(task_name: str) -> str:
    return f"{safe_name(task_name)}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"


class StartLimiter:
    def __init__(self, interval: float) -> None:
        self.interval = max(float(interval), 0.0)
        self.lock = threading.Lock()
        self.next_start = 0.0

    def wait(self) -> None:
        if not self.interval:
            return
        with self.lock:
            now = time.monotonic()
            target = max(now, self.next_start)
            self.next_start = target + self.interval
        if target > now:
            time.sleep(target - now)


class TextBatchEngine:
    def __init__(self, project_root: Path, task_root: Path, task: TaskDefinition, batch_id: str) -> None:
        self.project_root = project_root
        self.task_root = task_root
        self.task = task
        self.batch_id = safe_name(batch_id)
        root = task.root / "batches" / self.batch_id
        self.paths = BatchPaths(root, root / "state.sqlite3", root / "manifest.json", root / "snapshots",
                                root / "result.xlsx", root / "failed.xlsx", root / "results.jsonl", root / "raw_outputs")

    def prepare(self, source_path: Path, *, create_snapshot: bool) -> tuple[str, list[InputRecord], list[str]]:
        if not source_path.exists():
            raise FileNotFoundError(f"输入文件不存在: {source_path}")
        input_config = self.task.input
        if input_config.get("type", "excel") != "excel":
            raise ValueError(f"当前版本仅支持 Excel 输入，收到: {input_config.get('type')}")
        sheet_name, headers, source_rows = read_excel(source_path, input_config.get("sheet_name"), int(input_config.get("header_row", 1)))
        template: PromptTemplate | None = None
        route_templates: dict[str, PromptTemplate] = {}
        if self.task.prompt_routes:
            selector_column = self.task.prompt_selector_column
            if not selector_column:
                raise ValueError("提示词路由缺少 selector_column")
            header_index = {normalize_name(name) for name in headers}
            if normalize_name(selector_column) not in header_index:
                raise ValueError(
                    f"提示词路由列没有对应表头: {selector_column}；"
                    f"可用表头: {', '.join(headers)}"
                )
            route_templates = {
                route: PromptTemplate(prompt)
                for route, prompt in self.task.prompt_routes.items()
            }
            for route_template in route_templates.values():
                route_template.validate_headers(headers)
        else:
            template = PromptTemplate(self.task.prompt)
            template.validate_headers(headers)
        record_id_template = str(input_config.get("record_id_template") or "").strip()
        id_template = PromptTemplate(record_id_template) if record_id_template else None
        if id_template:
            id_template.validate_headers(headers)
        action_column = input_config.get("action_column")
        image_url_columns = [str(name) for name in input_config.get("image_url_columns", [])]
        image_labels = input_config.get("image_source_labels", [])
        if image_labels and (not isinstance(image_labels, list)
                             or len(image_labels) != len(image_url_columns)
                             or any(not isinstance(label, str) or not label.strip() for label in image_labels)):
            raise ValueError("image_source_labels 必须与图片列一一对应")
        required_image_url_columns = [
            str(name) for name in input_config.get("required_image_url_columns", [])
        ]
        unknown_required_image_columns = [
            name for name in required_image_url_columns if name not in image_url_columns
        ]
        if unknown_required_image_columns:
            raise ValueError(
                "必填图片列未包含在 image_url_columns 中: "
                + ", ".join(unknown_required_image_columns)
            )
        offer_image_columns = input_config.get("offer_image_columns", {})
        if not isinstance(offer_image_columns, dict) or any(
            layout not in ("spec", "product") for layout in offer_image_columns.values()
        ):
            raise ValueError("offer_image_columns 的列类型必须为 spec 或 product")
        if offer_image_columns and image_url_columns and not image_labels:
            raise ValueError("使用 offer_image_columns 时，普通图片列也需要配置来源标签")
        if image_url_columns or offer_image_columns:
            header_index = {normalize_name(name) for name in headers}
            missing_image_headers = [
                name for name in [*image_url_columns, *offer_image_columns] if normalize_name(name) not in header_index
            ]
            if missing_image_headers:
                raise ValueError(
                    "图片链接列没有对应表头: " + ", ".join(missing_image_headers)
                )
        response_contract = dict(self.task.response)
        legacy_response_contract: dict[str, Any] | None = None
        # For JSON tasks, `fields` only controls which parsed values are
        # exported to Excel. It does not change the prompt or API request and
        # therefore must not invalidate successful API results.
        if response_contract.get("type") == "json" and "fields" in response_contract:
            legacy_response_contract = dict(response_contract)
            response_contract.pop("fields", None)
        request_contract = {
            "task": self.task.name, "task_version": self.task.version,
            "model": self.task.gateway.get("model"), "max_tokens": self.task.gateway.get("max_tokens", 1200),
            "temperature": self.task.gateway.get("temperature", 0.1), "response": response_contract,
        }
        api_mode = self.task.gateway.get("api_mode", "chat_completions")
        if api_mode not in ("chat_completions", "responses"):
            raise ValueError("gateway.api_mode 必须为 chat_completions 或 responses")
        if api_mode == "responses":
            request_contract["api_mode"] = api_mode
        records: list[InputRecord] = []
        keys: set[str] = set()
        for row_number, fields in source_rows:
            lookup = {normalize_name(name): value for name, value in fields.items()}
            missing = [name for name in input_config.get("required_placeholders", []) if not stringify(lookup.get(normalize_name(name)))]
            missing.extend(
                name
                for name in required_image_url_columns
                if not self._image_urls(fields, [name])
            )
            record_key = render_inline(record_id_template, fields) if id_template else f"row:{row_number}"
            if not record_key:
                raise ValueError(f"第 {row_number} 行 record_id_template 渲染为空")
            if record_key in keys:
                raise ValueError(f"用户配置的记录键重复: {record_key}（第 {row_number} 行）")
            keys.add(record_key)
            prompt_route: str | None = None
            route_error: str | None = None
            selected_template = template
            if route_templates:
                selected_template, prompt_route, route_error = self._select_prompt_route(
                    self.task.prompt_selector_column or "",
                    lookup,
                    route_templates,
                )
                if route_error:
                    missing.append(route_error)
            prompt = selected_template.render(fields) if selected_template else ""
            action = stringify(lookup.get(normalize_name(action_column))) if action_column else "auto"
            action = action.casefold() or "auto"
            action_aliases = {"自动": "auto", "重跑": "rerun", "跳过": "skip"}
            action = action_aliases.get(action, action)
            if action not in {"auto", "rerun", "skip"}:
                raise ValueError(f"第 {row_number} 行处理动作无效: {action}")
            image_urls = self._image_urls(fields, image_url_columns)
            source_labels = []
            if image_labels:
                image_urls = []
                for column, label in zip(image_url_columns, image_labels):
                    urls = self._image_urls(fields, [column])
                    if len(urls) > 1:
                        raise ValueError(f"第 {row_number} 行 {column} 只能填写一个图片链接")
                    if urls:
                        image_urls.extend(urls)
                        source_labels.append(label)
            for column, layout in offer_image_columns.items():
                value = stringify(lookup.get(normalize_name(column)))
                try:
                    for url, label in self._offer_images(value, column, layout):
                        image_urls.append(url)
                        source_labels.append(label)
                except ValueError as exc:
                    raise ValueError(f"第 {row_number} 行 {column}：{exc}") from exc
            row_contract = request_contract
            legacy_row_contract: dict[str, Any] | None = None
            if legacy_response_contract is not None:
                legacy_row_contract = {
                    **request_contract,
                    "response": legacy_response_contract,
                }
            if route_templates:
                route_contract = {
                    "selector_column": self.task.prompt_selector_column,
                    "value": prompt_route,
                }
                row_contract = {
                    **row_contract,
                    "prompt_route": route_contract,
                }
                if legacy_row_contract is not None:
                    legacy_row_contract = {
                        **legacy_row_contract,
                        "prompt_route": route_contract,
                    }
            if image_url_columns or offer_image_columns:
                row_contract = {
                    **row_contract,
                    "images": {
                        "urls": image_urls,
                        **({"source_labels": source_labels} if source_labels else {}),
                        "detail": str(self.task.gateway.get("image_detail", "auto")),
                    },
                }
                if legacy_row_contract is not None:
                    legacy_row_contract = {
                        **legacy_row_contract,
                        "images": {
                            "urls": image_urls,
                            **({"source_labels": source_labels} if source_labels else {}),
                            "detail": str(self.task.gateway.get("image_detail", "auto")),
                        },
                    }
            compatible_hashes = []
            if legacy_row_contract is not None:
                compatible_hashes.append(request_hash(prompt, legacy_row_contract))
            records.append(
                InputRecord(
                    record_key,
                    row_number,
                    fields,
                    prompt,
                    request_hash(prompt, row_contract),
                    action,
                    image_urls,
                    compatible_hashes,
                    image_source_labels=source_labels,
                    request_contracts=(
                        (row_contract, legacy_row_contract)
                        if legacy_row_contract is not None else (row_contract,)
                    ),
                )
            )
            records[-1].fields["__missing_required__"] = missing
        if create_snapshot:
            run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            snapshot_input(source_path, self.paths.snapshots, run_id)
        return sheet_name, records, headers

    @staticmethod
    def _image_urls(fields: dict[str, Any], columns: list[str]) -> list[str]:
        if not columns:
            return []
        lookup = {normalize_name(name): value for name, value in fields.items()}
        urls: list[str] = []
        for column in columns:
            value = stringify(lookup.get(normalize_name(column)))
            for line in value.splitlines():
                url = line.strip()
                if url and url not in {"0", "0.0"} and url not in urls:
                    urls.append(url)
        return urls

    @staticmethod
    def _offer_images(value: str, column: str, layout: str):
        offers = json.loads(value) if value else {}
        if not isinstance(offers, dict):
            raise ValueError("需要以 Offer ID 为键的 JSON 对象")
        for offer_id, evidence in offers.items():
            if not offer_id.isascii() or not offer_id.isdecimal():
                raise ValueError("Offer ID 必须为数字字符串")
            label = f"{column} Offer {offer_id}"
            if layout == "spec" and not isinstance(evidence, dict):
                raise ValueError("规格图需要以原始规格名为键")
            sources = evidence.items() if layout == "spec" else [("", evidence)]
            for spec, urls in sources:
                if not isinstance(urls, list) or any(
                    not isinstance(url, str) or not url.startswith(("http://", "https://"))
                    for url in urls
                ):
                    raise ValueError("图片需要使用 HTTP(S) URL 列表")
                for index, url in enumerate(urls, 1):
                    group_label = f"{label} 规格：{spec}" if spec else label
                    yield url, f"{group_label} 图片序号：{index}"

    @staticmethod
    def _select_prompt_route(
        selector_column: str,
        lookup: dict[str, Any],
        routes: dict[str, Any],
    ) -> tuple[Any | None, str, str | None]:
        route = stringify(lookup.get(normalize_name(selector_column)))
        if not route:
            return None, "", f"{selector_column}（提示词路由值为空）"
        if route not in routes:
            return None, route, f"{selector_column}={route}（未配置对应提示词）"
        return routes[route], route, None

    def dry_run(self, source_path: Path) -> dict[str, Any]:
        sheet, records, headers = self.prepare(source_path, create_snapshot=False)
        invalid_rows = [
            record.source_row
            for record in records
            if record.fields.get("__missing_required__")
        ]
        prompt_texts = list(self.task.prompt_routes.values()) or [self.task.prompt]
        placeholders = list(dict.fromkeys(
            placeholder
            for prompt_text in prompt_texts
            for placeholder in PromptTemplate(prompt_text).placeholders
        ))
        summary = {"task": self.task.name, "task_version": self.task.version, "batch_id": self.batch_id,
                "source": str(source_path), "sheet": sheet, "headers": headers,
                "records": len(records), "placeholders": placeholders,
                "input_invalid": len(invalid_rows), "input_invalid_rows": invalid_rows}
        if self.task.prompt_routes:
            summary["prompt_routing"] = {
                "selector_column": self.task.prompt_selector_column,
                "routes": list(self.task.prompt_routes),
            }
        return summary

    def run(
        self,
        source_path: Path,
        *,
        max_records: int | None = None,
        retry_failed: bool = False,
    ) -> dict[str, Any]:
        self.paths.root.mkdir(parents=True, exist_ok=True)
        sheet_name, records, _ = self.prepare(source_path, create_snapshot=True)
        self._write_manifest(source_path, sheet_name)
        store = StateStore(self.paths.state)
        try:
            pending: list[InputRecord] = []
            for record in records:
                old = store.get(record.record_key)
                if record.action == "auto" and self._matches_successful_request(record, old):
                    continue
                if (
                    old
                    and old["input_hash"] != record.input_hash
                    and old["input_hash"] in record.compatible_input_hashes
                    and store.migrate_input_hash(
                        record.record_key, old["input_hash"], record.input_hash
                    )
                ):
                    old = store.get(record.record_key)
                if record.action == "skip":
                    if not old or old["input_hash"] != record.input_hash:
                        store.stage(record, "skipped")
                    continue
                if record.action == "rerun" or self._should_run(
                    old, record.input_hash, retry_failed=retry_failed
                ):
                    pending.append(record)
            if max_records and max_records > 0:
                pending = pending[:max_records]
            maximum_rounds = max(int(self.task.execution.get("max_rounds", 1)), 1)
            retry_statuses = {
                str(status).strip()
                for status in self.task.execution.get(
                    "auto_retry_statuses", ["api_transient_failed"]
                )
                if str(status).strip()
            }
            round_delay = max(
                float(self.task.execution.get("round_retry_delay_seconds", 0)), 0.0
            )
            current = pending
            latest_results: dict[str, CallResult] = {}
            rounds_completed = 0
            interrupted = False
            for round_number in range(1, maximum_rounds + 1):
                if not current:
                    break
                print(
                    f"\n=== 第 {round_number}/{maximum_rounds} 轮："
                    f"待处理 {len(current)} 条 ==="
                )
                round_started = time.monotonic()
                round_results, round_interrupted = self._execute(
                    current,
                    store,
                    round_number=round_number,
                    maximum_rounds=maximum_rounds,
                )
                rounds_completed = round_number
                latest_results.update((item.record_key, item) for item in round_results)
                elapsed = time.monotonic() - round_started
                self._print_round_summary(
                    round_number,
                    round_results,
                    elapsed,
                    interrupted=round_interrupted,
                )
                all_records = self._refresh_results(store, source_path, sheet_name)
                if round_interrupted:
                    interrupted = True
                    break
                current = [
                    record
                    for record in current
                    if latest_results.get(record.record_key)
                    and latest_results[record.record_key].status in retry_statuses
                ]
                if current and round_number < maximum_rounds and round_delay:
                    print(
                        f"下一轮将重试 {len(current)} 条，"
                        f"等待 {round_delay:g} 秒……"
                    )
                    time.sleep(round_delay)
            all_records = self._refresh_results(store, source_path, sheet_name)
            selected_rows = {
                record.record_key for record in pending
            }
            final_selected = [
                record for record in all_records if record["record_key"] in selected_rows
            ]
            success_count = sum(
                1 for item in final_selected if item["status"] == "success"
            )
            failed_count = sum(
                1
                for item in final_selected
                if item["status"] not in {"success", "pending", "running"}
            )
            return {"task": self.task.name, "batch_id": self.batch_id, "total": len(records),
                    "selected": len(pending),
                    "success": success_count, "failed": failed_count,
                    "remaining": len(pending) - success_count - failed_count,
                    "rounds_completed": rounds_completed, "interrupted": interrupted,
                    "result": str(self.paths.result)}
        finally:
            store.close()

    @staticmethod
    def _matches_successful_request(record: InputRecord, old: dict[str, Any] | None) -> bool:
        if not old or old["status"] != "success" or not old.get("model"):
            return False
        return any(
            old["model"] != contract.get("model")
            and old["input_hash"] == request_hash(
                record.rendered_prompt, {**contract, "model": old["model"]}
            )
            for contract in record.request_contracts
        )

    @staticmethod
    def _should_run(
        old: dict[str, Any] | None,
        input_hash: str,
        *,
        retry_failed: bool = False,
    ) -> bool:
        if not old or old["input_hash"] != input_hash:
            return True
        if retry_failed and str(old["status"]).endswith("_failed"):
            return True
        return old["status"] in {"pending", "running", "api_transient_failed", "cancelled"}

    @staticmethod
    def _print_round_summary(
        round_number: int,
        results: list[CallResult],
        elapsed_seconds: float,
        *,
        interrupted: bool,
    ) -> None:
        counts = Counter(item.status for item in results)
        labels = {
            "success": "成功",
            "api_transient_failed": "接口瞬时失败",
            "api_permanent_failed": "接口永久失败",
            "validation_failed": "结果校验失败",
            "input_invalid": "输入无效",
            "cancelled": "已取消",
        }
        preferred_order = [
            "success",
            "api_transient_failed",
            "api_permanent_failed",
            "validation_failed",
            "input_invalid",
            "cancelled",
        ]
        parts = [
            f"{labels.get(status, status)} {counts[status]}"
            for status in preferred_order
            if counts[status]
        ]
        parts.extend(
            f"{status} {count}"
            for status, count in sorted(counts.items())
            if status not in preferred_order
        )
        if not parts:
            parts.append("完成 0")
        state = "（已中断）" if interrupted else ""
        print(
            f"--- 第 {round_number} 轮汇总{state}："
            f"{'，'.join(parts)}；耗时 {elapsed_seconds:.1f} 秒 ---"
        )

    def _execute(
        self,
        records: list[InputRecord],
        store: StateStore,
        *,
        round_number: int = 1,
        maximum_rounds: int = 1,
    ) -> tuple[list[CallResult], bool]:
        if not records:
            return [], False
        app = load_app_config(self.project_root / "configs" / "gateways.yaml", self.project_root / "configs" / "models.yaml")
        gateway_name = self.task.gateway.get("name", "tuzi_text")
        gateway_config = app.gateways[gateway_name]
        key_pool = self.task.gateway.get("key_pool")
        gateway = (
            TextKeyPool(gateway_config, key_pool)
            if key_pool is not None else TuziTextGateway(gateway_config)
        )
        limiter = StartLimiter(float(self.task.execution.get("request_start_interval_seconds", 0)))
        validator = load_validator(self.task.root, self.task.response.get("validator"))
        concurrency = max(int(self.task.execution.get("concurrency", 1)), 1)
        if isinstance(gateway, TextKeyPool):
            concurrency = min(concurrency, gateway.capacity)
        results: list[CallResult] = []
        saved: set[Future[CallResult]] = set()
        iterator = iter(records)
        active: dict[Future[CallResult], InputRecord] = {}
        pool = ThreadPoolExecutor(max_workers=concurrency)

        def submit_one(record: InputRecord) -> None:
            # Only records actually handed to the executor become running. This
            # preserves the previous state of records excluded by --max-records
            # or not yet reached when the user pauses the batch.
            store.stage(record, "running")
            future = pool.submit(
                self._call_one, record, gateway, gateway_config, limiter, validator
            )
            active[future] = record

        for _ in range(min(concurrency, len(records))):
            submit_one(next(iterator))

        interrupted = False
        try:
            while active:
                future = next(as_completed(active))
                result = future.result()
                store.save(result)
                self._write_raw(result)
                results.append(result)
                saved.add(future)
                active.pop(future)
                print(
                    f"[第 {round_number}/{maximum_rounds} 轮 "
                    f"{len(results)}/{len(records)}] "
                    f"{result.record_key}: {result.status}"
                )
                try:
                    submit_one(next(iterator))
                except StopIteration:
                    pass
        except KeyboardInterrupt:
            interrupted = True
            print("收到中断信号：停止提交新记录，等待当前调用结束并保存结果……")
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
            # Calls already in progress cannot be cancelled safely. Persist any
            # result that completed while shutdown was waiting.
            for future in list(active):
                if future in saved or future.cancelled() or not future.done():
                    continue
                result = future.result()
                store.save(result)
                self._write_raw(result)
                results.append(result)
                saved.add(future)
                print(
                    f"[第 {round_number}/{maximum_rounds} 轮 "
                    f"{len(results)}/{len(records)}] "
                    f"{result.record_key}: {result.status}"
                )
        return results, interrupted

    def _call_one(self, record, gateway, gateway_config, limiter, validator) -> CallResult:
        now = lambda: datetime.now().astimezone().isoformat(timespec="seconds")
        model = self.task.gateway["model"]
        raw_text = ""

        def make_result(status: str, **fields) -> CallResult:
            # 所有结果都经此处构造：原文、模型名、时间戳由工厂强制注入，
            # 各分支只声明差异字段，避免新增分支时漏传公共字段。
            fields["raw_text"] = raw_text
            fields["model"] = model
            fields["updated_at"] = now()
            return CallResult(record.record_key, record.source_row, record.input_hash, status, **fields)

        missing = record.fields.get("__missing_required__") or []
        if missing:
            return make_result("input_invalid", error_category="missing_required",
                               error_message=", ".join(missing))
        if validator and self.task.response.get("local_result"):
            try:
                local = validator.local_result(record.fields)
            except ValueError as exc:
                return make_result("input_invalid", error_category="invalid_upstream",
                                   error_message=str(exc)[:1000])
            if local is not None:
                return make_result("success", parsed=local, attempts=0)
        maximum = gateway_max_attempts(gateway_config)
        last_error: Exception | None = None
        for attempt in range(1, maximum + 1):
            raw_text = ""
            try:
                pooled = isinstance(gateway, TextKeyPool)
                if not pooled:
                    limiter.wait()
                raw_text, request_id, latency_ms, _ = gateway.call(
                    **({"api_mode": "responses"} if self.task.gateway.get("api_mode") == "responses" else {}),
                    **({"limiter": limiter} if pooled else {}),
                    prompt=record.rendered_prompt, model=model,
                    max_tokens=int(self.task.gateway.get("max_tokens", 1200)),
                    temperature=float(self.task.gateway.get("temperature", 0.1)),
                    image_urls=record.image_urls,
                    **({"image_source_labels": record.image_source_labels} if record.image_source_labels else {}),
                    image_detail=str(self.task.gateway.get("image_detail", "auto")),
                )
                parsed = parse_response(raw_text, self.task.response)
                if validator:
                    parsed = validator(record.fields, parsed)
                return make_result("success", parsed=parsed, request_id=request_id,
                                   latency_ms=latency_ms, attempts=attempt)
            except ValueError as exc:
                last_error = exc
                if attempt > int(self.task.execution.get("validation_retry_count", 0)):
                    return make_result("validation_failed", attempts=attempt,
                                       error_category="validation", error_message=str(exc)[:1000])
            except Exception as exc:
                last_error = exc
                retryable = (
                    type(exc).__name__ == "ChunkedEncodingError"
                    or is_retryable_error(type(exc).__name__, str(exc))
                )
                if not retryable or attempt >= maximum:
                    status = "api_transient_failed" if retryable else "api_permanent_failed"
                    return make_result(status, attempts=attempt, error_category=type(exc).__name__,
                                       error_message=str(exc)[:1000])
            retry_delay = float(self.task.execution.get("retry_delay_seconds", 3))
            time.sleep(retry_delay * attempt)
        raise RuntimeError(str(last_error))

    def _write_manifest(self, source_path: Path, sheet_name: str) -> None:
        self.paths.root.mkdir(parents=True, exist_ok=True)
        source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
        manifest = {"batch_id": self.batch_id, "task_name": self.task.name, "task_version": self.task.version,
                    "source_path": str(source_path.resolve()), "source_hash": source_hash, "sheet_name": sheet_name,
                    "updated_at": datetime.now().astimezone().isoformat(timespec="seconds")}
        self.paths.manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def _write_raw(self, result: CallResult) -> None:
        if not result.raw_text:
            return
        self.paths.raw_outputs.mkdir(parents=True, exist_ok=True)
        (self.paths.raw_outputs / f"{safe_name(result.record_key)}.txt").write_text(result.raw_text, encoding="utf-8")

    def _refresh_results(self, store, source_path: Path, sheet_name: str) -> list[dict[str, Any]]:
        """以当前 state 全量重建结果文件，每轮结束与全部跑完时各调用一次。"""
        all_records = store.all()
        output_fields = list(self.task.response.get("fields") or [])
        export_results(source_path, self.paths.result, sheet_name, all_records, output_fields)
        self._write_jsonl(all_records)
        return all_records

    def _write_jsonl(self, records: list[dict[str, Any]]) -> None:
        self.paths.results_jsonl.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in records), encoding="utf-8")
