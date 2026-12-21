# Walmart 类目专项图片工作流交接文档

## 最新变更：一级类目分区与动态候选

以下协议优先于本文旧版历史说明。Excel 必须包含「一级类目」「三级类目」，一级类目使用索引文件名（Animals、Beauty、Fashion），三级类目为产品类型。映射分区位于 `subtasks/walmart_image_category/category_index/`。提示词目录统一为 `prompts/<一级类目>/<产品目录>/`，按约定读取主图及副图模板。现有四套模板已迁移并验证 SHA-256 不变。

生成数量统一由 `config.json` 的 `image_generation.desired_count` 控制，当前 5 张，候选上限 10 张。每款产品在三级类目提示词内部由 AI 自主选择设计模板，返回 1–10 条连续编号的方案即可。实际副图目标为较小者：批次目标、模型实际有效候选数。候选 0 或超过 10 张拒绝。候选数 0 是阶段01元数据中的动态校验标记，不表示生成零张。其他共享文本任务仍保留其固定数量校验。

模拟测试已验证两个类目分别返回3和8张候选，在目标5张的同批次中产生11条候选行和8张实际目标，主图各一条。当前配置指向的历史测试 Excel 只有「类目」列，须提供新的两级类目输入后才能运行。历史批次不自动迁移。

更新时间：2026-12-19。适用模块：`subtasks/walmart_image_category`。

## 1. 任务定位

类目专项工作流已经建成。保留生产通用任务 `subtasks/walmart_image_prompt`，专项任务拥有独立配置、入口、输入和批次目录，继续复用 `src/ai_gateway` 的公共文本调用、图片客户端、异步轮询、重试以及 OSS 上传实现。

每行产品根据 Excel 的「类目」匹配一个提示词套件。每套包含副图方案提示词和主图固定提示词。一个 SKU 对应一条文本任务和一条主图任务，副图方案由文本模型动态输出。不同类目可以拥有不同图片类型。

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
| `config.json` | `input.excel_path` | `input/pet_apparel-test.xlsx` |
| 同上 | `input.sheet_name` | Sheet1 |
| 同上 | `workflow.text_reference_image_count` | 5，文本分析额外参考图 |
| 同上 | `workflow.sub_image_reference_count` | 5，实际副图生图额外参考图 |
| 同上 | `workflow.reference_image_columns` | 可选，自定义参考列顺序，默认副图参考1至副图参考10 |
| 同上 | `image_provider` | tuzi，主副图共用的生图平台，可配置为其他受支持平台 |
| 同上 | `execution.concurrency` / `image_concurrency` / `oss_concurrency` | 3 / 10 / 15 |
| 同上 | `image_generation.max_regenerations_per_image` | 6 |
| 同上 | `scheduler.interval_seconds` | 600 秒 |
| `prompt_profiles.json` 对应套件 | `expected_image_plan_count` | 6，文本模型应输出的候选数量 |
| 同上 | `image_selection.desired_count` | 5，成功生成副图的每 SKU 目标 |
| 同上 | `image_selection.image_type_order` | 类目各自的副图类型顺序 |
| `stages/call_prompt_model/config.json` | `execution.gateway.name` | tuzi_text，独立于生图平台 |
| 同上 | `execution.model` | gpt-6.1-terra，responses API |
| `stages/generate_main_image/config.json`、`stages/generate_sub_images/config.json` | `execution.model` | gpt-image-2.5-1k，1:1、1K，主副图可以分别设置 |

主图每 SKU 生成一张。副图默认六个候选、五张成功目标，第六个候选在前面失败时补位。若要生成六张副图，调整对应套件的 `desired_count` 为 6，并使用新批次；候选数量须与业务模板输出契约一致。

参考图数量指原主图之外的额外参考图，合法范围 0–10。两项数量配置独立，旧的 BUZZ 专用命名和副图阶段冗余 `image_count` 已移除。

## 4. 类目与提示词资产

| 类目 | 套件键 | 候选数 / 成功目标 |
| --- | --- | --- |
| False Nails | false_nails | 6 / 5 |
| Hot-Air Brushes | hot_air_brushes | 6 / 5 |
| Christmas Socks | christmas_socks | 6 / 5 |
| Pet Apparel | pet_apparel | 6 / 5 |

每个类目存放在 `prompts/<suite>/` 下，文件名为 `image_plan_prompt.txt` 和 `main_image_prompt.txt`。路由配置采用 `suites`、`categories`、`prompts` 结构，角色分别为 `image_plan` 和 `main_image`。

配置的类目列为「类目」，匹配时去除首尾空白并忽略大小写，可配置 aliases。目前 unmatched_policy=error，fallback_suite=null，未匹配直接停止。

增加业务类目前，检查业务方附件的主副图角色、输出格式、全部占位符、候选编号和图片类型。提示词正文及相关配置受 AGENTS.md 的保护，必须先列明具体拟变更并取得用户批准；框架仅在运行时渲染用户已提供的占位符。文案优化属于独立任务。

## 5. Excel 入参和请求协议

Pet Apparel 当前入参包含 SKU、类目、规格、标题、五点、描述、主图和多列副图参考。第01阶段将模板中已有的占位符按 Excel 列名或显式映射替换，配置支持通用新增字段。每条任务保留原始 SKU、task_id、source_category、prompt_suite、模板路径和 SHA-256，下一阶段元数据还包含候选数、类型顺序和目标数。

- 文本模型接收渲染后的方案提示词、原主图和配置数量的额外参考图，按实际平台转换为 Responses 或 Chat Completions 请求。
- 主图接收命中类目的固定主图提示词和原主图，当前没有行字段渲染或额外参考图功能。
- 副图使用模型输出的每项生图指令及全局限制，构建各候选行。生图请求包含原主图及配置的额外参考图；额外链接去重并跳过空值。TUZI 使用多个 multipart input_reference 字段，MXAPI 适配层使用 reference_images 数组。
- 第02阶段校验 JSON 和候选数，第03阶段进一步校验每个候选的编号、类型顺序和非空生图指令。编号连续从 1 开始，现有最终结果协议最多六个副图位置。
- 最终结果对多图参考列表取首张原主图链接，避免将列表字符串写入单图列。

多类目批次当前要求候选数和成功目标数一致；不同图片类型可以分别路由。共享生图引擎仍使用一份批次级排序，类型部分重叠而优先级不同的混合批次需要额外验证。数量不一致的类目应分批次运行。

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

## 8. 当前交接状态（2026-12-19）

当前 Pet Apparel 批次 `pet_apparel-test`，源文件 50 个唯一 SKU。

| 项目 | 本地日志/预检结果 |
| --- | --- |
| 类目匹配 | 50 / 50，无未匹配 |
| 第02阶段有效结果 | 50 / 50 |
| 主图成功 | 50 / 50 |
| 副图候选 | 300 |
| 副图成功 | 250，50 个 SKU 全部达到目标 |
| 副图实际待补 | 0 |
| 副图 OSS 上传 | 0 / 250，待上传 250 |
| 最终副图结果表 | 0 个 SKU 达标 |

总配置的主图与副图 OSS 上传开关当前均为 false；若需交付 OSS URL，需业务确认开启两个上传阶段。上传关闭且最终结果生成开启时，不能依赖周期调度自动达标停止，应使用 --once 或显式调整开关。

2026-12-18 曾以 50 个真实入参模拟 50 条文本请求、50 条主图请求及 300 条副图候选请求；TUZI multipart 中每张额外参考图均有独立字段，模拟未调用外部 API。当时额外参考图配置为 4，当前已改为 5。12月19日重命名和参数整理后，全流程 dry-run 通过，能够读取既有成功记录。未再次执行真实生图请求。

## 9. 待关注

- 主图提示词的高分辨率要求与当前 1K 实际生图模型存在差异。需要结合平台支持情况和业务要求决定配置，提示词正文不可自行修改。
- Pet Apparel 的规格、描述与标题、五点已经通过真实 Excel 占位符渲染检查。主图仍只依赖原主图及固定提示词，涉及独立 SKU 规格和额外参考视角时需要单独评估。
- 参考图缺失情况下，图片请求可能低于配置的额外参考图数量；没有真实生图效果的再次验证。
- 混合类目不同排序及不同候选/目标数量的完整运行能力、历史快照对后续阶段独立启动的防护仍需专项回归。
- 当前未执行完整自动化回归套件。已有真实批次的本地成功日志不等于已完成 OSS 上传或终验。

## 10. Git 记录

- `e895fa0` 新增 Walmart 类目专项图片工作流。
- `ba0b0a3` 整理图像工作流配置与文本任务模块（包含当前独立入口及通用参数命名）。

本交接文件和模块 README 应随实际配置、阶段协议和验证结论同步维护。

