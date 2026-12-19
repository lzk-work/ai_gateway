# 前台货源一致性入参

在 PyCharm 运行 `get_data/supplier_spec_export.py`。连接参数取同目录的本地 TOML，脚本默认预取 200 个店铺 SKU。将 `ROW_LIMIT` 改为 `None` 可导出全量。成功后生成 `get_data/output/前台货源一致性入参.xlsx` 和同名复核 CSV。输出文件已存在时脚本会停止。

线上先按店铺和平台 SKU 选定导出范围，再通过商品 ID 读取全部关联货源。规格匹配和文件生成在本地完成。

每个店铺和平台 SKU 对应一行，按不同 Offer ID 判定是否多货源。固定 19 列。

| 字段 | JSON 形状 |
| --- | --- |
| 1688规格信息 | `{"856399793354":{"规格型号":["30g;原木色;竹木"]}}` |
| 1688规格图片 | `{"856399793354":{"30g;原木色;竹木":["https://example.com/spec.jpg"]}}` |
| 1688货源1_图片、1688货源2_图片、1688货源3_图片 | `{"856399793354":["https://example.com/goods.jpg"]}` |

规格信息取各 Offer 的 `skuProps[].value[].name` 原文。反向匹配确认后，保留所有命中规格各自的图片链接。每个 Offer 均保留商品图，单货源最多 4 张，多货源每个 Offer 最多 3 张。没有图片的单元格写 `{}`。第四个及后续 Offer 的商品图同列放在 `1688货源3_图片`，按 Offer ID 提取。读取任务按图片类型标上列名、Offer ID 和适用的规格名，再提交图片附件。

沃尔玛文案按店铺、平台 SKU 和 Item ID 关联 `walmart_data.today_sellable_walmart_display`。标题、描述和五点分别取 `front_title`、`front_product_details` 和 `front_long_description`。

货源规格列按 Offer 展示原始规格。括号包裹的多个组件分别匹配，各组件末尾的 `||整数` 记录为数量。匹配状态、解析后的组件规格和数量可在复核 CSV 查看。图片的 Offer 归属由图片附件标签及图片列 JSON 提供。

包装信息按 Offer 和绑定规格输出。完整匹配时只导出长、宽、高、重量和体积。未完整匹配时只列出最多四个实际规格组合，优先展示与绑定规格精确重合项较多的组合。完整规格名清单仍由 `1688规格信息` 提供。

Excel 单元格超过 32767 字符时停止导出并报告 SKU 和字段。原有提示词使用货源规格和图片来源标签核对图片归属，完整规格名清单保存在输入文件。

导出后预览：

```powershell
python .\subtasks\text_to_text\run.py --task frontend_supplier_consistency --input ".\subtasks\text_to_text\tasks\frontend_supplier_consistency\get_data\output\前台货源一致性入参.xlsx" --dry-run
```
