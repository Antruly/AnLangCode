# 双 ABI：C ABI 与 AnLang 原生二进制接口

- 状态：阶段 2 静态 ABI 切片 + 阶段 3 `.anl.so` 动态库垂直切片（native ABI v1；Linux ELF64 基线）
- 日期：2026-12-22
- 关联：[issue #109](https://github.com/Antruly/AnLangCode/issues/109)、[编译器设计](COMPILER.md)、[C 互操作与动态库](C_FFI.md)、[命名规范](../anlang/docs/NAMING.md)
- 测试：`make dual-abi-test`（`tests/dual_abi_smoke.py`）、`make dual-abi-dynamic-test`（`tests/dual_abi_dynamic_smoke.py`）、`make consistency-test`

## 1. 状态矩阵

| 能力 | 状态 | 说明 |
|---|---|---|
| C ABI `(export c)` + `build --shared/--static` | 已完成（保持） | 现有 `.so` / `.anla` 与 C 头文件流程不变；`make c-abi-test` 覆盖 |
| 传统 `.anh` 接口一致性（`anlangc anh` / `anh --check`） | 已完成（字节不变） | 默认 `anh` 输出仍为无 `(abi ...)` 的旧格式，兼容既有哈希锁定测试 |
| 原生 `.anh` 接口生成（`anh --native`、`anlo` 附带） | 已完成（v1 原型） | 携带 ABI/布局版本、目标三元组、编译器版本、契约哈希、代码生成哈希与安全摘要 |
| `.anh` 独立导入验证（不读库源码） | 已完成 | `import "foo.anh"` 解析/校验元数据与契约哈希，生成类型与外部函数声明 |
| `.anlo` 对象生成（`anlangc anlo`） | 已完成 | 发射 ELF64 对象，公开函数按模块命名空间导出，私有函数 internal，内嵌 `.anlmeta` |
| 静态链接消费 `.anlo` / `.anla` | 已完成（原型） | `build` 查找同名 `.anlo` 或 `lib<stem>.anla`，校验 ABI/契约/导出集后进入最终链接 |
| `.anlmeta` 元数据读取（ELF/ar/ET_DYN，prototype） | 已完成 | 有界解析 ELF64 可重定位对象与共享库、`ar` 归档；拒绝截断/畸形/多 `.anlmeta` 与 ELF 可执行文件 |
| 共享 runtime 运行时状态（静态） | 已完成（linkonce_odr 合并） | 原生模式把后端 helper 与全局状态合并为 `linkonce_odr`，跨对象传递 `string`/`bytes` 句柄与释放配对有效 |
| `.anl.so` 原生动态库（`build --anl-shared`） | 已完成（阶段 3 垂直切片） | Linux ELF64 PIC 动态库：导出模块命名空间符号与 `(export c)` 别名，内嵌 `.anlmeta`、SONAME 与伴随 `.anh`；`DT_NEEDED` 直接链接，编译期校验元数据，加载时 ABI 守卫符号校验 |
| 动态库跨 `.so` 运行时状态 | 已完成（符号抢占合并） | 多个 `.anl.so` 与可执行文件用同一批 `linkonce_odr` 原生 helper/全局状态，ELF 默认可见性使进程内合并为单份；最终可执行文件以 `--whole-archive` + `--export-dynamic` 导出 C runtime 符号供 `.anl.so` 解析 |
| 独立 `libanlangrt.so`（版本 soname/隐藏内部符号） | 未实现（后续） | 当前切片不单独产出共享 runtime；`.anl.so` 仅依赖 libc/system 库，其余 runtime C 符号由宿主可执行文件提供 |
| `.anl.so` 运行时 `dlopen` 类型化加载器/卸载生命周期 | 未实现（后续） | 当前按 C++/系统链接器惯例走 ELF `DT_NEEDED` 启动加载与 ABI 守卫符号；显式插件热替换/卸载与句柄生命周期留待后续 |
| `.anla` 归档打包 CLI | 未实现 | 当前可用 `ar rcs libfoo.anla foo.anlo` 手工打包并消费；`anlanla`/`anlo --archive` 留待下一步 |
| 跨模块泛型/模板原生导出 | 未实现（明确拒绝） | v1 拒绝公开泛型类型/函数；私有泛型也不进入接口 |
| 原生模块自身 import 其他模块 | 未实现（明确拒绝） | v1 原生模块必须自包含；消费方 `.anl` 可以同时导入 `.anl`、`.anh` 静态/动态库与 `.anl` 源码 |
| 解释器直接执行 `.anh` + `.anlo`/`.anl.so` | 不支持（明确诊断） | `run` 对原生导入给出明确错误；`build`/`native-run` 走 LLVM 后端 |
| Windows / macOS 目标 | 未实现（原生 ABI 基线仅 Linux） | 原生 `.anh`/`.anlo`/`.anl.so` 元数据与布局校验仅接受 `x86_64-pc-linux-gnu` ELF64，`--anl-shared` 拒绝非 Linux 目标；`--target windows` 的 `emit-llvm`/可执行文件/C ABI `--shared` 属于 Windows 目标切片（见 [WINDOWS.md](WINDOWS.md)），不改变原生 ABI 基线；`--target windows anlo` 虽可产出 COFF 对象，但其 `.anh`/`.anlmeta` 目标元数据仍固定为 Linux，因此不作为受支持的原生 ABI 目标；macOS Mach-O 未实现 |
| 字节码/签名/供应链校验 | 未实现 | 仅同工具链哈希绑定与 ABI 守卫符号；尚未提供签名或可复现构建清单 |

## 2. 命令与产物

```sh
# 生成带 ABI 元数据的原生头文件（默认旧格式仍由不带 --native 的命令生成）
anlangc anh --native lib.anl -o lib.anh

# 生成原生物件与伴随头文件（默认伴随头路径：输出 .anlo 同名 .anh）
anlangc anlo lib.anl -o libfoo.anlo --anh libfoo.anh
anlangc anlo --debug lib.anl -o libfoo.anlo   # 带 DWARF 调试信息

# 原生 ABI 动态库（Linux ELF）：默认伴随头由 libfoo.anl.so 派生为 foo.anh
anlangc build --anl-shared foo.anl -o libfoo.anl.so
anlangc build --anl-shared foo.anl -o libfoo.anl.so --anh foo.anh
anlangc build --anl-shared foo.anl -o libfoo.anl.so --debug   # 带 DWARF

# 消费方只保留 foo.anh + libfoo.anl.so（库源码与 .anl.so 可放在同目录）
#   (import "foo.anh" (only add2 point_sum point choice))
anlangc check app.anl
anlangc build app.anl -o app                 # DT_NEEDED libfoo.anl.so + RUNPATH $ORIGIN
anlangc native-run app.anl                   # 自动把动态库目录加入 LD_LIBRARY_PATH

# 消费方只保留 libx.anh + libx.anlo（库源码可删除）
anlangc check app.anl
anlangc build app.anl -o app
anlangc native-run app.anl

# 校验原生接口与源码是否一致（正文修改不影响接口）
anlangc anh --check lib.anh lib.anl
```

二进制查找顺序（相对于 `.anh` 所在目录）：`<stem>.anlo`、`lib<stem>.anla`、`lib<stem>.anlo`、`lib<stem>.anl.so`、`<stem>.anl.so`；若均不存在，再按 `ANLANG_LIB_PATH`（冒号分隔目录）搜索同名候选。静态候选优先于动态候选以保证已有构建可复现；`foo.anh` 既能匹配 `libfoo.anl.so` 也能匹配 `foo.anl.so`。未找到或元数据不匹配均以退出码 1 失败，不写出产物也不更新 `.anlcache`。

### 2.1 原生 `.anh` 格式

```text
(anh 1
  (module demo.abi)
  (abi (version 1) (layout-version 1) (target "x86_64-pc-linux-gnu")
       (compiler-version "0.1.0") (contract-hash "<sha256>")
       (codegen-hash "<sha256>"))
  (types
    (type struct point (repr c) (field x u32) (field y u32))
    (type enum choice (variant none) (variant some (field value u32))))
  (functions
    (fn point_sum (params (p point)) (ret u32) (effects))
    (fn risky (params (x u32)) (ret u32) (effects) (safety unsafe))
    (fn add2 (params (a i32) (b i32)) (ret i32) (effects) (export c)))
)
```

- 模块只包含公开、非泛型、非 `main` 的类型与函数；`(private)` 声明不进入接口。
- 类型规范化保留 `struct`/`enum`/`opaque`、`(repr c [packed])`、字段与变体；函数规范化保留 `regions`/`outlives`/`safety`/`export c`/`doc`。
- **契约哈希**：对去掉 `  (abi ...)\n` 整行后的规范接口正文（即旧格式 `.anh` 字节）计算 SHA-256。函数正文变化不改变契约哈希。
- **代码生成哈希**：v1 无公开泛型模板，固定为空输入 SHA-256；后续用于公开模板/可内联定义，单独正文变化不改变它。
- 导入侧校验：结构、类型/函数签名、`contract-hash` 自洽、ABI/布局版本、目标、编译器版本；任何不一致拒绝并给出 `[DUAL_ABI]` 诊断。

### 2.2 `.anlo` 与 `.anlmeta`

`.anlo` 是 `clang -c -x ir` 产生的 ELF64 可重定位对象（`-fPIC`，release `-O2`，debug `-O0 -g`），附带 `(export c)` 双导出：

- 公开函数按模块命名空间导出：`module.id` 中 `.` 替换为 `__`，再加 `__<name>`（如 `demo__abi__point_sum`）。
- `(export c)` 函数同时生成 C 符号别名（如 `add2` 同时存在于 `.anlo`）。
- 私有函数、`main` 与后端内部 helper 不进入公开导出集。
- 对象内 `.anlmeta` 段为键值文本：

```text
anlmeta 1
module=demo.abi
abi=1
layout=1
target=x86_64-pc-linux-gnu
compiler=0.1.0
contract=<契约哈希>
codegen=<代码生成哈希>
export=add2
export=point_sum
...
```

链接前有界读取 ELF `.anlmeta`（或 `ar` 归档中携带 `.anlmeta` 的对象成员），校验模块 ID、ABI/布局/目标/编译器版本、契约哈希、代码生成哈希与导出集合。伪造/篡改 `.anh` 或 `.anlo` 无法互相“洗白”。

### 2.3 共享 runtime 状态

静态原生模块链接进同一进程时，所有 native 模式编译的 LLVM 后端内部 helper（`anl_*` 定义与全局状态，如 `anl_str_head`、`anl_bytes_live_head`）发射为 `linkonce_odr`，由系统链接器合并为单份。因此：

- 库分配的 `string`/`bytes`/`vec` 句柄可传入消费方并正确读取/修改/释放；
- 消费方分配并由库释放的 `bytes` 句柄同样正确（共享 live 链表）；
- 主程序退出时的字符串清理覆盖库内分配。

仍依赖外部 C runtime 符号（zlib/mbedTLS/网络等）由最终构建的 `libanlangrt.a` 与系统库链一次。

### 2.4 原生 `.anl.so` 动态库（阶段 3 垂直切片）

`anlangc build --anl-shared <lib.anl> -o libfoo.anl.so [--anh foo.anh]` 生成 Linux ELF64（x86-64 PIC）原生动态库：

- 导出：公开函数按 `<module>__<name>` 导出，`(export c)` 函数同时导出 C 别名；私有函数、`main` 与内部 helper 不进入导出集（helper 以 `linkonce_odr` 弱符号存在，仅用于进程内 runtime 状态合并）。
- 元数据：`.anlmeta` 段随 `.so` 保留（`readelf -S` 可见），内容与 `.anlo` 相同（module/abi/layout/target/compiler/contract/codegen/export 列表）；`-Wl,-soname,<basename>` 写入 SONAME。
- 伴随 `.anh`：与 `anh --native` 字节一致；默认从输出名派生（`libfoo.anl.so` -> `foo.anh`，`foo.anl.so` -> `foo.anh`），可用 `--anh` 覆盖。库源码和 `.so` 删除后，消费方只需 `.anh` + `.anl.so`。
- 默认输出：未给 `-o` 时为当前目录 `lib<stem>.anl.so`；`--debug`/`-O0` 带 DWARF，release 不带调试段且同输入产物字节确定（两次构建 SHA-256 一致）。
- 链接与运行：消费方 `build` 找到 `.anl.so` 后，校验 `.anh` 与 `.anl.so` 的 ABI/布局/目标/编译器版本、契约哈希、代码生成哈希和导出集合（与静态 `.anlo` 相同门禁），随后把 `.so` 作为普通 ELF 共享库传给 clang，产生 `DT_NEEDED` 并附加 `RUNPATH=$ORIGIN`，可执行文件与 `.so` 同目录即可直接运行（其他目录用 `LD_LIBRARY_PATH`；`native-run` 会自动把导入动态库所在目录加入 `LD_LIBRARY_PATH`）。同一消费方可同时导入静态 `.anlo`/`.anla` 与动态 `.anl.so`。
- 加载时 ABI 守卫符号：库内定义全局数据符号 `anl_abi_v<abi>_l<layout>_<contract>_<codegen>`，消费方 IR 以 `llvm.compiler.used` 引用该符号；链接后是可执行文件的未定义符号，进程启动时由动态加载器解析。若运行时把同 soname 的 `.so` 替换为接口/契约不同的版本，加载器在 `main` 之前以 `undefined symbol: anl_abi_...` 拒绝；仅实现变化（接口/契约哈希不变）的替换继续运行并生效，无需重链消费方。
- 共享 runtime 状态：`.anl.so`、静态 `.anlo` 与最终可执行文件都在 native 模式把后端 helper 与全局状态（`anl_str_head`、`anl_bytes_live_head`、锁等）发射为默认可见的 `linkonce_odr` 符号，ELF 动态链接的符号解析使可执行文件或首个依赖库的定义抢占其余副本，从而同进程只有一个字符串 arena / bytes 活链表；跨 `.so` 传递 `string`/`bytes` 句柄并跨库释放有效。宿主可执行文件在有动态原生导入时以 `--whole-archive libanlangrt.a --no-whole-archive` 与 `--export-dynamic` 链接，使 `.anl.so` 内部未解析的 `anl_*` C runtime/provider 符号由进程内唯一副本提供。ASan/LSAN（`LD_PRELOAD`）覆盖动态库调用与跨库释放。
- 缓存：`--anl-shared` 与其他 build kind 分开进入 `.anlcache` 指纹（`kind=anl-shared`），并校验伴随 `.anh` 存在；`--force` 强制重建。
- 与 C ABI 共存：同一源码可同时产出 C ABI `.so`/`.anla` 与原生 `.anl.so`；`.anl.so` 中的 `(export c)` 别名可被 C/`dlopen`/`ctypes` 直接调用。
- 当前限制：原生 ABI 仅支持 `x86_64-pc-linux-gnu` ELF64（`--anl-shared` 拒绝 Windows 目标；`--target windows` 仅覆盖编译器/可执行文件/C ABI `--shared` 的 COFF 路径，`anh --native`/`anlo` 的目标元数据仍固定为 Linux，macOS 未实现）；v1 原生模块仍拒绝 import、协程与公开泛型；`.anl.so` 不静态嵌入 `libanlangrt.a`，也不提供独立 `libanlangrt.so`，依赖除 libc/libm/libpthread/libz 之外的 runtime provider 符号时需由宿主可执行文件或宿主进程提供；未提供显式 `dlopen` 类型化加载/卸载生命周期与签名验证。

## 3. 限制与安全边界

- **v1 原生模块限制**：源模块必须自包含（拒绝 `(import ...)`）、无协程、无公开泛型；`main` 不导出；原生 ABI 元数据/链接仅支持 `x86_64-pc-linux-gnu` ELF64；`--anl-shared` 仅支持 Linux ELF 目标（C ABI `--target windows --shared` 的 PE32+ DLL 路径独立，不属于本原生 ABI）。
- 消费方 `.anl` 仍可使用普通 `.anl` 源码导入（与 `.anh` 静态/动态导入混用）；`.anh` 导入的类型需在 `(only ...)` 中显式列出（与非公开类型导入规则一致）。
- **预编译二进制是信任边界**：接口/元数据校验只证明 `.anh` 与 `.anlo`/`.anla`/`.anl.so` 声明的 ABI、布局、版本、契约哈希与导出集合一致，不重新证明机器码的内存安全或安全性（与 Rust rlib / 已编译依赖含 `unsafe` 的 crate 相同）。恶意或被篡改的 `.anl.so` 仍可执行任意机器码；哈希绑定与加载时 ABI 守卫符号只防误配与版本替换，不是签名或沙箱。
- **ABI 守卫符号**：`anl_abi_v1_l1_<contract>_<codegen>` 在编译链接期与动态加载期阻止接口/契约不同的 `.so` 混入；同一契约下替换实现属于预期热更新，宿主必须像信任任何共享库更新一样信任该文件。查询/装载共享库路径（同目录 `$ORIGIN`、`LD_LIBRARY_PATH`、系统目录）与 C 动态库同样重要，不要从未受信任目录加载。
- 解释器无法执行原生导入（明确诊断），检查/校验与原生构建共用同一套类型/效果/所有权/安全分类检查；`(safety unsafe)`、effects、权限/能力与签名均从 `.anh` 进入消费方检查，动态库不降低这些检查。
- Debug 对象/动态库携带 DWARF 与源路径；release 对象/动态库不含调试段，且通过固定 `source_filename` 保证相同输入产生相同字节（不嵌入时间戳/绝对路径）。
- `.anlcache` 指纹已纳入 `.anh` 与二进制 `.anlo`/`.anla`/`.anl.so` 的内容哈希与 build kind，实现变更（接口不变）也会触发消费方重新链接。
- 动态库共享 runtime 状态依赖 ELF 默认可见性与 `linkonce_odr` 抢占，仅保证同一进程内的单份 arena/句柄表；当前不支持卸载生命周期（`dlclose`）后继续持有句柄，库不应在仍有分配或线程运行时被宿主卸载。

## 4. 测试覆盖

`tests/dual_abi_smoke.py`（`make dual-abi-test`）：

- 旧 `.anh` 哈希锁定不变；原生 `.anh` 确定性/元数据/可见性过滤、`anh --check`。
- `.anlo` 确定性、`.anlmeta` 段、C 别名 + 模块命名空间导出、私有函数不导出、debug DWARF。
- 解释器 / 原生整程序 / 拆分 `.anlo` 消费方输出一致（含结构体、枚举、`string`、`bytes` 句柄、unsafe 函数），ASan/LSAN 泄漏检查。
- cache 复用与实现变更后重链接；C ABI `--shared`/`--static` 无回归；手工 `.anla` 归档消费。
- 负例：`.anh`/`.anlo` 篡改与重算哈希洗白、ABI/布局/目标/编译器版本不匹配、缺失/损坏二进制、畸形 `.anh` 导入、effect/unsafe/类型/私有导入诊断、解释器拒绝、公开泛型/模块 import 拒绝。

`tests/dual_abi_dynamic_smoke.py`（`make dual-abi-dynamic-test`）：

- `.anl.so` 默认命名/伴随 `.anh` 与 `anh --native` 一致性、确定性、cache 复用与缺失头重建、debug DWARF/release 无调试段。
- `.anl.so` 的 `.anlmeta`、SONAME、模块命名空间 + C 别名导出、私有/`main` 不导出、ABI 守卫符号；`ctypes` 调用 C 别名。
- 无源码消费方（`foo.anh` + `libfoo.anl.so`）`check`/`build`/运行及解释器/原生库源码 parity；`DT_NEEDED`、`RUNPATH=$ORIGIN`、未定义符号与守卫符号引用；`native-run` 动态导入。
- 运行时替换：同接口实现替换立即生效；不同接口/契约替换被动态加载器以守卫符号拒绝；缺失 `.so` 由加载器报错。
- 元数据负例：修改 `.anl.so` 内嵌 compiler/abi/layout/contract、重算哈希 `.anh` 洗白、接口不同的 `.so`、截断/垃圾/ET_EXEC 冒充；effect/unsafe/类型/私有导入诊断；`--anl-shared` 与 `--shared`/`--static`/`--anh`/Windows 目标冲突、原生 import 与公开泛型拒绝。
- 静态-动态互操作：两个 `.anl.so` + 静态 `.anlo` 同进程调用，跨库传递/释放 `string`/`bytes` 句柄，ASan/LSAN 检查。

## 5. 后续步骤

1. **`.anla` 打包 CLI**：`anlangc anla <lib.anl> -o libfoo.anla`，合并原生对象与 `libanlangrt.a`（或仅引用外部 runtime），复用 `.anlmeta` 校验。
2. **原生模块导入**：库模块可导入其他 `.anh` 模块，接口中保留外部依赖与链接清单；拒绝环与缺失特征。
3. **泛型策略**：库内预实例化导出或类型化模板跨模块单态化，补代码生成哈希语义与负例。
4. **`.anl.so` 阶段 3 剩余项**：拆分 `libanlangrt.so`（隐藏内部符号、版本 soname、禁止库内静态嵌入 runtime）、显式 `dlopen` 类型化加载器与卸载生命周期（`lib.open`/`lib.symbol` 校验 `.anlmeta`）、插件热替换与并发/性能对比；本切片已完成 `.anl.so` 构建、伴随 `.anh`、`DT_NEEDED` 消费、编译期元数据校验与加载时 ABI 守卫符号。
5. **平台**：原生 AnLang ABI 的 Windows `dllexport`/导入库/元数据段与 macOS Mach-O（当前仅 `x86_64-pc-linux-gnu` ELF64 为受支持基线）；C ABI `--target windows --shared` 的 PE32+ `.dll` 产物名与 dry-run 已在 `make win-native-test` 覆盖，但 Windows 宿主真实链接/DLL 消费仍标记 unverified，Windows 原生 ABI 与 macOS 尚未实现。
6. **供应链**：可复现构建清单、签名/哈希审计、TCB 文档强化。
