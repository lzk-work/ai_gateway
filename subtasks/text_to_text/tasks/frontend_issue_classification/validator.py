import json
from ai_gateway.text_to_text.response import parse_response

COLUMNS = ["产品规格冲突","文案数量与图片数量冲突","文案表达与图片表达冲突","文案内部冲突","图片内部冲突","普通文案质量问题","关键属性信息不足"]
FIELDS = set(["store","sku","overall_result","summary","conflict_attributes","confirmed_count","suspected_count","repair_difficulty","urgency","recommended_actions","repair_summary"])


def upstream(source):
    data = parse_response(source["模型返回文本"], {"type": "json"})
    if data.get("store") != str(source["店铺"]).strip() or data.get("sku") != str(source["SKU"]).strip():
        raise ValueError("上游店铺或 SKU 与入参不一致")
    if data.get("overall_result") not in {"PASS", "HOLD", "REVIEW_REQUIRED", "MINOR_ISSUE"}:
        raise ValueError("上游审核结论无效")
    if not isinstance(data.get("summary"), str):
        raise ValueError("上游 summary 无效")
    return data


def local_result(source):
    old = upstream(source)
    if old["overall_result"] != "PASS":
        return None
    return validate(source, {
        **{key: old[key] for key in ("store", "sku", "overall_result", "summary")},
        "issue_columns": {f"C{i:02}": [] for i in range(1, 8)},
        "conflict_attributes": [], "confirmed_count": 0, "suspected_count": 0,
        "repair_difficulty": "NOT_APPLICABLE", "urgency": "NONE",
        "recommended_actions": ["NO_ACTION"], "repair_summary": "",
    })


def validate(source, parsed):
    old = upstream(source)
    if parsed.keys() != FIELDS | {"issue_columns"}:
        raise ValueError("分类 JSON 字段不符合约定")
    for key in ("store", "sku", "overall_result", "summary"):
        if parsed[key] != old[key]:
            raise ValueError(f"{key} 必须保留原值")
    categories = parsed["issue_columns"]
    if not isinstance(categories, dict) or categories.keys() != {f"C{i:02}" for i in range(1, 8)}:
        raise ValueError("缺少七类问题字段")
    rendered = {}
    for i, column in enumerate(COLUMNS, 1):
        items = categories[f"C{i:02}"]
        if not isinstance(items, list):
            raise ValueError(f"C{i:02} 必须是数组")
        lines = []
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("detail"), str):
                raise ValueError("问题明细格式无效")
            if i == 7:
                if item.get("issue_id") is not None or item.get("status") != "insufficient_information":
                    raise ValueError("C07 证据状态无效")
                lines.append(f"【信息不足】{item['detail']}")
            else:
                status = {"confirmed_conflict": "确认", "suspected_conflict": "疑似"}.get(item.get("status"))
                if not status or item.get("severity") not in ("P0", "P1", "P2") or not item.get("issue_id"):
                    raise ValueError("问题编号、证据状态或严重程度无效")
                lines.append(f"【{status}｜{item['severity']}】{item['detail']}（{item['issue_id']}）")
        rendered[column] = "\n".join(lines) or None
    return {**parsed, **rendered, "分类返回JSON": json.dumps(parsed, ensure_ascii=False),
            "模型返回文本": source["模型返回文本"]}
