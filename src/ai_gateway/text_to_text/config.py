from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class TaskDefinition:
    name: str
    version: str
    root: Path
    data: dict[str, Any]
    prompt: str
    prompt_selector_column: str | None = None
    prompt_routes: dict[str, str] = field(default_factory=dict)

    @property
    def input(self) -> dict[str, Any]:
        return self.data.get("input", {})

    @property
    def gateway(self) -> dict[str, Any]:
        return self.data.get("gateway", {})

    @property
    def execution(self) -> dict[str, Any]:
        return self.data.get("execution", {})

    @property
    def response(self) -> dict[str, Any]:
        return self.data.get("response", {"type": "raw_text"})


def load_task(tasks_root: Path, name: str) -> TaskDefinition:
    root = tasks_root / name
    path = root / "task.json"
    if not path.exists():
        available = ", ".join(sorted(item.name for item in tasks_root.iterdir() if item.is_dir())) if tasks_root.exists() else "无"
        raise FileNotFoundError(f"任务不存在: {name}；可用任务: {available}")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    task = data.get("task", {})
    actual_name = str(task.get("name") or name)
    if actual_name != name:
        raise ValueError(f"任务目录名与 task.name 不一致: {name} != {actual_name}")
    prompt_config = data.get("prompt", {})
    template_name = prompt_config.get("template")
    route_config = prompt_config.get("templates")
    selector_column = str(prompt_config.get("selector_column") or "").strip()

    if route_config is not None:
        if template_name:
            raise ValueError("prompt.template 与 prompt.templates 不能同时配置")
        if not selector_column:
            raise ValueError("使用 prompt.templates 时必须配置 prompt.selector_column")
        if not isinstance(route_config, dict) or not route_config:
            raise ValueError("prompt.templates 必须是非空对象")
        prompt_routes: dict[str, str] = {}
        for raw_route, raw_path in route_config.items():
            route = str(raw_route).strip()
            if not route:
                raise ValueError("prompt.templates 包含空类目")
            if route in prompt_routes:
                raise ValueError(f"prompt.templates 类目重复: {route}")
            prompt_routes[route] = _read_prompt(root, raw_path)
        prompt = ""
    else:
        if selector_column:
            raise ValueError("prompt.selector_column 仅能与 prompt.templates 一起使用")
        prompt = _read_prompt(root, template_name or "logistics_v1.txt")
        prompt_routes = {}

    return TaskDefinition(
        actual_name,
        str(task.get("version") or "1.0.0"),
        root,
        data,
        prompt,
        selector_column or None,
        prompt_routes,
    )


def _read_prompt(root: Path, configured_path: Any) -> str:
    relative_path = str(configured_path or "").strip()
    if not relative_path:
        raise ValueError("提示词文件路径不能为空")
    task_root = root.resolve()
    prompt_path = (root / relative_path).resolve()
    if not prompt_path.is_relative_to(task_root):
        raise ValueError(f"提示词文件必须位于当前任务目录内: {relative_path}")
    if not prompt_path.is_file():
        raise FileNotFoundError(f"提示词文件不存在: {prompt_path}")
    # Prompt files are protected user assets. Preserve their content exactly;
    # trimming here would silently change the request sent to the gateway.
    return prompt_path.read_text(encoding="utf-8-sig")
