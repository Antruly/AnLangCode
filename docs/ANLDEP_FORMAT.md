# `.anldep` 项目描述符格式 v1

- 状态：规范草案 1
- 日期：2026-12-19
- 关联：[C 互操作与动态库](C_FFI.md)、[`.anlbind` 绑定文件格式](ANLBIND_FORMAT.md)

`.anldep` 是项目级描述符。v1 只规定项目身份、目标平台和 FFI 运行时库允许策略；其余字段随后续规范扩展。文件是 UTF-8 文本，顶层为单个 S 表达式：

```text
(anldep 1
  (package <qname>)
  (target <string>)
  (ffi (allow-library <string>)...)?)
```

- `package` 必需，是项目的点分限定名。
- `target` 必需，必须与加载的目标 ABI 描述和 `.anlbind` 绑定目标一致。
- `ffi` 可选。出现时启用运行时库白名单，只允许 `(allow-library "NAME")` 中列出的库由 `lib.open` 加载；出现空 `ffi` 段表示禁止加载任何运行时库。没有 `ffi` 段时不启用白名单限制，由测试或宿主环境决定。

库名必须与 `lib.open` 的字符串逐字节匹配。白名单只约束运行时显式加载，不替代操作系统加载器和库签名校验。示例：

```text
(anldep 1
  (package example.app)
  (target "x86_64-unknown-linux-gnu")
  (ffi
    (allow-library "libm.so.6")))
```

未知字段和格式错误被拒绝。当前命令 `anlangc ffi-check <abi> <binding.anlbind> <core.anlir> [manifest.anldep]` 会在解析绑定前应用描述符；目标不一致或 `lib.open` 使用未允许库名时报告 `E_FFI_ABI`。
