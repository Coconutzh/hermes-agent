# Editable PPT Runtime Capability Boundary

## Goal Mode Prompt

Copy the complete block below into Goal mode.

```text
目标：修复 SIM 可编辑 PPT runtime 的能力边界、页面执行上下文、lease 生命周期和错误恢复，使多页图片到可编辑 PPT 的转换不再依赖模型正确猜测内部操作、身份或文件路径，并在真实 child 工具集合下完成端到端验证。

工作区：
- D:\hermes-editable-ppt-test
- D:\sim-editable-ppt-test

必须先阅读并遵循两个仓库根目录的 AGENTS.md。若仓库存在 .codegraph/，在 rg 或逐文件搜索前先使用 CodeGraph。使用 bun/bunx，不使用 npm/npx。不要提交、推送或创建 PR。不要执行 git reset --hard、git checkout -- 或覆盖无关的现有修改。

当前已确认的生产故障：
1. 父 agent 调用 sim_presentation_editable_runtime(operation=page_prompt)，该调用内部创建 leaf child。
2. child 继承完整 sim toolset，因此仍能看到父级 sim_presentation_editable_runtime；它调用 page_prompt 后间接再次委派，触发 Delegation depth limit reached (depth=1, max_spawn_depth=1)。
3. worker task 只给出 worker-prompt.md 路径。child 随后把 worker-prompt.md、deck_manifest.json 和其他错误路径传给通用 vision_analyze，而不是分析 page_001/source.png。
4. child 未生成 manifest.json、page.pptx、validation.json 和 page_result.json，也未 record，父级最终只能得到 PAGE_NOT_RECORDED 类错误。
5. PAGE_NOT_RECORDED 是派生结果，不是根因。真实 child 失败码和工具调用上下文没有被完整保留。
6. 较早的 run 曾遗留 dispatched lease，说明仅依靠正常 child 返回回收 lease 不完整。
7. 现有 Hermes 单测 mock 了 delegate_task，并直接把页面状态改为 recorded，没有覆盖 child 实际获得的工具集合，因此未发现生产故障。

禁止的伪修复：
- 不要提高 max_spawn_depth。它只会放大错误递归。
- 不要只补 prompt 文案或增加“不要调用”说明。
- 不要给 runDir、pageId、agentId、promptFile、leaseId 或图片路径填空字符串、随机值或模型生成 fallback。
- 不要使用 as any、双重断言、非空断言或放宽必填字段绕过协议。
- 不要让 worker 继续持有完整 sim、通用 vision、通用 file 或无限制 terminal 后仅依赖模型自律。
- 不要把 PAGE_NOT_RECORDED 当作可重试根因。
- 不要在没有终态、取消、heartbeat 超时或 lost-worker 证据时回收活动 lease。
- 不要在可靠的单页状态机完成前先并发启动六个真实 worker。

目标架构：

parent:
  prepare -> next -> start_pages -> status/join -> finalize

worker:
  inspect -> page-scoped actions -> validate -> complete | fail

runtime 持有持久化 PageExecutionContext，至少包含：
- executionId
- leaseId
- childTaskId（审计元数据，可在创建 child 后绑定）
- runDir
- pageId
- attempt
- promptHash
- pageRequestHash
- state
- createdAt / updatedAt / heartbeatAt
- structured failure code and detail

模型不得传入或修改：
- runDir
- pageId
- agentId / childTaskId
- promptFile
- leaseId
- 任意本地图片路径

关键设计要求：

一、父级与 worker capability 必须真正分离。
- 保留父级 editable runtime，用于 prepare、next、start_pages/page_prompt 兼容入口、status 和 finalize。
- 新增专用、默认不暴露的 editable page worker toolset。
- parent 创建 child 时只授予 page worker toolset 和完成页面所需的结构化能力，不授予完整 sim、delegate_task 或通用 vision。
- 即使 schema 或 toolset 配置错误，父级 page_prompt/start_pages 在 child execution context 中也必须由服务端硬拒绝，并返回稳定的不可重试 runtime invariant 错误。
- 不要仅通过 task_id 字符串前缀推断全部权限；建立可信内部 execution context 或 capability binding。

二、关键 prompt 由 runtime 直接注入 child goal。
- runtime 在创建 child 前读取并验证 worker-prompt.md。
- 将完整 prompt 内容以明确边界直接嵌入 child goal，并记录 promptHash。
- child 不再自行决定如何读取关键 prompt 文件。
- promptFile 可保留为审计元数据，但不出现在 worker public schema 中。

三、视觉分析必须页面范围化。
- editable page worker 不使用通用 vision_analyze(image_url)。
- 提供页面受限视觉工具，只接受 imageKind 和 question。
- imageKind 使用封闭枚举，至少包含 source、text_hints、preview、contact_sheet。
- handler 从可信 PageExecutionContext 和 page_request.json 解析文件，不接受模型路径。
- handler 校验文件位于当前 page directory、文件存在、MIME 是允许的真实图片、当前 execution 持有有效 lease。
- preview/contact_sheet 尚未生成时返回稳定的 NOT_READY 错误，不猜测路径。
- Markdown、JSON、PPTX、目录、路径穿越、symlink/junction 逃逸不得到达 vision provider。

四、文件和命令能力必须页面范围化。
- 不给 worker 通用 file 和无限制 terminal。
- 提供结构化 page-scoped 读写和 editppt action 工具。
- 所有写入限制在当前 page directory，使用 resolved path containment 检查，并覆盖 Windows junction/symlink 风险。
- editppt 命令采用 allowlist 和结构化参数，不拼接模型生成 shell 字符串。
- 至少覆盖读取允许的参考文档/页面 JSON、写入 manifest/validation/page_result、图片处理、page build、contact sheet、validate、complete 和 fail。

五、claim 和 lease 必须是持久化、原子、可恢复的。
- 不要在 childTaskId 尚未存在时假装完成以 childTaskId 为 owner 的最终 claim。
- 推荐由 runtime 先生成 executionId/leaseId，并在锁内把 pending 页面转换为 starting；创建 child 后将 childTaskId 绑定为审计元数据，再转换为 dispatched/running。
- leaseId 是真正的执行所有者，childTaskId 不应由模型传递。
- page_jobs 和 execution state 的 read-check-write 必须在跨进程文件锁或等价事务内执行。
- 状态文件使用临时文件加原子 replace 保存。
- claim 使用 compare-and-set；两个并发 claim 只能有一个成功。
- complete/record 时重新校验 lease、promptHash、pageRequestHash、validation 和全部必需产物。
- 进程重启后可以恢复 execution；不得仅依赖内存状态。

建议状态机：
pending -> starting -> dispatched -> running -> recording -> completed -> accepted
starting/dispatched/running/recording -> failed -> pending | blocked

六、失败必须结构化并保留不可变 attempt history。
- child 必须通过 complete 或 fail 结束，不能只靠自然语言 summary 表示状态。
- 至少定义 NESTED_PARENT_OPERATION、INVALID_PAGE_IMAGE_KIND、PAGE_IMAGE_NOT_READY、WORKER_EXITED_WITHOUT_RESULT、PAGE_VALIDATION_FAILED、IMAGE_BACKEND_UNAVAILABLE、LEASE_LOST、CONTEXT_HASH_MISMATCH、ARTIFACT_SCOPE_VIOLATION 等稳定错误码。
- DELEGATION_DEPTH_LIMIT 或 NESTED_PARENT_OPERATION 属于 runtime invariant breach，立即不可重试。
- WORKER_EXITED_WITHOUT_RESULT 是真实根因；PAGE_NOT_RECORDED 只作为父级派生摘要。
- attempt history 记录 executionId、leaseId、childTaskId、attempt、状态转换、错误码、时间和安全裁剪后的 detail，且旧 attempt 不可覆盖。
- 同一确定性根因连续两次失败后进入 blocked；协议/安全 invariant 可第一次即 blocked；429/5xx 等瞬态错误有限重试并退避。
- 只有确认 child 终止、取消、lost 或 heartbeat 超时后才能 CAS 回收 lease。
- 提供 startup reconciliation 或显式 reconcile，处理旧版本遗留的 dispatched lease。

七、兼容和迁移。
- 保持现有父级 public workflow 可继续调用；page_prompt 可以作为 start_pages(count=1) 的兼容入口，但不得再由 child 调用。
- 不保留两个互相矛盾的 dispatch 协议。
- 单页 local 模式必须继续工作，但同样使用可信 execution context 和页面范围工具。
- 对没有 execution context 的旧 run 提供明确迁移/reconcile 行为，不静默伪造 identity。

八、多页并发最后实施。
- P0/P1 首先证明单页状态机、工具边界和 crash recovery 正确。
- 然后实现异步 start_pages/status/join，使 max_concurrent_pages 真正生效。
- start_pages 原子选择页面并创建 execution，立即返回 execution ids；不要同步等待每个 child 后才启动下一页。
- 调度器维持最大并发数，单页失败不得破坏其他已完成页面。

实施顺序：

阶段 0：只调查并建立失败基线。
- 查看两个仓库 git status、git diff、相关历史和现有测试。
- 画出 parent schema -> executor -> registry/toolset -> child -> runtime -> page state 的真实调用链。
- 用当前生产日志和 run state 建立回归 fixture。
- 明确哪些改动已存在，保留所有无关用户修改。

阶段 1（P0 止血）：
- 建立独立 worker toolset。
- 移除 child 对父级 runtime、delegate 和通用 vision 的能力。
- 增加 child context 下父级操作的服务端硬拒绝。
- 直接向 child goal 注入完整 worker prompt。
- 让 child 返回结构化 complete/fail。
- 修复错误透传，保留真实 child failure code。

阶段 2（P1 正确边界）：
- 引入持久化 PageExecutionContext 和 leaseId。
- 实现原子状态转换、文件锁和原子保存。
- 实现 page-scoped image/file/editppt 工具。
- 从 worker schema 移除所有内部 identity 和路径。
- 实现 attempt history、heartbeat、reconcile 和 blocked。

阶段 3（P2 多页调度）：
- 实现异步 start_pages/status/join。
- 实现 max_concurrent_pages 调度。
- 保持单页 local 和已有 presentation 创建/编辑流程兼容。

强制测试矩阵：
1. 使用真实 tool registry 解析 child 工具集合，断言不存在 parent page_prompt、delegate_task、通用 vision、通用 file 和无限制 terminal。
2. 即使绕过 schema 直接调用 handler，child context 调用 parent operation 也被硬拒绝，且不会进入 delegate_task。
3. worker prompt 内容直接存在于 child goal，promptHash 与实际内容一致。
4. page image tool 的 source/text_hints/preview/contact_sheet 映射正确。
5. Markdown、JSON、PPTX、不存在文件、路径穿越和 junction/symlink 逃逸不能进入 vision provider。
6. public parent input 到 internal execution context 的映射不会被 schema parsing 或序列化丢失。
7. 两个并发 claim 同一 pending 页面时只有一个成功。
8. claim 后 child 创建失败可以安全回滚或进入可恢复 failed 状态。
9. child 崩溃、超时、取消和进程重启后的 lease recovery 正确。
10. complete 时错误 lease、promptHash、pageRequestHash 或缺少产物均被拒绝。
11. worker 返回的结构化根因不会被改写成 PAGE_NOT_RECORDED。
12. 相同确定性错误不会无限重试；状态真正推进后允许有界恢复。
13. scripted child 通过真实 registry 和 tool executor 完成 pending -> accepted，不允许测试直接篡改页面为 recorded。
14. 单页 local 创建/编辑流程无回归。
15. 8 页 fixture 最终全部 accepted，并生成可打开的最终 PPTX。
16. 多页调度时活动 execution 不超过 max_concurrent_pages，且确实存在并行 worker。

测试不能只 mock delegate_task 的最终 JSON。至少增加一层真实 child tool definition + registry + executor 集成测试；LLM 行为使用 scripted/fake child 保持确定性，不依赖在线模型随机性。

验证顺序：
1. 最小单元测试和失败回归测试。
2. Hermes 相关 plugin、tool registry、executor、guardrail 和 runtime 测试。
3. vendored editppt runtime 的 state/claim/reset/record 测试。
4. SIM presentation generation/source 测试。
5. Hermes lint/type/compile 检查，按 AGENTS.md 使用仓库规定命令；Windows 无 bash 时记录限制并运行等价的直接 pytest/ruff 检查，但不要声称替代检查等价于官方脚本。
6. 在 D:\sim-editable-ppt-test 运行 bun run check:api-validation。
7. 运行 apps/sim 的锁定版本 type-check、lint check 和 Vitest，确保从正确工作目录加载配置。
8. 单页真实 fixture smoke test。
9. 8 页 fixture 端到端测试和 PPTX 打开/结构检查。

验收标准：
- child 工具集合中不存在任何能触发父级 delegation 的路径。
- 日志中不存在 nested page_prompt 或 delegation depth error。
- editable worker 的视觉 provider 永远不会收到模型提供的本地路径。
- 每页最多一个有效 lease，重复 claim 不可能成功。
- 服务重启后不会遗留不可回收的 dispatched 页面。
- 每页生成 manifest.json、imagegen-jobs.json、page.pptx、preview.png、split_assets_contact.png、validation.json 和 page_result.json。
- 每页完成 recorded/accepted，最终 PPTX 成功生成并可打开。
- 文本、形状、表格是原生可编辑对象；独立图片资产可以移动、缩放和替换；不得用整页背景图冒充可编辑页面。
- 原有 PPT 创建、编辑、单页 local、artifact upload 和 presentation generation 流程无回归。

工作方式：
- 第一阶段先审查和报告发现，但在确认根因后继续完成实现，不需要等待确认。
- 只修改有源码、日志或失败测试证据支持的问题。
- 保持改动按 ownership 分层，避免一次性无关重构。
- 每完成一个阶段就运行对应测试，不要等所有代码写完才验证。
- 如完整检查因仓库原有问题失败，明确区分本次回归、既有失败和测试调用环境错误。
- 不要以“编译通过”代替行为验证。

最终回复格式：
Findings：按 Critical/High/Medium/Low 列出确认事实、文件和准确行号。
Root Cause：说明 parent capability 如何泄漏给 child、错误路径如何进入 vision、lease 为什么遗留。
Architecture：说明最终 capability、execution context、状态机和并发模型。
Changes：列出实际修改及理由。
Tests：列出新增/更新的覆盖场景。
Verification：列出执行命令和结果，区分既有失败。
Migration：说明旧 run/lease 如何 reconcile。
Remaining Risks：只列仍有证据支持的风险。
Diff Scope：列出修改文件并确认未撤销无关修改。
```

## Architecture Decision

The production failure is a capability-boundary defect, not primarily a prompt-quality defect. A leaf page worker inherits the parent SIM runtime and can indirectly delegate by invoking `page_prompt`. The same worker also receives unrestricted path-based vision and general-purpose file/terminal capabilities, so the model can route Markdown, JSON, or invented paths into image analysis.

The selected architecture uses both capability isolation and runtime-owned execution state:

1. Parent and page-worker toolsets are separate.
2. Parent-only operations are rejected server-side in child execution context.
3. Runtime injects complete worker instructions instead of giving the child a prompt path to interpret.
4. Worker tools resolve page identity, paths, images, and lease from a trusted `PageExecutionContext`.
5. A runtime-generated `leaseId`, rather than a model-visible task identifier, owns the page execution.
6. Page state transitions use locking, compare-and-set semantics, and atomic persistence.
7. Structured completion/failure and immutable attempt history preserve root causes.
8. Multi-page concurrency is implemented only after the single-page state machine and recovery paths are proven.

## Capability Model

| Capability | Parent | Page worker |
| --- | --- | --- |
| Prepare source/run | Yes | No |
| Select/start pages | Yes | No |
| Delegate child | Internal parent adapter only | No |
| Resolve run/page/lease | Runtime | Runtime |
| Inspect allowed page image | No direct path | `imageKind` enum only |
| Read references/page inputs | General orchestration as needed | Page-scoped structured read |
| Write page artifacts | No | Page-scoped structured write |
| Run editppt | Orchestration operations | Allowlisted page actions |
| Complete/fail execution | No | Structured operation |
| Finalize/upload | Yes | No |

Schema hiding and server authorization are both required. Hiding tools reduces accidental calls; server authorization protects the invariant if registration or schema filtering regresses.

## Execution Lifecycle

```text
pending
  -> starting      runtime creates executionId/leaseId under lock
  -> dispatched    childTaskId is bound after child creation
  -> running       child begins page-scoped actions and heartbeat
  -> recording     runtime validates context hashes and artifacts
  -> completed
  -> accepted

starting | dispatched | running | recording
  -> failed
  -> pending        bounded retry for eligible failures
  -> blocked        invariant/security failure or exhausted deterministic attempts
```

The runtime must never claim that `childTaskId` owns a lease before that task exists. The lease is created independently and later bound to the child for audit and liveness checks.

## Failure Semantics

| Error class | Retry policy | State effect |
| --- | --- | --- |
| Runtime invariant / nested parent operation | Never automatic | `blocked` |
| Artifact scope or context hash violation | Never automatic | `blocked` |
| Same deterministic page failure twice | Stop | `blocked` |
| Worker exits without complete/fail | Reconcile once after terminal proof | `failed` then bounded retry |
| Provider 429/5xx/network timeout | Bounded backoff | Keep/retry attempt as defined |
| Validation failure | New attempt only after preserving diagnostics | `failed` or `blocked` by budget |
| Lost lease/heartbeat | CAS reclaim after proof | `failed` then `pending` if eligible |

`PAGE_NOT_RECORDED` is not a root-cause code. It may appear only as a parent-facing summary derived from a structured worker failure or missing terminal result.

## Delivery Phases

### P0: Stop the current production failure

- Split the worker toolset from the full SIM toolset.
- Add server-side rejection for parent operations in child context.
- Embed worker instructions directly in the child goal.
- Return structured child completion/failure.
- Add real registry/executor integration tests for child capabilities.

### P1: Establish the correct runtime boundary

- Persist `PageExecutionContext` and runtime-owned lease IDs.
- Make claim, transition, completion, and recovery atomic.
- Add page-scoped image, file, and editppt action tools.
- Add attempt history, heartbeat, restart recovery, and legacy lease reconciliation.
- Remove internal identities and paths from worker-facing schemas.

### P2: Restore intended multi-page concurrency

- Replace synchronous one-page-at-a-time delegation with asynchronous start/status/join operations.
- Enforce `max_concurrent_pages` in the scheduler.
- Isolate page failures and keep accepted pages immutable.
- Validate the complete eight-page fixture and final deck assembly.

## Review Gates

P0 is not complete if the child can still resolve a parent-only tool through any registry alias or handler path. P1 is not complete if a model-supplied string can select a local file, shell command, lease, or page identity. P2 is not complete if tests only assert returned metadata without observing overlapping active page executions.

The implementation must preserve unrelated dirty-worktree changes and must not solve the incident by increasing delegation depth.
