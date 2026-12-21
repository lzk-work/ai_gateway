"""Category prompt-suite routing for the Walmart category workflow.

Each suite owns its prompt files plus the number of image-plan candidates
(1..MAX_IMAGE_PLAN_COUNT) and the per-SKU successful target.  Image identity is
``image_number``; no category-level image-type catalog is assumed.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

MAX_IMAGE_PLAN_COUNT = 10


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
    desired_count: int
    version: str


@dataclass(frozen=True, slots=True)
class CategoryRouter:
    category_column: str
    unmatched_policy: str
    fallback_suite: str | None
    suites: dict[str, CategoryPromptSuite]
    category_to_suite: dict[str, str]
    aliases: dict[str, str]
    config_path: Path
    primary_category_column: str = "一级类目"

    def resolve(self, value: Any, primary_category: Any = None) -> CategoryPromptSuite:
        source = f"{normalize_category(primary_category)}/{normalize_category(value)}"
        canonical = self.aliases.get(source.casefold(), source)
        suite_name = self.category_to_suite.get(canonical.casefold())
        if suite_name is None:
            if self.unmatched_policy == "error":
                raise ValueError(f"未匹配类目: {source or '<空>'}")
            if not self.fallback_suite:
                raise ValueError("未配置 fallback_suite")
            suite_name = self.fallback_suite
        return self.suites[suite_name]

    def resolve_row(self, row: dict[str, Any]) -> CategoryPromptSuite:
        return self.resolve(row.get(self.category_column), row.get(self.primary_category_column))

    def prompt_for(self, category: Any, role: str) -> PromptAsset:
        suite = self.resolve(category)
        try:
            return suite.prompts[role]
        except KeyError as exc:
            raise ValueError(f"类目套件 {suite.name!r} 缺少提示词角色 {role!r}") from exc

    def unmatched(self, rows: Iterable[dict[str, Any]]) -> list[str]:
        values: set[str] = set()
        for row in rows:
            source = f"{normalize_category(row.get(self.primary_category_column))}/{normalize_category(row.get(self.category_column))}"
            canonical = self.aliases.get(source.casefold(), source)
            if canonical.casefold() not in self.category_to_suite:
                values.add(source or "<空>")
        return sorted(values)

    def counts(self, rows: Iterable[dict[str, Any]]) -> tuple[dict[str, int], int]:
        counts: dict[str, int] = {}
        unmatched_count = 0
        for row in rows:
            source = f"{normalize_category(row.get(self.primary_category_column))}/{normalize_category(row.get(self.category_column))}"
            canonical = self.aliases.get(source.casefold(), source)
            suite_name = self.category_to_suite.get(canonical.casefold())
            if suite_name is None:
                unmatched_count += 1
                if self.unmatched_policy == "error":
                    continue
                suite_name = self.fallback_suite
            if suite_name:
                counts[suite_name] = counts.get(suite_name, 0) + 1
        return counts, unmatched_count

    def snapshot_data(self) -> dict[str, Any]:
        return {
            "schema_version": 4,
            "category_column": self.category_column,
            "primary_category_column": self.primary_category_column,
            "unmatched_policy": self.unmatched_policy,
            "fallback_suite": self.fallback_suite,
            "aliases": dict(sorted(self.aliases.items())),
            "category_to_suite": dict(sorted(self.category_to_suite.items())),
            "suites": {
                name: {
                    "categories": list(suite.categories),
                    "expected_image_plan_count": suite.expected_image_plan_count,
                    "desired_count": suite.desired_count,
                    "version": suite.version,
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

    root = config_path.parent
    business = json.loads((root / "config.json").read_text(encoding="utf-8-sig"))
    generation = business.get("image_generation", {})
    if generation.get("max_image_plan_count") != MAX_IMAGE_PLAN_COUNT:
        raise ValueError("image_generation.max_image_plan_count 必须为 10")
    desired = generation.get("desired_count")
    if type(desired) is not int or not 1 <= desired <= MAX_IMAGE_PLAN_COUNT:
        raise ValueError("image_generation.desired_count 必须为 1..10 的整数")
    raw_suites = {}
    index_root = root / data.get("category_index_dir", "category_index")
    for index in sorted(index_root.glob("*.json")):
        routes = json.loads(index.read_text(encoding="utf-8-sig"))
        if not isinstance(routes, dict):
            raise ValueError(f"类目索引必须为对象: {index}")
        for category, route in routes.items():
            if not isinstance(route, dict):
                raise ValueError(f"类目索引须包含 directory 和 version: {index.name}: {category}")
            directory = route.get("directory")
            version = route.get("version")
            if not isinstance(version, str) or not version.strip():
                raise ValueError(f"类目版本缺失: {index.name}: {category}")
            if not isinstance(directory, str) or not directory or Path(directory).name != directory or directory in {".", ".."}:
                raise ValueError(f"无效类目目录: {index.name}: {category}")
            name = f"{index.stem}/{directory}"
            suite = raw_suites.setdefault(name, {
                "categories": [],
                "prompts": {
                    "image_plan": f"prompts/{index.stem}/{directory}/image_plan_prompt.txt",
                    "main_image": f"prompts/{index.stem}/{directory}/main_image_prompt.txt",
                },
                "expected_image_plan_count": 0,
                "desired_count": desired,
                "version": version,
            })
            if suite["version"] != version:
                raise ValueError(f"同一提示词目录版本不一致: {name}")
            suite["categories"].append(f"{index.stem}/{category}")
    if not isinstance(raw_suites, dict) or not raw_suites:
        raise ValueError("suites 必须是非空对象")
    if policy == "use_fallback" and fallback not in raw_suites:
        raise ValueError("fallback_suite 不存在")

    defaults = data.get("defaults", {})
    if not isinstance(defaults, dict):
        raise ValueError("defaults 必须是对象")
    for key in ("expected_image_plan_count", "desired_count"):
        if key in defaults and (type(defaults[key]) is not int or not 1 <= defaults[key] <= MAX_IMAGE_PLAN_COUNT):
            raise ValueError(f"defaults.{key} 必须是 1..{MAX_IMAGE_PLAN_COUNT} 的整数")
    if (
        "expected_image_plan_count" in defaults and "desired_count" in defaults
        and defaults["desired_count"] > defaults["expected_image_plan_count"]
    ):
        raise ValueError("defaults.desired_count 不能超过 defaults.expected_image_plan_count")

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
        expected_count = raw_suite.get("expected_image_plan_count", defaults.get("expected_image_plan_count"))
        if isinstance(expected_count, bool) or not isinstance(expected_count, int):
            raise ValueError(
                f"类目套件 {name!r} 的 expected_image_plan_count 必须是 1..{MAX_IMAGE_PLAN_COUNT} 的整数"
            )
        if not 0 <= expected_count <= MAX_IMAGE_PLAN_COUNT:
            raise ValueError(
                f"类目套件 {name!r} 的 expected_image_plan_count 必须在 1..{MAX_IMAGE_PLAN_COUNT} 之间"
            )
        desired_count = raw_suite.get("desired_count", defaults.get("desired_count"))
        if isinstance(desired_count, bool) or not isinstance(desired_count, int):
            raise ValueError(
                f"类目套件 {name!r} 的 desired_count 必须是 1..{expected_count} 的整数"
            )
        if not 1 <= desired_count <= (expected_count or MAX_IMAGE_PLAN_COUNT):
            raise ValueError(
                f"类目套件 {name!r} 的 desired_count 必须在 1..{expected_count} 之间"
            )
        suites[name] = CategoryPromptSuite(
            name=name,
            categories=categories,
            prompts=prompts,
            expected_image_plan_count=expected_count,
            desired_count=desired_count,
            version=raw_suite["version"],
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
        primary_category_column=str(data.get("primary_category_column") or "一级类目"),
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
