# Walmart文案优化任务

本任务按 Excel 的 `类目` 列为每行选择提示词。提示词按 Excel 表头占位符逐行渲染，保存的提示词模板不会被程序修改。

当前已配置类目：

- `False Nails` → `prompts/False Nails.txt`
- `Hot-Air Brushes` → `prompts/Hot-Air Brushes.txt`
- `Christmas Socks` → `prompts/Christmas Socks.txt`

所有类目共用同一套表头：`类目`、`标题`、`描述`、`五点`、`颜色`、`材质`、`单个数量`、`中文报关名`。后四个核验字段允许单元格为空，但表头必须存在（引擎启动时会对**所有**已配置模板校验表头，缺任一列全部无法启动）。`类目` 列的值必须与上表键名逐字一致。未配置的类目会标记为 `input_invalid`，不会调用 API。

## 预检

```powershell
python .\subtasks\text_to_text\run.py --task walmart_copy_optimization --dry-run
```

## 首次正式运行

```powershell
python .\subtasks\text_to_text\run.py --task walmart_copy_optimization
```

一次启动最多自动执行3轮。后续轮次只处理本轮配置允许自动重试的失败记录，成功记录不会重跑。

## 暂停与续跑

运行时按 `Ctrl+C`。程序停止提交新记录，等待当前调用结束并保存结果，然后返回带有 `interrupted: true` 的摘要。

继续最近批次：

```powershell
python .\subtasks\text_to_text\run.py --task walmart_copy_optimization --latest
```

继续指定批次：

```powershell
python .\subtasks\text_to_text\run.py --task walmart_copy_optimization --batch-id <批次ID>
```

人工要求重试包括永久失败在内的全部失败记录：

```powershell
python .\subtasks\text_to_text\run.py --task walmart_copy_optimization --latest --retry-failed
```

同一批次会重新读取清单中的原始输入路径。已经持久化成功且请求指纹未变化的记录会跳过；某行输入或请求配置变化后，该行请求指纹变化并自动重跑。
