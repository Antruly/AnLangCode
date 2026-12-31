# 双 ABI：C ABI 与 AnLang 原生二进制接口

- 状态：阶段 2 静态 ABI 切片 + 阶段 3 `.anl.so` 动态库与独立共享运行时/显式加载器垂直切片 + 原生模块 `.anh` 依赖/传递链接切片（native ABI v1；Linux ELF64 基线）
- 日期：2026-12-22
- 关联：[issue #109](https://github.com/Antruly/AnLangCode/issues/109)、[编译器设计](COMPILER.md)、[C 互操作与动态库](C_FFI.md)、[命名规范](../anlang/docs/NAMING.md)
- 测试：`make dual-abi-test`（`tests/dual_abi_smoke.py`）、`make dual-abi-dynamic-test`（`tests/dual_abi_dynamic_smoke.py`）、`make native-module-test`（`tests/native_module_runtime_smoke.py`）、`make native-module-import-test`（`tests/native_module_import_smoke.py`）、`make native-module-abi-dep-test`（`tests/native_module_abi_dep_smoke.py`）、`make anla-cli-test`（`tests/anla_cli_smoke.py`）、`make consistency-test`

## 1. 状态矩阵

| 能力 | 状态 | 说明 |
|---|---|---|
| C ABI `(export c)` + `build --shared/--static` | 已完成（保持） | 现有 `.so` / `.anla` 与 C 头文件流程不变；`make c-abi-test` 覆盖 |
| 传统 `.anh` 接口一致性（`anlangc anh` / `anh --check`） | 已完成（无 const 模块字节不变） | 默认 `anh` 输出仍为无 `(abi ...)` 的旧格式，兼容既有哈希锁定测试；公开顶层常量以可选 `(consts ...)` 段导出 |
| 原生 `.anh` 接口生成（`anh --native`、`anlo` 附带） | 已完成（v1 原型） | 携带 ABI/布局版本、目标三元组、编译器版本、契约哈希、代码生成哈希与安全摘要 |
| `.anh` 独立导入验证（不读库源码） | 已完成 | `import "foo.anh"` 解析/校验元数据与契约哈希，生成类型、外部函数与导出常量声明 |
| `.anlo` 对象生成（`anlangc anlo`） | 已完成 | 发射 ELF64 对象，公开函数按模块命名空间导出，私有函数 internal，内嵌 `.anlmeta` |
| 静态链接消费 `.anlo` / `.anla` | 已完成（原型） | `build` 查找同名 `.anlo` 或 `lib<stem>.anla`，校验 ABI/契约/导出集后进入最终链接 |
| `.anlmeta` 元数据读取（ELF/ar/ET_DYN，prototype） | 已完成 | 有界解析 ELF64 可重定位对象与共享库、`ar` 归档；拒绝截断/畸形/多 `.anlmeta` 与 ELF 可执行文件 |
| 共享 runtime 运行时状态（静态） | 已完成（linkonce_odr 合并） | 原生模式把后端 helper 与全局状态合并为 `linkonce_odr`，跨对象传递 `string`/`bytes` 句柄与释放配对有效 |
| `.anl.so` 原生动态库（`build --anl-shared`） | 已完成（阶段 3 垂直切片） | Linux ELF64 PIC 动态库：导出模块命名空间符号与 `(export c)` 别名，内嵌 `.anlmeta`、SONAME 与伴随 `.anh`；以 `DT_NEEDED libanlangrt.so.1` + `RUNPATH=$ORIGIN` 依赖独立共享运行时，编译期校验元数据，加载时 ABI 守卫符号校验 |
| 动态库跨 `.so` 运行时状态 | 已完成（符号抢占合并 + 共享运行时依赖） | 多个 `.anl.so` 与可执行文件用同一批 `linkonce_odr` 原生 helper/全局状态，ELF 默认可见性使进程内合并为单份；runtime provider 符号（`anl_*`）由 `DT_NEEDED libanlangrt.so.1` 提供，不再依赖宿主可执行文件导出；宿主仍以 `--whole-archive` + `--export-dynamic` 参与跨库状态合并 |
| 独立 `libanlangrt.so`（版本 soname/隐藏内部符号） | 已完成 | `make runtime-shared`（`make` 默认同时构建）生成可复现的 `build/libanlangrt.so.1`（SONAME `libanlangrt.so.1`）与 `libanlangrt.so` 符号链接；匿名版本脚本只导出公开 `anl_*` runtime 入口，隐藏 `mt_*`/mbedtls/内部 helper；`readelf -d`/`nm -D` 由 `make native-module-test` 断言 |
| `.anl.so` 运行时 `dlopen` 类型化加载器/卸载生命周期 | 已完成 | `lib.open` 打开 `.anl.so` 路径时读取并校验内嵌 `.anlmeta`（ABI/layout/target/compiler/contract/codegen 与导出集）并解析 ABI 守卫符号；`lib.symbol` 的显式类型形式解析导出符号（标量 ABI 签名），`lib.close` 卸载；不透明句柄拒绝伪造/过期/重复关闭，卸载后调用由验证器与运行时守卫 `anl_module_require_active` 双重拒绝；解释器与原生后端一致 |
| `.anla` 归档打包 CLI（`anlangc anla`） | 已完成 | `anla create/list/extract`：把 `.anlo`/`.anh`/`anla.manifest` 按固定顺序与固定时间戳（mtime 0、uid/gid 0、mode 100644）确定性打包为标准 ar 归档并写入尺寸与 SHA-256 校验和；`list`/`extract` 严格校验格式版本、ABI/契约元数据、校验和与成员路径，支持 `--json` 与稳定退出码；`build` 消费带清单的 `.anla` 时校验清单，保留无清单旧式手工 ar 兼容；`make anla-cli-test` 覆盖正反例、两次打包 SHA-256 一致与 ASan/LSan |
| 跨模块泛型/模板原生导出 | 未实现（明确拒绝） | v1 拒绝公开泛型类型/函数；私有泛型也不进入接口 |
| 原生模块自身 import 其他模块 | 已完成（v1 `.anl` 源码导入 + 原生 `.anh` 依赖） | v1 原生模块可 `(import ...)` 纯 AnLang stdlib 模块（如 `std/string.anl`、`std/io.anl`）与普通 `.anl` 源码模块（含传递导入）；导入声明在展开期按模块命名空间改写并全部编译进当前模块，产物自包含且不导出导入符号，`.anh` 接口仅保留根模块公开声明（无 import 模块字节不变）。原生模块还可 `(import "dep.anh" ...)` 消费带二进制（`.anlo`/`.anla`/`.anl.so`）的原生接口，详见 §2.7 与 `make native-module-abi-dep-test`；仍拒绝协程与公开泛型（`make native-module-import-test` 覆盖 `.anl` 源码/stdlib 导入）。消费方 `.anl` 可同时导入 `.anl`、`.anh` 静态/动态库与 `.anl` 源码 |
| 原生模块 `.anh` 库依赖（库依赖库/传递链接） | 已完成（静态/动态传递链接） | 生成 `dep.anh` 的模块 B 在其 `.anh` 记录可选 `(deps ...)`（模块 ID + 依赖 contract/codegen 哈希），B 二进制 `.anlmeta` 记录对应 `dep=` 行；`anh --native`/`anh --check`/`anlo`/`build --anl-shared` 校验依赖 `.anh` 与二进制元数据一致后生成，`anh --check`/消费方构建按 contract/codegen 传递解析依赖二进制（不需要依赖源码或依赖 `.anh`）。静态链消费方把 B 与依赖对象/归档一并链接；动态链 B `.anl.so` 以 `DT_NEEDED` + `RUNPATH $ORIGIN` 依赖动态库并引用其 ABI 守卫符号，静态依赖由最终可执行文件解析。缺失/不匹配/篡改/环依赖均拒绝，`make native-module-abi-dep-test`（`tests/native_module_abi_dep_smoke.py`，标记 `NATIVE_MODULE_ABI_DEP_OK`）覆盖 |
| 解释器直接执行 `.anh` + `.anlo`/`.anl.so` | 不支持（明确诊断） | `run` 对原生导入给出明确错误；`build`/`native-run` 走 LLVM 后端 |
| Windows / macOS 目标 | 未实现（原生 ABI 基线仅 Linux） | 原生 `.anh`/`.anlo`/`.anl.so` 元数据与布局校验仅接受 `x86_64-pc-linux-gnu` ELF64，`--anl-shared` 拒绝非 Linux 目标；`--target windows` 的 `emit-llvm`/可执行文件/C ABI `--shared` 属于 Windows 目标切片（见 [WINDOWS.md](WINDOWS.md)），不改变原生 ABI 基线；`--target windows anlo` 虽可产出 COFF 对象，但其 `.anh`/`.anlmeta` 目标元数据仍固定为 Linux，因此不作为受支持的原生 ABI 目标；macOS Mach-O 未实现 |
| 可复现构建清单 / 签名 / 供应链校验 | 部分完成（清单已落地） | 仅同工具链哈希绑定与 ABI 守卫符号；确定性构建清单已由 `build --repro-manifest FILE` / `verify-repro-manifest` 与 `make repro-manifest-test`（`docs/REPRODUCIBLE_BUILDS.md`）提供（编译器/clang 身份、源文件展开哈希与文件列表、目标 triple/datalayout、debug/release 模式声明、产物 SHA-256/字节数，跨输出目录/TMPDIR 一致，篡改产物/清单/源文件拒绝）；尚未提供签名或密钥信任链 |

## 2. 命令与产物

```sh
# 生成带 ABI 元数据的原生头文件（默认旧格式仍由不带 --native 的命令生成）
anlangc anh --native lib.anl -o lib.anh

# 生成原生物件与伴随头文件（默认伴随头路径：输出 .anlo 同名 .anh）
anlangc anlo lib.anl -o libfoo.anlo --anh libfoo.anh
anlangc anlo --debug lib.anl -o libfoo.anlo   # 带 DWARF 调试信息

# 独立共享运行时（SONAME libanlangrt.so.1，可复现、仅导出公开 anl_*）
make runtime-shared        # 或 make：产出 build/libanlangrt.so.1 + libanlangrt.so

# 原生 ABI 动态库（Linux ELF）：默认伴随头由 libfoo.anl.so 派生为 foo.anh
anlangc build --anl-shared foo.anl -o libfoo.anl.so
anlangc build --anl-shared foo.anl -o libfoo.anl.so --anh foo.anh
anlangc build --anl-shared foo.anl -o libfoo.anl.so --debug   # 带 DWARF
# .anl.so 以 DT_NEEDED libanlangrt.so.1 依赖共享运行时（使用 $ORIGIN 或 LD_LIBRARY_PATH 查找）

# 显式类型化 dlopen 生命周期（同时支持解释器 run 与原生 build/native-run）
#   (let h (unsafe (lib.open "libfoo.anl.so")))
#   (let f (unsafe (lib.symbol h "demo.foo.add2"
#                    (fn (params i32 i32) (ret i32) (effects)))))
#   (let r (unsafe (call.fnptr f (const i32 20) (const i32 22))))
#   (unsafe (lib.close h))

# 消费方只保留 foo.anh + libfoo.anl.so（库源码与 .anl.so 可放在同目录）
#   (import "foo.anh" (only add2 point_sum point choice))
anlangc check app.anl
anlangc build app.anl -o app                 # DT_NEEDED libfoo.anl.so + RUNPATH $ORIGIN
anlangc native-run app.anl                   # 自动把动态库目录加入 LD_LIBRARY_PATH

# 消费方只保留 libx.anh + libx.anlo（库源码可删除）
anlangc check app.anl
anlangc build app.anl -o app
anlangc native-run app.anl

# 原生模块依赖原生接口：libb.anl 导入 liba.anh（liba 二进制存在）
# B 的 .anh 记录 (deps (dep demo.a ...))，B 二进制内嵌 dep= 元数据
anlangc anlo liba.anl -o liba.anlo --anh liba.anh
anlangc anlo libb.anl -o libb.anlo --anh libb.anh
# 消费方只导入 libb.anh；liba 二进制（.anlo/.anla/.anl.so）由 B 元数据传递解析
anlangc build app.anl -o app

# 确定性 .anla 归档打包、校验列表与安全解包
anlangc anla create libfoo.anlo --anh libfoo.anh -o libfoo.anla
anlangc anla create libfoo.anlo --anh libfoo.anh --json   # 默认输出 libfoo.anla（当前目录）
anlangc anla list libfoo.anla [--json]
anlangc anla extract libfoo.anla -o out [--json]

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

- 模块只包含公开、非泛型、非 `main` 的类型与函数；`(private)` 声明与原生模块导入的 `.anl` 模块声明均不进入接口（导入声明只参与当前模块编译，见 §2.7）。
- 类型规范化保留 `struct`/`enum`/`opaque`、`(repr c [packed])`、字段与变体；函数规范化保留 `regions`/`outlives`/`safety`/`export c`/`doc`。
- **公开常量段**：模块存在公开顶层常量时，在 `(abi ...)` 与 `(types ...)` 之间输出确定性的可选 `(consts ...)` 段，每项为求值后的 `(const NAME TYPE VALUE)`（类型限整数标量/`f32`/`f64`/`bool`/`string`，值按规范字面量格式化并以名称字典序排序）；`(private)` 常量不导出，无公开常量时不输出该段且既有 `.anh` 字节不变。导入侧解析并校验该段，将常量类型与求值带入消费方展开与检查，不支持的常量形态报稳定 `E_UNSUPPORTED`，重复名报 `E_DUPLICATE_NAME`；仅含常量/类型而无函数导出的 `.anh` 导入不要求伴随二进制库。传统无 `(abi ...)` `.anh` 接口同样支持该可选段并可在 `import` 中读取常量（含 traits/impls/templates 的接口导入仍明确拒绝）。
- **依赖段（可选）**：原生模块导入其他原生 `.anh`（且依赖存在函数导出）时，在 `(abi ...)` 之后、`(consts ...)` 之前输出确定性的 `(deps ...)` 段，每项为 `(dep MODULE (contract "<sha256>") (codegen "<sha256>"))`（按模块 ID 字典序排序、唯一、不可自依赖）；无原生依赖的模块不输出该段且 `.anh` 字节不变。导入侧严格校验依赖项结构、哈希、排序/唯一/自依赖与模块记录，`anh --check`/构建期与 `.anlmeta` 依赖集交叉校验；依赖项包含在契约哈希正文中，因此依赖接口 contract/codegen 变化会改变当前模块 `.anh` 与契约哈希。
- **契约哈希**：对去掉 `  (abi ...)\n` 整行后的规范接口正文（即旧格式 `.anh` 字节）计算 SHA-256；正文包含可选 `(deps ...)` 与 `(consts ...)` 段，因此依赖/常量变化会改变契约哈希。函数正文变化不改变契约哈希。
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
dep=demo.a:<依赖契约哈希>:<依赖代码生成哈希>
export=add2
export=point_sum
...
```

链接前有界读取 ELF `.anlmeta`（或 `ar` 归档中携带 `.anlmeta` 的对象成员），校验模块 ID、ABI/布局/目标/编译器版本、契约哈希、代码生成哈希、导出集合与可选 `dep=` 依赖集合（模块 ID/契约/代码生成哈希）。伪造/篡改 `.anh` 或 `.anlo` 无法互相“洗白”；依赖元数据被篡改、缺失或与接口不一致均以 `native library mismatch`/`dependency ... mismatch` 拒绝。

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
- 链接与运行：`.anl.so` 以 `-L<runtime-dir> -Wl,--no-as-needed -l:libanlangrt.so.1` 链接，产生 `DT_NEEDED libanlangrt.so.1` 并附加 `RUNPATH=$ORIGIN`；运行时把 `libanlangrt.so.1` 放在 `.so` 同目录、`LD_LIBRARY_PATH` 或系统库目录即可解析全部 `anl_*` runtime provider 符号，不再依赖宿主可执行文件提供这些符号。消费方 `build` 找到 `.anl.so` 后，校验 `.anh` 与 `.anl.so` 的 ABI/布局/目标/编译器版本、契约哈希、代码生成哈希和导出集合（与静态 `.anlo` 相同门禁），随后把 `.so` 作为普通 ELF 共享库传给 clang，产生 `DT_NEEDED` 并附加 `RUNPATH=$ORIGIN`，可执行文件与 `.so` 同目录即可直接运行（其他目录用 `LD_LIBRARY_PATH`；`native-run` 会自动把导入动态库与共享运行时所在目录加入 `LD_LIBRARY_PATH`）。同一消费方可同时导入静态 `.anlo`/`.anla` 与动态 `.anl.so`。
- 加载时 ABI 守卫符号：库内定义全局数据符号 `anl_abi_v<abi>_l<layout>_<contract>_<codegen>`，消费方 IR 以 `llvm.compiler.used` 引用该符号；链接后是可执行文件的未定义符号，进程启动时由动态加载器解析。显式 `lib.open` 加载器同样从内嵌 `.anlmeta` 计算该符号名并 `dlsym` 校验，缺失即拒绝。若运行时把同 soname 的 `.so` 替换为接口/契约不同的版本，启动加载路径在 `main` 之前以 `undefined symbol: anl_abi_...` 拒绝，显式加载路径以 `ABI guard symbol mismatch` 拒绝；仅实现变化（接口/契约哈希不变）的替换继续运行并生效，无需重链消费方。
- 共享 runtime 状态：`.anl.so`、静态 `.anlo` 与最终可执行文件都在 native 模式把后端 helper 与全局状态（`anl_str_head`、`anl_bytes_live_head`、锁等）发射为默认可见的 `linkonce_odr` 符号，ELF 动态链接的符号解析使可执行文件或首个依赖库的定义抢占其余副本，从而同进程只有一个字符串 arena / bytes 活链表；跨 `.so` 传递 `string`/`bytes` 句柄并跨库释放有效。runtime provider 符号（`anl_crypto_*`、`anl_zlib_*` 等）由 `libanlangrt.so.1` 提供；宿主可执行文件在有动态原生导入时仍以 `--whole-archive libanlangrt.a --no-whole-archive` 与 `--export-dynamic` 链接以参与跨库状态合并。ASan/LSAN（`LD_PRELOAD`）覆盖动态库调用、跨库释放与显式加载/卸载路径。
- 缓存：`--anl-shared` 与其他 build kind 分开进入 `.anlcache` 指纹（`kind=anl-shared`），并校验伴随 `.anh` 存在；`--force` 强制重建。
- 与 C ABI 共存：同一源码可同时产出 C ABI `.so`/`.anla` 与原生 `.anl.so`；`.anl.so` 中的 `(export c)` 别名可被 C/`dlopen`/`ctypes` 直接调用。
- 库依赖库：`--anl-shared` 构建 B 导入 A 原生接口时，若依赖二进制为 `.anl.so`，B 以 `DT_NEEDED liba.anl.so` + `RUNPATH $ORIGIN` 链接并在 IR 中引用 A 的 ABI 守卫符号（运行时替换不匹配接口的 A 被加载器拒绝）；若依赖为静态 `.anlo`/`.anla`，B 不把静态依赖嵌入 `.anl.so`（避免 `.anlmeta` 段冲突），而是保留未定义依赖符号与守卫引用，由消费方最终可执行文件链接 A 对象并提供符号（需 `--export-dynamic`，构建消费者时自动启用）。`anlo` 输出同理保留未定义依赖符号/守卫引用，由最终消费者传递链接；依赖元数据记录在 B `.anh`/`.anlmeta`，依赖源码与 A `.anh` 均不需要。
- 当前限制：原生 ABI 仅支持 `x86_64-pc-linux-gnu` ELF64（`--anl-shared` 拒绝 Windows 目标；`--target windows` 仅覆盖编译器/可执行文件/C ABI `--shared` 的 COFF 路径，`anh --native`/`anlo` 的目标元数据仍固定为 Linux，macOS 未实现）；v1 原生模块支持导入纯 `.anl` 源码/stdlib 模块（编译期内联并自包含，导入符号不导出）以及带二进制依赖的原生 `.anh` 接口（见 §2.7），仍拒绝协程与公开泛型；`.anl.so` 不静态嵌入 `libanlangrt.a`，而是 `DT_NEEDED` 独立的 `libanlangrt.so.1`（未随 `.so` 同目录/`LD_LIBRARY_PATH` 部署时由加载器报告缺失）；显式加载器的类型化符号仅支持标量整数/布尔/浮点参数与返回（`unit` 仅返回），未提供签名验证与跨进程隔离。

### 2.7 原生模块 import（`.anl` 源码导入与 `.anh` 原生依赖）

`anh --native`、`anlo` 与 `build --anl-shared` 生成的 v1 原生模块支持 `(import "..." (only ...))` 导入纯 AnLang stdlib 模块（如 `std/string.anl`、`std/io.anl`）与普通 `.anl` 源码模块（相对/绝对路径，沿用现有 `ANLANG_INCLUDE_PATH`、祖先 `lib/std` 与 `anlang.toml` 解析规则）：

- 导入声明在展开期按模块命名空间改写（`<module>__<name>`）并全部编译进当前模块，生成的原生对象/动态库自包含，不产生指向导入模块的未定义符号（仅保留 `libanlangrt.so.1` 的 runtime provider 依赖）；导入模块的 `(export c)` 别名不会进入导入方动态导出表。
- 导入模块的公开函数/类型/常量不会进入当前模块的 `.anh` 接口；接口仍只规范化根模块自身公开、非泛型、非 `main` 的类型与函数以及可选公开常量段。无 `import` 模块的 `.anh` 输出保持逐字节不变。导入函数在 `.anl.so`/`.anlo` 中为 internal 链接，`readelf -d`/`nm -D` 仅见根模块导出与 ABI 守卫符号。
- 导入图递归扫描并拒绝原生 ABI v1 不支持的构造（协程、公开泛型、公开 trait/impl、trait 对象签名）；稳定诊断沿用 `native module <path>: ... not supported in native ABI v1` 文案，未知/不可读导入沿用前端 `ANL-IMPORT` 诊断。
- **原生 `.anh` 依赖（ABI-02）**：原生模块（`anh --native`/`anh --check`/`anlo`/`build --anl-shared`）可 `(import "dep.anh" (only ...))` 导入带 `(abi ...)` 的原生接口。扫描期解析并校验 `dep.anh` 结构/契约哈希/ABI/布局/目标/编译器版本，按现有查找顺序（`<stem>.anlo`、`lib<stem>.anla`、`lib<stem>.anlo`、`lib<stem>.anl.so`、`<stem>.anl.so`，再 `ANLANG_LIB_PATH`）定位依赖二进制，读取其 `.anlmeta` 并要求与 `.anh` 的模块 ID、ABI、契约/代码生成哈希、导出集与 `dep=` 依赖集一致；`.anh` 无函数导出时仍不要求二进制。依赖模块的 contract/codegen 写入当前模块 `.anh` 可选 `(deps ...)` 段与 `.anlmeta` `dep=` 行（二者必须一致），并纳入当前模块契约哈希；无依赖模块 `.anh` 字节不变。旧式无 `(abi ...)` `.anh` 导入在原生模块构建中仍以 `native interface ...` 诊断拒绝。
- **传递链接与查找**：`anh --native`/`anh --check` 递归校验直接依赖的 `.anlmeta` 依赖链（重复模块 ID 判环，缺失/ABI 不匹配/contract 或 codegen 不匹配/篡改均失败且不写产物）；`anl_library_emit` 为 `anl-shared` 把直接动态依赖 `.anl.so` 作为链接输入（产生 `DT_NEEDED` + `RUNPATH $ORIGIN` 并引用依赖 ABI 守卫符号），静态依赖（`.anlo`/`.anla`）保留未定义符号与守卫引用由最终可执行文件链接解析。消费方 `build`/`native-run` 只导入 B 的 `.anh` 即可：构建收集器先校验 B `.anh` 与 B 二进制，再从其 `.anh`/二进制元数据读取 `dep=`，在 B `.anh`/二进制目录与 `ANLANG_LIB_PATH` 按命名候选和目录内 `.anlmeta` 模块/contract/codegen 匹配（`lib<stem>.anla`/`.anlo`/`.anl.so` 均支持）递归解析并去重 B 的依赖二进制，最终链接 B 与全部依赖（动态库 `--export-dynamic` 导出依赖符号，`.anla` 归档按现有路径暂存链接）；不需要依赖源码，也不需要依赖 `.anh`。依赖实现字节变化会使构建缓存指纹（`native.object` 哈希）失效并触发消费者重链；依赖接口契约变化改变 B `.anh` 契约哈希，旧 B `.anh` 与新 B 二进制在构建期以 `native library mismatch`/`contract hash mismatch` 拒绝。
- 效果/unsafe/所有权/类型检查在展开后的完整模块上进行，跨导入调用同样受声明 effects 与 `unsafe` 上下文约束，违规报 `E_EFFECT_MISMATCH`/`E_UNSAFE_CONTEXT` 等；`.anh` 依赖函数签名/effects/safety/类型按 `.anh` 进入检查，不读取依赖源码或实现。
- `anh --check`、消费方 `.anh` 导入验证与构建期契约校验继续按根接口计算 `contract-hash`（含可选 `deps` 段）；仅修改函数体、`.anl` 导入实现或依赖实现（契约不变）不改变接口与契约哈希，根接口签名或依赖契约变更导致 `.anh`/哈希变化，旧 `.anh` 与不匹配 `.anl.so` 在消费方构建期以 `native library mismatch`/`contract hash mismatch` 拒绝。
- `make native-module-import-test`（`tests/native_module_import_smoke.py`，成功标记 `NATIVE_MODULE_IMPORT_OK`）覆盖正例 typed loader 解释器/原生对拍、stdlib 与 `.anl` 源码导入、无 import `.anh` 字节锁定、ELF 导出/未定义符号隐藏、未知模块、跨导入 effect/unsafe 违例、契约哈希不匹配、协程/公开泛型/缺失原生 `.anh` 依赖拒绝、缺失 `libanlangrt.so.1` 与 ASan/LSan。
- `make native-module-abi-dep-test`（`tests/native_module_abi_dep_smoke.py`，成功标记 `NATIVE_MODULE_ABI_DEP_OK`）覆盖静态 `.anlo` 与 `.anla` 依赖链及动态 `.anl.so` 依赖链（`DT_NEEDED`/`RUNPATH $ORIGIN`/守卫引用）、仅保留 B `.anh`+B 二进制+依赖二进制（依赖 `.anh`/源码删除）、`anh --native`/`anh --check`/依赖段与 `.anlmeta` `dep=` 记录、跨目录确定性、依赖实现变更缓存失效/依赖契约变化、缺失/不匹配/tamper/ABI/环依赖拒绝、旧 `.anh` 与新二进制 mismatch 与 ASan/LSan。

### 2.6 显式类型化加载器（`lib.open` / `lib.symbol` / `lib.close`）

除 Link-time `DT_NEEDED` 消费外，AnLang 程序可显式 `dlopen` 原生 `.anl.so` 并控制卸载生命周期。该能力由解释器与 LLVM/clang 原生后端共同实现（输出一致），运行时校验集中在 `runtime/anl_module_runtime.c`（静态链接进 `anlangc` 并导出在 `libanlangrt.so.1`）：

```text
(let h (unsafe (lib.open "libfoo.anl.so")))
(let f (unsafe (lib.symbol h "demo.foo.add2"
  (fn (params i32 i32) (ret i32) (effects)))))
(let r (unsafe (call.fnptr f (const i32 20) (const i32 22))))
(unsafe (lib.close h))
```

- `lib.open` 的字符串以 `.anl.so` 结尾时走原生模块路径（其他名称保持既有 C FFI/`.anldep` `dlopen` 语义，不受影响）：读取 ELF64 内嵌 `.anlmeta`，严格校验 `anlmeta 1`、模块 ID、ABI=1、layout=1、target=`x86_64-pc-linux-gnu`、compiler 版本、contract/codegen 哈希与导出集，随后 `dlopen(RTLD_NOW|RTLD_LOCAL)` 并 `dlsym` 校验 `anl_abi_v<abi>_l<layout>_<contract>_<codegen>` 守卫符号；失败时解释器给出 `E_FFI_ABI` 诊断，原生路径打印 `anlang native module error: ...` 并以非零退出。
- `lib.symbol` 的显式类型形式 `(lib.symbol handle "SYMBOL" (fn (params TYPE...) (ret TYPE) (effects ...)))` 解析导出符号：接受导出名（如 `add2`）、`module.export`（如 `demo.foo.add2`）或已修饰的 `demo__foo__add2`，要求符号在 `.anlmeta` 导出集中；类型支持 `i8/i16/i32/i64/u8/u16/u32/u64/f32/f64/bool` 标量参数与返回以及 `unit` 返回，参数名不在签名中出现；`call.fnptr` 按显式类型检查参数并声明 effects。
- 句柄为不透明、单调递增的 `int64` 句柄（非裸指针）：`lib.close` 卸载并失效该句柄；重复关闭、伪造/过期句柄、缺失/未导出符号均被拒绝；`lib.symbol` 解析出的函数值绑定所属句柄，调用前运行时调用 `anl_module_require_active` / `anl_module_is_active` 检查存活，卸载后的调用被拒绝（同时验证器在静态阶段以 `E_LIBRARY_CLOSE_LIVE` 拒绝关闭后仍被使用的函数指针）。
- 同一进程可同时持有多个句柄（同一 `.so` 也可多次打开），关闭其中一个不影响其他句柄；关闭后重新 `lib.open` 获得新句柄。`lib.open` 声明 `io`+`alloc` effects 且必须位于 `unsafe` 上下文。
- 伴随 C API（`runtime/anl_module_runtime.h`，`libanlangrt.so.1` 导出）：`anl_module_open` / `anl_module_symbol` / `anl_module_close` / `anl_module_is_active` / `anl_module_require_active` 以及 `*_checked` 变体（失败打印诊断并退出）与元数据查询；测试 `tests/native_module_runtime_smoke.py` 通过 `ctypes` 覆盖伪造句柄、过期句柄与重复关闭。
- 构建与链接：`make runtime-shared` 生成可复现的 `build/libanlangrt.so.1`（SONAME `libanlangrt.so.1`，匿名版本脚本仅导出 `anl_*`，内部 `mt_*`/mbedtls 符号全部隐藏）；`anlangc build --anl-shared` 生成 `.anl.so` 时强制链接该共享运行时，`readelf -d` 可见 `NEEDED libanlangrt.so.1` 与 `RUNPATH $ORIGIN`，`nm -D` 可见 runtime provider 符号保持未定义而非静态嵌入。

### 2.5 确定性 `.anla` 归档（`anlangc anla`）

`anlangc anla create <in.anlo> --anh <in.anh> [-o out.anla] [--json]` 把原生对象、伴随接口与校验清单打包为**标准 ar 归档**（可被 clang/ld 直接链接），成员顺序与头部字段完全固定，相同输入重复打包（以及 release/ASan 构建）逐字节相同、SHA-256 一致：

1. `module.anlo`：输入 ELF64 原生物件（内嵌 `.anlmeta`）
2. `module.anh`：输入原生接口头文件
3. `anla.manifest`：确定性文本清单，记录格式/版本、模块/ABI/布局/目标/编译器/契约哈希/代码生成哈希，以及前两个成员的 `size` 与 `sha256`

ar 头部固定为 `mtime=0`、`uid=0`、`gid=0`、`mode=100644`，奇数长度成员填充单个 `\n`；未指定 `-o` 时默认在当前目录输出 `lib<stem>.anla`。`create` 打包前校验 `.anlmeta` 与 `.anh` 的兼容性、模块 ID、契约/代码生成哈希与导出集合，拒绝不匹配输入且不写出半截归档。

`anlangc anla list <archive.anla> [--json]` 与 `anlangc anla extract <archive.anla> [-o dir] [--json]` 在读取或写出任何成员前完成严格验证：

- 拒绝非 `!<arch>\n`、截断的成员头/成员体/填充、非法尺寸、额外/重复/乱序成员；
- 要求固定三成员顺序且必须存在 `anla.manifest`（缺清单、缺 `.anh`/`.anlo` 明确报错）；
- 拒绝绝对路径、包含 `/`/`\`、`..` 或控制字符的成员名（路径穿越），解包只在目标目录写入固定安全名文件，并拒绝覆盖符号链接/非普通文件；
- 校验清单版本（`anla-manifest 1`）、归档格式版本（`format=1`）、模块字段、每个入口尺寸与 SHA-256（篡改/截断即失败）、以及 `.anh`/`.anlo` 内嵌元数据与清单字段/导出集合的一致性（含 ABI/布局/目标/编译器版本检查）。`extract` 先解析验证整个归档再创建目录，失败时不写入成员。解包产物为 `module.anlo`、`module.anh`、`anla.manifest`。

`build`/`check`/`native-run` 消费 `.anh` + `libfoo.anla` 时沿用既有查找与元数据校验顺序；若 `.anla` 含 `anla.manifest`，读取 `.anlmeta` 前先按上述规则校验清单与校验和，篡改归档会以 `invalid .anla archive: ...` 拒绝。无清单的旧式手工 `ar rcs libfoo.anla foo.anlo` 归档保持兼容（既有 `dual-abi-test` 不回归）。

JSON 输出（`--json`，单行对象，字段顺序固定）：

```json
{"command":"create|list|extract","archive":"libfoo.anla","output":"dir","format":1,"module":"demo.foo","abi":1,"layout":1,"target":"x86_64-pc-linux-gnu","compiler":"0.1.0","contract":"<sha256>","codegen":"<sha256>","archive_sha256":"<sha256>","entries":[{"name":"module.anlo","size":123,"sha256":"<sha256>"}, ...]}
```

`output` 仅 `extract` 输出；`entries` 按固定成员顺序包含前三个归档成员（含清单自身的 SHA-256）。文本输出为固定顺序的 `key=value` 行（`archive=`、`format=`、`module=`、`abi=`、`layout=`、`target=`、`compiler=`、`contract=`、`codegen=`、`archive-sha256=`、`entry <name> size=... sha256=...`）。

稳定退出码：

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 2 | 用法/参数错误（缺子命令、缺必需选项、未知选项、未知子命令） |
| 3 | 归档或元数据无效（非 ar/截断/畸形、校验和不符、版本或 ABI 不匹配、路径穿越、缺清单、`.anh` 与 `.anlo` 不匹配） |
| 4 | I/O 错误（输入不存在/不可读、输出不可写、无法创建解包目录） |
| 1 | 内部错误或内存不足 |

诊断统一写入标准错误（`anlangc: anla <subcommand> failed: ...`），成功输出写入标准输出。

## 3. 限制与安全边界

- **v1 原生模块限制**：源模块可导入纯 `.anl` stdlib/源码模块（编译期内联自包含）与带二进制的原生 `.anh` 接口（`deps`/`dep=` 元数据绑定并传递解析，仍需依赖二进制存在；旧式无 ABI `.anh` 导入拒绝）、无协程、无公开泛型；`main` 不导出；原生 ABI 元数据/链接仅支持 `x86_64-pc-linux-gnu` ELF64；`--anl-shared` 仅支持 Linux ELF 目标（C ABI `--target windows --shared` 的 PE32+ DLL 路径独立，不属于本原生 ABI）。
- **原生模块依赖边界**：`.anh`/`.anlmeta` 只记录直接依赖模块 ID/契约/代码生成哈希，不记录依赖二进制路径或归档摘要哈希；传递依赖由消费者从依赖二进制的 `.anlmeta` 递归解析并在 `.anh`/二进制目录或 `ANLANG_LIB_PATH` 查找匹配模块/契约的 `.anlo`/`.anla`/`.anl.so`（多匹配按文件名排序确定）。静态依赖不嵌入 B 的 `.anlo`/`.anl.so`：`B.anl.so` 的静态依赖符号与守卫由最终可执行文件（链接依赖对象/归档并 `--export-dynamic`）解析，`anlo` 同理，因此交付 `B.anl.so` 供 `lib.open` 独立 `dlopen` 时必须同时提供动态依赖 `.so` 或把静态依赖链接进宿主可执行文件；动态依赖 `.so` 通过 `DT_NEEDED` + `$ORIGIN` 由加载器解析。依赖二进制被篡改（元数据 contract/codegen/ABI 改变）或缺失在构建/扫描期拒绝，但机器码本身的信任边界不变。
- 消费方 `.anl` 仍可使用普通 `.anl` 源码导入（与 `.anh` 静态/动态导入混用）；`.anh` 导入的类型需在 `(only ...)` 中显式列出（与非公开类型导入规则一致）。
- **预编译二进制是信任边界**：接口/元数据校验只证明 `.anh` 与 `.anlo`/`.anla`/`.anl.so` 声明的 ABI、布局、版本、契约哈希与导出集合一致，不重新证明机器码的内存安全或安全性（与 Rust rlib / 已编译依赖含 `unsafe` 的 crate 相同）。恶意或被篡改的 `.anl.so` 仍可执行任意机器码；哈希绑定与加载时 ABI 守卫符号只防误配与版本替换，不是签名或沙箱。
- **ABI 守卫符号**：`anl_abi_v1_l1_<contract>_<codegen>` 在编译链接期与动态加载期阻止接口/契约不同的 `.so` 混入；同一契约下替换实现属于预期热更新，宿主必须像信任任何共享库更新一样信任该文件。查询/装载共享库路径（同目录 `$ORIGIN`、`LD_LIBRARY_PATH`、系统目录）与 C 动态库同样重要，不要从未受信任目录加载。
- 解释器无法执行原生导入（明确诊断），检查/校验与原生构建共用同一套类型/效果/所有权/安全分类检查；`(safety unsafe)`、effects、权限/能力与签名均从 `.anh` 进入消费方检查，动态库不降低这些检查。
- Debug 对象/动态库携带 DWARF 与源路径；release 对象/动态库不含调试段，且通过固定 `source_filename` 保证相同输入产生相同字节（不嵌入时间戳/绝对路径）。
- `.anlcache` 指纹已纳入 `.anh` 与二进制 `.anlo`/`.anla`/`.anl.so` 的内容哈希与 build kind，实现变更（接口不变）也会触发消费方重新链接。
- 动态库共享 runtime 状态依赖 ELF 默认可见性与 `linkonce_odr` 抢占，仅保证同一进程内的单份 arena/句柄表。显式加载器支持 `lib.close` 卸载并拒绝卸载后的 stale 句柄/函数调用，但库内已分配的句柄/后台线程仍由模块自身契约管理；仍不应在库内仍有分配或线程运行时卸载。`libanlangrt.so.1` 作为独立共享运行时仍需随部署提供（`$ORIGIN`/`LD_LIBRARY_PATH`/系统目录），且预编译二进制信任边界不变。

## 4. 测试覆盖

`tests/dual_abi_smoke.py`（`make dual-abi-test`）：

- 旧 `.anh` 哈希锁定不变（无公开常量模块逐字节不变）；原生 `.anh` 确定性/元数据/可见性过滤、`anh --check`；顶层常量可选 `(consts ...)` 段导出/排序/private 过滤、名/类型/值 mismatch 与 `.anh` 常量导入（`make anh-const-test`）。
- `.anlo` 确定性、`.anlmeta` 段、C 别名 + 模块命名空间导出、私有函数不导出、debug DWARF。
- 解释器 / 原生整程序 / 拆分 `.anlo` 消费方输出一致（含结构体、枚举、`string`、`bytes` 句柄、unsafe 函数），ASan/LSAN 泄漏检查。
- cache 复用与实现变更后重链接；C ABI `--shared`/`--static` 无回归；手工 `.anla` 归档消费。
- 负例：`.anh`/`.anlo` 篡改与重算哈希洗白、ABI/布局/目标/编译器版本不匹配、缺失/损坏二进制、畸形 `.anh` 导入、effect/unsafe/类型/私有导入诊断、解释器拒绝、公开泛型/原生 `.anh` 接口 import 拒绝（`.anl` 源码 import 编译期内联且不进入根接口）。

`tests/anla_cli_smoke.py`（`make anla-cli-test`）：

- 正例：`anla create/list/extract` 文本与 `--json` 输出、默认输出名、固定成员顺序与固定 ar 头（mtime/uid/gid/mode）、清单尺寸/SHA-256、两次打包与 release/ASan 打包 SHA-256 一致、解包文件逐字节一致。
- 归档消费：仅保留 `foo.anh` + `libfoo.anla` 的消费方 `check`/`build`/运行输出正确，ASan/LSan 检查通过；篡改归档被消费方拒绝。
- 负例：成员篡改（清单校验和不符）、成员体/成员头截断、清单/格式版本不匹配、清单 ABI 不匹配、路径穿越（`../evil`）与绝对路径成员名（且不写出任何文件）、缺清单/缺成员/乱序/额外成员/空文件/垃圾内容、创建时 `.anh` 与 `.anlo` 不匹配及缺失输入（退出码 4）、用法错误（退出码 2）。
- ASan/LSan：使用 `build-san/anlangc`（`-fsanitize=address,undefined`）运行 create/list/extract 及篡改/截断/不匹配负例，断言退出码与诊断且无 sanitizer 报告/泄漏。

`tests/dual_abi_dynamic_smoke.py`（`make dual-abi-dynamic-test`）：

- `.anl.so` 默认命名/伴随 `.anh` 与 `anh --native` 一致性、确定性、cache 复用与缺失头重建、debug DWARF/release 无调试段。
- `.anl.so` 的 `.anlmeta`、SONAME、模块命名空间 + C 别名导出、私有/`main` 不导出、ABI 守卫符号；`ctypes` 调用 C 别名。
- 无源码消费方（`foo.anh` + `libfoo.anl.so`）`check`/`build`/运行及解释器/原生库源码 parity；`DT_NEEDED`、`RUNPATH=$ORIGIN`、未定义符号与守卫符号引用；`native-run` 动态导入。
- 运行时替换：同接口实现替换立即生效；不同接口/契约替换被动态加载器以守卫符号拒绝；缺失 `.so` 由加载器报错。
- 元数据负例：修改 `.anl.so` 内嵌 compiler/abi/layout/contract、重算哈希 `.anh` 洗白、接口不同的 `.so`、截断/垃圾/ET_EXEC 冒充；effect/unsafe/类型/私有导入诊断；`--anl-shared` 与 `--shared`/`--static`/`--anh`/Windows 目标冲突、原生 `.anh` 接口 import 与公开泛型拒绝。
- 静态-动态互操作：两个 `.anl.so` + 静态 `.anlo` 同进程调用，跨库传递/释放 `string`/`bytes` 句柄，ASan/LSAN 检查。

`tests/native_module_runtime_smoke.py`（`make native-module-test`）：

- `libanlangrt.so.1`：`readelf -d` 断言 SONAME `libanlangrt.so.1`，`nm -D --defined-only` 断言导出集合全部为公开 `anl_*`、不含 mbedtls/`mt_*`/`dprintf`/内部 helper；删除 `build/rtobj` 后重建并断言两次 SHA-256 逐字节一致；`.anl.so` 断言 `SONAME`、`NEEDED libanlangrt.so.1`、`RUNPATH=$ORIGIN`、ABI 守卫符号与私有符号不导出，provider 依赖 `.anl.so` 的 `nm -D --undefined-only` 保留 `anl_crypto_ct_equal` 而未静态嵌入。
- 正例：解释器与原生/clang 双后端加载并调用导出（含跨句柄复用、关闭句柄后另一句柄继续工作、重新打开新句柄、provider 符号由 `libanlangrt.so.1` 解析），输出逐行一致并检查 `emit-llvm` 包含 `anl_module_open/symbol/close/require_active` 检查；原生运行带 ASan/LSan（`LD_PRELOAD`）与 sanitized 编译器（`build-san/anlangc`）解释器运行无报告。
- 负例：缺失/未导出符号；篡改内嵌 `.anlmeta` 的 abi/layout/compiler/target/contract（含守卫符号不匹配）、截断/垃圾/非 ELF/无 `.anlmeta` 的 `.so`、缺失文件；解释器与原生后端一致拒绝；`ctypes` 覆盖伪造句柄、过期句柄、重复关闭、导出列表与元数据篡改；静态验证器以 `E_LIBRARY_CLOSE_LIVE` 拒绝关闭后函数指针调用，运行时 `anl_module_require_active` 对卸载后句柄报错退出。

`tests/native_module_import_smoke.py`（`make native-module-import-test`，标记 `NATIVE_MODULE_IMPORT_OK`）：

- 正例：原生模块导入 `std/string.anl`、`std/io.anl` 与普通 `.anl` 源码模块（含传递导入），`anh --native`/`anlo`/`build --anl-shared` 自包含编译；`.anh` 只包含根模块公开声明且无 import 模块接口逐字节锁定；`.anl.so` 经 `.anh` + typed loader（`lib.open`/`lib.symbol`/`lib.close`）解释器/原生逐行对拍，`.anh` 消费方可执行构建与运行，release 产物可复现，body/导入实现变更保持接口字节不变。
- ELF 断言：`readelf -d` 校验 SONAME/`DT_NEEDED libanlangrt.so.1`/`RUNPATH $ORIGIN`；`nm -D` 校验仅根模块导出与单个 ABI 守卫符号，导入模块函数/`(export c)` 别名/私有与 `main` 均不出现在定义或未定义符号表。
- 负例：未知模块 `ANL-IMPORT`（`anh --native`/`anlo`/`build --anl-shared` 且不写产物）、跨导入 effect/unsafe 违例（`E_EFFECT_MISMATCH`/`E_UNSAFE_CONTEXT`）、`anh --check` 签名/契约哈希不匹配、篡改 `.anh` contract-hash、旧 `.anh` 与不匹配 `.anl.so` 消费方构建拒绝、根/导入模块协程与公开泛型、原生 `.anh` 接口导入、缺失 `libanlangrt.so.1`（解释器与原生加载失败）。
- ASan/LSan：`LD_PRELOAD` 下 typed loader 原生运行、sanitized 编译器 `anh --native`/`check`/`run` 均无 sanitizer 报告。

`tests/closures_fuzz_smoke.py`（`make closures-fuzz-test`，标记 `CLOSURES_FUZZ_OK`）的 `.anh` 接口语料同时覆盖传统与原生 `.anh`：4 个无闭包合法基线（传统函数-only/含结构体/含公开常量与原生含结构体）验证 `.anl` 消费方导入、确定性 IR/lower 与 `anh --check`，88 个拒绝用例覆盖公开接口闭包类型、畸形 `(closures ...)`/结构/版本/截断/类型/函数/常量与原生 ABI 元数据坏值（含 `contract-hash`/`abi`/`layout`/`target`/`compiler-version`/`codegen-hash`、未知/缺失字段、错误放置与重复 `(abi ...)`），以及 120 个固定种子变异；导入拒绝断言退出码 1、稳定诊断码与消息且不写 IR/二进制/缓存产物。该语料还锁定传统 `.anh --check` 含类型接口的比较修复（不再把 `struct`/`enum`/`opaque` 种类原子当作类型名）。

`tests/native_module_abi_dep_smoke.py`（`make native-module-abi-dep-test`，标记 `NATIVE_MODULE_ABI_DEP_OK`）：

- 正例：`liba.anl` 导出 `add2`，`libb.anl` 通过 `liba.anh` 导入并导出 `mul_add`，`liba`/`libb` 生成 `.anlo` 或 `.anl.so`；B `.anh` 含 `(deps (dep demo.liba (contract ...) (codegen ...)))`、B `.anlmeta` 含 `dep=demo.liba:<contract>:<codegen>`，`anh --native`/`anh --check`/`check`/`anlo`/`build --anl-shared` 通过且 B `.anh` 字节确定；静态消费方只保留 `libb.anh` + `libb.anlo` + `liba.anlo`（删除源码与 `liba.anh`）构建运行输出与参考值一致，`liba.anla` 归档依赖链同样可解析；动态链 `libb.anl.so` `readelf -d` 含 `NEEDED liba.anl.so`/`RUNPATH $ORIGIN`，`nm -D` 含 B 导出/守卫定义与 A 守卫/符号未定义引用，消费方只保留 `libb.anh` + `.so` + 运行时并运行通过；静态依赖实现变更（契约不变）使消费者缓存失效并重链、输出更新。
- 负例：缺失依赖二进制在 `anh --native`/`anlo`/`build --anl-shared` 及消费方传递解析失败且不写产物；篡改 A `.anlo` 元数据 contract、ABI target；篡改 B `.anlo` `dep=` 模块、B `.anh` 依赖记录 / 旧 B `.anh` 与新 B 二进制 mismatch；环依赖（A 再导入 B `.anh` 的元数据回调本模块）拒绝。
- 确定性：B `.anl.so` 与 B `.anh` 在不同输出目录构建逐字节/SHA-256 一致；ASan/LSan 在静态消费方可执行文件与 sanitized 编译器 `anh --native`/`check`/`anlo` 依赖路径上无报告。

## 5. 后续步骤

1. **`.anla` 打包 CLI**：已完成 `anlangc anla create/list/extract`（见 2.5；确定性 ar、清单校验和、JSON/退出码、负例与 ASan/LSan）；后续可扩展多模块依赖清单、签名与归档内 runtime 聚合策略。
2. **原生模块导入**：已完成 `.anl` 源码/stdlib 导入（编译期内联自包含、根接口过滤、导入符号隐藏，见 §2.7 与 `make native-module-import-test`）以及原生 `.anh` 接口依赖/传递链接（`.anh (deps ...)` + `.anlmeta dep=`、静态 `.anlo`/`.anla` 与动态 `.anl.so` 链、缺失/不匹配/篡改/环拒绝、消费方无需依赖源码或 `.anh`，见 §2.7 与 `make native-module-abi-dep-test`）；后续可扩展显式链接清单/版本约束、静态依赖嵌入 `.anl.so` 与依赖签名/校验和清单。
3. **泛型策略**：库内预实例化导出或类型化模板跨模块单态化，补代码生成哈希语义与负例。
4. **`.anl.so` 阶段 3 后续**：独立 `libanlangrt.so`（隐藏内部符号、SONAME `libanlangrt.so.1`、可复现、禁止库内静态嵌入 runtime）与显式 `dlopen` 类型化加载器/卸载生命周期（`lib.open`/`lib.symbol`/`lib.close` 校验 `.anlmeta` 与 ABI 守卫符号、stale/伪造句柄拒绝）已完成；`.anl.so` 构建、伴随 `.anh`、`DT_NEEDED` 消费、编译期元数据校验与加载时 ABI 守卫符号亦已完成。后续可扩展插件热替换与并发/性能对比、更多类型签名与签名验证。
5. **平台**：原生 AnLang ABI 的 Windows `dllexport`/导入库/元数据段与 macOS Mach-O（当前仅 `x86_64-pc-linux-gnu` ELF64 为受支持基线）；C ABI `--target windows --shared` 的 PE32+ `.dll` 产物名与 dry-run 已在 `make win-native-test` 覆盖，但 Windows 宿主真实链接/DLL 消费仍标记 unverified，Windows 原生 ABI 与 macOS 尚未实现。
6. **供应链**：可复现构建清单、签名/哈希审计、TCB 文档强化。
