#!/usr/bin/env python3
"""Standard-library acceptance evidence gate and dashboard generator.

Default mode (`make stdlib-evidence-test`):
  * reconciles `anlang/lib/std/*.anl` modules with `docs/STDLIB.md` and
    `anlang/docs/STDLIB.md` (byte-identical) and the MCP module count;
  * validates every row of `docs/evidence/STDLIB_EVIDENCE.md` against the
    module inventory, Makefile targets, test scripts and commit history;
  * runs the fast key smoke targets fresh and checks their raw success markers;
  * validates the committed raw logs for the heavier key smoke targets;
  * runs new dual-backend regression tests for std.io extended output helpers,
    std.bit u32/u64 extension functions and std.testing positive/negative
    assertions (failed assertions must abort on interpreter and native);
  * prints raw marker lines plus a final `stdlib evidence smoke ok: ...` line.

`--write` regenerates the fresh raw logs and `docs/evidence/STDLIB_EVIDENCE.md`.
`--capture-target <make-target>...` runs extra heavy targets once and stores
their raw output under `docs/evidence/logs/` after checking their marker.

Evidence honesty/idempotency guarantees enforced by this gate:
  * evidence table module rows == `anlang/lib/std/*.anl` modules == MCP count;
  * only targets actually re-run fresh this round are labelled
    `本地 PASS (fresh: <target>)`; captured/other targets are labelled
    `本轮未重跑` and never falsely reported as PASS;
  * commit cells must equal the real last file commit in the `anlang`
    submodule (`git -C anlang log -1 --format=%h -- lib/std/<m>.anl`);
  * no scratch/temporary paths (`/tmp/...`, `mkdtemp`, etc.) may leak into the
    dashboard or archived logs;
  * `--write` is idempotent (volatile timings/temp paths in fresh raw logs are
    normalized deterministically).
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLS = ROOT / "anlang" / "lib" / "std"
DOCS = ROOT / "docs"
EVIDENCE_DIR = DOCS / "evidence"
LOG_DIR = EVIDENCE_DIR / "logs"
EVIDENCE_DOC = EVIDENCE_DIR / "STDLIB_EVIDENCE.md"
BACKLOG = ROOT / "audit" / "backlog" / "STDLIB_EVIDENCE.md"

FORBIDDEN = ["TBD", "TODO", "PLACEHOLDER", "待补", "待填", "占位", "N/A", "???"]
SELF_TARGET = "stdlib-evidence-test"
SCRATCH_PATTERNS = [
    r"/tmp/",
    r"/var/tmp/",
    r"/var/folders/",
    r"[A-Za-z]:\\[^\s'\"`]*_temp\\",
    r"anl-stdlib-evidence-",
    r"\bmkdtemp\b",
    r"\btempfile\b",
    r"\bscratch\b",
]

# Markers printed by the tests. Every fresh/logged target must contain its
# marker in the captured output; `make stdlib-evidence-test` fails otherwise.
MARKERS = {
    "io-test": "io smoke ok",
    "containers-test": "containers smoke ok",
    "bit-ext-test": "bit ext smoke ok",
    "bit-gray-test": "bit gray smoke ok",
    "codec-test": "codec smoke ok:",
    "regex-test": "regex smoke ok",
    "zlib-test": "zlib smoke ok",
    "hash-test": "hash collections smoke ok",
    "path-test": "path normalize smoke ok",
    "mem-arena-test": "mem arena smoke ok",
    "mem-handles-test": "mem handles smoke ok",
    "vec-test": "vec smoke ok",
    "vec64-test": "vec64 smoke ok",
    "strmap-test": "strmap smoke ok",
    "strbuf-test": "strbuf smoke ok",
    "set-test": "set smoke ok",
    "map-test": "map smoke ok",
    "random-test": "random smoke ok",
    "gopt-test": "gopt smoke ok",
    "gpair-test": "gpair smoke ok",
    "gres-test": "gres smoke ok",
    "gdeque-test": "gdeque smoke ok",
    "gvec-test": "gvec smoke ok",
    "math-f64-test": "math f64 smoke ok",
    "math-ceil-test": "math ceil smoke ok",
    "math-comb-test": "math comb smoke ok",
    "string-escape-test": "string escape smoke ok",
    "utf8-test": "utf8 smoke ok",
    "sync-atomic-test": "sync atomic smoke ok",
    "sync-prim-test": "sync smoke ok",
    "process-time-test": "process time smoke ok",
    "dual-abi-test": "dual ABI smoke ok",
    "dual-abi-dynamic-test": "dual ABI dynamic smoke ok",
    "mstr-reclaim-test": "mstr reclaim smoke ok",
    "strvec-test": "strvec smoke ok",
    "fs-locking-test": "fs locking smoke ok",
    "crypto-safe-test": "crypto safe smoke ok",
    "unicode-case-test": "unicode case smoke ok",
    "unicode-grapheme-test": "unicode grapheme smoke ok",
    "unicode-wordbreak-test": "unicode wordbreak smoke ok:",
    "json-stream-test": "json stream smoke ok",
    "json-dom-test": "json dom smoke ok",
    "json-pointer-test": "json pointer smoke ok",
    "http-client-test": "http client smoke ok",
    "net-unix-test": "net unix smoke ok",
    "async-anio-test": "async anio smoke ok",
    "coro-sched-test": "coro sched smoke ok",
    "win-suite-test": "win suite smoke ok",
    "std-http1-test": "logic_test: ok",
    "std-http2-test": "logic_test: ok",
    "http2-hpack-test": "http2 hpack smoke ok",
    "http2-frames-test": "http2 frames smoke ok",
    "std-http3-test": "conn_test: ALL OK",
    "std-grpc-test": "logic_test: ok",
    "test": "anlangc tests: 24 run, 0 failed",
    "sync-test": "sync check ok:",
    "consistency-test": "consistency ok:",
    "agent-native-test": "agent native smoke ok:",
    "agent-memory-test": "agent memory smoke ok:",
    "agent-journal-test": "agent journal smoke ok:",
    "agent-collab-test": "agent collab smoke ok:",
    "traits-gat-test": "traits gat smoke ok",
    "traits-gat-generic-test": "TRAITS_GAT_GENERIC_OK",
    "traits-gat-contract-test": "TRAITS_GAT_CONTRACT_OK",
    "traits-gat-7d-test": "TRAITS_GAT_7D_OK",
    "traits-object-syntax-test": "traits object syntax smoke ok",
    "traits-object-safety-test": "TRAITS_OBJECT_SAFETY_OK",
    "traits-object-dyn-test": "TRAITS_OBJECT_DYN_OK",
    "coro-match-test": "CORO MATCH SMOKE OK:",
    "coro-try-result-test": "CORO_TRY_RESULT_OK:",
    "os-udp-sendto-test": "OS_UDP_SENDTO_OK",
    "os-udp-multicast-test": "OS_UDP_MULTICAST_OK",
    "gmap-each-test": "GMAP_EACH_OK",
}

# Fast key targets that are executed fresh on every evidence run.
FRESH_TARGETS = [
    "io-test",
    "containers-test",
    "bit-ext-test",
    "codec-test",
    "regex-test",
    "zlib-test",
    "hash-test",
    "path-test",
    "mem-arena-test",
    "mem-handles-test",
    "vec-test",
    "vec64-test",
    "strmap-test",
    "strbuf-test",
    "strvec-test",
    "set-test",
    "map-test",
    "random-test",
    "gopt-test",
    "gpair-test",
    "gres-test",
    "gdeque-test",
    "gvec-test",
    "math-f64-test",
    "math-ceil-test",
    "math-comb-test",
    "string-escape-test",
    "utf8-test",
    "sync-atomic-test",
    "sync-prim-test",
    "process-time-test",
    "dual-abi-test",
    "dual-abi-dynamic-test",
    "mstr-reclaim-test",
    "fs-locking-test",
    "crypto-safe-test",
    "agent-native-test",
    "traits-gat-test",
    "traits-gat-generic-test",
    "traits-gat-contract-test",
    "traits-gat-7d-test",
    "traits-object-syntax-test",
    "traits-object-safety-test",
    "traits-object-dyn-test",
    "coro-match-test",
    "coro-try-result-test",
    "os-udp-sendto-test",
    "os-udp-multicast-test",
    "gmap-each-test",
]

# Heavier key targets whose raw logs are captured once and validated by marker.
LOG_TARGETS = [
    "unicode-case-test",
    "unicode-grapheme-test",
    "unicode-wordbreak-test",
    "json-dom-test",
    "json-stream-test",
    "json-pointer-test",
    "http-client-test",
    "net-unix-test",
    "async-anio-test",
    "coro-sched-test",
    "win-suite-test",
    "std-http1-test",
    "test",
    "sync-test",
    "consistency-test",
]

# module, capability, make targets, safety/negative coverage, perf data,
# open issues, unproven items.
ROWS = [
    ("std.agent", "Agent-Native 垂直切片：类型化工具 schema/参数校验、最小权限策略、HMAC 审计日志",
     ["agent-native-test"],
     "schema/参数未知键/缺失/类型/范围/超限、默认拒绝/效果拒绝/预算耗尽、日志篡改/非规范/截断与策略重放不一致，源码无 unsafe/ptr.*",
     "无独立性能门禁",
     "AnLang Code #18",
     "仅宿主机 Linux x86_64 双后端 smoke；无跨平台、持久化、密钥轮换或工具执行器集成证据"),
    ("std.agent_memory", "Agent 记忆存储垂直切片：命名空间化 string/u64/bool 类型记录、get/set/delete/list、版本与更新计数、规范 JSON",
     ["agent-memory-test"],
     "非法存储/非规范序列化/非法命名空间与 key/类型冲突/容量与值长度边界/缺失记录，源码无 unsafe/ptr.*；跨模块导入双后端对拍",
     "无独立性能门禁",
     "AnLang Code #18（memory 细则由切片定义）",
     "仅宿主机 Linux x86_64 双后端 smoke；无跨平台、持久化/并发/事务/TTL 或性能证据"),
    ("std.agent_journal", "确定性执行与重放垂直切片：带序号 typed 事件、冻结时间/随机游标、记录/重放阶段、篡改检出、规范 JSON `anlang.journal/1`",
     ["agent-journal-test"],
     "空白/键序/摘要/确定性值/类别名称/序号/游标/阶段篡改拒绝、期望不匹配、容量与日志字节边界、非法日志负例，源码无 unsafe/ptr.*；跨模块双后端对拍",
     "无独立性能门禁",
     "AnLang Code #18（RFC item 5，细则由切片定义）",
     "仅宿主机 Linux x86_64 双后端 smoke；摘要无密钥，无持久化/并发/性能证据"),
    ("std.agent_collab", "多 Agent 协作垂直切片：命名频道/typed 消息、受控 handoff、共享任务队列与确定性规范 JSON",
     ["agent-collab-test"],
     "非法参数/状态/权限/非规范序列化/跨引用/容量与长度边界/背压，源码无 unsafe/ptr.*；跨模块导入与 Python 参考模型双后端对拍",
     "无独立性能门禁",
     "AnLang Code #18（协作细则由切片定义）",
     "仅宿主机 Linux x86_64 双后端 smoke；无跨平台、真实并发/进程通信、持久化或性能证据"),
    ("std.anio", "anio 异步事件循环/op 薄适配层",
     ["anio-adapter-test", "anio-revendor-test", "async-anio-test", "provider-conformance-test"],
     "陈旧/非法 loop 句柄、重复释放、未知 provider EINVAL、保留 provider ENOSYS",
     "provider_perf_smoke.py 的 loop_ready 等延迟报告（非门禁）",
     "AnLang Code #4/#15/#16；AnLang #11/#14/#19",
     "Windows/macOS/BSD 真实 provider 仅桩验证；CI 远端未运行"),
    ("std.anio_op_tcp", "anio op-TCP 适配层",
     ["anio-revendor-test"],
     "薄适配层 smoke 含非法参数/句柄路径校验",
     "无独立性能门禁",
     "AnLang #19",
     "仅宿主机 Linux 双后端 smoke；无独立负例矩阵与性能数据"),
    ("std.anio_pipe", "anio pipe 适配层",
     ["anio-revendor-test"],
     "薄适配层 smoke 含非法参数/句柄路径校验",
     "无独立性能门禁",
     "AnLang #19",
     "仅宿主机 Linux 双后端 smoke；无独立负例矩阵与性能数据"),
    ("std.anio_tcp", "anio TCP 适配层",
     ["anio-revendor-test"],
     "薄适配层 smoke 含非法参数/句柄路径校验",
     "无独立性能门禁",
     "AnLang #19",
     "仅宿主机 Linux 双后端 smoke；无独立负例矩阵与性能数据"),
    ("std.anio_udp", "anio UDP 适配层",
     ["anio-revendor-test"],
     "薄适配层 smoke 含非法参数/句柄路径校验",
     "无独立性能门禁",
     "AnLang #19",
     "仅宿主机 Linux 双后端 smoke；无独立负例矩阵与性能数据"),
    ("std.args", "命令行参数访问",
     ["io-test"],
     "越界 get 返回空串；原生/解释器参数注入对比",
     "无独立性能门禁",
     "AnLang #6",
     "Windows 原生参数路径仅由 win-suite-test 覆盖；无独立参数 fuzz"),
    ("std.array", "u32 切片求和/计数/排序/旋转等",
     ["test", "consistency-test"],
     "examples/stdlib/coverage.anl 覆盖 sort/reverse/swap/copy/binary_search 等主路径",
     "docs/BENCHMARKS.md 主基准包含 sum_u32/copy_u32/fill_u32",
     "AnLang #9/#16",
     "无独立 array smoke 目标（当前经 make test + consistency-test 覆盖）；空切片/越界回退负面未独立证明"),
    ("std.async", "epoll/io_uring/anio 事件循环与定时器",
     ["async-test", "async-provider-test", "async-timer-test", "provider-conformance-test"],
     "伪造/陈旧句柄、非法事件掩码、未知/保留 provider、超时边界",
     "provider_perf_smoke.py 确定性延迟报告（非严格 SLA）",
     "AnLang Code #4/#15/#16；AnLang #11",
     "kqueue/IOCP provider 在 Linux 返回 ENOSYS；macOS/BSD/Windows 真实路径未验证"),
    ("std.backend", "provider 选择与配置观测",
     ["backends-test", "provider-conformance-test"],
     "未知 provider、畸形配置行、重复键 last-wins、环境覆盖配置",
     "无独立性能门禁",
     "AnLang Code #3/#15；AnLang #16",
     "Windows 平台配置路径未单独验证"),
    ("std.bit", "位运算与 u32/u64 位操作",
     ["bit-ext-test", "bit-gray-test", "containers-test", "test", "stdlib-evidence-test"],
     "0、1、u32/u64 最大值、非 2 的幂、两次位反转还原",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #16",
     "无已知未证明项"),
    ("std.bitset", "动态位集合",
     ["containers-test"],
     "零/非法句柄、容量边界、清空与首位/末位边界",
     "无独立性能门禁",
     "AnLang #2/#9",
     "无独立 fuzz 与性能数据"),
    ("std.codec", "hex/base32/base58/base85/base64/Base45/punycode 等编解码",
     ["codec-test", "base32-test", "base32hex-test", "base45-test", "base58-test",
      "b85-test", "ascii85-test", "quoted-printable-test", "punycode-test",
      "base64-mime-test", "z85-test", "base36-test", "crockford32-test",
      "zbase32-test", "base62-test"],
     "非法字符/长度/尾部 padding 负例、Python 对拍、随机往返",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #16",
     "无独立吞吐基准"),
    ("std.coro", "无栈协程状态机与 yield 语法",
     ["coro-test", "coro-yield-test", "coro-sched-test",
      "coro-match-test", "coro-try-result-test"],
     "非法槽位/句柄、取消与恢复负例、match result/enum/struct 模式与 (try ...) 错误传播负例、双后端输出一致",
     "coro-sched-test 输出 1k/10k 切换计时（captured log）",
     "AnLang Code #14/#16；AnLang #11",
     "跨平台协程后端与长期 CPU/RSS 门禁未建立"),
    ("std.crypto", "SHA/HMAC/AES-GCM/ChaCha20-Poly1305/HKDF/PBKDF2/Ed25519/X25519",
     ["crypto-test", "crypto-safe-test", "crypto-sign-test", "aead-test"],
     "RFC/NIST 向量、篡改 tag/密文/签名、错误密钥/长度、SPKI pin 负例、zeroize",
     "无独立吞吐门禁（RFC 向量与常量时间检查为主）",
     "AnLang Code #4/#12；AnLang #10",
     "无 1 MiB AEAD/hash/TLS 吞吐基准落库（Issue #12）；Windows provider 路径未验证"),
    ("std.deque", "u32 环形双端队列",
     ["containers-test"],
     "零/非法句柄、越界 get/set 回退、环回绕边界",
     "无独立性能门禁",
     "AnLang #2/#9",
     "无独立 fuzz 与性能数据"),
    ("std.env", "环境变量读取/设置/遍历",
     ["io-test", "process-time-test"],
     "缺失变量、unset 后 has、越界 entry/name/value、设置后回读",
     "无独立性能门禁",
     "AnLang #6",
     "Windows 环境遍历顺序与边界未单独验证"),
    ("std.errno", "POSIX errno 常量与名称映射",
     ["os-net-test", "iocp-stub-test", "win-iocp-test", "provider-conformance-test"],
     "未知 errno 返回 UNKNOWN、非法 fd 错误码、Linux stub ENOSYS",
     "无独立性能门禁",
     "AnLang Code #15；AnLang #11",
     "非 Linux 平台 errno 数值差异未系统验证"),
    ("std.fmt", "整数/浮点/进制/分组格式化",
     ["fmt-base-test", "fmt-radix-test", "fmt-radix-i64-test", "fmt-grouped-test", "string-escape-test"],
     "非法 base、空串、i64 最小值、宽度/padding 边界",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #16",
     "无独立性能数据"),
    ("std.fs", "文件读写/目录遍历/glob/临时文件/锁/原子替换/异步池",
     ["fs-result-test", "fs-adv-test", "fs-async-test", "fs-locking-test",
      "fs-list-test", "fs-stat-test", "fs-walk-test", "fs-link-test", "io-test"],
     "NUL/超长路径、缺失父目录、只读/权限、目录误操作、锁冲突、取消",
     "无落库 10k 条目 stat/walk 基准（Issue #13 未完成项）",
     "AnLang Code #4/#15；AnLang #7/#13",
     "10k 条目遍历/异步吞吐基准未建立；Windows 文件语义未完整验证"),
    ("std.gdeque", "泛型 Deque<T> 环形队列",
     ["gdeque-test", "gdeque-each-test"],
     "非法/伪造句柄、effect/arity 负例、越界与环绕边界",
     "无独立性能门禁",
     "AnLang Code #3/#4",
     "无独立 fuzz 与性能数据"),
    ("std.gmap", "泛型 GMap<K,V> 开放寻址映射",
     ["gmap-test", "gmap-each-test"],
     "伪造/损坏头部 fuzz、纯调用者/移动后负例、非法容量/rehash、模板篡改、each/fold 纯回调 effect/类型/重入负例",
     "无独立性能门禁",
     "AnLang Code #3/#4；AnLang #9",
     "无独立性能基准；模块计数断言已改为动态读取"),
    ("std.gopt", "泛型 Option<T>",
     ["gopt-test"],
     "错误类型参数/fallback、非 Copy 载荷、实例化负例",
     "无独立性能门禁",
     "AnLang #4",
     "无独立性能数据"),
    ("std.gpair", "泛型 Pair<T,U>",
     ["gpair-test"],
     "错误类型参数/实例化、effect 与所有权负例",
     "无独立性能门禁",
     "AnLang #4",
     "无独立性能数据"),
    ("std.gpq", "泛型优先队列 GPQ<T> 与纯比较器函数值",
     ["gpq-test"],
     "伪造/损坏头部 fuzz、比较器签名/effect 负例、移动后与 arity 负例",
     "无独立性能门禁",
     "AnLang Code #3/#4；AnLang #9",
     "无独立性能基准；模块计数断言已改为动态读取"),
    ("std.gres", "泛型 Res<T,E>",
     ["gres-test"],
     "错误类型参数/实例化、effect 与所有权负例",
     "无独立性能门禁",
     "AnLang #4",
     "无独立性能数据"),
    ("std.gset", "泛型 GSet<K> 哈希集合",
     ["gset-test", "gmap-each-test"],
     "伪造/损坏头部 fuzz、纯调用者/移动后负例、rehash 回滚、模板篡改、each/fold 纯回调 effect/类型/重入负例",
     "无独立性能门禁",
     "AnLang Code #3/#4；AnLang #9",
     "无独立性能基准；模块计数断言已改为动态读取"),
    ("std.gstrmap", "泛型字符串键映射 GStrMap<V>",
     ["gstrmap-test"],
     "伪造/损坏头部 fuzz、固定种子墓碑、非法句柄/移动后负例、模板变更",
     "无独立性能门禁",
     "AnLang Code #3/#4；AnLang #9",
     "无独立性能数据"),
    ("std.gvec", "泛型 Vec<T> 与只读迭代/借用访问",
     ["gvec-test", "gvec-each-test", "generics-borrow-test", "generics-borrow-alias-test"],
     "非法句柄、借用别名写入/释放拒绝、effect/arity 负例",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #9",
     "无独立性能数据"),
    ("std.hash", "CRC/Adler/Murmur3/xxHash/SipHash/combine 等哈希",
     ["hash-test", "hash-crc-test", "hash-crc16-test", "hash-crc32c-test",
      "hash-crc32-bzip2-test", "hash-crc64-test", "hash-crc8-test",
      "hash-crc8-dvb-sae-test", "hash-crc32-variants-test", "hash-murmur3-test",
      "hash-xxhash32-test", "hash-siphash-test", "hash-xxhash64-test",
      "adler-test", "hash-combine-test"],
     "固定向量、长度/尾部边界、Python/C 对拍、property 测试",
     "无独立吞吐门禁",
     "AnLang Code #4；AnLang #16",
     "CRC-16 全变体目标已配置但未纳入本轮证据 gate；无吞吐基准"),
    ("std.http1", "HTTP/1.1 解析/分块/连接适配",
     ["std-http1-test", "std-protocols-test", "http-client-test"],
     "畸形报文/头部/分块、大小限制、超时与非法状态",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #17",
     "http2/http3/grpc 大型协议测试未在本轮证据 gate 重跑；无 fuzz 吞吐基准"),
    ("std.http1_client", "纯 AnLang HTTP/1.1 客户端",
     ["http-client-test"],
     "畸形响应、chunked/trailer 错误、重定向上限、头/体限制与超时",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #17",
     "loopback 仅 IPv4 本机；代理/HTTPS/压缩协商未实现（Issue #17）"),
    ("std.http1_server", "纯 AnLang HTTP/1.1 服务端会话/路由/静态文件",
     ["http1-server-test"],
     "畸形请求/走私分类/头注入、chunked 与正文上限、超时与路径穿越防护",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #17",
     "loopback 仅本机；无 HTTPS/代理/压缩协商与独立性能证据"),
    ("std.http2", "HTTP/2 帧/HPACK/连接适配",
     ["std-http2-test", "std-protocols-test"],
     "畸形帧/HPACK、流状态与错误码负例",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #17",
     "未在本轮证据 gate 重跑；无独立性能数据"),
    ("std.http2_h2c", "HTTP/2 明文 h2c 帧/连接层与 loopback 交换",
     ["http2-frames-test"],
     "严格帧尺寸/stream id/CONTINUATION 顺序/SETTINGS ACK/PING 回显/flow-control/RST/GOAWAY 负例、非法句柄、原始字节对端场景与双后端对拍",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #17",
     "仅 h2c 明文同步 loopback；无 TLS/ALPN、并发调度或推送证据"),
    ("std.http3", "HTTP/3 帧/QPACK/连接适配",
     ["std-http3-test", "std-protocols2-test"],
     "非法帧/QPACK、连接状态与边界负例",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #17",
     "未在本轮证据 gate 重跑；QUIC 传输层仍为延迟设计阶段（Issue #17）"),
    ("std.grpc", "gRPC 帧/status/metadata 与 protobuf codec",
     ["std-grpc-test", "std-protocols2-test"],
     "畸形帧/状态/metadata 与 protobuf wire 负例",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #17",
     "未在本轮证据 gate 重跑；流式/压缩等高级特性未证明"),
    ("std.io", "标量输出、stderr、stdin 读取",
     ["io-test", "test", "consistency-test", "stdlib-evidence-test"],
     "越界 args、缺失 env、stdin 边界；新增全标量 print/eprint 与断言负例",
     "无独立性能门禁",
     "AnLang Code #3/#4；AnLang #3",
     "Windows 控制台编码未单独验证"),
    ("std.json", "JSON 校验/DOM/RFC6901 指针/流式分词",
     ["json-test", "json-dom-test", "json-pointer-test", "json-stream-test",
      "json-query-test", "json-unescape-test"],
     "Python json 语料对拍、伪造句柄、非法偏移、深度/大文档上限、转义边界",
     "docs/BENCHMARKS.md：~34KB 严格校验 100 次约 4.7ms（历史实测）",
     "AnLang Code #4；AnLang #5",
     "1MB/10k 深度测试有日志但未纳入每轮 fresh gate；无每轮性能门禁"),
    ("std.map", "u32->u32 开放寻址映射",
     ["map-test", "map-helpers-test", "hash-test"],
     "非法容量/句柄、删除墓碑、扩容/重排边界、Python 对拍",
     "无独立性能门禁（Issue #9 要求 10k/100k 基准）",
     "AnLang Code #4；AnLang #9",
     "10k/100k 插入/查找/删除性能基准未落库"),
    ("std.math", "整数/浮点/素数/组合/取整数学函数",
     ["math-int-test", "math-f64-test", "math-prime-test", "math-next-prime-test",
      "math-prev-prime-test", "math-ceil-test", "math-nth-root-test",
      "math-div-test", "math-comb-test", "parse-f64-test"],
     "u64/i64 极值、除零/mod 0、溢出回绕、f64 特殊值与非法解析",
     "docs/BENCHMARKS.md 主基准包含 gcd_u32；素数/组合大用例计时见日志",
     "AnLang Code #4；AnLang #16",
     "math-int/prime/next-prime 等长目标未纳入每轮 fresh gate；无独立门禁阈值"),
    ("std.mem", "arena 与 generational 句柄表",
     ["mem-test", "mem-arena-test", "mem-handles-test"],
     "非法/伪造/陈旧句柄、双释放、容量上限、ASan/LSan 泄漏检查",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #7",
     "无独立性能基准"),
    ("std.mstr", "池化可变字符串、回收与别名生命周期",
     ["mstr-test", "mstr-fuzz-test", "mstr-view-test", "mstr-reclaim-test", "bench-mstr"],
     "固定种子 fuzz、Python 模型对拍、非法/陈旧句柄、别名与 16 MiB 上限、ASan/UBSan",
     "docs/MUTABLE_STRING.md 与 make bench-mstr：append/reuse/replace 实测数据",
     "AnLang Code #4/#15；AnLang #7",
     "无长期跨机器基准基线（仅阶段记录）"),
    ("std.net", "TCP/UDP/DNS/Unix 域套接字/地址解析",
     ["net-test", "net-resolve-test", "net-udp-test", "net-udp-server-test",
      "net-unix-test", "ipv4-test", "ipv6-test", "cidr-v4-range-test",
      "cidr-v6-range-test", "cidr-overlap-test", "net-mac-test",
      "net-mac-u64-test", "net-ptr-test", "net-hostname-test",
      "provider-conformance-test"],
     "伪造句柄、非法地址/端口/CIDR、EAGAIN/短 IO、NUL/超长 Unix 路径",
     "provider_perf_smoke.py 提供网络/事件循环延迟报告（非严格 SLA）",
     "AnLang Code #4/#15/#16；AnLang #11",
     "Windows 套接字路径与真实 TLS 集成未完整验证；无长期吞吐基准"),
    ("std.os", "低层 POSIX/io_uring/epoll/套接字/文件原语",
     ["os-test", "os-net-test", "os-fd-test", "os-meta-test", "os-zero-copy-test",
      "os-udp-sendto-test", "os-udp-multicast-test",
      "io-uring-test", "io-uring-ring-test", "io-uring-ops-test", "io-uring-sock-test",
      "kqueue-stub-test", "iocp-stub-test", "iocp-overlapped-stub-test",
      "win-iocp-test", "fs-locking-test", "provider-conformance-test"],
     "非法 fd/参数、NUL/超长路径、越界缓冲、伪造句柄、未连接 UDP sendto/recvfrom 与组播 setsockopt 非法地址/选项/值/关闭 fd 负例、io_uring 不可用跳过",
     "无独立性能门禁",
     "AnLang Code #4/#15；AnLang #11/#15",
     "kqueue/IOCP 仅 Linux 桩；macOS/BSD/Windows 真实路径未验证"),
    ("std.path", "路径规范化/相对/扩展名/glob 组件",
     ["path-test", "glob-test", "path-relative-test", "path-extension-test",
      "path-subpath-test", "path-components-test", "path-common-prefix-test",
      "path-with-stem-test"],
     "NUL 路径、`.``..` 边界、glob 非法模式与无匹配",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #13",
     "无独立性能与 fuzz 基准"),
    ("std.pq", "u32 优先队列",
     ["containers-test"],
     "零/非法句柄、空队列弹出回退、优先级边界",
     "无独立性能门禁",
     "AnLang #2/#9",
     "无独立 fuzz 与性能数据"),
    ("std.process", "进程运行/cwd/argv/exec 捕获/信号",
     ["process-test", "process-time-test"],
     "空/超长 argv、NUL 参数、超时 kill/reap、退出码/信号、输出上限",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #6",
     "Windows 进程创建/信号路径未完整验证；无异步进程测试"),
    ("std.random", "SplitMix64 随机辅助",
     ["random-test"],
     "固定种子向量、确定性输出、边界输入",
     "无独立性能门禁",
     "AnLang Code #4",
     "无独立统计/性能测试"),
    ("std.regex", "POSIX 正则安全封装",
     ["regex-test"],
     "非法 pattern 返回 0/err(EINVAL)、空串/不匹配、编译/匹配/释放生命周期、match_span/matches_span 起止区间与 no_match/err 区分、无效句柄 EBADF、provider 未知 EINVAL/保留 pcre2/native ENOSYS 拒绝与 ASan/LSan",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #16",
     "Windows 上返回 ENOSYS（win-suite 契约覆盖，真实实现未证明）"),
    ("std.sched", "协作式协程调度器/定时器/取消",
     ["coro-sched-test", "async-anio-test", "coro-try-result-test"],
     "非法/双取消/双释放、定时器边界、deadline 超时、公平 FIFO、result/(try ...) 协程任务隔离",
     "coro-sched-test 输出 1k/10k 切换计时（captured log）",
     "AnLang Code #14/#15；AnLang #11",
     "长时稳定性与跨平台后端性能门禁未建立"),
    ("std.set", "u32 开放寻址集合",
     ["set-test", "set-ops-test", "set-helpers-test"],
     "非法容量/句柄、墓碑/扩容边界、集合运算空集/自身边界",
     "无独立性能门禁（Issue #9 要求集合基准）",
     "AnLang Code #4；AnLang #9",
     "10k/100k 性能基准未落库"),
    ("std.simd", "u8x16/u8x32 SIMD 字节扫描与查表",
     ["simd-test", "simd32-test", "simd-prims2-test"],
     "越界安全 load 补零、unchecked 前提与类型诊断、baseline/native CPU 对比",
     "tests/bench/bench_simd.py 可运行但未纳入门禁基线",
     "AnLang Code #4",
     "未在本轮证据 gate 重跑 objdump/CPU 证据；无基线阈值"),
    ("std.strbuf", "兼容字符串构建器（bytes 引擎）",
     ["strbuf-test", "strbuf-hex-test", "strbuf-slice-test", "bench-mstr"],
     "越界 slice、十六进制边界、大缓冲/增长、ASan/LSan",
     "docs/MUTABLE_STRING.md 与 make bench-mstr（strbuf vs mstr 实测）",
     "AnLang Code #4/#15；AnLang #7",
     "无跨机器基线；新代码建议 std.mstr"),
    ("std.string", "字符串查找/替换/裁剪/解析/距离/UUID",
     ["string-escape-test", "string-case-test", "string-ci-test", "string-uuid-test",
      "string-strip-test", "string-parse-radix-test", "string-parse-i64-radix-test",
      "string-distance-test", "test", "consistency-test"],
     "越界下标安全返回、非法进制/溢出回退、空串/边界、UUID 严格格式",
     "docs/BENCHMARKS.md 主基准包含 index_of/split/join/replace",
     "AnLang Code #4；AnLang #16",
     "string-case/strip 等长目标未纳入 fresh gate；无独立吞吐门禁"),
    ("std.strmap", "string->i64 开放寻址映射（1–2 个 std.mem arena 槽段）",
     ["strmap-test"],
     "非法/超大规模容量、无效句柄安全回退、键边界与重排、arena 槽段伪造/重复/损坏头部、单/双段边界与失败原子性",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #9",
     "无独立 fuzz 与性能基准"),
    ("std.strvec", "owned-string 动态数组（bytes 元数据 + 独立数据缓冲）",
     ["strvec-test"],
     "非法/已释放/伪造/损坏句柄、越界 get/set/remove、空串/内嵌 NUL/UTF-8、Copy 视图/独立副本生命周期、槽容量增长、16 MiB 数据上限、尾元素回收与 ASan/LSan",
     "无独立性能门禁",
     "AnLang Code #4/#15",
     "仅宿主机 Linux 双后端 smoke；无独立性能基准"),
    ("std.sync", "原子/互斥锁/条件变量/TLS",
     ["sync-prim-test", "sync-atomic-test", "sync-mutex-test", "sync-eval-test",
      "sync-runtime-test", "thread-arena-test"],
     "非法参数、并发递增/互斥/条件变量、内存模型边界、ASan/LSan",
     "无独立性能门禁",
     "AnLang Code #4/#15；AnLang #11",
     "无竞争压力/性能基线；Windows 并发路径未完整验证"),
    ("std.testing", "测试断言辅助",
     ["test", "consistency-test", "stdlib-evidence-test"],
     "新增双后端正例全断言 + 失败断言必须 abort（解释器 rc=1，原生非零退出）",
     "无独立性能门禁",
     "AnLang Code #3/#4",
     "无独立 fuzz；断言失败诊断文本在解释器/原生不同（均已验证失败语义）"),
    ("std.thread", "线程 spawn/join 与句柄表",
     ["thread-test", "thread-eval-test", "thread-arena-test"],
     "无效/重复 join、表满/句柄边界、并发字符串 arena 压力、ASan/UBSan",
     "thread-arena-test 并发压力通过；无独立吞吐基准",
     "AnLang Code #4/#15；AnLang #11",
     "Windows 线程路径仅交叉编译/宿主 suite 覆盖；无 Send/Sync 静态检查（Issue #21 相关）"),
    ("std.time", "时钟/休眠/日历/时区/格式化/解析",
     ["time-test", "time-parse-test", "time-from-parts-test", "time-offset-test",
      "time-format-test", "time-http-test", "time-iso-week-test",
      "time-offset-format-test", "time-rfc2822-test", "time-date-test",
      "time-week-date-test", "time-of-day-test", "process-time-test"],
     "闰年/非法日期、u64 边界、时区偏移、epoch 负数、解析失败回退",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #6",
     "大部分 time 子目标未纳入 fresh gate；无性能基线"),
    ("std.tls", "TLS 客户端/服务端/X.509/ALPN/SNI/步进握手",
     ["tls-test", "tls-server-test", "tls-next-test", "tls-handshake-test"],
     "证书过期/主机名/链校验、坏 tag/握手失败、SNI/ALPN、deadline 负例",
     "无独立握手/吞吐性能门禁（Issue #12 要求）",
     "AnLang Code #4/#16；AnLang #12",
     "make tls-handshake-test 在 2026-12-22 本地运行失败（hs_neg 原生输出偏差，见 audit/backlog）；未纳入证据 gate"),
    ("std.unicode_data", "Unicode 16.0.0 属性/大小写/字素/词/行/规范化表",
     ["unicode-case-test", "unicode-grapheme-test", "unicode-wordbreak-test"],
     "Unicode 16 官方向量/Python 模型对拍、NFC/NFD 往返、恶意 UTF-8",
     "Unicode smoke 输出查找/规范化线性性能行（captured log）",
     "AnLang Code #4；AnLang #8",
     "仅由 std.utf8 测试间接覆盖（无独立生成/查表单测目标）；版本升级需重新生成"),
    ("std.utf8", "严格 UTF-8/UTF-16/UTF-32、大小写、字素/词/行、NFC/NFD",
     ["utf8-test", "utf8-sanitize-test", "utf16-test", "utf16be-test",
      "utf32le-test", "utf32be-test", "utf8-truncate-test", "utf8-props-test",
      "unicode-case-test", "unicode-grapheme-test", "unicode-wordbreak-test"],
     "非法 UTF-8 保留语义、截断边界、Unicode 官方向量、固定/随机 fuzz",
     "Unicode smoke 输出线性性能与 wall 数据；无长期门禁基线",
     "AnLang Code #4；AnLang #8",
     "grapheme/wordbreak 长目标为 logged 模式；无跨机器性能基线"),
    ("std.vec", "动态 u32 向量",
     ["vec-test", "vec-bound-test", "vec-helpers-test", "vec-ops-test",
      "vec-rotate-test", "vec-dedup-test", "vec-sorted-test"],
     "越界/零句柄、容量增长与保留、remove/dedup/rotate 边界、ASan/LSan",
     "docs/BENCHMARKS.md 主基准使用数组/vec copy/fill",
     "AnLang Code #4；AnLang #9/#16",
     "部分子目标未纳入 fresh gate；无独立性能基线"),
    ("std.vec64", "动态 u64 向量",
     ["vec64-test"],
     "越界/非法句柄、容量增长边界、ASan/LSan",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #9",
     "无独立 fuzz 与性能数据"),
    ("std.zlib", "zlib/gzip 压缩解压安全封装",
     ["zlib-test"],
     "截断/损坏压缩流(EINVAL)、max_out 解压炸弹上限(EFBIG)、fallback、空输入/合法空输出、*_result 错误枚举、provider 未知 EINVAL/保留 miniz ENOSYS 拒绝与 ASan/LSan",
     "无独立性能门禁",
     "AnLang Code #4；AnLang #16",
     "无压缩吞吐基准"),
]

# Language/stdlib slice evidence refreshed in these rounds. The slice rows are
# rendered into the dashboard and validated by
# tests/stdlib_evidence_refresh_3_smoke.py and
# tests/stdlib_evidence_refresh_4_smoke.py.
SLICE_EVIDENCE = [
    ("BA-005 GAT 阶段 7B 具体 impl/默认体/泛型函数投影", "traits-gat-test",
     "LANGUAGE_COMPLETION generics", "双后端解释器/原生 + ASan/LSan + sanitized compiler"),
    ("BA-005 GAT 阶段 7C 泛型 impl/supertrait 父 GAT 投影", "traits-gat-generic-test",
     "LANGUAGE_COMPLETION generics", "泛型 impl 本地 GAT 参数/bounds 传递、supertrait 投影闭包与双后端/ASan"),
    ("BA-005 GAT 阶段 7C `.anh` 契约与无 trait 字节兼容", "traits-gat-contract-test",
     "LANGUAGE_COMPLETION generics", "GAT `.anh` 序列化/变更检测/畸形拒绝与双后端/确定性"),
    ("BA-005 GAT 阶段 7D 空参数语义与负例升级", "traits-gat-7d-test",
     "LANGUAGE_COMPLETION generics", "空参数统一 E_TYPE_INVALID、负例升级为正反例与双后端/确定性"),
    ("BA-005 阶段 8A trait 对象/方法值语法、类型与诊断码", "traits-object-syntax-test",
     "LANGUAGE_COMPLETION generics", "结构化往返/诊断码/静态分派回归双后端"),
    ("BA-005 trait objects 阶段 8B 对象安全/vtable/静态构造", "traits-object-safety-test",
     "LANGUAGE_COMPLETION generics", "对象安全矩阵、vtable/thunk/drop 槽、drop 消费与 FFI 拒绝双后端"),
    ("BA-005 trait objects 阶段 8C 动态分派 call.dyn", "traits-object-dyn-test",
     "LANGUAGE_COMPLETION generics", "vtable 槽查表与间接调用、借用/所有权/效果/区域诊断与双后端"),
    ("协程 match 模式", "coro-match-test",
     "std.coro", "result/enum/struct 模式、槽位保持与双后端 parity"),
    ("协程 Result/(try ...) 错误传播", "coro-try-result-test",
     "std.coro std.sched", "跨 yield 错误传播、std.sched 隔离与双后端 parity"),
    ("std.os 未连接 IPv4 UDP sendto/recvfrom", "os-udp-sendto-test",
     "std.os", "源地址回读、零长度/截断边界、非法参数与 fd 泄漏"),
    ("std.os IPv4 multicast setsockopt", "os-udp-multicast-test",
     "std.os", "真实组播加入/离开、TTL/LOOP 读回、非法参数与 fd 泄漏"),
    ("std.gmap/std.gset 纯回调 each/fold", "gmap-each-test",
     "std.gmap std.gset", "空/单/增长/墓碑/损坏头部、纯回调负例与双后端 parity"),
]

UNVERIFIED_ITEMS = [
    ("trait objects 阶段 8D（方法值）",
     "进行中（未验证）",
     "方法值接收者绑定/借用/线性消费与 `call.fn` 调用未实现，保持 `E_TYPE_INVALID [ANL] unknown expression form` 拒绝文本"),
    ("trait objects 阶段 8E（`.anh` 契约、ABI 版本与全量升级）",
     "进行中（未验证）",
     "`(trait-objects ...)` 可选契约段、ABI 版本检查与缓存失效未实现，见 `docs/TRAITS_OBJECTS.md`"),
    ("Windows VM / 当前基线 MinGW 交叉构建",
     "未验证",
     "宿主缺 MinGW gcc 与 `build-win/libanlangrt.a`，`make win-native-test` 输出显式 skip；当前基线未在 Windows 10 VM 复跑（BA-007/BA-017）"),
    ("kqueue / macOS / BSD 真实 provider 与套接字路径",
     "未验证",
     "Linux 仅 ENOSYS 桩（`make kqueue-stub-test`/`kqueue-compile-guard`）；无 macOS/BSD runner 实跑证据（BA-006）"),
]

# Open-issue cross reference (snapshot 2026-12-22).
OPEN_ISSUES = [
    ("Antruly/AnLangCode #4", "Security testing, fuzzing, and performance gates",
     "ASan/UBSan/C17, provider-conformance, fuzz/security smoke, bench baseline are in CI; this evidence gate adds dual-backend marker validation.",
     "Many modules still lack dedicated fuzz/numeric performance gates; see per-row unproven column and audit/backlog."),
    ("Antruly/AnLangCode #3", "AI toolchain automatic sync",
     "check_sync.py now also enforces docs/STDLIB.md byte-identity and MCP stdlib module count; stale 58-module assertions fixed in gmap/gpq/gset tests.",
     "Remote CI for this branch has not run; MCP/sync smoke must run after push."),
    ("Antruly/AnLangCode #2", "Module interfaces and incremental compilation",
     ".anh/.anlo static and .anl.so dynamic slices are covered by dual-abi-test/dual-abi-dynamic-test.",
     "Stdlib modules themselves are still consumed as source; per-module binary interface rollout remains open."),
    ("Antruly/AnLangCode #109", "Dual ABI: native AnLang binary interface",
     "Static .anh/.anlo and dynamic .anl.so tests pass locally and are linked in the evidence matrix.",
     "Only a single-module slice is proven; broad stdlib ABI/versioning coverage is future work."),
    ("Antruly/AnLangCode #1", "LLVM backend complete region/own/shared support",
     "Interpreter/native consistency gate remains green locally.",
     "Full region/own/shared lowering completeness is outside this stdlib evidence slice."),
    ("Antruly/AnLang #16", "Roadmap: stdlib production readiness",
     "Module inventory, docs, test commands, dual-backend markers and logs are now one reproducible matrix.",
     "Per-module performance gates, fuzz corpora and cross-platform evidence remain open."),
    ("Antruly/AnLang #12", "TLS client/server and extended crypto plan",
     "crypto-safe-test and dual-ABI/crypto vectors pass; negative cases are listed per module.",
     "TLS 1 MiB throughput / handshake latency benchmarks and tls-handshake local failure remain open."),
    ("Antruly/AnLang #13", "Filesystem metadata, traversal and async file IO plan",
     "fs-locking, fs-result, fs-adv, fs-async tests exist and are linked; locking smoke runs fresh.",
     "10k-entry stat/walk benchmark and full Windows semantics are not proven."),
    ("Antruly/AnLang #11", "Network IO, async operations and coroutines",
     "net-unix/http-client/async-anio/coro-sched tests and logs are linked; Linux epoll/io_uring/anio paths exercised.",
     "kqueue/IOCP real paths, async TLS integration and cross-platform benchmarks are unverified."),
    ("Antruly/AnLang #8", "Unicode/UTF-8 stdlib completion",
     "Unicode 16.0.0 case/grapheme/word/line/fold/NFC/NFD vectors and perf sanity lines have raw logs.",
     "std.unicode_data has no standalone test target; only indirect coverage through std.utf8."),
    ("Antruly/AnLang #9", "High-performance collections and generic foundations",
     "Collections and generic containers have dual-backend smoke/fuzz/negative tests; stale module-count assertions fixed.",
     "10k/100k insert/lookup/remove performance baselines are still missing."),
    ("Antruly/AnLang #7", "Mutable String reclamation and result-style fs errors",
     "mstr-test/fuzz/view/reclaim and bench-mstr plus fs result tests are linked; reclaim runs fresh.",
     "Cross-machine performance baseline is not checked in."),
    ("Antruly/AnLang #6", "std.time / std.process system capabilities",
     "time/process/env dual-backend smoke tests exist; process-time runs fresh.",
     "Windows process/signal semantics and async process APIs are not proven."),
    ("Antruly/AnLang #15", "Provider conformance, security and performance gate",
     "provider-conformance-test is mapped to provider modules and docs/CONFORMANCE.md records results.",
     "Target-platform provider backends and protocol fuzz throughput remain open."),
]


def git(args, cwd=None):
    return subprocess.run(["git"] + args, cwd=str(cwd or ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True)


def module_commit(filename):
    p = git(["log", "-1", "--format=%h", "--", f"lib/std/{filename}"], cwd=ROOT / "anlang")
    if p.returncode != 0 or not p.stdout.strip():
        raise SystemExit(f"cannot determine commit for lib/std/{filename}")
    return p.stdout.strip()


def submodule_is_shallow():
    p = git(["rev-parse", "--is-shallow-repository"], cwd=ROOT / "anlang")
    return p.stdout.strip() == "true"


def existing_commits_from_doc(text, inventory):
    commits = {}
    for line in text.splitlines():
        if not line.startswith("| `std."):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 9:
            continue
        m = re.match(r"^`([^`]+)`", cells[0])
        h = re.fullmatch(r"`([0-9a-f]{7,40})`", cells[5])
        if m and h:
            commits[m.group(1)] = h.group(1)
    if set(commits) != set(inventory):
        raise SystemExit("existing evidence dashboard cannot supply commit cells for all modules")
    return commits


def parse_makefile_targets():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    targets = {}
    for m in re.finditer(r"^([A-Za-z0-9_.-]+):[^\n]*\n((?:\t[^\n]*\n)*)", text, re.M):
        targets[m.group(1)] = m.group(2)
    return targets


MAKEFILE_TARGETS = parse_makefile_targets()


def target_scripts(target):
    if target not in MAKEFILE_TARGETS:
        raise SystemExit(f"unknown Makefile target: {target}")
    cmd = MAKEFILE_TARGETS[target]
    paths = []
    for rel in re.findall(r"tests/[A-Za-z0-9_./-]+\.(?:py|c|anl)", cmd):
        p = ROOT / rel
        if p.is_file():
            paths.append(p)
    return cmd, paths


def analyze_test_support(targets):
    """Return (dual_backend, uses_asan_lsan) derived from target commands."""
    dual = False
    asan = False
    for target in targets:
        cmd, scripts = target_scripts(target)
        has_interp = bool(re.search(r"\$\(TARGET\)\s+run\b", cmd))
        has_native = bool(re.search(r"\$\(TARGET\)\s+build\b", cmd)) or \
                     bool(re.search(r"\./\$\(BUILD_DIR\)/", cmd))
        for path in scripts:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if re.search(r'"run"|\'run\'', text) or "native-run" in text:
                has_interp = True
            if re.search(r'"build"|\'build\'', text) or "native_run" in text:
                has_native = True
            if "libasan" in text or "LD_PRELOAD" in text or "ASAN_OPTIONS" in text:
                asan = True
        if target == "test":
            # C test runner is single-process, but module rows also list consistency-test.
            continue
        if has_interp and has_native:
            dual = True
    return dual, asan


def dual_cell(targets):
    dual, asan = analyze_test_support(targets)
    if not dual:
        raise SystemExit(f"no dual-backend test target found for: {targets}")
    return "解释器+原生（I+N）+ASan/LSan" if asan else "解释器+原生（I+N）"


def module_inventory():
    mods = {}
    for f in sorted(ANLS.glob("*.anl")):
        text = f.read_text(encoding="utf-8")
        m = re.search(r"\(module\s+([^\s\)]+)", text)
        if not m:
            raise SystemExit(f"missing (module ...) in {f}")
        mods[m.group(1)] = f.name
    return mods


def validate_manifest(inventory):
    seen = set()
    for row in ROWS:
        module, _, targets, safety, perf, issues, unproven = row
        if module in seen:
            raise SystemExit(f"duplicate manifest row: {module}")
        seen.add(module)
        if module not in inventory:
            raise SystemExit(f"manifest module not in anlang/lib/std: {module}")
        if module not in (ROOT / "docs" / "STDLIB.md").read_text(encoding="utf-8"):
            raise SystemExit(f"module missing from docs/STDLIB.md: {module}")
        for field, value in [("capability", row[1]), ("safety", safety),
                             ("perf", perf), ("unproven", unproven)]:
            if not value.strip():
                raise SystemExit(f"empty {field} for {module}")
        for target in targets:
            if target not in MAKEFILE_TARGETS:
                raise SystemExit(f"manifest target missing from Makefile: {target} ({module})")
        dual_cell(targets)
    missing = sorted(set(inventory) - seen)
    if missing:
        raise SystemExit(f"modules missing from evidence manifest: {missing}")
    if len(ROWS) != len(inventory):
        raise SystemExit(
            f"evidence manifest rows {len(ROWS)} != inventory modules {len(inventory)}")


def marker_for(target):
    if target not in MARKERS:
        raise SystemExit(f"missing marker definition for target: {target}")
    return MARKERS[target]


def log_path(target):
    return LOG_DIR / f"{target}.log"


def run_make(target):
    p = subprocess.run(["make", target], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def marker_line(output, marker):
    for line in output.splitlines():
        if marker in line:
            return line.strip()
    return None


def normalize_log_output(text):
    """Strip volatile values so repeated `--write` runs are byte-identical."""
    text = re.sub(r"/(?:tmp|var/tmp|var/folders)/[^\s\"'`)\]]+", "<tmp>", text)
    text = re.sub(r"(\b\d+ cases, )\d+(?:\.\d+)?s", r"\1<time>s", text)
    text = re.sub(r"(\belapsed=)\d+(?:\.\d+)?(ns|µs|ms|s)\b", r"\1<time>\2", text)
    text = re.sub(r"(\bwall )\d+(?:\.\d+)? s\b", r"\1<time> s", text)
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\b",
                  "<timestamp>", text)
    return text


def scratch_errors(text, label):
    errors = []
    for pattern in SCRATCH_PATTERNS:
        m = re.search(pattern, text)
        if m:
            errors.append(
                f"{label}: scratch/temporary path leaked: {m.group(0)!r} (pattern {pattern})")
    return errors


def write_log(target, output, rc):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    body = normalize_log_output(output)
    errors = scratch_errors(body, f"log {target}")
    if errors:
        print("FAIL: refusing to write log with scratch path:")
        for e in errors:
            print(" -", e)
        raise SystemExit(1)
    log_path(target).write_text(
        f"$ make {target}\n# exit_code={rc}\n"
        "# normalized: volatile timing/temp paths replaced for idempotent evidence\n"
        f"{body}", encoding="utf-8")


def capture_target(target, require_marker=True):
    if target not in MAKEFILE_TARGETS:
        raise SystemExit(f"unknown Makefile target: {target}")
    rc, output = run_make(target)
    if rc != 0:
        print(f"FAIL: make {target} exited {rc}")
        print(output[-4000:])
        raise SystemExit(1)
    if require_marker:
        marker = marker_for(target)
        if marker not in output:
            print(f"FAIL: make {target} output missing marker {marker!r}")
            print(output[-4000:])
            raise SystemExit(1)
    write_log(target, output, rc)
    print(f"captured {target}: {marker_for(target)}")


def mcp_module_count():
    mcp = (ROOT / "mcp" / "anlang_mcp.py").read_text(encoding="utf-8")
    counts = re.findall(r"List\s+(\d+)\s+standard library modules", mcp)
    if not counts:
        raise SystemExit("mcp/anlang_mcp.py stdlib module count missing")
    if len(set(counts)) != 1:
        raise SystemExit(f"mcp/anlang_mcp.py has conflicting stdlib module counts: {counts}")
    return int(counts[0])


def check_docs_and_sync(inventory):
    actual_files = sorted(p.name for p in ANLS.glob("*.anl"))
    if len(actual_files) != len(inventory):
        raise SystemExit(
            f"anlang/lib/std has {len(actual_files)} .anl files but {len(inventory)} module declarations")
    root_doc = (ROOT / "docs" / "STDLIB.md").read_bytes()
    sub_doc = (ROOT / "anlang" / "docs" / "STDLIB.md").read_bytes()
    if root_doc != sub_doc:
        raise SystemExit("docs/STDLIB.md and anlang/docs/STDLIB.md are not byte-identical")
    doc_text = root_doc.decode("utf-8")
    for module in inventory:
        if module not in doc_text:
            raise SystemExit(f"module missing from docs/STDLIB.md: {module}")
    count = len(inventory)
    mcp_count = mcp_module_count()
    if mcp_count != count:
        raise SystemExit(
            f"mcp/anlang_mcp.py stdlib module count {mcp_count} != {count} modules")
    if f"List {count} standard library modules" not in (ROOT / "mcp" / "anlang_mcp.py").read_text(encoding="utf-8"):
        raise SystemExit(f"mcp/anlang_mcp.py stdlib module count is not {count}")
    for name in ["README.md", "README.zh-CN.md"]:
        text = (ROOT / name).read_text(encoding="utf-8")
        if f"7 resources, {count} stdlib modules" not in text:
            raise SystemExit(f"{name} sync-test sample does not report {count} stdlib modules")
    # The docs fix for std.io/std.bit must stay present.
    required_docs = [
        "print_u8", "print_u16", "print_u64", "print_i64", "print_f32", "print_f64",
        "eprint_u8", "eprint_u16", "is_power_of_two_u64", "next_power_of_two_u64",
        "bswap_u64", "bit_reverse_u32",
    ]
    for token in required_docs:
        if token not in doc_text:
            raise SystemExit(f"docs/STDLIB.md missing documented API token: {token}")
    # Stale hardcoded module-count assertions must not regress.
    for name in ["gmap_smoke.py", "gpq_smoke.py", "gset_smoke.py"]:
        text = (ROOT / "tests" / name).read_text(encoding="utf-8")
        if "expected 58 stdlib modules" in text or "List 58 standard library modules" in text:
            raise SystemExit(f"stale hardcoded module count remains in tests/{name}")


def ci_cell(targets):
    fresh = [t for t in targets if t in FRESH_TARGETS]
    logged = [t for t in targets if t in LOG_TARGETS]
    other = [t for t in targets
             if t not in FRESH_TARGETS and t not in LOG_TARGETS and t != SELF_TARGET]
    parts = []
    if fresh:
        parts.append(f"本地 PASS (fresh: {', '.join(fresh)})")
    if logged:
        parts.append(f"本轮未重跑（历史 log marker 已校验: {', '.join(logged)}）")
    if other:
        parts.append(f"本轮未重跑（命令与测试脚本已校验: {', '.join(other)}）")
    if SELF_TARGET in targets:
        parts.append(f"当前验收门禁（{SELF_TARGET}）")
    if not parts:
        parts.append("本轮未重跑（命令与测试脚本已校验）")
    parts.append("GitHub Actions 待运行（分支未推送）")
    return "；".join(parts)


def render_doc(inventory, commits=None):
    sub_rev = git(["rev-parse", "--short", "HEAD"], cwd=ROOT / "anlang").stdout.strip()
    sub_date = git(["log", "-1", "--format=%cs", "HEAD"], cwd=ROOT / "anlang").stdout.strip()
    lines = []
    lines.append("# 标准库验收证据仪表盘（STDLIB_EVIDENCE）")
    lines.append("")
    lines.append("本文件由 `tests/stdlib_evidence_smoke.py --write` 从仓库事实生成，禁止手工填写或留空。")
    lines.append("")
    lines.append(f"- 标准库模块数：{len(inventory)}（逐项来自 `anlang/lib/std/*.anl` 的 `(module ...)` 声明；与证据表行数及 MCP `List {len(inventory)} standard library modules` 计数一致）")
    lines.append(f"- 文档同步：`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 逐字节一致（`make sync-test` 同步检查）")
    lines.append(f"- 证据基线提交（anlang 子模块）：`{sub_rev}`（{sub_date}）")
    lines.append("- 验证平台：Linux x86_64；Windows/macOS/BSD 真实路径见各模块“未证明项”与 `audit/backlog/STDLIB_EVIDENCE.md`")
    lines.append("- CI 远端：本分支未推送，GitHub Actions 结果待运行；`.github/workflows/ci.yml` 的独立 `stdlib-evidence` job 运行 `make stdlib-evidence-test`")
    lines.append("- 复现命令：`make stdlib-evidence-test`（默认校验并 fresh 运行关键 smoke）")
    lines.append("- 原始数据：`docs/evidence/logs/*.log`")
    lines.append("")
    lines.append("## 1. 方法与判定口径")
    lines.append("")
    lines.append(f"- **模块/能力**：覆盖全部 {len(inventory)} 个 `anlang/lib/std` 模块；能力摘要对应 `docs/STDLIB.md` 的公开 API 范围。")
    lines.append("- **测试命令**：全部为仓库中真实存在的 Makefile 目标；脚本逐项解析 `Makefile` 确认目标存在。")
    lines.append("- **双后端标记**：由脚本扫描每个目标的 Makefile 命令与测试源码，确认同时包含解释器 `run` 与原生 `build` 路径；含 `LD_PRELOAD`/`libasan` 的目标标记 ASan/LSan。")
    lines.append("- **安全/负例测试**：列出该模块测试中实际存在的非法句柄、越界、畸形输入、fuzz/向量/中止等负例；不足部分写入未证明项与 audit backlog。")
    lines.append("- **性能数据**：仅登记仓库已有基准/测量输出；未建立性能门禁的模块明确写“无独立性能门禁”。")
    lines.append("- **commit**：逐模块取 `anlang` 子模块中该 `lib/std/<module>.anl` 的真实最后一次提交（`git -C anlang log -1 --format=%h -- lib/std/<module>.anl`），不复用过期 SHA。")
    lines.append("- **CI 结果**：仅本轮实际重跑并匹配 marker 的目标写 `本地 PASS (fresh: <target>)`；未重跑目标一律如实写“本轮未重跑”（历史 log marker 仅作校验，不冒充本轮 PASS）；GitHub Actions 尚未运行，不伪造远端结果。")
    lines.append("- **未证明项**：记录平台、性能、fuzz、协议/实现覆盖缺口；具体可执行任务见 `audit/backlog/STDLIB_EVIDENCE.md`。")
    lines.append("")
    lines.append("关键 smoke 判定：`make stdlib-evidence-test` 每次重新运行 fresh 目标并比对原始 marker，刷新 `docs/evidence/logs/<target>.log`（对易变耗时/temp 路径做确定性规范化以保证 `--write` 幂等）；logged 目标不重跑，只校验 `docs/evidence/logs/<target>.log` 中的历史 marker，并在矩阵中明确标注“本轮未重跑”。另在本脚本内实际执行 `std.io` 扩展输出、`std.bit` u32/u64 扩展函数、`std.testing` 正/负断言（含 abort 失败路径）的解释器与原生双后端测试。")
    lines.append("")
    lines.append("## 2. 模块证据矩阵")
    lines.append("")
    lines.append("| 模块/能力 | 测试命令 | 双后端标记 | 安全/负例测试 | 性能数据（如有） | commit | CI 结果 | 关联 open issue | 未证明项 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for row in ROWS:
        module, capability, targets, safety, perf, issues, unproven = row
        fn = inventory[module]
        commit = commits[module] if commits is not None else module_commit(fn)
        cmd = "make " + " ".join(targets)
        lines.append("| `" + module + "` " + capability + " | `" + cmd + "` | " +
                     dual_cell(targets) + " | " + safety + " | " + perf + " | `" +
                     commit + "` | " + ci_cell(targets) + " | " + issues + " | " +
                     unproven + " |")
    lines.append("")
    lines.append("## 3. 关键 smoke 原始 marker 与日志")
    lines.append("")
    lines.append("| 类型 | 命令 | 校验 marker | 原始日志 |")
    lines.append("|---|---|---|---|")
    for target in FRESH_TARGETS:
        lines.append(f"| fresh（每次执行） | `make {target}` | `{marker_for(target)}` | `docs/evidence/logs/{target}.log` |")
    for target in LOG_TARGETS:
        lines.append(f"| logged（已捕获原始输出） | `make {target}` | `{marker_for(target)}` | `docs/evidence/logs/{target}.log` |")
    lines.append("")
    lines.append("## 4. Open issues 对照")
    lines.append("")
    lines.append("| Open issue | 主题 | 本轮证据/进展 | 仍缺证据/后续 |")
    lines.append("|---|---|---|---|")
    for issue, title, evidence, gap in OPEN_ISSUES:
        lines.append(f"| {issue} | {title} | {evidence} | {gap} |")
    lines.append("")
    lines.append("## 5. 本轮修复的真实缺口")
    lines.append("")
    lines.append("1. **测试与文档计数漂移**：`tests/gmap_smoke.py`、`tests/gpq_smoke.py`、`tests/gset_smoke.py` 硬编码 `58 stdlib modules`，与当前模块清单及 README/MCP/sync-test 不一致（会导致 CI 失败）。现改为从 `anlang/lib/std/*.anl` 动态计算数量并校验 README/MCP/sync 输出。")
    lines.append("2. **文档缺失**：`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 补齐 `std.io` 的全部标量输出/错误输出/`stdin_*` 说明，以及 `std.bit` 的 `is_power_of_two_u64`、`next_power_of_two_u64`、`bswap_u64`、`bit_reverse_u32` 等已实现 API；两份文档保持逐字节一致。")
    lines.append("3. **同步门禁增强**：`scripts/check_sync.py` 新增 `docs/STDLIB.md` 与子模块副本逐字节一致检查及 MCP 模块数一致检查；`docs/AI_TOOLING.md`、技能与 README 同步加入本目标。")
    lines.append("4. **缺失测试**：新增 `make stdlib-evidence-test` 内建双后端测试，直接覆盖 `std.testing` 全部断言的正例与失败 abort 负例、`std.io` `print_*/eprint*` 全标量路径、`std.bit` 缺失的 u64/u32 扩展边界。")
    lines.append("5. **证据落库**：本矩阵、fresh/logged 原始日志与 `audit/backlog/STDLIB_EVIDENCE.md` 一并入库，默认测试模式校验日志 marker 与矩阵完整性。")
    lines.append("6. **68 模块刷新**：补入 `std.agent_journal` 缺失行，并按真实提交刷新 `std.agent_collab` 等 commit 列；证据表行数、`anlang/lib/std/*.anl` 实际模块数与 MCP 计数三方一致。")
    lines.append("7. **诚实状态与安全路径**：CI 结果列仅对本轮 fresh 目标写 `本地 PASS (fresh: ...)`，未重跑目标写“本轮未重跑”；门禁拒绝“本轮未重跑”被误标 PASS、拒绝临时目录路径（如 `/tmp`）进入仪表盘与日志。")
    lines.append("8. **生成幂等**：fresh 原始日志规范化易变计时/temp 路径，连续两次 `python3 tests/stdlib_evidence_smoke.py --write` 不产生差异。")
    lines.append("9. **本轮切片刷新（2026-12-22）**：在 GAT 7B、coro match/result-try、stage 8A trait object syntax、os 未连接 UDP/multicast、gmap/gset each/fold 合入后刷新模块 commit 列与证据日志，新增 `traits-gat-test`、`traits-object-syntax-test`、`coro-match-test`、`coro-try-result-test`、`os-udp-sendto-test`、`os-udp-multicast-test`、`gmap-each-test` 的 marker、模块矩阵映射与 fresh 证据；新增 `tests/stdlib_evidence_refresh_3_smoke.py` 与 `make stdlib-evidence-test` 串联刷新门禁。")
    lines.append("10. **第 4 轮切片刷新（2026-12-22）**：在 GAT 7C（泛型 impl/supertrait 父 GAT 投影与 `.anh` 契约）、trait objects 8B（对象安全/vtable/静态构造）与 8C（`call.dyn` 动态分派）合入后刷新模块 commit 列与证据日志，新增 `traits-gat-generic-test`、`traits-gat-contract-test`、`traits-object-safety-test`、`traits-object-dyn-test` 的 marker、模块矩阵映射与 fresh 证据，并将 7C/8B/8C 从“进行中/未验证”更新为已实现并有门禁证据；新增 `tests/stdlib_evidence_refresh_4_smoke.py` 与 `make stdlib-evidence-test` 串联刷新门禁。")
    lines.append("")
    lines.append("## 6. 语言/标准库切片证据（本轮刷新）")
    lines.append("")
    lines.append("| 切片 | 命令 | 校验 marker | 模块/语言行 | 状态 | 原始日志 |")
    lines.append("|---|---|---|---|---|---|")
    for slice_name, target, module, note in SLICE_EVIDENCE:
        marker = marker_for(target)
        if target in FRESH_TARGETS:
            status = f"本地 PASS (fresh: {target})"
        elif target in LOG_TARGETS:
            status = "本轮未重跑（历史 log marker 已校验）"
        else:
            status = "本轮未重跑（命令与测试脚本已校验）"
        lines.append(f"| {slice_name} | `make {target}` | `{marker}` | {module} | {status}；{note} | `docs/evidence/logs/{target}.log` |")
    lines.append("")
    lines.append("## 7. 未验证/进行中项（如实记录）")
    lines.append("")
    lines.append("| 项目 | 状态 | 证据/缺口 |")
    lines.append("|---|---|---|")
    for item, status, detail in UNVERIFIED_ITEMS:
        lines.append(f"| {item} | {status} | {detail} |")
    lines.append("")
    lines.append("## 8. 未证明项摘要")
    lines.append("")
    lines.append("- GitHub Actions 远端结果：分支未推送，需推送后补充各 job 的 run URL/结论；本地验证命令为 `make -j4 && make stdlib-evidence-test && make test && make sync-test && make consistency-test`。")
    lines.append("- `make tls-handshake-test` 在 2026-12-22 本地运行失败（`hs_neg` 原生输出与期望偏差：`verify_failed/handshake_failed` 变为 `unknown/-2/8`）；已记入 audit backlog，未在证据 gate 中伪装通过。")
    lines.append("- 目标平台：`std.os` kqueue/IOCP、`std.async` kqueue/iocp provider、Windows 进程/套接字/文件语义只有 Linux 桩或宿主 suite 覆盖；macOS/BSD/Windows 真实路径未证明。")
    lines.append("- 性能门禁：Issue #12/#13/#16 要求的 TLS/加密吞吐、10k 条目 fs 遍历/stat、集合 10k/100k 基准、协议 fuzz 吞吐尚未落库；当前只有 unicode/mstr/coro/provider 的 sanity/阶段数据。")
    lines.append("- 文档粒度：`docs/STDLIB.md` 覆盖模块与主要公开 API，但部分模块的辅助/生成函数（如 `std.codec`/`std.http1_client`/`std.json` 内部 helper）既未标记 private 也未逐项文档化；`std.unicode_data` 仅有经 `std.utf8` 的间接测试。")
    lines.append("- CI docs job 历史失败：现有 CI 运行记录显示 docs job 在未初始化 `anlang` 子模块时无法解析 `../anlang/docs/NAMING.md`；本轮本地已确认该文件存在，工作流修复建议记入 audit backlog。")
    lines.append("")
    return "\n".join(lines) + "\n"


def parse_module_rows(text):
    rows = []
    for line in text.splitlines():
        if not line.startswith("| `std."):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not cells:
            continue
        m = re.match(r"^`([^`]+)`", cells[0])
        if m:
            rows.append((m.group(1), cells, line))
    return rows


def validate_evidence_counts(text, inventory, mcp_count):
    errors = []
    rows = parse_module_rows(text)
    names = [name for name, _, _ in rows]
    if len(rows) != len(inventory):
        errors.append(
            f"evidence table module rows {len(rows)} != actual modules {len(inventory)}")
    if len(rows) != mcp_count:
        errors.append(
            f"evidence table module rows {len(rows)} != MCP module count {mcp_count}")
    if len(names) != len(set(names)):
        dupes = sorted({n for n in names if names.count(n) > 1})
        errors.append(f"duplicate evidence module rows: {dupes}")
    unknown = sorted(set(names) - set(inventory))
    if unknown:
        errors.append(f"unknown evidence module rows: {unknown}")
    missing = sorted(set(inventory) - set(names))
    if missing:
        errors.append(f"missing evidence module rows: {missing}")
    return errors


def commit_cell_errors(text, inventory):
    errors = []
    rows = {name: cells for name, cells, _ in parse_module_rows(text)}
    for module in sorted(inventory):
        cells = rows.get(module)
        if not cells or len(cells) < 9:
            continue
        real = module_commit(inventory[module])
        claimed = cells[5].strip("`")
        if claimed != real:
            errors.append(
                f"row for {module} stale commit cell {claimed!r} != real {real!r}")
    return errors


def validate_ci_cell(module, cell, targets):
    errors = []
    if "本地 PASS（" in cell:
        errors.append(f"row for {module} uses legacy fullwidth PASS label")
    if re.search(r"本地 PASS\s*\(log", cell):
        errors.append(f"row for {module} mislabels historical log as PASS")
    pass_groups = re.findall(r"本地 PASS \(fresh: ([^)]*)\)", cell)
    pass_targets = []
    for group in pass_groups:
        pass_targets.extend(t for t in (x.strip() for x in group.split(",")) if t)
    if "本地 PASS" in cell and not pass_groups:
        errors.append(f"row for {module} claims PASS without fresh marker")
    if cell.count("本地 PASS") != len(pass_groups):
        errors.append(f"row for {module} contains unflagged PASS claim")
    fresh_targets = [t for t in targets if t in FRESH_TARGETS]
    for target in pass_targets:
        if target not in FRESH_TARGETS:
            errors.append(
                f"row for {module} mislabels non-fresh target as PASS: {target}")
        if target not in targets:
            errors.append(
                f"row for {module} PASS target not in row command: {target}")
    if set(pass_targets) != set(fresh_targets):
        errors.append(
            f"row for {module} fresh PASS set {sorted(set(pass_targets))} "
            f"!= expected {sorted(fresh_targets)}")
    nonfresh = [t for t in targets if t not in FRESH_TARGETS and t != SELF_TARGET]
    if nonfresh and "本轮未重跑" not in cell:
        errors.append(f"row for {module} omits 本轮未重跑 for non-fresh targets")
    if not fresh_targets and "本地 PASS" in cell:
        errors.append(f"row for {module} non-fresh row mislabeled PASS")
    if not cell or ("本地 PASS" not in cell and "本轮未重跑" not in cell
                    and "当前验收门禁" not in cell):
        errors.append(f"row for {module} malformed CI result cell")
    return errors


def validate_doc_text(text, inventory, mcp_count=None):
    errors = []
    required_headers = ["模块/能力", "测试命令", "双后端标记", "安全/负例测试",
                        "性能数据（如有）", "commit", "CI 结果", "未证明项"]
    lines = text.splitlines()
    header_lines = [ln for ln in lines
                    if ln.strip().startswith("|") and "模块/能力" in ln]
    if not header_lines:
        errors.append("missing module evidence table header")
    else:
        header_cells = [c.strip() for c in header_lines[0].strip().strip("|").split("|")]
        for h in required_headers:
            if h not in header_cells:
                errors.append(f"missing table column: {h}")
    for token in FORBIDDEN:
        if token in text:
            errors.append(f"placeholder token found: {token}")
    if mcp_count is not None:
        errors.extend(validate_evidence_counts(text, inventory, mcp_count))
    errors.extend(scratch_errors(text, "evidence dashboard"))
    for module in sorted(inventory):
        pattern = re.compile(r"^\|\s*`" + re.escape(module) + r"`(?:\s|\|)")
        hits = [ln for ln in lines if pattern.match(ln)]
        if len(hits) != 1:
            errors.append(f"module row count {len(hits)} for {module}")
            continue
        cells = [c.strip() for c in hits[0].strip().strip("|").split("|")]
        if len(cells) < 9:
            errors.append(f"row for {module} has {len(cells)} cells, expected 9")
            continue
        cmd_cell = cells[1].strip("`")
        row_targets = []
        if not cmd_cell.startswith("make "):
            errors.append(f"row for {module} test command malformed: {cmd_cell}")
        else:
            row_targets = cmd_cell[5:].split()
            for target in row_targets:
                if target not in MAKEFILE_TARGETS:
                    errors.append(f"row for {module} references unknown target: {target}")
        if not cells[2] or "I+N" not in cells[2]:
            errors.append(f"row for {module} missing dual-backend marker")
        if not re.fullmatch(r"`[0-9a-f]{7,40}`", cells[5]):
            errors.append(f"row for {module} malformed commit cell: {cells[5]}")
        errors.extend(validate_ci_cell(module, cells[6], row_targets))
    return errors


def verify_evidence_doc(inventory):
    if not EVIDENCE_DOC.is_file():
        raise SystemExit(f"missing evidence dashboard: {EVIDENCE_DOC}")
    text = EVIDENCE_DOC.read_text(encoding="utf-8")
    mcp_count = mcp_module_count()
    errors = validate_doc_text(text, inventory, mcp_count=mcp_count)
    if errors:
        print("evidence dashboard validation failed:")
        for e in errors:
            print(" -", e)
        raise SystemExit(1)
    if submodule_is_shallow():
        # Shallow CI checkouts cannot reconstruct per-file commit history; keep
        # the committed hashes after validating their format and module rows.
        commits = existing_commits_from_doc(text, inventory)
        expected = render_doc(inventory, commits=commits)
    else:
        cerrs = commit_cell_errors(text, inventory)
        if cerrs:
            print("evidence dashboard commit validation failed:")
            for e in cerrs:
                print(" -", e)
            raise SystemExit(1)
        expected = render_doc(inventory)
    if text != expected:
        print("evidence dashboard is stale; rerun: python3 tests/stdlib_evidence_smoke.py --write")
        import difflib
        for line in list(difflib.unified_diff(
                text.splitlines(), expected.splitlines(),
                "docs/evidence/STDLIB_EVIDENCE.md", "expected", lineterm=""))[:80]:
            print(line)
        raise SystemExit(1)


def verify_backlog():
    if not BACKLOG.is_file():
        raise SystemExit(f"missing audit backlog: {BACKLOG}")
    text = BACKLOG.read_text(encoding="utf-8")
    if "- [ ]" not in text:
        raise SystemExit("audit backlog has no open checkbox items")
    for needle in ["tls-handshake-test", "Windows", "10k", "GitHub Actions"]:
        if needle not in text:
            raise SystemExit(f"audit backlog missing concrete task keyword: {needle}")


def check_logs_for_targets(targets, check_marker=True):
    for target in targets:
        path = log_path(target)
        if not path.is_file():
            raise SystemExit(f"missing raw evidence log: {path}")
        text = path.read_text(encoding="utf-8")
        errors = scratch_errors(text, f"raw evidence log {path.name}")
        if errors:
            for e in errors:
                print("FAIL:", e)
            raise SystemExit(1)
        if check_marker:
            marker = marker_for(target)
            if marker not in text:
                raise SystemExit(f"raw evidence log {path} lacks marker {marker!r}")
        if "exit_code=0" not in text:
            raise SystemExit(f"raw evidence log {path} did not record exit_code=0")


def verify_all_logs_clean():
    if not LOG_DIR.is_dir():
        raise SystemExit(f"missing evidence log directory: {LOG_DIR}")
    for path in sorted(LOG_DIR.glob("*.log")):
        text = path.read_text(encoding="utf-8")
        errors = scratch_errors(text, f"evidence log {path.name}")
        if errors:
            print("evidence logs validation failed:")
            for e in errors:
                print(" -", e)
            raise SystemExit(1)


def run_fresh_targets(write=False, print_markers=False):
    for target in FRESH_TARGETS:
        marker = marker_for(target)
        rc, output = run_make(target)
        if rc != 0:
            print(f"FAIL: fresh target make {target} exited {rc}")
            print(output[-4000:])
            raise SystemExit(1)
        line = marker_line(output, marker)
        if line is None:
            print(f"FAIL: fresh target make {target} missing marker {marker!r}")
            print(output[-4000:])
            raise SystemExit(1)
        if print_markers:
            print(f"marker {target}: {line}")
        if write:
            write_log(target, output, rc)
        else:
            # Also validate the committed raw log for this fresh target.
            path = log_path(target)
            if not path.is_file() or marker not in path.read_text(encoding="utf-8"):
                raise SystemExit(f"committed raw log missing/without marker for {target}: {path}")


def run_anl_both(tmp, name, source, expect_rc=0):
    src = tmp / f"{name}.anl"
    src.write_text(source, encoding="utf-8")
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    exe = tmp / name
    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print(rb.stdout.decode("utf-8", "replace"))
        print(rb.stderr.decode("utf-8", "replace"))
        raise SystemExit(f"gap test {name}: native build failed")
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return ri, rn


GAP_POSITIVE = '''(anl 1 (module evidence_gap_positive)
  (import "__ROOT__/lib/std/io.anl"
    (only print_u8 println_u8 print_u16 println_u16 println_u32 println_u64
          println_i64 println_i32 print_f32 println_f32 print_f64 println_f64
          println_bool eprint_string eprintln_string eprint_u16 eprintln_u16
          eprintln_u8))
  (import "__ROOT__/lib/std/bit.anl"
    (only is_power_of_two_u64 next_power_of_two_u64 bswap_u64 bit_reverse_u32))
  (import "__ROOT__/lib/std/testing.anl"
    (only assert assert_true assert_false assert_eq_u32 assert_ne_u32
          assert_eq_u64 assert_ne_u64 assert_eq_bool assert_eq_string
          assert_eq_i32 assert_eq_i64 assert_lt_u32 assert_le_u32
          assert_gt_u32 assert_ge_u32))
  (fn main (params) (ret u32) (effects io alloc abort)
    (call print_u8 (const u8 65))
    (call print_u8 (const u8 66))
    (call println_u16 (const u16 1234))
    (call println_u32 (const u32 4294967295))
    (call println_u64 (const u64 18446744073709551615))
    (call println_i64 (const i64 -9223372036854775808))
    (call println_i32 (const i32 -2147483648))
    (call println_f32 (const f32 1.5))
    (call println_f64 (const f64 2.5))
    (call println_bool (const bool true))
    (call eprint_string "err")
    (call eprintln_string "")
    (call eprint_u16 (const u16 7))
    (call eprintln_u16 (const u16 8))
    (call eprintln_u8 (const u8 9))
    (call println_bool (call is_power_of_two_u64 (const u64 0)))
    (call println_bool (call is_power_of_two_u64 (const u64 1)))
    (call println_bool (call is_power_of_two_u64 (const u64 1024)))
    (call println_bool (call is_power_of_two_u64 (const u64 1023)))
    (call println_bool (call is_power_of_two_u64 (const u64 9223372036854775808)))
    (call println_bool (call is_power_of_two_u64 (const u64 18446744073709551615)))
    (call println_u64 (call next_power_of_two_u64 (const u64 0)))
    (call println_u64 (call next_power_of_two_u64 (const u64 1)))
    (call println_u64 (call next_power_of_two_u64 (const u64 1000)))
    (call println_u64 (call next_power_of_two_u64 (const u64 9223372036854775808)))
    (call println_u64 (call next_power_of_two_u64 (const u64 18446744073709551615)))
    (call println_u64 (call bswap_u64 (const u64 72623859790382856)))
    (call println_u32 (call bit_reverse_u32 (const u32 0)))
    (call println_u32 (call bit_reverse_u32 (const u32 1)))
    (call println_u32 (call bit_reverse_u32 (const u32 2147483648)))
    (call println_u32 (call bit_reverse_u32 (const u32 4294967295)))
    (call println_u32 (call bit_reverse_u32 (call bit_reverse_u32 (const u32 305419896))))
    (call assert (const bool true))
    (call assert_true (const bool true))
    (call assert_false (const bool false))
    (call assert_eq_u32 (const u32 1) (const u32 1))
    (call assert_ne_u32 (const u32 1) (const u32 2))
    (call assert_eq_u64 (const u64 1) (const u64 1))
    (call assert_ne_u64 (const u64 1) (const u64 2))
    (call assert_eq_bool (const bool true) (const bool true))
    (call assert_eq_string "a" "a")
    (call assert_eq_i32 (const i32 -1) (const i32 -1))
    (call assert_eq_i64 (const i64 -1) (const i64 -1))
    (call assert_lt_u32 (const u32 1) (const u32 2))
    (call assert_le_u32 (const u32 2) (const u32 2))
    (call assert_gt_u32 (const u32 3) (const u32 2))
    (call assert_ge_u32 (const u32 2) (const u32 2))
    (return (const u32 0))))
'''

GAP_POSITIVE_OUT = """65661234
4294967295
18446744073709551615
-9223372036854775808
-2147483648
1.5
2.5
true
false
true
true
false
true
false
1
1
1024
9223372036854775808
0
578437695752307201
0
2147483648
1
4294967295
305419896
"""

GAP_POSITIVE_ERR = "err\n78\n9\n"

GAP_NEGATIVES = {
    "assert_true_false": '''(anl 1 (module evidence_gap_assert)
  (import "__ROOT__/lib/std/testing.anl" (only assert_true))
  (import "__ROOT__/lib/std/io.anl" (only eprintln_u64))
  (fn main (params) (ret u32) (effects io alloc abort)
    (call eprintln_u64 (const u64 9))
    (call assert_true (const bool false))
    (call eprintln_u64 (const u64 10))
    (return (const u32 0))))
''',
    "assert_eq_u64_mismatch": '''(anl 1 (module evidence_gap_assert2)
  (import "__ROOT__/lib/std/testing.anl" (only assert_eq_u64))
  (import "__ROOT__/lib/std/io.anl" (only eprintln_u64))
  (fn main (params) (ret u32) (effects io alloc abort)
    (call eprintln_u64 (const u64 9))
    (call assert_eq_u64 (const u64 7) (const u64 8))
    (call eprintln_u64 (const u64 10))
    (return (const u32 0))))
''',
}


def run_gap_tests():
    if not ANLANG.exists():
        raise SystemExit("build/anlangc missing; run make first")
    with tempfile.TemporaryDirectory(prefix="anl-stdlib-evidence-") as td:
        tmp = Path(td)
        root = str(ROOT)
        ri, rn = run_anl_both(tmp, "gap_positive", GAP_POSITIVE.replace("__ROOT__", root))
        if ri.returncode != 0 or rn.returncode != 0:
            print("interp rc:", ri.returncode, ri.stdout, ri.stderr)
            print("native rc:", rn.returncode, rn.stdout, rn.stderr)
            raise SystemExit("gap positive test failed to run")
        interp_out = ri.stdout
        expected = GAP_POSITIVE_OUT.encode()
        if interp_out == expected + b"0\n":
            interp_out = expected
        if interp_out != expected or rn.stdout != expected:
            print("interp out:", ri.stdout.decode())
            print("native out:", rn.stdout.decode())
            print("expected:", GAP_POSITIVE_OUT)
            raise SystemExit("gap positive output mismatch")
        if ri.stderr.decode() != GAP_POSITIVE_ERR or rn.stderr.decode() != GAP_POSITIVE_ERR:
            print("interp err:", ri.stderr)
            print("native err:", rn.stderr)
            print("expected err:", GAP_POSITIVE_ERR)
            raise SystemExit("gap positive stderr mismatch")
        for name, source in GAP_NEGATIVES.items():
            ri, rn = run_anl_both(tmp, name, source.replace("__ROOT__", root))
            if ri.returncode == 0:
                raise SystemExit(f"negative gap test {name}: interpreter unexpectedly succeeded")
            if rn.returncode == 0:
                raise SystemExit(f"negative gap test {name}: native unexpectedly succeeded")
            if b"9\n" not in ri.stderr or b"10\n" in ri.stderr or b"10\n" in ri.stdout:
                raise SystemExit(f"negative gap test {name}: interpreter abort boundary wrong: out={ri.stdout!r} err={ri.stderr!r}")
            if b"9\n" not in rn.stderr or b"10\n" in rn.stderr or b"10\n" in rn.stdout:
                raise SystemExit(f"negative gap test {name}: native abort boundary wrong: out={rn.stdout!r} err={rn.stderr!r}")
            if b"abort" not in ri.stderr.lower():
                raise SystemExit(f"negative gap test {name}: interpreter missing abort diagnostic")
        # Negative validator fixtures: missing/duplicate module rows, placeholder
        # token, missing column, MCP count mismatch, stale commit, non-fresh row
        # falsely labelled PASS and scratch paths must all be rejected.
        inventory = module_inventory()
        base = EVIDENCE_DOC.read_text(encoding="utf-8")
        count = len(inventory)
        base_errors = validate_doc_text(base, inventory, mcp_count=count)
        if base_errors:
            raise SystemExit("positive evidence dashboard fixture rejected: " +
                             "; ".join(base_errors))
        def replace_ci(text, module, new_ci):
            out = []
            changed = False
            for ln in text.splitlines():
                if ln.startswith("| `" + module + "`"):
                    cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                    cells[6] = new_ci
                    out.append("| " + " | ".join(cells) + " |")
                    changed = True
                else:
                    out.append(ln)
            if not changed:
                raise SystemExit(f"fixture mutation could not find row {module}")
            return "\n".join(out) + "\n"
        io_row = next(ln for ln in base.splitlines()
                      if ln.startswith("| `std.io`"))
        mutations = [
            ("missing_module", "\n".join(ln for ln in base.splitlines()
                                         if not ln.startswith("| `std.io`")) + "\n"),
            ("duplicate_module", base + io_row + "\n"),
            ("placeholder", base.replace("无已知未证明项", "TBD", 1)),
            ("missing_column", base.replace("| 未证明项 |", "|", 1)),
            ("unrerun_mislabeled_pass",
             replace_ci(base, "std.agent_memory",
                        "本地 PASS (fresh: agent-memory-test)")),
            ("legacy_log_pass",
             replace_ci(base, "std.array", "本地 PASS（log: test, consistency-test）")),
            ("scratch_path", base.replace("无已知未证明项",
                                          "/tmp/anl-stdlib-evidence-scratch", 1)),
        ]
        for name, mutated in mutations:
            errs = validate_doc_text(mutated, inventory, mcp_count=count)
            if not errs:
                raise SystemExit(f"negative validator fixture {name} was not rejected")
        # Count mismatch (MCP vs rows vs inventory) must be rejected.
        if not validate_evidence_counts(base, inventory, count + 1):
            raise SystemExit("negative count fixture MCP mismatch was not rejected")
        # Corrupt the commit cell directly.
        lines = []
        for ln in base.splitlines():
            if ln.startswith("| `std.io`"):
                cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                cells[5] = "`deadbee`"
                ln = "| " + " | ".join(cells) + " |"
            lines.append(ln)
        if not commit_cell_errors("\n".join(lines) + "\n", inventory):
            raise SystemExit("negative fixture stale commit cell was not rejected")
    print("gap tests ok: std.io/std.bit/std.testing positive+negative dual-backend and evidence validator fixtures")


def write_evidence(inventory):
    verify_backlog()
    run_fresh_targets(write=True, print_markers=True)
    check_logs_for_targets(LOG_TARGETS)
    verify_all_logs_clean()
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    EVIDENCE_DOC.write_text(render_doc(inventory), encoding="utf-8")
    text = EVIDENCE_DOC.read_text(encoding="utf-8")
    errors = validate_doc_text(text, inventory, mcp_count=mcp_module_count())
    if not submodule_is_shallow():
        errors.extend(commit_cell_errors(text, inventory))
    if errors:
        print("generated evidence dashboard failed validation:")
        for e in errors:
            print(" -", e)
        raise SystemExit(1)
    print(f"wrote {EVIDENCE_DOC.relative_to(ROOT)} ({len(inventory)} module rows)")


def main(argv):
    if len(argv) > 1 and argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    inventory = module_inventory()
    validate_manifest(inventory)
    check_docs_and_sync(inventory)
    if len(argv) >= 2 and argv[1] == "--write":
        write_evidence(inventory)
        return 0
    if len(argv) >= 2 and argv[1] == "--capture-target":
        if len(argv) < 3:
            raise SystemExit("--capture-target requires one or more Make targets")
        for target in argv[2:]:
            if target not in MARKERS:
                raise SystemExit(f"no marker defined for capture target: {target}")
            capture_target(target)
        return 0
    if len(argv) >= 2 and argv[1] == "--list":
        for row in ROWS:
            print(row[0], " ".join(row[2]))
        return 0
    if len(argv) != 1:
        raise SystemExit("usage: stdlib_evidence_smoke.py [--write|--capture-target T...|--list]")
    verify_evidence_doc(inventory)
    verify_backlog()
    verify_all_logs_clean()
    run_gap_tests()
    check_logs_for_targets(FRESH_TARGETS + LOG_TARGETS)
    run_fresh_targets(write=False, print_markers=True)
    print(f"stdlib evidence smoke ok: {len(inventory)} modules, "
          f"{len(FRESH_TARGETS)} fresh markers, {len(LOG_TARGETS)} logged markers, "
          f"docs byte-identical")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
