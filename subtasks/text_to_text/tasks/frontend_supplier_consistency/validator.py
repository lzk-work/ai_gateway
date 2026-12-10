from ai_gateway.text_to_text.template import normalize_name, stringify


ENUMS = {
    "product_identity": ("SAME_MODEL", "SAME_TYPE_DIFFERENT_MODEL", "DIFFERENT_PRODUCT", "UNKNOWN"),
    "match_result": tuple("ABCDE"),
    "risk_level": ("LOW", "MEDIUM", "HIGH", "UNKNOWN"),
    "recommended_action": ("PASS", "REBIND_SUPPLIER_SKU", "ADJUST_PURCHASE_QUANTITY",
                           "ADJUST_MULTIPLE", "REVIEW_LISTING", "MANUAL_REVIEW", "BLOCK_FULFILLMENT"),
}
ATTRIBUTES = set("product_type appearance function model size color material quantity accessories brand compatibility".split())


def validate(source, parsed):
    arrays = ("issues", "internal_conflicts", "missing_information")
    expected = set(ENUMS) | set(arrays) | {
        "store", "platform_sku", "confidence", "walmart_product", "supplier_product",
        "attribute_results", "supplier_sku_match", "summary",
    }
    if parsed.keys() != expected:
        raise ValueError("审核结果顶层字段不符合约定")
    fields = {normalize_name(key): stringify(value) for key, value in source.items()}
    for key, column in (("store", "店铺"), ("platform_sku", "平台SKU")):
        if parsed[key] != fields.get(normalize_name(column)):
            raise ValueError(f"{key} 与输入不一致")
    for key, allowed in ENUMS.items():
        if parsed[key] not in allowed:
            raise ValueError(f"{key} 枚举值无效")
    if type(parsed["confidence"]) is not int or not 0 <= parsed["confidence"] <= 100:
        raise ValueError("confidence 必须为 0 至 100 的整数")
    if not isinstance(parsed["summary"], str) or not parsed["summary"].strip():
        raise ValueError("summary 必须为非空字符串")
    attributes = parsed["attribute_results"]
    if not isinstance(attributes, dict) or attributes.keys() != ATTRIBUTES or any(
        value not in ("MATCH", "MISMATCH", "UNKNOWN", "CONFLICT", "NOT_APPLICABLE")
        for value in attributes.values()
    ):
        raise ValueError("attribute_results 字段或状态无效")
    supplier = parsed["supplier_sku_match"]
    if not isinstance(supplier, dict) or supplier.keys() != {
        "status", "current_sku_id", "recommended_sku_id",
        "recommended_sku_spec", "recommended_purchase_quantity",
    } or supplier["status"] not in (
        "EXACT_MATCH", "ALTERNATIVE_MATCH", "QUANTITY_ADJUSTMENT",
        "MULTIPLE_ADJUSTMENTS", "NO_MATCH", "UNKNOWN",
    ):
        raise ValueError("supplier_sku_match 字段或状态无效")
    if any(not isinstance(parsed[key], list) for key in arrays):
        raise ValueError("审核明细必须为数组")
    return parsed
