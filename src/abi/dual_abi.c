#include "anlangc/dual_abi.h"
#include "anlangc/anla_archive.h"
#include "anlangc/sha256.h"
#include "anlangc/version.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void dual_err(char *err, size_t cap, const char *fmt, ...) {
  if (err == NULL || cap == 0u) return;
  va_list ap;
  va_start(ap, fmt);
  (void)vsnprintf(err, cap, fmt, ap);
  va_end(ap);
}

static bool atom_is(const anl_sexpr *e, const char *s) {
  if (e == NULL || e->kind != ANL_SEXPR_ATOM) return false;
  size_t n = strlen(s);
  return e->as.atom.len == n && memcmp(e->as.atom.data, s, n) == 0;
}

static bool form_is(const anl_sexpr *e, const char *head) {
  return e != NULL && e->kind == ANL_SEXPR_LIST && e->as.list.len > 0 &&
         atom_is(e->as.list.items[0], head);
}

static bool ident_chars(const char *s, size_t n, bool allow_dot) {
  if (s == NULL || n == 0u) return false;
  unsigned char c0 = (unsigned char)s[0];
  if (!((c0 >= 'A' && c0 <= 'Z') || (c0 >= 'a' && c0 <= 'z') ||
        c0 == '_')) {
    return false;
  }
  for (size_t i = 1; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
          (c >= '0' && c <= '9') || c == '_' || (allow_dot && c == '.'))) {
      return false;
    }
  }
  return true;
}

static bool atom_ident(const anl_sexpr *e, bool allow_dot) {
  return e != NULL && e->kind == ANL_SEXPR_ATOM &&
         ident_chars(e->as.atom.data, e->as.atom.len, allow_dot);
}

static char *dup_slice(anl_arena *arena, const char *s, size_t n) {
  char *out = anl_arena_strndup(arena, s, n);
  return out;
}

bool anl_dual_hex64(const char *s, size_t len) {
  if (s == NULL || len != 64u) return false;
  for (size_t i = 0; i < len; ++i) {
    char c = s[i];
    bool d = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
             (c >= 'A' && c <= 'F');
    if (!d) return false;
  }
  return true;
}

static char hex_lower(char c) {
  return (c >= 'A' && c <= 'F') ? (char)(c - 'A' + 'a') : c;
}

static bool hex_equal(const char *a, const char *b) {
  if (a == NULL || b == NULL) return false;
  for (size_t i = 0; i < 64u; ++i) {
    if (a[i] == '\0' || b[i] == '\0') return false;
    if (hex_lower(a[i]) != hex_lower(b[i])) return false;
  }
  return a[64] == '\0' && b[64] == '\0';
}

char *anl_dual_abi_symbol(anl_arena *arena, const anl_dual_meta *meta) {
  if (arena == NULL || meta == NULL || meta->abi_version <= 0 ||
      meta->layout_version <= 0) {
    return NULL;
  }
  if (meta->contract_hash == NULL ||
      !anl_dual_hex64(meta->contract_hash, strlen(meta->contract_hash)) ||
      meta->codegen_hash == NULL ||
      !anl_dual_hex64(meta->codegen_hash, strlen(meta->codegen_hash))) {
    return NULL;
  }
  char contract[65];
  char codegen[65];
  for (size_t i = 0; i < 64u; ++i) {
    contract[i] = hex_lower(meta->contract_hash[i]);
    codegen[i] = hex_lower(meta->codegen_hash[i]);
  }
  contract[64] = '\0';
  codegen[64] = '\0';
  char buf[256];
  int n = snprintf(buf, sizeof buf, "anl_abi_v%d_l%d_%s_%s",
                   meta->abi_version, meta->layout_version, contract, codegen);
  if (n <= 0 || (size_t)n >= sizeof buf) return NULL;
  return anl_arena_strndup(arena, buf, (size_t)n);
}


char *anl_dual_symbol_name(anl_arena *arena, const char *module_id,
                           size_t module_id_len, const char *name,
                           size_t name_len, size_t *out_len) {
  size_t cap = module_id_len * 2u + 3u + name_len + 1u;
  char *out = (char *)anl_arena_alloc(arena, cap, 1);
  if (out == NULL) return NULL;
  size_t k = 0;
  for (size_t i = 0; i < module_id_len; ++i) {
    char c = module_id[i];
    if (c == '.') {
      out[k++] = '_';
      out[k++] = '_';
    } else {
      out[k++] = c;
    }
  }
  out[k++] = '_';
  out[k++] = '_';
  memcpy(out + k, name, name_len);
  k += name_len;
  out[k] = '\0';
  if (out_len != NULL) *out_len = k;
  return out;
}

anl_status anl_dual_meta_compatible(const anl_dual_meta *meta, char *err,
                                    size_t errcap) {
  if (meta == NULL) return ANL_ERR_INVALID_ARGUMENT;
  if (meta->abi_version != ANL_DUAL_ABI_VERSION) {
    dual_err(err, errcap,
             "unsupported native ABI version %d (compiler supports %d)",
             meta->abi_version, ANL_DUAL_ABI_VERSION);
    return ANL_ERR_CHECK;
  }
  if (meta->layout_version != ANL_DUAL_LAYOUT_VERSION) {
    dual_err(err, errcap,
             "unsupported native layout version %d (compiler supports %d)",
             meta->layout_version, ANL_DUAL_LAYOUT_VERSION);
    return ANL_ERR_CHECK;
  }
  if (meta->target == NULL || strcmp(meta->target, ANL_DUAL_TARGET) != 0) {
    dual_err(err, errcap, "target mismatch: module %s, compiler %s",
             meta->target != NULL ? meta->target : "<missing>",
             ANL_DUAL_TARGET);
    return ANL_ERR_CHECK;
  }
  if (meta->compiler == NULL ||
      strcmp(meta->compiler, ANLANG_VERSION_STRING) != 0) {
    dual_err(err, errcap,
             "compiler version mismatch: module %s, compiler %s",
             meta->compiler != NULL ? meta->compiler : "<missing>",
             ANLANG_VERSION_STRING);
    return ANL_ERR_CHECK;
  }
  return ANL_OK;
}

anl_status anl_dual_meta_format(anl_arena *arena, const anl_dual_meta *meta,
                                anl_buf *out) {
  (void)arena;
  if (meta == NULL || out == NULL) return ANL_ERR_INVALID_ARGUMENT;
  if (meta->module_id == NULL || meta->target == NULL ||
      meta->compiler == NULL || meta->contract_hash == NULL ||
      meta->codegen_hash == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  out->len = 0;
  char line[1024];
  int n = snprintf(line, sizeof line,
                   "anlmeta %d\nmodule=%s\nabi=%d\nlayout=%d\ntarget=%s\n"
                   "compiler=%s\ncontract=%s\ncodegen=%s\n",
                   ANL_DUAL_ABI_FORMAT, meta->module_id, meta->abi_version,
                   meta->layout_version, meta->target, meta->compiler,
                   meta->contract_hash, meta->codegen_hash);
  if (n <= 0 || (size_t)n >= sizeof line) return ANL_ERR_FORMAT;
  if (!anl_buf_append(out, line, (size_t)n)) return ANL_ERR_OOM;
  for (size_t i = 0; i < meta->dep_count; ++i) {
    const anl_dual_dep *d = meta->deps != NULL ? &meta->deps[i] : NULL;
    if (d == NULL || d->module_id == NULL || d->contract_hash == NULL ||
        d->codegen_hash == NULL) {
      return ANL_ERR_INVALID_ARGUMENT;
    }
    if (!anl_buf_append(out, "dep=", 4u) ||
        !anl_buf_append(out, d->module_id, strlen(d->module_id)) ||
        !anl_buf_append(out, ":", 1u) ||
        !anl_buf_append(out, d->contract_hash, strlen(d->contract_hash)) ||
        !anl_buf_append(out, ":", 1u) ||
        !anl_buf_append(out, d->codegen_hash, strlen(d->codegen_hash)) ||
        !anl_buf_append_byte(out, (unsigned char)'\n')) {
      return ANL_ERR_OOM;
    }
  }
  for (size_t i = 0; i < meta->export_count; ++i) {
    const char *name = meta->exports != NULL ? meta->exports[i] : NULL;
    if (name == NULL) return ANL_ERR_INVALID_ARGUMENT;
    if (!anl_buf_append(out, "export=", 7u) ||
        !anl_buf_append(out, name, strlen(name)) ||
        !anl_buf_append_byte(out, (unsigned char)'\n')) {
      return ANL_ERR_OOM;
    }
  }
  return ANL_OK;
}

static bool parse_positive_int(const char *s, size_t n, int *out) {
  if (n == 0u || n > 9u) return false;
  int v = 0;
  for (size_t i = 0; i < n; ++i) {
    if (s[i] < '0' || s[i] > '9') return false;
    v = v * 10 + (int)(s[i] - '0');
  }
  *out = v;
  return true;
}

anl_status anl_dual_meta_parse(anl_arena *arena, const char *text, size_t len,
                               anl_dual_meta *out, char *err, size_t errcap) {
  if (arena == NULL || text == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  memset(out, 0, sizeof *out);
  if (len > ((size_t)1u << 20)) {
    dual_err(err, errcap, "metadata block is too large");
    return ANL_ERR_FORMAT;
  }
  while (len > 0u && text[len - 1u] == '\0') len -= 1u;
  if (len == 0u) {
    dual_err(err, errcap, "empty metadata block");
    return ANL_ERR_FORMAT;
  }
  if (memchr(text, '\0', len) != NULL) {
    dual_err(err, errcap, "metadata block contains NUL bytes");
    return ANL_ERR_FORMAT;
  }
  const char *module = NULL;
  const char *target = NULL;
  const char *compiler = NULL;
  const char *contract = NULL;
  const char *codegen = NULL;
  size_t module_len = 0, target_len = 0, compiler_len = 0;
  size_t contract_len = 0, codegen_len = 0;
  bool seen_abi = false, seen_layout = false;
  int abi = 0, layout = 0;
  const char **export_data = NULL;
  size_t *export_lens = NULL;
  size_t export_count = 0, export_cap = 0;
  const char **dep_modules = NULL;
  const char **dep_contracts = NULL;
  const char **dep_codegens = NULL;
  size_t dep_count = 0, dep_cap = 0;
  size_t pos = 0;
  size_t line_no = 0;
  anl_status status = ANL_ERR_FORMAT;
  while (pos < len) {
    size_t end = pos;
    while (end < len && text[end] != '\n') end += 1u;
    size_t llen = end - pos;
    const char *line = text + pos;
    line_no += 1u;
    if (line_no == 1u) {
      if (llen != 9u || memcmp(line, "anlmeta 1", 9u) != 0) {
        dual_err(err, errcap, "invalid metadata header");
        goto done;
      }
    } else if (llen > 0u) {
      const char *eq = (const char *)memchr(line, '=', llen);
      if (eq == NULL) {
        dual_err(err, errcap, "malformed metadata line %zu", line_no);
        goto done;
      }
      size_t klen = (size_t)(eq - line);
      const char *val = eq + 1u;
      size_t vlen = llen - klen - 1u;
      if (klen == 6u && memcmp(line, "module", 6u) == 0) {
        if (module != NULL) {
          dual_err(err, errcap, "duplicate metadata key module");
          goto done;
        }
        if (!ident_chars(val, vlen, true)) {
          dual_err(err, errcap, "invalid module id in metadata");
          goto done;
        }
        module = val;
        module_len = vlen;
      } else if (klen == 3u && memcmp(line, "abi", 3u) == 0) {
        if (seen_abi || !parse_positive_int(val, vlen, &abi)) {
          dual_err(err, errcap, "invalid abi field in metadata");
          goto done;
        }
        seen_abi = true;
      } else if (klen == 6u && memcmp(line, "layout", 6u) == 0) {
        if (seen_layout || !parse_positive_int(val, vlen, &layout)) {
          dual_err(err, errcap, "invalid layout field in metadata");
          goto done;
        }
        seen_layout = true;
      } else if (klen == 6u && memcmp(line, "target", 6u) == 0) {
        if (target != NULL || vlen == 0u) {
          dual_err(err, errcap, "invalid target field in metadata");
          goto done;
        }
        target = val;
        target_len = vlen;
      } else if (klen == 8u && memcmp(line, "compiler", 8u) == 0) {
        if (compiler != NULL || vlen == 0u) {
          dual_err(err, errcap, "invalid compiler field in metadata");
          goto done;
        }
        compiler = val;
        compiler_len = vlen;
      } else if (klen == 8u && memcmp(line, "contract", 8u) == 0) {
        if (contract != NULL || !anl_dual_hex64(val, vlen)) {
          dual_err(err, errcap, "invalid contract hash in metadata");
          goto done;
        }
        contract = val;
        contract_len = vlen;
      } else if (klen == 7u && memcmp(line, "codegen", 7u) == 0) {
        if (codegen != NULL || !anl_dual_hex64(val, vlen)) {
          dual_err(err, errcap, "invalid codegen hash in metadata");
          goto done;
        }
        codegen = val;
        codegen_len = vlen;
      } else if (klen == 3u && memcmp(line, "dep", 3u) == 0) {
        const char *c1 = (const char *)memchr(val, ':', vlen);
        if (c1 == NULL) {
          dual_err(err, errcap, "invalid dependency field in metadata");
          goto done;
        }
        size_t mlen = (size_t)(c1 - val);
        const char *rest = c1 + 1u;
        size_t rlen = vlen - mlen - 1u;
        const char *c2 = (const char *)memchr(rest, ':', rlen);
        if (c2 == NULL) {
          dual_err(err, errcap, "invalid dependency field in metadata");
          goto done;
        }
        size_t clen = (size_t)(c2 - rest);
        const char *rest2 = c2 + 1u;
        size_t glen = rlen - clen - 1u;
        if (mlen == 0u || !ident_chars(val, mlen, true) ||
            !anl_dual_hex64(rest, clen) || !anl_dual_hex64(rest2, glen)) {
          dual_err(err, errcap, "invalid dependency field in metadata");
          goto done;
        }
        if (dep_count >= 4096u) {
          dual_err(err, errcap, "too many dependencies in metadata");
          goto done;
        }
        if (dep_count == dep_cap) {
          size_t ncap = dep_cap == 0u ? 4u : dep_cap * 2u;
          char **gm = (char **)realloc(dep_modules, ncap * sizeof *gm);
          if (gm == NULL) {
            dual_err(err, errcap, "out of memory");
            status = ANL_ERR_OOM;
            goto done;
          }
          dep_modules = (const char **)gm;
          char **gc = (char **)realloc(dep_contracts, ncap * sizeof *gc);
          if (gc == NULL) {
            dual_err(err, errcap, "out of memory");
            status = ANL_ERR_OOM;
            goto done;
          }
          dep_contracts = (const char **)gc;
          char **gg = (char **)realloc(dep_codegens, ncap * sizeof *gg);
          if (gg == NULL) {
            dual_err(err, errcap, "out of memory");
            status = ANL_ERR_OOM;
            goto done;
          }
          dep_codegens = (const char **)gg;
          dep_cap = ncap;
        }
        char *dm = dup_slice(arena, val, mlen);
        char *dc = dup_slice(arena, rest, clen);
        char *dg = dup_slice(arena, rest2, glen);
        if (dm == NULL || dc == NULL || dg == NULL) {
          dual_err(err, errcap, "out of memory");
          status = ANL_ERR_OOM;
          goto done;
        }
        dep_modules[dep_count] = dm;
        dep_contracts[dep_count] = dc;
        dep_codegens[dep_count] = dg;
        dep_count += 1u;
      } else if (klen == 6u && memcmp(line, "export", 6u) == 0) {
        if (!ident_chars(val, vlen, false)) {
          dual_err(err, errcap, "invalid export name in metadata");
          goto done;
        }
        if (export_count >= 4096u) {
          dual_err(err, errcap, "too many exports in metadata");
          goto done;
        }
        if (export_count == export_cap) {
          size_t ncap = export_cap == 0u ? 8u : export_cap * 2u;
          const char **gdata =
              (const char **)realloc(export_data, ncap * sizeof *gdata);
          if (gdata == NULL) {
            dual_err(err, errcap, "out of memory");
            status = ANL_ERR_OOM;
            goto done;
          }
          export_data = gdata;
          size_t *glens =
              (size_t *)realloc(export_lens, ncap * sizeof *glens);
          if (glens == NULL) {
            dual_err(err, errcap, "out of memory");
            status = ANL_ERR_OOM;
            goto done;
          }
          export_lens = glens;
          export_cap = ncap;
        }
        export_data[export_count] = val;
        export_lens[export_count] = vlen;
        export_count += 1u;
      } else {
        dual_err(err, errcap, "unknown metadata key in line %zu", line_no);
        goto done;
      }
    }
    pos = end + 1u;
  }
  if (module == NULL || !seen_abi || !seen_layout || target == NULL ||
      compiler == NULL || contract == NULL || codegen == NULL) {
    dual_err(err, errcap, "metadata block is missing required fields");
    goto done;
  }
  out->module_id = dup_slice(arena, module, module_len);
  out->target = dup_slice(arena, target, target_len);
  out->compiler = dup_slice(arena, compiler, compiler_len);
  out->contract_hash = dup_slice(arena, contract, contract_len);
  out->codegen_hash = dup_slice(arena, codegen, codegen_len);
  if (out->module_id == NULL || out->target == NULL ||
      out->compiler == NULL || out->contract_hash == NULL ||
      out->codegen_hash == NULL) {
    status = ANL_ERR_OOM;
    goto done;
  }
  out->abi_version = abi;
  out->layout_version = layout;
  out->export_count = export_count;
  if (export_count > 0u) {
    out->exports = (const char **)anl_arena_alloc(
        arena, export_count * sizeof(const char *),
        _Alignof(const char *));
    if (out->exports == NULL) {
      status = ANL_ERR_OOM;
      goto done;
    }
    for (size_t i = 0; i < export_count; ++i) {
      out->exports[i] = dup_slice(arena, export_data[i], export_lens[i]);
      if (out->exports[i] == NULL) {
        status = ANL_ERR_OOM;
        goto done;
      }
      for (size_t j = 0; j < i; ++j) {
        if (strcmp(out->exports[j], out->exports[i]) == 0) {
          dual_err(err, errcap, "duplicate export %s in metadata",
                   out->exports[i]);
          status = ANL_ERR_CHECK;
          goto done;
        }
      }
    }
  }
  if (dep_count > 0u) {
    for (size_t i = 0; i < dep_count; ++i) {
      for (size_t j = 0; j < i; ++j) {
        if (strcmp(dep_modules[j], dep_modules[i]) == 0) {
          dual_err(err, errcap, "duplicate dependency %s in metadata",
                   dep_modules[i]);
          status = ANL_ERR_CHECK;
          goto done;
        }
      }
    }
    anl_dual_dep *deps = (anl_dual_dep *)anl_arena_alloc(
        arena, dep_count * sizeof(anl_dual_dep), _Alignof(anl_dual_dep));
    if (deps == NULL) {
      status = ANL_ERR_OOM;
      goto done;
    }
    for (size_t i = 0; i < dep_count; ++i) {
      deps[i].module_id = dep_modules[i];
      deps[i].contract_hash = dep_contracts[i];
      deps[i].codegen_hash = dep_codegens[i];
    }
    out->deps = deps;
    out->dep_count = dep_count;
  }
  status = ANL_OK;
done:
  free(export_data);
  free(export_lens);
  free(dep_modules);
  free(dep_contracts);
  free(dep_codegens);
  return status;
}

static bool validate_const_type_atom(const anl_sexpr *t, int *kind,
                                     unsigned *bits, bool *is_signed) {
  if (t == NULL || t->kind != ANL_SEXPR_ATOM) return false;
  *kind = -1;
  *bits = 0;
  *is_signed = false;
  if (atom_is(t, "bool")) { *kind = 2; return true; }
  if (atom_is(t, "string")) { *kind = 3; return true; }
  static const struct {
    const char *name;
    int kind;
    unsigned bits;
    bool is_signed;
  } table[] = {
      {"i8", 0, 8, true},   {"i16", 0, 16, true},
      {"i32", 0, 32, true}, {"i64", 0, 64, true},
      {"u8", 0, 8, false},  {"u16", 0, 16, false},
      {"u32", 0, 32, false}, {"u64", 0, 64, false},
      {"f32", 1, 32, false}, {"f64", 1, 64, false},
  };
  for (size_t i = 0; i < sizeof(table) / sizeof(table[0]); ++i) {
    if (atom_is(t, table[i].name)) {
      *kind = table[i].kind;
      *bits = table[i].bits;
      *is_signed = table[i].is_signed;
      return true;
    }
  }
  return false;
}

static bool validate_const_int_value(const anl_sexpr *v, unsigned bits,
                                     bool is_signed) {
  if (v == NULL || v->kind != ANL_SEXPR_ATOM || v->as.atom.len == 0) return false;
  const char *text = v->as.atom.data;
  const size_t len = v->as.atom.len;
  size_t start = 0;
  bool negative = false;
  if (text[0] == '-') {
    if (!is_signed || len == 1) return false;
    negative = true;
    start = 1;
  }
  uint64_t magnitude = 0;
  for (size_t i = start; i < len; ++i) {
    unsigned char c = (unsigned char)text[i];
    if (c < '0' || c > '9') return false;
    unsigned digit = (unsigned)(c - '0');
    if (magnitude > (UINT64_MAX - digit) / 10u) return false;
    magnitude = magnitude * 10u + digit;
  }
  if (bits >= 64u) {
    if (is_signed) {
      uint64_t min_mag = (uint64_t)1u << 63u;
      return negative ? magnitude <= min_mag : magnitude <= min_mag - 1u;
    }
    return !negative;
  }
  uint64_t mask = ((uint64_t)1u << bits) - 1u;
  if (is_signed) {
    uint64_t min_mag = (uint64_t)1u << (bits - 1u);
    uint64_t max_mag = min_mag - 1u;
    return negative ? magnitude <= min_mag : magnitude <= max_mag;
  }
  return !negative && magnitude <= mask;
}

static bool validate_const_float_value(const anl_sexpr *v, unsigned bits) {
  if (v == NULL || v->kind != ANL_SEXPR_ATOM || v->as.atom.len == 0 ||
      v->as.atom.len >= 64u)
    return false;
  const char *text = v->as.atom.data;
  const size_t len = v->as.atom.len;
  bool has_digit = false;
  for (size_t i = 0; i < len; ++i) {
    unsigned char c = (unsigned char)text[i];
    if (c >= '0' && c <= '9') has_digit = true;
    else if (c != '+' && c != '-' && c != '.' && c != 'e' && c != 'E')
      return false;
  }
  if (!has_digit) return false;
  char buffer[64];
  memcpy(buffer, text, len);
  buffer[len] = '\0';
  char *end = NULL;
  (void)strtod(buffer, &end);
  if (end == buffer || *end != '\0') return false;
  (void)bits;
  return true;
}

static bool validate_const_decl(const anl_sexpr *c, char *err, size_t errcap) {
  if (!form_is(c, "const") || c->as.list.len != 4u) {
    dual_err(err, errcap, "unsupported const declaration in native interface");
    return false;
  }
  const anl_sexpr *name = c->as.list.items[1];
  const anl_sexpr *type = c->as.list.items[2];
  const anl_sexpr *value = c->as.list.items[3];
  if (!atom_ident(name, false)) {
    dual_err(err, errcap, "unsupported const name in native interface");
    return false;
  }
  int kind = -1;
  unsigned bits = 0;
  bool is_signed = false;
  if (!validate_const_type_atom(type, &kind, &bits, &is_signed)) {
    dual_err(err, errcap,
             "unsupported const type %.*s in native interface",
             type != NULL && type->kind == ANL_SEXPR_ATOM
                 ? (int)type->as.atom.len : 1,
             type != NULL && type->kind == ANL_SEXPR_ATOM
                 ? type->as.atom.data : "?");
    return false;
  }
  bool ok = false;
  if (kind == 0) ok = validate_const_int_value(value, bits, is_signed);
  else if (kind == 1) ok = validate_const_float_value(value, bits);
  else if (kind == 2)
    ok = value != NULL && value->kind == ANL_SEXPR_ATOM &&
         (atom_is(value, "true") || atom_is(value, "false"));
  else ok = value != NULL && value->kind == ANL_SEXPR_STRING;
  if (!ok) {
    dual_err(err, errcap,
             "unsupported const value for %.*s in native interface",
             (int)name->as.atom.len, name->as.atom.data);
    return false;
  }
  return true;
}

static bool validate_type_expr(const anl_sexpr *e, size_t depth) {
  if (e == NULL || depth > 256u) return false;
  if (e->kind == ANL_SEXPR_ATOM) return e->as.atom.len > 0u;
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0u) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (!validate_type_expr(e->as.list.items[i], depth + 1u)) return false;
  }
  return true;
}

static bool validate_field_decl(const anl_sexpr *f) {
  return form_is(f, "field") && f->as.list.len == 3u &&
         atom_ident(f->as.list.items[1], false) &&
         validate_type_expr(f->as.list.items[2], 0);
}

static bool validate_type_decl(const anl_sexpr *t) {
  if (!form_is(t, "type") || t->as.list.len < 3u) return false;
  const anl_sexpr *kind = t->as.list.items[1];
  const anl_sexpr *name = t->as.list.items[2];
  if (!atom_is(kind, "struct") && !atom_is(kind, "enum") &&
      !atom_is(kind, "opaque")) {
    return false;
  }
  if (!atom_ident(name, false)) return false;
  if (atom_is(kind, "opaque")) return t->as.list.len == 3u;
  bool seen_repr = false;
  for (size_t i = 3; i < t->as.list.len; ++i) {
    const anl_sexpr *part = t->as.list.items[i];
    if (form_is(part, "repr")) {
      if (seen_repr || !atom_is(kind, "struct") ||
          (part->as.list.len != 2u && part->as.list.len != 3u) ||
          !atom_is(part->as.list.items[1], "c") ||
          (part->as.list.len == 3u &&
           !atom_is(part->as.list.items[2], "packed"))) {
        return false;
      }
      seen_repr = true;
      continue;
    }
    if (atom_is(kind, "struct")) {
      if (!validate_field_decl(part)) return false;
    } else {
      if (!form_is(part, "variant") || part->as.list.len < 2u ||
          !atom_ident(part->as.list.items[1], false)) {
        return false;
      }
      for (size_t j = 2; j < part->as.list.len; ++j) {
        if (!validate_field_decl(part->as.list.items[j])) return false;
      }
    }
  }
  return true;
}

static bool validate_fn_decl(const anl_sexpr *fn) {
  if (!form_is(fn, "fn") || fn->as.list.len < 2u ||
      !atom_ident(fn->as.list.items[1], false)) {
    return false;
  }
  bool seen_regions = false, seen_outlives = false;
  bool seen_params = false, seen_ret = false, seen_effects = false;
  bool seen_safety = false, seen_export = false, seen_doc = false;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *c = fn->as.list.items[i];
    if (form_is(c, "regions")) {
      if (seen_regions || c->as.list.len < 2u) return false;
      seen_regions = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        if (!atom_ident(c->as.list.items[j], false)) return false;
      }
    } else if (form_is(c, "outlives")) {
      if (seen_outlives || c->as.list.len != 3u ||
          !atom_ident(c->as.list.items[1], false) ||
          !atom_ident(c->as.list.items[2], false)) {
        return false;
      }
      seen_outlives = true;
    } else if (form_is(c, "params")) {
      if (seen_params) return false;
      seen_params = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        const anl_sexpr *p = c->as.list.items[j];
        if (p == NULL || p->kind != ANL_SEXPR_LIST || p->as.list.len != 2u ||
            !atom_ident(p->as.list.items[0], false) ||
            !validate_type_expr(p->as.list.items[1], 0)) {
          return false;
        }
      }
    } else if (form_is(c, "ret")) {
      if (seen_ret || c->as.list.len != 2u ||
          !validate_type_expr(c->as.list.items[1], 0)) {
        return false;
      }
      seen_ret = true;
    } else if (form_is(c, "effects")) {
      if (seen_effects) return false;
      seen_effects = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        if (!atom_ident(c->as.list.items[j], false)) return false;
      }
    } else if (form_is(c, "safety")) {
      if (seen_safety || c->as.list.len != 2u ||
          (!atom_is(c->as.list.items[1], "safe") &&
           !atom_is(c->as.list.items[1], "unsafe"))) {
        return false;
      }
      seen_safety = true;
    } else if (form_is(c, "export")) {
      if (seen_export || c->as.list.len != 2u ||
          !atom_is(c->as.list.items[1], "c")) {
        return false;
      }
      seen_export = true;
    } else if (form_is(c, "doc")) {
      if (seen_doc || c->as.list.len != 2u ||
          c->as.list.items[1]->kind != ANL_SEXPR_STRING) {
        return false;
      }
      seen_doc = true;
    } else {
      return false;
    }
  }
  return seen_params && seen_ret && seen_effects;
}

static bool parse_abi_section(anl_arena *arena, const anl_sexpr *abi,
                              anl_dual_meta *meta, char *err, size_t errcap) {
  bool seen_version = false, seen_layout = false, seen_target = false;
  bool seen_compiler = false, seen_contract = false, seen_codegen = false;
  int version = 0, layout = 0;
  const char *target = NULL;
  const char *compiler = NULL;
  const char *contract = NULL;
  const char *codegen = NULL;
  for (size_t i = 1; i < abi->as.list.len; ++i) {
    const anl_sexpr *f = abi->as.list.items[i];
    if (f == NULL || f->kind != ANL_SEXPR_LIST || f->as.list.len < 2u ||
        f->as.list.items[0]->kind != ANL_SEXPR_ATOM) {
      dual_err(err, errcap, "malformed (abi ...) section");
      return false;
    }
    const anl_sexpr *head = f->as.list.items[0];
    if (atom_is(head, "version")) {
      if (seen_version || f->as.list.len != 2u ||
          f->as.list.items[1]->kind != ANL_SEXPR_ATOM ||
          !parse_positive_int(f->as.list.items[1]->as.atom.data,
                              f->as.list.items[1]->as.atom.len, &version)) {
        dual_err(err, errcap, "invalid abi version");
        return false;
      }
      seen_version = true;
    } else if (atom_is(head, "layout-version")) {
      if (seen_layout || f->as.list.len != 2u ||
          f->as.list.items[1]->kind != ANL_SEXPR_ATOM ||
          !parse_positive_int(f->as.list.items[1]->as.atom.data,
                              f->as.list.items[1]->as.atom.len, &layout)) {
        dual_err(err, errcap, "invalid layout version");
        return false;
      }
      seen_layout = true;
    } else if (atom_is(head, "target")) {
      if (seen_target || f->as.list.len != 2u ||
          f->as.list.items[1]->kind != ANL_SEXPR_STRING ||
          f->as.list.items[1]->as.string.len == 0u) {
        dual_err(err, errcap, "invalid ABI target");
        return false;
      }
      target = f->as.list.items[1]->as.string.data;
      seen_target = true;
    } else if (atom_is(head, "compiler-version")) {
      if (seen_compiler || f->as.list.len != 2u ||
          f->as.list.items[1]->kind != ANL_SEXPR_STRING ||
          f->as.list.items[1]->as.string.len == 0u) {
        dual_err(err, errcap, "invalid ABI compiler version");
        return false;
      }
      compiler = f->as.list.items[1]->as.string.data;
      seen_compiler = true;
    } else if (atom_is(head, "contract-hash")) {
      if (seen_contract || f->as.list.len != 2u ||
          f->as.list.items[1]->kind != ANL_SEXPR_STRING ||
          !anl_dual_hex64(f->as.list.items[1]->as.string.data,
                          f->as.list.items[1]->as.string.len)) {
        dual_err(err, errcap, "invalid contract hash");
        return false;
      }
      contract = f->as.list.items[1]->as.string.data;
      seen_contract = true;
    } else if (atom_is(head, "codegen-hash")) {
      if (seen_codegen || f->as.list.len != 2u ||
          f->as.list.items[1]->kind != ANL_SEXPR_STRING ||
          !anl_dual_hex64(f->as.list.items[1]->as.string.data,
                          f->as.list.items[1]->as.string.len)) {
        dual_err(err, errcap, "invalid codegen hash");
        return false;
      }
      codegen = f->as.list.items[1]->as.string.data;
      seen_codegen = true;
    } else {
      dual_err(err, errcap, "unknown field in (abi ...) section");
      return false;
    }
  }
  if (!seen_version || !seen_layout || !seen_target || !seen_compiler ||
      !seen_contract || !seen_codegen) {
    dual_err(err, errcap, "incomplete (abi ...) section");
    return false;
  }
  (void)arena;
  meta->abi_version = version;
  meta->layout_version = layout;
  meta->target = target;
  meta->compiler = compiler;
  meta->contract_hash = contract;
  meta->codegen_hash = codegen;
  return true;
}

static bool parse_deps_section(anl_arena *arena, const anl_sexpr *deps,
                               anl_dual_meta *meta, const char *self_module,
                               size_t self_len, char *err, size_t errcap) {
  size_t count = deps->as.list.len - 1u;
  if (count > 4096u) {
    dual_err(err, errcap, "native interface has too many dependencies");
    return false;
  }
  if (count == 0u) {
    dual_err(err, errcap, "empty (deps ...) section in native interface");
    return false;
  }
  anl_dual_dep *out = (anl_dual_dep *)anl_arena_alloc(
      arena, count * sizeof(anl_dual_dep), _Alignof(anl_dual_dep));
  if (out == NULL) {
    dual_err(err, errcap, "out of memory");
    return false;
  }
  const char *prev = NULL;
  size_t prev_len = 0;
  for (size_t i = 0; i < count; ++i) {
    const anl_sexpr *entry = deps->as.list.items[i + 1u];
    if (!form_is(entry, "dep") || entry->as.list.len != 4u ||
        !atom_ident(entry->as.list.items[1], true)) {
      dual_err(err, errcap, "malformed dependency entry in native interface");
      return false;
    }
    const anl_sexpr *mod = entry->as.list.items[1];
    const anl_sexpr *cform = entry->as.list.items[2];
    const anl_sexpr *gform = entry->as.list.items[3];
    if (!form_is(cform, "contract") || cform->as.list.len != 2u ||
        cform->as.list.items[1]->kind != ANL_SEXPR_STRING ||
        !anl_dual_hex64(cform->as.list.items[1]->as.string.data,
                        cform->as.list.items[1]->as.string.len) ||
        !form_is(gform, "codegen") || gform->as.list.len != 2u ||
        gform->as.list.items[1]->kind != ANL_SEXPR_STRING ||
        !anl_dual_hex64(gform->as.list.items[1]->as.string.data,
                        gform->as.list.items[1]->as.string.len)) {
      dual_err(err, errcap, "malformed dependency hashes in native interface");
      return false;
    }
    if (mod->as.atom.len == self_len &&
        memcmp(mod->as.atom.data, self_module, self_len) == 0) {
      dual_err(err, errcap, "native interface dependency cycle on module %.*s",
               (int)mod->as.atom.len, mod->as.atom.data);
      return false;
    }
    if (prev != NULL) {
      size_t minlen = prev_len < mod->as.atom.len ? prev_len : mod->as.atom.len;
      int cmp = memcmp(prev, mod->as.atom.data, minlen);
      if (cmp == 0) {
        cmp = prev_len < mod->as.atom.len ? -1 :
              (prev_len > mod->as.atom.len ? 1 : 0);
      }
      if (cmp >= 0) {
        dual_err(err, errcap,
                 "native interface dependencies must be sorted and unique");
        return false;
      }
    }
    prev = mod->as.atom.data;
    prev_len = mod->as.atom.len;
    out[i].module_id =
        anl_arena_strndup(arena, mod->as.atom.data, mod->as.atom.len);
    out[i].contract_hash = anl_arena_strndup(
        arena, cform->as.list.items[1]->as.string.data,
        cform->as.list.items[1]->as.string.len);
    out[i].codegen_hash = anl_arena_strndup(
        arena, gform->as.list.items[1]->as.string.data,
        gform->as.list.items[1]->as.string.len);
    if (out[i].module_id == NULL || out[i].contract_hash == NULL ||
        out[i].codegen_hash == NULL) {
      dual_err(err, errcap, "out of memory");
      return false;
    }
  }
  meta->deps = out;
  meta->dep_count = count;
  return true;
}

anl_status anl_dual_interface_parse(anl_arena *arena, const char *text,
                                    size_t len, anl_dual_interface *out,
                                    char *err, size_t errcap) {
  if (arena == NULL || text == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  memset(out, 0, sizeof *out);
  if (len > ((size_t)8u << 20)) {
    dual_err(err, errcap, "interface file is too large");
    return ANL_ERR_FORMAT;
  }
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_sexpr *root = NULL;
  anl_status st =
      anl_sexpr_parse_comments(arena, text, len, &root, &diags);
  anl_diag_list_free(&diags);
  if (st != ANL_OK || root == NULL || root->kind != ANL_SEXPR_LIST) {
    dual_err(err, errcap, "invalid interface syntax");
    return ANL_ERR_FORMAT;
  }
  if (root->as.list.len < 6u || root->as.list.len > 8u ||
      !atom_is(root->as.list.items[0], "anh") ||
      !atom_is(root->as.list.items[1], "1")) {
    dual_err(err, errcap,
             "native interface must be (anh 1 (module ...) (abi ...) "
             "[(deps ...)] [(consts ...)] (types ...) (functions ...))");
    return ANL_ERR_FORMAT;
  }
  const anl_sexpr *mod = root->as.list.items[2];
  const anl_sexpr *abi = root->as.list.items[3];
  const anl_sexpr *deps = NULL;
  const anl_sexpr *consts = NULL;
  size_t sec_idx = 4u;
  if (sec_idx < root->as.list.len &&
      form_is(root->as.list.items[sec_idx], "deps")) {
    deps = root->as.list.items[sec_idx++];
  }
  if (sec_idx < root->as.list.len &&
      form_is(root->as.list.items[sec_idx], "consts")) {
    consts = root->as.list.items[sec_idx++];
  }
  if (root->as.list.len - sec_idx != 2u) {
    dual_err(err, errcap,
             "native interface sections must be module/abi/[(deps ...)]/"
             "[(consts ...)]/types/functions");
    return ANL_ERR_FORMAT;
  }
  const anl_sexpr *types = root->as.list.items[sec_idx];
  const anl_sexpr *fns = root->as.list.items[sec_idx + 1u];
  if (!form_is(mod, "module") || mod->as.list.len != 2u ||
      !atom_ident(mod->as.list.items[1], true)) {
    dual_err(err, errcap, "invalid module declaration in native interface");
    return ANL_ERR_FORMAT;
  }
  if (!form_is(abi, "abi") || !form_is(types, "types") ||
      !form_is(fns, "functions")) {
    dual_err(err, errcap,
             "native interface sections must be module/abi/types/functions");
    return ANL_ERR_FORMAT;
  }
  anl_dual_meta meta;
  memset(&meta, 0, sizeof meta);
  if (!parse_abi_section(arena, abi, &meta, err, errcap)) {
    return ANL_ERR_FORMAT;
  }
  const anl_sexpr *mod_atom = mod->as.list.items[1];
  char *module_id =
      dup_slice(arena, mod_atom->as.atom.data, mod_atom->as.atom.len);
  if (module_id == NULL) return ANL_ERR_OOM;
  if (deps != NULL &&
      !parse_deps_section(arena, deps, &meta, mod_atom->as.atom.data,
                          mod_atom->as.atom.len, err, errcap)) {
    return ANL_ERR_CHECK;
  }

  if (types->as.list.len - 1u > 4096u ||
      fns->as.list.len - 1u > 4096u ||
      (consts != NULL && consts->as.list.len - 1u > 4096u)) {
    dual_err(err, errcap, "native interface has too many declarations");
    return ANL_ERR_CHECK;
  }
  if (consts != NULL) {
    for (size_t i = 1; i < consts->as.list.len; ++i) {
      const anl_sexpr *c = consts->as.list.items[i];
      if (!validate_const_decl(c, err, errcap)) return ANL_ERR_CHECK;
      const anl_sexpr *nm = c->as.list.items[1];
      for (size_t j = 1; j < i; ++j) {
        const anl_sexpr *prev = consts->as.list.items[j];
        const anl_sexpr *pnm = prev->as.list.items[1];
        if (nm->as.atom.len == pnm->as.atom.len &&
            memcmp(nm->as.atom.data, pnm->as.atom.data, nm->as.atom.len) == 0) {
          dual_err(err, errcap,
                   "duplicate const %.*s in native interface",
                   (int)nm->as.atom.len, nm->as.atom.data);
          return ANL_ERR_CHECK;
        }
      }
    }
  }
  for (size_t i = 1; i < types->as.list.len; ++i) {
    if (!validate_type_decl(types->as.list.items[i])) {
      dual_err(err, errcap, "invalid type declaration in native interface");
      return ANL_ERR_FORMAT;
    }
  }
  for (size_t i = 1; i < fns->as.list.len; ++i) {
    if (!validate_fn_decl(fns->as.list.items[i])) {
      dual_err(err, errcap,
               "invalid function declaration in native interface");
      return ANL_ERR_FORMAT;
    }
  }
  const size_t fn_count = fns->as.list.len - 1u;
  if (fn_count > 0u) {
    meta.exports = (const char **)anl_arena_alloc(
        arena, fn_count * sizeof(const char *), _Alignof(const char *));
    if (meta.exports == NULL) return ANL_ERR_OOM;
    for (size_t i = 0; i < fn_count; ++i) {
      const anl_sexpr *fn = fns->as.list.items[i + 1u];
      const anl_sexpr *nm = fn->as.list.items[1];
      meta.exports[i] =
          dup_slice(arena, nm->as.atom.data, nm->as.atom.len);
      if (meta.exports[i] == NULL) return ANL_ERR_OOM;
      for (size_t j = 0; j < i; ++j) {
        if (strcmp(meta.exports[j], meta.exports[i]) == 0) {
          dual_err(err, errcap, "duplicate export %s in native interface",
                   meta.exports[i]);
          return ANL_ERR_CHECK;
        }
      }
    }
  }
  meta.module_id = module_id;
  meta.export_count = fn_count;

  /*
   * The contract hash covers the canonical legacy interface body, i.e. this
   * file with the exact "  (abi ...)\n" line removed.
   */
  size_t abi_start = abi->span.start;
  size_t abi_end = abi->span.end;
  if (abi_start < 3u || abi_start - 3u >= len || abi_end >= len ||
      text[abi_start - 3u] != '\n' || text[abi_start - 2u] != ' ' ||
      text[abi_start - 1u] != ' ' || text[abi_end] != '\n') {
    dual_err(err, errcap, "malformed (abi ...) placement in native interface");
    return ANL_ERR_FORMAT;
  }
  anl_buf body;
  anl_buf_init(&body);
  bool body_ok =
      anl_buf_append(&body, text, abi_start - 2u) &&
      anl_buf_append(&body, text + abi_end + 1u, len - (abi_end + 1u));
  if (!body_ok) {
    anl_buf_free(&body);
    return ANL_ERR_OOM;
  }
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  if (body.len > 0u) anl_sha256_update(&ctx, body.data, body.len);
  char computed[65];
  anl_sha256_final_hex(&ctx, computed);
  anl_buf_free(&body);
  if (!hex_equal(computed, meta.contract_hash)) {
    dual_err(err, errcap,
             "contract hash mismatch: interface declares %s, body hashes "
             "to %s",
             meta.contract_hash, computed);
    return ANL_ERR_CHECK;
  }
  out->module_id = module_id;
  out->meta = meta;
  out->deps = deps;
  out->consts = consts;
  out->types = types;
  out->functions = fns;
  return ANL_OK;
}

static bool exports_contain(const anl_dual_meta *m, const char *name) {
  for (size_t i = 0; i < m->export_count; ++i) {
    if (m->exports[i] != NULL && strcmp(m->exports[i], name) == 0) return true;
  }
  return false;
}

anl_status anl_dual_meta_match(const anl_dual_meta *iface,
                               const anl_dual_meta *bin, char *err,
                               size_t errcap) {
  if (iface == NULL || bin == NULL) return ANL_ERR_INVALID_ARGUMENT;
  if (iface->module_id == NULL || bin->module_id == NULL ||
      strcmp(iface->module_id, bin->module_id) != 0) {
    dual_err(err, errcap, "module id mismatch: interface %s, object %s",
             iface->module_id != NULL ? iface->module_id : "<missing>",
             bin->module_id != NULL ? bin->module_id : "<missing>");
    return ANL_ERR_CHECK;
  }
  if (!hex_equal(iface->contract_hash, bin->contract_hash)) {
    dual_err(err, errcap,
             "contract hash mismatch: interface %s, object %s",
             iface->contract_hash != NULL ? iface->contract_hash : "<missing>",
             bin->contract_hash != NULL ? bin->contract_hash : "<missing>");
    return ANL_ERR_CHECK;
  }
  if (!hex_equal(iface->codegen_hash, bin->codegen_hash)) {
    dual_err(err, errcap, "codegen hash mismatch: interface %s, object %s",
             iface->codegen_hash != NULL ? iface->codegen_hash : "<missing>",
             bin->codegen_hash != NULL ? bin->codegen_hash : "<missing>");
    return ANL_ERR_CHECK;
  }
  if (iface->export_count != bin->export_count) {
    dual_err(err, errcap,
             "export set mismatch: interface has %zu exports, object has %zu",
             iface->export_count, bin->export_count);
    return ANL_ERR_CHECK;
  }
  for (size_t i = 0; i < iface->export_count; ++i) {
    if (iface->exports[i] == NULL ||
        !exports_contain(bin, iface->exports[i])) {
      dual_err(err, errcap, "export %s declared by interface is missing from "
                            "object metadata",
               iface->exports[i] != NULL ? iface->exports[i] : "<null>");
      return ANL_ERR_CHECK;
    }
  }
  for (size_t i = 0; i < bin->export_count; ++i) {
    if (bin->exports[i] == NULL ||
        !exports_contain(iface, bin->exports[i])) {
      dual_err(err, errcap, "export %s in object metadata is not declared by "
                            "interface",
               bin->exports[i] != NULL ? bin->exports[i] : "<null>");
      return ANL_ERR_CHECK;
    }
  }
  size_t ideps = iface->dep_count;
  size_t bdeps = bin->dep_count;
  if (ideps != bdeps) {
    dual_err(err, errcap,
             "dependency set mismatch: interface has %zu dependencies, "
             "object has %zu", ideps, bdeps);
    return ANL_ERR_CHECK;
  }
  for (size_t i = 0; i < ideps; ++i) {
    const anl_dual_dep *id = &iface->deps[i];
    const anl_dual_dep *match = NULL;
    for (size_t j = 0; j < bdeps; ++j) {
      if (strcmp(bin->deps[j].module_id, id->module_id) == 0) {
        match = &bin->deps[j];
        break;
      }
    }
    if (match == NULL) {
      dual_err(err, errcap,
               "dependency %s declared by interface is missing from object "
               "metadata", id->module_id);
      return ANL_ERR_CHECK;
    }
    if (!hex_equal(match->contract_hash, id->contract_hash) ||
        !hex_equal(match->codegen_hash, id->codegen_hash)) {
      dual_err(err, errcap,
               "dependency %s mismatch: interface contract %s codegen %s, "
               "object contract %s codegen %s", id->module_id,
               id->contract_hash, id->codegen_hash,
               match->contract_hash != NULL ? match->contract_hash : "<missing>",
               match->codegen_hash != NULL ? match->codegen_hash : "<missing>");
      return ANL_ERR_CHECK;
    }
  }
  return ANL_OK;
}

static bool read_le16(const unsigned char *p, uint16_t *out) {
  *out = (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
  return true;
}

static bool read_le32(const unsigned char *p, uint32_t *out) {
  *out = (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
         ((uint32_t)p[3] << 24);
  return true;
}

static bool read_le64(const unsigned char *p, uint64_t *out) {
  uint64_t v = 0;
  for (size_t i = 0; i < 8u; ++i) {
    v |= ((uint64_t)p[i]) << (8u * i);
  }
  *out = v;
  return true;
}

static bool range_ok(size_t len, uint64_t off, uint64_t size) {
  if (off > (uint64_t)len) return false;
  if (size > (uint64_t)len - off) return false;
  return true;
}

static anl_status parse_elf_meta(anl_arena *arena, const unsigned char *data,
                                 size_t len, anl_dual_meta *out, bool *found,
                                 char *err, size_t errcap) {
  *found = false;
  if (len < 64u) {
    dual_err(err, errcap, "truncated ELF header");
    return ANL_ERR_FORMAT;
  }
  if (memcmp(data, "\177ELF", 4u) != 0) {
    dual_err(err, errcap, "not an ELF object");
    return ANL_ERR_FORMAT;
  }
  if (data[4] != 2u || data[5] != 1u || data[6] != 1u) {
    dual_err(err, errcap, "only little-endian ELF64 objects are supported");
    return ANL_ERR_FORMAT;
  }
  uint16_t e_type = 0;
  read_le16(data + 16, &e_type);
  if (e_type != 1u && e_type != 3u) {
    dual_err(err, errcap,
             "only ELF relocatable objects and shared libraries are supported");
    return ANL_ERR_FORMAT;
  }
  uint64_t shoff = 0;
  uint16_t shentsize = 0, shnum = 0, shstrndx = 0;
  read_le64(data + 40, &shoff);
  read_le16(data + 58, &shentsize);
  read_le16(data + 60, &shnum);
  read_le16(data + 62, &shstrndx);
  if (shnum == 0u) {
    dual_err(err, errcap, "ELF object has no section table");
    return ANL_ERR_FORMAT;
  }
  if (shentsize < 64u ||
      !range_ok(len, shoff, (uint64_t)shentsize * (uint64_t)shnum)) {
    dual_err(err, errcap, "invalid ELF section table");
    return ANL_ERR_FORMAT;
  }
  if (shstrndx >= shnum) {
    dual_err(err, errcap, "invalid ELF section name table index");
    return ANL_ERR_FORMAT;
  }
  const unsigned char *sh0 =
      data + (size_t)shoff + (size_t)shstrndx * (size_t)shentsize;
  uint64_t str_off = 0, str_size = 0;
  read_le64(sh0 + 24, &str_off);
  read_le64(sh0 + 32, &str_size);
  if (!range_ok(len, str_off, str_size)) {
    dual_err(err, errcap, "invalid ELF section name table bounds");
    return ANL_ERR_FORMAT;
  }
  const char *shstr = (const char *)(data + (size_t)str_off);
  size_t shstr_size = (size_t)str_size;
  const unsigned char *meta_section = NULL;
  size_t meta_size = 0;
  bool have_meta = false;
  for (size_t i = 0; i < (size_t)shnum; ++i) {
    const unsigned char *sh =
        data + (size_t)shoff + i * (size_t)shentsize;
    uint32_t name_off = 0;
    read_le32(sh + 0, &name_off);
    if ((size_t)name_off >= shstr_size) continue;
    const char *nm = shstr + name_off;
    size_t maxn = shstr_size - (size_t)name_off;
    const char *nul = (const char *)memchr(nm, '\0', maxn);
    if (nul == NULL) continue;
    size_t nlen = (size_t)(nul - nm);
    if (nlen != 8u || memcmp(nm, ".anlmeta", 8u) != 0) continue;
    if (have_meta) {
      dual_err(err, errcap, "object has multiple .anlmeta sections");
      return ANL_ERR_FORMAT;
    }
    uint32_t sh_type = 0;
    read_le32(sh + 4, &sh_type);
    if (sh_type == 8u) { /* SHT_NOBITS */
      dual_err(err, errcap, ".anlmeta section has no file contents");
      return ANL_ERR_FORMAT;
    }
    uint64_t off = 0, size = 0;
    read_le64(sh + 24, &off);
    read_le64(sh + 32, &size);
    if (size > ((size_t)1u << 20) || !range_ok(len, off, size)) {
      dual_err(err, errcap, "invalid .anlmeta section bounds");
      return ANL_ERR_FORMAT;
    }
    meta_section = data + (size_t)off;
    meta_size = (size_t)size;
    have_meta = true;
  }
  if (!have_meta) {
    *found = false;
    return ANL_OK;
  }
  *found = true;
  return anl_dual_meta_parse(arena, (const char *)meta_section, meta_size, out,
                             err, errcap);
}

static size_t ar_member_size(const unsigned char *hdr, bool *ok) {
  char tmp[11];
  memcpy(tmp, hdr + 48, 10u);
  tmp[10] = '\0';
  size_t v = 0;
  bool any = false;
  for (size_t i = 0; i < 10u; ++i) {
    char c = tmp[i];
    if (c == ' ') {
      if (!any) continue;
      break;
    }
    if (c < '0' || c > '9') return 0;
    any = true;
    if (v > ((size_t)-1 - 9u) / 10u) return 0;
    v = v * 10u + (size_t)(c - '0');
  }
  if (!any) return 0;
  *ok = true;
  return v;
}

static anl_status parse_ar_meta(anl_arena *arena, const unsigned char *data,
                                size_t len, anl_dual_meta *out, char *err,
                                size_t errcap) {
  if (len < 8u || memcmp(data, "!<arch>\n", 8u) != 0) {
    dual_err(err, errcap, "not an ar archive");
    return ANL_ERR_FORMAT;
  }
  size_t pos = 8u;
  bool have = false;
  anl_dual_meta found_meta;
  memset(&found_meta, 0, sizeof found_meta);
  while (pos < len) {
    if (len - pos < 60u) {
      dual_err(err, errcap, "truncated ar member header");
      return ANL_ERR_FORMAT;
    }
    const unsigned char *hdr = data + pos;
    bool size_ok = false;
    size_t msize = ar_member_size(hdr, &size_ok);
    if (!size_ok) {
      dual_err(err, errcap, "invalid ar member size");
      return ANL_ERR_FORMAT;
    }
    size_t body = pos + 60u;
    if (!range_ok(len, (uint64_t)body, (uint64_t)msize)) {
      dual_err(err, errcap, "truncated ar member");
      return ANL_ERR_FORMAT;
    }
    if (msize >= 4u && memcmp(data + body, "\177ELF", 4u) == 0) {
      anl_dual_meta tmp;
      memset(&tmp, 0, sizeof tmp);
      bool got = false;
      char sub_err[256];
      sub_err[0] = '\0';
      anl_status est =
          parse_elf_meta(arena, data + body, msize, &tmp, &got, sub_err,
                         sizeof sub_err);
      if (est != ANL_OK) {
        dual_err(err, errcap, "invalid ar member metadata: %s", sub_err);
        return est;
      }
      if (got) {
        if (have) {
          dual_err(err, errcap,
                   "archive contains more than one .anlmeta object");
          return ANL_ERR_FORMAT;
        }
        have = true;
        found_meta = tmp;
      }
    }
    size_t advance = msize + (msize & 1u);
    if (advance > len - body) {
      dual_err(err, errcap, "truncated ar member padding");
      return ANL_ERR_FORMAT;
    }
    pos = body + advance;
  }
  if (!have) {
    dual_err(err, errcap, "archive contains no .anlmeta section");
    return ANL_ERR_FORMAT;
  }
  *out = found_meta;
  return ANL_OK;
}

static anl_status read_file_bounded(const char *path, anl_buf *out, char *err,
                                    size_t errcap) {
  FILE *f = fopen(path, "rb");
  if (f == NULL) {
    dual_err(err, errcap, "cannot read '%s'", path);
    return ANL_ERR_IO;
  }
  unsigned char chunk[8192];
  anl_status st = ANL_OK;
  for (;;) {
    size_t n = fread(chunk, 1, sizeof chunk, f);
    if (n > 0u) {
      if (out->len > ((size_t)256u << 20) - n ||
          !anl_buf_append(out, chunk, n)) {
        dual_err(err, errcap, "file too large or out of memory");
        st = ANL_ERR_OOM;
        break;
      }
    }
    if (n < sizeof chunk) {
      if (ferror(f) != 0) {
        dual_err(err, errcap, "cannot read '%s'", path);
        st = ANL_ERR_IO;
      }
      break;
    }
  }
  if (fclose(f) != 0 && st == ANL_OK) {
    dual_err(err, errcap, "cannot close '%s'", path);
    st = ANL_ERR_IO;
  }
  return st;
}

anl_status anl_dual_parse_object_meta(anl_arena *arena,
                                      const unsigned char *data, size_t len,
                                      anl_dual_meta *out, char *err,
                                      size_t errcap) {
  if (arena == NULL || data == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  memset(out, 0, sizeof *out);
  if (len < 4u || memcmp(data, "\177ELF", 4u) != 0) {
    dual_err(err, errcap, "object is not an ELF object");
    return ANL_ERR_FORMAT;
  }
  bool found = false;
  char sub_err[256];
  sub_err[0] = '\0';
  anl_status st =
      parse_elf_meta(arena, data, len, out, &found, sub_err, sizeof sub_err);
  if (st != ANL_OK) {
    dual_err(err, errcap, "%s", sub_err[0] != '\0' ? sub_err : "invalid ELF object");
    return st;
  }
  if (!found) {
    dual_err(err, errcap, "object has no .anlmeta section");
    return ANL_ERR_FORMAT;
  }
  return ANL_OK;
}

anl_status anl_dual_read_object_meta(anl_arena *arena, const char *path,
                                     anl_dual_meta *out, char *err,
                                     size_t errcap) {
  if (arena == NULL || path == NULL || out == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  memset(out, 0, sizeof *out);
  anl_buf file;
  anl_buf_init(&file);
  anl_status st = read_file_bounded(path, &file, err, errcap);
  if (st != ANL_OK) {
    anl_buf_free(&file);
    return st;
  }
  const unsigned char *data =
      file.data != NULL ? (const unsigned char *)file.data : NULL;
  size_t len = file.len;
  if (data != NULL && len >= 8u && memcmp(data, "!<arch>\n", 8u) == 0) {
    if (anl_anla_has_manifest(data, len)) {
      anl_anla_info arch_info;
      char arch_err[512];
      arch_err[0] = '\0';
      anl_status ast = anl_anla_verify_bytes(arena, data, len, &arch_info,
                                             arch_err, sizeof arch_err);
      if (ast != ANL_OK) {
        dual_err(err, errcap, "invalid .anla archive: %s",
                 arch_err[0] != '\0' ? arch_err : anl_status_name(ast));
        st = ast;
        goto done;
      }
    }
    st = parse_ar_meta(arena, data, len, out, err, errcap);
  } else if (data != NULL && len >= 4u &&
             memcmp(data, "\177ELF", 4u) == 0) {
    bool found = false;
    char sub_err[256];
    sub_err[0] = '\0';
    st = parse_elf_meta(arena, data, len, out, &found, sub_err,
                        sizeof sub_err);
    if (st == ANL_OK && !found) {
      dual_err(err, errcap, "object has no .anlmeta section");
      st = ANL_ERR_FORMAT;
    } else if (st != ANL_OK && found) {
      dual_err(err, errcap, "%s", sub_err);
    }
  } else {
    dual_err(err, errcap, "unsupported binary module format for '%s'", path);
    st = ANL_ERR_FORMAT;
  }
done:
  anl_buf_free(&file);
  return st;
}
