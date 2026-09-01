# DashVector 企业知识库使用手册

本文介绍当前服务器上 Sim 右侧 Hermes Agent 使用的 DashVector 企业知识库，以及管理员如何上传、入库、验证、更新和删除文档。

> 适用范围：`/opt/sim-stack` 当前生产部署。当前版本没有在网页中直接管理 DashVector 文档的入口，长期知识库文档由管理员在服务器上通过命令行维护。

## 0. 先看结论

让右侧 Agent 长期读取一个文件，需要完成以下流程：

```text
电脑上的文件
  -> 上传到服务器 /opt/sim-stack/kb-data
  -> 执行 hermes kb add 完成解析、向量化和入库
  -> 确认文档状态为 ready
  -> 在右侧 Agent 中明确要求“根据企业知识库回答”
```

最重要的两点：

1. **文件传到服务器不等于已经进入知识库。** 上传后必须执行 `hermes kb add`。
2. **聊天框附件不等于 DashVector 知识库。** 附件适合当前对话临时阅读；需要以后反复检索、让其他会话也能使用时，必须按本手册执行入库。

最短命令流程：

```bash
cd /opt/sim-stack/hermes-agent-sim
export HERMES_HOME=/opt/sim-stack/.hermes-sim-local

# 1. 入库
uv run --frozen --extra knowledge-base \
  hermes kb add "/opt/sim-stack/kb-data/example.docx"

# 2. 确认状态
uv run --frozen --extra knowledge-base hermes kb list

# 3. 测试检索
uv run --frozen --extra knowledge-base \
  hermes kb search "文件中的一个准确关键词"
```

右侧 Agent 测试提示词：

```text
请调用企业知识库，根据知识库回答下面的问题，并注明引用：
<你的问题>
```

## 1. 功能简介

企业知识库用于让 Hermes 根据企业内部文档回答问题。管理员先将 PDF、DOCX、TXT 等文件上传到服务器，再通过 Hermes CLI 导入。导入时，系统会解析正文、切分内容、调用 DashScope 生成向量，并将向量写入阿里云 DashVector。

在 Sim 画布中，Hermes 可以调用只读工具 `kb_search` 检索这些文档，并在回答中提供来源引用。

数据流如下：

```text
本地文档
  -> 上传到服务器允许目录
  -> Hermes 解析和分块
  -> DashScope 生成文本向量
  -> DashVector 保存并检索向量
  -> Hermes kb_search 返回证据
  -> Sim 画布生成带引用的回答
```

知识库与 Hermes 长期记忆相互独立。导入的文档不会自动写入会话记忆，也不会修改系统提示词。

## 2. 当前服务器部署

当前部署使用以下路径和逻辑作用域：

| 项目 | 当前值 |
| --- | --- |
| Hermes 项目 | `/opt/sim-stack/hermes-agent-sim` |
| Hermes Profile | `/opt/sim-stack/.hermes-sim-local` |
| 文档允许目录 | `/opt/sim-stack/kb-data` |
| 插件配置 | `/opt/sim-stack/.hermes-sim-local/plugins/knowledge-base/dashvector.yaml` |
| 本地 manifest | `/opt/sim-stack/.hermes-sim-local/plugins/knowledge-base/manifest.sqlite3` |
| systemd 服务 | `hermes.service` |
| tenant | `topcrea` |
| workspace | `sim` |
| knowledge_base_id | `knowledge-docs` |
| 集合 | `hermes-kb-fa72bf987877` |
| 嵌入模型 | `text-embedding-v4`，1024 维 |
| 检索阈值 | `0.18` |

`tenant`、`workspace` 和 `knowledge_base_id` 共同确定知识库作用域。修改其中任意一项都会指向另一个隔离集合，因此正式导入后不要随意更改。

## 3. 支持的文档类型

直接支持：

- 文本：TXT、Markdown、RST、CSV、JSON、HTML
- 办公文档：PDF、DOCX、PPTX、XLSX
- 视频：MP4、MOV、MKV、WEBM

注意事项：

- 扫描版 PDF 如果没有文本层，需要先进行 OCR。
- 视频解析依赖 FFmpeg 和 Hermes STT 配置。
- 当前视频解析不会执行关键帧 OCR。
- 单个文件默认最大 50 MB，由 `max_file_bytes` 控制。

## 4. 管理命令约定

登录服务器后，先进入项目目录并设置 Profile：

```bash
cd /opt/sim-stack/hermes-agent-sim
export HERMES_HOME=/opt/sim-stack/.hermes-sim-local
```

所有知识库命令都应保留 `--extra knowledge-base`：

```bash
uv run --frozen --extra knowledge-base hermes kb <命令>
```

常用命令：

| 命令 | 用途 |
| --- | --- |
| `hermes kb status` | 检查集合连接和文档状态 |
| `hermes kb list` | 列出已导入文档 |
| `hermes kb add <路径>` | 导入或恢复导入文档 |
| `hermes kb search <问题>` | 直接测试检索 |
| `hermes kb rebuild <路径或文档ID>` | 强制重新解析和索引 |
| `hermes kb remove <路径或文档ID>` | 删除文档对应的向量和 manifest 记录 |

## 5. 从本地电脑上传文档

上传目标目录固定为：

```text
/opt/sim-stack/kb-data
```

### 使用 WinSCP 等图形工具

不熟悉命令行时，可以使用 WinSCP 或其他 SFTP 工具：

1. 新建 SFTP 连接，填写服务器 IP、SSH 端口、用户名和密码或私钥。
2. 连接后进入 `/opt/sim-stack/kb-data`。
3. 将文件拖入该目录。
4. 等待传输完成，再由服务器管理员执行第 6 节的入库命令。

### Windows PowerShell

```powershell
scp "C:\Users\你的用户名\Documents\example.docx" `
  root@<服务器IP>:/opt/sim-stack/kb-data/
```

使用指定私钥：

```powershell
scp -i "C:\Users\你的用户名\.ssh\id_ed25519" `
  "C:\Users\你的用户名\Documents\example.docx" `
  root@<服务器IP>:/opt/sim-stack/kb-data/
```

### macOS 或 Linux

```bash
scp ~/Documents/example.docx \
  root@<服务器IP>:/opt/sim-stack/kb-data/
```

上传整个目录时使用 `scp -r`。建议先上传少量测试文档，确认检索质量后再批量导入。

### 在服务器确认文件

```bash
find /opt/sim-stack/kb-data -maxdepth 2 -type f \
  -printf '%p  %s bytes\n'
```

文件名包含空格、括号或中文时，后续命令必须用双引号包住完整路径。

此时文件只是放到了服务器上，右侧 Agent 还不能通过 DashVector 检索它。必须继续执行下一节的 `hermes kb add`。

## 6. 导入文档

```bash
cd /opt/sim-stack/hermes-agent-sim
export HERMES_HOME=/opt/sim-stack/.hermes-sim-local

uv run --frozen --extra knowledge-base \
  hermes kb add "/opt/sim-stack/kb-data/example.docx"
```

成功结果包含：

```json
{
  "ok": true,
  "document_id": "...",
  "chunk_count": 1
}
```

导入后检查：

```bash
uv run --frozen --extra knowledge-base hermes kb list
uv run --frozen --extra knowledge-base hermes kb status
```

文档状态应为 `ready`，`chunk_count` 应大于 0。

文档达到 `ready` 后会立即对右侧 Agent 可用，不需要重启 `hermes.service`，也不需要新建聊天。若当前问题没有触发检索，请按第 8 节使用明确的知识库提示词。

## 7. 测试检索

先在服务器直接测试，问题应包含文档中的真实名称或关键概念：

```bash
uv run --frozen --extra knowledge-base \
  hermes kb search "文档中介绍了哪些产品？" --full
```

结果应包含命中文本、相似度分数和引用。CLI 能正常命中后，再到 Sim 画布测试。

## 8. 在 Sim 画布中使用

Sim 页面右侧的 Hermes Agent 已配置 `knowledge_base` 工具集，并可调用 `kb_search`。Agent 不会把整份文档永久塞进对话，而是在回答问题时按需检索相关片段。

推荐直接使用：

```text
请调用企业知识库，根据知识库回答：文档中介绍了哪些产品？请注明引用。
```

需要明确禁止联网时：

```text
请先调用企业知识库 kb_search，不要联网搜索，然后根据知识库回答：
文档中介绍了哪些产品？请注明知识库引用。
```

Hermes 会根据问题自行判断是否调用知识库。普通闲聊不会自动检索。要求严格依据内部资料时，应在问题中明确写出“根据企业知识库回答”。

### 右侧聊天框直接上传附件

右侧聊天框的附件功能与 DashVector 知识库是两套机制：

| 使用方式 | 适合场景 | 是否进入 DashVector | 后续其他会话能否检索 |
| --- | --- | --- | --- |
| 聊天框上传附件 | 临时阅读、总结或分析一份文件 | 否 | 否 |
| 上传到 `kb-data` 后执行 `hermes kb add` | 企业资料长期复用 | 是 | 是 |

只需临时阅读时，可在右侧聊天框点击附件按钮，选择文件，并在同一条消息中写“请阅读附件并回答……”。当前实现一次最多向 Hermes 提供 3 份文档附件；单份文档发送给 Hermes 的文本最多取前 80,000 个字符。重要或较长资料应使用 DashVector 入库流程。

## 9. 查看调用日志

实时确认画布是否调用了知识库：

```bash
tail -f /opt/sim-stack/.hermes-sim-local/logs/agent.log | \
  grep --line-buffered -E 'kb_search|Knowledge base search'
```

典型成功日志：

```text
Knowledge base search hits=1
tool kb_search completed
```

`hits=0` 表示工具已调用，但没有结果通过检索阈值，不代表服务没有启动。

## 10. 更新和重建文档

### 文件内容发生变化

用新文件覆盖服务器上的原路径，再执行：

```bash
uv run --frozen --extra knowledge-base \
  hermes kb add "/opt/sim-stack/kb-data/example.docx"
```

系统检测到内容哈希变化后会重新索引，并清理旧向量。

### 修改了分块或解析配置

修改 `chunk_size`、`chunk_overlap` 或解析规则后，执行：

```bash
uv run --frozen --extra knowledge-base \
  hermes kb rebuild "/opt/sim-stack/kb-data/example.docx"
```

也可以将 `hermes kb list` 返回的 `document_id` 传给 `rebuild`。

## 11. 删除文档

删除分为两层，二者不要混淆：

1. 从 DashVector 知识库删除，使右侧 Agent 不再检索该文档。
2. 从服务器磁盘删除原始文件，释放空间或清除原件。

### 11.1 从知识库删除

先列出文档，核对 `source_path` 和 `document_id`：

```bash
uv run --frozen --extra knowledge-base hermes kb list
```

然后删除知识库中的向量和本地 manifest 记录：

```bash
uv run --frozen --extra knowledge-base \
  hermes kb remove "/opt/sim-stack/kb-data/example.docx"
```

也可以使用 `hermes kb list` 返回的 `document_id`：

```bash
uv run --frozen --extra knowledge-base \
  hermes kb remove "<document_id>"
```

该命令不会删除服务器上的原始文件，也不会删除整个 DashVector 集合。删除失败时文档可能进入 `cleanup_pending` 状态，再次执行相同 `remove` 命令即可重试清理。删除成功后不需要重启服务，右侧 Agent 随后的检索不会再获得该文档。

### 11.2 删除服务器上的原始文件

确认知识库删除成功后，如需连原文件一起删除，再执行：

```bash
rm -i -- "/opt/sim-stack/kb-data/example.docx"
```

`rm -i` 会在删除前再次确认。只删除原始文件而不执行 `hermes kb remove`，DashVector 中已有的分块和向量仍然存在，右侧 Agent 仍可能检索到旧内容。

### 11.3 验证删除

```bash
uv run --frozen --extra knowledge-base hermes kb list
find /opt/sim-stack/kb-data -maxdepth 2 -type f -printf '%p\n'
```

再用该文档中的独有关键词执行一次 `hermes kb search`。预期不再出现该文档的引用。

删除是远端数据操作，执行前必须确认路径或 `document_id` 正确。

## 12. 配置说明

配置文件：

```text
/opt/sim-stack/.hermes-sim-local/plugins/knowledge-base/dashvector.yaml
```

主要字段：

| 字段 | 说明 |
| --- | --- |
| `endpoint` | DashVector 集群 Endpoint，不包含 API Key |
| `collection` | 集合名称前缀，实际名称还会附加作用域哈希 |
| `tenant` | 公司或租户标识 |
| `workspace` | 部门、团队或项目空间 |
| `knowledge_base_id` | 具体知识库标识 |
| `shared_api_server_scope` | API Server 用户是否共享配置中的只读知识库 |
| `allowed_paths` | 允许导入的服务器目录白名单 |
| `chunk_size` | 每个文本分块的目标大小 |
| `chunk_overlap` | 相邻分块重叠大小 |
| `top_k` | 每次最多取回的候选结果数 |
| `score_threshold` | 最低相似度阈值 |
| `embedding.model` | DashScope 嵌入模型 |
| `embedding.dimension` | 向量维度，必须与集合一致 |

当前 `score_threshold` 为 `0.18`。阈值越高，结果越精确但越容易漏检；阈值越低，召回更多但可能混入弱相关内容。调整后不需要重启服务。

## 13. 何时需要重启服务

以下操作不需要重启：

- 上传、导入、更新或删除文档
- 修改 `score_threshold`、`top_k` 等检索配置
- 执行 `kb search`、`kb list` 或 `kb status`

以下操作通常需要重启：

- 修改 systemd 启动配置
- 安装或更换 Python 依赖
- 修改插件代码
- 修改 Hermes 主配置中启用的插件或工具集

重启命令：

```bash
systemctl restart hermes.service
systemctl status hermes.service --no-pager --full
```

## 14. 常见问题

### `bash: syntax error near unexpected token '('`

文件名包含空格或括号，但路径没有加引号。使用：

```bash
hermes kb add "/opt/sim-stack/kb-data/文件名称 (1).docx"
```

### `Source is outside configured allowed_paths`

文件不在允许目录内。将文件移入 `/opt/sim-stack/kb-data`，或由管理员更新 `allowed_paths`。

### `No allowed_paths configured`

配置中的目录不存在或没有正确配置。检查：

```bash
grep -A3 '^allowed_paths:' \
  /opt/sim-stack/.hermes-sim-local/plugins/knowledge-base/dashvector.yaml
```

### 文档是 `ready`，但搜索结果为空

依次检查：

1. 使用文档中的准确名称执行 CLI 搜索。
2. 查看 `Knowledge base search hits` 日志。
3. 检查 `score_threshold` 是否过高。
4. 检查一个分块是否包含过多主题；必要时减小 `chunk_size` 并执行 `rebuild`。

### `DashVector requires optional dependency`

重新安装知识库依赖：

```bash
cd /opt/sim-stack/hermes-agent-sim
uv sync --frozen --extra knowledge-base
systemctl restart hermes.service
```

### `collection initialization deferred`

检查 DashVector 集合配额、Endpoint、API Key 和嵌入维度。当前集群最多允许两个集合，创建新作用域前应确认是否有可清理的旧测试集合。

### 画布没有调用知识库

确认运行中的 API 工具集：

```bash
export HERMES_HOME=/opt/sim-stack/.hermes-sim-local
cd /opt/sim-stack/hermes-agent-sim
uv run --frozen --extra knowledge-base \
  hermes tools list --platform api_server
```

输出中应显示 `knowledge_base` 为 enabled。提问时明确要求“调用企业知识库 kb_search”。

### 文件已经上传，但右侧 Agent 读不到

按以下顺序检查：

1. 文件是否确实位于 `/opt/sim-stack/kb-data`。
2. 是否已经执行 `hermes kb add`，而不只是完成了 SCP/SFTP 上传。
3. `hermes kb list` 中状态是否为 `ready`，且 `chunk_count` 是否大于 0。
4. `hermes kb search "准确关键词"` 是否有结果；长句搜索为空时先用文档中的短关键词测试。
5. 右侧提问是否明确写了“调用企业知识库，根据知识库回答”。

### 在聊天框上传附件后，为什么知识库列表中没有它

聊天附件不会自动写入 DashVector，这是预期行为。需要长期使用时，请将原文件上传到 `/opt/sim-stack/kb-data`，再执行 `hermes kb add`。

## 15. 安全和备份

- `DASHVECTOR_API_KEY` 和 `DASHSCOPE_API_KEY` 只存放在 Profile 的 `.env` 中。
- 不要在命令输出、文档、截图或 Git 提交中暴露 API Key。
- `.env` 权限应保持为 `600`。
- 原始文档、插件配置和本地 manifest 应纳入服务器备份。
- DashVector 中保存的是向量与分块内容，不能代替原始文档备份。
- 不要将包含内部资料的 `/opt/sim-stack/kb-data` 提交到源码仓库。

检查密钥文件权限：

```bash
stat -c '%a %U:%G %n' /opt/sim-stack/.hermes-sim-local/.env
```

预期为：

```text
600 root:root /opt/sim-stack/.hermes-sim-local/.env
```

## 16. 日常操作清单

管理员每次新增资料时：

1. 上传文件到 `/opt/sim-stack/kb-data`。
2. 用 `find` 确认文件存在。
3. 执行 `hermes kb add`。
4. 用 `hermes kb list` 确认状态为 `ready`。
5. 用 `hermes kb search` 测试一个文档内问题。
6. 在 Sim 画布中要求 Hermes 根据企业知识库回答。
7. 查看日志确认 `kb_search` 有命中。

管理员彻底删除资料时：

1. 用 `hermes kb list` 核对文档路径或 `document_id`。
2. 执行 `hermes kb remove` 删除知识库数据。
3. 再次执行 `hermes kb list` 和关键词搜索，确认已移除。
4. 如需删除原件，执行 `rm -i -- "<完整文件路径>"`。
