"""Category prompt-suite routing for the isolated Walmart category workflow.

The router is intentionally local to ``walmart_image_category`` so the stable
``walmart_image_prompt`` workflow and shared gateway modules keep their current
behaviour.  It reads user-managed prompt files but never creates or edits them.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True, slots=True)
class PromptAsset:
    role: str
    path: Path
    sha256: str
    text: str


@dataclass(frozen=True, slots=True)
class CategoryPromptSuite:
    name: str
    categories: tuple[str, ...]
    prompts: dict[str, PromptAsset]
    expected_image_plan_count: int
    image_type_order: tuple[str, ...]
    desired_count: int


@dataclass(frozen=True, slots=True)
class CategoryRouter:
    category_column: str
    unmatched_policy: str
    fallback_suite: str | None
    suites: dict[str, CategoryPromptSuite]
    category_to_suite: dict[str, str]
    aliases: dict[str, str]
    config_path: Path

    def resolve(self, value: Any) -> CategoryPromptSuite:
        source = normalize_category(value)
        canonical = self.aliases.get(source.casefold(), source)
        suite_name = self.category_to_suite.get(canonical.casefold())
        if suite_name is None:
            if self.unmatched_policy == "error":
                raise ValueError(f"未匹配类目: {source or '<空>'}")
            if not self.fallback_suite:
                raise ValueError("未配置 fallback_suite")
            suite_name = self.fallback_suite
        return self.suites[suite_name]

    def prompt_for(self, category: Any, role: str) -> PromptAsset:
        suite = self.resolve(category)
        try:
            return suite.prompts[role]
        except KeyError as exc:
            raise ValueError(f"类目套件 {suite.name!r} 缺少提示词角色 {role!r}") from exc

    def unmatched(self, rows: Iterable[dict[str, Any]]) -> list[str]:
        values: set[str] = set()
        for row in rows:
            source = normalize_category(row.get(self.category_column))
            canonical = self.aliases.get(source.casefold(), source)
            if canonical.casefold() not in self.category_to_suite:
                values.add(source or "<空>")
        return sorted(values)

    def counts(self, rows: Iterable[dict[str, Any]]) -> tuple[dict[str, int], int]:
        counts = {name: 0 for name in self.suites}
        unmatched_count = 0
        for row in rows:
            source = normalize_category(row.get(self.category_column))
            canonical = self.aliases.get(source.casefold(), source)
            suite_name = self.category_to_suite.get(canonical.casefold())
            if suite_name is None:
                unmatched_count += 1
                if self.unmatched_policy == "error":
                    continue
                suite_name = self.fallback_suite
            if suite_name:
                counts[suite_name] += 1
        return counts, unmatched_count

    def snapshot_data(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "category_column": self.category_column,
            "unmatched_policy": self.unmatched_policy,
            "fallback_suite": self.fallback_suite,
            "aliases": dict(sorted(self.aliases.items())),
            "category_to_suite": dict(sorted(self.category_to_suite.items())),
            "suites": {
                name: {
                    "categories": list(suite.categories),
                    "expected_image_plan_count": suite.expected_image_plan_count,
                    "image_selection": {
                        "image_type_order": list(suite.image_type_order),
                        "desired_count": suite.desired_count,
                    },
                    "prompts": {
                        role: {
                            "path": relative_display(asset.path, self.config_path.parent),
                            "sha256": asset.sha256,
                        }
                        for role, asset in sorted(suite.prompts.items())
                    },
                }
                for name, suite in sorted(self.suites.items())
            },
        }


def load_router(path: str | Path, *, required_roles: Iterable[str] = ()) -> CategoryRouter:
    config_path = Path(path).resolve()
    data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    category_column = str(data.get("category_column") or "").strip()
    policy = str(data.get("unmatched_policy") or "error").strip()
    fallback = str(data.get("fallback_suite") or "").strip() or None
    if not category_column:
        raise ValueError("category_column 不能为空")
    if policy not in {"error", "use_fallback"}:
        raise ValueError("unmatched_policy 只能是 error 或 use_fallback")

    raw_suites = data.get("suites")
    if not isinstance(raw_suites, dict) or not raw_suites:
        raise ValueError("suites 必须是非空对象")
    if policy == "use_fallback" and fallback not in raw_suites:
        raise ValueError("fallback_suite 不存在")

    suites: dict[str, CategoryPromptSuite] = {}
    category_to_suite: dict[str, str] = {}
    required = set(required_roles)
    for raw_name, raw_suite in raw_suites.items():
        name = str(raw_name).strip()
        if not name or not isinstance(raw_suite, dict):
            raise ValueError("每个类目套件必须具有非空名称和对象配置")
        categories = tuple(normalize_category(item) for item in raw_suite.get("categories", []))
        if not categories or any(not item for item in categories):
            raise ValueError(f"类目套件 {name!r} 必须配置非空 categories")
        for category in categories:
            key = category.casefold()
            previous = category_to_suite.get(key)
            if previous:
                raise ValueError(f"类目 {category!r} 同时属于 {previous!r} 和 {name!r}")
            category_to_suite[key] = name

        raw_prompts = raw_suite.get("prompts")
        if not isinstance(raw_prompts, dict):
            raise ValueError(f"类目套件 {name!r} 的 prompts 必须是对象")
        missing_roles = sorted(required - set(raw_prompts))
        if missing_roles:
            raise ValueError(f"类目套件 {name!r} 缺少提示词角色: {', '.join(missing_roles)}")
        prompts: dict[str, PromptAsset] = {}
        for raw_role, raw_prompt_path in raw_prompts.items():
            role = str(raw_role).strip()
            relative_path = str(raw_prompt_path or "").strip()
            prompt_path = (config_path.parent / relative_path).resolve()
            if not role or not relative_path:
                raise ValueError(f"类目套件 {name!r} 存在空提示词角色或路径")
            if not prompt_path.is_file():
                raise FileNotFoundError(f"提示词文件不存在: {prompt_path}")
            content = prompt_path.read_bytes()
            prompts[role] = PromptAsset(
                role=role,
                path=prompt_path,
                sha256=hashlib.sha256(content).hexdigest(),
                text=content.decode("utf-8-sig"),
            )
        expected_count = int(raw_suite.get("expected_image_plan_count") or 0)
        image_selection = raw_suite.get("image_selection") or {}
        image_type_order = tuple(
            str(item).strip()
            for item in image_selection.get("image_type_order", [])
            if str(item).strip()
        )
        desired_count = int(image_selection.get("desired_count") or 0)
        if expected_count <= 0:
            raise ValueError(f"类目套件 {name!r} 的 expected_image_plan_count 必须大于 0")
        if len(image_type_order) != expected_count or len(set(image_type_order)) != len(image_type_order):
            raise ValueError(
                f"类目套件 {name!r} 的 image_type_order 必须包含 "
                f"{expected_count} 个不重复类型"
            )
        if desired_count <= 0 or desired_count > expected_count:
            raise ValueError(
                f"类目套件 {name!r} 的 desired_count 必须在 1..{expected_count} 之间"
            )
        suites[name] = CategoryPromptSuite(
            name=name,
            categories=categories,
            prompts=prompts,
            expected_image_plan_count=expected_count,
            image_type_order=image_type_order,
            desired_count=desired_count,
        )

    aliases = load_aliases(data.get("aliases", {}), category_to_suite)
    return CategoryRouter(
        category_column=category_column,
        unmatched_policy=policy,
        fallback_suite=fallback,
        suites=suites,
        category_to_suite=category_to_suite,
        aliases=aliases,
        config_path=config_path,
    )


def freeze_or_validate(router: CategoryRouter, snapshot_path: str | Path) -> dict[str, Any]:
    path = Path(snapshot_path)
    current = router.snapshot_data()
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8-sig"))
        comparable = {key: value for key, value in saved.items() if key != "created_at"}
        if comparable != current:
            raise RuntimeError("类目路由或提示词哈希已变化，请使用新批次")
        return saved
    saved = {**current, "created_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return saved


def load_aliases(raw: Any, category_to_suite: dict[str, str]) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError("aliases 必须是对象")
    aliases: dict[str, str] = {}
    for raw_alias, raw_canonical in raw.items():
        alias = normalize_category(raw_alias)
        canonical = normalize_category(raw_canonical)
        if not alias or not canonical:
            raise ValueError("类目别名和目标不能为空")
        if alias.casefold() in category_to_suite:
            raise ValueError(f"类目别名与正式类目重复: {alias}")
        if canonical.casefold() not in category_to_suite:
            raise ValueError(f"类目别名目标未配置: {canonical}")
        aliases[alias.casefold()] = canonical
    return aliases


def normalize_category(value: Any) -> str:
    return "" if value is None else str(value).strip()


def relative_display(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(path)
