from ai_gateway.text_to_text.template import normalize_name, stringify


def validate(source, parsed):
    fields = {normalize_name(name): stringify(value) for name, value in source.items()}
    for key, column in (("store", "店铺"), ("platform_sku", "平台SKU")):
        if parsed.get(key) != fields.get(normalize_name(column)):
            raise ValueError(f"{key} 与输入不一致")
    for key in ("modified_title", "modified_description", "summary"):
        if not isinstance(parsed.get(key), str):
            raise ValueError(f"{key} 必须为字符串")
    for key in ("modified_key_features", "changed_fields"):
        items = parsed.get(key)
        if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
            raise ValueError(f"{key} 必须为字符串数组")
    for key in ("change_details", "residual_issues", "new_conflicts"):
        if not isinstance(parsed.get(key), list):
            raise ValueError(f"{key} 必须为数组")
    changed = parsed["changed_fields"]
    if len(set(changed)) != len(changed) or set(changed) - {"title", "key_features", "description"}:
        raise ValueError("changed_fields 无效")
    result = parsed.get("repair_result")
    coverage = parsed.get("instruction_coverage")
    review = parsed.get("manual_review_required")
    if result not in ("SUCCESS", "PARTIAL", "NO_CHANGE", "REVIEW_REQUIRED", "FAILED"):
        raise ValueError("repair_result 无效")
    if coverage not in ("COMPLETE", "PARTIAL", "NOT_COMPLETED") or type(review) is not bool:
        raise ValueError("覆盖状态或人工复核标志无效")
    if result == "SUCCESS" and (coverage != "COMPLETE" or review):
        raise ValueError("SUCCESS 要求完整执行且无需人工复核")
    if result == "FAILED" and (
        coverage != "NOT_COMPLETED" or not review or changed
        or parsed["change_details"] or parsed["summary"] != "图片问题"
    ):
        raise ValueError("FAILED 要求标记图片问题、未完成及人工复核，且无修改记录")
    if result == "REVIEW_REQUIRED" and not review or result == "NO_CHANGE" and changed:
        raise ValueError("修复结果与复核标志或修改字段不一致")
    return parsed
