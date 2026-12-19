# Walmart 按类目专项提示词任务交接文档

## 1. 需求结论

保留现有 `subtasks/walmart_image_prompt`，继续作为已经稳定运行的通用图片任务。

新增同级业务任务：

```text
subtasks/walmart_image_prompt_category
```

新任务沿用现有完整流程，只在第 01 阶段根据 Excel 中的类目字段选择对应的提示词模板。后续文本模型调用、主图生成、副图生成、异步查询、断点续跑、OSS 上传、最终结果和审核预览保持现有数据协议。

当前文档只确定架构和交接步骤，不创建、复制或修改任何提示词文件。专项提示词正文必须由用户逐套确认后再加入。

## 2. 为什么建立同级任务

不直接改造现有 `walmart_image_prompt`，原因如下：

1. 现有通用任务已经用于生产批次，保持不动可以避免类目路由改造影响续跑。
2. 新任务需要独立的配置、输入、批次和提示词目录，避免两个任务写入同一批次。
3. 两个任务仍然复用 `src/ai_gateway` 下的公共客户端和处理引擎，不复制底层实现，后续修复只维护一份。
4. 如果专项提示词效果不理想，可以随时切回通用任务，不需要迁移历史批次。

## 3. 建议目录

```text
subtasks/
├─ walmart_image_prompt/                 # 现有通用任务，保持不变
└─ walmart_image_prompt_category/        # 新增按类目任务
   ├─ 00_full_workflow.py
   ├─ 01_generate_prompt_tasks.py
   ├─ 02_call_prompt_model.py
   ├─ 03_generate_and_download_images.py
   ├─ 03b_generate_main_images.py
   ├─ 05_upload_oss.py
   ├─ 05b_upload_main_oss.py
   ├─ 06_build_final_image_result.py
   ├─ 07_export_review.py
   ├─ 99_batch_stats.py
   ├─ workflow_common.py
   ├─ config.json
   ├─ prompt_profiles.json
   ├─ prompts/                           # 用户批准后再建立模板文件
   ├─ stages/
   ├─ templates/
   ├─ input/                             # 不纳入 Git 的业务输入
   └─ batches/                           # 不纳入 Git 的运行结果
```

入口脚本可以从现有任务复制后仅调整任务名和本任务路径。公共业务实现继续从 `src/ai_gateway` 导入。

## 4. 类目提示词路由配置

建议在新任务根目录使用 `prompt_profiles.json` 管理路由。配置只保存类目匹配规则和模板路径，不保存提示词正文。

目标结构：

```json
{
  "category_column": "类目",
  "fallback_profile": "general",
  "unmatched_policy": "use_fallback",
  "profiles": {
    "general": {
      "template_path": "prompts/general.txt",
      "categories": []
    },
    "example_category": {
      "template_path": "prompts/example_category.txt",
      "categories": [
        "示例类目"
      ]
    }
  }
}
```

上述文件名和类目值仅用于说明配置结构，不代表已批准创建对应提示词资产。

建议支持以下匹配规则：

- 类目精确匹配，作为默认且优先级最高的方式；
- 类目别名映射，解决源数据名称不完全一致；
- 未匹配时使用通用提示词；
- 可配置为未匹配直接失败，防止专项任务误用通用提示词。

第一版不建议加入模糊匹配、关键词猜测或模型自动分类。错误选择模板的风险高于人工维护映射的成本。

## 5. 第 01 阶段改造

现有逻辑是：

```text
读取一个 prompt_template_path
→ 对所有 Excel 行渲染同一模板
→ 写入 generated_prompt_tasks.jsonl
```

新逻辑应为：

```text
读取并校验 prompt_profiles.json
→ 读取 Excel 每一行的类目
→ 解析该行对应的 prompt_profile
→ 读取并渲染该 profile 的模板
→ 写入 generated_prompt_tasks.jsonl
```

每条任务除现有字段外，增加以下元数据：

```json
{
  "source_category": "原始类目值",
  "prompt_profile": "命中的配置名称",
  "prompt_template_path": "实际使用的相对路径",
  "prompt_template_sha256": "模板内容哈希"
}
```

这些字段用于审计和续跑，不改变给模型的提示词正文。

## 6. 批次冻结与断点续跑

新任务必须在批次第一次运行时保存一份路由快照：

```text
batches/<批次名>/01_get_pic_prompt/prompt_profile_snapshot.json
```

快照至少记录：

- 类目字段名；
- 类目到 profile 的映射；
- 每个模板的相对路径；
- 每个模板的 SHA-256；
- fallback 和 unmatched 策略；
- 创建时间。

同一批次续跑时：

1. 配置与快照一致：正常续跑；
2. 路由规则或模板哈希发生变化：默认停止并提示使用新批次；
3. 不允许静默使用新提示词覆盖旧批次，否则同一批次会混入不同策略的结果。

历史成功结果继续按现有 `skip_success` 规则跳过。

## 7. 后续阶段兼容性

第 02 阶段仍读取标准的 `generated_prompt_tasks.jsonl`，无需感知类目路由。

以下阶段原则上不需要业务逻辑改造：

- 文本模型调用及 JSON 校验；
- 主图固定提示词生成；
- 副图生成输入构建；
- TUZI 异步提交、查询和下载；
- 断点续跑和任务 ID 保留；
- OSS 上传与图片压缩；
- 最终图片结果；
- 审核预览及 Excel 自动分卷；
- 批次统计。

为方便排查，可以在最终结果和审核预览中增加只读列 `prompt_profile` 和 `source_category`，但这不是第一版上线的必要条件。

## 8. 配置校验要求

启动前必须完成以下校验：

1. Excel 存在类目列；
2. 每个 profile 都引用一个存在的模板；
3. 模板中的占位符都能由 Excel 列或显式映射提供；
4. 同一个类目不能同时属于多个 profile；
5. fallback profile 必须存在；
6. `unmatched_policy=error` 时，必须在调用 API 前列出全部未匹配类目；
7. 预览模式必须显示每个 profile 的 SKU 数量和未匹配数量；
8. 校验失败时不得产生付费 API 请求。

框架不得自动向模板追加标题、五点、描述、类目或其他字段。模板缺少所需占位符时应停止并请求用户确认具体模板修改。

## 9. 建议控制台输出

```text
=== 01 按类目生成提示词任务 ===
有效 SKU: 3000
类目字段: 类目
命中 general: 1800
命中 patio_furniture: 700
命中 seasonal_decor: 500
未匹配: 0
路由快照: .../prompt_profile_snapshot.json
已生成任务: 3000
```

每条模型调用仍保持现有输出，不需要额外打印整段提示词。

## 10. 测试清单

实施时至少增加以下自动化测试：

- 单一类目命中指定 profile；
- 多类目在同一批次分别使用不同模板；
- 类目别名命中正确 profile；
- 未匹配类目使用 fallback；
- 未匹配策略为 error 时不产生任务；
- 重复类目映射启动失败；
- 模板不存在启动失败；
- 模板占位符缺失启动失败；
- 路由快照相同时可断点续跑；
- 模板或映射变化时旧批次拒绝续跑；
- 新任务的输出能够被现有第 02 至第 07 阶段读取；
- 现有 `walmart_image_prompt` 测试保持通过。

## 11. 实施顺序

1. 用户确认新任务目录名和类目字段名；
2. 建立新任务外壳、独立配置和独立批次路径；
3. 实现 profile 配置解析、精确匹配和启动校验；
4. 实现第 01 阶段按行路由及批次快照；
5. 接通现有第 02 至第 07 阶段；
6. 增加预览统计和测试；
7. 用户逐套提供并批准专项提示词正文；
8. 将已批准模板加入新任务并进行小批量效果验证；
9. 验证通过后再运行正式批次。

## 12. 当前交接状态

- 架构方案：已确定；
- 现有通用任务：保持不变；
- 新任务代码：尚未创建；
- 专项提示词资产：尚未创建；
- 生产配置：尚未切换；
- 真实 API 调用：未执行；
- 下一步所需输入：新任务目录名、Excel 类目字段名、第一套专项提示词及其适用类目。

