from ai_gateway.text_to_text.template import normalize_name, stringify


ATTRIBUTES = frozenset("""
requires_battery battery_in_shipment battery_installed battery_packed_separately
battery_shipped_alone battery_removable magnetic_component magnetic_attachment
magnetic_test_data liquid paste_or_gel spray_contents aerosol pressurized_container
empty_container powder gas chemical_product sharp_object flammable_liquid
flammable_solid corrosive
""".split())
DETAILS = frozenset("""
power_mode battery_configurations magnet_type magnetic_part magnetic_test_reading
liquid_type liquid_volume_ml sds_reference
""".split())


def require_keys(value, keys, name):
    if not isinstance(value, dict) or value.keys() != keys:
        raise ValueError(f"{name} 字段不符合约定")


def validate(source, parsed):
    expected = {
        "store", "platform_sku", "variant_status", "variant_note",
        "main_image_available", "attributes", "details", "review_items",
    }
    if "final_result" in parsed:
        expected.add("final_result")
        if not isinstance(parsed["final_result"], str) or not parsed["final_result"].strip():
            raise ValueError("final_result 必须为非空字符串")
    require_keys(parsed, expected, "结果")
    fields = {normalize_name(name): stringify(value) for name, value in source.items()}
    for key, column in (("store", "店铺"), ("platform_sku", "平台SKU")):
        if not isinstance(parsed[key], str) or parsed[key] != fields.get(normalize_name(column)):
            raise ValueError(f"{key} 与请求输入不一致")
    if parsed["variant_status"] not in ("confirmed", "unknown", "conflict"):
        raise ValueError("variant_status 无效")
    if parsed["variant_note"] is not None and not isinstance(parsed["variant_note"], str):
        raise ValueError("variant_note 必须为字符串或 null")
    image_available = parsed["main_image_available"]
    if type(image_available) is not bool:
        raise ValueError("main_image_available 必须为布尔值")

    def evidence_directions(items):
        if not isinstance(items, list):
            raise ValueError("evidence 必须为数组")
        directions = set()
        for item in items:
            require_keys(item, {"source", "locator", "excerpt", "supports"}, "证据")
            origins = ("货源规格", "1688标题", "1688产品信息", "平台主图")
            if item["source"] not in origins or (item["source"] == "平台主图" and not image_available):
                raise ValueError("证据来源无效")
            if item["locator"] is not None and not isinstance(item["locator"], str):
                raise ValueError("证据位置必须为字符串或 null")
            if not isinstance(item["excerpt"], str) or not item["excerpt"].strip():
                raise ValueError("证据摘录不得为空")
            if item["supports"] not in ("present", "absent", "clue"):
                raise ValueError("证据方向无效")
            directions.add(item["supports"])
        return directions

    require_keys(parsed["attributes"], ATTRIBUTES, "运输属性")
    for name, value in parsed["attributes"].items():
        require_keys(value, {"status", "evidence"}, name)
        status = value["status"]
        if status not in ("present", "absent", "unknown", "conflict"):
            raise ValueError(f"{name} 状态无效")
        directions = evidence_directions(value["evidence"])
        if (status in ("present", "absent") and status not in directions
                or status == "conflict" and not {"present", "absent"} <= directions):
            raise ValueError(f"{name} 缺少对应方向的证据")
    details = parsed["details"]
    require_keys(details, DETAILS, "详情")
    batteries = details["battery_configurations"]
    if not isinstance(batteries, list):
        raise ValueError("battery_configurations 必须为数组")
    for battery in batteries:
        require_keys(battery, {
            "model", "chemistry", "quantity", "voltage_v", "capacity_mah",
            "reported_energy_wh", "evidence",
        }, "电池配置")
        if not evidence_directions(battery["evidence"]):
            raise ValueError("电池配置缺少证据")
    reviews = parsed["review_items"]
    if not isinstance(reviews, list):
        raise ValueError("review_items 必须为数组")
    for item in reviews:
        require_keys(item, {"fields", "reason", "needed"}, "复核事项")
        if not isinstance(item["fields"], list) or any(
            not isinstance(field, str) or field not in ATTRIBUTES | {"variant_status"}
            for field in item["fields"]
        ):
            raise ValueError("复核事项引用了无效字段")
    return parsed
