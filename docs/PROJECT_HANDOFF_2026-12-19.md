# AI Gateway 项目交接说明

更新日期 2026-12-21。类目路由和版本管理基线为 `6fe33f22`，本次交接覆盖后续提示词版本及批次验证。运行中的业务数据由各机器独立保存。

## 1. 项目范围

项目统一管理模型 API 调用、批量商品处理、图片生成、结果校验、状态保存、下载和 OSS 上传。业务入口与公共引擎分层，平台通过配置选择。

| 工作流 | 输入及处理 | 交付 |
| --- | --- | --- |
| walmart_image_prompt | SKU、标题、五点、主图及参考副图；文字模型策划副图，固定模板生成主图 | 新主图、目标数量副图、OSS 链接和审核表 |
| walmart_image_category | 增加类目字段，每行匹配一套专项主图与副图方案模板 | 类目专项图片及审核表 |
| walmart_image_replication | SKU、标题、五点、描述、主图及对应原副图；直接渲染模板 | 按实际参考图数量复刻的图片 |
| walmart_image_replace | 店铺、来源 SKU、结果 SKU、已有图片及补图资料 | 保留原主图、补足新副图及三份报告，供外部 Walmart API 项目处理 |
| text_to_text | 每行 Excel 数据及可选图片，按任务配置渲染独立请求 | 批次结果 Excel、原始模型输出及状态 |

## 2. 部署与配置

建议使用 Python 3.11 或更新版本。普通项目声明支持 Python 3.10 及以上，供应商数据库提取工具使用 Python 3.11 的 tomllib。

```powershell
python -m pip install -r requirements.txt
python -m pip install -e .
python -m pip install "XlsxWriter>=3.2.5"
```

数据库提取工具另外需要 psycopg，可按需安装 `python -m pip install "psycopg[binary]"`。

复制 `configs/local.env.example` 为本机 `configs/local.env`，依据各网关实际的 api_key_env 填写凭据。现有示例中的 GPTZZZ_API_KEY 名称需按当前配置改为 GPTZZZ_API_KEY_LZK。示例里的旧 Walmart 店铺凭据仅供历史参考，当前图片替换流程无需这些凭据。以下是当前网关配置：

| 网关名 | 用途 | Base URL | 密钥环境变量 |
| --- | --- | --- | --- |
| gptzzz | 文本和多模态 | https://gptzzz.ai | GPTZZZ_API_KEY_LZK |
| gptzzz_cn | GPTZZZ 国内线路 | https://cn.gptzzz.ai | GPTZZZ_API_KEY_LZK |
| tuzi_text | 文本和多模态 | https://api.tu-zi.com | TUZI_TEXT_API_KEY |
| tuzi | 生图 | https://api.tu-zi.com | TUZI_API_KEY |
| buzz | 文本备用 | https://buzzai.cc | BUZZ_API_KEY |
| mxapi | 生图备用 | https://open.mxapi.org | MXAPI_API_KEY |

全局配置在 `configs/gateways.yaml` 和 `configs/models.yaml`。每个平台的 timeout_seconds 和 max_retries 在网关配置中读取，max_retries 是首次请求之外的额外重试次数。Windows 进程中已存在的同名环境变量优先于 local.env。

迁移至其他机器时，检查各业务总配置和阶段配置中的绝对路径，尤其是输入 Excel、提示词、路由配置、Excel 模板。业务输入和运行批次根据实际需要单独迁移。OSS 凭据通过本地环境配置。

## 3. 启动入口

在项目根目录运行。以下命令用于预览，正式执行时去掉 --dry-run。图片总流程支持 --once 单轮运行。

```powershell
python subtasks/walmart_image_prompt/00_full_workflow.py --dry-run
python subtasks/walmart_image_category/00_category_workflow.py --dry-run
python subtasks/walmart_image_replication/00_replication_workflow.py --dry-run
python subtasks/walmart_image_replace/00_replace_workflow.py --dry-run
python subtasks/text_to_text/run.py --task keyword_1688 --dry-run
```

各任务自身 README 记录单阶段入口。实际调用前确认输入、平台、模型、并发和上传开关。

## 4. 通用图片策划生成

配置来源为 `subtasks/walmart_image_prompt/config.json` 和各阶段 config.json。

| 参数 | 当前值 | 作用 |
| --- | --- | --- |
| workflow.text_reference_image_count | 4 | 除原主图外给文字模型的参考副图上限 |
| execution.text_concurrency | 8 | 文字模型并发 |
| execution.image_concurrency | 10 | 主图或副图生成阶段并发 |
| execution.oss_concurrency | 15 | 上传并发 |
| execution.max_records | 10000 | 单轮 SKU 处理上限 |
| image_selection.desired_count | 5 | 成功副图目标，6 套方案作为候选 |
| image_generation.max_regenerations_per_image | 6 | 单张图片重新生成上限 |
| scheduler.interval_seconds | 600 | 完成整轮后的等待时间 |
| review.max_skus_per_file | 1000 | 审核 Excel 分卷上限 |

当前文字网关为 gptzzz、模型 gpt-6-luna、chat_completions、非流式；主副图选用 tuzi 的 gpt-image-2.5-1k。生图请求的质量由兔子平台决定，配置中的 quality 用于 MXAPI 备用模式。

工作顺序为 01 组装任务、02 文字模型方案、03b 主图、03 副图、05b 主图上传、05 副图上传、06 最终结果。主副图独立，07 审核预览与 99 批次统计有独立入口。

同一批次要求非空且唯一的 SKU，按去掉首尾空格并忽略大小写检查。文本任务按 task_id 管理；成功完整模型结果保存于 02_call_prompt_model/full_outputs。副图生图使用原始商品主图及单张设计指令，并拼接模型返回的全局限制。新模板包含英文画面文案要求。历史成功文本输出继续保存当时的内容。

主图生成使用本任务的固定提示词。默认目标是每 SKU 一张主图、五张副图；第六套副图方案用于补位。配置中 image_count 仅用于全量候选模式。

## 5. 类目专项图片

实际目录为 `subtasks/walmart_image_category`。独立入口为 00_category_workflow.py，其他阶段文件使用 category 命名。配置和批次与通用任务隔离。

输入 Excel 使用「一级类目」和「三级类目」路由。当前 21 份一级类目索引覆盖 6,503 个三级类目，均为版本 `261221_2`。每个三级类目有一份主图模板和一份副图方案模板，未匹配时停止。副图按 `image_number` 排序，每个 SKU 可返回 1–10 个候选。当前批次目标为 6，候选不足时按实际数量生成。

首次运行保存 `prompt_profile_snapshot.json`，其中记录路由、版本和文件 SHA-256。快照发生变化时使用新批次。当前文字模型为 tuzi_text / gpt-6.1-terra / Responses，文本、生图、上传并发分别为 3、10、15。文本分析和副图生图的额外参考图数量均为 5，上传开关关闭。

主图和副图阶段共用模块内的 `templates/sub_image_download_template.xlsx`。该文件缺失会在调用生图接口前触发 `FileNotFoundError`。模板已从 Git 恢复，`batch_test_01_v2` 的快照与当前路由一致，离线验证构建了 213 条主图入参和 1,303 条副图候选入参。可复用本批次的 213 条已通过校验的文本模型结果，从 `03b` 和 `03` 续跑。详见[类目专项交接](walmart_category_prompt_workflow_handoff.md)。

## 6. 图片复刻和替换

复刻入口为 00_replication_workflow.py，主图用原主图，副图用原主图及对应原副图。固定模板由该任务自己维护。当前 max_sub_images 为 5，主副图开关均开启。副图新增文案使用英文，保留产品原有本体标记；主图规则禁止新增文字。

替换入口为 00_replace_workflow.py，现有主图原样保留，按 minimum_new_sub_images（当前 4）补齐新副图。来源、结果 SKU 和店铺按输入字段建计划，已启动批次要求已有行保持内容与顺序，允许末尾追加。最终最新使用图片 URL、本批次新生成图片 URL 和待归档旧副图 URL 输出在 08_reports。实际 Walmart 更新由外部项目完成。

各图片工作流使用各自的提示词资产、任务配置和批次路径。OSS 对象路径仍需结合业务 SKU 检查，若不同工作流使用同一对象 key 且允许覆盖，需关注远端对象的归属。

## 7. 通用文本批处理

统一入口为 `subtasks/text_to_text/run.py`，各任务以自己的 task.json 为配置来源。现有任务：

| 任务目录 | 用途 |
| --- | --- |
| keyword_1688 | 1688 搜索词 |
| product_tags | 商品标签 |
| logistics_attributes | 物流属性 |
| prohibited_compliance_review | 禁售合规审核 |
| patent_review_v1_part1 | 专利审核第一部分 |
| walmart_copy_optimization | 商品文案优化，支持按字段路由模板 |
| frontend_consistency | 前台一致性审核 |
| frontend_issue_classification | 前台问题分类 |
| frontend_supplier_consistency | 前台与货源一致性审核 |
| frontend_supplier_issue_classification | 货源一致性问题分类 |
| frontend_supplier_issue_modified | 货源问题文案修改 |

支持文本、图片链接列、按字段选择提示词、业务 validator、JSON 和其他已配置响应类型。任务配置可选择单密钥或 key_pool，每个密钥具有独立并发上限。任务总并发受 execution.concurrency 限制。429 冷却按密钥处理，其他可用密钥继续工作。

状态保存在任务自己的 batches/<批次ID>/state.sqlite3，输入与请求快照、raw_outputs、results.jsonl、result.xlsx 可用于审计。成功请求指纹未变化时复用；修改输入、模板或模型等影响指纹的内容后按实际变化执行。--latest 或 --batch-id 可继续批次，--retry-failed 用于重试失败记录。

供应商一致性任务包含独立数据库提取入口 get_data/supplier_spec_export.py。将同目录 supplier_spec_export.toml.example 复制为 supplier_spec_export.toml，填写数据库连接凭据，使用配套 CA 证书。输出位于 get_data/output，供后续文本任务读取。实际运行前确认导出范围。

## 8. 公共图片处理与数据恢复

- 自有图片平台适配器位于 src/ai_gateway/clients，TUZI 使用 /v1/videos 异步提交和按 task_id 查询；MXAPI 按对应协议工作。一个图片批次绑定一个生图平台。
- TUZI 分轮模式每轮提交缺口、查询已有任务，当前通用任务查询次数为 3，重试间隔 5 秒。即时轮询的 poll_interval_seconds 与 max_wait_seconds 用于即时轮询模式。
- 已成功的有效本地图片、已有任务 ID、下载状态以及上传结果由 JSONL 断点保存。临时查询错误、下载 429 等保留原任务，下一轮处理。
- OSS 上传阶段按总配置压缩普通图片为 JPEG，当前质量 95、关闭色度降采样，透明图片保持 PNG。上传并同步生成断点成功后才删除源 PNG。
- 若磁盘满或断电导致 JSONL 损坏，先停止写入、备份具体日志，按行定位并核对 generation results、checkpoint 和 OSS 上传记录。不要整份删除断点文件；已产生的 task_id 和本地图片可用于恢复。
- 正式批次不得在多台机器同时写入同一份状态，迁移前先停止运行并保留输入和整个批次数据。

## 9. Git、维护与验证

仓库跟踪代码、配置样例、业务提示词、模板、说明文档和所需证书。真实 API 密钥、真实数据库连接 TOML、批次、业务输入、供应商导出目录均由 Git 忽略。旧任务与 12 个历史测试文件已在 ba0b0a3 按用户确认删除，旧版本仍可从历史提交查看。

当前项目 Python 编译检查和通用图片配置、五个阶段入口模拟已通过。历史全量测试不能作为当前版本的测试结果，现有测试源码已移除。涉及平台的新模型能力需按实际配置单独验证。

提示词必须遵守仓库 AGENTS.md：先提供精确变更、取得用户批准再编辑。公共框架维护与提示词内容维护分别审批，不自动改写用户模板或历史结果。

本交接说明之后的代码以实际 Git 版本为准。旧日期的设计报告和交接说明仅用于追溯，当前执行优先参考各任务配置、README 及源码。
