# Walmart 类目专项图片工作流交接文档

更新时间 2026-12-21。适用模块为 `subtasks/walmart_image_category`。当前 21 份一级类目索引覆盖 6,503 个三级类目，版本均为 `261221_2`。

## 1. 任务定位

类目专项工作流已经建成。保留生产通用任务 `subtasks/walmart_image_prompt`，专项任务拥有独立配置、入口、输入和批次目录，继续复用 `src/ai_gateway` 的公共文本调用、图片客户端、异步轮询、重试以及 OSS 上传实现。

每行产品根据 Excel 的「一级类目」和「三级类目」匹配一个提示词套件。每个 SKU 对应一条文本任务和一条主图任务，副图方案由文本模型动态输出。

## 2. 新入口和文件位置

| 路径（相对于专项任务目录） | 功能 |
| --- | --- |
| `00_category_workflow.py` | 执行全部启用阶段及周期续跑 |
| `01_category_prompt_tasks.py` | 源数据校验、类目路由、模板渲染 |
| `02_category_text_model.py` | 文本模型调用、JSON 校验和结果保存 |
| `03b_category_main_images.py` | 主图入参构建、生成、查询和下载 |
| `03_category_sub_images.py` | 副图入参构建、生成、查询和下载 |
| `05b_category_main_upload.py` | 主图 OSS 上传 |
| `05_category_sub_upload.py` | 副图 OSS 上传 |
| `06_category_final_result.py` | 根据副图生成和上传结果汇总最终 Excel |
| `07_category_review.py` | 审核预览 |
| `99_category_stats.py` | 批次进度统计 |
| `category_workflow_common.py` | 配置加载、批次路径和阶段参数 |
| `category_routing.py` | 提示词套件、匹配规则及批次路由快照 |
| `category_stages.py` | 第01阶段任务构建和类目输出契约 |
| `category_final_image_result.py` | 最终结果及缺图统计 |
| `scripts/build_category_main_input.py` | 按类目生成主图入参 |
| `scripts/build_category_sub_input.py` | 按类目类型和参考图构建副图入参 |
| `scripts/list_category_text_models.py` | 查询当前配置的文本平台可用模型 |
| `scripts/category_execution_confirmation.py` | 执行前参数确认 |
| `scripts/statistics/category_batch_stats.py` | 统计实现 |

入口文件已与通用任务区分；原批次的阶段目录名、产物、checkpoint 协议保留，避免重命名影响续跑。

## 3. 参数归属

| 配置文件 | 参数 | 当前值及含义 |
| --- | --- | --- |
| `config.json` | `input.excel_path` | `input/batch_test_01_v2.xlsx` |
| 同上 | `input.sheet_name` | Sheet1 |
| 同上 | `workflow.text_reference_image_count` | 5，文本分析额外参考图 |
| 同上 | `workflow.sub_image_reference_count` | 5，实际副图生图额外参考图 |
| 同上 | `workflow.reference_image_columns` | 可选，自定义参考列顺序，默认副图参考1至副图参考10 |
| 同上 | `image_provider` | tuzi，主副图共用的生图平台，可配置为其他受支持平台 |
| 同上 | `execution.concurrency` / `image_concurrency` / `oss_concurrency` | 3 / 10 / 15 |
| 同上 | `image_generation.max_regenerations_per_image` | 3 |
| 同上 | `scheduler.interval_seconds` | 60 秒 |
| 同上 | `image_generation.desired_count` | 6，每 SKU 的副图成功目标 |
| 同上 | `image_generation.max_image_plan_count` | 10，模型方案候选上限 |
| `stages/call_prompt_model/config.json` | `execution.gateway.name` | tuzi_text，独立于生图平台 |
| 同上 | `execution.model` | gpt-6.1-terra，responses API |
| `stages/generate_main_image/config.json`、`stages/generate_sub_images/config.json` | `execution.model` | gpt-image-2.5-1k，1:1、1K，主副图可以分别设置 |

主图每 SKU 生成一张。文本模型从每类提示词中选择设计模板，返回 1–10 张候选。副图按 `image_number` 从小到大生成，实际目标取批次目标和有效候选数量中的较小值。靠前候选耗尽重试后，剩余候选可补位。调整批次目标后使用新批次。

参考图数量指原主图之外的额外参考图，合法范围 0–10。两项数量配置独立，旧的 BUZZ 专用命名和副图阶段冗余 `image_count` 已移除。

## 4. 类目与提示词资产

每份 `category_index/<一级类目>.json` 按三级类目名称保存 `directory` 和 `version`。对应的 `prompts/<一级类目>/<directory>/` 放置 `image_plan_prompt.txt` 和 `main_image_prompt.txt`。匹配时去除首尾空白并忽略大小写，可配置别名。当前未匹配时停止。

批量维护入口为 `08_category_prompt_update.py`，映射表为 `update_reports/category_mapping.xlsx`。脚本默认预演并生成报告。审批具体提示词变更后才启用写入。版本按每条路由累计更新，未发生变化的文件保留原版本。本次维护记录显示 6,503 个类目由 `261221_1` 升至 `261221_2`，另有 1 个源目录因缺少映射而跳过。

增加业务类目前，检查业务方附件的主副图角色、输出格式、全部占位符、候选编号和图片类型。提示词正文及相关配置受 AGENTS.md 的保护，必须先列明具体拟变更并取得用户批准；框架仅在运行时渲染用户已提供的占位符。文案优化属于独立任务。

## 5. Excel 入参和请求协议

输入包含 SKU、一级类目、三级类目、规格、标题、五点、描述、主图和可选的副图参考列。第01阶段按 Excel 列名或显式映射渲染已有占位符，并记录任务 ID、类目套件、提示词版本、路径和 SHA-256。元数据中的 `expected_image_plan_count=0` 表示按 1–10 个候选做动态校验。

- 文本模型接收渲染后的方案提示词、原主图和配置数量的额外参考图，按实际平台转换为 Responses 或 Chat Completions 请求。
- 主图接收命中类目的固定主图提示词和原主图，当前没有行字段渲染或额外参考图功能。
- 副图使用模型输出的每项生图指令及全局限制，构建各候选行。生图请求包含原主图及配置的额外参考图；额外链接去重并跳过空值。TUZI 使用多个 multipart input_reference 字段，MXAPI 适配层使用 reference_images 数组。
- 第02和第03阶段校验方案字段。各候选使用连续且唯一的 `image_number`、生图指令和 `english_selling_text` 构建副图请求。混合类目批次允许每个 SKU 返回不同的候选数量。
- 最终结果对多图参考列表取首张原主图链接，避免将列表字符串写入单图列。

## 6. 批次冻结和续跑

批次名取输入 Excel 文件名。首次第01阶段运行写入：

`batches/<批次名>/01_get_pic_prompt/prompt_profile_snapshot.json`

快照保存类目映射、别名、fallback 策略、模板路径与哈希、候选数量及目标数量。第01阶段正式重跑会校验快照一致性，路由或模板发生变化时停止；应通过总流程预检避免未完成校验时启动后续付费阶段。历史成功记录按 task_id 或对应 SKU 图片键跳过，异步任务保留平台 task_id 查询。

配置路径下的 `input/`、`batches/` 是业务数据和运行产物，按现有 Git 忽略规则管理。维护者不可随意删除 checkpoint 或历史结果。

## 7. 运行和验证命令

从项目根目录执行：

```powershell
python subtasks/walmart_image_category/00_category_workflow.py --dry-run
python subtasks/walmart_image_category/01_category_prompt_tasks.py --dry-run
python subtasks/walmart_image_category/99_category_stats.py
```

实际执行一轮使用 `python subtasks/walmart_image_category/00_category_workflow.py --once`；正式执行前确认网关、入参、数量、上传开关和批次目录。默认 scheduler 允许周期续跑。

## 8. 当前交接状态（2026-12-21）

当前批次 `batch_test_01_v2` 包含 213 个 SKU。提示词版本和 SHA-256 与当前路由快照一致。

| 项目 | 本地日志/预检结果 |
| --- | --- |
| 第02阶段有效结果 | 213 / 213 |
| 副图方案 | 188 个 SKU 返回 6 条，25 个返回 7 条 |
| 离线主图入参构建 | 213 条 |
| 离线副图入参构建 | 1,303 条候选 |

总配置的主图与副图 OSS 上传开关当前均为 false；若需交付 OSS URL，需业务确认开启两个上传阶段。上传关闭且最终结果生成开启时，不能依赖周期调度自动达标停止，应使用 --once 或显式调整开关。

主图 `03b` 和副图 `03` 都依赖 Git 跟踪的 `templates/sub_image_download_template.xlsx`。此前因该文件被删除而在构建入参时失败。模板已从 Git 恢复，两个阶段均通过离线构建验证。可复用第02阶段结果，从 `03b_category_main_images.py` 与 `03_category_sub_images.py` 续跑。此次离线验证未调用生图接口或写入批次目录。

## 9. 待关注

- 主图提示词的高分辨率要求与当前 1K 实际生图模型存在差异。需要结合平台支持情况和业务要求决定配置，提示词正文不可自行修改。
- Pet Apparel 的规格、描述与标题、五点已经通过真实 Excel 占位符渲染检查。主图仍只依赖原主图及固定提示词，涉及独立 SKU 规格和额外参考视角时需要单独评估。
- 参考图缺失情况下，图片请求可能低于配置的额外参考图数量；没有真实生图效果的再次验证。
- 独立启动后续阶段前，须确认工作区路由、版本和哈希与原批次快照一致。第01阶段正式重跑会执行此校验。
- 当前未执行完整自动化回归套件。已有真实批次的本地成功日志不等于已完成 OSS 上传或终验。

## 10. Git 记录

- `e895fa0` 新增 Walmart 类目专项图片工作流。
- `ba0b0a3` 整理图像工作流配置与文本任务模块（包含当前独立入口及通用参数命名）。
- `1e5d9bee` 统一 Walmart 生图编号协议与可变图片数量。
- `6fe33f22` 建立 21 份分区索引与 `261221_1` 版本基线。

本交接文件和模块 README 应随实际配置、阶段协议和验证结论同步维护。

