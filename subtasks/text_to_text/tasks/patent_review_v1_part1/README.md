# 专利审核 part1 任务

Walmart 美国站上架前的知识产权初筛（不检索）。依据文字与图片判断产品本体是否带有可能受美国专利或版权保护的具体信号，并给出分流结论：PASS / DEEP_CHECK / ART_REVIEW / BLOCK。

提示词来自桌面 `专利审核/提示词/专利v1_part1.txt`，已逐字复制为 `prompt.txt`，未经修改。part2 提示词到位后另建独立任务，不影响本任务。

## 入参表头

模板：`input/专利审核part1入参.xlsx`（首行为表头，用户填入数据后运行）。

| 列 | 是否必填 | 说明 |
|---|---|---|
| SKU | 必填 | 空值直接标记 `input_invalid` |
| 标题 | 选填 | 对应提示词 Product Title |
| 五点 | 选填 | 对应提示词 Bullet Points |
| 描述 | 选填 | 对应提示词 Description |
| 1688标题 | 选填 | 对应提示词 1688 Title |
| 货源规格 | 选填 | 对应提示词 1688 属性与详情文字 |
| 主图url | 必填 | 空值直接标记 `input_invalid`；第 1 张图 |
| 副图url1 ~ 副图url6 | 选填 | 其余图片，按列顺序上传 |

每个图片单元格可放一个链接，也可每行一个链接放多个；重复链接自动去重。

## 输出

JSON 响应，顶层字段：`sku`、`status`、`images_seen`、`product`、`conflicts`、`copyright_class`、`copyright_elements`、`patent_signals`、`route`、`search_hints`、`reason`。其中 `status` 为 `OK` 或 `INPUT_ERROR`，后者只返回 `sku`、`status`、`reason`。

`validator.py` 校验：字段顺序、SKU 一致、图片张数、版权分类、专利信号完整性与互斥、`route` 与信号一致性、检索词组数量。校验失败进入 `validation_failed`，按配置自动重试。

## 预检与运行

```powershell
python .\subtasks\text_to_text\run.py --task patent_review_v1_part1 --dry-run
# 开始处理
python .\subtasks\text_to_text\run.py --task patent_review_v1_part1
# 本批续跑
python .\subtasks\text_to_text\run.py --task patent_review_v1_part1 --latest
# 本批次失败重试
python .\subtasks\text_to_text\run.py --task patent_review_v1_part1 --latest --retry-failed
```

续跑：`--latest` 或 `--batch-id <批次ID>`；重试全部失败记录：追加 `--retry-failed`。

提示词为受保护资产，未经明确批准不得修改 `patent_review_part1.txt`。
