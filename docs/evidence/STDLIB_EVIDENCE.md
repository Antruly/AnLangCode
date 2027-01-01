# 标准库验收证据仪表盘（STDLIB_EVIDENCE）

本文件由 `tests/stdlib_evidence_smoke.py --write` 从仓库事实生成，禁止手工填写或留空。

- 标准库模块数：70（逐项来自 `anlang/lib/std/*.anl` 的 `(module ...)` 声明；与证据表行数及 MCP `List 70 standard library modules` 计数一致）
- 文档同步：`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 逐字节一致（`make sync-test` 同步检查）
- 证据基线提交（anlang 子模块）：`042546b`（2027-01-01）
- 验证平台：Linux x86_64；Windows/macOS/BSD 真实路径见各模块“未证明项”与 `audit/backlog/STDLIB_EVIDENCE.md`
- CI 远端：本分支未推送，GitHub Actions 结果待运行；`.github/workflows/ci.yml` 的独立 `stdlib-evidence` job 运行 `make stdlib-evidence-test`
- 复现命令：`make stdlib-evidence-test`（默认校验并 fresh 运行关键 smoke）
- 原始数据：`docs/evidence/logs/*.log`

## 1. 方法与判定口径

- **模块/能力**：覆盖全部 70 个 `anlang/lib/std` 模块；能力摘要对应 `docs/STDLIB.md` 的公开 API 范围。
- **测试命令**：全部为仓库中真实存在的 Makefile 目标；脚本逐项解析 `Makefile` 确认目标存在。
- **双后端标记**：由脚本扫描每个目标的 Makefile 命令与测试源码，确认同时包含解释器 `run` 与原生 `build` 路径；含 `LD_PRELOAD`/`libasan` 的目标标记 ASan/LSan。
- **安全/负例测试**：列出该模块测试中实际存在的非法句柄、越界、畸形输入、fuzz/向量/中止等负例；不足部分写入未证明项与 audit backlog。
- **性能数据**：仅登记仓库已有基准/测量输出；未建立性能门禁的模块明确写“无独立性能门禁”。
- **commit**：逐模块取 `anlang` 子模块中该 `lib/std/<module>.anl` 的真实最后一次提交（`git -C anlang log -1 --format=%h -- lib/std/<module>.anl`），不复用过期 SHA。
- **CI 结果**：仅本轮实际重跑并匹配 marker 的目标写 `本地 PASS (fresh: <target>)`；未重跑目标一律如实写“本轮未重跑”（历史 log marker 仅作校验，不冒充本轮 PASS）；GitHub Actions 尚未运行，不伪造远端结果。
- **未证明项**：记录平台、性能、fuzz、协议/实现覆盖缺口；具体可执行任务见 `audit/backlog/STDLIB_EVIDENCE.md`。

关键 smoke 判定：`make stdlib-evidence-test` 每次重新运行 fresh 目标并比对原始 marker，刷新 `docs/evidence/logs/<target>.log`（对易变耗时/temp 路径做确定性规范化以保证 `--write` 幂等）；logged 目标不重跑，只校验 `docs/evidence/logs/<target>.log` 中的历史 marker，并在矩阵中明确标注“本轮未重跑”。另在本脚本内实际执行 `std.io` 扩展输出、`std.bit` u32/u64 扩展函数、`std.testing` 正/负断言（含 abort 失败路径）的解释器与原生双后端测试。

## 2. 模块证据矩阵

| 模块/能力 | 测试命令 | 双后端标记 | 安全/负例测试 | 性能数据（如有） | commit | CI 结果 | 关联 open issue | 未证明项 |
|---|---|---|---|---|---|---|---|---|
| `std.agent` Agent-Native 垂直切片：类型化工具 schema/参数校验、最小权限策略、HMAC 审计日志 | `make agent-native-test` | 解释器+原生（I+N）+ASan/LSan | schema/参数未知键/缺失/类型/范围/超限、默认拒绝/效果拒绝/预算耗尽、日志篡改/非规范/截断与策略重放不一致，源码无 unsafe/ptr.* | 无独立性能门禁 | `3af1a8c` | 本地 PASS (fresh: agent-native-test)；GitHub Actions 待运行（分支未推送） | AnLang Code #18 | 仅宿主机 Linux x86_64 双后端 smoke；无跨平台、持久化、密钥轮换或工具执行器集成证据 |
| `std.agent_memory` Agent 记忆存储垂直切片：命名空间化 string/u64/bool 类型记录、get/set/delete/list、版本与更新计数、规范 JSON | `make agent-memory-test` | 解释器+原生（I+N）+ASan/LSan | 非法存储/非规范序列化/非法命名空间与 key/类型冲突/容量与值长度边界/缺失记录，源码无 unsafe/ptr.*；跨模块导入双后端对拍 | 无独立性能门禁 | `3c1d284` | 本轮未重跑（命令与测试脚本已校验: agent-memory-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #18（memory 细则由切片定义） | 仅宿主机 Linux x86_64 双后端 smoke；无跨平台、持久化/并发/事务/TTL 或性能证据 |
| `std.agent_journal` 确定性执行与重放垂直切片：带序号 typed 事件、冻结时间/随机游标、记录/重放阶段、篡改检出、规范 JSON `anlang.journal/1` | `make agent-journal-test` | 解释器+原生（I+N）+ASan/LSan | 空白/键序/摘要/确定性值/类别名称/序号/游标/阶段篡改拒绝、期望不匹配、容量与日志字节边界、非法日志负例，源码无 unsafe/ptr.*；跨模块双后端对拍 | 无独立性能门禁 | `564c282` | 本轮未重跑（命令与测试脚本已校验: agent-journal-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #18（RFC item 5，细则由切片定义） | 仅宿主机 Linux x86_64 双后端 smoke；摘要无密钥，无持久化/并发/性能证据 |
| `std.agent_collab` 多 Agent 协作垂直切片：命名频道/typed 消息、受控 handoff、共享任务队列与确定性规范 JSON | `make agent-collab-test` | 解释器+原生（I+N）+ASan/LSan | 非法参数/状态/权限/非规范序列化/跨引用/容量与长度边界/背压，源码无 unsafe/ptr.*；跨模块导入与 Python 参考模型双后端对拍 | 无独立性能门禁 | `bb8863e` | 本轮未重跑（命令与测试脚本已校验: agent-collab-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #18（协作细则由切片定义） | 仅宿主机 Linux x86_64 双后端 smoke；无跨平台、真实并发/进程通信、持久化或性能证据 |
| `std.anio` anio 异步事件循环/op 薄适配层 | `make anio-adapter-test anio-revendor-test async-anio-test provider-conformance-test` | 解释器+原生（I+N）+ASan/LSan | 陈旧/非法 loop 句柄、重复释放、未知 provider EINVAL、保留 provider ENOSYS | provider_perf_smoke.py 的 loop_ready 等延迟报告（非门禁） | `fa75a81` | 本轮未重跑（历史 log marker 已校验: async-anio-test）；本轮未重跑（命令与测试脚本已校验: anio-adapter-test, anio-revendor-test, provider-conformance-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15/#16；AnLang #11/#14/#19 | Windows/macOS/BSD 真实 provider 仅桩验证；CI 远端未运行 |
| `std.anio_op_tcp` anio op-TCP 适配层 | `make anio-revendor-test` | 解释器+原生（I+N） | 薄适配层 smoke 含非法参数/句柄路径校验 | 无独立性能门禁 | `fa75a81` | 本轮未重跑（命令与测试脚本已校验: anio-revendor-test）；GitHub Actions 待运行（分支未推送） | AnLang #19 | 仅宿主机 Linux 双后端 smoke；无独立负例矩阵与性能数据 |
| `std.anio_pipe` anio pipe 适配层 | `make anio-revendor-test` | 解释器+原生（I+N） | 薄适配层 smoke 含非法参数/句柄路径校验 | 无独立性能门禁 | `fa75a81` | 本轮未重跑（命令与测试脚本已校验: anio-revendor-test）；GitHub Actions 待运行（分支未推送） | AnLang #19 | 仅宿主机 Linux 双后端 smoke；无独立负例矩阵与性能数据 |
| `std.anio_tcp` anio TCP 适配层 | `make anio-revendor-test` | 解释器+原生（I+N） | 薄适配层 smoke 含非法参数/句柄路径校验 | 无独立性能门禁 | `fa75a81` | 本轮未重跑（命令与测试脚本已校验: anio-revendor-test）；GitHub Actions 待运行（分支未推送） | AnLang #19 | 仅宿主机 Linux 双后端 smoke；无独立负例矩阵与性能数据 |
| `std.anio_udp` anio UDP 适配层 | `make anio-revendor-test` | 解释器+原生（I+N） | 薄适配层 smoke 含非法参数/句柄路径校验 | 无独立性能门禁 | `fa75a81` | 本轮未重跑（命令与测试脚本已校验: anio-revendor-test）；GitHub Actions 待运行（分支未推送） | AnLang #19 | 仅宿主机 Linux 双后端 smoke；无独立负例矩阵与性能数据 |
| `std.args` 命令行参数访问 | `make io-test` | 解释器+原生（I+N） | 越界 get 返回空串；原生/解释器参数注入对比 | 无独立性能门禁 | `6debe80` | 本地 PASS (fresh: io-test)；GitHub Actions 待运行（分支未推送） | AnLang #6 | Windows 原生参数路径仅由 win-suite-test 覆盖；无独立参数 fuzz |
| `std.array` u32 切片求和/计数/排序/旋转等 | `make test consistency-test` | 解释器+原生（I+N）+ASan/LSan | examples/stdlib/coverage.anl 覆盖 sort/reverse/swap/copy/binary_search 等主路径 | docs/BENCHMARKS.md 主基准包含 sum_u32/copy_u32/fill_u32 | `6debe80` | 本轮未重跑（历史 log marker 已校验: test, consistency-test）；GitHub Actions 待运行（分支未推送） | AnLang #9/#16 | 无独立 array smoke 目标（当前经 make test + consistency-test 覆盖）；空切片/越界回退负面未独立证明 |
| `std.async` epoll/io_uring/anio 事件循环与定时器 | `make async-test async-provider-test async-timer-test provider-conformance-test` | 解释器+原生（I+N）+ASan/LSan | 伪造/陈旧句柄、非法事件掩码、未知/保留 provider、超时边界 | provider_perf_smoke.py 确定性延迟报告（非严格 SLA） | `033928f` | 本轮未重跑（命令与测试脚本已校验: async-test, async-provider-test, async-timer-test, provider-conformance-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15/#16；AnLang #11 | kqueue/IOCP provider 在 Linux 返回 ENOSYS；macOS/BSD/Windows 真实路径未验证 |
| `std.backend` provider 选择与配置观测 | `make backends-test provider-conformance-test` | 解释器+原生（I+N） | 未知 provider、畸形配置行、重复键 last-wins、环境覆盖配置 | 无独立性能门禁 | `6debe80` | 本轮未重跑（命令与测试脚本已校验: backends-test, provider-conformance-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #3/#15；AnLang #16 | Windows 平台配置路径未单独验证 |
| `std.bit` 位运算与 u32/u64 位操作 | `make bit-ext-test bit-gray-test containers-test test stdlib-evidence-test` | 解释器+原生（I+N）+ASan/LSan | 0、1、u32/u64 最大值、非 2 的幂、两次位反转还原 | 无独立性能门禁 | `f59bc03` | 本地 PASS (fresh: bit-ext-test, containers-test)；本轮未重跑（历史 log marker 已校验: test）；本轮未重跑（命令与测试脚本已校验: bit-gray-test）；当前验收门禁（stdlib-evidence-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #16 | 无已知未证明项 |
| `std.bitset` 动态位集合 | `make containers-test` | 解释器+原生（I+N）+ASan/LSan | 零/非法句柄、容量边界、清空与首位/末位边界 | 无独立性能门禁 | `728a087` | 本地 PASS (fresh: containers-test)；GitHub Actions 待运行（分支未推送） | AnLang #2/#9 | 无独立 fuzz 与性能数据 |
| `std.codec` hex/base32/base58/base85/base64/Base45/punycode 等编解码 | `make codec-test base32-test base32hex-test base45-test base58-test b85-test ascii85-test quoted-printable-test punycode-test base64-mime-test z85-test base36-test crockford32-test zbase32-test base62-test` | 解释器+原生（I+N） | 非法字符/长度/尾部 padding 负例、Python 对拍、随机往返 | 无独立性能门禁 | `51fac87` | 本地 PASS (fresh: codec-test)；本轮未重跑（命令与测试脚本已校验: base32-test, base32hex-test, base45-test, base58-test, b85-test, ascii85-test, quoted-printable-test, punycode-test, base64-mime-test, z85-test, base36-test, crockford32-test, zbase32-test, base62-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #16 | 无独立吞吐基准 |
| `std.coro` 无栈协程状态机与 yield 语法 | `make coro-test coro-yield-test coro-sched-test coro-match-test coro-try-result-test` | 解释器+原生（I+N）+ASan/LSan | 非法槽位/句柄、取消与恢复负例、match result/enum/struct 模式与 (try ...) 错误传播负例、双后端输出一致 | coro-sched-test 输出 1k/10k 切换计时（captured log） | `6debe80` | 本地 PASS (fresh: coro-match-test, coro-try-result-test)；本轮未重跑（历史 log marker 已校验: coro-sched-test）；本轮未重跑（命令与测试脚本已校验: coro-test, coro-yield-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #14/#16；AnLang #11 | 跨平台协程后端与长期 CPU/RSS 门禁未建立 |
| `std.crypto` SHA/HMAC/AES-GCM/ChaCha20-Poly1305/HKDF/PBKDF2/Ed25519/X25519 | `make crypto-test crypto-safe-test crypto-sign-test aead-test` | 解释器+原生（I+N） | RFC/NIST 向量、篡改 tag/密文/签名、错误密钥/长度、SPKI pin 负例、zeroize | 无独立吞吐门禁（RFC 向量与常量时间检查为主） | `2aabfcb` | 本地 PASS (fresh: crypto-safe-test)；本轮未重跑（命令与测试脚本已校验: crypto-test, crypto-sign-test, aead-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#12；AnLang #10 | 无 1 MiB AEAD/hash/TLS 吞吐基准落库（Issue #12）；Windows provider 路径未验证 |
| `std.deque` u32 环形双端队列 | `make containers-test` | 解释器+原生（I+N）+ASan/LSan | 零/非法句柄、越界 get/set 回退、环回绕边界 | 无独立性能门禁 | `728a087` | 本地 PASS (fresh: containers-test)；GitHub Actions 待运行（分支未推送） | AnLang #2/#9 | 无独立 fuzz 与性能数据 |
| `std.env` 环境变量读取/设置/遍历 | `make io-test process-time-test` | 解释器+原生（I+N）+ASan/LSan | 缺失变量、unset 后 has、越界 entry/name/value、设置后回读 | 无独立性能门禁 | `0201ced` | 本地 PASS (fresh: io-test, process-time-test)；GitHub Actions 待运行（分支未推送） | AnLang #6 | Windows 环境遍历顺序与边界未单独验证 |
| `std.errno` POSIX errno 常量与名称映射 | `make os-net-test iocp-stub-test win-iocp-test provider-conformance-test` | 解释器+原生（I+N）+ASan/LSan | 未知 errno 返回 UNKNOWN、非法 fd 错误码、Linux stub ENOSYS | 无独立性能门禁 | `558c645` | 本轮未重跑（命令与测试脚本已校验: os-net-test, iocp-stub-test, win-iocp-test, provider-conformance-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #15；AnLang #11 | 非 Linux 平台 errno 数值差异未系统验证 |
| `std.fmt` 整数/浮点/进制/分组格式化 | `make fmt-base-test fmt-radix-test fmt-radix-i64-test fmt-grouped-test string-escape-test` | 解释器+原生（I+N） | 非法 base、空串、i64 最小值、宽度/padding 边界 | 无独立性能门禁 | `5428ebd` | 本地 PASS (fresh: string-escape-test)；本轮未重跑（命令与测试脚本已校验: fmt-base-test, fmt-radix-test, fmt-radix-i64-test, fmt-grouped-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #16 | 无独立性能数据 |
| `std.fs` 文件读写/目录遍历/glob/临时文件/锁/原子替换/异步池 | `make fs-result-test fs-adv-test fs-async-test fs-locking-test fs-list-test fs-stat-test fs-walk-test fs-link-test io-test` | 解释器+原生（I+N）+ASan/LSan | NUL/超长路径、缺失父目录、只读/权限、目录误操作、锁冲突、取消 | 无落库 10k 条目 stat/walk 基准（Issue #13 未完成项） | `0166671` | 本地 PASS (fresh: fs-locking-test, io-test)；本轮未重跑（命令与测试脚本已校验: fs-result-test, fs-adv-test, fs-async-test, fs-list-test, fs-stat-test, fs-walk-test, fs-link-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15；AnLang #7/#13 | 10k 条目遍历/异步吞吐基准未建立；Windows 文件语义未完整验证 |
| `std.gdeque` 泛型 Deque<T> 环形队列 | `make gdeque-test gdeque-each-test` | 解释器+原生（I+N）+ASan/LSan | 非法/伪造句柄、effect/arity 负例、越界与环绕边界 | 无独立性能门禁 | `e886633` | 本地 PASS (fresh: gdeque-test)；本轮未重跑（命令与测试脚本已校验: gdeque-each-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #3/#4 | 无独立 fuzz 与性能数据 |
| `std.gmap` 泛型 GMap<K,V> 开放寻址映射 | `make gmap-test gmap-each-test` | 解释器+原生（I+N）+ASan/LSan | 伪造/损坏头部 fuzz、纯调用者/移动后负例、非法容量/rehash、模板篡改、each/fold 纯回调 effect/类型/重入负例 | 无独立性能门禁 | `097ccda` | 本地 PASS (fresh: gmap-each-test)；本轮未重跑（命令与测试脚本已校验: gmap-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #3/#4；AnLang #9 | 无独立性能基准；模块计数断言已改为动态读取 |
| `std.gopt` 泛型 Option<T> | `make gopt-test` | 解释器+原生（I+N）+ASan/LSan | 错误类型参数/fallback、非 Copy 载荷、实例化负例 | 无独立性能门禁 | `b981e4f` | 本地 PASS (fresh: gopt-test)；GitHub Actions 待运行（分支未推送） | AnLang #4 | 无独立性能数据 |
| `std.gpair` 泛型 Pair<T,U> | `make gpair-test` | 解释器+原生（I+N）+ASan/LSan | 错误类型参数/实例化、effect 与所有权负例 | 无独立性能门禁 | `e23b5ae` | 本地 PASS (fresh: gpair-test)；GitHub Actions 待运行（分支未推送） | AnLang #4 | 无独立性能数据 |
| `std.gpq` 泛型优先队列 GPQ<T> 与纯比较器函数值 | `make gpq-test` | 解释器+原生（I+N）+ASan/LSan | 伪造/损坏头部 fuzz、比较器签名/effect 负例、移动后与 arity 负例 | 无独立性能门禁 | `d7bc911` | 本轮未重跑（命令与测试脚本已校验: gpq-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #3/#4；AnLang #9 | 无独立性能基准；模块计数断言已改为动态读取 |
| `std.gres` 泛型 Res<T,E> | `make gres-test` | 解释器+原生（I+N）+ASan/LSan | 错误类型参数/实例化、effect 与所有权负例 | 无独立性能门禁 | `d484d2c` | 本地 PASS (fresh: gres-test)；GitHub Actions 待运行（分支未推送） | AnLang #4 | 无独立性能数据 |
| `std.gset` 泛型 GSet<K> 哈希集合 | `make gset-test gmap-each-test` | 解释器+原生（I+N）+ASan/LSan | 伪造/损坏头部 fuzz、纯调用者/移动后负例、rehash 回滚、模板篡改、each/fold 纯回调 effect/类型/重入负例 | 无独立性能门禁 | `097ccda` | 本地 PASS (fresh: gmap-each-test)；本轮未重跑（命令与测试脚本已校验: gset-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #3/#4；AnLang #9 | 无独立性能基准；模块计数断言已改为动态读取 |
| `std.gstrmap` 泛型字符串键映射 GStrMap<V> | `make gstrmap-test` | 解释器+原生（I+N）+ASan/LSan | 伪造/损坏头部 fuzz、固定种子墓碑、非法句柄/移动后负例、模板变更 | 无独立性能门禁 | `bfe09f6` | 本轮未重跑（命令与测试脚本已校验: gstrmap-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #3/#4；AnLang #9 | 无独立性能数据 |
| `std.gvec` 泛型 Vec<T> 与只读迭代/借用访问 | `make gvec-test gvec-each-test generics-borrow-test generics-borrow-alias-test` | 解释器+原生（I+N）+ASan/LSan | 非法句柄、借用别名写入/释放拒绝、effect/arity 负例 | 无独立性能门禁 | `ba297ec` | 本地 PASS (fresh: gvec-test)；本轮未重跑（命令与测试脚本已校验: gvec-each-test, generics-borrow-test, generics-borrow-alias-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #9 | 无独立性能数据 |
| `std.hash` CRC/Adler/Murmur3/xxHash/SipHash/combine 等哈希 | `make hash-test hash-crc-test hash-crc16-test hash-crc32c-test hash-crc32-bzip2-test hash-crc64-test hash-crc8-test hash-crc8-dvb-sae-test hash-crc32-variants-test hash-murmur3-test hash-xxhash32-test hash-siphash-test hash-xxhash64-test adler-test hash-combine-test` | 解释器+原生（I+N） | 固定向量、长度/尾部边界、Python/C 对拍、property 测试 | 无独立吞吐门禁 | `61b7cfd` | 本地 PASS (fresh: hash-test)；本轮未重跑（命令与测试脚本已校验: hash-crc-test, hash-crc16-test, hash-crc32c-test, hash-crc32-bzip2-test, hash-crc64-test, hash-crc8-test, hash-crc8-dvb-sae-test, hash-crc32-variants-test, hash-murmur3-test, hash-xxhash32-test, hash-siphash-test, hash-xxhash64-test, adler-test, hash-combine-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #16 | CRC-16 全变体目标已配置但未纳入本轮证据 gate；无吞吐基准 |
| `std.http1` HTTP/1.1 解析/分块/连接适配 | `make std-http1-test std-protocols-test http-client-test` | 解释器+原生（I+N）+ASan/LSan | 畸形报文/头部/分块、大小限制、超时与非法状态 | 无独立性能门禁 | `223346b` | 本轮未重跑（历史 log marker 已校验: std-http1-test, http-client-test）；本轮未重跑（命令与测试脚本已校验: std-protocols-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #17 | http2/http3/grpc 大型协议测试未在本轮证据 gate 重跑；无 fuzz 吞吐基准 |
| `std.http1_client` 纯 AnLang HTTP/1.1 客户端 | `make http-client-test` | 解释器+原生（I+N）+ASan/LSan | 畸形响应、chunked/trailer 错误、重定向上限、头/体限制与超时 | 无独立性能门禁 | `96cea83` | 本轮未重跑（历史 log marker 已校验: http-client-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #17 | loopback 仅 IPv4 本机；代理/HTTPS/压缩协商未实现（Issue #17） |
| `std.http1_server` 纯 AnLang HTTP/1.1 服务端会话/路由/静态文件 | `make http1-server-test` | 解释器+原生（I+N）+ASan/LSan | 畸形请求/走私分类/头注入、chunked 与正文上限、超时与路径穿越防护 | 无独立性能门禁 | `d636827` | 本轮未重跑（命令与测试脚本已校验: http1-server-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #17 | loopback 仅本机；无 HTTPS/代理/压缩协商与独立性能证据 |
| `std.http2` HTTP/2 帧/HPACK/连接适配 | `make std-http2-test std-protocols-test` | 解释器+原生（I+N） | 畸形帧/HPACK、流状态与错误码负例 | 无独立性能门禁 | `223346b` | 本轮未重跑（命令与测试脚本已校验: std-http2-test, std-protocols-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #17 | 未在本轮证据 gate 重跑；无独立性能数据 |
| `std.http2_h2c` HTTP/2 明文 h2c 帧/连接层与 loopback 交换 | `make http2-frames-test` | 解释器+原生（I+N）+ASan/LSan | 严格帧尺寸/stream id/CONTINUATION 顺序/SETTINGS ACK/PING 回显/flow-control/RST/GOAWAY 负例、非法句柄、原始字节对端场景与双后端对拍 | 无独立性能门禁 | `40b7e07` | 本轮未重跑（命令与测试脚本已校验: http2-frames-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #17 | 仅 h2c 明文同步 loopback；无 TLS/ALPN、并发调度或推送证据 |
| `std.http3` HTTP/3 帧/QPACK/连接适配 | `make std-http3-test std-protocols2-test` | 解释器+原生（I+N） | 非法帧/QPACK、连接状态与边界负例 | 无独立性能门禁 | `e652fbb` | 本轮未重跑（命令与测试脚本已校验: std-http3-test, std-protocols2-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #17 | 未在本轮证据 gate 重跑；QUIC 传输层仍为延迟设计阶段（Issue #17） |
| `std.grpc` gRPC 帧/status/metadata 与 protobuf codec | `make std-grpc-test std-protocols2-test` | 解释器+原生（I+N） | 畸形帧/状态/metadata 与 protobuf wire 负例 | 无独立性能门禁 | `e652fbb` | 本轮未重跑（命令与测试脚本已校验: std-grpc-test, std-protocols2-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #17 | 未在本轮证据 gate 重跑；流式/压缩等高级特性未证明 |
| `std.io` 标量输出、stderr、stdin 读取 | `make io-test test consistency-test stdlib-evidence-test` | 解释器+原生（I+N）+ASan/LSan | 越界 args、缺失 env、stdin 边界；新增全标量 print/eprint 与断言负例 | 无独立性能门禁 | `6debe80` | 本地 PASS (fresh: io-test)；本轮未重跑（历史 log marker 已校验: test, consistency-test）；当前验收门禁（stdlib-evidence-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #3/#4；AnLang #3 | Windows 控制台编码未单独验证 |
| `std.json` JSON 校验/DOM/RFC6901 指针/流式分词 | `make json-test json-dom-test json-pointer-test json-stream-test json-query-test json-unescape-test` | 解释器+原生（I+N）+ASan/LSan | Python json 语料对拍、伪造句柄、非法偏移、深度/大文档上限、转义边界 | docs/BENCHMARKS.md：~34KB 严格校验 100 次约 4.7ms（历史实测） | `d173e78` | 本轮未重跑（历史 log marker 已校验: json-dom-test, json-pointer-test, json-stream-test）；本轮未重跑（命令与测试脚本已校验: json-test, json-query-test, json-unescape-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #5 | 1MB/10k 深度测试有日志但未纳入每轮 fresh gate；无每轮性能门禁 |
| `std.map` u32->u32 开放寻址映射 | `make map-test map-helpers-test hash-test` | 解释器+原生（I+N）+ASan/LSan | 非法容量/句柄、删除墓碑、扩容/重排边界、Python 对拍 | 无独立性能门禁（Issue #9 要求 10k/100k 基准） | `14dcac7` | 本地 PASS (fresh: map-test, hash-test)；本轮未重跑（命令与测试脚本已校验: map-helpers-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #9 | 10k/100k 插入/查找/删除性能基准未落库 |
| `std.math` 整数/浮点/素数/组合/取整数学函数 | `make math-int-test math-f64-test math-prime-test math-next-prime-test math-prev-prime-test math-ceil-test math-nth-root-test math-div-test math-comb-test parse-f64-test` | 解释器+原生（I+N） | u64/i64 极值、除零/mod 0、溢出回绕、f64 特殊值与非法解析 | docs/BENCHMARKS.md 主基准包含 gcd_u32；素数/组合大用例计时见日志 | `9dd31be` | 本地 PASS (fresh: math-f64-test, math-ceil-test, math-comb-test)；本轮未重跑（命令与测试脚本已校验: math-int-test, math-prime-test, math-next-prime-test, math-prev-prime-test, math-nth-root-test, math-div-test, parse-f64-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #16 | math-int/prime/next-prime 等长目标未纳入每轮 fresh gate；无独立门禁阈值 |
| `std.mem` arena 与 generational 句柄表 | `make mem-test mem-arena-test mem-handles-test` | 解释器+原生（I+N）+ASan/LSan | 非法/伪造/陈旧句柄、双释放、容量上限、ASan/LSan 泄漏检查 | 无独立性能门禁 | `bfe09f6` | 本地 PASS (fresh: mem-arena-test, mem-handles-test)；本轮未重跑（命令与测试脚本已校验: mem-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #7 | 无独立性能基准 |
| `std.mstr` 池化可变字符串、回收与别名生命周期 | `make mstr-test mstr-fuzz-test mstr-view-test mstr-reclaim-test bench-mstr` | 解释器+原生（I+N）+ASan/LSan | 固定种子 fuzz、Python 模型对拍、非法/陈旧句柄、别名与 16 MiB 上限、ASan/UBSan | docs/MUTABLE_STRING.md 与 make bench-mstr：append/reuse/replace 实测数据 | `06869e7` | 本地 PASS (fresh: mstr-reclaim-test)；本轮未重跑（命令与测试脚本已校验: mstr-test, mstr-fuzz-test, mstr-view-test, bench-mstr）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15；AnLang #7 | 无长期跨机器基准基线（仅阶段记录） |
| `std.net` TCP/UDP/DNS/Unix 域套接字/地址解析 | `make net-test net-resolve-test net-udp-test net-udp-server-test net-unix-test ipv4-test ipv6-test cidr-v4-range-test cidr-v6-range-test cidr-overlap-test net-mac-test net-mac-u64-test net-ptr-test net-hostname-test provider-conformance-test` | 解释器+原生（I+N） | 伪造句柄、非法地址/端口/CIDR、EAGAIN/短 IO、NUL/超长 Unix 路径 | provider_perf_smoke.py 提供网络/事件循环延迟报告（非严格 SLA） | `47fdedf` | 本轮未重跑（历史 log marker 已校验: net-unix-test）；本轮未重跑（命令与测试脚本已校验: net-test, net-resolve-test, net-udp-test, net-udp-server-test, ipv4-test, ipv6-test, cidr-v4-range-test, cidr-v6-range-test, cidr-overlap-test, net-mac-test, net-mac-u64-test, net-ptr-test, net-hostname-test, provider-conformance-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15/#16；AnLang #11 | Windows 套接字路径与真实 TLS 集成未完整验证；无长期吞吐基准 |
| `std.os` 低层 POSIX/io_uring/epoll/套接字/文件原语 | `make os-test os-net-test os-fd-test os-meta-test os-zero-copy-test os-udp-sendto-test os-udp-multicast-test io-uring-test io-uring-ring-test io-uring-ops-test io-uring-sock-test kqueue-stub-test iocp-stub-test iocp-overlapped-stub-test win-iocp-test fs-locking-test provider-conformance-test` | 解释器+原生（I+N）+ASan/LSan | 非法 fd/参数、NUL/超长路径、越界缓冲、伪造句柄、未连接 UDP sendto/recvfrom 与组播 setsockopt 非法地址/选项/值/关闭 fd 负例、io_uring 不可用跳过 | 无独立性能门禁 | `0e435de` | 本地 PASS (fresh: os-udp-sendto-test, os-udp-multicast-test, fs-locking-test)；本轮未重跑（命令与测试脚本已校验: os-test, os-net-test, os-fd-test, os-meta-test, os-zero-copy-test, io-uring-test, io-uring-ring-test, io-uring-ops-test, io-uring-sock-test, kqueue-stub-test, iocp-stub-test, iocp-overlapped-stub-test, win-iocp-test, provider-conformance-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15；AnLang #11/#15 | kqueue/IOCP 仅 Linux 桩；macOS/BSD/Windows 真实路径未验证 |
| `std.path` 路径规范化/相对/扩展名/glob 组件 | `make path-test glob-test path-relative-test path-extension-test path-subpath-test path-components-test path-common-prefix-test path-with-stem-test` | 解释器+原生（I+N） | NUL 路径、`.``..` 边界、glob 非法模式与无匹配 | 无独立性能门禁 | `a880a03` | 本地 PASS (fresh: path-test)；本轮未重跑（命令与测试脚本已校验: glob-test, path-relative-test, path-extension-test, path-subpath-test, path-components-test, path-common-prefix-test, path-with-stem-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #13 | 无独立性能与 fuzz 基准 |
| `std.pq` u32 优先队列 | `make containers-test` | 解释器+原生（I+N）+ASan/LSan | 零/非法句柄、空队列弹出回退、优先级边界 | 无独立性能门禁 | `728a087` | 本地 PASS (fresh: containers-test)；GitHub Actions 待运行（分支未推送） | AnLang #2/#9 | 无独立 fuzz 与性能数据 |
| `std.process` 进程运行/cwd/argv/exec 捕获/信号 | `make process-test process-time-test` | 解释器+原生（I+N）+ASan/LSan | 空/超长 argv、NUL 参数、超时 kill/reap、退出码/信号、输出上限 | 无独立性能门禁 | `4bb338a` | 本地 PASS (fresh: process-time-test)；本轮未重跑（命令与测试脚本已校验: process-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #6 | Windows 进程创建/信号路径未完整验证；无异步进程测试 |
| `std.random` SplitMix64 随机辅助 | `make random-test` | 解释器+原生（I+N） | 固定种子向量、确定性输出、边界输入 | 无独立性能门禁 | `6debe80` | 本地 PASS (fresh: random-test)；GitHub Actions 待运行（分支未推送） | AnLang Code #4 | 无独立统计/性能测试 |
| `std.regex` POSIX 正则安全封装 | `make regex-test` | 解释器+原生（I+N）+ASan/LSan | 非法 pattern 返回 0/err(EINVAL)、空串/不匹配、编译/匹配/释放生命周期、match_span/matches_span 起止区间与 no_match/err 区分、无效句柄 EBADF、provider 未知 EINVAL/保留 pcre2/native ENOSYS 拒绝与 ASan/LSan | 无独立性能门禁 | `b9bac68` | 本地 PASS (fresh: regex-test)；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #16 | Windows 上返回 ENOSYS（win-suite 契约覆盖，真实实现未证明） |
| `std.sched` 协作式协程调度器/定时器/取消 | `make coro-sched-test async-anio-test coro-try-result-test` | 解释器+原生（I+N）+ASan/LSan | 非法/双取消/双释放、定时器边界、deadline 超时、公平 FIFO、result/(try ...) 协程任务隔离 | coro-sched-test 输出 1k/10k 切换计时（captured log） | `71abed8` | 本地 PASS (fresh: coro-try-result-test)；本轮未重跑（历史 log marker 已校验: coro-sched-test, async-anio-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #14/#15；AnLang #11 | 长时稳定性与跨平台后端性能门禁未建立 |
| `std.set` u32 开放寻址集合 | `make set-test set-ops-test set-helpers-test` | 解释器+原生（I+N）+ASan/LSan | 非法容量/句柄、墓碑/扩容边界、集合运算空集/自身边界 | 无独立性能门禁（Issue #9 要求集合基准） | `489ac4d` | 本地 PASS (fresh: set-test)；本轮未重跑（命令与测试脚本已校验: set-ops-test, set-helpers-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #9 | 10k/100k 性能基准未落库 |
| `std.simd` u8x16/u8x32 SIMD 字节扫描与查表 | `make simd-test simd32-test simd-prims2-test` | 解释器+原生（I+N） | 越界安全 load 补零、unchecked 前提与类型诊断、baseline/native CPU 对比 | tests/bench/bench_simd.py 可运行但未纳入门禁基线 | `b5cdde4` | 本轮未重跑（命令与测试脚本已校验: simd-test, simd32-test, simd-prims2-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4 | 未在本轮证据 gate 重跑 objdump/CPU 证据；无基线阈值 |
| `std.strbuf` 兼容字符串构建器（bytes 引擎） | `make strbuf-test strbuf-hex-test strbuf-slice-test bench-mstr` | 解释器+原生（I+N）+ASan/LSan | 越界 slice、十六进制边界、大缓冲/增长、ASan/LSan | docs/MUTABLE_STRING.md 与 make bench-mstr（strbuf vs mstr 实测） | `aa5dcf0` | 本地 PASS (fresh: strbuf-test)；本轮未重跑（命令与测试脚本已校验: strbuf-hex-test, strbuf-slice-test, bench-mstr）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15；AnLang #7 | 无跨机器基线；新代码建议 std.mstr |
| `std.string` 字符串查找/替换/裁剪/解析/距离/UUID | `make string-escape-test string-case-test string-ci-test string-uuid-test string-strip-test string-parse-radix-test string-parse-i64-radix-test string-distance-test test consistency-test` | 解释器+原生（I+N）+ASan/LSan | 越界下标安全返回、非法进制/溢出回退、空串/边界、UUID 严格格式 | docs/BENCHMARKS.md 主基准包含 index_of/split/join/replace | `ec5197e` | 本地 PASS (fresh: string-escape-test)；本轮未重跑（历史 log marker 已校验: test, consistency-test）；本轮未重跑（命令与测试脚本已校验: string-case-test, string-ci-test, string-uuid-test, string-strip-test, string-parse-radix-test, string-parse-i64-radix-test, string-distance-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #16 | string-case/strip 等长目标未纳入 fresh gate；无独立吞吐门禁 |
| `std.strmap` string->i64 开放寻址映射（1–2 个 std.mem arena 槽段） | `make strmap-test` | 解释器+原生（I+N）+ASan/LSan | 非法/超大规模容量、无效句柄安全回退、键边界与重排、arena 槽段伪造/重复/损坏头部、单/双段边界与失败原子性 | 无独立性能门禁 | `f786a7f` | 本地 PASS (fresh: strmap-test)；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #9 | 无独立 fuzz 与性能基准 |
| `std.strvec` owned-string 动态数组（bytes 元数据 + 独立数据缓冲） | `make strvec-test` | 解释器+原生（I+N）+ASan/LSan | 非法/已释放/伪造/损坏句柄、越界 get/set/remove、空串/内嵌 NUL/UTF-8、Copy 视图/独立副本生命周期、槽容量增长、16 MiB 数据上限、尾元素回收与 ASan/LSan | 无独立性能门禁 | `ad676fc` | 本地 PASS (fresh: strvec-test)；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15 | 仅宿主机 Linux 双后端 smoke；无独立性能基准 |
| `std.sync` 原子/互斥锁/条件变量/TLS | `make sync-prim-test sync-atomic-test sync-mutex-test sync-eval-test sync-runtime-test thread-arena-test` | 解释器+原生（I+N）+ASan/LSan | 非法参数、并发递增/互斥/条件变量、内存模型边界、ASan/LSan | 无独立性能门禁 | `6f20edc` | 本地 PASS (fresh: sync-prim-test, sync-atomic-test)；本轮未重跑（命令与测试脚本已校验: sync-mutex-test, sync-eval-test, sync-runtime-test, thread-arena-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15；AnLang #11 | 无竞争压力/性能基线；Windows 并发路径未完整验证 |
| `std.testing` 测试断言辅助 | `make test consistency-test stdlib-evidence-test` | 解释器+原生（I+N）+ASan/LSan | 新增双后端正例全断言 + 失败断言必须 abort（解释器 rc=1，原生非零退出） | 无独立性能门禁 | `6debe80` | 本轮未重跑（历史 log marker 已校验: test, consistency-test）；当前验收门禁（stdlib-evidence-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #3/#4 | 无独立 fuzz；断言失败诊断文本在解释器/原生不同（均已验证失败语义） |
| `std.thread` 线程 spawn/join 与句柄表 | `make thread-test thread-eval-test thread-arena-test` | 解释器+原生（I+N）+ASan/LSan | 无效/重复 join、表满/句柄边界、并发字符串 arena 压力、ASan/UBSan | thread-arena-test 并发压力通过；无独立吞吐基准 | `7f041a0` | 本轮未重跑（命令与测试脚本已校验: thread-test, thread-eval-test, thread-arena-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#15；AnLang #11 | Windows 线程路径仅交叉编译/宿主 suite 覆盖；无 Send/Sync 静态检查（Issue #21 相关） |
| `std.time` 时钟/休眠/日历/时区/格式化/解析 | `make time-test time-parse-test time-from-parts-test time-offset-test time-format-test time-http-test time-iso-week-test time-offset-format-test time-rfc2822-test time-date-test time-week-date-test time-of-day-test process-time-test` | 解释器+原生（I+N）+ASan/LSan | 闰年/非法日期、u64 边界、时区偏移、epoch 负数、解析失败回退 | 无独立性能门禁 | `0201ced` | 本地 PASS (fresh: process-time-test)；本轮未重跑（命令与测试脚本已校验: time-test, time-parse-test, time-from-parts-test, time-offset-test, time-format-test, time-http-test, time-iso-week-test, time-offset-format-test, time-rfc2822-test, time-date-test, time-week-date-test, time-of-day-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #6 | 大部分 time 子目标未纳入 fresh gate；无性能基线 |
| `std.tls` TLS 客户端/服务端/X.509/ALPN/SNI/步进握手 | `make tls-test tls-server-test tls-next-test tls-handshake-test` | 解释器+原生（I+N） | 证书过期/主机名/链校验、坏 tag/握手失败、SNI/ALPN、deadline 负例 | 无独立握手/吞吐性能门禁（Issue #12 要求） | `3238bd9` | 本轮未重跑（命令与测试脚本已校验: tls-test, tls-server-test, tls-next-test, tls-handshake-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4/#16；AnLang #12 | make tls-handshake-test 在 2026-12-22 本地运行失败（hs_neg 原生输出偏差，见 audit/backlog）；未纳入证据 gate |
| `std.unicode_data` Unicode 16.0.0 属性/大小写/字素/词/行/规范化表 | `make unicode-case-test unicode-grapheme-test unicode-wordbreak-test` | 解释器+原生（I+N） | Unicode 16 官方向量/Python 模型对拍、NFC/NFD 往返、恶意 UTF-8 | Unicode smoke 输出查找/规范化线性性能行（captured log） | `733f69a` | 本轮未重跑（历史 log marker 已校验: unicode-case-test, unicode-grapheme-test, unicode-wordbreak-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #8 | 仅由 std.utf8 测试间接覆盖（无独立生成/查表单测目标）；版本升级需重新生成 |
| `std.utf8` 严格 UTF-8/UTF-16/UTF-32、大小写、字素/词/行、NFC/NFD | `make utf8-test utf8-sanitize-test utf16-test utf16be-test utf32le-test utf32be-test utf8-truncate-test utf8-props-test unicode-case-test unicode-grapheme-test unicode-wordbreak-test` | 解释器+原生（I+N） | 非法 UTF-8 保留语义、截断边界、Unicode 官方向量、固定/随机 fuzz | Unicode smoke 输出线性性能与 wall 数据；无长期门禁基线 | `a88232b` | 本地 PASS (fresh: utf8-test)；本轮未重跑（历史 log marker 已校验: unicode-case-test, unicode-grapheme-test, unicode-wordbreak-test）；本轮未重跑（命令与测试脚本已校验: utf8-sanitize-test, utf16-test, utf16be-test, utf32le-test, utf32be-test, utf8-truncate-test, utf8-props-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #8 | grapheme/wordbreak 长目标为 logged 模式；无跨机器性能基线 |
| `std.vec` 动态 u32 向量 | `make vec-test vec-bound-test vec-helpers-test vec-ops-test vec-rotate-test vec-dedup-test vec-sorted-test` | 解释器+原生（I+N）+ASan/LSan | 越界/零句柄、容量增长与保留、remove/dedup/rotate 边界、ASan/LSan | docs/BENCHMARKS.md 主基准使用数组/vec copy/fill | `120ea11` | 本地 PASS (fresh: vec-test)；本轮未重跑（命令与测试脚本已校验: vec-bound-test, vec-helpers-test, vec-ops-test, vec-rotate-test, vec-dedup-test, vec-sorted-test）；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #9/#16 | 部分子目标未纳入 fresh gate；无独立性能基线 |
| `std.vec64` 动态 u64 向量 | `make vec64-test` | 解释器+原生（I+N）+ASan/LSan | 越界/非法句柄、容量增长边界、ASan/LSan | 无独立性能门禁 | `c760e81` | 本地 PASS (fresh: vec64-test)；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #9 | 无独立 fuzz 与性能数据 |
| `std.zlib` zlib/gzip 压缩解压安全封装 | `make zlib-test` | 解释器+原生（I+N）+ASan/LSan | 截断/损坏压缩流(EINVAL)、max_out 解压炸弹上限(EFBIG)、fallback、空输入/合法空输出、*_result 错误枚举、provider 未知 EINVAL/保留 miniz ENOSYS 拒绝与 ASan/LSan | 无独立性能门禁 | `b9bac68` | 本地 PASS (fresh: zlib-test)；GitHub Actions 待运行（分支未推送） | AnLang Code #4；AnLang #16 | 无压缩吞吐基准 |

## 3. 关键 smoke 原始 marker 与日志

| 类型 | 命令 | 校验 marker | 原始日志 |
|---|---|---|---|
| fresh（每次执行） | `make io-test` | `io smoke ok` | `docs/evidence/logs/io-test.log` |
| fresh（每次执行） | `make containers-test` | `containers smoke ok` | `docs/evidence/logs/containers-test.log` |
| fresh（每次执行） | `make bit-ext-test` | `bit ext smoke ok` | `docs/evidence/logs/bit-ext-test.log` |
| fresh（每次执行） | `make codec-test` | `codec smoke ok:` | `docs/evidence/logs/codec-test.log` |
| fresh（每次执行） | `make regex-test` | `regex smoke ok` | `docs/evidence/logs/regex-test.log` |
| fresh（每次执行） | `make zlib-test` | `zlib smoke ok` | `docs/evidence/logs/zlib-test.log` |
| fresh（每次执行） | `make hash-test` | `hash collections smoke ok` | `docs/evidence/logs/hash-test.log` |
| fresh（每次执行） | `make path-test` | `path normalize smoke ok` | `docs/evidence/logs/path-test.log` |
| fresh（每次执行） | `make mem-arena-test` | `mem arena smoke ok` | `docs/evidence/logs/mem-arena-test.log` |
| fresh（每次执行） | `make mem-handles-test` | `mem handles smoke ok` | `docs/evidence/logs/mem-handles-test.log` |
| fresh（每次执行） | `make vec-test` | `vec smoke ok` | `docs/evidence/logs/vec-test.log` |
| fresh（每次执行） | `make vec64-test` | `vec64 smoke ok` | `docs/evidence/logs/vec64-test.log` |
| fresh（每次执行） | `make strmap-test` | `strmap smoke ok` | `docs/evidence/logs/strmap-test.log` |
| fresh（每次执行） | `make strbuf-test` | `strbuf smoke ok` | `docs/evidence/logs/strbuf-test.log` |
| fresh（每次执行） | `make strvec-test` | `strvec smoke ok` | `docs/evidence/logs/strvec-test.log` |
| fresh（每次执行） | `make set-test` | `set smoke ok` | `docs/evidence/logs/set-test.log` |
| fresh（每次执行） | `make map-test` | `map smoke ok` | `docs/evidence/logs/map-test.log` |
| fresh（每次执行） | `make random-test` | `random smoke ok` | `docs/evidence/logs/random-test.log` |
| fresh（每次执行） | `make gopt-test` | `gopt smoke ok` | `docs/evidence/logs/gopt-test.log` |
| fresh（每次执行） | `make gpair-test` | `gpair smoke ok` | `docs/evidence/logs/gpair-test.log` |
| fresh（每次执行） | `make gres-test` | `gres smoke ok` | `docs/evidence/logs/gres-test.log` |
| fresh（每次执行） | `make gdeque-test` | `gdeque smoke ok` | `docs/evidence/logs/gdeque-test.log` |
| fresh（每次执行） | `make gvec-test` | `gvec smoke ok` | `docs/evidence/logs/gvec-test.log` |
| fresh（每次执行） | `make math-f64-test` | `math f64 smoke ok` | `docs/evidence/logs/math-f64-test.log` |
| fresh（每次执行） | `make math-ceil-test` | `math ceil smoke ok` | `docs/evidence/logs/math-ceil-test.log` |
| fresh（每次执行） | `make math-comb-test` | `math comb smoke ok` | `docs/evidence/logs/math-comb-test.log` |
| fresh（每次执行） | `make string-escape-test` | `string escape smoke ok` | `docs/evidence/logs/string-escape-test.log` |
| fresh（每次执行） | `make utf8-test` | `utf8 smoke ok` | `docs/evidence/logs/utf8-test.log` |
| fresh（每次执行） | `make sync-atomic-test` | `sync atomic smoke ok` | `docs/evidence/logs/sync-atomic-test.log` |
| fresh（每次执行） | `make sync-prim-test` | `sync smoke ok` | `docs/evidence/logs/sync-prim-test.log` |
| fresh（每次执行） | `make process-time-test` | `process time smoke ok` | `docs/evidence/logs/process-time-test.log` |
| fresh（每次执行） | `make dual-abi-test` | `dual ABI smoke ok` | `docs/evidence/logs/dual-abi-test.log` |
| fresh（每次执行） | `make dual-abi-dynamic-test` | `dual ABI dynamic smoke ok` | `docs/evidence/logs/dual-abi-dynamic-test.log` |
| fresh（每次执行） | `make mstr-reclaim-test` | `mstr reclaim smoke ok` | `docs/evidence/logs/mstr-reclaim-test.log` |
| fresh（每次执行） | `make fs-locking-test` | `fs locking smoke ok` | `docs/evidence/logs/fs-locking-test.log` |
| fresh（每次执行） | `make crypto-safe-test` | `crypto safe smoke ok` | `docs/evidence/logs/crypto-safe-test.log` |
| fresh（每次执行） | `make agent-native-test` | `agent native smoke ok:` | `docs/evidence/logs/agent-native-test.log` |
| fresh（每次执行） | `make traits-gat-test` | `traits gat smoke ok` | `docs/evidence/logs/traits-gat-test.log` |
| fresh（每次执行） | `make traits-gat-generic-test` | `TRAITS_GAT_GENERIC_OK` | `docs/evidence/logs/traits-gat-generic-test.log` |
| fresh（每次执行） | `make traits-gat-contract-test` | `TRAITS_GAT_CONTRACT_OK` | `docs/evidence/logs/traits-gat-contract-test.log` |
| fresh（每次执行） | `make traits-gat-7d-test` | `TRAITS_GAT_7D_OK` | `docs/evidence/logs/traits-gat-7d-test.log` |
| fresh（每次执行） | `make traits-object-syntax-test` | `traits object syntax smoke ok` | `docs/evidence/logs/traits-object-syntax-test.log` |
| fresh（每次执行） | `make traits-object-safety-test` | `TRAITS_OBJECT_SAFETY_OK` | `docs/evidence/logs/traits-object-safety-test.log` |
| fresh（每次执行） | `make traits-object-dyn-test` | `TRAITS_OBJECT_DYN_OK` | `docs/evidence/logs/traits-object-dyn-test.log` |
| fresh（每次执行） | `make coro-match-test` | `CORO MATCH SMOKE OK:` | `docs/evidence/logs/coro-match-test.log` |
| fresh（每次执行） | `make coro-try-result-test` | `CORO_TRY_RESULT_OK:` | `docs/evidence/logs/coro-try-result-test.log` |
| fresh（每次执行） | `make os-udp-sendto-test` | `OS_UDP_SENDTO_OK` | `docs/evidence/logs/os-udp-sendto-test.log` |
| fresh（每次执行） | `make os-udp-multicast-test` | `OS_UDP_MULTICAST_OK` | `docs/evidence/logs/os-udp-multicast-test.log` |
| fresh（每次执行） | `make gmap-each-test` | `GMAP_EACH_OK` | `docs/evidence/logs/gmap-each-test.log` |
| logged（已捕获原始输出） | `make unicode-case-test` | `unicode case smoke ok` | `docs/evidence/logs/unicode-case-test.log` |
| logged（已捕获原始输出） | `make unicode-grapheme-test` | `unicode grapheme smoke ok` | `docs/evidence/logs/unicode-grapheme-test.log` |
| logged（已捕获原始输出） | `make unicode-wordbreak-test` | `unicode wordbreak smoke ok:` | `docs/evidence/logs/unicode-wordbreak-test.log` |
| logged（已捕获原始输出） | `make json-dom-test` | `json dom smoke ok` | `docs/evidence/logs/json-dom-test.log` |
| logged（已捕获原始输出） | `make json-stream-test` | `json stream smoke ok` | `docs/evidence/logs/json-stream-test.log` |
| logged（已捕获原始输出） | `make json-pointer-test` | `json pointer smoke ok` | `docs/evidence/logs/json-pointer-test.log` |
| logged（已捕获原始输出） | `make http-client-test` | `http client smoke ok` | `docs/evidence/logs/http-client-test.log` |
| logged（已捕获原始输出） | `make net-unix-test` | `net unix smoke ok` | `docs/evidence/logs/net-unix-test.log` |
| logged（已捕获原始输出） | `make async-anio-test` | `async anio smoke ok` | `docs/evidence/logs/async-anio-test.log` |
| logged（已捕获原始输出） | `make coro-sched-test` | `coro sched smoke ok` | `docs/evidence/logs/coro-sched-test.log` |
| logged（已捕获原始输出） | `make win-suite-test` | `win suite smoke ok` | `docs/evidence/logs/win-suite-test.log` |
| logged（已捕获原始输出） | `make std-http1-test` | `logic_test: ok` | `docs/evidence/logs/std-http1-test.log` |
| logged（已捕获原始输出） | `make test` | `anlangc tests: 24 run, 0 failed` | `docs/evidence/logs/test.log` |
| logged（已捕获原始输出） | `make sync-test` | `sync check ok:` | `docs/evidence/logs/sync-test.log` |
| logged（已捕获原始输出） | `make consistency-test` | `consistency ok:` | `docs/evidence/logs/consistency-test.log` |

## 4. Open issues 对照

| Open issue | 主题 | 本轮证据/进展 | 仍缺证据/后续 |
|---|---|---|---|
| Antruly/AnLangCode #4 | Security testing, fuzzing, and performance gates | ASan/UBSan/C17, provider-conformance, fuzz/security smoke, bench baseline are in CI; this evidence gate adds dual-backend marker validation. | Many modules still lack dedicated fuzz/numeric performance gates; see per-row unproven column and audit/backlog. |
| Antruly/AnLangCode #3 | AI toolchain automatic sync | check_sync.py now also enforces docs/STDLIB.md byte-identity and MCP stdlib module count; stale 58-module assertions fixed in gmap/gpq/gset tests. | Remote CI for this branch has not run; MCP/sync smoke must run after push. |
| Antruly/AnLangCode #2 | Module interfaces and incremental compilation | .anh/.anlo static and .anl.so dynamic slices are covered by dual-abi-test/dual-abi-dynamic-test. | Stdlib modules themselves are still consumed as source; per-module binary interface rollout remains open. |
| Antruly/AnLangCode #109 | Dual ABI: native AnLang binary interface | Static .anh/.anlo and dynamic .anl.so tests pass locally and are linked in the evidence matrix. | Only a single-module slice is proven; broad stdlib ABI/versioning coverage is future work. |
| Antruly/AnLangCode #1 | LLVM backend complete region/own/shared support | Interpreter/native consistency gate remains green locally. | Full region/own/shared lowering completeness is outside this stdlib evidence slice. |
| Antruly/AnLang #16 | Roadmap: stdlib production readiness | Module inventory, docs, test commands, dual-backend markers and logs are now one reproducible matrix. | Per-module performance gates, fuzz corpora and cross-platform evidence remain open. |
| Antruly/AnLang #12 | TLS client/server and extended crypto plan | crypto-safe-test and dual-ABI/crypto vectors pass; negative cases are listed per module. | TLS 1 MiB throughput / handshake latency benchmarks and tls-handshake local failure remain open. |
| Antruly/AnLang #13 | Filesystem metadata, traversal and async file IO plan | fs-locking, fs-result, fs-adv, fs-async tests exist and are linked; locking smoke runs fresh. | 10k-entry stat/walk benchmark and full Windows semantics are not proven. |
| Antruly/AnLang #11 | Network IO, async operations and coroutines | net-unix/http-client/async-anio/coro-sched tests and logs are linked; Linux epoll/io_uring/anio paths exercised. | kqueue/IOCP real paths, async TLS integration and cross-platform benchmarks are unverified. |
| Antruly/AnLang #8 | Unicode/UTF-8 stdlib completion | Unicode 16.0.0 case/grapheme/word/line/fold/NFC/NFD vectors and perf sanity lines have raw logs. | std.unicode_data has no standalone test target; only indirect coverage through std.utf8. |
| Antruly/AnLang #9 | High-performance collections and generic foundations | Collections and generic containers have dual-backend smoke/fuzz/negative tests; stale module-count assertions fixed. | 10k/100k insert/lookup/remove performance baselines are still missing. |
| Antruly/AnLang #7 | Mutable String reclamation and result-style fs errors | mstr-test/fuzz/view/reclaim and bench-mstr plus fs result tests are linked; reclaim runs fresh. | Cross-machine performance baseline is not checked in. |
| Antruly/AnLang #6 | std.time / std.process system capabilities | time/process/env dual-backend smoke tests exist; process-time runs fresh. | Windows process/signal semantics and async process APIs are not proven. |
| Antruly/AnLang #15 | Provider conformance, security and performance gate | provider-conformance-test is mapped to provider modules and docs/CONFORMANCE.md records results. | Target-platform provider backends and protocol fuzz throughput remain open. |

## 5. 本轮修复的真实缺口

1. **测试与文档计数漂移**：`tests/gmap_smoke.py`、`tests/gpq_smoke.py`、`tests/gset_smoke.py` 硬编码 `58 stdlib modules`，与当前模块清单及 README/MCP/sync-test 不一致（会导致 CI 失败）。现改为从 `anlang/lib/std/*.anl` 动态计算数量并校验 README/MCP/sync 输出。
2. **文档缺失**：`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 补齐 `std.io` 的全部标量输出/错误输出/`stdin_*` 说明，以及 `std.bit` 的 `is_power_of_two_u64`、`next_power_of_two_u64`、`bswap_u64`、`bit_reverse_u32` 等已实现 API；两份文档保持逐字节一致。
3. **同步门禁增强**：`scripts/check_sync.py` 新增 `docs/STDLIB.md` 与子模块副本逐字节一致检查及 MCP 模块数一致检查；`docs/AI_TOOLING.md`、技能与 README 同步加入本目标。
4. **缺失测试**：新增 `make stdlib-evidence-test` 内建双后端测试，直接覆盖 `std.testing` 全部断言的正例与失败 abort 负例、`std.io` `print_*/eprint*` 全标量路径、`std.bit` 缺失的 u64/u32 扩展边界。
5. **证据落库**：本矩阵、fresh/logged 原始日志与 `audit/backlog/STDLIB_EVIDENCE.md` 一并入库，默认测试模式校验日志 marker 与矩阵完整性。
6. **68 模块刷新**：补入 `std.agent_journal` 缺失行，并按真实提交刷新 `std.agent_collab` 等 commit 列；证据表行数、`anlang/lib/std/*.anl` 实际模块数与 MCP 计数三方一致。
7. **诚实状态与安全路径**：CI 结果列仅对本轮 fresh 目标写 `本地 PASS (fresh: ...)`，未重跑目标写“本轮未重跑”；门禁拒绝“本轮未重跑”被误标 PASS、拒绝临时目录路径（如 `/tmp`）进入仪表盘与日志。
8. **生成幂等**：fresh 原始日志规范化易变计时/temp 路径，连续两次 `python3 tests/stdlib_evidence_smoke.py --write` 不产生差异。
9. **本轮切片刷新（2026-12-22）**：在 GAT 7B、coro match/result-try、stage 8A trait object syntax、os 未连接 UDP/multicast、gmap/gset each/fold 合入后刷新模块 commit 列与证据日志，新增 `traits-gat-test`、`traits-object-syntax-test`、`coro-match-test`、`coro-try-result-test`、`os-udp-sendto-test`、`os-udp-multicast-test`、`gmap-each-test` 的 marker、模块矩阵映射与 fresh 证据；新增 `tests/stdlib_evidence_refresh_3_smoke.py` 与 `make stdlib-evidence-test` 串联刷新门禁。
10. **第 4 轮切片刷新（2026-12-22）**：在 GAT 7C（泛型 impl/supertrait 父 GAT 投影与 `.anh` 契约）、trait objects 8B（对象安全/vtable/静态构造）与 8C（`call.dyn` 动态分派）合入后刷新模块 commit 列与证据日志，新增 `traits-gat-generic-test`、`traits-gat-contract-test`、`traits-object-safety-test`、`traits-object-dyn-test` 的 marker、模块矩阵映射与 fresh 证据，并将 7C/8B/8C 从“进行中/未验证”更新为已实现并有门禁证据；新增 `tests/stdlib_evidence_refresh_4_smoke.py` 与 `make stdlib-evidence-test` 串联刷新门禁。

## 6. 语言/标准库切片证据（本轮刷新）

| 切片 | 命令 | 校验 marker | 模块/语言行 | 状态 | 原始日志 |
|---|---|---|---|---|---|
| BA-005 GAT 阶段 7B 具体 impl/默认体/泛型函数投影 | `make traits-gat-test` | `traits gat smoke ok` | LANGUAGE_COMPLETION generics | 本地 PASS (fresh: traits-gat-test)；双后端解释器/原生 + ASan/LSan + sanitized compiler | `docs/evidence/logs/traits-gat-test.log` |
| BA-005 GAT 阶段 7C 泛型 impl/supertrait 父 GAT 投影 | `make traits-gat-generic-test` | `TRAITS_GAT_GENERIC_OK` | LANGUAGE_COMPLETION generics | 本地 PASS (fresh: traits-gat-generic-test)；泛型 impl 本地 GAT 参数/bounds 传递、supertrait 投影闭包与双后端/ASan | `docs/evidence/logs/traits-gat-generic-test.log` |
| BA-005 GAT 阶段 7C `.anh` 契约与无 trait 字节兼容 | `make traits-gat-contract-test` | `TRAITS_GAT_CONTRACT_OK` | LANGUAGE_COMPLETION generics | 本地 PASS (fresh: traits-gat-contract-test)；GAT `.anh` 序列化/变更检测/畸形拒绝与双后端/确定性 | `docs/evidence/logs/traits-gat-contract-test.log` |
| BA-005 GAT 阶段 7D 空参数语义与负例升级 | `make traits-gat-7d-test` | `TRAITS_GAT_7D_OK` | LANGUAGE_COMPLETION generics | 本地 PASS (fresh: traits-gat-7d-test)；空参数统一 E_TYPE_INVALID、负例升级为正反例与双后端/确定性 | `docs/evidence/logs/traits-gat-7d-test.log` |
| BA-005 阶段 8A trait 对象/方法值语法、类型与诊断码 | `make traits-object-syntax-test` | `traits object syntax smoke ok` | LANGUAGE_COMPLETION generics | 本地 PASS (fresh: traits-object-syntax-test)；结构化往返/诊断码/静态分派回归双后端 | `docs/evidence/logs/traits-object-syntax-test.log` |
| BA-005 trait objects 阶段 8B 对象安全/vtable/静态构造 | `make traits-object-safety-test` | `TRAITS_OBJECT_SAFETY_OK` | LANGUAGE_COMPLETION generics | 本地 PASS (fresh: traits-object-safety-test)；对象安全矩阵、vtable/thunk/drop 槽、drop 消费与 FFI 拒绝双后端 | `docs/evidence/logs/traits-object-safety-test.log` |
| BA-005 trait objects 阶段 8C 动态分派 call.dyn | `make traits-object-dyn-test` | `TRAITS_OBJECT_DYN_OK` | LANGUAGE_COMPLETION generics | 本地 PASS (fresh: traits-object-dyn-test)；vtable 槽查表与间接调用、借用/所有权/效果/区域诊断与双后端 | `docs/evidence/logs/traits-object-dyn-test.log` |
| 协程 match 模式 | `make coro-match-test` | `CORO MATCH SMOKE OK:` | std.coro | 本地 PASS (fresh: coro-match-test)；result/enum/struct 模式、槽位保持与双后端 parity | `docs/evidence/logs/coro-match-test.log` |
| 协程 Result/(try ...) 错误传播 | `make coro-try-result-test` | `CORO_TRY_RESULT_OK:` | std.coro std.sched | 本地 PASS (fresh: coro-try-result-test)；跨 yield 错误传播、std.sched 隔离与双后端 parity | `docs/evidence/logs/coro-try-result-test.log` |
| std.os 未连接 IPv4 UDP sendto/recvfrom | `make os-udp-sendto-test` | `OS_UDP_SENDTO_OK` | std.os | 本地 PASS (fresh: os-udp-sendto-test)；源地址回读、零长度/截断边界、非法参数与 fd 泄漏 | `docs/evidence/logs/os-udp-sendto-test.log` |
| std.os IPv4 multicast setsockopt | `make os-udp-multicast-test` | `OS_UDP_MULTICAST_OK` | std.os | 本地 PASS (fresh: os-udp-multicast-test)；真实组播加入/离开、TTL/LOOP 读回、非法参数与 fd 泄漏 | `docs/evidence/logs/os-udp-multicast-test.log` |
| std.gmap/std.gset 纯回调 each/fold | `make gmap-each-test` | `GMAP_EACH_OK` | std.gmap std.gset | 本地 PASS (fresh: gmap-each-test)；空/单/增长/墓碑/损坏头部、纯回调负例与双后端 parity | `docs/evidence/logs/gmap-each-test.log` |

## 7. 未验证/进行中项（如实记录）

| 项目 | 状态 | 证据/缺口 |
|---|---|---|
| trait objects 阶段 8D（方法值） | 进行中（未验证） | 方法值接收者绑定/借用/线性消费与 `call.fn` 调用未实现，保持 `E_TYPE_INVALID [ANL] unknown expression form` 拒绝文本 |
| trait objects 阶段 8E（`.anh` 契约、ABI 版本与全量升级） | 进行中（未验证） | `(trait-objects ...)` 可选契约段、ABI 版本检查与缓存失效未实现，见 `docs/TRAITS_OBJECTS.md` |
| Windows VM / 当前基线 MinGW 交叉构建 | 未验证 | 宿主缺 MinGW gcc 与 `build-win/libanlangrt.a`，`make win-native-test` 输出显式 skip；当前基线未在 Windows 10 VM 复跑（BA-007/BA-017） |
| kqueue / macOS / BSD 真实 provider 与套接字路径 | 未验证 | Linux 仅 ENOSYS 桩（`make kqueue-stub-test`/`kqueue-compile-guard`）；无 macOS/BSD runner 实跑证据（BA-006） |

## 8. 未证明项摘要

- GitHub Actions 远端结果：分支未推送，需推送后补充各 job 的 run URL/结论；本地验证命令为 `make -j4 && make stdlib-evidence-test && make test && make sync-test && make consistency-test`。
- `make tls-handshake-test` 在 2026-12-22 本地运行失败（`hs_neg` 原生输出与期望偏差：`verify_failed/handshake_failed` 变为 `unknown/-2/8`）；已记入 audit backlog，未在证据 gate 中伪装通过。
- 目标平台：`std.os` kqueue/IOCP、`std.async` kqueue/iocp provider、Windows 进程/套接字/文件语义只有 Linux 桩或宿主 suite 覆盖；macOS/BSD/Windows 真实路径未证明。
- 性能门禁：Issue #12/#13/#16 要求的 TLS/加密吞吐、10k 条目 fs 遍历/stat、集合 10k/100k 基准、协议 fuzz 吞吐尚未落库；当前只有 unicode/mstr/coro/provider 的 sanity/阶段数据。
- 文档粒度：`docs/STDLIB.md` 覆盖模块与主要公开 API，但部分模块的辅助/生成函数（如 `std.codec`/`std.http1_client`/`std.json` 内部 helper）既未标记 private 也未逐项文档化；`std.unicode_data` 仅有经 `std.utf8` 的间接测试。
- CI docs job 历史失败：现有 CI 运行记录显示 docs job 在未初始化 `anlang` 子模块时无法解析 `../anlang/docs/NAMING.md`；本轮本地已确认该文件存在，工作流修复建议记入 audit backlog。

