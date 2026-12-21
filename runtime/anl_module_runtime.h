#ifndef ANLANG_MODULE_RUNTIME_H
#define ANLANG_MODULE_RUNTIME_H

#include <stdint.h>

/*
 * Explicit native AnLang module loader (native ABI v1, Linux ELF64).
 *
 * anl_module_open reads the embedded .anlmeta section from a .anl.so file,
 * validates the ABI/layout/target/compiler metadata and the load-time ABI
 * guard symbol, then dlopen()s the library and returns a non-zero handle.
 * Handles are generation-tagged opaque integers: closed or forged handles are
 * rejected, and symbols resolved through a handle carry its lifetime for
 * post-unload call rejection.
 *
 * The *_checked helpers are used by generated native code: on error they write
 * a diagnostic to stderr and exit(1).
 */

#define ANL_MODULE_ABI_VERSION 1
#define ANL_MODULE_LAYOUT_VERSION 1
#define ANL_MODULE_TARGET "x86_64-pc-linux-gnu"

int64_t anl_module_open(const char *path, char *err, int64_t errcap);
void *anl_module_symbol(int64_t handle, const char *symbol, char *err,
                        int64_t errcap);
int64_t anl_module_close(int64_t handle, char *err, int64_t errcap);
int64_t anl_module_is_active(int64_t handle);
void anl_module_require_active(int64_t handle);

int64_t anl_module_open_checked(const char *path);
void *anl_module_symbol_checked(int64_t handle, const char *symbol);
void anl_module_close_checked(int64_t handle);

int64_t anl_module_export_count(int64_t handle);
int64_t anl_module_export_name(int64_t handle, int64_t index, char *out,
                               int64_t outcap);
int64_t anl_module_id(int64_t handle, char *out, int64_t outcap);

#endif
