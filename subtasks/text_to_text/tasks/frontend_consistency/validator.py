from ai_gateway.text_to_text.template import normalize_name, stringify


def validate(source, parsed):
    expected = {"store", "sku", "overall_result", "summary",
                "image_observations", "issues", "insufficient_checks"}
    if parsed.keys() != expected:
        raise ValueError("前台一致性结果字段不符合约定")
    fields = {normalize_name(key): stringify(value) for key, value in source.items()}
    for key, column in (("store", "店铺"), ("sku", "SKU")):
        if not isinstance(parsed[key], str) or parsed[key] != fields.get(normalize_name(column)):
            raise ValueError(f"{key} 与输入不一致")
    if parsed["overall_result"] not in ("PASS", "MINOR_ISSUE", "REVIEW_REQUIRED", "HOLD"):
        raise ValueError("overall_result 无效")
    if not isinstance(parsed["summary"], str) or not parsed["summary"].strip():
        raise ValueError("summary 必须为非空字符串")
    for key in ("image_observations", "issues", "insufficient_checks"):
        if not isinstance(parsed[key], list) or any(not isinstance(item, dict) for item in parsed[key]):
            raise ValueError(f"{key} 必须为对象数组")
    return parsed
