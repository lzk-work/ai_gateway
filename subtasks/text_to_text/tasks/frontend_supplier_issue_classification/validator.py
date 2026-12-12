from ai_gateway.text_to_text.template import normalize_name, stringify


CATEGORIES = {f"S{i:02d}" for i in range(1, 10)}
ARRAYS = {"W01", "unclassified_review", "general_notes"}


def validate(source, parsed):
    expected = ARRAYS | {"store", "platform_sku", "classification_status", "issue_columns"}
    if parsed.keys() != expected:
        raise ValueError("分类结果字段不符合约定")
    fields = {normalize_name(key): stringify(value) for key, value in source.items()}
    for key, column in (("store", "店铺"), ("platform_sku", "平台SKU")):
        if parsed[key] != fields.get(normalize_name(column)):
            raise ValueError(f"{key} 与输入不一致")
    if parsed["classification_status"] not in ("CLASSIFIED", "PARTIAL", "UNUSABLE_INPUT"):
        raise ValueError("classification_status 无效")
    categories = parsed["issue_columns"]
    if not isinstance(categories, dict) or categories.keys() != CATEGORIES:
        raise ValueError("issue_columns 必须包含 S01 至 S09")
    arrays = {**categories, **{key: parsed[key] for key in ARRAYS}}
    for key, items in arrays.items():
        item_type = str if key == "general_notes" else dict
        if not isinstance(items, list) or any(not isinstance(item, item_type) for item in items):
            raise ValueError(f"{key} 的数组格式不正确")
    if parsed["classification_status"] == "UNUSABLE_INPUT" and (
        any(categories.values()) or parsed["W01"]
    ):
        raise ValueError("不可用输入不得产生分类问题")
    return {**parsed, **categories}
