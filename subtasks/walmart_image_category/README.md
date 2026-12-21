# Walmart 类目专项图片工作流

入口：`python subtasks/walmart_image_category/00_category_workflow.py --dry-run`

正式执行去掉 `--dry-run`，使用 `--once` 可只执行一轮。

## 参数位置

| 参数 | 文件 | 作用 |
| --- | --- | --- |
| `image_generation.desired_count` | `config.json` | 当前批次每 SKU 成功副图目标，默认 5 |
| `image_generation.max_image_plan_count` | `config.json` | 候选副图上限 10 |
| `workflow.text_reference_image_count` | `config.json` | 文本模型额外参考图数 |
| `workflow.sub_image_reference_count` | `config.json` | 副图生图额外参考图数 |
| `workflow.reference_image_columns` | `config.json`（可选） | 参考图源列顺序，默认副图参考1至副图参考10 |
| `image_provider` | `config.json` | 主图和副图生图网关 |
| `execution.gateway.name` | `stages/call_prompt_model/config.json` | 文本模型网关 |

主图每 SKU 一张。额外参考图数量不含原主图，范围为 0–10。AI 根据三级类目提示词内部的模板自行规划 1–10 张副图。实际目标为有效候选数与批次 desired_count 的较小值；图片以连续编号定位和排序。已有批次的路由快照会校验有效配置一致性，修改有效目标后应使用独立批次。

## 类目分区

Excel 必须包含「一级类目」和「三级类目」。一级类目填写索引文件名（不含 .json），三级类目填写索引中的产品类别名称。

| 一级类目值 | 三级类目示例 | 路由文件 |
| --- | --- | --- |
| Beauty | False Nails、Hot-Air Brushes | category_index/Beauty.json |
| Animals | Pet Apparel | category_index/Animals.json |
| Fashion | Christmas Socks | category_index/Fashion.json |

每个索引文件维护三级类目名称、提示词目录和版本。例如 `Animals.json` 中的 Pet Apparel：

```json
{
  "Pet Apparel": {
    "directory": "pet_apparel",
    "version": "261221_1"
  }
}
```

模板路径由约定派生：`prompts/<一级类目>/<目录名>/image_plan_prompt.txt` 和 `main_image_prompt.txt`。每个类目的版本独立维护，更新提示词时同步更新对应版本。任务记录使用 `prompt_version`，批次快照记录套件版本及模板哈希。

截至 2026-12-21，已注册 21 个一级类目、6503 个三级类目，初始版本统一为 `261221_1`。缺少文件的 438 个三级类目暂未注册。

增加三级类目时，只需要在对应一级类目索引添加映射，并存放两份经审核的提示词。没有单独数量配置；文本模型在副图模板内部自主决定方案。

## 独立入口

| 脚本 | 用途 |
| --- | --- |
| `00_category_workflow.py` | 全流程 |
| `01_category_prompt_tasks.py` | 类目提示词任务 |
| `02_category_text_model.py` | 文本模型 |
| `03b_category_main_images.py` | 主图生成及下载 |
| `03_category_sub_images.py` | 副图生成及下载 |
| `05b_category_main_upload.py` | 主图上传 |
| `05_category_sub_upload.py` | 副图上传 |
| `06_category_final_result.py` | 最终结果 |
| `07_category_review.py` | 审核预览 |
| `99_category_stats.py` | 批次统计 |
| `scripts/list_category_text_models.py` | 查询当前文本网关模型 |

批次产物、checkpoint 和输入位置延续原有协议。
