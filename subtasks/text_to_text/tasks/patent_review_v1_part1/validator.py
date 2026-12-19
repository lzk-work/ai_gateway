from __future__ import annotations

from typing import Any


OK_FIELDS = [
    "sku", "status", "images_seen", "product", "conflicts",
    "copyright_class", "copyright_elements", "patent_signals", "route", "search_hints",
]
INPUT_ERROR_FIELDS = ["sku", "status", "reason"]
SIGNAL_KEYS = ["P1", "P2", "P3", "P4", "P5", "P0"]
PROXY_KEYS = ["P1", "P2", "P3", "P4", "P5"]
COPYRIGHT_CLASSES = {"C0", "C1", "C2", "C3"}
ROUTES = {"PASS", "DEEP_CHECK", "ART_REVIEW", "BLOCK"}


def _require_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}必须是非空字符串")
    return value.strip()


def _validate_input_error(source: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    if list(parsed) != INPUT_ERROR_FIELDS:
        raise ValueError("INPUT_ERROR响应必须且只能按顺序包含sku、status、reason")
    sku = _require_string(parsed["sku"], "sku")
    source_sku = str(source.get("SKU") or "").strip()
    if sku != source_sku:
        raise ValueError("返回SKU与输入SKU不一致")
    _require_string(parsed["reason"], "reason")
    return dict(parsed)


def _validate_signal(signal: dict[str, Any], key: str) -> None:
    if not isinstance(signal, dict) or list(signal) != ["hit", "evidence"]:
        raise ValueError(f"专利信号{key}必须且只能包含hit、evidence")
    if not isinstance(signal["hit"], bool):
        raise ValueError(f"专利信号{key}.hit必须是布尔值")
    evidence = signal["evidence"]
    if evidence is None:
        return
    if not isinstance(evidence, str):
        raise ValueError(f"专利信号{key}.evidence必须是字符串或null")


def _validate_copyright_element(element: dict[str, Any]) -> None:
    expected = ["image", "where", "what", "work", "owner"]
    if not isinstance(element, dict) or list(element) != expected:
        raise ValueError("copyright_elements每项必须按顺序包含image、where、what、work、owner")
    if not isinstance(element["image"], int) or isinstance(element["image"], bool) or element["image"] < 1:
        raise ValueError("copyright_elements.image必须是正整数（图片序号）")
    _require_string(element["where"], "copyright_elements.where")
    _require_string(element["what"], "copyright_elements.what")
    for key in ("work", "owner"):
        value = element[key]
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"copyright_elements.{key}必须是非空字符串或null")


def validate(source: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
    status = parsed.get("status")
    if status == "INPUT_ERROR":
        return _validate_input_error(source, parsed)
    if status != "OK":
        raise ValueError("status只能为OK或INPUT_ERROR")
    if list(parsed) != OK_FIELDS:
        raise ValueError("OK响应字段名称或顺序不符合提示词要求")

    source_sku = str(source.get("SKU") or "").strip()
    if _require_string(parsed["sku"], "sku") != source_sku:
        raise ValueError("返回SKU与输入SKU不一致")
    images_seen = parsed["images_seen"]
    if not isinstance(images_seen, int) or isinstance(images_seen, bool) or images_seen < 1:
        raise ValueError("images_seen必须是大于等于1的整数（0张图应返回INPUT_ERROR）")
    _require_string(parsed["product"], "product")
    if not isinstance(parsed["conflicts"], list):
        raise ValueError("conflicts必须是数组")
    if parsed["copyright_class"] not in COPYRIGHT_CLASSES:
        raise ValueError("copyright_class只能是C0、C1、C2、C3")

    elements = parsed["copyright_elements"]
    if not isinstance(elements, list):
        raise ValueError("copyright_elements必须是数组")
    for element in elements:
        _validate_copyright_element(element)
    if parsed["copyright_class"] in {"C2", "C3"} and not elements:
        raise ValueError("C2、C3必须在copyright_elements写明具体图片位置与元素")
    if parsed["copyright_class"] == "C3":
        for element in elements:
            if not element["work"] or not element["owner"]:
                raise ValueError("C3必须在copyright_elements写明work和owner")

    signals = parsed["patent_signals"]
    if not isinstance(signals, dict) or list(signals) != SIGNAL_KEYS:
        raise ValueError("patent_signals必须按顺序包含P1、P2、P3、P4、P5、P0")
    for key in SIGNAL_KEYS:
        _validate_signal(signals[key], key)
    proxy_hit = any(signals[key]["hit"] for key in PROXY_KEYS)
    if signals["P0"]["hit"] and proxy_hit:
        raise ValueError("P0通用品与P1到P5互斥")
    for key in PROXY_KEYS:
        if signals[key]["hit"] and not signals[key]["evidence"]:
            raise ValueError(f"专利信号{key}.hit为true时必须给出evidence")

    route = parsed["route"]
    if route not in ROUTES:
        raise ValueError("route只能是PASS、DEEP_CHECK、ART_REVIEW、BLOCK")
    expected_route = "PASS"
    if parsed["copyright_class"] == "C3":
        expected_route = "BLOCK"
    elif proxy_hit:
        expected_route = "DEEP_CHECK"
    elif parsed["copyright_class"] == "C2":
        expected_route = "ART_REVIEW"
    if route != expected_route:
        raise ValueError(f"route与信号不一致，应为{expected_route}")

    hints = parsed["search_hints"]
    if not isinstance(hints, list):
        raise ValueError("search_hints必须是数组")
    if route != "DEEP_CHECK" and hints:
        raise ValueError("route不是DEEP_CHECK时search_hints必须为空数组")
    if route == "DEEP_CHECK" and not (3 <= len(hints) <= 6):
        raise ValueError("DEEP_CHECK时search_hints必须包含3到6组检索词")
    return parsed
