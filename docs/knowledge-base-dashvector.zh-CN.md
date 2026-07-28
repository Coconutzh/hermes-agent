# DashVector 企业知识库

企业知识库是独立插件，不会写入 Hermes 长期记忆，也不会改变会话 system prompt。文档和检索结果只保存在 DashVector 与当前 Profile 的本地 SQLite manifest 中。

## 安装与配置

安装可选 SDK：

```powershell
uv sync --extra knowledge-base
```

在当前 Profile 的 `~/.hermes/.env`（Profile 场景为对应 `HERMES_HOME/.env`）中仅设置机密：

```dotenv
DASHVECTOR_API_KEY=...
DASHSCOPE_API_KEY=...
```

初始化会生成 `~/.hermes/plugins/knowledge-base/dashvector.yaml`：

```powershell
hermes kb init
```

编辑该文件的非机密配置，尤其要把允许导入的目录加入 `allowed_paths`：

```yaml
endpoint: https://your-cluster.dashvector.cn-hangzhou.aliyuncs.com
collection: company-kb
tenant: acme
workspace: hr
knowledge_base_id: hr-handbook
# 仅用于所有 API Server 用户共享同一只读知识库的部署。
# 默认 false；Telegram、Discord 等 Gateway 不受此开关影响。
shared_api_server_scope: false
allowed_paths:
  - D:\company-documents
chunk_size: 1200
chunk_overlap: 160
batch_size: 10
top_k: 6
score_threshold: 0.35
timeout_seconds: 30
embedding:
  model: text-embedding-v4
  dimension: 1024
  batch_size: 10
```

启用插件：在 `config.yaml` 设置 `plugins.enabled: ["knowledge_base/dashvector"]`。插件只在 DashVector、DashScope 凭据和两个 SDK 都可用时注册只读 `kb_search` 模型工具；导入、重建和删除永远只能通过 CLI。Gateway 部署必须由认证层在每个请求的受保护 session metadata 中写入 `knowledge_base.tenant`、`knowledge_base.workspace`、`knowledge_base.knowledge_base_id`。缺失、伪造或不完整 scope 会被 fail-closed 拒绝，模型工具参数不能覆盖这些值。

## 使用

```powershell
hermes kb add D:\company-documents\employee-handbook.pdf
hermes kb status
hermes kb list
hermes kb search "年假有多少天？"
hermes kb rebuild <source-or-document-id>
hermes kb remove <source-or-document-id>
```

导入状态会被写入本地 manifest。失败或中断后再次运行 `add` 或 `rebuild` 即可恢复；删除 DashVector 向量失败时会保存 `cleanup_pending` 状态，重试相同 `remove` 命令即可。每个查询和删除都由插件强制添加 profile、tenant、workspace scope，不接受调用方覆盖。

支持 `txt`、`md`、`rst`、`csv`、`json`、`html`；PDF 需要 `pypdf`，DOCX/PPTX/XLSX 分别需要 `python-docx`、`python-pptx`、`openpyxl`。扫描 PDF 没有文本时会明确报告需要 OCR，当前插件不会静默导入空内容。视频支持 `mp4`、`mov`、`mkv`、`webm`，需要 `ffmpeg` 和已配置的 Hermes STT；通用 STT 无时间戳时引用为整个视频范围，不会伪造句级时间戳。当前不做关键帧 OCR。

## 排障与删除

`hermes kb status` 会报告 DashVector 连通性和本地 manifest 状态。检查 Endpoint、`.env` 中的两个 API Key、SDK 安装和 embedding 维度。若 embedding 维度与 collection 不同，插件拒绝写入并要求使用新 collection 或按正确维度重建，绝不静默写入错误索引。

`hermes kb remove` 同时删除本地 manifest 和对应 vector IDs；它不会删除整个 DashVector collection，避免影响同一集群中的其他 scope。
