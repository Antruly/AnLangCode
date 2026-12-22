# Agent-Native 垂直切片（`std.agent`）

本文记录 AnLang Agent-Native 垂直切片（Antruly/AnLang Issue #18）的设计、当前状态、
错误诊断与未验证项。实现位于标准库模块 `std.agent`（`anlang/lib/std/agent.anl`，
纯 AnLang，不新增编译器或运行时原语，不使用 `unsafe` 或 `ptr.*`），测试入口为
`make agent-native-test`（`tests/agent_native_smoke.py`）。

## 1. 目标与范围

第一个垂直切片聚焦 Agent 工具调用的三个最小必要能力，并保持确定性与可回放：

1. **类型化工具 schema 与参数校验**：声明并规范化工具名称、版本、效果与字段
   类型/约束；按 schema 校验运行时 JSON 参数并输出规范 JSON。
2. **最小权限策略**：显式声明允许的 `tool` + `effect` 精确配对与 `max_calls`
   调用预算；默认拒绝，策略与 schema 任一畸形都返回结构化拒绝/错误。
3. **防篡改可回放审计日志**：对每次策略决策追加规范事件，使用 HMAC-SHA256
   与前一条链哈希串联；支持仅校验日志完整性、以及结合策略确定性重放每个决策。

本切片提供纯函数式原语，不执行真实工具、不访问网络/文件系统、不管理进程级
状态；调用方把 `gate_result` 返回的新日志持久化或传递给下一次调用。

## 2. 公共 API

`std.agent` 的结果类型为枚举：

- `schema_result`：`ok canonical` / `err code detail`
- `args_result`：`ok canonical` / `err code detail`
- `policy_result`：`ok canonical` / `err code detail`
- `decision`：`allow` / `deny code detail`
- `gate_result`：`allow log` / `deny log code detail` / `err code detail`
- `replay_result`：`ok events head` / `err code seq detail`

公开函数：

- `tool_schema_canonical(spec_json) -> schema_result`：校验 `anlang.tool/1`
  声明并返回规范 JSON。根对象仅允许 `name`、`version`、`effect`、`fields`
  （以及固定值 `"schema":"anlang.tool/1"`）；字段类型为 `string`、`u64`、
  `bool`，`required` 必填；`string` 支持 `min_len`/`max_len`，`u64` 支持
  `min`/`max`，`bool` 不接受额外边界键。拒绝未知键、重复或非法字段名、
  越界边界与超限输入。
- `tool_args_validate(schema_json, args_json) -> args_result`：按 schema 校验
  JSON 对象参数，返回按 schema 字段顺序、仅包含已提供字段的规范 JSON。
- `policy_canonical(spec_json) -> policy_result`：校验 `anlang.policy/1` 声明
  （`allow` 数组为精确 `tool`/`effect` 对，无通配符；`max_calls` 为调用预算）
  并返回规范 JSON；拒绝未知键与重复规则。
- `policy_authorize(policy_json, schema_json, calls_so_far) -> decision`：
  按默认拒绝原则授权；先检查预算，再匹配工具与效果，分别以
  `denied_tool`、`denied_effect` 拒绝。
- `audit_gate(log, key, actor, policy_json, schema_json, args_json) -> gate_result`：
  校验输入、验证既有日志链、评估策略（默认拒绝 + `max_calls`），然后追加
  一条规范 HMAC-SHA256 链式审计事件（记录 allow/deny）。任何失败返回结构化
  错误且不修改输入日志；成功时返回包含新日志的 `allow`/`deny` 结果。
- `audit_verify(log, key) -> replay_result`：校验日志格式、规范事件与
  HMAC-SHA256 链，不重新评估策略；返回事件数与链头哈希。
- `audit_replay(log, key, policy_json) -> replay_result`：在 `audit_verify`
  基础上按策略确定性重放每个记录决策；不一致返回 `replay_mismatch` 与事件序号。
- `audit_count(log) -> u64`、`audit_head(log) -> string`：返回有效事件数与链头哈希。
- 常量/上限查询：`max_fields`（32）、`max_schema_bytes`（65536）、
  `max_args_bytes`（65536）、`max_policy_rules`（64）、`max_policy_calls`
  （1000000）、`max_events`（1024）、`max_log_bytes`（4194304）、
  `max_name_len`（64）、`max_actor_len`（128）、`max_key_len`（1024）、
  `max_string_len`（65536）、`default_string_max`（4096）、`max_version`
  （4294967295）、`tag_schema`（`anlang.tool/1`）、`tag_policy`
  （`anlang.policy/1`）、`zero_hash`（64 个 `0`）。

## 3. 确定性规范化与序列化

- 规范化输出使用固定字典序键、补全默认值/省略未提供字段，并严格按 schema
  字段顺序序列化；相同输入在参考解释器与原生后端产生逐字节一致的输出。
- 规范化结果是不动点：对已规范化输出再次调用得到相同字符串。
- 所有 JSON 解析基于 `std.json`，HMAC 与常量时间比较基于 `std.crypto`
  （`crypto.hmac_sha256_hex_or`、`crypto.ct_equal`），没有新增 Core 指令。

## 4. 审计日志格式与链

每条事件占一行：

```text
<规范事件 JSON>\t<64 位小写十六进制 HMAC>\n
```

事件 JSON 的字段固定为 `actor`、`args`、`code`、`decision`、`detail`、
`effect`、`seq`、`tool`、`version`，键按字典序输出；`decision` 为 `allow`
或 `deny`，`allow` 时 `code` 为 0 且 `detail` 为空串。

链哈希计算为：

```text
HMAC-SHA256(key, prev_hash + "\n" + body_line)
```

其中 `prev_hash` 初始为 `zero_hash`（64 个 `0`），之后为上一行末尾的
64 位十六进制哈希。HMAC key 长度为 1–1024 字节；key 仅参与 HMAC 计算，
不写入事件体或日志行。

校验路径：

- `audit_verify` 逐行检查换行/制表符结构、64 位小写十六进制哈希、HMAC
  常量时间比较、事件规范形式（字段集合、标识符、序号递增、`allow`/`deny`
  与 `code`/`detail` 一致性）与链连续性。
- `audit_replay` 另外按策略与序号重新计算每个事件应有的决策，
  与记录不一致时返回 `replay_mismatch`。
- 篡改事件体（即使重算有效 HMAC 链以翻转决策）会被 `audit_replay` 捕获；
  仅篡改哈希链会被 `audit_verify` 以 `audit_tampered` 捕获。

## 5. 诊断与错误码

错误以 `u64` 稳定码返回，`error_name(code)` 给出稳定名称（未知码返回
`unknown`）；`detail` 为稳定短标识或字段/路径（如 `schema`、`args`、
`policy`、`key`、`actor`、`fields`、`fields[0]`、`allow[0]`、`version`、
`max_calls`、`hash`、`tab`、`empty`、`unterminated`、`canonical`、
`duplicate rule`、具体字段名等）。

| 码 | 名称 | 含义 |
|---|---|---|
| 0 | `ok` | 成功 |
| 1 | `invalid_json` | 输入 JSON 语法错误 |
| 2 | `invalid_argument` | API 参数非法（key/actor/输入尺寸等） |
| 3 | `invalid_schema` | 工具 schema 声明非法 |
| 4 | `unknown_field` | 对象出现未知键或未知参数 |
| 5 | `missing_field` | 缺少必填字段/成员 |
| 6 | `type_mismatch` | JSON/类型不匹配 |
| 7 | `range` | 值越界 |
| 8 | `denied_tool` | 策略未允许该工具 |
| 9 | `denied_effect` | 策略未允许该工具对应效果 |
| 10 | `budget_exceeded` | `max_calls` 预算耗尽 |
| 11 | `audit_format` | 审计日志格式或规范形式非法 |
| 12 | `audit_tampered` | 审计日志哈希链校验失败 |
| 13 | `replay_mismatch` | 确定性策略重放与记录决策不一致 |
| 14 | `limit_exceeded` | 超出配置/大小上限 |
| 15 | `invalid_policy` | 权限策略声明非法 |

## 6. 当前状态与验证

- 状态：v1 垂直切片已实现，`make agent-native-test` 通过 66 项检查，输出
  `agent native smoke ok: ...` 成功行；该目标已接入 `Makefile`、
  `.github/workflows/ci.yml`、`scripts/check_sync.py`、`docs/AI_TOOLING.md`、
  `docs/STDLIB.md`（仓库与 `anlang/` 子模块逐字节一致）与标准库证据清单。
- 测试覆盖：正例与负例（畸形 JSON、未知/缺失字段、类型/范围错误、超限、
  非法 schema/policy 与重复规则、默认拒绝、工具/效果拒绝、预算耗尽、日志
  截断/非规范/篡改/策略重放不一致、key/actor 边界），解释器与原生后端逐行
  对拍；期望输出由独立 Python 参考模型（含 HMAC-SHA256 链）生成并逐字节比较。
- 确定性与泄漏检查：原生二进制两次运行输出逐字节一致；在 ASan/LSan 下运行
  无报告；测试检查 `agent.anl` 源码不含 `unsafe`/`ptr.*`。
- 测试 fixture 使用固定测试密钥；事件体与日志结构不包含 HMAC key。

## 7. 未验证项与限制

- 仅在当前 Linux x86_64 宿主机上验证解释器与 clang 原生双后端；Windows、
  macOS、BSD 未单独验证。
- 不包含真实工具执行器、进程/网络/文件 IO 集成或会话/记忆/协作原语；
  日志持久化、并发追加与崩溃恢复由调用方负责。
- 不提供审计日志机密性（仅完整性与防篡改）、密钥管理/轮换或跨进程密钥
  隔离；HMAC key 为调用方传入的字符串。
- 未建立独立性能基准/吞吐门禁与固定种子 fuzz 语料；当前为功能与负例 smoke。
- 非标准 JSON Schema/OpenAPI 兼容层；schema 声明是本切片自定义的
  `anlang.tool/1` 子集。
- 未接入 MCP 工具调用路径、VS Code 扩展或编译器诊断目录。

## 8. 记忆存储垂直切片（`std.agent_memory`）

在 `std.agent` 的工具 schema/权限策略/审计日志之上新增纯 AnLang 记忆存储模块
`std.agent_memory`（`anlang/lib/std/agent_memory.anl`），测试入口为
`make agent-memory-test`（`tests/agent_memory_smoke.py`）。当前仓库可读的
Issue #18 迁移记录（原 PR #22 `std.set`）未包含 memory 的更具体声明，因此本
切片按任务契约与既有 `std.agent` 约定实现；不新增编译器或运行时原语，不使用
`unsafe`/`ptr.*`，跨模块导入和解释器/原生双后端输出逐字节一致。

### 8.1 数据模型与语义

- 存储是不可变规范 JSON 字符串（标签 `anlang.memory/1`）：
  `{"memory":"anlang.memory/1","records":[...],"updates":N}`。
- 每条 typed 记录属于一个命名空间：`ns` + `key` 唯一标识记录，类型为
  `string`、`u64` 或 `bool`，并带逐记录 `version`；根 `updates` 为成功变更
  （set 或 delete）的单调计数。
- 记录对象固定键序为 `key`、`ns`、`type`、`value`、`version`；`records`
  按 `(namespace, key)` 的 UTF-8 字节字典序严格升序排列且不得重复。
- 命名空间与 key 非空，最长分别为 64 / 128 字节，仅接受 ASCII
  `[A-Za-z0-9_.-]`。string 值最长 4096 字节。
- `memory_new()` 返回规范空存储；所有变更函数（`memory_set_string` /
  `memory_set_u64` / `memory_set_bool` / `memory_delete`）返回新存储字符串，
  失败时返回结构化错误且不修改输入；`memory_canonical(store)` 校验并逐字节
  返回规范存储。
- `memory_get(store, ns, key) -> get_result` 返回 `ok_string`/`ok_u64`/
  `ok_bool`（含值与该记录版本）或 `not_found`；`memory_delete` 删除现存记录
  并递增 `updates`，缺失返回 `not_found`。
- 新建记录版本为 1、`updates` 加 1；同类型覆盖使记录版本加 1、`updates`
  加 1（即使写入相同值也递增）；跨类型覆盖拒绝为 `type_mismatch`。
- `memory_list(store, ns)` 返回该命名空间规范记录数组与数量；
  `memory_keys(store, ns)` 返回规范 key 数组；`memory_namespaces(store)` 返回
  排序后的命名空间数组；`memory_stats(store)` 返回记录数、命名空间数、
  `updates` 与规范存储字节数。

### 8.2 规范序列化与确定性

- 固定根键序 `memory`/`records`/`updates` 与固定记录键序，所有字符串使用
  `std.json.quote` 规范化转义（包括引号、反斜杠、控制字符与 UTF-8）。
- 读取存储时必须严格等于由解析结果重建的规范文本；空白差异、键序/记录序
  重排、非规范转义、未知/缺失字段、错误标签、重复/乱序记录与超限返回
  `invalid_store`（容量类错误返回 `limit_exceeded`）。
- 同一输入序列在解释器与原生 LLVM 后端产生逐字节相同的规范 JSON；原生二次
  运行输出一致，ASan/LSan 无报告。

### 8.3 容量上限与稳定错误码

常量：`max_records`（8，跨命名空间总记录数）、`max_namespace_len`（64）、
`max_key_len`（128）、`max_value_len`（4096）、`max_store_bytes`（262144）、
`tag_memory`（`anlang.memory/1`）。

| 码 | 名称 | 含义 |
|---|---|---|
| 0 | `ok` | 成功 |
| 1 | `invalid_store` | 存储格式非 JSON/非规范、字段/排序/标签/版本非法 |
| 2 | `invalid_namespace` | 命名空间为空、超长或含非法字符 |
| 3 | `invalid_key` | key 为空、超长或含非法字符 |
| 4 | `not_found` | get/delete 目标记录不存在 |
| 5 | `type_mismatch` | set 试图改变已有记录类型 |
| 6 | `limit_exceeded` | 记录数/值长度/存储字节/版本或更新计数上限 |

诊断 `detail` 为稳定短标识：`empty`、`json`、`root`、`tag`、`updates`、
`records`、`record`、`ns`、`key`、`type`、`value`、`version`、`sort`、
`canonical`、`store`。参数校验顺序固定为命名空间、key、string 值长度，然后
解析校验存储；`error_name(code)` 返回稳定名称（未知码为 `unknown`）。

### 8.4 当前状态与未验证项

- 状态：`make agent-memory-test` 通过 76 项检查并输出
  `agent memory smoke ok: ...`；覆盖正例、负例（非法存储/标识符/类型冲突/
  容量/值长度/非规范序列化）与边界（64/128 字节标识符、4096/4097 string、
  7/8/9 条记录容量与满容量覆盖），并包含跨模块 helper 导入调用、解释器与
  原生逐字节对拍、Python 参考模型、原生确定性重跑与 ASan/LSan；源码检查确认
  无 `unsafe`/`ptr.*` token。
- 未验证项：仅在当前 Linux x86_64 宿主机验证解释器与 clang 原生双后端，
  Windows/macOS/BSD 未单独验证；未提供持久化/文件存储、并发访问、跨进程锁、
  事务、过期/TTL、压缩或性能基准；容量上限 8 条记录为有界垂直切片默认值，
  更大工作集与索引结构未验证；未接入 `audit_gate` 自动记录/回放记忆变更，
  未接入 MCP 或 VS Code 扩展。

## 9. 确定性执行与重放垂直切片（`std.agent_journal`）

RFC item 5（确定性执行与重放）的纯 AnLang 实现位于 `anlang/lib/std/agent_journal.anl`
（`std.agent_journal`），测试入口为 `make agent-journal-test`
（`tests/agent_journal_smoke.py`）。该切片接在已合入的 `std.agent` 审计日志与
`std.agent_memory` 之上，不新增编译器或运行时原语，不使用 `unsafe`/`ptr.*`，
跨模块导入与解释器/原生双后端输出逐字节一致。

### 9.1 数据模型与规范格式（`anlang.journal/1`）

- 日志是不可变规范 JSON 字符串：
  `{"cursor":C,"digest":"...","events":[...],"journal":"anlang.journal/1","phase":"record|replay","pos":P,"seed":S,"time":T}`
- 根键与事件键均按固定字典序输出；每个事件固定为
  `{"kind":K,"name":N,"seq":I,"type":"string|u64|bool","value":V}`。
- 事件类别 `kind` 为 `model_call`、`tool_call`、`io`、`time`、`random`；载荷
  类型 `type` 为 `string`、`u64`、`bool`；`time`/`random` 事件载荷必须为 `u64`。
- `seq` 从 1 开始连续递增，事件名称非空且仅接受 ASCII `[A-Za-z0-9_.-]`（最长
  64 字节）；string 载荷最长 4096 字节。
- `digest` 是不含自身成员的规范体
  `{"cursor":...,"events":...,"journal":"anlang.journal/1","phase":...,"pos":...,"seed":...,"time":...}`
  的 SHA-256 小写十六进制摘要；任何字节改动、摘要不匹配或非规范重序列化都被
  稳定错误码拒绝。

### 9.2 确定性时间与随机数游标

- 日志携带冻结时间 `time`（u64），`journal_record_time(journal, name)` 记录
  该冻结值；多次时间事件返回相同值，重放时重新校验记录值等于 `time`。
- 随机值由 `mix64(seed + cursor)`（SplitMix64 混合，u64 回绕语义）确定性生成，
  `journal_record_random(journal, name)` 生成并记录载荷后 `cursor` 加 1；
  时间与效果事件不推进随机游标。重放阶段从 `cursor=0` 重新计算并校验每个
  random 事件的记录值，不一致返回 `tampered`。

### 9.3 记录与重放阶段

- `journal_new(seed, frozen_time) -> string` 返回空 record 日志。
- 记录 API：`journal_record_string`、`journal_record_u64`、`journal_record_bool`
  （仅接受 `model_call`/`tool_call`/`io` 效果事件）、`journal_record_time`、
  `journal_record_random`，均返回 `step_result`（新日志、序号与事件载荷）。
- `journal_begin_replay(journal) -> journal_result` 将校验通过的 record 日志
  转为 replay 阶段（`phase="replay"`、`pos=0`、`cursor=0`）。
- `journal_replay_event(journal, kind, name, vtype) -> step_result` 按调用期望
  校验当前事件（kind/name/type 不一致返回 `replay_mismatch`），重算并校验
  time/random 确定性值，推进 `pos`/`cursor`，直接返回记录载荷值而不产生真实
  副作用调用；事件耗尽返回 `replay_mismatch`/`end`。
- `journal_canonical` 严格校验规范形式；`journal_verify` 校验摘要并重算全部
  time/random 确定性值；`journal_stats` 返回各 kind 计数、`cursor`、`pos` 与
  规范字节数。

### 9.4 容量上限与稳定错误码

常量：`max_events`（16）、`max_journal_bytes`（65536）、`max_name_len`（64）、
`max_value_len`（4096）、`tag_journal`（`anlang.journal/1`）；阶段/类别/类型
常量查询为 `phase_record`/`phase_replay`、`kind_*`、`type_*`。
## 10. 多 Agent 协作垂直切片（`std.agent_collab`）

在 `std.agent` 与 `std.agent_memory` 之上新增纯 AnLang 多 Agent 协作模块
`std.agent_collab`（`anlang/lib/std/agent_collab.anl`），测试入口为
`make agent-collab-test`（`tests/agent_collab_smoke.py`）。本切片按任务契约与
既有 Agent-Native 约定实现；不新增编译器或运行时原语，不使用 `unsafe` 或
`ptr.*`，跨模块导入和解释器/原生双后端输出逐字节一致。当前仓库可读的
Issue #18 迁移记录未包含协作原语的更具体声明，因此以本切片契约为准。

### 10.1 数据模型与语义

- 协作状态是不可变规范 JSON 字符串（标签 `anlang.collab/1`），根键固定为
  `channels`、`format`、`history`、`tasks`；所有变更函数返回新状态字符串与
  本次变更写入的 1-based 历史序号，失败返回结构化错误且不修改输入状态。
  校验函数 `collab_canonical(state) -> canonical_result` 严格校验并逐字节
  返回规范状态；`collab_new()` 返回规范空状态。
- 命名频道：`channel_create(state, channel, cap, agent)` 创建容量
  `1..max_channel_cap` 的有界频道并校验名称与 agent；频道名唯一。每个频道
  对象键序固定为 `cap`、`messages`、`name`，`channels` 按频道名的 UTF-8
  字节字典序严格升序排列。
- typed 消息：`message_send_string` / `message_send_u64` / `message_send_bool`
  发送 `string` / `u64` / `bool` 消息；消息对象键序固定为 `body`、`channel`、
  `kind`、`seq`、`sender`，频道内消息按 `seq` 严格升序（FIFO）。频道已满时
  发送返回稳定 `backpressure` 错误码（detail `channel`）。
  `message_recv(state, channel, receiver)` 接收最旧消息并按类型返回
  `recv_result` 的 `ok_string` / `ok_u64` / `ok_bool`（携带新状态、变更历史
  序号、原消息 `msg_seq`、`sender` 与值）或空频道 `not_found`（detail
  `message`）。
- 共享任务队列：`task_create(state, task, priority, agent)` 创建无 owner 的
  `open` 任务（`priority` 为 `u64`）；`task_claim` 由 agent 领取为 `active`
  并成为 owner；`task_set_status` 仅允许 owner 在 `active`/`blocked` 与
  `done` 之间按合法迁移修改状态（`done` 终态）；任务对象键序固定为
  `handoff`、`id`、`owner`、`priority`、`status`、`version`，`tasks` 按
  `(priority 降序, id 升序)` 确定性排列（不依赖哈希迭代顺序），
  `task_list_status` 按同一顺序过滤状态。
- 受控 handoff：`handoff_request(state, task, from_agent, to_agent)` 仅允许
  当前 owner 对 `active`/`blocked` 且无待处理 handoff 的任务发起（禁止自
  handoff）；`handoff_accept` 仅允许指定目标 agent 接受并成为新 owner，
  `handoff_reject` 仅允许目标 agent 拒绝且 owner 不变；存在待处理 handoff
  时 `task_set_status` 返回 `conflict`。成功 handoff 均递增任务版本并记录
  历史。
- 历史与查询：每次成功变更追加一条历史事件（键序 `agent`、`channel`、
  `detail`、`kind`、`seq`、`task`；事件种类 `channel_created`、
  `message_sent`、`message_received`、`task_created`、`task_claimed`、
  `task_status_changed`、`handoff_requested`、`handoff_accepted`、
  `handoff_rejected`），`seq` 连续递增。`history_get(state, seq)` 按 1-based
  序号查询，`history_list`/`history_count` 返回规范数组与数量；
  `channel_get`/`channel_list`、`task_get`/`task_list`/`task_list_status`
  与 `collab_stats` 返回频道、任务、历史及状态计数/字节数统计。
- 结果类型：`collab_result`（`ok state seq` / `err code detail`）、
  `recv_result`、`canonical_result`、`list_result`（`ok canonical count`）、
  `item_result`（`ok canonical`）、`stats_result`（`ok channels messages
  tasks open active blocked done pending_handoffs history bytes`）、
  `count_result`（`ok count`）。

### 10.2 规范序列化与确定性

- 固定键序、频道名升序、任务优先级/标识降序升序、消息与历史序号升序，
  所有字符串经 `std.json.quote` 规范化转义；无哈希遍历依赖。
- 严格规范校验要求输入 JSON 语法有效、根键集合精确、内容与重建的规范文本
  逐字节一致：空白/键序/转义等非规范序列化返回 `invalid_state`（detail
  `canonical`）；根结构/标签/频道/消息/任务/历史/排序/容量/跨引用等分别返回
  稳定 detail（如 `empty`、`json`、`root`、`tag`、`channels`、`cap`、
  `messages`、`kind`、`body`、`channel`、`seq`、`sort`、`owner`、`handoff`、
  `version`、`id`、`agent`、`detail`、`event`、`task`、`message`），容量上限
  返回 `limit_exceeded`。
- 同一输入序列在解释器与原生 LLVM 后端产生逐字节相同输出，原生二次运行
  结果一致。

### 10.3 容量上限与稳定错误码

常量：`max_channels`（8）、`max_tasks`（8）、`max_channel_cap`（8）、
`max_history`（64）、`max_message_len`（4096 字节，仅 string 消息体）、
`max_name_len`（64）、`max_agent_len`（64）、`max_task_len`（64）、
`max_state_bytes`（262144）、`tag_collab`（`anlang.collab/1`）。频道名/agent/
任务标识非空且仅接受 ASCII `[A-Za-z0-9_.-]`。

| 码 | 名称 | 含义 |
|---|---|---|
| 0 | `ok` | 成功 |
| 1 | `invalid_journal` | 存储格式非 JSON/非规范、字段/序号/游标/阶段不变量非法 |
| 2 | `invalid_kind` | 未知或当前操作不允许的事件类别 |
| 3 | `invalid_name` | 事件名称为空、超长或含非法字符 |
| 4 | `invalid_type` | 未知载荷类型 |
| 5 | `invalid_value` | 非法载荷值 |
| 6 | `limit_exceeded` | 事件数/名称/载荷/日志字节上限 |
| 7 | `invalid_phase` | 当前阶段不允许该操作 |
| 8 | `replay_mismatch` | 重放事件与调用期望不一致或事件耗尽 |
| 9 | `tampered` | 摘要不匹配或 time/random 确定性值被篡改 |

诊断 `detail` 为稳定短标识（如 `empty`、`json`、`root`、`tag`、`phase`、`seed`、
`time`、`cursor`、`pos`、`digest`、`events`、`event`、`kind`、`name`、`seq`、
`type`、`value`、`end`、`journal`）；`error_name(code)` 返回稳定名称（未知码
返回 `unknown`）。

### 9.5 当前状态与未验证项

- 状态：`make agent-journal-test` 通过 122 项检查并输出
  `agent journal smoke ok: ...`；覆盖正例记录→重放一致、冻结时间与确定性随机
  序列、期望不匹配与篡改拒绝（空白/键序/摘要/值/类别名称/序号/游标/阶段）、
  容量与边界（16 事件、64/65 字节名称、4096/4097 字节载荷、64 KiB 日志上限）、
  非法日志负例、跨模块 helper 导入、解释器/原生逐字节对拍、原生二次运行确定性、
  独立 Python 参考模型比对与 ASan/LSan；源码检查确认无 `unsafe`/`ptr.*`。
- 未验证项：仅在当前 Linux x86_64 宿主机验证解释器与 clang 原生双后端，
  Windows/macOS/BSD 未单独验证；摘要为无密钥 SHA-256，不提供机密性或抗重算
  摘要的主动攻击者模型，仅检测结构/确定性篡改（调用方期望值用于 effect 载荷
  校验）；未提供持久化/文件存储、压缩、并发追加、跨进程锁或性能基准；未接入
  真实工具执行器/MCP 工具调用路径/VS Code 扩展。
| 1 | `invalid_state` | 状态 JSON/字段/排序/跨引用/标签非法或非规范 |
| 2 | `invalid_argument` | API 参数非法（如 agent 标识） |
| 3 | `invalid_channel` | 频道名非法或容量为 0 |
| 4 | `invalid_task` | 任务标识非法 |
| 5 | `not_found` | 频道、任务、消息或历史序号不存在 |
| 6 | `backpressure` | 频道缓冲已满 |
| 7 | `denied` | owner 或 handoff 目标校验拒绝 |
| 8 | `conflict` | 频道/任务重复或 handoff 状态冲突 |
| 9 | `limit_exceeded` | 容量、长度或状态字节上限超限 |
| 10 | `invalid_status` | 任务状态名非法或迁移不允许 |

`error_name(code)` 返回稳定名称（未知码为 `unknown`）。

### 10.4 当前状态与未验证项

- 状态：`make agent-collab-test` 通过 170 项检查并输出
  `agent collab smoke ok: 170 checks ...`；覆盖正例（频道/消息/任务/
  handoff/历史/统计）、负例（非法参数/标识符/状态/迁移/权限/handoff/非规范
  序列化）、边界（64 字节标识符、8 容量频道与 4096/4097 string、7/8/9 条
  频道与任务、64/65 条历史、cap 0/9）、背压、确定性重跑、解释器与原生逐字节
  对拍、独立 Python 参考模型、跨模块导入（helper 模块）以及 ASan/LSan；
  源码检查确认无 `unsafe`/`ptr.*` token。
- 未验证项：仅在当前 Linux x86_64 宿主机验证解释器与 clang 原生双后端，
  Windows/macOS/BSD 未单独验证；模型是纯函数式不可变状态字符串，不提供真实
  并发/线程/进程通信、网络传输、持久化、崩溃恢复、跨进程锁、事务或性能
  基准；容量上限（8 频道/8 任务/64 历史）为有界垂直切片默认值，更大工作集
  与索引结构未验证；未接入 `std.agent` 审计日志、MCP 或 VS Code 扩展。
