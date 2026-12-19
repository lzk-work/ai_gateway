# Walmart 类目专项图片工作流

入口：`python subtasks/walmart_image_category/00_category_workflow.py --dry-run`

正式执行去掉 `--dry-run`，使用 `--once` 可只执行一轮。

## 参数位置

| 参数 | 文件 | 作用 |
| --- | --- | --- |
| `expected_image_plan_count` | `prompt_profiles.json` | 每 SKU 的候选副图方案数 |
| `image_selection.desired_count` | `prompt_profiles.json` | 每 SKU 实际成功副图目标，达到后停止补图 |
| `image_selection.image_type_order` | `prompt_profiles.json` | 类目自己的候选类型和优先级 |
| `workflow.text_reference_image_count` | `config.json` | 文本模型额外参考图数 |
| `workflow.sub_image_reference_count` | `config.json` | 副图生图额外参考图数 |
| `workflow.reference_image_columns` | `config.json`（可选） | 参考图源列顺序，默认副图参考1至副图参考10 |
| `image_provider` | `config.json` | 主图和副图生图网关 |
| `execution.gateway.name` | `stages/call_prompt_model/config.json` | 文本模型网关 |

主图每 SKU 一张。额外参考图数量不含原主图，范围为 0–10。当前 Pet Apparel 规划 6 张副图，目标 5 张；将对应类目 desired_count 调为 6 可生成全部候选。已有批次的路由快照会校验配置一致性，修改目标后应使用独立批次。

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
