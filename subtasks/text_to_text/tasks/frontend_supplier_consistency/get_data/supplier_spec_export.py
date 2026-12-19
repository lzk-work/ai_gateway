"""Standalone read-only export. Install: python -m pip install psycopg[binary] openpyxl.
Set PGHOST, PGPORT, PGDATABASE, PGUSER and PGSSLROOTCERT (CA PEM).
Set the database password in the local TOML file.
"""
import csv
import json
import re
import tomllib
import unicodedata
from difflib import SequenceMatcher
from itertools import chain, groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

# PyCharm 直接运行配置。None 表示不限店铺或行数。
OUTPUT_PATH = Path(__file__).resolve().parents[1] / "get_data"/ "output" / "前台货源一致性入参.xlsx"
CONNECTION_CONFIG = Path(__file__).resolve().with_name("supplier_spec_export.toml")
STORE_IDS = None  # 例：["10003228983", "10003234388"]
ROW_LIMIT = None  # 按店铺 SKU 抽样；正式全量时设为 None
SELF_TEST_ONLY = False

GOODS_COLUMNS = tuple(f"1688货源{i}_图片" for i in range(1, 4))
HEADERS = (
    "店铺", "平台SKU", "来源", "是否多货源", "货源链接", "货源规格", "Item ID",
    "沃尔玛标题", "沃尔玛描述", "沃尔玛五点", "沃尔玛主图", "1688标题",
    "1688规格信息", "1688属性信息", "1688包装信息", "1688规格图片", *GOODS_COLUMNS,
)
QUERY = """
WITH selected AS MATERIALIZED (
    SELECT d.product_id, d.item_id, d.front_title, d.front_product_details,
           d.front_long_description, d.image_url_1 AS front_image
    FROM walmart_data.today_sellable_walmart_display d
    WHERE (%(stores)s::text[] IS NULL OR d.store_id=ANY(%(stores)s::text[]))
      AND EXISTS (
          SELECT 1
          FROM walmart_data.product_supplier_links s
          WHERE s.product_id=d.product_id AND s.offer_id_1688 IS NOT NULL
      )
    ORDER BY d.store_id, d.sku
    LIMIT %(limit)s::integer
)
SELECT s.store_id, s.store_name, s.sku, d.item_id, s.source_origin, s.source_url,
       s.spec, s.specifications, s.image_urls, s.title_1688, s.attributes, s.package_info,
       s.product_sku, s.bundle_quantity, s.source_quantity, s.offer_id_1688,
       s.supplier_source_id, s.historical_listing_id,
       d.front_title, d.front_product_details, d.front_long_description, d.front_image
FROM selected d
JOIN walmart_data.product_supplier_links s ON s.product_id=d.product_id
WHERE s.offer_id_1688 IS NOT NULL
ORDER BY s.store_id, s.sku, s.offer_id_1688, s.product_sku,
         s.supplier_source_id, s.historical_listing_id, s.source_url
"""


def normalized(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).casefold()


def parts(value):
    return [normalized(p) for p in re.split(r"\|\||>", str(value or "")) if normalized(p)]


def parse_components(value):
    raw = str(value or "").strip()
    groups = []
    depth = 0
    start = 0
    for index, char in enumerate(raw):
        if char in "(（":
            if depth == 0:
                start = index + 1
            depth += 1
        elif char in ")）" and depth:
            depth -= 1
            if depth == 0:
                groups.append(raw[start:index])
        elif depth == 0 and not char.isspace():
            groups = []
            break
    if depth or not groups or (len(groups) == 1 and not re.search(r"\|\|\s*[0-9]+\s*$", groups[0])):
        groups = [raw]
    parsed = []
    for group in groups:
        quantity = re.search(r"\|\|\s*([0-9]+)\s*$", group)
        spec = group[:quantity.start()].strip() if quantity else group.strip()
        parsed.append((spec, int(quantity[1]) if quantity else None))
    return parsed


def links(values, limit=None):
    if not isinstance(values, list):
        return []
    result = dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip().startswith(("https://", "http://")))
    return list(result)[:limit]


def match(spec, data):
    if not spec or not isinstance(data, dict):
        return "缺规格", {}, []
    groups = [
        (g.get("prop"), [v for v in g.get("value", []) if isinstance(v, dict) and normalized(v.get("name"))])
        for g in data.get("skuProps", []) if isinstance(g, dict)
    ]
    groups = [(name, values) for name, values in groups if values]
    if not groups:
        return "缺规格属性", {}, []
    wanted = parts(spec)
    full = normalized(spec)
    confirmed = []
    if len(groups) == 1:
        name, values = groups[0]
        found = [v for v in values if normalized(v["name"]) == full]
        if len(found) == 1:
            confirmed = [(name, found[0])]
    elif len(wanted) == len(groups):
        for name, values in groups:
            found = [v for v in values if normalized(v["name"]) in wanted]
            if len(found) != 1:
                break
            confirmed.append((name, found[0]))
        if len(confirmed) != len(groups) or sorted(normalized(v["name"]) for _, v in confirmed) != sorted(wanted):
            confirmed = []
        combinations = data.get("skuInfoMap")
        if confirmed and isinstance(combinations, dict) and combinations:
            expected = sorted(normalized(v["name"]) for _, v in confirmed)
            if not any(sorted(parts(v.get("specAttrs") or key) if isinstance(v, dict) else parts(key)) == expected
                       for key, v in combinations.items()):
                confirmed = []
    if confirmed:
        images = {}
        for _, value in confirmed:
            urls = links([value.get("imageUrl")])
            if urls:
                name = value["name"]
                images[name] = links(images.get(name, []) + urls)
        labels = [f"{name}={v['name']}" for name, v in confirmed]
        return "确认" if images else "匹配无图", images, labels

    names = {str(v["name"]) for _, group in groups for v in group}
    options = [(name, SequenceMatcher(None, full, normalized(name)).ratio()) for name in names]
    options.sort(key=lambda x: (-x[1], x[0]))
    return "待确认", {}, [{"规格": n, "相似度": round(s, 3)} for n, s in options[:3]]


def stringify(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def safe_cell(value):
    value = stringify(value)
    return "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def connection_settings(path):
    with path.open("rb") as handle:
        settings = tomllib.load(handle)["database"]
    for field in ("host", "user", "password", "sslrootcert"):
        if not str(settings.get(field, "")).strip():
            raise ValueError(f"请填写 {path.name} 中的 database.{field}")
    cert = Path(settings["sslrootcert"]).expanduser()
    if not cert.is_absolute():
        cert = path.parent / cert
    if not cert.is_file():
        raise FileNotFoundError(f"找不到 CA PEM 文件：{cert}")
    if settings.get("dbname") != "zlx":
        raise ValueError("database.dbname 必须为 zlx")
    return {
        "host": settings["host"], "port": settings.get("port", 5432), "dbname": settings["dbname"],
        "user": settings["user"], "password": settings["password"], "sslrootcert": str(cert),
    }


def select_package(spec, package_info):
    wanted = sorted(
        normalized(part)
        for part in re.split(r"\|\||>|，|(?<!\d),|,(?!\d)", str(spec or ""))
        if normalized(part)
    )
    measurements = ("length", "width", "height", "weight", "volume")
    matches = []
    candidates = {}
    records = package_info if isinstance(package_info, list) else [package_info]
    for record in records:
        if not isinstance(record, dict):
            continue
        names = tuple(
            str(value).strip()
            for key, value in sorted(record.items())
            if re.fullmatch(r"sku\d+", key, re.IGNORECASE) and isinstance(value, str) and value.strip()
        )
        if not names:
            continue
        actual = sorted(normalized(name) for name in names)
        if wanted and actual == wanted:
            package = {key: record[key] for key in measurements if record.get(key) not in (None, "")}
            if package and package not in matches:
                matches.append(package)
        candidates.setdefault(names, len(set(wanted).intersection(actual)))
    if matches:
        return {"状态": "完整匹配", "包装": matches}
    if any(wanted and sorted(map(normalized, names)) == wanted for names in candidates):
        return {"状态": "规格完整匹配，缺包装参数"}
    ranked = sorted(candidates, key=candidates.get, reverse=True)
    return {"状态": "未匹配到完整规格", "参考规格": ranked[:4]}


def group_supplier_rows(rows, diagnostics):
    first = rows[0]
    offers = {}
    for row in rows:
        offer_id = str(row["offer_id_1688"])
        offer = offers.setdefault(offer_id, {
            "row": row, "variants": [], "names": {}, "spec_images": {}, "goods_images": [], "packages": {},
        })
        data = row["specifications"]
        if isinstance(data, dict):
            for group in data.get("skuProps", []) or []:
                if not isinstance(group, dict):
                    continue
                names = offer["names"].setdefault(group.get("prop") or "", {})
                names.update(dict.fromkeys(
                    value["name"] for value in group.get("value", []) or []
                    if isinstance(value, dict) and isinstance(value.get("name"), str)
                ))
        offer["goods_images"] = links(offer["goods_images"] + links(row["image_urls"]))
        raw_spec = row["spec"] or ""
        if raw_spec and raw_spec not in offer["variants"]:
            offer["variants"].append(raw_spec)
        for component_spec, quantity in parse_components(raw_spec):
            status, images, evidence = match(component_spec, data)
            if component_spec not in offer["packages"]:
                offer["packages"][component_spec] = select_package(component_spec, row["package_info"])
            for name, urls in images.items():
                previous = offer["spec_images"].get(name, [])
                offer["spec_images"][name] = links(previous + urls)
            diagnostics.writerow(map(safe_cell, (
                *(row[k] for k in ("store_id", "sku", "product_sku", "offer_id_1688",
                                   "supplier_source_id", "historical_listing_id", "spec")),
                component_spec, quantity, status, evidence,
            )))

    def offer_values(field):
        return {offer_id: offer["row"][field] for offer_id, offer in offers.items()}

    goods_columns = [{}, {}, {}]
    spec_images = {}
    spec_names = {}
    variants = []
    multiple = len(offers) > 1
    for index, (offer_id, offer) in enumerate(offers.items()):
        spec_names[offer_id] = {prop: list(names) for prop, names in offer["names"].items()}
        variants.extend(f"Offer {offer_id}：{spec}" for spec in offer["variants"])
        if offer["spec_images"]:
            spec_images[offer_id] = offer["spec_images"]
        if offer["goods_images"]:
            slot = min(index, len(goods_columns) - 1)
            goods_columns[slot][offer_id] = offer["goods_images"][:3 if multiple else 4]
    sources = " / ".join(sorted({
        {"sku_mgmt": "SKU 管理", "historical_listings": "历史上架"}.get(row["source_origin"], "")
        for row in rows
    } - {""}))
    return (
        first["store_name"], first["sku"], sources, "是" if multiple else "否",
        offer_values("source_url"), "\n".join(variants), first["item_id"], first["front_title"],
        first["front_product_details"], first["front_long_description"], first["front_image"],
        offer_values("title_1688"), spec_names, offer_values("attributes"),
        {offer_id: offer["packages"] for offer_id, offer in offers.items()},
        spec_images, *goods_columns,
    )



def main():
    if SELF_TEST_ONLY:
        data = {"skuProps": [
            {"prop": "颜色", "value": [{"name": "红光（橙光）", "imageUrl": "https://a.example/red"}]},
            {"prop": "插头", "value": [{"name": "美规", "imageUrl": "https://a.example/plug"}]},
        ], "skuInfoMap": {"红光（橙光）>美规": {}}}
        assert match("红光（橙光）||美规", data)[1] == {
            "红光（橙光）": ["https://a.example/red"], "美规": ["https://a.example/plug"],
        }
        assert match("红光（橙光）||欧规", data)[1] == {}
        packages = [
            {"sku1": color, "sku2": size, "weight": "60", "extra": "不输出"}
            for color in ("黑色", "蓝色", "白色", "粉色", "红色")
            for size in ("60*30cm", "23*20cm")
        ]
        assert select_package("黑色，23*20cm", packages) == {
            "状态": "完整匹配", "包装": [{"weight": "60"}],
        }
        references = select_package("墨绿，23*20cm", packages)
        assert references == {
            "状态": "未匹配到完整规格",
            "参考规格": [(color, "23*20cm") for color in ("黑色", "蓝色", "白色", "粉色")],
        }
        assert parse_components("FT-254【果冻胶款】||1") == [("FT-254【果冻胶款】", 1)]
        assert parse_components("（透明||打孔镜小号13*17||1）（单独挂钩【304不锈钢】||1）(加对应白盒||1)") == [
            ("透明||打孔镜小号13*17", 1), ("单独挂钩【304不锈钢】", 1), ("加对应白盒", 1),
        ]
        assert parse_components("红光（橙光）||美规") == [("红光（橙光）||美规", None)]
        assert parse_components("(内含（括号）||2)") == [("内含（括号）", 2)]
        assert len(HEADERS) == 19
        print("Self-test passed")
        return
    if ROW_LIMIT is not None and (type(ROW_LIMIT) is not int or ROW_LIMIT < 1):
        raise ValueError("ROW_LIMIT 必须为正整数或 None")
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    import psycopg
    from psycopg.rows import dict_row
    output_path = Path(OUTPUT_PATH)
    review = output_path.with_name(output_path.stem + "_复核.csv")
    if output_path.exists() or review.exists():
        raise FileExistsError("输出已存在，请修改 OUTPUT_PATH 或移走旧文件")
    count = 0
    started = perf_counter()
    print("正在查询线上在售货源…", flush=True)
    with psycopg.connect(**connection_settings(CONNECTION_CONFIG), sslmode="verify-full",
                         options="-c default_transaction_read_only=on", row_factory=dict_row) as conn:
        if conn.execute("SELECT current_database() AS name").fetchone()["name"] != "zlx":
            raise RuntimeError("请连接 zlx")
        with conn.cursor(name="supplier_export") as cursor:
            cursor.execute(QUERY, {"stores": STORE_IDS, "limit": ROW_LIMIT})
            first = next(cursor, None)
            if first is None:
                print("当前范围没有在售的 1688 货源。")
                return
            print(f"已收到首批数据，用时 {perf_counter() - started:.1f} 秒", flush=True)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=output_path.parent) as staging_dir:
                staging = Path(staging_dir)
                book = Workbook(write_only=True)
                sheet = book.create_sheet("Sheet1")
                sheet.append(HEADERS)
                try:
                    with (staging / review.name).open("x", encoding="utf-8-sig", newline="") as audit:
                        diagnostics = csv.writer(audit)
                        diagnostics.writerow(("店铺ID", "SKU", "商品SKU", "Offer ID", "SKU货源ID", "历史上架ID",
                                              "原规格", "组件规格", "组件数量", "结果", "命中属性或候选"))
                        for (_, sku), rows in groupby(chain((first,), cursor), lambda row: (row["store_id"], row["sku"])):
                            cells = []
                            for header, value in zip(HEADERS, group_supplier_rows(list(rows), diagnostics), strict=True):
                                content = str(stringify(value))
                                if len(content.encode("utf-16-le")) // 2 > 32767:
                                    raise ValueError(f"{sku} 的 {header} 超过 Excel 单元格字符上限 32767")
                                cell = WriteOnlyCell(sheet, value=content)
                                cell.data_type = "s"
                                cells.append(cell)
                            sheet.append(cells)
                            count += 1
                            if count % 1000 == 0:
                                print(f"已处理 {count} 个店铺 SKU，用时 {perf_counter() - started:.1f} 秒", flush=True)
                    book.save(staging / output_path.name)
                finally:
                    if not sheet.closed:
                        sheet.close()
                    book.close()
                (staging / output_path.name).rename(output_path)
                (staging / review.name).rename(review)
    print(f"已导出 {count} 个店铺 SKU，总用时 {perf_counter() - started:.1f} 秒")


if __name__ == "__main__":
    main()
