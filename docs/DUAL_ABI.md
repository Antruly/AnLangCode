# 双 ABI：C ABI 与 AnLang 原生二进制接口

- 状态：阶段 2 第一个垂直切片（native ABI v1 原型）
- 日期：2026-12-21
- 关联：[issue #109](https://github.com/Antruly/AnLangCode/issues/109)、[编译器设计](COMPILER.md)、[C 互操作与动态库](C_FFI.md)、[命名规范](../anlang/docs/NAMING.md)
- 测试：`make dual-abi-test`（`tests/dual_abi_smoke.py`）、`make consistency-test`

## 1. 状态矩阵

| 能力 | 状态 | 说明 |
|---|---|---|
| C ABI `(export c)` + `build --shared/--static` | 已完成（保持） | 现有 `.so` / `.anla` 与 C 头文件流程不变；`make c-abi-test` 覆盖 |
| 传统 `.anh` 接口一致性（`anlangc anh` / `anh --check`） | 已完成（字节不变） | 默认 `anh` 输出仍为无 `(abi ...)` 的旧格式，兼容既有哈希锁定测试 |
| 原生 `.anh` 接口生成（`anh --native`、`anlo` 附带） | 已完成（v1 原型） | 携带 ABI/布局版本、目标三元组、编译器版本、契约哈希、代码生成哈希与安全摘要 |
| `.anh` 独立导入验证（不读库源码） | 已完成 | `import "foo.anh"` 解析/校验元数据与契约哈希，生成类型与外部函数声明 |
| `.anlo` 对象生成（`anlangc anlo`） | 已完成 | 发射 ELF64 对象，公开函数按模块命名空间导出，私有函数 internal，内嵌 `.anlmeta` |
| 静态链接消费 `.anlo` / `.anla` | 已完成（原型） | `build` 查找同名 `.anlo` 或 `lib<stem>.anla`，校验 ABI/契约/导出集后进入最终链接 |
| `.anlmeta` 元数据读取（ELF/ar，prototype） | 已完成 | 有界解析 ELF64 与 `ar` 归档；拒绝截断/畸形/多 `.anlmeta` |
| 共享 runtime 运行时状态（静态） | 已完成（linkonce_odr 合并） | 原生模式把后端 helper 与全局状态合并为 `linkonce_odr`，跨对象传递 `string`/`bytes` 句柄与释放配对有效 |
| `.anla` 归档打包 CLI | 未实现 | 当前可用 `ar rcs libfoo.anla foo.anlo` 手工打包并消费；`anlanla`/`anlo --archive` 留待下一步 |
| 真正 `.anl.so` 原生动态库 + `libanlangrt.so` | 未实现（阶段 3） | 需要冻结 ABI、分离共享 runtime、元数据加载校验 |
| 跨模块泛型/模板原生导出 | 未实现（明确拒绝） | v1 拒绝公开泛型类型/函数；私有泛型也不进入接口 |
| 原生模块自身 import 其他模块 | 未实现（明确拒绝） | v1 原生模块必须自包含；消费方 `.anl` 可以同时导入 `.anl` 与 `.anh` |
| 解释器直接执行 `.anh` + `.anlo` | 不支持（明确诊断） | `run` 对原生导入给出明确错误；`build`/`native-run` 走 LLVM 后端 |
| Windows / macOS 目标 | 未实现 | 当前仅 `x86_64-pc-linux-gnu` ELF64 |
| 字节码/签名/供应链校验 | 未实现 | 仅同工具链哈希绑定；尚未提供签名或可复现构建清单 |

## 2. 命令与产物

```sh
# 生成带 ABI 元数据的原生头文件（默认旧格式仍由不带 --native 的命令生成）
anlangc anh --native lib.anl -o lib.anh

# 生成原生物件与伴随头文件（默认伴随头路径：输出 .anlo 同名 .anh）
anlangc anlo lib.anl -o libfoo.anlo --anh libfoo.anh
anlangc anlo --debug lib.anl -o libfoo.anlo   # 带 DWARF 调试信息

# 消费方只保留 lib.anh + libfoo.anlo（库源码可删除）
#   (import "libfoo.anh" (only add2 point_sum point choice))
anlangc check app.anl
anlangc build app.anl -o app
anlangc native-run app.anl

# 校验原生接口与源码是否一致（正文修改不影响接口）
anlangc anh --check lib.anh lib.anl
```

二进制查找顺序（相对于 `.anh` 所在目录）：`<stem>.anlo`、`lib<stem>.anla`、`lib<stem>.anlo`；若均不存在，再按 `ANLANG_LIB_PATH`（冒号分隔目录）搜索同名候选。未找到或元数据不匹配均以退出码 1 失败，不写出产物也不更新 `.anlcache`。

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

## 3. 限制与安全边界

- **v1 原生模块限制**：源模块必须自包含（拒绝 `(import ...)`）、无协程、无公开泛型；`main` 不导出；仅支持 `x86_64-pc-linux-gnu`。
- 消费方 `.anl` 仍可使用普通 `.anl` 源码导入（与 `.anh` 导入混用）；`.anh` 导入的类型需在 `(only ...)` 中显式列出（与非公开类型导入规则一致）。
- 接口完整性不重新证明二进制；预编译 `.anlo` 仍属于可信工具链/依赖边界（与 Rust rlib 模型相同）。同编译器版本 + 契约哈希校验是当前唯一强制门禁。
- 解释器无法执行原生导入（明确诊断），检查/校验与原生构建共用同一套类型/效果/所有权/安全分类检查；`(safety unsafe)`、effects 与签名均从 `.anh` 进入消费方检查。
- Debug 对象携带 DWARF 与源路径；release 对象不含调试段，且通过固定 `source_filename` 保证相同输入产生相同字节（不嵌入时间戳/绝对路径）。
- `.anlcache` 指纹已纳入 `.anh` 与二进制 `.anlo`/`.anla` 的内容哈希，实现变更（接口不变）也会触发消费方重新链接。

## 4. 测试覆盖（`tests/dual_abi_smoke.py`）

- 旧 `.anh` 哈希锁定不变；原生 `.anh` 确定性/元数据/可见性过滤、`anh --check`。
- `.anlo` 确定性、`.anlmeta` 段、C 别名 + 模块命名空间导出、私有函数不导出、debug DWARF。
- 解释器 / 原生整程序 / 拆分 `.anlo` 消费方输出一致（含结构体、枚举、`string`、`bytes` 句柄、unsafe 函数），ASan/LSAN 泄漏检查。
- cache 复用与实现变更后重链接；C ABI `--shared`/`--static` 无回归；手工 `.anla` 归档消费。
- 负例：`.anh`/`.anlo` 篡改与重算哈希洗白、ABI/布局/目标/编译器版本不匹配、缺失/损坏二进制、畸形 `.anh` 导入、effect/unsafe/类型/私有导入诊断、解释器拒绝、公开泛型/模块 import 拒绝。

## 5. 后续步骤

1. **`.anla` 打包 CLI**：`anlangc anla <lib.anl> -o libfoo.anla`，合并原生对象与 `libanlangrt.a`（或仅引用外部 runtime），复用 `.anlmeta` 校验。
2. **原生模块导入**：库模块可导入其他 `.anh` 模块，接口中保留外部依赖与链接清单；拒绝环与缺失特征。
3. **泛型策略**：库内预实例化导出或类型化模板跨模块单态化，补代码生成哈希语义与负例。
4. **`.anl.so` 阶段 3**：拆分 `libanlangrt.so`（隐藏内部符号、版本 soname）、`.anlmeta` 动态段、加载时 ABI/契约校验、跨 `.so` 句柄与卸载生命周期测试。
5. **平台**：Windows `dllexport`/导入库/元数据段、macOS Mach-O 符号与段名。
6. **供应链**：可复现构建清单、签名/哈希审计、TCB 文档强化。
