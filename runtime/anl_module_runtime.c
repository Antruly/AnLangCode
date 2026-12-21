#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include "anl_module_runtime.h"
#include "anlangc/version.h"

#ifdef _WIN32
#include "anl_win32.h"
#include "anlangc/win_compat.h"
#else
#include <dlfcn.h>
#endif
#include <errno.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define ANL_MODULE_MAX_HANDLES 64u
#define ANL_MODULE_MAX_FILE_BYTES ((size_t)64u * 1024u * 1024u)
#define ANL_MODULE_MAX_EXPORTS 1024u
#define ANL_MODULE_NAME_MAX 512u

typedef struct anl_module_entry {
  bool active;
  int64_t handle;
  void *dl;
  char *module;
  char *contract;
  char *codegen;
  char **exports;
  size_t export_count;
} anl_module_entry;

static pthread_mutex_t g_module_lock = PTHREAD_MUTEX_INITIALIZER;
static anl_module_entry g_modules[ANL_MODULE_MAX_HANDLES];
static int64_t g_next_handle = 1;

static void mod_err(char *err, int64_t cap, const char *fmt, ...) {
  if (err == NULL || cap <= 0) return;
  va_list ap;
  va_start(ap, fmt);
  (void)vsnprintf(err, (size_t)cap, fmt, ap);
  va_end(ap);
}

static void mod_checked_fail(const char *err) {
  fprintf(stderr, "anlang native module error: %s\n",
          err != NULL && err[0] != '\0' ? err : "unknown error");
  fflush(stderr);
  exit(1);
}

static uint16_t read_u16_le(const unsigned char *p) {
  return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t read_u32_le(const unsigned char *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
         ((uint32_t)p[3] << 24);
}

static uint64_t read_u64_le(const unsigned char *p) {
  uint64_t v = 0;
  for (unsigned i = 0; i < 8u; ++i) v |= ((uint64_t)p[i]) << (8u * i);
  return v;
}

static char *dup_n(const char *s, size_t n) {
  char *out = (char *)malloc(n + 1u);
  if (out == NULL) return NULL;
  if (n > 0u) memcpy(out, s, n);
  out[n] = '\0';
  return out;
}

static bool is_hex64(const char *s, size_t n) {
  if (s == NULL || n != 64u) return false;
  for (size_t i = 0; i < n; ++i) {
    char c = s[i];
    bool ok = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
              (c >= 'A' && c <= 'F');
    if (!ok) return false;
  }
  return true;
}

static char hex_lower(char c) {
  if (c >= 'A' && c <= 'F') return (char)(c - 'A' + 'a');
  return c;
}

static bool read_file_bounded(const char *path, unsigned char **data,
                              size_t *len, char *err, int64_t errcap) {
  if (path == NULL || path[0] == '\0') {
    mod_err(err, errcap, "empty native module path");
    return false;
  }
  struct stat st;
  if (stat(path, &st) != 0) {
    mod_err(err, errcap, "cannot read native module '%s': %s", path,
            strerror(errno));
    return false;
  }
  if (!S_ISREG(st.st_mode)) {
    mod_err(err, errcap, "native module '%s' is not a regular file", path);
    return false;
  }
  if (st.st_size <= 0) {
    mod_err(err, errcap, "native module '%s' is empty", path);
    return false;
  }
  if ((uint64_t)st.st_size > (uint64_t)ANL_MODULE_MAX_FILE_BYTES) {
    mod_err(err, errcap, "native module '%s' is too large", path);
    return false;
  }
  size_t size = (size_t)st.st_size;
  FILE *f = fopen(path, "rb");
  if (f == NULL) {
    mod_err(err, errcap, "cannot read native module '%s': %s", path,
            strerror(errno));
    return false;
  }
  unsigned char *buf = (unsigned char *)malloc(size);
  if (buf == NULL) {
    fclose(f);
    mod_err(err, errcap, "out of memory");
    return false;
  }
  size_t got = fread(buf, 1, size, f);
  bool failed = ferror(f) != 0 || got != size;
  if (fclose(f) != 0) failed = true;
  if (failed) {
    free(buf);
    mod_err(err, errcap, "cannot read native module '%s'", path);
    return false;
  }
  *data = buf;
  *len = size;
  return true;
}

static bool elf_find_anlmeta(const unsigned char *data, size_t len,
                             const unsigned char **sec, size_t *sec_len,
                             char *err, int64_t errcap) {
  if (len < 64u || memcmp(data, "\x7f" "ELF", 4u) != 0) {
    mod_err(err, errcap, "invalid native module: not an ELF file");
    return false;
  }
  if (data[4] != 2u || data[5] != 1u) {
    mod_err(err, errcap,
            "invalid native module: expected ELF64 little-endian");
    return false;
  }
  uint16_t e_type = read_u16_le(data + 16u);
  uint16_t e_machine = read_u16_le(data + 18u);
  if (e_type != 3u) {
    mod_err(err, errcap,
            "invalid native module: expected ET_DYN shared library");
    return false;
  }
  if (e_machine != 62u) {
    mod_err(err, errcap,
            "invalid native module: expected x86_64 ELF machine");
    return false;
  }
  uint64_t shoff = read_u64_le(data + 40u);
  uint16_t shentsize = read_u16_le(data + 58u);
  uint16_t shnum = read_u16_le(data + 60u);
  uint16_t shstrndx = read_u16_le(data + 62u);
  if (shentsize < 64u || shnum == 0u || shstrndx >= shnum) {
    mod_err(err, errcap,
            "invalid native module: malformed ELF section header table");
    return false;
  }
  uint64_t table_bytes = (uint64_t)shentsize * (uint64_t)shnum;
  if (shoff > (uint64_t)len || table_bytes > (uint64_t)len - shoff) {
    mod_err(err, errcap,
            "invalid native module: ELF section headers out of bounds");
    return false;
  }
  const unsigned char *shstr = data + shoff + (size_t)shstrndx * shentsize;
  uint64_t str_off = read_u64_le(shstr + 24u);
  uint64_t str_size = read_u64_le(shstr + 32u);
  if (str_size == 0u || str_off > (uint64_t)len ||
      str_size > (uint64_t)len - str_off) {
    mod_err(err, errcap,
            "invalid native module: ELF section name table out of bounds");
    return false;
  }
  const unsigned char *found = NULL;
  size_t found_len = 0;
  for (uint16_t i = 0; i < shnum; ++i) {
    const unsigned char *sh = data + shoff + (size_t)i * shentsize;
    uint32_t name_off = read_u32_le(sh);
    if ((uint64_t)name_off >= str_size) continue;
    const char *name = (const char *)(data + str_off + name_off);
    size_t max = (size_t)(str_size - name_off);
    size_t nlen = strnlen(name, max);
    if (nlen != 8u || memcmp(name, ".anlmeta", 8u) != 0) continue;
    if (found != NULL) {
      mod_err(err, errcap, "invalid native module: multiple .anlmeta sections");
      return false;
    }
    uint64_t off = read_u64_le(sh + 24u);
    uint64_t size = read_u64_le(sh + 32u);
    if (size == 0u || off > (uint64_t)len || size > (uint64_t)len - off) {
      mod_err(err, errcap,
              "invalid native module: .anlmeta section out of bounds");
      return false;
    }
    found = data + off;
    found_len = (size_t)size;
  }
  if (found == NULL) {
    mod_err(err, errcap,
            "invalid native module: missing embedded .anlmeta metadata");
    return false;
  }
  *sec = found;
  *sec_len = found_len;
  return true;
}

typedef struct parsed_meta {
  char *module;
  char *contract;
  char *codegen;
  int abi;
  int layout;
  char *target;
  char *compiler;
  char **exports;
  size_t export_count;
} parsed_meta;

static void parsed_meta_free(parsed_meta *m) {
  free(m->module);
  free(m->contract);
  free(m->codegen);
  free(m->target);
  free(m->compiler);
  for (size_t i = 0; i < m->export_count; ++i) free(m->exports[i]);
  free(m->exports);
  memset(m, 0, sizeof(*m));
}

static bool parse_meta_int(const char *s, size_t n, int *out) {
  if (s == NULL || n == 0u || n > 9u) return false;
  int value = 0;
  for (size_t i = 0; i < n; ++i) {
    if (s[i] < '0' || s[i] > '9') return false;
    value = value * 10 + (s[i] - '0');
  }
  *out = value;
  return true;
}

static bool parse_export_list(char ***items, size_t *count, char *out) {
  if (*count >= ANL_MODULE_MAX_EXPORTS) return false;
  char **next = (char **)realloc(*items, (*count + 1u) * sizeof(char *));
  if (next == NULL) return false;
  *items = next;
  (*items)[*count] = out;
  *count += 1u;
  return true;
}

static bool parse_meta_text(const unsigned char *sec, size_t len,
                            parsed_meta *out, char *err, int64_t errcap) {
  memset(out, 0, sizeof(*out));
  while (len > 0u && sec[len - 1u] == '\0') len -= 1u;
  if (memchr(sec, '\0', len) != NULL) {
    mod_err(err, errcap, "invalid .anlmeta: embedded NUL byte");
    return false;
  }
  char *text = dup_n((const char *)sec, len);
  if (text == NULL) {
    mod_err(err, errcap, "out of memory");
    return false;
  }
  bool have_format = false, have_module = false, have_abi = false;
  bool have_layout = false, have_target = false, have_compiler = false;
  bool have_contract = false, have_codegen = false;
  bool ok = true;
  size_t lineno = 0;
  char *p = text;
  while (p < text + len || (p == text + len && lineno == 0u && len == 0u)) {
    char *nl = (char *)memchr(p, '\n', (size_t)(text + len - p));
    size_t llen = nl != NULL ? (size_t)(nl - p) : (size_t)(text + len - p);
    if (llen > 0u && p[llen - 1u] == '\r') llen -= 1u;
    lineno += 1u;
    if (lineno == 1u) {
      if (llen != 9u || memcmp(p, "anlmeta 1", 9u) != 0) {
        mod_err(err, errcap, "invalid .anlmeta header");
        ok = false;
        break;
      }
      have_format = true;
    } else if (llen == 0u) {
      /* tolerate trailing blank line only at end */
      if (p + llen != text + len) {
        mod_err(err, errcap, "invalid .anlmeta: empty line");
        ok = false;
        break;
      }
    } else {
      const char *eq = (const char *)memchr(p, '=', llen);
      if (eq == NULL) {
        mod_err(err, errcap, "invalid .anlmeta line %zu", lineno);
        ok = false;
        break;
      }
      size_t klen = (size_t)(eq - p);
      const char *val = eq + 1;
      size_t vlen = llen - klen - 1u;
      if (klen == 6u && memcmp(p, "module", 6u) == 0) {
        if (have_module || vlen == 0u) { ok = false; break; }
        out->module = dup_n(val, vlen);
        if (out->module == NULL) { ok = false; break; }
        have_module = true;
      } else if (klen == 3u && memcmp(p, "abi", 3u) == 0) {
        if (have_abi || !parse_meta_int(val, vlen, &out->abi)) {
          ok = false;
          break;
        }
        have_abi = true;
      } else if (klen == 6u && memcmp(p, "layout", 6u) == 0) {
        if (have_layout || !parse_meta_int(val, vlen, &out->layout)) {
          ok = false;
          break;
        }
        have_layout = true;
      } else if (klen == 6u && memcmp(p, "target", 6u) == 0) {
        if (have_target) { ok = false; break; }
        out->target = dup_n(val, vlen);
        if (out->target == NULL) { ok = false; break; }
        have_target = true;
      } else if (klen == 8u && memcmp(p, "compiler", 8u) == 0) {
        if (have_compiler) { ok = false; break; }
        out->compiler = dup_n(val, vlen);
        if (out->compiler == NULL) { ok = false; break; }
        have_compiler = true;
      } else if (klen == 8u && memcmp(p, "contract", 8u) == 0) {
        if (have_contract || !is_hex64(val, vlen)) { ok = false; break; }
        out->contract = dup_n(val, vlen);
        if (out->contract == NULL) { ok = false; break; }
        for (size_t i = 0; i < 64u; ++i)
          out->contract[i] = hex_lower(out->contract[i]);
        have_contract = true;
      } else if (klen == 7u && memcmp(p, "codegen", 7u) == 0) {
        if (have_codegen || !is_hex64(val, vlen)) { ok = false; break; }
        out->codegen = dup_n(val, vlen);
        if (out->codegen == NULL) { ok = false; break; }
        for (size_t i = 0; i < 64u; ++i)
          out->codegen[i] = hex_lower(out->codegen[i]);
        have_codegen = true;
      } else if (klen == 6u && memcmp(p, "export", 6u) == 0) {
        if (vlen == 0u) { ok = false; break; }
        char *name = dup_n(val, vlen);
        if (name == NULL ||
            !parse_export_list(&out->exports, &out->export_count, name)) {
          free(name);
          ok = false;
          break;
        }
      } else {
        mod_err(err, errcap, "unknown .anlmeta key on line %zu", lineno);
        ok = false;
        break;
      }
    }
    if (nl == NULL) break;
    p = nl + 1;
  }
  free(text);
  if (!ok) {
    mod_err(err, errcap, "invalid or corrupted .anlmeta metadata");
    parsed_meta_free(out);
    return false;
  }
  if (!have_format || !have_module || !have_abi || !have_layout ||
      !have_target || !have_compiler || !have_contract || !have_codegen) {
    mod_err(err, errcap, "incomplete .anlmeta metadata");
    parsed_meta_free(out);
    return false;
  }
  if (out->abi != ANL_MODULE_ABI_VERSION) {
    mod_err(err, errcap,
            "unsupported native ABI version %d (runtime supports %d)",
            out->abi, ANL_MODULE_ABI_VERSION);
    parsed_meta_free(out);
    return false;
  }
  if (out->layout != ANL_MODULE_LAYOUT_VERSION) {
    mod_err(err, errcap,
            "unsupported native layout version %d (runtime supports %d)",
            out->layout, ANL_MODULE_LAYOUT_VERSION);
    parsed_meta_free(out);
    return false;
  }
  if (strcmp(out->target, ANL_MODULE_TARGET) != 0) {
    mod_err(err, errcap, "target mismatch: module %s, runtime %s", out->target,
            ANL_MODULE_TARGET);
    parsed_meta_free(out);
    return false;
  }
  if (strcmp(out->compiler, ANLANG_VERSION_STRING) != 0) {
    mod_err(err, errcap, "compiler version mismatch: module %s, runtime %s",
            out->compiler, ANLANG_VERSION_STRING);
    parsed_meta_free(out);
    return false;
  }
  return true;
}

static void entry_clear_locked(anl_module_entry *e) {
  if (e->dl != NULL) dlclose(e->dl);
  e->dl = NULL;
  free(e->module);
  free(e->contract);
  free(e->codegen);
  for (size_t i = 0; i < e->export_count; ++i) free(e->exports[i]);
  free(e->exports);
  memset(e, 0, sizeof(*e));
}

static anl_module_entry *find_active_locked(int64_t handle) {
  if (handle <= 0) return NULL;
  for (size_t i = 0; i < ANL_MODULE_MAX_HANDLES; ++i) {
    if (g_modules[i].active && g_modules[i].handle == handle) {
      return &g_modules[i];
    }
  }
  return NULL;
}

int64_t anl_module_open(const char *path, char *err, int64_t errcap) {
  unsigned char *data = NULL;
  size_t len = 0;
  const unsigned char *sec = NULL;
  size_t sec_len = 0;
  parsed_meta meta;
  memset(&meta, 0, sizeof(meta));
  if (!read_file_bounded(path, &data, &len, err, errcap)) return 0;
  if (!elf_find_anlmeta(data, len, &sec, &sec_len, err, errcap)) {
    free(data);
    return 0;
  }
  /* Copy section before freeing the file buffer. */
  unsigned char *meta_copy = (unsigned char *)malloc(sec_len);
  if (meta_copy == NULL) {
    free(data);
    mod_err(err, errcap, "out of memory");
    return 0;
  }
  memcpy(meta_copy, sec, sec_len);
  free(data);
  if (!parse_meta_text(meta_copy, sec_len, &meta, err, errcap)) {
    free(meta_copy);
    return 0;
  }
  free(meta_copy);

  char guard[256];
  int gn = snprintf(guard, sizeof(guard), "anl_abi_v%d_l%d_%s_%s",
                    ANL_MODULE_ABI_VERSION, ANL_MODULE_LAYOUT_VERSION,
                    meta.contract, meta.codegen);
  if (gn <= 0 || (size_t)gn >= sizeof(guard)) {
    mod_err(err, errcap, "cannot derive ABI guard symbol");
    parsed_meta_free(&meta);
    return 0;
  }

  dlerror();
  void *dl = dlopen(path, RTLD_NOW | RTLD_LOCAL);
  if (dl == NULL) {
    const char *de = dlerror();
    mod_err(err, errcap, "cannot load native module '%s': %s", path,
            de != NULL ? de : "dlopen failed");
    parsed_meta_free(&meta);
    return 0;
  }
  dlerror();
  void *guard_sym = dlsym(dl, guard);
  const char *gerr = dlerror();
  if (guard_sym == NULL || gerr != NULL) {
    mod_err(err, errcap,
            "native module ABI guard symbol mismatch: missing %s", guard);
    dlclose(dl);
    parsed_meta_free(&meta);
    return 0;
  }

  pthread_mutex_lock(&g_module_lock);
  anl_module_entry *slot = NULL;
  for (size_t i = 0; i < ANL_MODULE_MAX_HANDLES; ++i) {
    if (!g_modules[i].active) {
      slot = &g_modules[i];
      break;
    }
  }
  if (slot == NULL) {
    pthread_mutex_unlock(&g_module_lock);
    mod_err(err, errcap, "too many open native modules");
    dlclose(dl);
    parsed_meta_free(&meta);
    return 0;
  }
  if (g_next_handle <= 0) g_next_handle = 1;
  int64_t handle = g_next_handle++;
  memset(slot, 0, sizeof(*slot));
  slot->active = true;
  slot->handle = handle;
  slot->dl = dl;
  slot->module = meta.module;
  slot->contract = meta.contract;
  slot->codegen = meta.codegen;
  slot->exports = meta.exports;
  slot->export_count = meta.export_count;
  meta.module = NULL;
  meta.contract = NULL;
  meta.codegen = NULL;
  meta.exports = NULL;
  meta.export_count = 0;
  pthread_mutex_unlock(&g_module_lock);
  parsed_meta_free(&meta);
  return handle;
}

static bool meta_has_export(const anl_module_entry *e, const char *name,
                            size_t len) {
  for (size_t i = 0; i < e->export_count; ++i) {
    size_t el = strlen(e->exports[i]);
    if (el == len && memcmp(e->exports[i], name, len) == 0) return true;
  }
  return false;
}

static char *module_mangle(const char *module, size_t module_len,
                           const char *name, size_t name_len) {
  size_t need = module_len * 2u + 2u + name_len + 1u;
  char *out = (char *)malloc(need);
  if (out == NULL) return NULL;
  size_t k = 0;
  for (size_t i = 0; i < module_len; ++i) {
    if (module[i] == '.') {
      out[k++] = '_';
      out[k++] = '_';
    } else {
      out[k++] = module[i];
    }
  }
  out[k++] = '_';
  out[k++] = '_';
  memcpy(out + k, name, name_len);
  k += name_len;
  out[k] = '\0';
  return out;
}

void *anl_module_symbol(int64_t handle, const char *symbol, char *err,
                        int64_t errcap) {
  if (symbol == NULL || symbol[0] == '\0') {
    mod_err(err, errcap, "empty module symbol name");
    return NULL;
  }
  if (strlen(symbol) >= ANL_MODULE_NAME_MAX) {
    mod_err(err, errcap, "module symbol name is too long");
    return NULL;
  }
  pthread_mutex_lock(&g_module_lock);
  anl_module_entry *e = find_active_locked(handle);
  if (e == NULL) {
    pthread_mutex_unlock(&g_module_lock);
    mod_err(err, errcap, "invalid, stale, or already closed module handle");
    return NULL;
  }
  const char *export_name = symbol;
  size_t export_len = strlen(symbol);
  size_t module_len = strlen(e->module);
  size_t mangled_len = module_len * 2u + 2u;
  /* Accept "module.export" or the already-mangled "<module>__<export>". */
  if (export_len > module_len + 1u &&
      memcmp(symbol, e->module, module_len) == 0 &&
      symbol[module_len] == '.') {
    export_name = symbol + module_len + 1u;
    export_len = strlen(export_name);
  } else if (export_len > mangled_len) {
    size_t k = 0;
    bool prefix = true;
    for (size_t i = 0; i < module_len && prefix; ++i) {
      if (e->module[i] == '.') {
        if (k + 1u >= export_len || symbol[k] != '_' ||
            symbol[k + 1u] != '_') {
          prefix = false;
          break;
        }
        k += 2u;
      } else {
        if (symbol[k] != e->module[i]) {
          prefix = false;
          break;
        }
        k += 1u;
      }
    }
    if (prefix && k + 2u <= export_len && symbol[k] == '_' &&
        symbol[k + 1u] == '_') {
      export_name = symbol + k + 2u;
      export_len = strlen(export_name);
    }
  }
  if (!meta_has_export(e, export_name, export_len)) {
    /* Also allow an exact mangled/module export symbol listed in metadata. */
    if (!meta_has_export(e, symbol, strlen(symbol))) {
      pthread_mutex_unlock(&g_module_lock);
      mod_err(err, errcap, "module symbol is not exported: %s", symbol);
      return NULL;
    }
    dlerror();
    void *direct = dlsym(e->dl, symbol);
    const char *de = dlerror();
    pthread_mutex_unlock(&g_module_lock);
    if (direct == NULL || de != NULL) {
      mod_err(err, errcap, "module symbol not found: %s", symbol);
      return NULL;
    }
    return direct;
  }
  char *mangled = module_mangle(e->module, module_len, export_name,
                                export_len);
  if (mangled == NULL) {
    pthread_mutex_unlock(&g_module_lock);
    mod_err(err, errcap, "out of memory");
    return NULL;
  }
  dlerror();
  void *sym = dlsym(e->dl, mangled);
  const char *de = dlerror();
  if ((sym == NULL || de != NULL) && meta_has_export(e, export_name,
                                                     export_len)) {
    dlerror();
    sym = dlsym(e->dl, symbol);
    de = dlerror();
  }
  free(mangled);
  pthread_mutex_unlock(&g_module_lock);
  if (sym == NULL || de != NULL) {
    mod_err(err, errcap, "module symbol not found: %s", symbol);
    return NULL;
  }
  return sym;
}

int64_t anl_module_close(int64_t handle, char *err, int64_t errcap) {
  pthread_mutex_lock(&g_module_lock);
  anl_module_entry *e = find_active_locked(handle);
  if (e == NULL) {
    pthread_mutex_unlock(&g_module_lock);
    mod_err(err, errcap, "invalid, stale, or already closed module handle");
    return -1;
  }
  entry_clear_locked(e);
  pthread_mutex_unlock(&g_module_lock);
  return 0;
}

int64_t anl_module_is_active(int64_t handle) {
  pthread_mutex_lock(&g_module_lock);
  int64_t ok = find_active_locked(handle) != NULL ? 1 : 0;
  pthread_mutex_unlock(&g_module_lock);
  return ok;
}

int64_t anl_module_open_checked(const char *path) {
  char err[512];
  err[0] = '\0';
  int64_t h = anl_module_open(path, err, (int64_t)sizeof(err));
  if (h <= 0) mod_checked_fail(err);
  return h;
}

void *anl_module_symbol_checked(int64_t handle, const char *symbol) {
  char err[512];
  err[0] = '\0';
  void *p = anl_module_symbol(handle, symbol, err, (int64_t)sizeof(err));
  if (p == NULL) mod_checked_fail(err);
  return p;
}

void anl_module_close_checked(int64_t handle) {
  char err[512];
  err[0] = '\0';
  if (anl_module_close(handle, err, (int64_t)sizeof(err)) != 0) {
    mod_checked_fail(err);
  }
}

void anl_module_require_active(int64_t handle) {
  if (!anl_module_is_active(handle)) {
    mod_checked_fail("module is unloaded: call through a stale handle rejected");
  }
}

int64_t anl_module_export_count(int64_t handle) {
  pthread_mutex_lock(&g_module_lock);
  anl_module_entry *e = find_active_locked(handle);
  int64_t n = e != NULL ? (int64_t)e->export_count : -1;
  pthread_mutex_unlock(&g_module_lock);
  return n;
}

int64_t anl_module_export_name(int64_t handle, int64_t index, char *out,
                               int64_t outcap) {
  pthread_mutex_lock(&g_module_lock);
  anl_module_entry *e = find_active_locked(handle);
  if (e == NULL || index < 0 || (size_t)index >= e->export_count) {
    pthread_mutex_unlock(&g_module_lock);
    return -1;
  }
  const char *name = e->exports[index];
  int64_t n = (int64_t)strlen(name);
  if (out != NULL && outcap > 0) {
    size_t copy = (size_t)n < (size_t)(outcap - 1) ? (size_t)n
                                                    : (size_t)(outcap - 1);
    memcpy(out, name, copy);
    out[copy] = '\0';
  }
  pthread_mutex_unlock(&g_module_lock);
  return n;
}

int64_t anl_module_id(int64_t handle, char *out, int64_t outcap) {
  pthread_mutex_lock(&g_module_lock);
  anl_module_entry *e = find_active_locked(handle);
  if (e == NULL) {
    pthread_mutex_unlock(&g_module_lock);
    return -1;
  }
  int64_t n = (int64_t)strlen(e->module);
  if (out != NULL && outcap > 0) {
    size_t copy = (size_t)n < (size_t)(outcap - 1) ? (size_t)n
                                                    : (size_t)(outcap - 1);
    memcpy(out, e->module, copy);
    out[copy] = '\0';
  }
  pthread_mutex_unlock(&g_module_lock);
  return n;
}
