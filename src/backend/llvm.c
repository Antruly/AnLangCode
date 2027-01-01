#include "anlangc/backend.h"
#include "anlangc/dual_abi.h"
#include "anlangc/layout.h"
#include "anlangc/sexpr.h"
#include "anlangc/ffi.h"
#include "anlangc/trap.h"

#include <limits.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DBG_MAX_FILES 32u
#define ANL_LLVM_MAX_DECLS 1024u

typedef struct bfnref_name {
  const anl_sexpr *name;
  struct bfnref_name *next;
} bfnref_name;

#define ANL_DROP_MAX 256u
typedef struct bdrop_entry {
  char *key;
  char *name;
  int state; /* 0 = free, 1 = generating, 2 = done */
} bdrop_entry;

typedef struct bctx {
  anl_arena *arena;
  anl_diag_list *diags;
  const anl_core_module *module;
  const anl_ffi_env *ffi;
  bfnref_name *fnref_names;
  anl_buf globals;
  anl_buf declares;
  anl_buf drop_defs;
  bdrop_entry drops[ANL_DROP_MAX];
  size_t drop_count;
  anl_buf dyn_defs;
  char *vtable_symbols[128];
  size_t vtable_count;
  anl_buf method_defs;
  bool has_method_values;
  char *fnval_keys[256];
  char *fnval_names[256];
  size_t fnval_count;
  size_t method_thunk_counter;
  size_t method_drop_counter;
  char *decl_names[ANL_LLVM_MAX_DECLS];
  size_t decl_count;
  size_t str_counter;
  bool need_str_join;
  bool need_str_replace;
  bool need_str_eqfast;
  bool need_slice_ops;
  bool need_str_repeat;
  bool need_str_trim;
  bool need_str_extra;
  bool need_file_io;
  bool need_args_env;
  bool need_vec;
  bool need_bytes;
  bool need_bytes_borrow;
  bool need_time;
  bool need_process;
  bool need_process_ext;
  bool need_bit_ops;
  bool need_simd;
  bool need_simd_shuffle_scalar;
  bool simd_ssse3;
  bool simd_avx2;
  bool need_json;
  bool need_zlib;
  bool need_crypto;
  bool need_backend;
  bool need_net;
  bool need_fs;
  bool need_os;
  bool need_thread;
  bool need_str_concat;
  bool failed;
  bool oom;
  const anl_llvm_debug *dbg;
  const anl_llvm_native_config *native;
  anl_llvm_target target;
  size_t next_md;
  anl_buf dbg_md;
  size_t file_md;
  size_t cu_md;
  size_t flag1_md;
  size_t flag2_md;
  const char *dbg_file_paths[DBG_MAX_FILES];
  size_t dbg_file_mds[DBG_MAX_FILES];
  size_t dbg_file_count;
} bctx;

typedef struct blocal {
  const anl_sexpr *name;
  const anl_sexpr *type;
  const anl_sexpr *decl;
  char *lltype;
  char *slot;
} blocal;

typedef struct bfn {
  bctx *b;
  const anl_sexpr *decl;
  const anl_sexpr *ret_type;
  anl_buf body;
  anl_buf scratch;
  size_t vcounter;
  blocal locals[256];
  size_t local_count;
  char *temp_type[2048];
  char *temp_value[2048];
  const anl_sexpr *temp_ctype[2048];
  const anl_sexpr *temp_deref[2048];
  const anl_sexpr *temp_payload[2048];
  const anl_sexpr *temp_payload_deref[2048];
  const anl_ffi_type_desc *temp_ffi_desc[2048];
  const anl_ffi_binding *temp_ffi_bind[2048];
  const anl_ffi_function *temp_ffi_fn[2048];
  char *temp_module_handle[2048];
  /* Direct SSA promotion of scalar locals */
  bool use_ssa;
  int ssa_slot[256];
  size_t ssa_count;
  size_t ssa_block_count;
  size_t ssa_block_idx;
  char *ssa_block_label[128];
  char *ssa_block_plabel[128];
  char *ssa_exit_label[128];
  char *cur_label;
  size_t ssa_pred_count[128];
  size_t ssa_preds[128][128];
  char *ssa_entry[128][64];
  char *ssa_exit[128][64];
  char *ssa_cur[64];
  bool ssa_phi_needed[128][64];
  char *ssa_phi_type[128][64];
  char *ssa_phi_name[128][64];
  bool ssa_fixed[64];
  char *ssa_fixed_val[64];
  bool is_main;
  size_t cc_label;
  const anl_sexpr *region_names[16];
  char *region_slots[16];
  size_t region_count;
  size_t sub_md;
  size_t sub_file_md;
  size_t local_var_md[256];
  size_t ssa_var_md[64];
  size_t fn_line;
  size_t fn_col;
  size_t cur_line;
  size_t cur_col;
  size_t cur_loc_md;
  size_t last_line;
  size_t last_col;
  size_t last_loc_md;
} bfn;

static bool is_list(const anl_sexpr *e) { return e && e->kind == ANL_SEXPR_LIST; }
static bool is_atom(const anl_sexpr *e) { return e && e->kind == ANL_SEXPR_ATOM; }
static bool atom_eq(const anl_sexpr *e, const char *t) {
  size_t n = strlen(t);
  return is_atom(e) && e->as.atom.len == n && memcmp(e->as.atom.data, t, n) == 0;
}
static bool is_ident_atom(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len == 0u) return false;
  for (size_t i = 0; i < e->as.atom.len; ++i) {
    const char c = e->as.atom.data[i];
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
          (c >= '0' && c <= '9') || c == '_')) {
      return false;
    }
  }
  return true;
}
static const anl_sexpr *btype_atom(const char *s) {
  static anl_sexpr atoms[16];
  static size_t count = 0;
  for (size_t i = 0; i < count; ++i)
    if (strcmp(atoms[i].as.atom.data, s) == 0) return &atoms[i];
  if (count >= 16) return NULL;
  anl_sexpr *a = &atoms[count++];
  a->kind = ANL_SEXPR_ATOM;
  a->as.atom.data = s;
  a->as.atom.len = strlen(s);
  return a;
}
static int coro_type_code_ll(const anl_sexpr *t) {
  if (!is_atom(t)) return -1;
  if (atom_eq(t, "i8")) return 0;
  if (atom_eq(t, "u8")) return 1;
  if (atom_eq(t, "bool")) return 2;
  if (atom_eq(t, "i16")) return 3;
  if (atom_eq(t, "u16")) return 4;
  if (atom_eq(t, "i32")) return 5;
  if (atom_eq(t, "u32")) return 6;
  if (atom_eq(t, "i64")) return 7;
  if (atom_eq(t, "u64")) return 8;
  if (atom_eq(t, "f32")) return 9;
  if (atom_eq(t, "f64")) return 10;
  if (atom_eq(t, "string")) return 11;
  return -1;
}
static bool form_is(const anl_sexpr *e, const char *t) {
  return is_list(e) && e->as.list.len > 0 && atom_eq(e->as.list.items[0], t);
}
static char *afmt(bctx *b, const char *fmt, ...) {
  char tmp[1024];
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(tmp, sizeof(tmp), fmt, ap);
  va_end(ap);
  if (n < 0 || (size_t)n >= sizeof(tmp)) { b->oom = true; return NULL; }
  char *s = (char *)anl_arena_alloc(b->arena, (size_t)n + 1u, 1);
  if (!s) { b->oom = true; return NULL; }
  memcpy(s, tmp, (size_t)n + 1u);
  return s;
}
static bool bfail(bctx *b, const anl_sexpr *at, const char *msg) {
  if (!b->failed && b->diags) {
    anl_diag d = {.code = ANL_DIAG_UNSUPPORTED, .rule = "LLVM",
                 .node = (size_t)-1,
                 .span = at ? at->span : (anl_span){0, 0}, .message = msg};
    anl_diag_list_push(b->diags, d);
  }
  b->failed = true;
  return false;
}
static void em(bfn *f, const char *fmt, ...) {
  char tmp[1024];
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(tmp, sizeof(tmp), fmt, ap);
  va_end(ap);
  if (n < 0 || (size_t)n >= sizeof(tmp)) { f->b->oom = true; return; }
  if (!anl_buf_append(&f->body, tmp, (size_t)n)) { f->b->oom = true; return; }
  if (n >= 2 && tmp[0] != ' ' && tmp[n - 1] == ':') {
    /* Track the physical block currently being emitted: expression
       lowering (e.g. unchecked primitives) may split a Core block into
       internal blocks and continue in a join block. */
    f->cur_label = afmt(f->b, "%%%.*s", n - 1, tmp);
  }
  if (f->b->dbg != NULL && f->sub_md != 0 && f->cur_loc_md != 0 &&
      n >= 2 && tmp[0] == ' ' && tmp[1] == ' ') {
    char suffix[64];
    int m = snprintf(suffix, sizeof(suffix), ", !dbg !%zu", f->cur_loc_md);
    if (m > 0 && (size_t)m < sizeof(suffix) &&
        !anl_buf_append(&f->body, suffix, (size_t)m)) {
      f->b->oom = true;
      return;
    }
  }
  if (!anl_buf_append_byte(&f->body, '\n')) f->b->oom = true;
}
static char *new_val(bfn *f) { return afmt(f->b, "%%v%zu", f->vcounter++); }

static const anl_sexpr *find_fn_decl(bctx *b, const anl_sexpr *name, bool *import) {
  const anl_sexpr *lists[2] = {b->module->functions, b->module->imports};
  for (int k = 0; k < 2; ++k) {
    const anl_sexpr *l = lists[k];
    if (!is_list(l)) continue;
    for (size_t i = 1; i < l->as.list.len; ++i) {
      const anl_sexpr *fn = l->as.list.items[i];
      if (form_is(fn, "fn") && fn->as.list.len >= 2 &&
          is_atom(fn->as.list.items[1]) &&
          fn->as.list.items[1]->as.atom.len == name->as.atom.len &&
          memcmp(fn->as.list.items[1]->as.atom.data, name->as.atom.data,
                 name->as.atom.len) == 0) {
        if (import) *import = (k == 1);
        return fn;
      }
    }
  }
  return NULL;
}
static const anl_sexpr *fn_part(const anl_sexpr *fn, const char *head) {
  for (size_t i = 2; i < fn->as.list.len; ++i)
    if (form_is(fn->as.list.items[i], head)) return fn->as.list.items[i];
  return NULL;
}
static bool native_fn_exported(bctx *b, const anl_sexpr *name) {
  if (b->native == NULL || b->native->module_id == NULL || !is_atom(name))
    return false;
  for (size_t i = 0; i < b->native->export_count; ++i) {
    const char *ex = b->native->exports != NULL ? b->native->exports[i] : NULL;
    if (ex == NULL) continue;
    size_t elen = strlen(ex);
    if (elen == name->as.atom.len &&
        memcmp(ex, name->as.atom.data, elen) == 0) {
      return true;
    }
  }
  return false;
}
static const char *fn_ll_symbol(bctx *b, const anl_sexpr *name,
                                size_t *out_len) {
  if (native_fn_exported(b, name)) {
    size_t n = 0;
    char *sym = anl_dual_symbol_name(
        b->arena, b->native->module_id, b->native->module_id_len,
        name->as.atom.data, name->as.atom.len, &n);
    if (sym == NULL) {
      b->oom = true;
      *out_len = 0;
      return NULL;
    }
    *out_len = n;
    return sym;
  }
  *out_len = name->as.atom.len;
  return name->as.atom.data;
}
static void scan_fnrefs(bctx *b, const anl_sexpr *e) {
  if (!is_list(e) || e->as.list.len == 0) return;
  const anl_sexpr *h = e->as.list.items[0];
  if (is_atom(h) && atom_eq(h, "fnref") && e->as.list.len == 2 &&
      is_atom(e->as.list.items[1])) {
    bfnref_name *entry = (bfnref_name *)anl_arena_alloc(
        b->arena, sizeof(bfnref_name), _Alignof(bfnref_name));
    if (entry == NULL) { b->oom = true; return; }
    entry->name = e->as.list.items[1];
    entry->next = b->fnref_names;
    b->fnref_names = entry;
  }
  for (size_t i = 1; i < e->as.list.len; ++i)
    scan_fnrefs(b, e->as.list.items[i]);
}
static void scan_method_values(const anl_sexpr *e, bool *found) {
  if (*found || !is_list(e) || e->as.list.len == 0) return;
  const anl_sexpr *h = e->as.list.items[0];
  if (is_atom(h) &&
      (atom_eq(h, "method.make.concrete") || atom_eq(h, "method.make.dyn"))) {
    *found = true;
    return;
  }
  for (size_t i = 1; i < e->as.list.len; ++i) {
    scan_method_values(e->as.list.items[i], found);
    if (*found) return;
  }
}
static void scan_thread_ops(const anl_sexpr *e, bool *found) {
  if (*found || !is_list(e) || e->as.list.len == 0) return;
  const anl_sexpr *h = e->as.list.items[0];
  if (is_atom(h) &&
      (atom_eq(h, "thread.spawn") || atom_eq(h, "thread.join"))) {
    *found = true;
    return;
  }
  for (size_t i = 1; i < e->as.list.len; ++i) {
    scan_thread_ops(e->as.list.items[i], found);
    if (*found) return;
  }
}
static bool fn_name_address_taken(bctx *b, const anl_sexpr *name) {
  if (!is_atom(name)) return false;
  for (const bfnref_name *e = b->fnref_names; e != NULL; e = e->next) {
    if (is_atom(e->name) && e->name->as.atom.len == name->as.atom.len &&
        memcmp(e->name->as.atom.data, name->as.atom.data,
               name->as.atom.len) == 0)
      return true;
  }
  return false;
}
static anl_sexpr *b_sexpr_list(bctx *b, size_t count) {
  anl_sexpr *e = (anl_sexpr *)anl_arena_alloc(b->arena, sizeof(anl_sexpr),
                                              _Alignof(anl_sexpr));
  if (e == NULL) { b->oom = true; return NULL; }
  memset(e, 0, sizeof(*e));
  e->kind = ANL_SEXPR_LIST;
  e->as.list.len = count;
  if (count > 0) {
    e->as.list.items = (anl_sexpr **)anl_arena_alloc(
        b->arena, count * sizeof(anl_sexpr *), _Alignof(anl_sexpr *));
    if (e->as.list.items == NULL) { b->oom = true; return NULL; }
    memset(e->as.list.items, 0, count * sizeof(anl_sexpr *));
  }
  return e;
}
static anl_sexpr *b_sexpr_atom(bctx *b, const char *text, size_t len) {
  anl_sexpr *e = (anl_sexpr *)anl_arena_alloc(b->arena, sizeof(anl_sexpr),
                                              _Alignof(anl_sexpr));
  if (e == NULL) { b->oom = true; return NULL; }
  memset(e, 0, sizeof(*e));
  e->kind = ANL_SEXPR_ATOM;
  e->as.atom.data = text;
  e->as.atom.len = len;
  return e;
}
/* Build the Core function type corresponding to a function declaration. */
static const anl_sexpr *fn_type_expr(bctx *b, const anl_sexpr *decl) {
  const anl_sexpr *params = fn_part(decl, "params");
  const anl_sexpr *ret = fn_part(decl, "ret");
  const anl_sexpr *effects = fn_part(decl, "effects");
  if (!is_list(params) || !is_list(ret) || ret->as.list.len != 2 ||
      !is_list(effects)) {
    bfail(b, decl, "malformed function signature");
    return NULL;
  }
  const size_t param_count = params->as.list.len - 1u;
  anl_sexpr *params_ty = b_sexpr_list(b, param_count + 1u);
  if (params_ty == NULL) return NULL;
  params_ty->as.list.items[0] = (anl_sexpr *)params->as.list.items[0];
  for (size_t i = 0; i < param_count; ++i) {
    const anl_sexpr *param = params->as.list.items[i + 1u];
    if (!is_list(param) || param->as.list.len != 2) {
      bfail(b, param, "malformed function parameter");
      return NULL;
    }
    params_ty->as.list.items[i + 1u] = (anl_sexpr *)param->as.list.items[1];
  }
  anl_sexpr *fn_atom = b_sexpr_atom(b, "fn", 2);
  anl_sexpr *fn_form = b_sexpr_list(b, 4);
  if (fn_atom == NULL || fn_form == NULL) return NULL;
  fn_form->as.list.items[0] = fn_atom;
  fn_form->as.list.items[1] = params_ty;
  fn_form->as.list.items[2] = (anl_sexpr *)ret;
  fn_form->as.list.items[3] = (anl_sexpr *)effects;
  return fn_form;
}
static size_t dbg_line_at(const char *text, size_t len, size_t off) {
  size_t line = 1;
  if (text == NULL) return 1;
  if (off > len) off = len;
  for (size_t i = 0; i < off; ++i)
    if (text[i] == '\n') line += 1;
  return line;
}
static size_t dbg_col_at(const char *text, size_t len, size_t off) {
  if (text == NULL) return 1;
  if (off > len) off = len;
  size_t start = off;
  while (start > 0 && text[start - 1] != '\n') start -= 1;
  return off - start + 1;
}
static bool dbg_map_node(const anl_llvm_debug *d, const anl_sexpr *node,
                         size_t *line, size_t *col, const char **out_file) {
  if (d == NULL || node == NULL) return false;
  size_t off = node->span.start;
  size_t cline = dbg_line_at(d->core_text, d->core_len, off);
  if (d->map_entries != NULL && d->map_count > 0) {
    for (size_t i = 0; i < d->map_count; ++i) {
      if (d->map_entries[i].core_line == cline) {
        size_t soff = d->map_entries[i].src_start;
        if (d->origins != NULL && d->origin_count > 0) {
          size_t lo = 0, hi = d->origin_count;
          while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2u;
            if (d->origins[mid].out_end > soff) hi = mid;
            else lo = mid + 1u;
          }
          if (lo < d->origin_count) {
            *line = d->origins[lo].line != 0 ? d->origins[lo].line : 1;
            *col = d->origins[lo].col != 0 ? d->origins[lo].col : 1;
            if (out_file != NULL) *out_file = d->origins[lo].file;
            return true;
          }
        }
        *line = dbg_line_at(d->src_text, d->src_len, soff);
        *col = dbg_col_at(d->src_text, d->src_len, soff);
        if (out_file != NULL) *out_file = NULL;
        return true;
      }
    }
    return false;
  }
  *line = dbg_line_at(d->core_text, d->core_len, off);
  *col = dbg_col_at(d->core_text, d->core_len, off);
  if (out_file != NULL) *out_file = NULL;
  return true;
}
static bool dbg_fn_line(const anl_llvm_debug *d, const anl_sexpr *fn,
                        size_t *line, size_t *col, const char **out_file) {
  if (dbg_map_node(d, fn, line, col, out_file)) return true;
  const anl_sexpr *blocks = fn_part(fn, "blocks");
  if (is_list(blocks)) {
    for (size_t i = 1; i < blocks->as.list.len; ++i) {
      const anl_sexpr *blk = blocks->as.list.items[i];
      if (!is_list(blk)) continue;
      for (size_t j = 2; j < blk->as.list.len; ++j) {
        const anl_sexpr *op = blk->as.list.items[j];
        if (is_list(op) && dbg_map_node(d, op, line, col, out_file)) return true;
      }
    }
  }
  *line = 1;
  *col = 1;
  if (out_file != NULL) *out_file = NULL;
  return false;
}
static bool md_quote_buf(anl_buf *o, const char *s) {
  if (!anl_buf_append_byte(o, '"')) return false;
  for (const char *p = s != NULL ? s : ""; *p != '\0'; ++p) {
    if (*p == '"' || *p == '\\') {
      if (!anl_buf_append_byte(o, '\\')) return false;
    }
    if (!anl_buf_append_byte(o, (unsigned char)*p)) return false;
  }
  return anl_buf_append_byte(o, '"');
}
static bool dbg_md_line(bctx *b, const char *fmt, ...) {
  char tmp[2048];
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(tmp, sizeof(tmp), fmt, ap);
  va_end(ap);
  if (n < 0 || (size_t)n >= sizeof(tmp)) { b->oom = true; return false; }
  if (!anl_buf_append(&b->dbg_md, tmp, (size_t)n) ||
      !anl_buf_append_byte(&b->dbg_md, '\n')) {
    b->oom = true;
    return false;
  }
  return true;
}
static size_t dbg_difile(bctx *b, const char *path) {
  if (b == NULL || b->dbg == NULL) return 0;
  if (path == NULL || path[0] == '\0') return b->file_md;
  for (size_t i = 0; i < b->dbg_file_count; ++i)
    if (strcmp(b->dbg_file_paths[i], path) == 0) return b->dbg_file_mds[i];
  if (b->dbg_file_count >= DBG_MAX_FILES) return b->file_md;
  const char *slash = strrchr(path, '/');
  const char *base = slash != NULL ? slash + 1 : path;
  const char *dir = ".";
  if (slash != NULL) {
    if (slash == path) dir = "/";
    else {
      char *dirc = afmt(b, "%.*s", (int)(slash - path), path);
      if (dirc == NULL) return 0;
      dir = dirc;
    }
  }
  size_t id = b->next_md++;
  char tmp[64];
  int n = snprintf(tmp, sizeof(tmp), "!%zu = !DIFile(filename: ", id);
  if (n < 0 || (size_t)n >= sizeof(tmp)) { b->oom = true; return 0; }
  if (!anl_buf_append(&b->dbg_md, tmp, (size_t)n) ||
      !md_quote_buf(&b->dbg_md, base) ||
      !anl_buf_append(&b->dbg_md, ", directory: ", 13) ||
      !md_quote_buf(&b->dbg_md, dir) ||
      !anl_buf_append(&b->dbg_md, ")\n", 2)) {
    b->oom = true;
    return 0;
  }
  b->dbg_file_paths[b->dbg_file_count] = path;
  b->dbg_file_mds[b->dbg_file_count] = id;
  b->dbg_file_count += 1u;
  return id;
}
static size_t dbg_loc_id(bfn *f, size_t line, size_t col) {
  if (line == 0) line = 1;
  if (col == 0) col = 1;
  if (f->last_loc_md != 0 && f->last_line == line && f->last_col == col)
    return f->last_loc_md;
  bctx *b = f->b;
  size_t id = b->next_md++;
  dbg_md_line(b, "!%zu = !DILocation(line: %zu, column: %zu, scope: !%zu)",
              id, line, col, f->sub_md);
  f->last_loc_md = id;
  f->last_line = line;
  f->last_col = col;
  return id;
}
static void dbg_set_node(bfn *f, const anl_sexpr *node) {
  if (f->b->dbg == NULL || f->sub_md == 0 || node == NULL) return;
  size_t line = f->fn_line;
  size_t col = f->fn_col;
  if (!dbg_map_node(f->b->dbg, node, &line, &col, NULL)) {
    line = f->fn_line;
    col = f->fn_col;
  }
  f->cur_line = line;
  f->cur_col = col;
  f->cur_loc_md = dbg_loc_id(f, line, col);
}
static bool dbg_subprogram(bctx *b, size_t sub_md, const char *name,
                           const char *linkage_name, size_t line,
                           size_t types_md, size_t file_md) {
  char tmp[128];
  int n = snprintf(tmp, sizeof(tmp), "!%zu = distinct !DISubprogram(name: ",
                   sub_md);
  if (n < 0 || (size_t)n >= sizeof(tmp)) { b->oom = true; return false; }
  if (!anl_buf_append(&b->dbg_md, tmp, (size_t)n) ||
      !md_quote_buf(&b->dbg_md, name))
    { b->oom = true; return false; }
  if (linkage_name != NULL) {
    if (!anl_buf_append(&b->dbg_md, ", linkageName: ", 15) ||
        !md_quote_buf(&b->dbg_md, linkage_name)) {
      b->oom = true;
      return false;
    }
  }
  n = snprintf(tmp, sizeof(tmp),
               ", scope: !%zu, file: !%zu, line: %zu, type: !%zu, "
               "scopeLine: %zu, spFlags: DISPFlagDefinition, unit: !%zu)",
               file_md, file_md, line, types_md, line, b->cu_md);
  if (n > 0 && (size_t)n < sizeof(tmp)) {
    if (!anl_buf_append(&b->dbg_md, tmp, (size_t)n)) { b->oom = true; return false; }
  } else {
    b->oom = true;
    return false;
  }
  if (!anl_buf_append_byte(&b->dbg_md, '\n')) { b->oom = true; return false; }
  return true;
}
static bool dbg_tname_put(const anl_sexpr *t, anl_buf *o) {
  if (is_atom(t)) return anl_buf_append(o, t->as.atom.data, t->as.atom.len);
  if (!is_list(t) || t->as.list.len == 0) return anl_buf_append(o, "?", 1);
  if (!anl_buf_append_byte(o, '(')) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (i && !anl_buf_append_byte(o, ' ')) return false;
    if (!dbg_tname_put(t->as.list.items[i], o)) return false;
  }
  return anl_buf_append_byte(o, ')');
}
static bool int_bits(const anl_sexpr *t, unsigned *bits, bool *signed_);
static bool type_size_align(bctx *b, const anl_sexpr *t, size_t *sz, size_t *al);
static size_t dbg_type_md(bctx *b, const anl_sexpr *t, const char *llt) {
  if (b == NULL || b->dbg == NULL) return 0;
  anl_buf nb;
  anl_buf_init(&nb);
  if (!dbg_tname_put(t, &nb)) { anl_buf_free(&nb); b->oom = true; return 0; }
  char *name = afmt(b, "%.*s", (int)nb.len, nb.data ? (char *)nb.data : "");
  anl_buf_free(&nb);
  if (!name) { b->oom = true; return 0; }
  bool is_ptr = false;
  size_t size = 0;
  const char *enc = "DW_ATE_unsigned";
  unsigned bits = 0;
  bool sg = false;
  if (atom_eq(t, "bool")) { size = 8; enc = "DW_ATE_boolean"; }
  else if (atom_eq(t, "f32")) { size = 32; enc = "DW_ATE_float"; }
  else if (atom_eq(t, "f64")) { size = 64; enc = "DW_ATE_float"; }
  else if (atom_eq(t, "unit")) { size = 8; }
  else if (int_bits(t, &bits, &sg)) {
    size = bits;
    enc = sg ? "DW_ATE_signed" : "DW_ATE_unsigned";
  } else if (llt != NULL && strcmp(llt, "ptr") == 0) {
    is_ptr = true;
  } else if (atom_eq(t, "string")) {
    is_ptr = true;
  } else if (is_list(t) && t->as.list.len > 0 &&
             (atom_eq(t->as.list.items[0], "slice") ||
              atom_eq(t->as.list.items[0], "slice-mut"))) {
    is_ptr = true;
  }
  size_t id = b->next_md++;
  if (is_ptr) {
    size_t base = b->next_md++;
    if (!dbg_md_line(b, "!%zu = !DIBasicType(name: \"u8\", size: 8, encoding: DW_ATE_unsigned)", base) ||
        !dbg_md_line(b, "!%zu = !DIDerivedType(tag: DW_TAG_pointer_type, name: \"%s\", baseType: !%zu, size: 64)",
                     id, name, base))
      return 0;
    return id;
  }
  if (size == 0) {
    size_t sz = 8, al = 8;
    if (type_size_align(b, t, &sz, &al)) size = sz * 8u;
    if (size == 0) size = 64;
  }
  if (!dbg_md_line(b, "!%zu = !DIBasicType(name: \"%s\", size: %zu, encoding: %s)",
                   id, name, size, enc))
    return 0;
  return id;
}
static size_t dbg_local_md(bfn *f, size_t idx, size_t argno) {
  bctx *b = f->b;
  if (b == NULL || b->dbg == NULL) return 0;
  blocal *loc = &f->locals[idx];
  size_t line = f->fn_line;
  size_t col = f->fn_col;
  if (loc->decl != NULL &&
      !dbg_map_node(b->dbg, loc->decl, &line, &col, NULL)) {
    line = f->fn_line;
    col = f->fn_col;
  }
  if (line == 0) line = 1;
  const char *ns = loc->name->as.atom.data;
  size_t nl = loc->name->as.atom.len;
  if (nl > 0 && ns[0] == '$') { ns += 1; nl -= 1u; }
  char *name = afmt(b, "%.*s", (int)nl, ns);
  if (!name) { b->oom = true; return 0; }
  if (nl == 0) {
    name = afmt(b, "_var%zu", idx);
    if (!name) { b->oom = true; return 0; }
  }
  size_t tmd = dbg_type_md(b, loc->type, loc->lltype);
  if (tmd == 0) return 0;
  size_t id = b->next_md++;
  char argbuf[32];
  if (argno > 0) snprintf(argbuf, sizeof(argbuf), " arg: %zu,", argno);
  else argbuf[0] = '\0';
  if (!dbg_md_line(b,
          "!%zu = !DILocalVariable(name: \"%s\",%s scope: !%zu, file: !%zu, line: %zu, type: !%zu)",
          id, name, argbuf, f->sub_md, f->sub_file_md, line, tmd))
    return 0;
  return id;
}
static const anl_sexpr *find_struct_decl(bctx *b, const anl_sexpr *name) {
  const anl_sexpr *types = b->module->types;
  if (!is_list(types)) return NULL;
  for (size_t i = 1; i < types->as.list.len; ++i) {
    const anl_sexpr *t = types->as.list.items[i];
    if (form_is(t, "type") && t->as.list.len >= 3 &&
        atom_eq(t->as.list.items[1], "struct") &&
        is_atom(t->as.list.items[2]) &&
        t->as.list.items[2]->as.atom.len == name->as.atom.len &&
        memcmp(t->as.list.items[2]->as.atom.data, name->as.atom.data,
               name->as.atom.len) == 0)
      return t;
  }
  return NULL;
}
static bool int_bits(const anl_sexpr *t, unsigned *bits, bool *signed_);
static const anl_sexpr *find_enum_decl_ll(bctx *b, const anl_sexpr *name) {
  const anl_sexpr *types = b->module->types;
  if (!is_list(types) || !is_atom(name)) return NULL;
  for (size_t i = 1; i < types->as.list.len; ++i) {
    const anl_sexpr *t = types->as.list.items[i];
    if (form_is(t, "type") && t->as.list.len >= 3 && atom_eq(t->as.list.items[1], "enum") &&
        is_atom(t->as.list.items[2]) && t->as.list.items[2]->as.atom.len == name->as.atom.len &&
        memcmp(t->as.list.items[2]->as.atom.data, name->as.atom.data, name->as.atom.len) == 0)
      return t;
  }
  return NULL;
}
static size_t align_up_sz(size_t v, size_t a) { return a > 0 ? (v + a - 1u) / a * a : v; }
static bool type_size_align(bctx *b, const anl_sexpr *t, size_t *sz, size_t *al);
static bool enum_layout(bctx *b, const anl_sexpr *decl, size_t *payload_off,
                        size_t *payload_bytes, size_t *enum_align, size_t *total) {
  size_t max_payload = 0, max_align = 4;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *v = decl->as.list.items[i];
    if (!form_is(v, "variant")) continue;
    size_t off = 0;
    for (size_t j = 2; j < v->as.list.len; ++j) {
      const anl_sexpr *f = v->as.list.items[j];
      if (!form_is(f, "field") || f->as.list.len != 3) continue;
      size_t fs = 1, fa = 1;
      if (!type_size_align(b, f->as.list.items[2], &fs, &fa)) return false;
      off = align_up_sz(off, fa); off += fs;
      if (fa > max_align) max_align = fa;
    }
    if (off > max_payload) max_payload = off;
  }
  size_t po = align_up_sz(4, max_align);
  *payload_off = po; *payload_bytes = max_payload; *enum_align = max_align;
  *total = po + max_payload;
  return true;
}
static bool type_size_align(bctx *b, const anl_sexpr *t, size_t *sz, size_t *al) {
  size_t lsz = 0, lal = 0;
  if (anl_layout_storage_size_align(b->module->types, t, &lsz, &lal)) {
    *sz = lsz; *al = lal; return true;
  }
  if (atom_eq(t, "bool")) { *sz = 1; *al = 1; return true; }
  if (atom_eq(t, "unit")) { *sz = 1; *al = 1; return true; }
  if (atom_eq(t, "region-token")) { *sz = 8; *al = 8; return true; }
  if (atom_eq(t, "f32")) { *sz = 4; *al = 4; return true; }
  if (atom_eq(t, "f64")) { *sz = 8; *al = 8; return true; }
  if (atom_eq(t, "string")) { *sz = 16; *al = 8; return true; }
  if (atom_eq(t, "u8x16")) { *sz = 16; *al = 16; return true; }
  if (atom_eq(t, "u8x32")) { *sz = 32; *al = 32; return true; }
  unsigned bits = 0; bool sg = false;
  if (int_bits(t, &bits, &sg)) {
    size_t bsz = bits / 8u; if (bsz == 0) bsz = 1;
    *sz = bsz; *al = bsz; return true;
  }
  if (is_list(t) && t->as.list.len >= 1) {
    const anl_sexpr *h = t->as.list.items[0];
    if (atom_eq(h, "fn")) { *sz = 8; *al = 8; return true; }
    if (atom_eq(h, "closure") || atom_eq(h, "capture-env")) {
      *sz = 8; *al = 8; return true;
    }
    if (atom_eq(h, "dyn") && t->as.list.len == 2) {
      *sz = 16; *al = 8; return true;
    }
    if (atom_eq(h, "own") || atom_eq(h, "shared") || atom_eq(h, "ref") ||
        atom_eq(h, "ref-mut") || atom_eq(h, "ptr") || atom_eq(h, "ptr-mut")) {
      *sz = 8; *al = 8; return true;
    }
    if (atom_eq(h, "slice") || atom_eq(h, "slice-mut")) { *sz = 16; *al = 8; return true; }
    if (atom_eq(h, "array") && t->as.list.len == 3) {
      size_t es = 0, ea = 1;
      if (!type_size_align(b, t->as.list.items[1], &es, &ea)) return false;
      size_t n = (size_t)strtoul(t->as.list.items[2]->as.atom.data, NULL, 10);
      *sz = align_up_sz(es * n, ea); *al = ea; return true;
    }
    if (atom_eq(h, "result") && t->as.list.len == 2) {
      size_t es = 0, ea = 1;
      if (!type_size_align(b, t->as.list.items[1], &es, &ea)) return false;
      *sz = align_up_sz(1 + es, ea > 1 ? ea : 1);
      if (ea > 4) *sz = align_up_sz(1, ea) + es;
      *al = ea > 1 ? ea : 1; return true;
    }
  }
  if (is_atom(t)) {
    const anl_sexpr *sd = find_struct_decl(b, t);
    if (sd) {
      size_t off = 0, ma = 1;
      for (size_t i = 3; i < sd->as.list.len; ++i) {
        const anl_sexpr *f = sd->as.list.items[i];
        if (!form_is(f, "field") || f->as.list.len != 3) continue;
        size_t fs = 0, fa = 1;
        if (!type_size_align(b, f->as.list.items[2], &fs, &fa)) return false;
        off = align_up_sz(off, fa) + fs; if (fa > ma) ma = fa;
      }
      *sz = align_up_sz(off, ma); *al = ma; return true;
    }
    const anl_sexpr *ed = find_enum_decl_ll(b, t);
    if (ed) {
      size_t po = 0, pb = 0, ea = 1, tot = 0;
      if (!enum_layout(b, ed, &po, &pb, &ea, &tot)) return false;
      *sz = align_up_sz(tot, ea); *al = ea; return true;
    }
  }
  return false;
}

static bool find_enum_variant_ll(const anl_sexpr *decl, const anl_sexpr *name,
                                 size_t *idx, const anl_sexpr **out) {
  size_t k = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *v = decl->as.list.items[i];
    if (!form_is(v, "variant") || v->as.list.len < 2 || !is_atom(v->as.list.items[1])) continue;
    if (v->as.list.items[1]->as.atom.len == name->as.atom.len &&
        memcmp(v->as.list.items[1]->as.atom.data, name->as.atom.data, name->as.atom.len) == 0) {
      *idx = k; *out = v; return true;
    }
    k += 1;
  }
  return false;
}
static bool variant_field_layout(bctx *b, const anl_sexpr *v, const anl_sexpr *fname,
                                 size_t *off, const anl_sexpr **ftype) {
  size_t cur = 0;
  for (size_t j = 2; j < v->as.list.len; ++j) {
    const anl_sexpr *f = v->as.list.items[j];
    if (!form_is(f, "field") || f->as.list.len != 3) continue;
    size_t fs = 0, fa = 1;
    if (!type_size_align(b, f->as.list.items[2], &fs, &fa))
      return bfail(b, f, "unsupported enum field type");
    cur = align_up_sz(cur, fa);
    if (is_atom(f->as.list.items[1]) && f->as.list.items[1]->as.atom.len == fname->as.atom.len &&
        memcmp(f->as.list.items[1]->as.atom.data, fname->as.atom.data, fname->as.atom.len) == 0) {
      *off = cur; *ftype = f->as.list.items[2]; return true;
    }
    cur += fs;
  }
  return bfail(b, fname, "unknown enum field");
}

static bool struct_field(bctx *b, const anl_sexpr *decl, const anl_sexpr *fname,
                         size_t *out_idx, const anl_sexpr **out_type) {
  size_t idx = 0;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    const anl_sexpr *f = decl->as.list.items[i];
    if (!form_is(f, "field") || f->as.list.len != 3 || !is_atom(f->as.list.items[1]))
      continue;
    if (f->as.list.items[1]->as.atom.len == fname->as.atom.len &&
        memcmp(f->as.list.items[1]->as.atom.data, fname->as.atom.data,
               fname->as.atom.len) == 0) {
      *out_idx = idx;
      *out_type = f->as.list.items[2];
      return true;
    }
    idx += 1;
  }
  return bfail(b, fname, "unknown struct field");
}
static bool int_bits(const anl_sexpr *t, unsigned *bits, bool *signed_) {
  if (!is_atom(t) || t->as.atom.len < 2) return false;
  char c = t->as.atom.data[0];
  if (c != 'i' && c != 'u') return false;
  unsigned v = 0;
  for (size_t i = 1; i < t->as.atom.len; ++i) {
    char d = t->as.atom.data[i];
    if (d < '0' || d > '9') return false;
    v = v * 10u + (unsigned)(d - '0');
  }
  *bits = v;
  *signed_ = (c == 'i');
  return true;
}
static char *fmt_signed_limit(bctx *b, unsigned bits, bool max) {
  if (bits == 0 || bits > 64) return NULL;
  long long v;
  if (bits == 64) {
    v = max ? LLONG_MAX : LLONG_MIN;
  } else if (max) {
    v = (long long)((1ULL << (bits - 1u)) - 1u);
  } else {
    v = -(long long)(1ULL << (bits - 1u));
  }
  return afmt(b, "%lld", v);
}

static char *fmt_unsigned_max(bctx *b, unsigned bits) {
  if (bits == 0 || bits > 64) return NULL;
  unsigned long long v = bits == 64 ? ULLONG_MAX : ((1ULL << bits) - 1u);
  return afmt(b, "%llu", v);
}

static char *fmt_f64_bound(bctx *b, unsigned bits, bool upper, bool sgn) {
  if (bits == 0 || bits > 64) return NULL;
  double p = ldexp(1.0, (int)(sgn ? bits - 1u : bits));
  double v = upper ? p : (sgn ? -p : 0.0);
  char buf[64];
  int n = snprintf(buf, sizeof(buf), "%.17g", v);
  if (n <= 0 || (size_t)n >= sizeof(buf)) return NULL;
  bool has_dot = false;
  for (int i = 0; i < n; ++i) {
    if (buf[i] == '.' || buf[i] == 'e' || buf[i] == 'E') has_dot = true;
  }
  return has_dot ? afmt(b, "%s", buf) : afmt(b, "%s.0", buf);
}

static bool ffi_type_put(bctx *b, const anl_ffi_type *ft, anl_buf *o);

static bool tput(bctx *b, const anl_sexpr *t, anl_buf *o) {
  if (is_atom(t)) {
    if (atom_eq(t, "bool")) return anl_buf_append(o, "i1", 2);
    if (atom_eq(t, "unit")) return anl_buf_append(o, "i8", 2);
    if (atom_eq(t, "f32")) return anl_buf_append(o, "float", 5);
    if (atom_eq(t, "f64")) return anl_buf_append(o, "double", 6);
    if (atom_eq(t, "string")) return anl_buf_append(o, "{ ptr, i64 }", 12);
    if (atom_eq(t, "u8x16")) return anl_buf_append(o, "<16 x i8>", 9);
    if (atom_eq(t, "u8x32")) return anl_buf_append(o, "<32 x i8>", 9);
    if (atom_eq(t, "region-token")) return anl_buf_append(o, "ptr", 3);
    unsigned bits = 0; bool sg = false;
    if (int_bits(t, &bits, &sg)) {
      char tmp[32];
      int n = snprintf(tmp, sizeof(tmp), "i%u", bits);
      return anl_buf_append(o, tmp, (size_t)n);
    }
    const anl_sexpr *decl = find_struct_decl(b, t);
    if (decl) {
      if (!anl_buf_append(o, "%struct.", 8)) return false;
      return anl_buf_append(o, t->as.atom.data, t->as.atom.len);
    }
    const anl_sexpr *ed = find_enum_decl_ll(b, t);
    if (ed) {
      if (!anl_buf_append(o, "%enum.", 6)) return false;
      return anl_buf_append(o, t->as.atom.data, t->as.atom.len);
    }
    return bfail(b, t, "unknown type in LLVM backend");
  }
  if (!is_list(t) || t->as.list.len == 0) return bfail(b, t, "invalid type");
  const anl_sexpr *h = t->as.list.items[0];
  if (atom_eq(h, "assoc-type")) {
    return bfail(b, t,
                 "unresolved associated type projection in LLVM backend");
  }
  if (atom_eq(h, "array") && t->as.list.len == 3) {
    if (!anl_buf_append_byte(o, '[')) return false;
    if (!anl_buf_append(o, t->as.list.items[2]->as.atom.data,
                       t->as.list.items[2]->as.atom.len)) return false;
    if (!anl_buf_append(o, " x ", 3)) return false;
    if (!tput(b, t->as.list.items[1], o)) return false;
    return anl_buf_append_byte(o, ']');
  }
  if (atom_eq(h, "fn") && (t->as.list.len == 4 || t->as.list.len == 5))
    return anl_buf_append(o, "ptr", 3);
  if (atom_eq(h, "closure") || atom_eq(h, "capture-env"))
    return anl_buf_append(o, "ptr", 3);
  if (atom_eq(h, "dyn") && t->as.list.len == 2)
    return anl_buf_append(o, "{ ptr, ptr }", 12);
  if (atom_eq(h, "own") || atom_eq(h, "shared") || atom_eq(h, "ref") ||
      atom_eq(h, "ref-mut") || atom_eq(h, "ptr") || atom_eq(h, "ptr-mut"))
    return anl_buf_append(o, "ptr", 3);
  if (atom_eq(h, "slice") || atom_eq(h, "slice-mut"))
    return anl_buf_append(o, "{ ptr, i64 }", 12);
  if (atom_eq(h, "result") && t->as.list.len == 2) {
    if (!anl_buf_append(o, "{ i1, ", 6)) return false;
    if (!tput(b, t->as.list.items[1], o)) return false;
    return anl_buf_append(o, " }", 2);
  }
  if (atom_eq(h, "ffi") && t->as.list.len == 3 && b->ffi) {
    const anl_ffi_binding *binding = anl_ffi_find_binding(
        b->ffi, t->as.list.items[1]->as.atom.data,
        t->as.list.items[1]->as.atom.len);
    const anl_ffi_type_desc *desc = binding ? anl_ffi_find_type_desc(
        binding, t->as.list.items[2]->as.atom.data,
        t->as.list.items[2]->as.atom.len) : NULL;
    anl_ffi_type info;
    if (!desc || !anl_ffi_type_desc_info(desc, &info))
      return bfail(b, t, "unknown FFI aggregate type");
    return ffi_type_put(b, &info, o);
  }
  return bfail(b, t, "unsupported type in LLVM backend");
}
static char *lltype(bctx *b, const anl_sexpr *t) {
  anl_buf o;
  anl_buf_init(&o);
  if (!tput(b, t, &o)) { anl_buf_free(&o); return NULL; }
  char *s = afmt(b, "%.*s", (int)o.len, o.data ? (char *)o.data : "");
  anl_buf_free(&o);
  return s;
}
static blocal *find_local(bfn *f, const anl_sexpr *ref) {
  if (!is_atom(ref) || ref->as.atom.len < 2 || ref->as.atom.data[0] != '$')
    return NULL;
  const char *s = ref->as.atom.data + 1;
  size_t sl = ref->as.atom.len - 1u;
  for (size_t i = 0; i < f->local_count; ++i) {
    const anl_sexpr *n = f->locals[i].name;
    const char *ns = n->as.atom.data;
    size_t nl = n->as.atom.len;
    if (nl > 0 && ns[0] == '$') { ns += 1; nl -= 1u; }
    if (nl == sl && memcmp(ns, s, sl) == 0) return &f->locals[i];
  }
  return NULL;
}
static bool temp_index(const anl_sexpr *e, size_t *out) {
  if (!is_atom(e) || e->as.atom.len < 2 || e->as.atom.data[0] != '%') return false;
  size_t v = 0;
  for (size_t i = 1; i < e->as.atom.len; ++i) {
    char c = e->as.atom.data[i];
    if (c < '0' || c > '9') return false;
    v = v * 10u + (size_t)(c - '0');
  }
  if (v >= 2048u) return false;
  *out = v;
  return true;
}
static bool ssa_scalar_type(const anl_sexpr *t) {
  if (!is_atom(t)) return false;
  if (atom_eq(t, "unit") || atom_eq(t, "bool") ||
      atom_eq(t, "f32") || atom_eq(t, "f64")) return true;
  unsigned bits = 0; bool sgn = false;
  return int_bits(t, &bits, &sgn);
}
static bool ssa_place_head(const anl_sexpr *head) {
  return atom_eq(head, "field") || atom_eq(head, "index") ||
         atom_eq(head, "variant") || atom_eq(head, "result.ok-place") ||
         atom_eq(head, "ptr.addr") ||
         atom_eq(head, "borrow.shared") ||
         atom_eq(head, "borrow.mut") || atom_eq(head, "reborrow.shared") ||
         atom_eq(head, "reborrow.mut") || atom_eq(head, "slice.from.shared") ||
         atom_eq(head, "slice.from.mut") || atom_eq(head, "index.checked.shared") ||
         atom_eq(head, "index.checked.mut") || atom_eq(head, "index.proven.shared") ||
         atom_eq(head, "index.proven.mut");
}
static void ssa_mark_in(bfn *f, bool taken[256], const anl_sexpr *e) {
  if (is_atom(e)) {
    blocal *loc = find_local(f, e);
    if (loc != NULL) {
      size_t idx = (size_t)(loc - f->locals);
      if (idx < 256u) taken[idx] = true;
    }
    return;
  }
  if (!is_list(e)) return;
  for (size_t i = 0; i < e->as.list.len; ++i)
    ssa_mark_in(f, taken, e->as.list.items[i]);
}
static void ssa_scan_addr(bfn *f, bool taken[256], const anl_sexpr *e) {
  if (!is_list(e) || e->as.list.len == 0) return;
  const anl_sexpr *h = e->as.list.items[0];
  if (atom_eq(h, "capture.env")) {
    for (size_t i = 1; i < e->as.list.len; ++i) {
      const anl_sexpr *cap = e->as.list.items[i];
      if ((form_is(cap, "borrow") || form_is(cap, "borrow-mut")) &&
          cap->as.list.len == 3u) {
        ssa_mark_in(f, taken, cap->as.list.items[2]);
      }
    }
    return;
  }
  if (is_atom(h) && ssa_place_head(h)) {
    ssa_mark_in(f, taken, e);
    return;
  }
  for (size_t i = 0; i < e->as.list.len; ++i)
    ssa_scan_addr(f, taken, e->as.list.items[i]);
}
static int ssa_label_idx(bfn *f, const anl_sexpr *lab) {
  if (!is_atom(lab) || lab->as.atom.len < 2 || lab->as.atom.data[0] != '@') return -1;
  const char *s = lab->as.atom.data + 1;
  size_t sl = lab->as.atom.len - 1u;
  for (size_t i = 0; i < f->ssa_block_count; ++i) {
    const char *bl = f->ssa_block_label[i];
    size_t bl_len = strlen(bl) - 3u; /* strip "bb_" */
    if (strlen(bl) >= 3u && bl_len == sl && memcmp(bl + 3, s, sl) == 0)
      return (int)i;
  }
  return -1;
}
static void ssa_add_edge(bfn *f, size_t from, const anl_sexpr *lab) {
  int ti = ssa_label_idx(f, lab);
  if (ti < 0) return;
  size_t t = (size_t)ti;
  for (size_t k = 0; k < f->ssa_pred_count[t]; ++k)
    if (f->ssa_preds[t][k] == from) return;
  if (f->ssa_pred_count[t] < 128u)
    f->ssa_preds[t][f->ssa_pred_count[t]++] = from;
}
static void ssa_scan_stores(bfn *f, bool modified[256], const anl_sexpr *e) {
  if (!is_list(e) || e->as.list.len == 0) return;
  if (atom_eq(e->as.list.items[0], "store") && e->as.list.len == 3) {
    blocal *loc = find_local(f, e->as.list.items[1]);
    if (loc != NULL) {
      size_t idx = (size_t)(loc - f->locals);
      if (idx < 256u) modified[idx] = true;
    }
  }
  for (size_t i = 0; i < e->as.list.len; ++i)
    ssa_scan_stores(f, modified, e->as.list.items[i]);
}
static void ssa_prepare(bfn *f, const anl_sexpr *blocks, size_t pc) {
  f->use_ssa = false;
  for (size_t i = 0; i < 256u; ++i) f->ssa_slot[i] = -1;
  if (!is_list(blocks) || blocks->as.list.len <= 1u) return;
  size_t n = blocks->as.list.len - 1u;
  if (n > 128u) return;
  f->ssa_block_count = n;
  for (size_t i = 0; i < n; ++i) {
    const anl_sexpr *blk = blocks->as.list.items[i + 1u];
    if (!is_list(blk) || blk->as.list.len < 2 || !is_atom(blk->as.list.items[1]))
      return;
    const anl_sexpr *lab = blk->as.list.items[1];
    if (lab->as.atom.len < 2) return;
    char *pl = afmt(f->b, "%%bb_%.*s", (int)(lab->as.atom.len - 1u), lab->as.atom.data + 1);
    char *nl = afmt(f->b, "bb_%.*s", (int)(lab->as.atom.len - 1u), lab->as.atom.data + 1);
    if (!pl || !nl) return;
    f->ssa_block_plabel[i] = pl;
    f->ssa_block_label[i] = nl;
    f->ssa_pred_count[i] = 0;
  }
  /* collect edges from each block's final terminator */
  for (size_t i = 0; i < n; ++i) {
    const anl_sexpr *blk = blocks->as.list.items[i + 1u];
    if (blk->as.list.len < 3) continue;
    const anl_sexpr *term = blk->as.list.items[blk->as.list.len - 1u];
    if (!is_list(term) || term->as.list.len < 2) continue;
    const anl_sexpr *h = term->as.list.items[0];
    if (atom_eq(h, "br") && term->as.list.len == 2) {
      ssa_add_edge(f, i, term->as.list.items[1]);
    } else if (atom_eq(h, "switch")) {
      for (size_t k = 2; k < term->as.list.len; ++k) {
        const anl_sexpr *c = term->as.list.items[k];
        if (!is_list(c) || c->as.list.len < 2) continue;
        if (atom_eq(c->as.list.items[0], "case") && c->as.list.len == 3)
          ssa_add_edge(f, i, c->as.list.items[2]);
        else if (atom_eq(c->as.list.items[0], "default") && c->as.list.len == 2)
          ssa_add_edge(f, i, c->as.list.items[1]);
      }
    }
  }
  for (size_t i = 1; i < n; ++i)
    if (f->ssa_pred_count[i] == 1u && f->ssa_preds[i][0] > i) return;
  /* address-taken analysis */
  bool taken[256];
  memset(taken, 0, sizeof(taken));
  for (size_t i = 0; i < n; ++i) {
    const anl_sexpr *blk = blocks->as.list.items[i + 1u];
    for (size_t k = 2; k < blk->as.list.len; ++k)
      ssa_scan_addr(f, taken, blk->as.list.items[k]);
  }
  size_t count = 0;
  for (size_t i = 0; i < f->local_count && i < 256u; ++i) {
    if (!ssa_scalar_type(f->locals[i].type) || taken[i]) continue;
    if (count >= 64u) return;
    f->ssa_slot[i] = (int)count++;
  }
  if (count == 0) return;
  f->ssa_count = count;
  bool modified[256];
  memset(modified, 0, sizeof(modified));
  for (size_t i = 0; i < n; ++i) {
    const anl_sexpr *blk = blocks->as.list.items[i + 1u];
    for (size_t k = 2; k < blk->as.list.len; ++k)
      ssa_scan_stores(f, modified, blk->as.list.items[k]);
  }
  for (size_t i = 0; i < f->local_count && i < 256u; ++i) {
    int sl = f->ssa_slot[i];
    if (sl < 0) continue;
    f->ssa_fixed[sl] = !modified[i];
    f->ssa_fixed_val[sl] = (i < pc) ? afmt(f->b, "%%arg%zu", i) : "undef";
  }
  /* entry block initial SSA values from params */
  for (size_t s = 0; s < count; ++s)
    f->ssa_entry[0][s] = f->ssa_fixed_val[s];
  f->use_ssa = true;
}
static void ssa_begin_block(bfn *f, size_t bi) {
  if (!f->use_ssa) return;
  f->ssa_block_idx = bi;
  for (size_t s = 0; s < f->ssa_count; ++s) {
    if (f->ssa_fixed[s]) {
      f->ssa_cur[s] = f->ssa_fixed_val[s];
      f->ssa_entry[bi][s] = f->ssa_cur[s];
      continue;
    }
    if (bi == 0) {
      f->ssa_cur[s] = f->ssa_entry[0][s];
    } else if (f->ssa_pred_count[bi] == 1u) {
      size_t p = f->ssa_preds[bi][0];
      f->ssa_cur[s] = f->ssa_exit[p][s] ? f->ssa_exit[p][s] : "undef";
    } else if (f->ssa_pred_count[bi] > 1u) {
      /* If all predecessors were already emitted and agree, reuse the value
         instead of creating a redundant phi. */
      bool all_same = true;
      char *common = NULL;
      for (size_t k = 0; k < f->ssa_pred_count[bi]; ++k) {
        size_t pr = f->ssa_preds[bi][k];
        if (pr >= bi || f->ssa_exit[pr][s] == NULL) { all_same = false; break; }
        if (common == NULL) common = f->ssa_exit[pr][s];
        else if (strcmp(common, f->ssa_exit[pr][s]) != 0) { all_same = false; break; }
      }
      if (all_same && common != NULL) {
        f->ssa_cur[s] = common;
      } else {
        char *ph = afmt(f->b, "%%phi_%zu_%zu", bi, s);
        f->ssa_cur[s] = ph;
        f->ssa_phi_needed[bi][s] = true;
        f->ssa_phi_name[bi][s] = ph;
      }
    } else {
      f->ssa_cur[s] = "undef";
    }
    f->ssa_entry[bi][s] = f->ssa_cur[s];
  }
}
static void ssa_end_block(bfn *f, size_t bi) {
  if (!f->use_ssa) return;
  for (size_t s = 0; s < f->ssa_count; ++s) {
    if (f->ssa_fixed[s]) continue;
    f->ssa_exit[bi][s] = f->ssa_cur[s];
  }
}
static bool ssa_insert_phis(bfn *f) {
  if (!f->use_ssa) return true;
  anl_buf out;
  anl_buf_init(&out);
  const char *p = f->body.data ? (const char *)f->body.data : "";
  size_t len = f->body.len;
  size_t pos = 0;
  bool ok = true;
  while (pos < len) {
    size_t end = pos;
    while (end < len && p[end] != '\n') end += 1;
    size_t line_len = end - pos;
    if (!anl_buf_append(&out, p + pos, line_len) ||
        !anl_buf_append_byte(&out, '\n')) { ok = false; break; }
    /* find matching block label line */
    for (size_t bi = 0; bi < f->ssa_block_count && ok; ++bi) {
      size_t ll = strlen(f->ssa_block_label[bi]);
      if (line_len == ll + 1u && memcmp(p + pos, f->ssa_block_label[bi], ll) == 0 &&
          p[pos + ll] == ':') {
        for (size_t s = 0; s < f->ssa_count; ++s) {
          if (!f->ssa_phi_needed[bi][s]) continue;
          /* type = local lltype */
          size_t li = 0;
          for (size_t q = 0; q < f->local_count; ++q)
            if (f->ssa_slot[q] == (int)s) { li = q; break; }
          char *phline = afmt(f->b, "  %s = phi %s ", f->ssa_phi_name[bi][s], f->locals[li].lltype);
          if (!phline) { ok = false; break; }
          if (!anl_buf_append(&out, phline, strlen(phline))) { ok = false; break; }
          for (size_t k = 0; k < f->ssa_pred_count[bi]; ++k) {
            size_t pr = f->ssa_preds[bi][k];
            const char *iv = f->ssa_exit[pr][s] ? f->ssa_exit[pr][s] : "undef";
            if (!anl_buf_append(&out, k ? ", [ " : "[ ", k ? 3 : 2)) { ok = false; break; }
            const char *pred_label = pr < 128u && f->ssa_exit_label[pr]
                                         ? f->ssa_exit_label[pr]
                                         : f->ssa_block_plabel[pr];
            if (!anl_buf_append(&out, iv, strlen(iv)) ||
                !anl_buf_append(&out, ", ", 2) ||
                !anl_buf_append(&out, pred_label, strlen(pred_label)) ||
                !anl_buf_append(&out, " ]", 2)) { ok = false; break; }
          }
          if (!anl_buf_append(&out, "\n", 1)) { ok = false; break; }
        }
        if (ok && f->b->dbg != NULL) {
          size_t loc = dbg_loc_id(f, f->fn_line, f->fn_col);
          for (size_t s = 0; s < f->ssa_count; ++s) {
            if (!f->ssa_phi_needed[bi][s] || s >= 64u || f->ssa_var_md[s] == 0)
              continue;
            size_t li = 0;
            for (size_t q = 0; q < f->local_count; ++q)
              if (f->ssa_slot[q] == (int)s) { li = q; break; }
            char *dline = afmt(f->b,
                "  call void @llvm.dbg.value(metadata %s %s, metadata !%zu, metadata !DIExpression()), !dbg !%zu\n",
                f->locals[li].lltype, f->ssa_phi_name[bi][s], f->ssa_var_md[s], loc);
            if (!dline || !anl_buf_append(&out, dline, strlen(dline))) { ok = false; break; }
          }
        }
        break;
      }
    }
    pos = end < len ? end + 1u : len;
  }
  if (ok) {
    anl_buf_free(&f->body);
    f->body = out;
  } else anl_buf_free(&out);
  return ok;
}

static bool resolve_operand(bfn *f, const anl_sexpr *e, char **out_ty,
                            char **out_val, const anl_sexpr **out_cty);
static bool place_ptr_ex(bfn *f, const anl_sexpr *e, const anl_sexpr **out_cty,
                         char **out_ptr, size_t *out_align);
static bool type_needs_drop(bctx *b, const anl_sexpr *t);
static const char *drop_helper(bctx *b, const anl_sexpr *t);
static const anl_sexpr *b_capture_list_of(const anl_sexpr *t);
static bool b_capture_env_layout(bctx *b, const anl_sexpr *capture_list,
                                 const anl_sexpr *at,
                                 const anl_sexpr **types,
                                 size_t *offsets, size_t *out_count,
                                 size_t *out_total, size_t *out_align);
static bool emit_drop_mem(bfn *f, const anl_sexpr *t, char *ptr);
static bool emit_drop_value(bfn *f, const anl_sexpr *t, const char *llty,
                            const char *val);
static const anl_sexpr *b_wrap_type(bctx *b, const char *ctor,
                                    const anl_sexpr *inner);
static const anl_sexpr *b_region_ref_type(bctx *b, const char *ctor,
                                          const anl_sexpr *region,
                                          const anl_sexpr *inner);
static bool place_ptr(bfn *f, const anl_sexpr *e, const anl_sexpr **out_cty,
                      char **out_ptr) {
  return place_ptr_ex(f, e, out_cty, out_ptr, NULL);
}
static size_t natural_align_of(bctx *b, const anl_sexpr *t) {
  size_t sz = 0, al = 0;
  if (t != NULL && type_size_align(b, t, &sz, &al) && al > 0) return al;
  return 0;
}

static bool resolve_operand(bfn *f, const anl_sexpr *e, char **out_ty,
                            char **out_val, const anl_sexpr **out_cty) {
  size_t ti = 0;
  if (temp_index(e, &ti)) {
    if (f->temp_type[ti] == NULL || f->temp_value[ti] == NULL)
      return bfail(f->b, e, "use of undefined temporary in LLVM backend");
    *out_ty = f->temp_type[ti];
    *out_val = f->temp_value[ti];
    if (out_cty) *out_cty = f->temp_ctype[ti];
    return true;
  }
  blocal *loc = find_local(f, e);
  if (loc) {
    size_t lidx = (size_t)(loc - f->locals);
    if (f->use_ssa && lidx < 256u && f->ssa_slot[lidx] >= 0) {
      *out_ty = loc->lltype;
      *out_val = f->ssa_cur[f->ssa_slot[lidx]];
      if (out_cty) *out_cty = loc->type;
      return true;
    }
    char *v = new_val(f);
    if (!v) return false;
    em(f, "  %s = load %s, ptr %s", v, loc->lltype, loc->slot);
    *out_ty = loc->lltype;
    *out_val = v;
    if (out_cty) *out_cty = loc->type;
    return true;
  }
  if (is_list(e)) {
    const anl_sexpr *cty = NULL;
    char *ptr = NULL;
    size_t align = 0;
    if (!place_ptr_ex(f, e, &cty, &ptr, &align)) return false;
    char *ty = lltype(f->b, cty);
    if (!ty) return false;
    char *v = new_val(f);
    if (!v) return false;
    size_t nat = natural_align_of(f->b, cty);
    if (align > 0 && nat > 0 && align < nat)
      em(f, "  %s = load %s, ptr %s, align %zu", v, ty, ptr, align);
    else
      em(f, "  %s = load %s, ptr %s", v, ty, ptr);
    *out_ty = ty;
    *out_val = v;
    if (out_cty) *out_cty = cty;
    return true;
  }
  return bfail(f->b, e, "unsupported operand in LLVM backend");
}

static bool place_ptr_ex(bfn *f, const anl_sexpr *e, const anl_sexpr **out_cty,
                         char **out_ptr, size_t *out_align) {
  if (out_align) *out_align = 0;
  blocal *loc = find_local(f, e);
  if (loc) {
    size_t lidx = (size_t)(loc - f->locals);
    if (f->use_ssa && lidx < 256u && f->ssa_slot[lidx] >= 0)
      return bfail(f->b, e, "address taken from scalar SSA local");
    *out_cty = loc->type;
    *out_ptr = loc->slot;
    if (out_align) *out_align = natural_align_of(f->b, loc->type);
    return true;
  }
  if (!is_list(e) || e->as.list.len == 0) return bfail(f->b, e, "invalid place");
  const anl_sexpr *h = e->as.list.items[0];
  if (atom_eq(h, "field") && e->as.list.len == 3) {
    const anl_sexpr *bty = NULL;
    char *base = NULL;
    size_t base_align = 0;
    if (!place_ptr_ex(f, e->as.list.items[1], &bty, &base, &base_align)) return false;
    if (!is_atom(bty)) return bfail(f->b, e, "field base must be a struct place");
    const anl_sexpr *decl = find_struct_decl(f->b, bty);
    if (!decl) return bfail(f->b, e, "field base is not a struct");
    size_t idx = 0;
    const anl_sexpr *fty = NULL;
    if (!struct_field(f->b, decl, e->as.list.items[2], &idx, &fty)) return false;
    anl_repr_kind repr = ANL_REPR_NONE;
    if (!anl_layout_decl_repr(decl, &repr))
      return bfail(f->b, e, "invalid repr annotation");
    if (repr != ANL_REPR_NONE) {
      size_t off = 0;
      const anl_sexpr *lty = NULL;
      if (!anl_layout_field_offset(f->b->module->types, bty,
                                   e->as.list.items[2], &off, &lty))
        return bfail(f->b, e, "cannot compute struct field offset");
      (void)off;
      if (lty != NULL) fty = lty;
    }
    char *v = new_val(f);
    if (!v) return false;
    em(f, "  %s = getelementptr inbounds %%struct.%.*s, ptr %s, i32 0, i32 %zu",
       v, (int)bty->as.atom.len, bty->as.atom.data, base, idx);
    *out_cty = fty;
    *out_ptr = v;
    if (out_align) {
      if (repr == ANL_REPR_C_PACKED) {
        *out_align = 1;
      } else {
        size_t fa = natural_align_of(f->b, fty);
        if (base_align > 0 && fa > 0)
          *out_align = base_align < fa ? base_align : fa;
        else
          *out_align = fa;
      }
    }
    return true;
  }
  if (atom_eq(h, "index") && e->as.list.len == 3) {
    const anl_sexpr *bty = NULL;
    char *base = NULL;
    size_t base_align = 0;
    if (!place_ptr_ex(f, e->as.list.items[1], &bty, &base, &base_align)) return false;
    if (!is_list(bty) || bty->as.list.len != 3 || !atom_eq(bty->as.list.items[0], "array"))
      return bfail(f->b, e, "index place requires a fixed array");
    char *aty = lltype(f->b, bty);
    if (!aty) return false;
    char *v = new_val(f);
    if (!v) return false;
    em(f, "  %s = getelementptr inbounds %s, ptr %s, i64 0, i64 %.*s", v,
       aty, base, (int)e->as.list.items[2]->as.atom.len,
       e->as.list.items[2]->as.atom.data);
    *out_cty = bty->as.list.items[1];
    *out_ptr = v;
    if (out_align) {
      size_t ea = natural_align_of(f->b, *out_cty);
      if (base_align > 0 && ea > 0)
        *out_align = base_align < ea ? base_align : ea;
      else
        *out_align = ea;
    }
    return true;
  }
  if (atom_eq(h, "deref") && e->as.list.len == 2) {
    const anl_sexpr *operand = e->as.list.items[1];
    char *ty = NULL;
    char *val = NULL;
    const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, operand, &ty, &val, &cty)) return false;
    const anl_sexpr *inner = NULL;
    size_t ri = 0;
    if (temp_index(operand, &ri) && f->temp_deref[ri] != NULL) {
      inner = f->temp_deref[ri];
    } else if (is_list(cty) && cty->as.list.len >= 2 &&
               is_atom(cty->as.list.items[0])) {
      const anl_sexpr *ch = cty->as.list.items[0];
      if ((atom_eq(ch, "ref") || atom_eq(ch, "ref-mut")) &&
          cty->as.list.len == 3) {
        inner = cty->as.list.items[2];
      } else if (atom_eq(ch, "own") || atom_eq(ch, "shared") ||
                 atom_eq(ch, "ptr") || atom_eq(ch, "ptr-mut")) {
        inner = cty->as.list.items[1];
      }
    }
    if (inner == NULL)
      return bfail(f->b, e, "deref requires a reference temporary");
    *out_cty = inner;
    *out_ptr = val;
    if (out_align) *out_align = natural_align_of(f->b, *out_cty);
    return true;
  }
  if (atom_eq(h, "variant") && e->as.list.len == 4) {
    const anl_sexpr *ety = NULL;
    char *base = NULL;
    size_t base_align = 0;
    if (!place_ptr_ex(f, e->as.list.items[1], &ety, &base, &base_align)) return false;
    if (!is_atom(ety)) return bfail(f->b, e, "variant base must be an enum place");
    const anl_sexpr *ed = find_enum_decl_ll(f->b, ety);
    if (!ed) return bfail(f->b, e, "variant base is not an enum");
    size_t po = 0, pb = 0, ea = 0, tot = 0;
    if (!enum_layout(f->b, ed, &po, &pb, &ea, &tot)) return false;
    size_t vidx = 0; const anl_sexpr *vform = NULL;
    if (!find_enum_variant_ll(ed, e->as.list.items[2], &vidx, &vform) || vform == NULL)
      return bfail(f->b, e, "unknown enum variant");
    size_t foff = 0; const anl_sexpr *fty = NULL;
    if (!variant_field_layout(f->b, vform, e->as.list.items[3], &foff, &fty))
      return false;
    char *v = new_val(f);
    if (!v) return false;
    em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", v, base, po + foff);
    *out_cty = fty;
    *out_ptr = v;
    if (out_align) {
      size_t fa = natural_align_of(f->b, fty);
      if (base_align > 0 && fa > 0)
        *out_align = base_align < fa ? base_align : fa;
      else
        *out_align = fa;
    }
    return true;
  }
  if (atom_eq(h, "result.ok-place") && e->as.list.len == 2) {
    const anl_sexpr *bty = NULL;
    char *base = NULL;
    size_t base_align = 0;
    if (!place_ptr_ex(f, e->as.list.items[1], &bty, &base, &base_align)) {
      return false;
    }
    if (!is_list(bty) || bty->as.list.len != 2 ||
        !atom_eq(bty->as.list.items[0], "result")) {
      return bfail(f->b, e, "result projection requires a result place");
    }
    const anl_sexpr *inner = bty->as.list.items[1];
    char *rty = lltype(f->b, bty);
    char *ity = lltype(f->b, inner);
    if (!rty || !ity) {
      return bfail(f->b, e, "cannot lower result place type in LLVM backend");
    }
    char *v = new_val(f);
    if (!v) return false;
    em(f, "  %s = getelementptr inbounds %s, ptr %s, i32 0, i32 1",
       v, rty, base);
    *out_cty = inner;
    *out_ptr = v;
    if (out_align) {
      size_t ia = natural_align_of(f->b, inner);
      if (base_align > 0 && ia > 0)
        *out_align = base_align < ia ? base_align : ia;
      else
        *out_align = ia;
    }
    return true;
  }
  return bfail(f->b, e, "unsupported place in LLVM backend");
}

static const anl_sexpr *ptr_type_of(bctx *b, const anl_sexpr *target,
                                    bool mut) {
  if (target == NULL) return NULL;
  anl_sexpr *l = b_sexpr_list(b, 2);
  if (l == NULL) return NULL;
  l->as.list.items[0] = b_sexpr_atom(b, mut ? "ptr-mut" : "ptr",
                                     mut ? 7u : 3u);
  if (l->as.list.items[0] == NULL) return NULL;
  l->as.list.items[1] = (anl_sexpr *)target;
  return l;
}
static const anl_sexpr *rawptr_target_of(const anl_sexpr *t) {
  if (!is_list(t) || t->as.list.len != 2 || !is_atom(t->as.list.items[0]))
    return NULL;
  if (!atom_eq(t->as.list.items[0], "ptr") &&
      !atom_eq(t->as.list.items[0], "ptr-mut"))
    return NULL;
  return t->as.list.items[1];
}
static bool rawptr_alignment(bctx *b, const anl_sexpr *t, const anl_sexpr *op,
                             size_t *align) {
  size_t sz = 0, al = 0;
  if (!type_size_align(b, t, &sz, &al) || al == 0) {
    bfail(b, op, "raw pointer target has no storage layout");
    return false;
  }
  *align = al;
  return true;
}

static bool b_append(bctx *b, anl_buf *o, const char *fmt, ...) {
  char tmp[512];
  va_list ap; va_start(ap, fmt);
  int n = vsnprintf(tmp, sizeof(tmp), fmt, ap);
  va_end(ap);
  if (n < 0 || (size_t)n >= sizeof(tmp)) { b->oom = true; return false; }
  return anl_buf_append(o, tmp, (size_t)n);
}
static char *b_dup_text(bctx *b, const char *data, size_t len) {
  char *s = (char *)anl_arena_alloc(b->arena, len + 1u, 1);
  if (s == NULL) { b->oom = true; return NULL; }
  if (len > 0 && data != NULL) memcpy(s, data, len);
  s[len] = '\0';
  return s;
}
static const char *b_fnval_descriptor(bctx *b, const char *sym,
                                      size_t symlen) {
  for (size_t i = 0; i < b->fnval_count; ++i) {
    char *key = b->fnval_keys[i];
    if (key != NULL && strlen(key) == symlen &&
        memcmp(key, sym, symlen) == 0) {
      return b->fnval_names[i];
    }
  }
  if (b->fnval_count >= 256u) {
    bfail(b, NULL, "too many static function value descriptors");
    return NULL;
  }
  char *name = afmt(b, "anl_fnval_%zu", b->fnval_count);
  char *key = b_dup_text(b, sym, symlen);
  if (name == NULL || key == NULL) return NULL;
  if (!b_append(b, &b->method_defs,
                "@%s = internal constant { ptr, ptr, ptr } { ptr @%.*s, "
                "ptr null, ptr null }\n",
                name, (int)symlen, sym)) {
    return NULL;
  }
  b->fnval_keys[b->fnval_count] = key;
  b->fnval_names[b->fnval_count] = name;
  b->fnval_count += 1u;
  return name;
}

static const anl_sexpr *b_wrap_type(bctx *b, const char *ctor,
                                    const anl_sexpr *inner) {
  if (inner == NULL) return NULL;
  anl_sexpr *l = b_sexpr_list(b, 2);
  if (l == NULL) return NULL;
  l->as.list.items[0] = b_sexpr_atom(b, ctor, strlen(ctor));
  l->as.list.items[1] = (anl_sexpr *)inner;
  if (l->as.list.items[0] == NULL) return NULL;
  return l;
}
static const anl_sexpr *b_region_ref_type(bctx *b, const char *ctor,
                                          const anl_sexpr *region,
                                          const anl_sexpr *inner) {
  if (region == NULL || inner == NULL) return NULL;
  anl_sexpr *l = b_sexpr_list(b, 3);
  if (l == NULL) return NULL;
  l->as.list.items[0] = b_sexpr_atom(b, ctor, strlen(ctor));
  l->as.list.items[1] = (anl_sexpr *)region;
  l->as.list.items[2] = (anl_sexpr *)inner;
  if (l->as.list.items[0] == NULL) return NULL;
  return l;
}
static bool drop_named_visited(const anl_sexpr **visited, size_t depth,
                               const anl_sexpr *decl) {
  for (size_t i = 0; i < depth; ++i)
    if (visited[i] == decl) return true;
  return false;
}
static bool type_needs_drop_rec(bctx *b, const anl_sexpr *t,
                                const anl_sexpr **visited, size_t depth) {
  if (t == NULL || depth > 24) return false;
  if (is_atom(t)) {
    if (atom_eq(t, "unit") || atom_eq(t, "bool") || atom_eq(t, "f32") ||
        atom_eq(t, "f64") || atom_eq(t, "string") || atom_eq(t, "u8x16") ||
        atom_eq(t, "u8x32") || atom_eq(t, "region-token"))
      return false;
    unsigned bits = 0; bool sg = false;
    if (int_bits(t, &bits, &sg)) return false;
    const anl_sexpr *sd = find_struct_decl(b, t);
    if (sd != NULL) {
      if (drop_named_visited(visited, depth, sd)) return false;
      visited[depth] = sd;
      for (size_t i = 3; i < sd->as.list.len; ++i) {
        const anl_sexpr *f = sd->as.list.items[i];
        if (!form_is(f, "field") || f->as.list.len != 3) continue;
        if (type_needs_drop_rec(b, f->as.list.items[2], visited, depth + 1u))
          return true;
      }
      return false;
    }
    const anl_sexpr *ed = find_enum_decl_ll(b, t);
    if (ed != NULL) {
      if (drop_named_visited(visited, depth, ed)) return false;
      visited[depth] = ed;
      for (size_t i = 3; i < ed->as.list.len; ++i) {
        const anl_sexpr *v = ed->as.list.items[i];
        if (!form_is(v, "variant")) continue;
        for (size_t j = 2; j < v->as.list.len; ++j) {
          const anl_sexpr *f = v->as.list.items[j];
          if (!form_is(f, "field") || f->as.list.len != 3) continue;
          if (type_needs_drop_rec(b, f->as.list.items[2], visited, depth + 1u))
            return true;
        }
      }
      return false;
    }
    return false;
  }
  if (!is_list(t) || t->as.list.len == 0 || !is_atom(t->as.list.items[0]))
    return false;
  const anl_sexpr *h = t->as.list.items[0];
  if (atom_eq(h, "own") || atom_eq(h, "shared")) return true;
  if (atom_eq(h, "fn") && t->as.list.len == 5) return true;
  if (atom_eq(h, "closure")) return true;
  if (atom_eq(h, "dyn") && t->as.list.len == 2) return true;
  if (atom_eq(h, "result") && t->as.list.len == 2)
    return type_needs_drop_rec(b, t->as.list.items[1], visited, depth);
  if (atom_eq(h, "array") && t->as.list.len == 3)
    return type_needs_drop_rec(b, t->as.list.items[1], visited, depth);
  return false;
}
static bool type_needs_drop(bctx *b, const anl_sexpr *t) {
  const anl_sexpr *visited[25];
  memset(visited, 0, sizeof(visited));
  return type_needs_drop_rec(b, t, visited, 0);
}
static bool b_type_key_put(const anl_sexpr *t, anl_buf *o) {
  if (is_atom(t))
    return anl_buf_append(o, t->as.atom.data, t->as.atom.len);
  if (!is_list(t) || !anl_buf_append_byte(o, '(')) return false;
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (i > 0 && !anl_buf_append_byte(o, ' ')) return false;
    if (!b_type_key_put(t->as.list.items[i], o)) return false;
  }
  return anl_buf_append_byte(o, ')');
}
static char *b_type_key(bctx *b, const anl_sexpr *t) {
  anl_buf o;
  anl_buf_init(&o);
  if (!b_type_key_put(t, &o)) {
    anl_buf_free(&o);
    b->oom = true;
    return NULL;
  }
  char *key = b_dup_text(b, o.data ? (const char *)o.data : "", o.len);
  anl_buf_free(&o);
  return key;
}
static bool drop_emit_inner_call(bctx *b, anl_buf *def,
                                 const anl_sexpr *inner, const char *ptrval) {
  if (!type_needs_drop(b, inner)) return true;
  const char *inner_fn = drop_helper(b, inner);
  if (inner_fn == NULL) return false;
  return b_append(b, def, "  call void @%s(ptr %s)\n", inner_fn, ptrval);
}
static const char *drop_helper(bctx *b, const anl_sexpr *t) {
  if (b == NULL || t == NULL || !type_needs_drop(b, t)) return NULL;
  char *key = b_type_key(b, t);
  if (key == NULL) return NULL;
  for (size_t i = 0; i < b->drop_count; ++i) {
    if (strcmp(b->drops[i].key, key) == 0) return b->drops[i].name;
  }
  if (b->drop_count >= ANL_DROP_MAX) {
    bfail(b, t, "too many owned types for drop helpers");
    return NULL;
  }
  bdrop_entry *entry = &b->drops[b->drop_count];
  char *name = afmt(b, "anl_drop_%zu", b->drop_count);
  if (name == NULL) return NULL;
  entry->key = key;
  entry->name = name;
  entry->state = 1;
  b->drop_count += 1u;
  anl_buf def;
  anl_buf_init(&def);
  bool ok = true;
  if (is_list(t) && t->as.list.len >= 2 && is_atom(t->as.list.items[0])) {
    const anl_sexpr *h = t->as.list.items[0];
    if (atom_eq(h, "own")) {
      const anl_sexpr *inner = t->as.list.items[1];
      ok = b_append(b, &def,
          "define internal dso_local void @%s(ptr %%p) nounwind {\n"
          "entry:\n"
          "  %%h = load ptr, ptr %%p, align 8\n"
          "  %%isnull = icmp eq ptr %%h, null\n"
          "  br i1 %%isnull, label %%done, label %%body\n"
          "body:\n", name);
      if (ok) ok = drop_emit_inner_call(b, &def, inner, "%h");
      if (ok) ok = b_append(b, &def,
          "  call void @anl_obj_free(ptr %%h)\n"
          "  br label %%done\n"
          "done:\n"
          "  ret void\n"
          "}\n\n");
    } else if (atom_eq(h, "shared")) {
      const anl_sexpr *inner = t->as.list.items[1];
      ok = b_append(b, &def,
          "define internal dso_local void @%s(ptr %%p) nounwind {\n"
          "entry:\n"
          "  %%h = load ptr, ptr %%p, align 8\n"
          "  %%isnull = icmp eq ptr %%h, null\n"
          "  br i1 %%isnull, label %%done, label %%body\n"
          "body:\n"
          "  %%base = getelementptr i8, ptr %%h, i64 -32\n"
          "  %%old = atomicrmw sub ptr %%base, i64 1 acq_rel\n"
          "  %%bad = icmp sle i64 %%old, 0\n"
          "  br i1 %%bad, label %%fail, label %%after\n"
          "after:\n"
          "  %%last = icmp eq i64 %%old, 1\n"
          "  br i1 %%last, label %%freeit, label %%done\n"
          "freeit:\n", name);
      if (ok) ok = drop_emit_inner_call(b, &def, inner, "%h");
      if (ok) ok = b_append(b, &def,
          "  call void @anl_obj_free(ptr %%base)\n"
          "  br label %%done\n"
          "fail:\n"
          "  call void @anl_str_cleanup()\n"
          "  call void @abort()\n"
          "  unreachable\n"
          "done:\n"
          "  ret void\n"
          "}\n\n");
    } else if (atom_eq(h, "dyn") && t->as.list.len == 2) {
      ok = b_append(b, &def,
          "define internal dso_local void @%s(ptr %%p) nounwind {\n"
          "entry:\n"
          "  %%data = load ptr, ptr %%p, align 8\n"
          "  %%vtp = getelementptr i8, ptr %%p, i64 8\n"
          "  %%vt = load ptr, ptr %%vtp, align 8\n", name);
      if (ok) ok = b_append(b, &def,
          "  %%data_null = icmp eq ptr %%data, null\n"
          "  br i1 %%data_null, label %%done, label %%body\n"
          "body:\n"
          "  %%vt_null = icmp eq ptr %%vt, null\n"
          "  br i1 %%vt_null, label %%free_data, label %%load_drop\n"
          "load_drop:\n"
          "  %%dropp = getelementptr i8, ptr %%vt, i64 16\n"
          "  %%dropfn = load ptr, ptr %%dropp, align 8\n");
      if (ok) ok = b_append(b, &def,
          "  %%drop_null = icmp eq ptr %%dropfn, null\n"
          "  br i1 %%drop_null, label %%free_data, label %%call_drop\n"
          "call_drop:\n"
          "  %%drop_rv = call i8 %%dropfn(ptr %%data)\n"
          "  br label %%free_data\n"
          "free_data:\n"
          "  call void @anl_obj_free(ptr %%data)\n"
          "  br label %%done\n"
          "done:\n"
          "  ret void\n"
          "}\n\n");
    } else if (atom_eq(h, "fn") && t->as.list.len == 5) {
      ok = b_append(b, &def,
          "define internal dso_local void @%s(ptr %%p) nounwind {\n"
          "entry:\n"
          "  %%desc = load ptr, ptr %%p, align 8\n"
          "  %%isnull = icmp eq ptr %%desc, null\n"
          "  br i1 %%isnull, label %%done, label %%body\n"
          "body:\n"
          "  %%dp = getelementptr i8, ptr %%desc, i64 16\n"
          "  %%dropfn = load ptr, ptr %%dp, align 8\n"
          "  %%dn = icmp eq ptr %%dropfn, null\n"
          "  br i1 %%dn, label %%done, label %%call\n"
          "call:\n"
          "  call void %%dropfn(ptr %%desc)\n"
          "  br label %%done\n"
          "done:\n"
          "  ret void\n"
          "}\n\n", name);
    } else if (atom_eq(h, "closure")) {
      ok = b_append(b, &def,
          "define internal dso_local void @%s(ptr %%p) nounwind {\n"
          "entry:\n"
          "  %%v = load ptr, ptr %%p, align 8\n"
          "  %%isnull = icmp eq ptr %%v, null\n"
          "  br i1 %%isnull, label %%done, label %%body\n"
          "body:\n", name);
      const anl_sexpr *caps = b_capture_list_of(t);
      if (ok && caps != NULL && caps->as.list.len >= 2u) {
        const anl_sexpr *types[64];
        size_t offsets[64];
        size_t got = 0, total = 0, align = 0;
        if (!b_capture_env_layout(b, caps, t, types, offsets, &got, &total,
                                  &align)) {
          ok = false;
        }
        (void)got;
        (void)total;
        (void)align;
        for (size_t i = caps->as.list.len - 1u; ok && i >= 1u; --i) {
          const anl_sexpr *cap_form = caps->as.list.items[i];
          if (!form_is(cap_form, "move")) continue;
          const anl_sexpr *cap_ty = types[i - 1u];
          if (!type_needs_drop(b, cap_ty)) continue;
          const char *cap_fn = drop_helper(b, cap_ty);
          if (cap_fn == NULL) {
            ok = false;
            break;
          }
          ok = b_append(b, &def,
              "  %%cdp%zu = getelementptr i8, ptr %%v, i64 %zu\n"
              "  call void @%s(ptr %%cdp%zu)\n",
              i, offsets[i - 1u], cap_fn, i);
        }
      }
      if (ok) {
        ok = b_append(b, &def,
            "  call void @anl_obj_free(ptr %%v)\n"
            "  br label %%done\n"
            "done:\n"
            "  ret void\n"
            "}\n\n");
      }
    } else if (atom_eq(h, "array") && t->as.list.len == 3) {
      const anl_sexpr *elem = t->as.list.items[1];
      const anl_sexpr *len_atom = t->as.list.items[2];
      unsigned long long count = 0;
      if (is_atom(len_atom)) {
        char *endp = NULL;
        count = strtoull(len_atom->as.atom.data, &endp, 10);
      }
      if (count == 0) {
        ok = b_append(b, &def,
            "define internal dso_local void @%s(ptr %%p) nounwind {\n"
            "entry:\n"
            "  ret void\n"
            "}\n\n", name);
      } else if (type_needs_drop(b, elem)) {
        const char *elem_fn = drop_helper(b, elem);
        char *elty = lltype(b, elem);
        if (elem_fn == NULL || elty == NULL) {
          ok = false;
        } else {
          ok = b_append(b, &def,
              "define internal dso_local void @%s(ptr %%p) nounwind {\n"
              "entry:\n"
              "  br label %%loop\n"
              "loop:\n"
              "  %%i = phi i64 [ 0, %%entry ], [ %%next, %%body ]\n"
              "  %%cmp = icmp ult i64 %%i, %llu\n"
              "  br i1 %%cmp, label %%body, label %%done\n"
              "body:\n"
              "  %%ep = getelementptr inbounds %s, ptr %%p, i64 %%i\n"
              "  call void @%s(ptr %%ep)\n"
              "  %%next = add i64 %%i, 1\n"
              "  br label %%loop\n"
              "done:\n"
              "  ret void\n"
              "}\n\n", name, count, elty, elem_fn);
        }
      } else {
        ok = b_append(b, &def,
            "define internal dso_local void @%s(ptr %%p) nounwind {\n"
            "entry:\n"
            "  ret void\n"
            "}\n\n", name);
      }
    } else if (atom_eq(h, "result") && t->as.list.len == 2) {
      const anl_sexpr *inner = t->as.list.items[1];
      if (!type_needs_drop(b, inner)) {
        ok = b_append(b, &def,
            "define internal dso_local void @%s(ptr %%p) nounwind {\n"
            "entry:\n"
            "  ret void\n"
            "}\n\n", name);
      } else {
        const char *inner_fn = drop_helper(b, inner);
        char *llty = lltype(b, t);
        if (inner_fn == NULL || llty == NULL) {
          ok = false;
        } else {
          ok = b_append(b, &def,
              "define internal dso_local void @%s(ptr %%p) nounwind {\n"
              "entry:\n"
              "  %%okp = getelementptr inbounds %s, ptr %%p, i32 0, i32 0\n"
              "  %%okv = load i1, ptr %%okp, align 1\n"
              "  br i1 %%okv, label %%dropok, label %%done\n"
              "dropok:\n"
              "  %%vp = getelementptr inbounds %s, ptr %%p, i32 0, i32 1\n"
              "  call void @%s(ptr %%vp)\n"
              "  br label %%done\n"
              "done:\n"
              "  ret void\n"
              "}\n\n", name, llty, llty, inner_fn);
        }
      }
    } else {
      ok = false;
    }
  } else if (is_atom(t)) {
    const anl_sexpr *sd = find_struct_decl(b, t);
    if (sd != NULL) {
      ok = b_append(b, &def,
          "define internal dso_local void @%s(ptr %%p) nounwind {\n"
          "entry:\n", name);
      size_t idx = 0;
      for (size_t i = 3; ok && i < sd->as.list.len; ++i) {
        const anl_sexpr *f = sd->as.list.items[i];
        if (!form_is(f, "field") || f->as.list.len != 3) continue;
        const anl_sexpr *fty = f->as.list.items[2];
        if (type_needs_drop(b, fty)) {
          const char *fh = drop_helper(b, fty);
          if (fh == NULL) {
            ok = false;
            break;
          }
          ok = b_append(b, &def,
              "  %%f%zu = getelementptr inbounds %%struct.%.*s, ptr %%p, i32 0, i32 %zu\n"
              "  call void @%s(ptr %%f%zu)\n",
              idx, (int)t->as.atom.len, t->as.atom.data, idx, fh, idx);
        }
        idx += 1u;
      }
      if (ok)
        ok = b_append(b, &def, "  ret void\n}\n\n");
    } else {
      const anl_sexpr *ed = find_enum_decl_ll(b, t);
      if (ed == NULL) {
        ok = false;
      } else {
        size_t po = 0, pb = 0, ea = 0, tot = 0;
        if (!enum_layout(b, ed, &po, &pb, &ea, &tot)) ok = false;
        anl_buf cases;
        anl_buf_init(&cases);
        size_t vidx = 0;
        for (size_t i = 3; ok && i < ed->as.list.len; ++i) {
          const anl_sexpr *v = ed->as.list.items[i];
          if (!form_is(v, "variant") || v->as.list.len < 2) continue;
          bool vdrop = false;
          for (size_t j = 2; j < v->as.list.len; ++j) {
            const anl_sexpr *f = v->as.list.items[j];
            if (!form_is(f, "field") || f->as.list.len != 3) continue;
            if (type_needs_drop(b, f->as.list.items[2])) vdrop = true;
          }
          if (vdrop) {
            if (!b_append(b, &cases, "    i32 %zu, label %%v%zu\n",
                          vidx, vidx)) ok = false;
          }
          vidx += 1u;
        }
        if (ok) {
          ok = b_append(b, &def,
              "define internal dso_local void @%s(ptr %%p) nounwind {\n"
              "entry:\n"
              "  %%tag = load i32, ptr %%p, align 4\n"
              "  switch i32 %%tag, label %%done [\n%.*s  ]\n",
              name, (int)cases.len,
              cases.data ? (const char *)cases.data : "");
        }
        anl_buf_free(&cases);
        size_t fcount = 0;
        vidx = 0;
        for (size_t i = 3; ok && i < ed->as.list.len; ++i) {
          const anl_sexpr *v = ed->as.list.items[i];
          if (!form_is(v, "variant") || v->as.list.len < 2) continue;
          bool vdrop = false;
          for (size_t j = 2; j < v->as.list.len; ++j) {
            const anl_sexpr *f = v->as.list.items[j];
            if (!form_is(f, "field") || f->as.list.len != 3) continue;
            if (type_needs_drop(b, f->as.list.items[2])) vdrop = true;
          }
          if (vdrop) {
            ok = b_append(b, &def, "v%zu:\n", vidx);
            for (size_t j = 2; ok && j < v->as.list.len; ++j) {
              const anl_sexpr *f = v->as.list.items[j];
              if (!form_is(f, "field") || f->as.list.len != 3) continue;
              const anl_sexpr *fty = f->as.list.items[2];
              if (!type_needs_drop(b, fty)) continue;
              size_t foff = 0;
              const anl_sexpr *lty = NULL;
              if (!variant_field_layout(b, v, f->as.list.items[1],
                                        &foff, &lty))
                { ok = false; break; }
              (void)lty;
              const char *fh = drop_helper(b, fty);
              if (fh == NULL) { ok = false; break; }
              ok = b_append(b, &def,
                  "  %%f%zu = getelementptr i8, ptr %%p, i64 %zu\n"
                  "  call void @%s(ptr %%f%zu)\n",
                  fcount, po + foff, fh, fcount);
              fcount += 1u;
            }
            if (ok) ok = b_append(b, &def, "  br label %%done\n");
          }
          vidx += 1u;
        }
        if (ok)
          ok = b_append(b, &def,
              "done:\n"
              "  ret void\n"
              "}\n\n");
      }
    }
  } else {
    ok = false;
  }
  if (ok && def.len > 0)
    ok = anl_buf_append(&b->drop_defs, def.data, def.len);
  anl_buf_free(&def);
  if (!ok) {
    entry->state = 0;
    if (!b->failed) bfail(b, t, "failed to emit drop helper");
    return NULL;
  }
  entry->state = 2;
  return entry->name;
}
static bool emit_drop_mem(bfn *f, const anl_sexpr *t, char *ptr) {
  if (f == NULL || t == NULL || !type_needs_drop(f->b, t)) return true;
  const char *fn = drop_helper(f->b, t);
  if (fn == NULL) return false;
  em(f, "  call void @%s(ptr %s)", fn, ptr);
  return true;
}
static bool emit_drop_value(bfn *f, const anl_sexpr *t, const char *llty,
                            const char *val) {
  if (f == NULL || t == NULL || !type_needs_drop(f->b, t)) return true;
  if (llty == NULL || val == NULL) return bfail(f->b, t, "drop value has no type");
  char *slot = new_val(f);
  if (slot == NULL) return false;
  char line[256];
  int n = snprintf(line, sizeof(line), "  %s = alloca %s\n", slot, llty);
  if (n < 0 || (size_t)n >= sizeof(line)) {
    f->b->oom = true;
    return false;
  }
  if (!anl_buf_append(&f->scratch, line, (size_t)n)) {
    f->b->oom = true;
    return false;
  }
  em(f, "  store %s %s, ptr %s", llty, val, slot);
  return emit_drop_mem(f, t, slot);
}
static bool ffi_is_explicit_aggregate(const anl_ffi_type *ft) {
  return ft != NULL && ft->kind == ANL_FFI_AGGREGATE && ft->desc != NULL &&
         anl_ffi_type_desc_has_explicit_layout(ft->desc);
}

static bool ffi_type_put(bctx *b, const anl_ffi_type *ft, anl_buf *o) {
  char tmp[64];
  switch (ft->kind) {
    case ANL_FFI_VOID: return anl_buf_append(o, "i8", 2);
    case ANL_FFI_BOOL: return anl_buf_append(o, "i1", 2);
    case ANL_FFI_INT: {
      int n = snprintf(tmp, sizeof(tmp), "i%u", ft->bits);
      return anl_buf_append(o, tmp, (size_t)n);
    }
    case ANL_FFI_FLOAT:
      return anl_buf_append(o, ft->bits == 32 ? "float" : "double", ft->bits == 32 ? 5 : 6);
    case ANL_FFI_POINTER: return anl_buf_append(o, "ptr", 3);
    case ANL_FFI_AGGREGATE: {
      if (ffi_is_explicit_aggregate(ft)) {
        if (ft->size == 0u) return false;
        int cn = snprintf(tmp, sizeof(tmp), "[%zu x i8]", ft->size);
        if (cn <= 0 || (size_t)cn >= sizeof(tmp)) return false;
        return anl_buf_append(o, tmp, (size_t)cn);
      }
      if (!ft->desc) {
        if (ft->array_element == NULL || ft->array_count == 0u) return false;
        char count_buf[32];
        int cn = snprintf(count_buf, sizeof(count_buf), "[%zu x ",
                          ft->array_count);
        if (cn <= 0 || (size_t)cn >= sizeof(count_buf)) return false;
        if (!anl_buf_append(o, count_buf, (size_t)cn)) return false;
        if (!ffi_type_put(b, ft->array_element, o)) return false;
        return anl_buf_append(o, "]", 1);
      }
      if (anl_ffi_type_desc_is_union(ft->desc)) {
        size_t align = ft->align ? ft->align : 1u;
        const char *elem = NULL;
        switch (align) {
          case 1u: elem = "i8"; break;
          case 2u: elem = "i16"; break;
          case 4u: elem = "i32"; break;
          case 8u: elem = "i64"; break;
          case 16u: elem = "i128"; break;
          default: return false;
        }
        if (ft->size == 0u || ft->size % align != 0u) return false;
        char count_buf[64];
        int cn = snprintf(count_buf, sizeof(count_buf), "[%zu x %s]",
                          ft->size / align, elem);
        if (cn <= 0 || (size_t)cn >= sizeof(count_buf)) return false;
        return anl_buf_append(o, count_buf, (size_t)cn);
      }
      if (!anl_buf_append(o, "{ ", 2)) return false;
      size_t fc = anl_ffi_type_desc_field_count(ft->desc);
      for (size_t i = 0; i < fc; ++i) {
        const anl_ffi_field_info *fi = anl_ffi_type_desc_field(ft->desc, i);
        if (i > 0 && !anl_buf_append(o, ", ", 2)) return false;
        if (!fi || !ffi_type_put(b, &fi->type, o)) return false;
      }
      return anl_buf_append(o, " }", 2);
    }
  }
  return false;
}
static char *ffi_ll(bctx *b, const anl_ffi_type *ft) {
  anl_buf o;
  anl_buf_init(&o);
  if (!ffi_type_put(b, ft, &o)) { anl_buf_free(&o); bfail(b, NULL, "unsupported FFI type"); return NULL; }
  char *r = afmt(b, "%.*s", (int)o.len, o.data ? (char *)o.data : "");
  anl_buf_free(&o);
  return r;
}

static bool ffi_abi_walk(const anl_ffi_type *ft, size_t base,
                         unsigned marks[2], unsigned has_double[2],
                         unsigned float_count[2], unsigned depth) {
  if (ft == NULL || depth > 16u || ft->size == 0 || base > 16u ||
      ft->size > 16u - base) {
    return false;
  }
  if (ft->kind == ANL_FFI_AGGREGATE) {
    if (ft->desc == NULL) {
      if (ft->array_element == NULL || ft->array_count == 0u ||
          ft->array_element->size == 0u) {
        return false;
      }
      for (size_t i = 0; i < ft->array_count; ++i) {
        if (i > SIZE_MAX / ft->array_element->size ||
            i * ft->array_element->size > SIZE_MAX - base) {
          return false;
        }
        if (!ffi_abi_walk(ft->array_element,
                          base + i * ft->array_element->size, marks,
                          has_double, float_count, depth + 1u)) {
          return false;
        }
      }
      return true;
    }
    size_t fc = anl_ffi_type_desc_field_count(ft->desc);
    if (fc == 0) return false;
    for (size_t i = 0; i < fc; ++i) {
      const anl_ffi_field_info *fi = anl_ffi_type_desc_field(ft->desc, i);
      if (!fi || fi->offset > ft->size ||
          fi->type.size > ft->size - fi->offset) {
        return false;
      }
      if (!ffi_abi_walk(&fi->type, base + fi->offset, marks, has_double,
                        float_count, depth + 1u)) {
        return false;
      }
    }
    return true;
  }
  if (ft->kind == ANL_FFI_FLOAT) {
    if (!((ft->bits == 32 && ft->size == 4) ||
          (ft->bits == 64 && ft->size == 8))) {
      return false;
    }
    size_t chunk = base / 8u;
    if (chunk >= 2u) return false;
    marks[chunk] |= 2u;
    if (ft->bits == 64) has_double[chunk] = 1u;
    else float_count[chunk] += 1u;
    return true;
  }
  if (ft->kind == ANL_FFI_INT || ft->kind == ANL_FFI_BOOL ||
      ft->kind == ANL_FFI_POINTER) {
    if (ft->size == 0 || ft->size > 8) return false;
    for (size_t i = 0; i < ft->size; ++i) {
      size_t chunk = (base + i) / 8u;
      if (chunk >= 2u) return false;
      marks[chunk] |= 1u;
    }
    return true;
  }
  return false;
}

static bool ffi_abi_chunk_put(bctx *b, const anl_ffi_type *ft, unsigned chunk,
                              size_t chunk_off, size_t chunk_bytes,
                              unsigned marks, unsigned has_double,
                              unsigned float_count, anl_buf *o) {
  (void)b;
  (void)ft;
  (void)chunk_off;
  if ((marks & 1u) != 0u || (marks & 2u) == 0u) {
    char tmp[32];
    int n = snprintf(tmp, sizeof(tmp), "i%u",
                     (unsigned)(chunk_bytes * 8u));
    if (n <= 0 || (size_t)n >= sizeof(tmp)) return false;
    return anl_buf_append(o, tmp, (size_t)n);
  }
  (void)chunk;
  if (chunk_bytes <= 4u) {
    return anl_buf_append(o, "float", 5);
  }
  if (has_double != 0u) {
    return anl_buf_append(o, "double", 6);
  }
  if (float_count >= 2u) {
    char tmp[32];
    int n = snprintf(tmp, sizeof(tmp), "<%u x float>", float_count);
    if (n <= 0 || (size_t)n >= sizeof(tmp)) return false;
    return anl_buf_append(o, tmp, (size_t)n);
  }
  if (float_count == 1u) {
    return anl_buf_append(o, "float", 5);
  }
  return chunk_bytes >= 8u ? anl_buf_append(o, "double", 6)
                           : anl_buf_append(o, "float", 5);
}

static bool ffi_abi_type_put(const anl_ffi_type *ft, anl_buf *o) {
  if (ft->kind != ANL_FFI_AGGREGATE) {
    return ffi_type_put(NULL, ft, o);
  }
  if (ft->desc == NULL || ft->size == 0 || ft->size > 16u) return false;
  unsigned marks[2] = {0u, 0u};
  unsigned has_double[2] = {0u, 0u};
  unsigned float_count[2] = {0u, 0u};
  if (!ffi_abi_walk(ft, 0, marks, has_double, float_count, 0)) return false;
  const unsigned ne = ft->size <= 8u ? 1u : 2u;
  if (ne == 2u && !anl_buf_append(o, "{ ", 2)) return false;
  for (unsigned c = 0; c < ne; ++c) {
    size_t off = (size_t)c * 8u;
    size_t bytes = ft->size - off;
    if (bytes > 8u) bytes = 8u;
    if (c > 0u && !anl_buf_append(o, ", ", 2)) return false;
    if (!ffi_abi_chunk_put(NULL, ft, c, off, bytes, marks[c],
                           has_double[c], float_count[c], o)) {
      return false;
    }
  }
  if (ne == 2u && !anl_buf_append(o, " }", 2)) return false;
  return true;
}

static char *ffi_abi_ll(bctx *b, const anl_ffi_type *ft) {
  anl_buf o;
  anl_buf_init(&o);
  if (!ffi_abi_type_put(ft, &o)) {
    anl_buf_free(&o);
    bfail(b, NULL, "unsupported FFI aggregate ABI type");
    return NULL;
  }
  char *r = afmt(b, "%.*s", (int)o.len, o.data ? (char *)o.data : "");
  anl_buf_free(&o);
  return r;
}
static bool decl_exists(bctx *b, const char *key) {
  for (size_t i = 0; i < b->decl_count; ++i)
    if (strcmp(b->decl_names[i], key) == 0) return true;
  return false;
}
static bool add_decl(bctx *b, const char *key, const char *text) {
  if (decl_exists(b, key)) return true;
  if (b->decl_count >= ANL_LLVM_MAX_DECLS) return false;
  char *k = afmt(b, "%s", key);
  if (!k) return false;
  b->decl_names[b->decl_count++] = k;
  return b_append(b, &b->declares, "%s\n", text);
}
static bool ensure_plain_decl(bctx *b, const char *key, const char *fmt, ...) {
  if (decl_exists(b, key)) return true;
  char tmp[512];
  va_list ap; va_start(ap, fmt);
  int n = vsnprintf(tmp, sizeof(tmp), fmt, ap);
  va_end(ap);
  if (n < 0 || (size_t)n >= sizeof(tmp)) { b->oom = true; return false; }
  return add_decl(b, key, tmp);
}
static char *add_cstring(bctx *b, const char *s, size_t len) {
  size_t id = b->str_counter++;
  char *name = afmt(b, "@.anlstr%zu", id);
  if (!name) return NULL;
  if (!b_append(b, &b->globals, "%s = private unnamed_addr constant [%zu x i8] c\"",
                name, len + 1u)) return NULL;
  for (size_t i = 0; i < len; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c == '"' || c == '\\' || c < 32 || c >= 127) {
      if (!b_append(b, &b->globals, "\\%02X", c)) return NULL;
    } else {
      if (!b_append(b, &b->globals, "%c", (int)c)) return NULL;
    }
  }
  if (!b_append(b, &b->globals, "\\00\"\n")) return NULL;
  return name;
}
/* Emit the canonical deterministic runtime trap for a violated `proven`
 * proof obligation, checked slice bound, or failed `check.cond` contract
 * check: write the stable message line to stderr, clean up tracked runtime
 * allocations, then exit with ANL_TRAP_EXIT_CODE. Followed by `unreachable`;
 * control never continues past a trap site. */
static bool emit_proven_trap(bfn *f, const char *message) {
  bctx *b = f->b;
  char line[512];
  int line_len = snprintf(line, sizeof(line), "%s\n", message);
  if (line_len <= 0 || (size_t)line_len >= sizeof(line)) return false;
  size_t len = (size_t)line_len;
  char *cn = add_cstring(b, line, len);
  if (cn == NULL) return false;
  if (!ensure_plain_decl(b, "R:fwrite", "declare i64 @fwrite(ptr, i64, i64, ptr)") ||
      !ensure_plain_decl(b, "R:stderr", "@stderr = external global ptr") ||
      !ensure_plain_decl(b, "R:exit", "declare void @exit(i32)"))
    return false;
  em(f, "  call void @anl_str_cleanup()");
  char *fp = new_val(f), *w = new_val(f);
  em(f, "  %s = load ptr, ptr @stderr", fp);
  em(f, "  %s = call i64 @fwrite(ptr %s, i64 1, i64 %zu, ptr %s)", w, cn, len, fp);
  em(f, "  call void @exit(i32 %d)", ANL_TRAP_EXIT_CODE);
  em(f, "  unreachable");
  return !b->oom;
}
static bool add_func_decl(bctx *b, const char *sym, size_t slen, const char *ret,
                          const anl_buf *ptypes, bool variadic) {
  char key[256];
  snprintf(key, sizeof(key), "F:%s%.*s", variadic ? "V:" : "", (int)slen, sym);
  if (decl_exists(b, key)) return true;
  if (b->decl_count >= ANL_LLVM_MAX_DECLS) return false;
  char *k = afmt(b, "%s", key);
  if (!k) return false;
  b->decl_names[b->decl_count++] = k;
  if (variadic) {
    if (ptypes != NULL && ptypes->len > 0u) {
      return b_append(b, &b->declares,
                      "declare %s @\"%.*s\"(%.*s, ...)\n", ret, (int)slen,
                      sym, (int)ptypes->len, (char *)ptypes->data);
    }
    return b_append(b, &b->declares, "declare %s @\"%.*s\"(...)\n", ret,
                    (int)slen, sym);
  }
  return b_append(b, &b->declares, "declare %s @\"%.*s\"(%.*s)\n", ret,
                  (int)slen, sym, (int)ptypes->len,
                  ptypes->data ? (char *)ptypes->data : "");
}
static bool add_global_decl(bctx *b, const char *sym, size_t slen, const char *ty) {
  char key[256];
  snprintf(key, sizeof(key), "G:%.*s", (int)slen, sym);
  if (decl_exists(b, key)) return true;
  if (b->decl_count >= ANL_LLVM_MAX_DECLS) return false;
  char *k = afmt(b, "%s", key);
  if (!k) return false;
  b->decl_names[b->decl_count++] = k;
  return b_append(b, &b->declares, "@\"%.*s\" = external global %s\n",
                  (int)slen, sym, ty);
}
static bool ensure_rt_decl(bctx *b, const char *name) {
  char key[64];
  snprintf(key, sizeof(key), "R:%s", name);
  if (strcmp(name, "dlopen") == 0)
    return ensure_plain_decl(b, key, "declare ptr @dlopen(ptr, i32)");
  if (strcmp(name, "dlsym") == 0)
    return ensure_plain_decl(b, key, "declare ptr @dlsym(ptr, ptr)");
  if (strcmp(name, "dlclose") == 0)
    return ensure_plain_decl(b, key, "declare i32 @dlclose(ptr)");
  if (strcmp(name, "anl_module_open_checked") == 0)
    return ensure_plain_decl(b, key,
                             "declare i64 @anl_module_open_checked(ptr)");
  if (strcmp(name, "anl_module_symbol_checked") == 0)
    return ensure_plain_decl(b, key,
                             "declare ptr @anl_module_symbol_checked(i64, ptr)");
  if (strcmp(name, "anl_module_close_checked") == 0)
    return ensure_plain_decl(b, key,
                             "declare void @anl_module_close_checked(i64)");
  if (strcmp(name, "anl_module_require_active") == 0)
    return ensure_plain_decl(b, key,
                             "declare void @anl_module_require_active(i64)");
  if (strcmp(name, "write") == 0)
    return ensure_plain_decl(b, key, "declare i64 @write(i32, ptr, i64)");
  return false;
}
static bool ensure_file_decls(bctx *b) {
  return ensure_plain_decl(b, "R:memcpy", "declare ptr @memcpy(ptr, ptr, i64)") &&
         ensure_plain_decl(b, "R:fopen", "declare ptr @fopen(ptr, ptr)") &&
         ensure_plain_decl(b, "R:fread", "declare i64 @fread(ptr, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:fwrite", "declare i64 @fwrite(ptr, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:fclose", "declare i32 @fclose(ptr)") &&
         ensure_plain_decl(b, "R:fflush", "declare i32 @fflush(ptr)") &&
         ensure_plain_decl(b, "R:fseek", "declare i32 @fseek(ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:ftell", "declare i64 @ftell(ptr)") &&
         ensure_plain_decl(b, "R:realloc", "declare ptr @realloc(ptr, i64)") &&
         ensure_plain_decl(b, "R:getline", "declare i64 @getline(ptr, ptr, ptr)") &&
         ensure_plain_decl(b, "R:remove", "declare i32 @remove(ptr)") &&
         ensure_plain_decl(b, "R:rename", "declare i32 @rename(ptr, ptr)") &&
         ensure_plain_decl(b, "R:mkdir", "declare i32 @mkdir(ptr, i32)") &&
         ensure_plain_decl(b, "R:rmdir", "declare i32 @rmdir(ptr)") &&
         ensure_plain_decl(b, "R:errno_location", "declare ptr @__errno_location()") &&
         ensure_plain_decl(b, "R:stdin", "@stdin = external global ptr");
}
static bool ensure_args_decls(bctx *b) {
  return ensure_plain_decl(b, "R:memcpy", "declare ptr @memcpy(ptr, ptr, i64)") &&
         ensure_plain_decl(b, "R:strlen", "declare i64 @strlen(ptr)") &&
         ensure_plain_decl(b, "R:getenv", "declare ptr @getenv(ptr)") &&
         ensure_plain_decl(b, "R:setenv", "declare i32 @setenv(ptr, ptr, i32)") &&
         ensure_plain_decl(b, "R:unsetenv", "declare i32 @unsetenv(ptr)") &&
         ensure_plain_decl(b, "R:anl_env_count", "declare i64 @anl_env_count()") &&
         ensure_plain_decl(b, "R:anl_env_entry_at", "declare ptr @anl_env_entry_at(i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_process_free_buf", "declare void @anl_process_free_buf(ptr)");
}
static bool ensure_process_decls(bctx *b) {
  return ensure_plain_decl(b, "R:system", "declare i32 @system(ptr)") &&
         ensure_plain_decl(b, "R:getpid", "declare i32 @getpid()") &&
         ensure_plain_decl(b, "R:getcwd", "declare ptr @getcwd(ptr, i64)") &&
         ensure_plain_decl(b, "R:strlen", "declare i64 @strlen(ptr)") &&
         ensure_plain_decl(b, "R:memcpy", "declare ptr @memcpy(ptr, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_process_chdir", "declare i64 @anl_process_chdir(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_process_capture", "declare i64 @anl_process_capture(ptr, i64, ptr, i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_process_result_error", "declare i64 @anl_process_result_error(i64)") &&
         ensure_plain_decl(b, "R:anl_process_result_exit_code", "declare i64 @anl_process_result_exit_code(i64)") &&
         ensure_plain_decl(b, "R:anl_process_result_signal", "declare i64 @anl_process_result_signal(i64)") &&
         ensure_plain_decl(b, "R:anl_process_result_string", "declare ptr @anl_process_result_string(i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_process_result_free", "declare i32 @anl_process_result_free(i64)") &&
         ensure_plain_decl(b, "R:anl_process_spawn_child", "declare i64 @anl_process_spawn_child(ptr, i64, ptr, i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_process_child_info", "declare i64 @anl_process_child_info(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_process_child_wait", "declare i64 @anl_process_child_wait(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_process_child_close_io", "declare i32 @anl_process_child_close_io(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_process_child_free", "declare i32 @anl_process_child_free(i64)") &&
         ensure_plain_decl(b, "R:anl_process_kill_pid", "declare i64 @anl_process_kill_pid(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_process_signal_set", "declare i64 @anl_process_signal_set(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_process_child_write", "declare i64 @anl_process_child_write(i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_process_free_buf", "declare void @anl_process_free_buf(ptr)");
}
static bool ensure_json_decls(bctx *b) {
  return add_decl(b, "T:anl.coro.state",
                  "%anl.coro.state = type { i32, i32, i64, i64, i64, i64, ptr }") &&
         add_decl(b, "T:anl.coro.slot",
                  "%anl.coro.slot = type { i8, i8, i8, i8, i32 }") &&
         ensure_plain_decl(b, "R:memcpy", "declare ptr @memcpy(ptr, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_regex_compile", "declare ptr @anl_regex_compile(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_regex_free", "declare void @anl_regex_free(ptr)") &&
         ensure_plain_decl(b, "R:anl_regex_match", "declare i64 @anl_regex_match(ptr, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_regex_match_span", "declare i64 @anl_regex_match_span(ptr, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_zlib_compress", "declare ptr @anl_zlib_compress(ptr, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_zlib_decompress", "declare ptr @anl_zlib_decompress(ptr, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_zlib_free", "declare void @anl_zlib_free(ptr)") &&
         ensure_plain_decl(b, "R:anl_gzip_compress", "declare ptr @anl_gzip_compress(ptr, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_gzip_decompress", "declare ptr @anl_gzip_decompress(ptr, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_sha256_hex", "declare i64 @anl_crypto_sha256_hex(ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_hmac_sha256_hex", "declare i64 @anl_crypto_hmac_sha256_hex(ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_sha1_hex", "declare i64 @anl_crypto_sha1_hex(ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_hmac_sha1_hex", "declare i64 @anl_crypto_hmac_sha1_hex(ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_aes_gcm_encrypt", "declare ptr @anl_crypto_aes_gcm_encrypt(ptr, i64, ptr, i64, ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_aes_gcm_decrypt", "declare ptr @anl_crypto_aes_gcm_decrypt(ptr, i64, ptr, i64, ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_chacha20_poly1305_encrypt", "declare ptr @anl_crypto_chacha20_poly1305_encrypt(ptr, i64, ptr, i64, ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_chacha20_poly1305_decrypt", "declare ptr @anl_crypto_chacha20_poly1305_decrypt(ptr, i64, ptr, i64, ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_hkdf_sha256", "declare ptr @anl_crypto_hkdf_sha256(ptr, i64, ptr, i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_hkdf_sha512", "declare ptr @anl_crypto_hkdf_sha512(ptr, i64, ptr, i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_ct_equal", "declare i64 @anl_crypto_ct_equal(ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_zeroize", "declare void @anl_crypto_zeroize(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_random", "declare i64 @anl_crypto_random(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_sha512_hex", "declare i64 @anl_crypto_sha512_hex(ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_sha384_hex", "declare i64 @anl_crypto_sha384_hex(ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_hmac_sha512_hex", "declare i64 @anl_crypto_hmac_sha512_hex(ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_aes256_gcm_encrypt", "declare ptr @anl_crypto_aes256_gcm_encrypt(ptr, i64, ptr, i64, ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_aes256_gcm_decrypt", "declare ptr @anl_crypto_aes256_gcm_decrypt(ptr, i64, ptr, i64, ptr, i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_free", "declare void @anl_crypto_free(ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_pbkdf2_sha256_hex", "declare i64 @anl_crypto_pbkdf2_sha256_hex(ptr, i64, ptr, i64, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_ed25519_keygen", "declare i64 @anl_crypto_ed25519_keygen()") &&
         ensure_plain_decl(b, "R:anl_crypto_ed25519_key_from_seed", "declare i64 @anl_crypto_ed25519_key_from_seed(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_ed25519_public_key", "declare i64 @anl_crypto_ed25519_public_key(i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_ed25519_sign", "declare i64 @anl_crypto_ed25519_sign(i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_ed25519_verify", "declare i64 @anl_crypto_ed25519_verify(ptr, i64, ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_ed25519_free", "declare void @anl_crypto_ed25519_free(i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_x25519_keygen", "declare i64 @anl_crypto_x25519_keygen()") &&
         ensure_plain_decl(b, "R:anl_crypto_x25519_key_from_secret", "declare i64 @anl_crypto_x25519_key_from_secret(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_crypto_x25519_public_key", "declare i64 @anl_crypto_x25519_public_key(i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_x25519_shared_secret", "declare i64 @anl_crypto_x25519_shared_secret(i64, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_crypto_x25519_free", "declare void @anl_crypto_x25519_free(i64)") &&
         ensure_plain_decl(b, "R:anl_backend_name_copy", "declare i64 @anl_backend_name_copy(ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_backend_is", "declare i64 @anl_backend_is(ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_net_tcp_connect", "declare ptr @anl_net_tcp_connect(ptr, i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_tcp_listen", "declare ptr @anl_net_tcp_listen(ptr, i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_udp_connect", "declare ptr @anl_net_udp_connect(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_udp_bind", "declare ptr @anl_net_udp_bind(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_udp_recvfrom", "declare i64 @anl_net_udp_recvfrom(ptr, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_udp_send_last", "declare i64 @anl_net_udp_send_last(ptr, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_net_local_port", "declare i64 @anl_net_local_port(ptr)") &&
         ensure_plain_decl(b, "R:anl_net_tcp_accept", "declare ptr @anl_net_tcp_accept(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_net_send", "declare i64 @anl_net_send(ptr, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_recv", "declare i64 @anl_net_recv(ptr, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_wait", "declare i64 @anl_net_wait(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_handle_fd", "declare i64 @anl_net_handle_fd(ptr)") &&
         ensure_plain_decl(b, "R:anl_net_wrap_fd", "declare ptr @anl_net_wrap_fd(i64)") &&
         ensure_plain_decl(b, "R:anl_net_close", "declare void @anl_net_close(ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_connect", "declare ptr @anl_tls_connect(ptr, i64, i64, i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_connect_alpn", "declare ptr @anl_tls_connect_alpn(ptr, i64, i64, i64, ptr, i64, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_listen", "declare ptr @anl_tls_listen(ptr, i64, i64, i64, ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_listen_alpn", "declare ptr @anl_tls_listen_alpn(ptr, i64, i64, i64, ptr, i64, ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_listen_add_sni", "declare i64 @anl_tls_listen_add_sni(ptr, ptr, i64, ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_listen_set_client_ca", "declare i64 @anl_tls_listen_set_client_ca(ptr, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_server_ctx_add_sni", "declare i64 @anl_tls_mem_server_ctx_add_sni(ptr, ptr, i64, ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_server_ctx_set_client_ca", "declare i64 @anl_tls_mem_server_ctx_set_client_ca(ptr, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_accept", "declare ptr @anl_tls_accept(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_send", "declare i64 @anl_tls_send(ptr, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_recv", "declare i64 @anl_tls_recv(ptr, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_close", "declare void @anl_tls_close(ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_query_string", "declare i64 @anl_tls_query_string(ptr, i64, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_query_int", "declare i64 @anl_tls_query_int(ptr, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_last_error", "declare i64 @anl_tls_last_error()") &&
         ensure_plain_decl(b, "R:anl_tls_x509_parse", "declare ptr @anl_tls_x509_parse(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_x509_free", "declare void @anl_tls_x509_free(ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_x509_verify", "declare i64 @anl_tls_x509_verify(ptr, i64, i64, ptr, i64, i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_connect_session", "declare ptr @anl_tls_connect_session(ptr, i64, i64, i64, ptr, i64, i64, ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_client_new", "declare ptr @anl_tls_mem_client_new(ptr, i64, ptr, i64, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_server_ctx_new", "declare ptr @anl_tls_mem_server_ctx_new(ptr, i64, ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_server_ctx_free", "declare void @anl_tls_mem_server_ctx_free(ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_server_new", "declare ptr @anl_tls_mem_server_new(ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_step", "declare ptr @anl_tls_mem_step(ptr, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_read_step", "declare ptr @anl_tls_mem_read_step(ptr, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_write_step", "declare ptr @anl_tls_mem_write_step(ptr, ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_take_out", "declare ptr @anl_tls_mem_take_out(ptr, ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_handshake_done", "declare i64 @anl_tls_mem_handshake_done(ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_set_deadline", "declare i64 @anl_tls_mem_set_deadline(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_mem_deadline_remaining", "declare i64 @anl_tls_mem_deadline_remaining(ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_session_ticket", "declare ptr @anl_tls_session_ticket(ptr, ptr)") &&
         ensure_plain_decl(b, "R:anl_tls_session_set", "declare i64 @anl_tls_session_set(ptr, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_tls_free_buf", "declare void @anl_tls_free_buf(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_time_format_utc", "declare i64 @anl_time_format_utc(i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_time_utc_part", "declare i64 @anl_time_utc_part(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_parse_f64", "declare i64 @anl_parse_f64(ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_net_resolve", "declare i64 @anl_net_resolve(ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_net_unix_listen", "declare ptr @anl_net_unix_listen(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_unix_connect", "declare ptr @anl_net_unix_connect(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_net_unix_accept", "declare ptr @anl_net_unix_accept(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_net_unix_dgram_bind", "declare ptr @anl_net_unix_dgram_bind(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_net_unix_dgram_connect", "declare ptr @anl_net_unix_dgram_connect(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_net_unix_dgram_send_to", "declare i64 @anl_net_unix_dgram_send_to(ptr, ptr, i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_async_new", "declare ptr @anl_async_new()") &&
         ensure_plain_decl(b, "R:anl_async_close", "declare void @anl_async_close(ptr)") &&
         ensure_plain_decl(b, "R:anl_async_add", "declare i64 @anl_async_add(ptr, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_async_remove", "declare i64 @anl_async_remove(ptr, ptr)") &&
         ensure_plain_decl(b, "R:anl_async_wait", "declare i64 @anl_async_wait(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_async_ready_handle", "declare i64 @anl_async_ready_handle(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_async_ready_events", "declare i64 @anl_async_ready_events(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_async_wake_new", "declare ptr @anl_async_wake_new(ptr)") &&
         ensure_plain_decl(b, "R:anl_async_wake", "declare i64 @anl_async_wake(ptr)") &&
         ensure_plain_decl(b, "R:anl_async_stop", "declare i64 @anl_async_stop(ptr)") &&
         ensure_plain_decl(b, "R:anl_async_stopped", "declare i64 @anl_async_stopped(ptr)") &&
         ensure_plain_decl(b, "R:anl_async_wake_close", "declare i64 @anl_async_wake_close(ptr)") &&
         ensure_plain_decl(b, "R:anl_timer_new", "declare ptr @anl_timer_new(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_timer_read", "declare i64 @anl_timer_read(ptr)") &&
         ensure_plain_decl(b, "R:anl_timer_handle_fd", "declare i64 @anl_timer_handle_fd(ptr)") &&
         ensure_plain_decl(b, "R:anl_timer_close", "declare void @anl_timer_close(ptr)") &&
         ensure_plain_decl(b, "R:anl_coro_new", "declare ptr @anl_coro_new(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_new_typed", "declare ptr @anl_coro_new_typed(i64, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_free", "declare void @anl_coro_free(ptr)") &&
         ensure_plain_decl(b, "R:anl_coro_get_state", "declare i64 @anl_coro_get_state(ptr)") &&
         ensure_plain_decl(b, "R:anl_coro_set_state", "declare void @anl_coro_set_state(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_get", "declare i64 @anl_coro_slot_get(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_set", "declare i64 @anl_coro_slot_set(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_get_typed", "declare i64 @anl_coro_slot_get_typed(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_set_typed", "declare i64 @anl_coro_slot_set_typed(ptr, i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_get_string", "declare { ptr, i64 } @anl_coro_slot_get_string(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_set_string", "declare i64 @anl_coro_slot_set_string(ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_type", "declare i64 @anl_coro_slot_type(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_width", "declare i64 @anl_coro_slot_width(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_align", "declare i64 @anl_coro_slot_align(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_slot_offset", "declare i64 @anl_coro_slot_offset(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_coro_data_offset", "declare i64 @anl_coro_data_offset(ptr)") &&
         ensure_plain_decl(b, "R:anl_coro_data_size", "declare i64 @anl_coro_data_size(ptr)") &&
         ensure_plain_decl(b, "R:anl_coro_get_done", "declare i64 @anl_coro_get_done(ptr)") &&
         ensure_plain_decl(b, "R:anl_coro_set_done", "declare void @anl_coro_set_done(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_fs_list_dir", "declare ptr @anl_fs_list_dir(ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_fs_realpath", "declare ptr @anl_fs_realpath(ptr, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_fs_free", "declare void @anl_fs_free(ptr)") &&
         ensure_plain_decl(b, "R:anl_fs_kind", "declare i64 @anl_fs_kind(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_fs_mtime", "declare i64 @anl_fs_mtime(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_fs_mode", "declare i64 @anl_fs_mode(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_fs_walk", "declare ptr @anl_fs_walk(ptr, i64, i64, i64, ptr)") &&
         ensure_plain_decl(b, "R:anl_fs_chmod", "declare i64 @anl_fs_chmod(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_fs_symlink", "declare i64 @anl_fs_symlink(ptr, i64, ptr, i64)");
}
static bool ensure_time_decls(bctx *b) {
  return ensure_plain_decl(b, "R:time", "declare i64 @time(ptr)") &&
         ensure_plain_decl(b, "R:clock_gettime", "declare i32 @clock_gettime(i32, ptr)") &&
         ensure_plain_decl(b, "R:nanosleep", "declare i32 @nanosleep(ptr, ptr)") &&
         ensure_plain_decl(b, "R:anl_time_local_offset_minutes", "declare i64 @anl_time_local_offset_minutes(i64, i64)");
}
static bool ensure_os_decls(bctx *b) {
  return ensure_plain_decl(b, "R:anl_os_epoll_create", "declare i64 @anl_os_epoll_create()") &&
         ensure_plain_decl(b, "R:anl_os_epoll_add", "declare i32 @anl_os_epoll_add(i64, i64, i32, i64)") &&
         ensure_plain_decl(b, "R:anl_os_epoll_mod", "declare i32 @anl_os_epoll_mod(i64, i64, i32, i64)") &&
         ensure_plain_decl(b, "R:anl_os_epoll_del", "declare i32 @anl_os_epoll_del(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_epoll_wait", "declare i64 @anl_os_epoll_wait(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_epoll_event_token", "declare i64 @anl_os_epoll_event_token(i64)") &&
         ensure_plain_decl(b, "R:anl_os_epoll_event_events", "declare i32 @anl_os_epoll_event_events(i64)") &&
         ensure_plain_decl(b, "R:anl_os_eventfd_create", "declare i64 @anl_os_eventfd_create()") &&
         ensure_plain_decl(b, "R:anl_os_eventfd_signal", "declare i32 @anl_os_eventfd_signal(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_eventfd_drain", "declare i64 @anl_os_eventfd_drain(i64)") &&
         ensure_plain_decl(b, "R:anl_os_fd_close", "declare i32 @anl_os_fd_close(i64)") &&
         ensure_plain_decl(b, "R:anl_os_fd_set_nonblock", "declare i32 @anl_os_fd_set_nonblock(i64)") &&
         ensure_plain_decl(b, "R:anl_os_errno", "declare i64 @anl_os_errno()") &&
         ensure_plain_decl(b, "R:anl_os_set_errno", "declare i64 @anl_os_set_errno(i64)") &&
         ensure_plain_decl(b, "R:anl_os_read", "declare i64 @anl_os_read(i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_read_into", "declare i64 @anl_os_read_into(i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_recv_into", "declare i64 @anl_os_recv_into(i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_fail_einval", "declare i64 @anl_os_fail_einval()") &&
         ensure_plain_decl(b, "R:anl_os_write", "declare i64 @anl_os_write(i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_file_open_read", "declare i64 @anl_os_file_open_read(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_file_open_write", "declare i64 @anl_os_file_open_write(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_file_open_append", "declare i64 @anl_os_file_open_append(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_file_open_rw", "declare i64 @anl_os_file_open_rw(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_file_open_exclusive", "declare i64 @anl_os_file_open_exclusive(ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_file_open_dir", "declare i64 @anl_os_file_open_dir(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_pread", "declare i64 @anl_os_pread(i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_pwrite", "declare i64 @anl_os_pwrite(i64, ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_ftruncate", "declare i32 @anl_os_ftruncate(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_truncate", "declare i32 @anl_os_truncate(ptr, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_fsync", "declare i32 @anl_os_fsync(i64)") &&
         ensure_plain_decl(b, "R:anl_os_fdatasync", "declare i32 @anl_os_fdatasync(i64)") &&
         ensure_plain_decl(b, "R:anl_os_chmod", "declare i32 @anl_os_chmod(ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_fchmod", "declare i32 @anl_os_fchmod(i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_chown", "declare i32 @anl_os_chown(ptr, i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_fchown", "declare i32 @anl_os_fchown(i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_flock", "declare i64 @anl_os_flock(i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_fcntl_lock", "declare i64 @anl_os_fcntl_lock(i64, i32, i32, i32, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_seek", "declare i64 @anl_os_seek(i64, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_socket_stream", "declare i64 @anl_os_socket_stream(i32)") &&
         ensure_plain_decl(b, "R:anl_os_socket_dgram", "declare i64 @anl_os_socket_dgram(i32)") &&
         ensure_plain_decl(b, "R:anl_os_bind_v4", "declare i32 @anl_os_bind_v4(i64, ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_listen", "declare i32 @anl_os_listen(i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_accept", "declare i64 @anl_os_accept(i64)") &&
         ensure_plain_decl(b, "R:anl_os_connect_v4", "declare i64 @anl_os_connect_v4(i64, ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_sendto_v4", "declare i64 @anl_os_sendto_v4(i64, ptr, i64, ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_recvfrom_v4", "declare i64 @anl_os_recvfrom_v4(i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_recvfrom_v4_peer_ip", "declare i64 @anl_os_recvfrom_v4_peer_ip(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_recvfrom_v4_peer_port", "declare i64 @anl_os_recvfrom_v4_peer_port()") &&
         ensure_plain_decl(b, "R:anl_os_send", "declare i64 @anl_os_send(i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_recv", "declare i64 @anl_os_recv(i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_local_port", "declare i64 @anl_os_local_port(i64)") &&
         ensure_plain_decl(b, "R:anl_os_set_reuseaddr", "declare i32 @anl_os_set_reuseaddr(i64)") &&
         ensure_plain_decl(b, "R:anl_os_setsockopt", "declare i64 @anl_os_setsockopt(i64, i32, i32, i32)") &&
         ensure_plain_decl(b, "R:anl_os_setsockopt_ip_mreq", "declare i64 @anl_os_setsockopt_ip_mreq(i64, i32, ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_setsockopt_ip_u8", "declare i64 @anl_os_setsockopt_ip_u8(i64, i32, i32)") &&
         ensure_plain_decl(b, "R:anl_os_getsockopt_ip_u8", "declare i64 @anl_os_getsockopt_ip_u8(i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_socket_error", "declare i64 @anl_os_socket_error(i64)") &&
         ensure_plain_decl(b, "R:anl_os_shutdown", "declare i32 @anl_os_shutdown(i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_pipe", "declare i64 @anl_os_pipe()") &&
         ensure_plain_decl(b, "R:anl_os_pipe_write", "declare i64 @anl_os_pipe_write()") &&
         ensure_plain_decl(b, "R:anl_os_dup", "declare i64 @anl_os_dup(i64)") &&
         ensure_plain_decl(b, "R:anl_os_dup2", "declare i64 @anl_os_dup2(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_fcntl", "declare i64 @anl_os_fcntl(i64, i32, i64)") &&
         ensure_plain_decl(b, "R:anl_os_stat_size", "declare i64 @anl_os_stat_size(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_stat_mode", "declare i64 @anl_os_stat_mode(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_stat_mtime", "declare i64 @anl_os_stat_mtime(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_stat_kind", "declare i64 @anl_os_stat_kind(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_fstat_size", "declare i64 @anl_os_fstat_size(i64)") &&
         ensure_plain_decl(b, "R:anl_os_fstat_mode", "declare i64 @anl_os_fstat_mode(i64)") &&
         ensure_plain_decl(b, "R:anl_os_fstat_mtime", "declare i64 @anl_os_fstat_mtime(i64)") &&
         ensure_plain_decl(b, "R:anl_os_fstat_kind", "declare i64 @anl_os_fstat_kind(i64)") &&
         ensure_plain_decl(b, "R:anl_os_rename", "declare i32 @anl_os_rename(ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_unlink", "declare i32 @anl_os_unlink(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_mkdir", "declare i32 @anl_os_mkdir(ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_rmdir", "declare i32 @anl_os_rmdir(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_symlink", "declare i32 @anl_os_symlink(ptr, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_setup", "declare i64 @anl_os_io_uring_setup(i32, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_enter", "declare i64 @anl_os_io_uring_enter(i64, i32, i32, i32)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_register", "declare i64 @anl_os_io_uring_register(i64, i32, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_mmap_shared", "declare i64 @anl_os_mmap_shared(i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_munmap", "declare i32 @anl_os_munmap(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_init", "declare i64 @anl_os_io_uring_init(i32)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_prep_nop", "declare i64 @anl_os_io_uring_prep_nop(i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_prep_timeout", "declare i64 @anl_os_io_uring_prep_timeout(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_prep_read", "declare i64 @anl_os_io_uring_prep_read(i64, i64, i64, i32, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_prep_write", "declare i64 @anl_os_io_uring_prep_write(i64, i64, i64, i32, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_prep_poll", "declare i64 @anl_os_io_uring_prep_poll(i64, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_prep_close", "declare i64 @anl_os_io_uring_prep_close(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_prep_accept", "declare i64 @anl_os_io_uring_prep_accept(i64, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_prep_connect", "declare i64 @anl_os_io_uring_prep_connect(i64, i64, ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_submit", "declare i64 @anl_os_io_uring_submit(i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_peek", "declare i64 @anl_os_io_uring_peek(i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_result", "declare i64 @anl_os_io_uring_result(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_user_data", "declare i64 @anl_os_io_uring_user_data(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_io_uring_destroy", "declare i32 @anl_os_io_uring_destroy(i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_create", "declare i64 @anl_os_kqueue_create()") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_close", "declare i32 @anl_os_kqueue_close(i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_add", "declare i32 @anl_os_kqueue_add(i64, i64, i32, i32, i32, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_remove", "declare i32 @anl_os_kqueue_remove(i64, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_wait", "declare i64 @anl_os_kqueue_wait(i64, i32, i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_event_token", "declare i64 @anl_os_kqueue_event_token(i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_event_filter", "declare i32 @anl_os_kqueue_event_filter(i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_event_flags", "declare i32 @anl_os_kqueue_event_flags(i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_event_data", "declare i64 @anl_os_kqueue_event_data(i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_timer_set", "declare i32 @anl_os_kqueue_timer_set(i64, i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_kqueue_user_trigger", "declare i32 @anl_os_kqueue_user_trigger(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_create", "declare i64 @anl_os_iocp_create(i32)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_associate", "declare i32 @anl_os_iocp_associate(i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_post", "declare i32 @anl_os_iocp_post(i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_cancel", "declare i32 @anl_os_iocp_cancel(i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_wait", "declare i64 @anl_os_iocp_wait(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_event_key", "declare i64 @anl_os_iocp_event_key(i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_event_bytes", "declare i64 @anl_os_iocp_event_bytes(i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_event_status", "declare i64 @anl_os_iocp_event_status(i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_event_token", "declare i64 @anl_os_iocp_event_token(i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_close", "declare i32 @anl_os_iocp_close(i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_overlapped_recv", "declare i32 @anl_os_iocp_overlapped_recv(i64, i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_overlapped_send", "declare i32 @anl_os_iocp_overlapped_send(i64, i64, ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_overlapped_accept", "declare i32 @anl_os_iocp_overlapped_accept(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_overlapped_connect", "declare i32 @anl_os_iocp_overlapped_connect(i64, i64, ptr, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_event_fd", "declare i64 @anl_os_iocp_event_fd(i64)") &&
         ensure_plain_decl(b, "R:anl_os_iocp_recv_data", "declare i64 @anl_os_iocp_recv_data(i64, ptr, i64)");
}
static bool ensure_sync_decls(bctx *b) {
  return ensure_plain_decl(b, "R:anl_sync_atomic_new_u64", "declare i64 @anl_sync_atomic_new_u64(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_new_u32", "declare i64 @anl_sync_atomic_new_u32(i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_free", "declare i32 @anl_sync_atomic_free(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_load_u64", "declare i64 @anl_sync_atomic_load_u64(i64, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_load_u32", "declare i32 @anl_sync_atomic_load_u32(i64, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_store_u64", "declare i32 @anl_sync_atomic_store_u64(i64, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_store_u32", "declare i32 @anl_sync_atomic_store_u32(i64, i32, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_add_u64", "declare i64 @anl_sync_atomic_add_u64(i64, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_sub_u64", "declare i64 @anl_sync_atomic_sub_u64(i64, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_add_u32", "declare i32 @anl_sync_atomic_add_u32(i64, i32, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_sub_u32", "declare i32 @anl_sync_atomic_sub_u32(i64, i32, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_cas_u64", "declare i32 @anl_sync_atomic_cas_u64(i64, i64, i64, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_atomic_cas_u32", "declare i32 @anl_sync_atomic_cas_u32(i64, i32, i32, i32)") &&
         ensure_plain_decl(b, "R:anl_sync_mutex_new", "declare i64 @anl_sync_mutex_new()") &&
         ensure_plain_decl(b, "R:anl_sync_mutex_free", "declare i32 @anl_sync_mutex_free(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_mutex_lock", "declare i32 @anl_sync_mutex_lock(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_mutex_try_lock", "declare i32 @anl_sync_mutex_try_lock(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_mutex_unlock", "declare i32 @anl_sync_mutex_unlock(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_condvar_new", "declare i64 @anl_sync_condvar_new()") &&
         ensure_plain_decl(b, "R:anl_sync_condvar_free", "declare i32 @anl_sync_condvar_free(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_condvar_signal", "declare i32 @anl_sync_condvar_signal(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_condvar_broadcast", "declare i32 @anl_sync_condvar_broadcast(i64)") &&
         ensure_plain_decl(b, "R:anl_sync_condvar_wait", "declare i32 @anl_sync_condvar_wait(i64, i64)") &&
         ensure_plain_decl(b, "R:anl_sync_thread_id", "declare i64 @anl_sync_thread_id()") &&
         ensure_plain_decl(b, "R:anl_sync_tls_get", "declare i64 @anl_sync_tls_get(i32)") &&
         ensure_plain_decl(b, "R:anl_sync_tls_set", "declare i32 @anl_sync_tls_set(i32, i64)");
}
static bool ensure_thread_decls(bctx *b) {
  return ensure_plain_decl(b, "R:anl_thread_spawn", "declare i64 @anl_thread_spawn(ptr, i64)") &&
         ensure_plain_decl(b, "R:anl_thread_join", "declare i64 @anl_thread_join(i64)");
}
static bool ensure_vec_decls(bctx *b) {
  return ensure_plain_decl(b, "R:realloc", "declare ptr @realloc(ptr, i64)");
}
static bool ensure_bytes_decls(bctx *b) {
  return ensure_plain_decl(b, "R:realloc", "declare ptr @realloc(ptr, i64)") &&
         ensure_plain_decl(b, "I:memmove", "declare void @llvm.memmove.p0.p0.i64(ptr, ptr, i64, i1)") &&
         ensure_plain_decl(b, "I:memset", "declare void @llvm.memset.p0.i64(ptr, i8, i64, i1)");
}
static bool cstr_operand(bfn *f, const anl_sexpr *s, const char **name) {
  if (!s || s->kind != ANL_SEXPR_STRING) return bfail(f->b, s, "expected string literal");
  char *n = add_cstring(f->b, s->as.string.data, s->as.string.len);
  if (!n) return false;
  *name = n;
  return true;
}
static const anl_ffi_binding *lookup_bind(bfn *f, const anl_sexpr *id) {
  if (!f->b->ffi || !is_atom(id)) { bfail(f->b, id, "FFI environment required"); return NULL; }
  const anl_ffi_binding *bnd = anl_ffi_find_binding(f->b->ffi, id->as.atom.data, id->as.atom.len);
  if (!bnd) bfail(f->b, id, "unknown FFI binding");
  return bnd;
}
static bool ffi_desc_from_type(bfn *f, const anl_sexpr *cty,
                               const anl_ffi_type_desc **out_desc,
                               const anl_ffi_binding **out_bind) {
  if (!is_list(cty) || cty->as.list.len != 3 ||
      !atom_eq(cty->as.list.items[0], "ffi") ||
      !is_atom(cty->as.list.items[1]) || !is_atom(cty->as.list.items[2])) {
    return false;
  }
  const anl_ffi_binding *bnd = lookup_bind(f, cty->as.list.items[1]);
  if (bnd == NULL) {
    return false;
  }
  const anl_ffi_type_desc *desc = anl_ffi_find_type_desc(
      bnd, cty->as.list.items[2]->as.atom.data,
      cty->as.list.items[2]->as.atom.len);
  if (desc == NULL) {
    bfail(f->b, cty, "unknown FFI aggregate type");
    return false;
  }
  *out_desc = desc;
  *out_bind = bnd;
  return true;
}

static bool ffi_abi_classes_count(const anl_ffi_type *ft, unsigned *gp,
                                  unsigned *sse) {
  anl_ffi_abi_type abi;
  if (!anl_ffi_classify_aggregate(ft, &abi) || abi.memory) {
    return false;
  }
  unsigned g = 0u;
  unsigned v = 0u;
  for (unsigned c = 0u; c < abi.eightbytes; ++c) {
    if (abi.cls[c] == ANL_FFI_ABI_SSE) {
      v += 1u;
    } else {
      g += 1u;
    }
  }
  *gp = g;
  *sse = v;
  return true;
}

static bool ffi_sig_append(anl_buf *sig, const char *ty) {
  if (sig == NULL) {
    return true;
  }
  if (sig->len > 0u && !anl_buf_append(sig, ", ", 2)) {
    return false;
  }
  return anl_buf_append(sig, ty, strlen(ty));
}

static bool emit_ffi_param_abi(bfn *f, bctx *b, const anl_ffi_type *ft,
                               const char *val, const char *vty,
                               anl_buf *pts, anl_buf *args, anl_buf *sig,
                               bool *first, unsigned *gp_left,
                               unsigned *sse_left) {
  if (ft->kind == ANL_FFI_AGGREGATE) {
    char *ity = ffi_ll(b, ft);
    if (!ity) return false;
    const bool explicit_agg = ffi_is_explicit_aggregate(ft);
    const size_t agg_align = ft->align ? ft->align : 1u;
    const char *store_ty = vty != NULL ? vty : ity;
    bool byval = ft->size > 16u;
    if (!byval) {
      unsigned need_gp = 0u;
      unsigned need_sse = 0u;
      if (ffi_abi_classes_count(ft, &need_gp, &need_sse)) {
        if (need_gp > *gp_left || need_sse > *sse_left) {
          byval = true;
        } else {
          *gp_left -= need_gp;
          *sse_left -= need_sse;
        }
      }
    }
    if (byval) {
      char *slot = new_val(f);
      if (!slot) return false;
      if (explicit_agg) {
        em(f, "  %s = alloca %s, align %zu", slot, ity, agg_align);
        em(f, "  store %s %s, ptr %s, align %zu", store_ty, val, slot,
           agg_align);
      } else {
        em(f, "  %s = alloca %s", slot, ity);
        em(f, "  store %s %s, ptr %s", store_ty, val, slot);
      }
      if ((pts != NULL &&
           !(explicit_agg
                 ? b_append(b, pts, "%sptr byval(%s) align %zu",
                            *first ? "" : ", ", ity, agg_align)
                 : b_append(b, pts, "%sptr byval(%s)", *first ? "" : ", ",
                            ity))) ||
          !(explicit_agg
                ? b_append(b, args, "%sptr byval(%s) align %zu %s",
                           *first ? "" : ", ", ity, agg_align, slot)
                : b_append(b, args, "%sptr byval(%s) %s",
                           *first ? "" : ", ", ity, slot)) ||
          !ffi_sig_append(sig, "ptr")) {
        return false;
      }
    } else {
      char *pt = ffi_abi_ll(b, ft);
      if (!pt) return false;
      const char *cv = val;
      if (strcmp(store_ty, pt) != 0) {
        char *slot = new_val(f);
        if (!slot) return false;
        if (explicit_agg) {
          em(f, "  %s = alloca %s, align %zu", slot, ity, agg_align);
          em(f, "  store %s %s, ptr %s, align %zu", store_ty, val, slot,
             agg_align);
        } else {
          em(f, "  %s = alloca %s", slot, ity);
          em(f, "  store %s %s, ptr %s", store_ty, val, slot);
        }
        char *abi_v = new_val(f);
        if (!abi_v) return false;
        if (explicit_agg) {
          em(f, "  %s = load %s, ptr %s, align %zu", abi_v, pt, slot,
             agg_align);
        } else {
          em(f, "  %s = load %s, ptr %s", abi_v, pt, slot);
        }
        cv = abi_v;
      }
      if ((pts != NULL &&
           !b_append(b, pts, "%s%s", *first ? "" : ", ", pt)) ||
          !b_append(b, args, "%s%s %s", *first ? "" : ", ", pt, cv) ||
          !ffi_sig_append(sig, pt)) {
        return false;
      }
    }
    *first = false;
    return true;
  }
  if (ft->kind == ANL_FFI_FLOAT) {
    if (*sse_left > 0u) *sse_left -= 1u;
  } else if (ft->kind == ANL_FFI_INT || ft->kind == ANL_FFI_BOOL ||
             ft->kind == ANL_FFI_POINTER) {
    if (*gp_left > 0u) *gp_left -= 1u;
  }
  char *pt = ffi_ll(b, ft);
  if (!pt) return false;
  if ((pts != NULL &&
       !b_append(b, pts, "%s%s", *first ? "" : ", ", pt)) ||
      !b_append(b, args, "%s%s %s", *first ? "" : ", ", pt, val) ||
      !ffi_sig_append(sig, pt)) {
    return false;
  }
  *first = false;
  return true;
}

static bool ffi_promote_vararg(bfn *f, const anl_sexpr *arg,
                               char **io_vty, char **io_val,
                               const anl_sexpr *cty,
                               anl_ffi_type *out_ft) {
  memset(out_ft, 0, sizeof(*out_ft));
  const char *vty = *io_vty;
  char *val = *io_val;
  if (vty == NULL || val == NULL) {
    return false;
  }
  if (cty != NULL && is_list(cty) && cty->as.list.len == 3 &&
      atom_eq(cty->as.list.items[0], "ffi")) {
    const anl_ffi_type_desc *desc = NULL;
    const anl_ffi_binding *bnd = NULL;
    if (!ffi_desc_from_type(f, cty, &desc, &bnd) ||
        !anl_ffi_type_desc_info(desc, out_ft) || out_ft->size == 0u) {
      return false;
    }
    return true;
  }
  size_t ti = 0;
  if (cty == NULL && temp_index(arg, &ti) &&
      f->temp_ffi_desc[ti] != NULL) {
    if (!anl_ffi_type_desc_info(f->temp_ffi_desc[ti], out_ft) ||
        out_ft->size == 0u) {
      return false;
    }
    return true;
  }
  if (cty != NULL && is_list(cty) && cty->as.list.len >= 2 &&
      is_atom(cty->as.list.items[0]) &&
      (atom_eq(cty->as.list.items[0], "ptr") ||
       atom_eq(cty->as.list.items[0], "ptr-mut") ||
       atom_eq(cty->as.list.items[0], "rawptr") ||
       atom_eq(cty->as.list.items[0], "rawptr-mut"))) {
    if (strcmp(vty, "ptr") != 0) return false;
    out_ft->kind = ANL_FFI_POINTER;
    out_ft->bits = 64u;
    out_ft->size = 8u;
    out_ft->align = 8u;
    return true;
  }
  if (cty != NULL && is_atom(cty)) {
    if (atom_eq(cty, "ptr") || atom_eq(cty, "ptr-mut") ||
        atom_eq(cty, "rawptr") || atom_eq(cty, "rawptr-mut") ||
        atom_eq(cty, "__callback")) {
      if (strcmp(vty, "ptr") != 0) return false;
      out_ft->kind = ANL_FFI_POINTER;
      out_ft->bits = 64u;
      out_ft->size = 8u;
      out_ft->align = 8u;
      return true;
    }
    if (atom_eq(cty, "bool")) {
      if (strcmp(vty, "i1") == 0) {
        char *nv = new_val(f);
        if (!nv) return false;
        em(f, "  %s = zext i1 %s to i32", nv, val);
        *io_val = nv;
        *io_vty = "i32";
      } else if (strcmp(vty, "i8") == 0) {
        char *masked = new_val(f);
        if (!masked) return false;
        em(f, "  %s = and i8 %s, 1", masked, val);
        char *nv = new_val(f);
        if (!nv) return false;
        em(f, "  %s = zext i8 %s to i32", nv, masked);
        *io_val = nv;
        *io_vty = "i32";
      } else {
        return false;
      }
      out_ft->kind = ANL_FFI_INT;
      out_ft->bits = 32u;
      out_ft->is_signed = true;
      out_ft->size = 4u;
      out_ft->align = 4u;
      return true;
    }
    bool is_signed = false;
    bool narrow = false;
    if (atom_eq(cty, "i8")) { narrow = true; is_signed = true; }
    else if (atom_eq(cty, "u8")) { narrow = true; is_signed = false; }
    else if (atom_eq(cty, "i16")) { narrow = true; is_signed = true; }
    else if (atom_eq(cty, "u16")) { narrow = true; is_signed = false; }
    if (narrow) {
      if (strcmp(vty, "i8") != 0 && strcmp(vty, "i16") != 0) return false;
      char *nv = new_val(f);
      if (!nv) return false;
      em(f, "  %s = %s %s %s to i32", nv, is_signed ? "sext" : "zext",
         vty, val);
      *io_val = nv;
      *io_vty = "i32";
      out_ft->kind = ANL_FFI_INT;
      out_ft->bits = 32u;
      out_ft->is_signed = true;
      out_ft->size = 4u;
      out_ft->align = 4u;
      return true;
    }
    if (atom_eq(cty, "i32") || atom_eq(cty, "u32")) {
      if (strcmp(vty, "i32") != 0) return false;
      out_ft->kind = ANL_FFI_INT;
      out_ft->bits = 32u;
      out_ft->is_signed = atom_eq(cty, "i32");
      out_ft->size = 4u;
      out_ft->align = 4u;
      return true;
    }
    if (atom_eq(cty, "i64") || atom_eq(cty, "u64")) {
      if (strcmp(vty, "i64") != 0) return false;
      out_ft->kind = ANL_FFI_INT;
      out_ft->bits = 64u;
      out_ft->is_signed = atom_eq(cty, "i64");
      out_ft->size = 8u;
      out_ft->align = 8u;
      return true;
    }
    if (atom_eq(cty, "f32")) {
      if (strcmp(vty, "float") != 0) return false;
      char *nv = new_val(f);
      if (!nv) return false;
      em(f, "  %s = fpext float %s to double", nv, val);
      *io_val = nv;
      *io_vty = "double";
      out_ft->kind = ANL_FFI_FLOAT;
      out_ft->bits = 64u;
      out_ft->size = 8u;
      out_ft->align = 8u;
      return true;
    }
    if (atom_eq(cty, "f64")) {
      if (strcmp(vty, "double") != 0) return false;
      out_ft->kind = ANL_FFI_FLOAT;
      out_ft->bits = 64u;
      out_ft->size = 8u;
      out_ft->align = 8u;
      return true;
    }
  }
  if (cty == NULL) {
    if (strcmp(vty, "i1") == 0) {
      char *nv = new_val(f);
      if (!nv) return false;
      em(f, "  %s = zext i1 %s to i32", nv, val);
      *io_val = nv;
      *io_vty = "i32";
      out_ft->kind = ANL_FFI_INT;
      out_ft->bits = 32u;
      out_ft->is_signed = true;
      out_ft->size = 4u;
      out_ft->align = 4u;
      return true;
    }
    if (strcmp(vty, "i8") == 0 || strcmp(vty, "i16") == 0) {
      char *nv = new_val(f);
      if (!nv) return false;
      em(f, "  %s = sext %s %s to i32", nv, vty, val);
      *io_val = nv;
      *io_vty = "i32";
      out_ft->kind = ANL_FFI_INT;
      out_ft->bits = 32u;
      out_ft->is_signed = true;
      out_ft->size = 4u;
      out_ft->align = 4u;
      return true;
    }
    if (strcmp(vty, "i32") == 0) {
      out_ft->kind = ANL_FFI_INT;
      out_ft->bits = 32u;
      out_ft->is_signed = true;
      out_ft->size = 4u;
      out_ft->align = 4u;
      return true;
    }
    if (strcmp(vty, "i64") == 0) {
      out_ft->kind = ANL_FFI_INT;
      out_ft->bits = 64u;
      out_ft->is_signed = true;
      out_ft->size = 8u;
      out_ft->align = 8u;
      return true;
    }
    if (strcmp(vty, "float") == 0) {
      char *nv = new_val(f);
      if (!nv) return false;
      em(f, "  %s = fpext float %s to double", nv, val);
      *io_val = nv;
      *io_vty = "double";
      out_ft->kind = ANL_FFI_FLOAT;
      out_ft->bits = 64u;
      out_ft->size = 8u;
      out_ft->align = 8u;
      return true;
    }
    if (strcmp(vty, "double") == 0) {
      out_ft->kind = ANL_FFI_FLOAT;
      out_ft->bits = 64u;
      out_ft->size = 8u;
      out_ft->align = 8u;
      return true;
    }
    if (strcmp(vty, "ptr") == 0) {
      out_ft->kind = ANL_FFI_POINTER;
      out_ft->bits = 64u;
      out_ft->size = 8u;
      out_ft->align = 8u;
      return true;
    }
  }
  return false;
}

static bool ffi_emit_call_line(bfn *f, const char *res, const char *ret_ty,
                               const anl_buf *sig, bool variadic, bool direct,
                               const char *sym, size_t syml,
                               const anl_buf *args) {
  char *ft = NULL;
  const char *call_ty = ret_ty;
  if (variadic) {
    const size_t slen = sig != NULL ? sig->len : 0u;
    const char *sdata = slen > 0u ? (const char *)sig->data : "";
    ft = afmt(f->b, "%s (%.*s%s...)", ret_ty, (int)slen, sdata,
              slen > 0u ? ", " : "");
    if (!ft) return false;
    call_ty = ft;
  }
  const int alen = (int)(args != NULL ? args->len : 0u);
  const char *adata = args != NULL && args->len > 0u
                          ? (const char *)args->data
                          : "";
  if (direct) {
    if (res != NULL) {
      em(f, "  %s = call %s @\"%.*s\"(%.*s)", res, call_ty, (int)syml, sym,
         alen, adata);
    } else {
      em(f, "  call %s @\"%.*s\"(%.*s)", call_ty, (int)syml, sym, alen, adata);
    }
  } else {
    if (res != NULL) {
      em(f, "  %s = call %s %s(%.*s)", res, call_ty, sym, alen, adata);
    } else {
      em(f, "  call %s %s(%.*s)", call_ty, sym, alen, adata);
    }
  }
  return true;
}

static bool emit_ffi_call_expr(bfn *f, const anl_ffi_function *fn,
                               const anl_sexpr **arg_items, size_t arg_start,
                               size_t arg_count, const char *sym, size_t syml,
                               bool direct, const anl_ffi_binding *bnd,
                               char **ot, char **ov,
                               const anl_ffi_type_desc **ofdesc,
                               const anl_ffi_binding **ofbind) {
  bctx *b = f->b;
  if ((!fn->variadic && arg_count != fn->param_count) ||
      (fn->variadic && arg_count < fn->param_count)) {
    return bfail(b, NULL, "FFI call argument count");
  }
  const bool ret_agg = fn->ret.kind == ANL_FFI_AGGREGATE;
  const bool ret_large = ret_agg && fn->ret.size > 16u;
  char *ret_internal = NULL;
  char *ret_abi = NULL;
  char *sret_slot = NULL;
  anl_buf pts, args, sig;
  anl_buf_init(&pts);
  anl_buf_init(&args);
  anl_buf_init(&sig);
  bool first = true;
  unsigned gp_left = ret_large ? 5u : 6u;
  unsigned sse_left = 8u;
  if (ret_agg) {
    ret_internal = ffi_ll(b, &fn->ret);
    if (!ret_internal) goto fail;
    if (ret_large) {
      const bool explicit_ret = ffi_is_explicit_aggregate(&fn->ret);
      const size_t ret_align = fn->ret.align ? fn->ret.align : 1u;
      sret_slot = new_val(f);
      if (!sret_slot) goto fail;
      if (explicit_ret) {
        em(f, "  %s = alloca %s, align %zu", sret_slot, ret_internal,
           ret_align);
      } else {
        em(f, "  %s = alloca %s", sret_slot, ret_internal);
      }
      if (!(explicit_ret
                ? b_append(b, &pts, "ptr sret(%s) align %zu", ret_internal,
                           ret_align)
                : b_append(b, &pts, "ptr sret(%s)", ret_internal)) ||
          !(explicit_ret
                ? b_append(b, &args, "ptr sret(%s) align %zu %s", ret_internal,
                           ret_align, sret_slot)
                : b_append(b, &args, "ptr sret(%s) %s", ret_internal,
                           sret_slot)) ||
          !ffi_sig_append(&sig, "ptr")) {
        goto fail;
      }
      first = false;
    } else {
      ret_abi = ffi_abi_ll(b, &fn->ret);
      if (!ret_abi) goto fail;
    }
  }
  for (size_t i = 0; i < arg_count; ++i) {
    char *vty = NULL, *val = NULL;
    const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, arg_items[arg_start + i], &vty, &val, &cty)) {
      goto fail;
    }
    if (i < fn->param_count) {
      if (!emit_ffi_param_abi(f, b, &fn->params[i], val, vty, &pts, &args,
                              &sig, &first, &gp_left, &sse_left)) {
        goto fail;
      }
    } else {
      anl_ffi_type extra_ft;
      char *evty = vty;
      char *eval = val;
      if (!ffi_promote_vararg(f, arg_items[arg_start + i], &evty, &eval, cty,
                              &extra_ft)) {
        bfail(b, arg_items[arg_start + i],
              "unsupported variadic FFI argument type");
        goto fail;
      }
      if (!emit_ffi_param_abi(f, b, &extra_ft, eval, evty, NULL, &args, NULL,
                              &first, &gp_left, &sse_left)) {
        goto fail;
      }
    }
  }
  if (fn->ret.kind == ANL_FFI_VOID) {
    if (direct && !add_func_decl(b, sym, syml, "void", &pts, fn->variadic))
      goto fail;
    if (!ffi_emit_call_line(f, NULL, "void", &sig, fn->variadic, direct, sym,
                            syml, &args))
      goto fail;
    anl_buf_free(&pts);
    anl_buf_free(&args);
    anl_buf_free(&sig);
    return true;
  }
  if (ret_large) {
    if (direct && !add_func_decl(b, sym, syml, "void", &pts, fn->variadic))
      goto fail;
    if (!ffi_emit_call_line(f, NULL, "void", &sig, fn->variadic, direct, sym,
                            syml, &args))
      goto fail;
    char *v = new_val(f);
    if (!v) goto fail;
    if (ffi_is_explicit_aggregate(&fn->ret)) {
      em(f, "  %s = load %s, ptr %s, align %zu", v, ret_internal, sret_slot,
         fn->ret.align ? fn->ret.align : 1u);
    } else {
      em(f, "  %s = load %s, ptr %s", v, ret_internal, sret_slot);
    }
    anl_buf_free(&pts);
    anl_buf_free(&args);
    anl_buf_free(&sig);
    *ot = ret_internal;
    *ov = v;
    if (fn->ret.desc) { *ofdesc = fn->ret.desc; *ofbind = bnd; }
    return true;
  }
  const char *rty = ret_agg ? ret_abi : ffi_ll(b, &fn->ret);
  if (rty == NULL) goto fail;
  if (direct && !add_func_decl(b, sym, syml, rty, &pts, fn->variadic))
    goto fail;
  char *v = new_val(f);
  if (!v) goto fail;
  if (!ffi_emit_call_line(f, v, rty, &sig, fn->variadic, direct, sym, syml,
                          &args))
    goto fail;
  if (ret_agg) {
    char *internal_v = v;
    if (strcmp(rty, ret_internal) != 0) {
      const bool explicit_ret = ffi_is_explicit_aggregate(&fn->ret);
      const size_t ret_align = fn->ret.align ? fn->ret.align : 1u;
      char *slot = new_val(f);
      if (!slot) goto fail;
      if (explicit_ret) {
        em(f, "  %s = alloca %s, align %zu", slot, ret_internal, ret_align);
        em(f, "  store %s %s, ptr %s, align %zu", rty, v, slot, ret_align);
      } else {
        em(f, "  %s = alloca %s", slot, ret_internal);
        em(f, "  store %s %s, ptr %s", rty, v, slot);
      }
      internal_v = new_val(f);
      if (!internal_v) goto fail;
      if (explicit_ret) {
        em(f, "  %s = load %s, ptr %s, align %zu", internal_v, ret_internal,
           slot, ret_align);
      } else {
        em(f, "  %s = load %s, ptr %s", internal_v, ret_internal, slot);
      }
    }
    *ot = ret_internal;
    *ov = internal_v;
  } else {
    *ot = (char *)rty;
    *ov = v;
  }
  if (fn->ret.kind == ANL_FFI_AGGREGATE && fn->ret.desc) {
    *ofdesc = fn->ret.desc;
    *ofbind = bnd;
  }
  anl_buf_free(&pts);
  anl_buf_free(&args);
  anl_buf_free(&sig);
  return true;
fail:
  anl_buf_free(&pts);
  anl_buf_free(&args);
  anl_buf_free(&sig);
  return false;
}

static bool slice_bound_operand(bfn *f, const anl_sexpr *operand,
                                char **out_val, char **out_nonneg) {
  *out_val = NULL;
  *out_nonneg = NULL;
  size_t ti = 0;
  if (temp_index(operand, &ti)) {
    char *ty = NULL;
    char *val = NULL;
    const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, operand, &ty, &val, &cty)) {
      return false;
    }
    unsigned bits = 0;
    bool sgn = false;
    if (cty == NULL || !int_bits(cty, &bits, &sgn) || bits == 0 || bits > 64) {
      return bfail(f->b, operand, "slice bounds must be integers");
    }
    char *ext = val;
    if (sgn) {
      if (bits < 64) {
        ext = new_val(f);
        if (!ext) return false;
        em(f, "  %s = sext %s %s to i64", ext, ty, val);
      }
      char *nonneg = new_val(f);
      if (!nonneg) return false;
      em(f, "  %s = icmp sge i64 %s, 0", nonneg, ext);
      *out_nonneg = nonneg;
    } else if (bits < 64) {
      ext = new_val(f);
      if (!ext) return false;
      em(f, "  %s = zext %s %s to i64", ext, ty, val);
    }
    *out_val = ext;
    return true;
  }
  if (!is_atom(operand) || operand->as.atom.len == 0) {
    return bfail(f->b, operand,
                 "slice bounds must be integer temporaries or literals");
  }
  for (size_t i = 0; i < operand->as.atom.len; ++i) {
    char c = operand->as.atom.data[i];
    if (c < '0' || c > '9') {
      return bfail(f->b, operand, "invalid slice bound literal");
    }
  }
  char *lit = afmt(f->b, "%.*s", (int)operand->as.atom.len,
                   operand->as.atom.data);
  if (!lit) return false;
  *out_val = lit;
  return true;
}

static bool b_encode_component(bctx *b, anl_buf *o,
                               const char *data, size_t len) {
  if (!b_append(b, o, "%zu_", len)) return false;
  for (size_t i = 0; i < len; ++i) {
    unsigned char c = (unsigned char)data[i];
    bool alnum = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') ||
                 (c >= 'A' && c <= 'Z');
    if (alnum) {
      if (!anl_buf_append_byte(o, c)) { b->oom = true; return false; }
    } else if (!b_append(b, o, "_%02X", (unsigned)c)) {
      return false;
    }
  }
  return true;
}

static char *b_dyn_vtable_suffix(bctx *b, const anl_sexpr *trait,
                                 const anl_sexpr *type_key) {
  if (!is_atom(trait) || !is_atom(type_key)) return NULL;
  const char *mod = b->module->id != NULL ? b->module->id : "";
  size_t mod_len = b->module->id != NULL ? b->module->id_len : 0u;
  anl_buf out;
  anl_buf_init(&out);
  bool ok = b_encode_component(b, &out, mod, mod_len) &&
            anl_buf_append(&out, "__", 2u) &&
            b_encode_component(b, &out, trait->as.atom.data,
                               trait->as.atom.len) &&
            anl_buf_append(&out, "__", 2u) &&
            b_encode_component(b, &out, type_key->as.atom.data,
                               type_key->as.atom.len);
  if (!ok) {
    anl_buf_free(&out);
    b->oom = true;
    return NULL;
  }
  char *s = b_dup_text(b, out.data != NULL ? (const char *)out.data : "",
                       out.len);
  anl_buf_free(&out);
  return s;
}

static bool b_emit_dyn_vtable(bfn *f, const anl_sexpr *op,
                              const anl_sexpr *trait,
                              const anl_sexpr *concrete,
                              const anl_sexpr *type_key,
                              char **out_symbol) {
  bctx *b = f->b;
  char *suffix = b_dyn_vtable_suffix(b, trait, type_key);
  if (suffix == NULL) return bfail(b, op, "invalid trait object vtable key");
  char *vtable = afmt(b, "anl_vtable_%s", suffix);
  if (vtable == NULL) return false;
  for (size_t i = 0; i < b->vtable_count; ++i) {
    if (b->vtable_symbols[i] != NULL &&
        strcmp(b->vtable_symbols[i], vtable) == 0) {
      *out_symbol = vtable;
      return true;
    }
  }
  if (b->vtable_count >= 128u) {
    return bfail(b, op, "too many trait object vtables");
  }
  if (op->as.list.len < 5u) {
    return bfail(b, op, "malformed dyn.make.concrete instruction");
  }
  const size_t slot_count = op->as.list.len - 5u;
  anl_buf defs;
  anl_buf_init(&defs);
  bool ok = true;
  const char *drop_fn = NULL;
  if (type_needs_drop(b, concrete)) {
    drop_fn = drop_helper(b, concrete);
    if (drop_fn == NULL) ok = false;
  }
  char *drop_thunk = afmt(b, "anl_vtable_drop_%s", suffix);
  if (drop_thunk == NULL) ok = false;
  if (ok) {
    ok = b_append(b, &defs,
        "define internal dso_local i8 @%s(ptr %%data) nounwind {\n"
        "entry:\n", drop_thunk);
    if (ok && drop_fn != NULL) {
      ok = b_append(b, &defs, "  call void @%s(ptr %%data)\n", drop_fn);
    }
    if (ok) ok = b_append(b, &defs, "  ret i8 0\n}\n\n");
  }
  for (size_t si = 0; ok && si < slot_count; ++si) {
    const anl_sexpr *slot = op->as.list.items[5u + si];
    if (!is_list(slot) || slot->as.list.len != 4u ||
        !is_atom(slot->as.list.items[1]) ||
        !is_atom(slot->as.list.items[2]) ||
        !is_atom(slot->as.list.items[3])) {
      ok = false;
      bfail(b, slot, "malformed dyn.make.concrete vtable slot");
      break;
    }
    const anl_sexpr *method = slot->as.list.items[1];
    const anl_sexpr *symbol = slot->as.list.items[2];
    const bool has_receiver = atom_eq(slot->as.list.items[3], "yes");
    const anl_sexpr *decl = find_fn_decl(b, symbol, NULL);
    if (decl == NULL) {
      bfail(b, symbol, "unknown impl function for trait object vtable");
      ok = false;
      break;
    }
    const anl_sexpr *params = fn_part(decl, "params");
    const anl_sexpr *ret = fn_part(decl, "ret");
    if (params == NULL || !is_list(params) || ret == NULL ||
        ret->as.list.len != 2u) {
      bfail(b, decl, "malformed impl function for trait object thunk");
      ok = false;
      break;
    }
    char *rty = lltype(b, ret->as.list.items[1]);
    if (rty == NULL) { ok = false; break; }
    anl_buf ptypes, cargs;
    anl_buf_init(&ptypes);
    anl_buf_init(&cargs);
    ok = anl_buf_append(&ptypes, "ptr %data", 9u);
    if (ok && has_receiver)
      ok = anl_buf_append(&cargs, "ptr %data", 9u);
    size_t arg_index = 0;
    for (size_t pi = 1; ok && pi < params->as.list.len; ++pi) {
      if (pi == 1u && has_receiver) continue;
      const anl_sexpr *param = params->as.list.items[pi];
      if (!is_list(param) || param->as.list.len != 2u) {
        bfail(b, param, "malformed impl parameter for trait object thunk");
        ok = false;
        break;
      }
      char *pty = lltype(b, param->as.list.items[1]);
      if (pty == NULL) { ok = false; break; }
      ok = b_append(b, &ptypes, ", %s %%a%zu", pty, arg_index);
      if (ok && cargs.len > 0)
        ok = b_append(b, &cargs, ", %s %%a%zu", pty, arg_index);
      else if (ok)
        ok = b_append(b, &cargs, "%s %%a%zu", pty, arg_index);
      arg_index += 1u;
    }
    char *thunk = afmt(b, "anl_vtable_thunk_%s__%zu_%.*s", suffix, si,
                       (int)method->as.atom.len, method->as.atom.data);
    if (ok && thunk == NULL) ok = false;
    if (ok) {
      ok = b_append(b, &defs, "define internal dso_local %s @%s(",
                    rty, thunk) &&
           anl_buf_append(&defs, ptypes.data, ptypes.len) &&
           b_append(b, &defs,
                    ") nounwind {\nentry:\n  %%rv = call %s @%.*s(",
                    rty, (int)symbol->as.atom.len, symbol->as.atom.data) &&
           anl_buf_append(&defs, cargs.data, cargs.len) &&
           b_append(b, &defs, ")\n  ret %s %%rv\n}\n\n", rty);
    }
    anl_buf_free(&ptypes);
    anl_buf_free(&cargs);
  }
  size_t sz = 0, al = 0;
  if (ok && !type_size_align(b, concrete, &sz, &al)) {
    bfail(b, concrete, "trait object concrete type has no storage layout");
    ok = false;
  }
  if (ok) {
    if (al == 0) al = 1;
    anl_buf tybuf, initbuf;
    anl_buf_init(&tybuf);
    anl_buf_init(&initbuf);
    ok = anl_buf_append(&tybuf, "{ i64, i64, ptr", 15u);
    for (size_t i = 0; ok && i < slot_count; ++i)
      ok = anl_buf_append(&tybuf, ", ptr", 5u);
    if (ok) ok = anl_buf_append(&tybuf, " }", 2u);
    if (ok) {
      ok = b_append(b, &initbuf, "{ i64 %zu, i64 %zu, ptr @%s", sz, al,
                    drop_thunk);
    }
    for (size_t i = 0; ok && i < slot_count; ++i) {
      const anl_sexpr *slot = op->as.list.items[5u + i];
      const anl_sexpr *method = slot->as.list.items[1];
      char *thunk = afmt(b, "anl_vtable_thunk_%s__%zu_%.*s", suffix, i,
                         (int)method->as.atom.len, method->as.atom.data);
      if (thunk == NULL) ok = false;
      else ok = b_append(b, &initbuf, ", ptr @%s", thunk);
    }
    if (ok) ok = anl_buf_append(&initbuf, " }", 2u);
    if (ok) {
      ok = b_append(b, &defs, "@%s = internal constant ", vtable) &&
           anl_buf_append(&defs, tybuf.data, tybuf.len) &&
           anl_buf_append_byte(&defs, ' ') &&
           anl_buf_append(&defs, initbuf.data, initbuf.len) &&
           anl_buf_append(&defs, "\n\n", 2u);
    }
    anl_buf_free(&tybuf);
    anl_buf_free(&initbuf);
  }
  if (ok) {
    ok = anl_buf_append(&b->dyn_defs, defs.data, defs.len);
  }
  anl_buf_free(&defs);
  if (!ok) {
    if (!b->failed) bfail(b, op, "failed to emit trait object vtable");
    return false;
  }
  b->vtable_symbols[b->vtable_count++] = b_dup_text(b, vtable, strlen(vtable));
  *out_symbol = vtable;
  return true;
}

static bool b_method_fntype_parts(bctx *b, const anl_sexpr *fntype,
                                  const anl_sexpr **out_params,
                                  const anl_sexpr **out_ret) {
  if (!is_list(fntype) ||
      (fntype->as.list.len != 4 && fntype->as.list.len != 5) ||
      !is_atom(fntype->as.list.items[0]) ||
      !atom_eq(fntype->as.list.items[0], "fn")) {
    bfail(b, fntype, "method value requires a function type");
    return false;
  }
  const anl_sexpr *params = fntype->as.list.items[1];
  const anl_sexpr *ret_form = fntype->as.list.items[2];
  if (!is_list(params) || params->as.list.len == 0 ||
      !is_atom(params->as.list.items[0]) ||
      !atom_eq(params->as.list.items[0], "params") ||
      !is_list(ret_form) || ret_form->as.list.len != 2 ||
      !is_atom(ret_form->as.list.items[0]) ||
      !atom_eq(ret_form->as.list.items[0], "ret")) {
    bfail(b, fntype, "malformed method value function type");
    return false;
  }
  *out_params = params;
  *out_ret = ret_form->as.list.items[1];
  return true;
}

static bool b_method_parse_slot(bctx *b, const anl_sexpr *atom,
                                size_t *out) {
  if (!is_atom(atom) || atom->as.atom.len == 0) {
    bfail(b, atom, "malformed method value vtable slot");
    return false;
  }
  size_t v = 0;
  for (size_t i = 0; i < atom->as.atom.len; ++i) {
    unsigned char c = (unsigned char)atom->as.atom.data[i];
    if (c < '0' || c > '9' ||
        v > ((size_t)-1 - (size_t)(c - '0')) / 10u) {
      bfail(b, atom, "malformed method value vtable slot");
      return false;
    }
    v = v * 10u + (size_t)(c - '0');
  }
  *out = v;
  return true;
}

/* Emit a thunk for a bound concrete method value.  mode is ref / ref-mut /
 * capture-ref (env is a pointer to the receiver value) or own (env is the
 * descriptor base and the receiver payload sits at payload_off). */
static bool b_method_concrete_thunk(bctx *b, const anl_sexpr *fntype,
                                    const anl_sexpr *symbol, const char *mode,
                                    const anl_sexpr *recv_cty,
                                    size_t payload_off, const char *payload_ll,
                                    char **out_thunk, char **out_drop) {
  const anl_sexpr *params = NULL;
  const anl_sexpr *ret_type = NULL;
  if (!b_method_fntype_parts(b, fntype, &params, &ret_type)) return false;
  char *rty = lltype(b, ret_type);
  if (rty == NULL) return false;
  size_t syml = 0;
  const char *sym = fn_ll_symbol(b, symbol, &syml);
  if (sym == NULL) return false;
  const size_t id = b->method_thunk_counter++;
  char *thunk = afmt(b, "anl_method_thunk_%zu", id);
  if (thunk == NULL) return false;
  anl_buf ptypes;
  anl_buf callargs;
  anl_buf_init(&ptypes);
  anl_buf_init(&callargs);
  bool ok = anl_buf_append(&ptypes, "ptr %env", 8u);
  size_t arg_index = 0;
  for (size_t pi = 1; ok && pi < params->as.list.len; ++pi) {
    char *pty = lltype(b, params->as.list.items[pi]);
    if (pty == NULL) {
      ok = false;
      break;
    }
    ok = b_append(b, &ptypes, ", %s %%a%zu", pty, arg_index);
    if (ok && callargs.len > 0) ok = anl_buf_append(&callargs, ", ", 2u);
    if (ok) {
      ok = b_append(b, &callargs, "%s %%a%zu", pty, arg_index);
    }
    arg_index += 1u;
  }
  const bool is_own = strcmp(mode, "own") == 0;
  anl_buf def;
  anl_buf_init(&def);
  if (ok) {
    ok = b_append(b, &def, "define internal dso_local %s @%s(%.*s) "
                            "nounwind {\nentry:\n",
                  rty, thunk, (int)ptypes.len,
                  ptypes.data != NULL ? (char *)ptypes.data : "");
  }
  if (ok && is_own) {
    const char *rll = payload_ll;
    if (rll == NULL) {
      ok = false;
    } else {
      ok = b_append(b, &def,
                    "  %%pp = getelementptr i8, ptr %%env, i64 %zu\n"
                    "  %%recv = load %s, ptr %%pp\n"
                    "  %%mp = getelementptr i8, ptr %%env, i64 24\n"
                    "  store i8 1, ptr %%mp, align 1\n"
                    "  %%rv = call %s @%.*s(%s %%recv",
                    payload_off, rll, rty, (int)syml, sym, rll);
    }
    if (ok && callargs.len > 0) {
      ok = anl_buf_append(&def, ", ", 2u) &&
           anl_buf_append(&def, callargs.data, callargs.len);
    }
    if (ok) ok = anl_buf_append(&def, ")\n", 2u);
  } else if (ok) {
    ok = b_append(b, &def, "  %%rv = call %s @%.*s(ptr %%env", rty,
                  (int)syml, sym);
    if (ok && callargs.len > 0) {
      ok = anl_buf_append(&def, ", ", 2u) &&
           anl_buf_append(&def, callargs.data, callargs.len);
    }
    if (ok) ok = anl_buf_append(&def, ")\n", 2u);
  }
  if (ok) ok = b_append(b, &def, "  ret %s %%rv\n}\n\n", rty);
  anl_buf_free(&ptypes);
  anl_buf_free(&callargs);
  if (ok && def.len > 0) {
    ok = anl_buf_append(&b->method_defs, def.data, def.len);
  }
  anl_buf_free(&def);
  if (!ok) {
    if (!b->failed) bfail(b, symbol, "failed to emit method value thunk");
    return false;
  }
  *out_thunk = thunk;
  if (out_drop != NULL) *out_drop = NULL;
  if (is_own) {
    const char *inner_drop = NULL;
    if (type_needs_drop(b, recv_cty)) {
      inner_drop = drop_helper(b, recv_cty);
      if (inner_drop == NULL) return false;
    }
    const size_t did = b->method_drop_counter++;
    char *drop_fn = afmt(b, "anl_method_drop_%zu", did);
    if (drop_fn == NULL) return false;
    anl_buf ddef;
    anl_buf_init(&ddef);
    bool dok = b_append(b, &ddef,
        "define internal dso_local void @%s(ptr %%desc) nounwind {\n"
        "entry:\n"
        "  %%mp = getelementptr i8, ptr %%desc, i64 24\n"
        "  %%mv = load i8, ptr %%mp, align 1\n"
        "  %%moved = icmp ne i8 %%mv, 0\n"
        "  br i1 %%moved, label %%free, label %%drop\n"
        "drop:\n"
        "  %%pp = getelementptr i8, ptr %%desc, i64 %zu\n",
        drop_fn, payload_off);
    if (dok && inner_drop != NULL) {
      dok = b_append(b, &ddef, "  call void @%s(ptr %%pp)\n", inner_drop);
    }
    if (dok) {
      dok = b_append(b, &ddef,
          "  br label %%free\n"
          "free:\n"
          "  call void @anl_obj_free(ptr %%desc)\n"
          "  ret void\n"
          "}\n\n");
    }
    if (dok && ddef.len > 0) {
      dok = anl_buf_append(&b->method_defs, ddef.data, ddef.len);
    }
    anl_buf_free(&ddef);
    if (!dok) {
      if (!b->failed) bfail(b, symbol, "failed to emit method value drop");
      return false;
    }
    if (out_drop != NULL) *out_drop = drop_fn;
  }
  return true;
}

static bool b_method_dyn_thunk(bctx *b, const anl_sexpr *fntype,
                               size_t slot_index, char **out_thunk) {
  const anl_sexpr *params = NULL;
  const anl_sexpr *ret_type = NULL;
  if (!b_method_fntype_parts(b, fntype, &params, &ret_type)) return false;
  char *rty = lltype(b, ret_type);
  if (rty == NULL) return false;
  const size_t id = b->method_thunk_counter++;
  char *thunk = afmt(b, "anl_method_thunk_%zu", id);
  if (thunk == NULL) return false;
  anl_buf ptypes;
  anl_buf callargs;
  anl_buf_init(&ptypes);
  anl_buf_init(&callargs);
  bool ok = anl_buf_append(&ptypes, "ptr %env", 8u);
  ok = ok && anl_buf_append(&callargs, "ptr %data", 9u);
  size_t arg_index = 0;
  for (size_t pi = 1; ok && pi < params->as.list.len; ++pi) {
    char *pty = lltype(b, params->as.list.items[pi]);
    if (pty == NULL) {
      ok = false;
      break;
    }
    ok = b_append(b, &ptypes, ", %s %%a%zu", pty, arg_index);
    if (ok) ok = b_append(b, &callargs, ", %s %%a%zu", pty, arg_index);
    arg_index += 1u;
  }
  const size_t slot_offset = (3u + slot_index) * 8u;
  anl_buf def;
  anl_buf_init(&def);
  if (ok) {
    ok = b_append(b, &def,
        "define internal dso_local %s @%s(%.*s) nounwind {\n"
        "entry:\n"
        "  %%data = load ptr, ptr %%env\n"
        "  %%vtp = getelementptr i8, ptr %%env, i64 8\n"
        "  %%vt = load ptr, ptr %%vtp\n"
        "  %%slotp = getelementptr i8, ptr %%vt, i64 %zu\n"
        "  %%fn = load ptr, ptr %%slotp\n"
        "  %%rv = call %s %%fn(%.*s)\n"
        "  ret %s %%rv\n"
        "}\n\n",
        rty, thunk, (int)ptypes.len,
        ptypes.data != NULL ? (char *)ptypes.data : "", slot_offset, rty,
        (int)callargs.len,
        callargs.data != NULL ? (char *)callargs.data : "", rty);
  }
  anl_buf_free(&ptypes);
  anl_buf_free(&callargs);
  if (ok && def.len > 0) {
    ok = anl_buf_append(&b->method_defs, def.data, def.len);
  }
  anl_buf_free(&def);
  if (!ok) {
    if (!b->failed) bfail(b, NULL, "failed to emit dynamic method value thunk");
    return false;
  }
  *out_thunk = thunk;
  return true;
}

static bool b_lower_method_make_concrete(bfn *f, const anl_sexpr *op,
                                         char **ot, char **ov,
                                         const anl_sexpr **oct) {
  bctx *b = f->b;
  const anl_sexpr **it = (const anl_sexpr **)op->as.list.items;
  const size_t len = op->as.list.len;
  if (len < 6u || len > 7u || !is_atom(it[3]) || !is_atom(it[4]) ||
      !is_list(it[5])) {
    return bfail(b, op, "malformed method.make.concrete instruction");
  }
  const bool is_static = atom_eq(it[4], "static");
  const bool is_ref = atom_eq(it[4], "ref");
  const bool is_ref_mut = atom_eq(it[4], "ref-mut");
  const bool is_own = atom_eq(it[4], "own");
  const bool is_capture = atom_eq(it[4], "capture-ref");
  if (!is_static && !is_ref && !is_ref_mut && !is_own && !is_capture) {
    return bfail(b, it[4], "malformed method.make.concrete mode");
  }
  if (is_static ? len != 6u : len != 7u) {
    return bfail(b, op, "malformed method.make.concrete instruction");
  }
  if (is_static) {
    size_t syml = 0;
    const char *sym = fn_ll_symbol(b, it[3], &syml);
    if (sym == NULL) return false;
    const char *desc = b_fnval_descriptor(b, sym, syml);
    if (desc == NULL) return false;
    char *v = afmt(b, "@%s", desc);
    if (v == NULL) return false;
    *ot = "ptr";
    *ov = v;
    *oct = it[5];
    return true;
  }
  char *rty = NULL;
  char *rval = NULL;
  const anl_sexpr *rcty = NULL;
  if (!resolve_operand(f, it[6], &rty, &rval, &rcty)) return false;
  (void)rty;
  if (rcty == NULL) {
    return bfail(b, op, "method value requires a receiver type");
  }
  const char *mode = is_own ? "own" : is_capture ? "capture-ref"
                         : is_ref_mut ? "ref-mut" : "ref";
  char *rll = NULL;
  size_t rsz = 0;
  size_t ral = 1;
  size_t payload_off = 0;
  if (is_own || is_capture) {
    rll = lltype(b, rcty);
    if (rll == NULL) return false;
    if (!type_size_align(b, rcty, &rsz, &ral)) {
      return bfail(b, rcty, "method value receiver has no layout");
    }
    if (ral == 0) ral = 1;
    if (is_own) payload_off = align_up_sz(32, ral);
  }
  char *thunk = NULL;
  char *drop_fn = NULL;
  if (!b_method_concrete_thunk(b, it[5], it[3], mode, rcty, payload_off,
                               rll, &thunk, &drop_fn)) {
    return false;
  }
  char *desc = new_val(f);
  if (desc == NULL) return false;
  if (is_own) {
    const size_t total = payload_off + rsz;
    em(f, "  %s = call ptr @anl_obj_alloc_align(i64 %zu, i64 %zu)", desc,
       total, ral);
    em(f, "  store ptr @%s, ptr %s, align 8", thunk, desc);
    char *ep = new_val(f);
    char *dp = new_val(f);
    char *mp = new_val(f);
    char *pp = new_val(f);
    if (ep == NULL || dp == NULL || mp == NULL || pp == NULL) return false;
    em(f, "  %s = getelementptr i8, ptr %s, i64 8", ep, desc);
    em(f, "  store ptr %s, ptr %s, align 8", desc, ep);
    em(f, "  %s = getelementptr i8, ptr %s, i64 16", dp, desc);
    em(f, "  store ptr @%s, ptr %s, align 8", drop_fn, dp);
    em(f, "  %s = getelementptr i8, ptr %s, i64 24", mp, desc);
    em(f, "  store i8 0, ptr %s, align 1", mp);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", pp, desc,
       payload_off);
    if (ral > 0) {
      em(f, "  store %s %s, ptr %s, align %zu", rll, rval, pp, ral);
    } else {
      em(f, "  store %s %s, ptr %s", rll, rval, pp);
    }
  } else {
    em(f, "  %s = alloca { ptr, ptr, ptr }", desc);
    em(f, "  store ptr @%s, ptr %s, align 8", thunk, desc);
    char *env = rval;
    if (is_capture) {
      char *pay = new_val(f);
      if (pay == NULL) return false;
      em(f, "  %s = alloca %s", pay, rll);
      em(f, "  store %s %s, ptr %s, align %zu", rll, rval, pay, ral);
      env = pay;
    }
    char *ep = new_val(f);
    char *dp = new_val(f);
    if (ep == NULL || dp == NULL) return false;
    em(f, "  %s = getelementptr i8, ptr %s, i64 8", ep, desc);
    em(f, "  store ptr %s, ptr %s, align 8", env, ep);
    em(f, "  %s = getelementptr i8, ptr %s, i64 16", dp, desc);
    em(f, "  store ptr null, ptr %s, align 8", dp);
  }
  *ot = "ptr";
  *ov = desc;
  *oct = it[5];
  return true;
}

static bool b_lower_method_make_dyn(bfn *f, const anl_sexpr *op, char **ot,
                                    char **ov, const anl_sexpr **oct) {
  bctx *b = f->b;
  const anl_sexpr **it = (const anl_sexpr **)op->as.list.items;
  if (op->as.list.len != 8u || !is_atom(it[3]) || !is_atom(it[4]) ||
      !is_atom(it[5]) || !is_list(it[6])) {
    return bfail(b, op, "malformed method.make.dyn instruction");
  }
  if (!atom_eq(it[4], "ref") && !atom_eq(it[4], "ref-mut")) {
    return bfail(b, it[4], "malformed method.make.dyn receiver kind");
  }
  size_t slot_index = 0;
  if (!b_method_parse_slot(b, it[3], &slot_index)) return false;
  char *rty = NULL;
  char *rval = NULL;
  const anl_sexpr *rcty = NULL;
  if (!resolve_operand(f, it[7], &rty, &rval, &rcty)) return false;
  (void)rty;
  (void)rcty;
  char *thunk = NULL;
  if (!b_method_dyn_thunk(b, it[6], slot_index, &thunk)) return false;
  char *desc = new_val(f);
  if (desc == NULL) return false;
  em(f, "  %s = alloca { ptr, ptr, ptr }", desc);
  em(f, "  store ptr @%s, ptr %s, align 8", thunk, desc);
  char *ep = new_val(f);
  char *dp = new_val(f);
  if (ep == NULL || dp == NULL) return false;
  em(f, "  %s = getelementptr i8, ptr %s, i64 8", ep, desc);
  em(f, "  store ptr %s, ptr %s, align 8", rval, ep);
  em(f, "  %s = getelementptr i8, ptr %s, i64 16", dp, desc);
  em(f, "  store ptr null, ptr %s, align 8", dp);
  *ot = "ptr";
  *ov = desc;
  *oct = it[6];
  return true;
}

static const anl_sexpr *b_capture_list_of(const anl_sexpr *t) {
  if (!is_list(t) || t->as.list.len == 0 || !is_atom(t->as.list.items[0]))
    return NULL;
  if (atom_eq(t->as.list.items[0], "capture-env")) return t;
  if (!atom_eq(t->as.list.items[0], "closure")) return NULL;
  for (size_t i = 1; i < t->as.list.len; ++i) {
    if (form_is(t->as.list.items[i], "captures")) return t->as.list.items[i];
  }
  return NULL;
}

static bool b_closure_type_parts(const anl_sexpr *t, const anl_sexpr **params,
                                 const anl_sexpr **ret,
                                 const anl_sexpr **effects) {
  *params = NULL;
  *ret = NULL;
  *effects = NULL;
  if (!is_list(t) || t->as.list.len == 0 || !is_atom(t->as.list.items[0]) ||
      !atom_eq(t->as.list.items[0], "closure")) {
    return false;
  }
  for (size_t i = 1; i < t->as.list.len; ++i) {
    const anl_sexpr *it = t->as.list.items[i];
    if (form_is(it, "params")) *params = it;
    else if (form_is(it, "ret")) *ret = it;
    else if (form_is(it, "effects")) *effects = it;
  }
  return *params != NULL && *ret != NULL &&
         (*ret)->as.list.len == 2 && *effects != NULL;
}

static bool b_capture_env_layout(bctx *b, const anl_sexpr *capture_list,
                                 const anl_sexpr *at,
                                 const anl_sexpr **types,
                                 size_t *offsets, size_t *out_count,
                                 size_t *out_total, size_t *out_align) {
  if (!is_list(capture_list) || capture_list->as.list.len < 2u) {
    return bfail(b, at, "capture environment has no captures");
  }
  const size_t count = capture_list->as.list.len - 1u;
  if (count > 64u) return bfail(b, at, "too many closure captures");
  size_t off = 8u;
  size_t max_align = 8u;
  for (size_t i = 0; i < count; ++i) {
    const anl_sexpr *cap = capture_list->as.list.items[i + 1u];
    const bool is_copy = form_is(cap, "copy");
    const bool is_move = form_is(cap, "move");
    const bool is_borrow = form_is(cap, "borrow");
    const bool is_borrow_mut = form_is(cap, "borrow-mut");
    const bool is_loan = is_borrow || is_borrow_mut;
    const size_t want = is_copy || is_move ? 2u : 3u;
    if ((!is_copy && !is_move && !is_loan) || cap->as.list.len != want) {
      return bfail(b, cap, "malformed closure capture");
    }
    const anl_sexpr *ty = NULL;
    if (is_loan) {
      if (!is_ident_atom(cap->as.list.items[1])) {
        return bfail(b, cap, "invalid closure capture region");
      }
      ty = b_region_ref_type(b, is_borrow_mut ? "ref-mut" : "ref",
                             cap->as.list.items[1], cap->as.list.items[2]);
      if (ty == NULL) return false;
    } else {
      ty = cap->as.list.items[1];
    }
    size_t sz = 0, al = 1;
    if (!type_size_align(b, ty, &sz, &al)) {
      return bfail(b, cap->as.list.items[want - 1u],
                   "closure capture type has no storage layout");
    }
    if (al == 0) al = 1;
    off = align_up_sz(off, al);
    types[i] = ty;
    offsets[i] = off;
    if (sz > (size_t)-1 - off) return bfail(b, at, "closure capture layout overflow");
    off += sz;
    if (al > max_align) max_align = al;
  }
  *out_count = count;
  *out_total = align_up_sz(off, max_align);
  *out_align = max_align;
  return true;
}

static const anl_sexpr *b_closure_type_from_lift(bctx *b,
                                                 const anl_sexpr *lift_decl,
                                                 const anl_sexpr *env_ctype) {
  const anl_sexpr *params = fn_part(lift_decl, "params");
  const anl_sexpr *ret = fn_part(lift_decl, "ret");
  const anl_sexpr *effects = fn_part(lift_decl, "effects");
  const anl_sexpr *capture_env = b_capture_list_of(env_ctype);
  if (!is_list(params) || params->as.list.len < 2u || !is_list(ret) ||
      ret->as.list.len != 2 || !is_list(effects) || !is_list(capture_env) ||
      capture_env->as.list.len < 2u) {
    bfail(b, lift_decl, "malformed closure lift function signature");
    return NULL;
  }
  const size_t explicit_count = params->as.list.len - 2u;
  anl_sexpr *params_ty = b_sexpr_list(b, explicit_count + 1u);
  anl_sexpr *captures = b_sexpr_list(b, capture_env->as.list.len);
  const anl_sexpr *regions_raw[64];
  size_t region_count = 0u;
  for (size_t i = 1; i < capture_env->as.list.len; ++i) {
    const anl_sexpr *cap = capture_env->as.list.items[i];
    if ((!form_is(cap, "borrow") && !form_is(cap, "borrow-mut")) ||
        cap->as.list.len != 3u) {
      continue;
    }
    const anl_sexpr *r = cap->as.list.items[1];
    bool seen = false;
    for (size_t k = 0; k < region_count; ++k) {
      if (r->as.atom.len == regions_raw[k]->as.atom.len &&
          memcmp(r->as.atom.data, regions_raw[k]->as.atom.data,
                 r->as.atom.len) == 0) {
        seen = true;
        break;
      }
    }
    if (!seen && region_count < 64u) regions_raw[region_count++] = r;
  }
  anl_sexpr *regions_form = NULL;
  if (region_count > 0u) {
    regions_form = b_sexpr_list(b, region_count + 1u);
    if (regions_form == NULL) return NULL;
    regions_form->as.list.items[0] = b_sexpr_atom(b, "regions", 7);
    if (regions_form->as.list.items[0] == NULL) return NULL;
    for (size_t i = 0; i < region_count; ++i) {
      regions_form->as.list.items[i + 1u] = (anl_sexpr *)regions_raw[i];
    }
  }
  const bool lift_unsafe = anl_decl_is_unsafe(lift_decl);
  anl_sexpr *safety_form = NULL;
  if (lift_unsafe) {
    safety_form = b_sexpr_list(b, 2u);
    if (safety_form == NULL) return NULL;
    safety_form->as.list.items[0] = b_sexpr_atom(b, "safety", 6);
    safety_form->as.list.items[1] = b_sexpr_atom(b, "unsafe", 6);
    if (safety_form->as.list.items[0] == NULL ||
        safety_form->as.list.items[1] == NULL) {
      return NULL;
    }
  }
  anl_sexpr *cl = b_sexpr_list(b, 5u +
        (regions_form != NULL ? 1u : 0u) + (safety_form != NULL ? 1u : 0u));
  if (params_ty == NULL || captures == NULL || cl == NULL) return NULL;
  params_ty->as.list.items[0] = b_sexpr_atom(b, "params", 6);
  if (params_ty->as.list.items[0] == NULL) return NULL;
  for (size_t i = 0; i < explicit_count; ++i) {
    const anl_sexpr *p = params->as.list.items[i + 2u];
    if (!is_list(p) || p->as.list.len != 2u) {
      bfail(b, p, "malformed closure lift parameter");
      return NULL;
    }
    params_ty->as.list.items[i + 1u] = (anl_sexpr *)p->as.list.items[1];
  }
  captures->as.list.items[0] = b_sexpr_atom(b, "captures", 8);
  if (captures->as.list.items[0] == NULL) return NULL;
  for (size_t i = 1; i < capture_env->as.list.len; ++i) {
    captures->as.list.items[i] = capture_env->as.list.items[i];
  }
  cl->as.list.items[0] = b_sexpr_atom(b, "closure", 7);
  size_t ci = 1u;
  if (safety_form != NULL) cl->as.list.items[ci++] = safety_form;
  if (regions_form != NULL) cl->as.list.items[ci++] = regions_form;
  cl->as.list.items[ci++] = params_ty;
  cl->as.list.items[ci++] = (anl_sexpr *)ret;
  cl->as.list.items[ci++] = (anl_sexpr *)effects;
  cl->as.list.items[ci++] = captures;
  if (cl->as.list.items[0] == NULL) return NULL;
  return cl;
}

static bool lower_op(bfn *f, const anl_sexpr *op, char **ot, char **ov,
                     const anl_sexpr **oct, const anl_sexpr **oderef,
                     const anl_sexpr **opay, const anl_sexpr **opayd,
                     const anl_ffi_type_desc **ofdesc,
                     const anl_ffi_binding **ofbind,
                     const anl_ffi_function **offn,
                     char **omodule_handle) {
  bctx *b = f->b;
  *ot = NULL; *ov = NULL; *oct = NULL; *oderef = NULL; *opay = NULL; *opayd = NULL;
  *ofdesc = NULL; *ofbind = NULL; *offn = NULL;
  if (omodule_handle != NULL) *omodule_handle = NULL;
  if (!is_list(op) || op->as.list.len == 0 || !is_atom(op->as.list.items[0]))
    return bfail(b, op, "invalid Core instruction");
  const anl_sexpr **it = (const anl_sexpr **)op->as.list.items;
  size_t len = op->as.list.len;
  if (atom_eq(it[0], "dyn.make.concrete")) {
    if (len < 5u || !is_atom(it[1]) || !is_atom(it[3]) ||
        (!is_list(it[2]) && !is_atom(it[2]))) {
      return bfail(b, op, "malformed dyn.make.concrete instruction");
    }
    char *vty = NULL;
    char *val = NULL;
    const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[4], &vty, &val, &cty)) return false;
    if (cty == NULL) {
      return bfail(b, op, "dyn.make requires a concrete value type");
    }
    char *vtable = NULL;
    if (!b_emit_dyn_vtable(f, op, it[1], it[2], it[3], &vtable)) {
      return false;
    }
    size_t sz = 0, al = 0;
    if (!type_size_align(b, it[2], &sz, &al)) {
      return bfail(b, it[2], "dyn.make concrete type has no layout");
    }
    if (al == 0) al = 1;
    char *data = new_val(f);
    if (data == NULL) return false;
    em(f, "  %s = call ptr @anl_obj_alloc_align(i64 %zu, i64 %zu)",
       data, sz, al);
    em(f, "  store %s %s, ptr %s, align %zu", vty, val, data, al);
    char *v0 = new_val(f);
    char *v1 = new_val(f);
    if (v0 == NULL || v1 == NULL) return false;
    em(f, "  %s = insertvalue { ptr, ptr } undef, ptr %s, 0", v0, data);
    em(f, "  %s = insertvalue { ptr, ptr } %s, ptr @%s, 1", v1, v0,
       vtable);
    const anl_sexpr *dyn_ty = b_wrap_type(b, "dyn", it[1]);
    if (dyn_ty == NULL) return false;
    *ot = "{ ptr, ptr }";
    *ov = v1;
    *oct = dyn_ty;
    return true;
  }
  if (atom_eq(it[0], "call.dyn.concrete")) {
    if (len < 11u || !is_atom(it[1]) || !is_atom(it[2]) ||
        !is_atom(it[3]) || !is_atom(it[4]) || !is_atom(it[5]) ||
        !is_atom(it[6]) || !form_is(it[7], "effects") ||
        !form_is(it[8], "params")) {
      return bfail(b, op, "malformed call.dyn.concrete instruction");
    }
    const bool recv_own = atom_eq(it[4], "own");
    const bool recv_ref = atom_eq(it[4], "ref");
    const bool recv_ref_mut = atom_eq(it[4], "ref-mut");
    if (!recv_own && !recv_ref && !recv_ref_mut) {
      return bfail(b, it[4], "invalid call.dyn receiver kind");
    }
    size_t slot_index = 0;
    for (size_t i = 0; i < it[3]->as.atom.len; ++i) {
      unsigned char c = (unsigned char)it[3]->as.atom.data[i];
      if (c < '0' || c > '9') {
        return bfail(b, it[3], "malformed call.dyn vtable slot");
      }
      if (slot_index > ((size_t)-1 - (size_t)(c - '0')) / 10u) {
        return bfail(b, it[3], "malformed call.dyn vtable slot");
      }
      slot_index = slot_index * 10u + (size_t)(c - '0');
    }
    const anl_sexpr *params_form = it[8];
    const size_t arg_count = len - 11u;
    if (params_form->as.list.len == 0u ||
        !is_atom(params_form->as.list.items[0]) ||
        !atom_eq(params_form->as.list.items[0], "params") ||
        params_form->as.list.len - 1u != arg_count) {
      return bfail(b, params_form, "bad call.dyn params");
    }
    char *rty = lltype(b, it[9]);
    if (rty == NULL) return false;
    char *recv_ty = NULL;
    char *recv_val = NULL;
    const anl_sexpr *recv_cty = NULL;
    if (!resolve_operand(f, it[10], &recv_ty, &recv_val, &recv_cty)) {
      return false;
    }
    (void)recv_ty;
    (void)recv_cty;
    char *data = new_val(f);
    char *vt = new_val(f);
    if (data == NULL || vt == NULL) return false;
    if (recv_own) {
      em(f, "  %s = extractvalue { ptr, ptr } %s, 0", data, recv_val);
      em(f, "  %s = extractvalue { ptr, ptr } %s, 1", vt, recv_val);
    } else {
      em(f, "  %s = load ptr, ptr %s", data, recv_val);
      char *vtp = new_val(f);
      if (vtp == NULL) return false;
      em(f, "  %s = getelementptr i8, ptr %s, i64 8", vtp, recv_val);
      em(f, "  %s = load ptr, ptr %s", vt, vtp);
    }
    const size_t slot_offset = (3u + slot_index) * 8u;
    char *slotp = new_val(f);
    char *fnv = new_val(f);
    if (slotp == NULL || fnv == NULL) return false;
    em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", slotp, vt,
       slot_offset);
    em(f, "  %s = load ptr, ptr %s", fnv, slotp);
    anl_buf call_args;
    anl_buf_init(&call_args);
    bool ok = b_append(b, &call_args, "ptr %s", data);
    for (size_t i = 0; ok && i < arg_count; ++i) {
      char *pty = lltype(b, params_form->as.list.items[i + 1u]);
      if (pty == NULL) {
        ok = false;
        break;
      }
      char *aty = NULL;
      char *av = NULL;
      if (!resolve_operand(f, it[11u + i], &aty, &av, NULL)) {
        ok = false;
        break;
      }
      (void)aty;
      ok = b_append(b, &call_args, ", %s %s", pty, av);
    }
    if (!ok) {
      anl_buf_free(&call_args);
      return false;
    }
    char *rv = new_val(f);
    if (rv == NULL) {
      anl_buf_free(&call_args);
      return false;
    }
    em(f, "  %s = call %s %s(%.*s)", rv, rty, fnv, (int)call_args.len,
       call_args.data != NULL ? (char *)call_args.data : "");
    anl_buf_free(&call_args);
    if (recv_own) {
      const anl_sexpr *dyn_ty = b_wrap_type(b, "dyn", it[1]);
      if (dyn_ty == NULL) return false;
      if (!emit_drop_value(f, dyn_ty, "{ ptr, ptr }", recv_val)) {
        return false;
      }
    }
    *ot = rty;
    *ov = rv;
    *oct = it[9];
    return true;
  }
  if (atom_eq(it[0], "capture.env")) {
    if (len < 2u || len - 1u > 64u) {
      return bfail(b, op, "capture.env requires at least one capture");
    }
    const size_t count = len - 1u;
    char *cvals[64];
    anl_sexpr *env_ty = b_sexpr_list(b, count + 1u);
    if (env_ty == NULL) return false;
    env_ty->as.list.items[0] = b_sexpr_atom(b, "capture-env", 11);
    if (env_ty->as.list.items[0] == NULL) return false;
    for (size_t i = 0; i < count; ++i) {
      const anl_sexpr *cap = it[i + 1u];
      const bool is_copy = form_is(cap, "copy");
      const bool is_move = form_is(cap, "move");
      const bool is_borrow = form_is(cap, "borrow");
      const bool is_borrow_mut = form_is(cap, "borrow-mut");
      const bool is_loan = is_borrow || is_borrow_mut;
      const size_t want = is_copy || is_move ? 2u : 3u;
      if ((!is_copy && !is_move && !is_loan) ||
          cap->as.list.len != want) {
        return bfail(b, cap, "malformed capture.env operand");
      }
      const anl_sexpr *place = cap->as.list.items[want - 1u];
      const anl_sexpr *cty = NULL;
      char *val = NULL;
      if (is_loan) {
        char *src_ptr = NULL;
        size_t src_align = 0;
        if (!place_ptr_ex(f, place, &cty, &src_ptr, &src_align)) return false;
        (void)src_align;
        val = src_ptr;
        /* S3b-h: a handle local holds a pointer to its payload cell; borrow
         * the payload (not the handle slot) so the capture slot type is T
         * and reads/writes through the lift's (ref-mut r T) hit the payload. */
        if (is_atom(place) && cty != NULL && is_list(cty) &&
            cty->as.list.len == 2u && is_atom(cty->as.list.items[0]) &&
            (atom_eq(cty->as.list.items[0], "own") ||
             atom_eq(cty->as.list.items[0], "shared"))) {
          char *cell = new_val(f);
          if (cell == NULL) return false;
          em(f, "  %s = load ptr, ptr %s", cell, src_ptr);
          val = cell;
          cty = cty->as.list.items[1];
        }
      } else {
        char *vty = NULL;
        if (!resolve_operand(f, place, &vty, &val, &cty)) return false;
        (void)vty;
      }
      if (cty == NULL) {
        return bfail(b, place, "closure capture has no known type");
      }
      anl_sexpr *item = b_sexpr_list(b, is_loan ? 3u : 2u);
      if (item == NULL) return false;
      if (is_loan) {
        if (!is_ident_atom(cap->as.list.items[1])) {
          return bfail(b, cap, "invalid closure capture region");
        }
        item->as.list.items[0] =
            b_sexpr_atom(b, is_borrow_mut ? "borrow-mut" : "borrow",
                         is_borrow_mut ? 10 : 6);
        item->as.list.items[1] = (anl_sexpr *)cap->as.list.items[1];
        item->as.list.items[2] = (anl_sexpr *)cty;
        if (item->as.list.items[0] == NULL) return false;
      } else {
        item->as.list.items[0] =
            is_move ? b_sexpr_atom(b, "move", 4) : b_sexpr_atom(b, "copy", 4);
        item->as.list.items[1] = (anl_sexpr *)cty;
        if (item->as.list.items[0] == NULL) return false;
      }
      env_ty->as.list.items[i + 1u] = item;
      cvals[i] = val;
    }
    const anl_sexpr *tail_types[64];
    size_t offsets[64];
    size_t got = 0, total = 0, align = 0;
    if (!b_capture_env_layout(b, env_ty, op, tail_types, offsets, &got,
                              &total, &align)) {
      return false;
    }
    (void)got;
    char *env = new_val(f);
    if (env == NULL) return false;
    em(f, "  %s = call ptr @anl_obj_alloc_align(i64 %zu, i64 %zu)", env,
       total, align);
    for (size_t i = 0; i < count; ++i) {
      char *ty = lltype(b, tail_types[i]);
      if (ty == NULL) return false;
      char *p = new_val(f);
      if (p == NULL) return false;
      em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", p, env, offsets[i]);
      em(f, "  store %s %s, ptr %s, align %zu", ty, cvals[i], p,
         natural_align_of(b, tail_types[i])
             ? natural_align_of(b, tail_types[i])
             : 1);
    }
    *ot = "ptr";
    *ov = env;
    *oct = env_ty;
    return true;
  }
  if (atom_eq(it[0], "capture.get")) {
    if (len != 3u) {
      return bfail(b, op,
                   "capture.get requires environment place and slot index");
    }
    char *ety = NULL;
    char *eval = NULL;
    const anl_sexpr *ecty = NULL;
    if (!resolve_operand(f, it[1], &ety, &eval, &ecty)) return false;
    (void)ety;
    const anl_sexpr *caps = b_capture_list_of(ecty);
    if (caps == NULL || !is_list(ecty) ||
        ecty->as.list.len == 0 || !is_atom(ecty->as.list.items[0]) ||
        !atom_eq(ecty->as.list.items[0], "capture-env")) {
      return bfail(b, it[1], "capture.get requires a capture environment");
    }
    size_t index = 0;
    if (!is_atom(it[2]) || it[2]->as.atom.len == 0) {
      return bfail(b, it[2], "malformed capture slot index");
    }
    for (size_t i = 0; i < it[2]->as.atom.len; ++i) {
      char c = it[2]->as.atom.data[i];
      if (c < '0' || c > '9') {
        return bfail(b, it[2], "malformed capture slot index");
      }
      index = index * 10u + (size_t)(c - '0');
    }
    if (caps->as.list.len < 2u || index >= caps->as.list.len - 1u) {
      return bfail(b, it[2], "capture slot index is out of range");
    }
    const anl_sexpr *types[64];
    size_t offsets[64];
    size_t got = 0, total = 0, align = 0;
    if (!b_capture_env_layout(b, caps, op, types, offsets, &got, &total,
                              &align)) {
      return false;
    }
    (void)got;
    (void)total;
    (void)align;
    const anl_sexpr *ty = types[index];
    char *llty = lltype(b, ty);
    if (llty == NULL) return false;
    char *p = new_val(f);
    char *v = new_val(f);
    if (p == NULL || v == NULL) return false;
    const size_t slot_align =
        natural_align_of(b, ty) ? natural_align_of(b, ty) : 1;
    em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", p, eval, offsets[index]);
    em(f, "  %s = load %s, ptr %s, align %zu", v, llty, p, slot_align);
    const anl_sexpr *cap_form = caps->as.list.items[index + 1u];
    if (form_is(cap_form, "move")) {
      em(f, "  store %s zeroinitializer, ptr %s, align %zu", llty, p,
         slot_align);
    }
    *ot = llty;
    *ov = v;
    *oct = ty;
    return true;
  }
  if (atom_eq(it[0], "capture.set")) {
    if (len != 4u || !is_atom(it[2])) {
      return bfail(b, op,
                   "capture.set requires environment, slot index and value");
    }
    char *ety = NULL;
    char *eval = NULL;
    const anl_sexpr *ecty = NULL;
    if (!resolve_operand(f, it[1], &ety, &eval, &ecty)) return false;
    (void)ety;
    const anl_sexpr *caps = b_capture_list_of(ecty);
    if (caps == NULL || !is_list(ecty) || ecty->as.list.len == 0 ||
        !is_atom(ecty->as.list.items[0]) ||
        !atom_eq(ecty->as.list.items[0], "capture-env")) {
      return bfail(b, it[1], "capture.set requires a capture environment");
    }
    size_t index = 0;
    for (size_t i = 0; i < it[2]->as.atom.len; ++i) {
      char c = it[2]->as.atom.data[i];
      if (c < '0' || c > '9') {
        return bfail(b, it[2], "malformed capture slot index");
      }
      index = index * 10u + (size_t)(c - '0');
    }
    if (caps->as.list.len < 2u || index >= caps->as.list.len - 1u) {
      return bfail(b, it[2], "capture slot index is out of range");
    }
    const anl_sexpr *cap_form = caps->as.list.items[index + 1u];
    if (!form_is(cap_form, "move")) {
      return bfail(b, op, form_is(cap_form, "copy")
                              ? "cannot mutate copy capture"
                              : form_is(cap_form, "borrow")
                                    ? "cannot mutate shared borrow capture"
                                    : form_is(cap_form, "borrow-mut")
                                          ? "cannot mutate borrow-mut capture"
                                          : "closure capture mode is not "
                                            "supported in this version");
    }
    const anl_sexpr *types[64];
    size_t offsets[64];
    size_t got = 0, total = 0, align = 0;
    if (!b_capture_env_layout(b, caps, op, types, offsets, &got, &total,
                              &align)) {
      return false;
    }
    (void)got;
    (void)total;
    (void)align;
    const anl_sexpr *slot_ty = types[index];
    char *slot_llty = lltype(b, slot_ty);
    if (slot_llty == NULL) return false;
    char *vty = NULL;
    char *val = NULL;
    const anl_sexpr *vcty = NULL;
    if (!resolve_operand(f, it[3], &vty, &val, &vcty)) return false;
    (void)vcty;
    const size_t slot_align =
        natural_align_of(b, slot_ty) ? natural_align_of(b, slot_ty) : 1;
    char *p = new_val(f);
    if (p == NULL) return false;
    em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", p, eval,
       offsets[index]);
    if (type_needs_drop(b, slot_ty)) {
      if (!emit_drop_mem(f, slot_ty, p)) return false;
    }
    em(f, "  store %s %s, ptr %s, align %zu", slot_llty, val, p, slot_align);
    return true;
  }
  if (atom_eq(it[0], "closure.make")) {
    if (len != 3u || !is_atom(it[2])) {
      return bfail(b, op,
                   "closure.make requires environment and lift symbol");
    }
    char *ety = NULL;
    char *eval = NULL;
    const anl_sexpr *ecty = NULL;
    if (!resolve_operand(f, it[1], &ety, &eval, &ecty)) return false;
    (void)ety;
    if (b_capture_list_of(ecty) == NULL || !is_list(ecty) ||
        ecty->as.list.len == 0 || !is_atom(ecty->as.list.items[0]) ||
        !atom_eq(ecty->as.list.items[0], "capture-env")) {
      return bfail(b, it[1], "closure.make requires a capture environment");
    }
    const anl_sexpr *lift = find_fn_decl(b, it[2], NULL);
    if (lift == NULL) {
      return bfail(b, it[2], "unknown closure lift function");
    }
    const anl_sexpr *closure_ty = b_closure_type_from_lift(b, lift, ecty);
    if (closure_ty == NULL) return false;
    em(f, "  store ptr @%.*s, ptr %s, align 8",
       (int)it[2]->as.atom.len, it[2]->as.atom.data, eval);
    *ot = "ptr";
    *ov = eval;
    *oct = closure_ty;
    return true;
  }
  if (atom_eq(it[0], "call.closure")) {
    if (len < 2u) {
      return bfail(b, op, "call.closure requires a closure value");
    }
    char *fety = NULL;
    char *fval = NULL;
    const anl_sexpr *fcty = NULL;
    if (!resolve_operand(f, it[1], &fety, &fval, &fcty)) return false;
    (void)fety;
    const anl_sexpr *fparams = NULL, *fret = NULL, *feffects = NULL;
    if (!b_closure_type_parts(fcty, &fparams, &fret, &feffects)) {
      return bfail(b, it[1], "call.closure requires a closure value");
    }
    (void)feffects;
    const size_t arg_count = len - 2u;
    if (fparams->as.list.len - 1u != arg_count) {
      return bfail(b, op,
                   "call.closure argument count does not match closure signature");
    }
    char *fnp = new_val(f);
    if (fnp == NULL) return false;
    em(f, "  %s = load ptr, ptr %s, align 8", fnp, fval);
    anl_buf args;
    anl_buf_init(&args);
    bool ok = b_append(b, &args, "ptr %s", fval);
    for (size_t i = 0; ok && i < arg_count; ++i) {
      char *pty = lltype(b, fparams->as.list.items[i + 1u]);
      if (pty == NULL) {
        ok = false;
        break;
      }
      char *aty = NULL;
      char *av = NULL;
      if (!resolve_operand(f, it[i + 2u], &aty, &av, NULL)) {
        ok = false;
        break;
      }
      (void)aty;
      ok = b_append(b, &args, ", %s %s", pty, av);
    }
    if (!ok) {
      anl_buf_free(&args);
      return false;
    }
    const anl_sexpr *ret_type = fret->as.list.items[1];
    char *rty = lltype(b, ret_type);
    if (rty == NULL) {
      anl_buf_free(&args);
      return false;
    }
    const char *argtext = args.data != NULL ? (char *)args.data : "";
    if (atom_eq(ret_type, "unit")) {
      em(f, "  call i8 %s(%.*s)", fnp, (int)args.len, argtext);
      anl_buf_free(&args);
      *ot = rty;
      *ov = NULL;
      *oct = ret_type;
      return true;
    }
    char *rv = new_val(f);
    if (rv == NULL) {
      anl_buf_free(&args);
      return false;
    }
    em(f, "  %s = call %s %s(%.*s)", rv, rty, fnp, (int)args.len, argtext);
    anl_buf_free(&args);
    *ot = rty;
    *ov = rv;
    *oct = ret_type;
    return true;
  }
  if (atom_eq(it[0], "closure.drop")) {
    if (len != 2u) {
      return bfail(b, op, "closure.drop takes one closure operand");
    }
    char *vty = NULL;
    char *val = NULL;
    const anl_sexpr *vcty = NULL;
    if (!resolve_operand(f, it[1], &vty, &val, &vcty)) return false;
    (void)vty;
    const anl_sexpr *caps = b_capture_list_of(vcty);
    if (caps != NULL && caps->as.list.len >= 2u) {
      const anl_sexpr *types[64];
      size_t offsets[64];
      size_t got = 0, total = 0, align = 0;
      if (!b_capture_env_layout(b, caps, op, types, offsets, &got, &total,
                                &align)) {
        return false;
      }
      (void)got;
      (void)total;
      (void)align;
      for (size_t i = caps->as.list.len - 1u; i >= 1u; --i) {
        const anl_sexpr *cap_form = caps->as.list.items[i];
        if (!form_is(cap_form, "move")) continue;
        const anl_sexpr *cap_ty = types[i - 1u];
        if (!type_needs_drop(b, cap_ty)) continue;
        char *dp = new_val(f);
        if (dp == NULL) return false;
        em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", dp, val,
           offsets[i - 1u]);
        if (!emit_drop_mem(f, cap_ty, dp)) return false;
      }
    }
    em(f, "  call void @anl_obj_free(ptr %s)", val);
    return true;
  }
  const anl_sexpr *head = it[0];
  if (atom_eq(head, "method.make.concrete")) {
    return b_lower_method_make_concrete(f, op, ot, ov, oct);
  }
  if (atom_eq(head, "method.make.dyn")) {
    return b_lower_method_make_dyn(f, op, ot, ov, oct);
  }
  if (atom_eq(head, "unsafe") && len == 2 && is_list(it[1]))
    return lower_op(f, it[1], ot, ov, oct, oderef, opay, opayd, ofdesc, ofbind,
                    offn, omodule_handle);
  if (atom_eq(head, "defer")) {
    if (len < 2) return bfail(b, op, "defer requires at least one instruction");
    for (size_t i = 1; i < len; ++i) {
      char *ity = NULL;
      char *ival = NULL;
      const anl_sexpr *ict = NULL;
      const anl_sexpr *ideref = NULL;
      const anl_sexpr *ipay = NULL;
      const anl_sexpr *ipayd = NULL;
      const anl_ffi_type_desc *ifdesc = NULL;
      const anl_ffi_binding *ifbind = NULL;
      const anl_ffi_function *iffn = NULL;
      char *imodh = NULL;
      if (!lower_op(f, it[i], &ity, &ival, &ict, &ideref, &ipay, &ipayd,
                    &ifdesc, &ifbind, &iffn, &imodh)) {
        return false;
      }
    }
    return true;
  }
  if (atom_eq(head, "const")) {
    if (len < 2) return bfail(b, op, "const requires a type");
    const anl_sexpr *t = it[1];
    char *ty = lltype(b, t);
    if (!ty) return false;
    char *val;
    if (atom_eq(t, "unit")) val = afmt(b, "0");
    else if (atom_eq(t, "bool")) val = afmt(b, "%s", atom_eq(it[2], "true") ? "true" : "false");
    else {
      if (len < 3 || !is_atom(it[2])) return bfail(b, op, "const requires literal");
      val = afmt(b, "%.*s", (int)it[2]->as.atom.len, it[2]->as.atom.data);
    }
    if (!val) return false;
    *ot = ty; *ov = val; *oct = t; return true;
  }
  if (atom_eq(head, "fnref")) {
    if (len != 2 || !is_atom(it[1])) return bfail(b, op, "invalid fnref");
    const anl_sexpr *decl = find_fn_decl(b, it[1], NULL);
    if (!decl) return bfail(b, it[1], "unknown function in fnref");
    const anl_sexpr *ft = fn_type_expr(b, decl);
    if (!ft) return false;
    size_t syml = 0;
    const char *sym = fn_ll_symbol(b, it[1], &syml);
    if (!sym) return false;
    if (b->has_method_values) {
      const char *desc = b_fnval_descriptor(b, sym, syml);
      if (desc == NULL) return false;
      char *v = afmt(b, "@%s", desc);
      if (!v) return false;
      *ot = "ptr"; *ov = v; *oct = ft; return true;
    }
    char *v = afmt(b, "@%.*s", (int)syml, sym);
    if (!v) return false;
    *ot = "ptr"; *ov = v; *oct = ft; return true;
  }
  if (atom_eq(head, "call.indirect")) {
    if (len < 2) return bfail(b, op, "invalid call.indirect");
    char *fty = NULL, *fval = NULL;
    const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[1], &fty, &fval, &cty)) return false;
    (void)fty;
    if (!is_list(cty) ||
        (cty->as.list.len != 4 && cty->as.list.len != 5) ||
        !is_atom(cty->as.list.items[0]) || !atom_eq(cty->as.list.items[0], "fn"))
      return bfail(b, op, "call.indirect requires a function value type");
    const anl_sexpr *fparams = cty->as.list.items[1];
    const anl_sexpr *fret = cty->as.list.items[2];
    if (!is_list(fparams) || fparams->as.list.len < 1 ||
        !is_atom(fparams->as.list.items[0]) ||
        !atom_eq(fparams->as.list.items[0], "params") ||
        !is_list(fret) || fret->as.list.len != 2)
      return bfail(b, op, "malformed function value type");
    const size_t arg_count = len - 2u;
    if (fparams->as.list.len - 1u != arg_count)
      return bfail(b, op, "indirect call argument count mismatch");
    const anl_sexpr *ret_type = fret->as.list.items[1];
    char *rty = lltype(b, ret_type);
    if (!rty) return false;
    anl_buf args; anl_buf_init(&args);
    for (size_t i = 0; i < arg_count; ++i) {
      char *pty = lltype(b, fparams->as.list.items[i + 1u]);
      if (!pty) { anl_buf_free(&args); return false; }
      char *aty = NULL, *av = NULL;
      if (!resolve_operand(f, it[i + 2u], &aty, &av, NULL)) {
        anl_buf_free(&args); return false;
      }
      if (!b_append(b, &args, "%s%s %s", i == 0 ? "" : ", ", pty, av)) {
        anl_buf_free(&args); return false;
      }
    }
    if (b->has_method_values) {
      char *target = new_val(f);
      char *env = new_val(f);
      char *dropp = new_val(f);
      char *ep = new_val(f);
      char *dp = new_val(f);
      if (target == NULL || env == NULL || dropp == NULL || ep == NULL ||
          dp == NULL) {
        anl_buf_free(&args);
        return false;
      }
      em(f, "  %s = load ptr, ptr %s", target, fval);
      em(f, "  %s = getelementptr i8, ptr %s, i64 8", ep, fval);
      em(f, "  %s = load ptr, ptr %s", env, ep);
      em(f, "  %s = getelementptr i8, ptr %s, i64 16", dp, fval);
      em(f, "  %s = load ptr, ptr %s", dropp, dp);
      const size_t id = f->cc_label++;
      char *isnull = new_val(f);
      if (isnull == NULL) {
        anl_buf_free(&args);
        return false;
      }
      em(f, "  %s = icmp eq ptr %s, null", isnull, env);
      em(f, "  br i1 %s, label %%bb_mv_dir_%zu, label %%bb_mv_env_%zu",
         isnull, id, id);
      em(f, "bb_mv_dir_%zu:", id);
      const bool is_unit = atom_eq(ret_type, "unit");
      const char *argtext = args.data != NULL ? (char *)args.data : "";
      char *direct_v = NULL;
      if (is_unit) {
        em(f, "  call i8 %s(%.*s)", target, (int)args.len, argtext);
      } else {
        direct_v = new_val(f);
        if (direct_v == NULL) {
          anl_buf_free(&args);
          return false;
        }
        em(f, "  %s = call %s %s(%.*s)", direct_v, rty, target,
           (int)args.len, argtext);
      }
      em(f, "  br label %%bb_mv_join_%zu", id);
      em(f, "bb_mv_env_%zu:", id);
      char *enva = NULL;
      if (is_unit) {
        if (args.len > 0u) {
          em(f, "  call i8 %s(ptr %s, %.*s)", target, env, (int)args.len,
             argtext);
        } else {
          em(f, "  call i8 %s(ptr %s)", target, env);
        }
      } else {
        char *env_v = new_val(f);
        if (env_v == NULL) {
          anl_buf_free(&args);
          return false;
        }
        if (args.len > 0u) {
          em(f, "  %s = call %s %s(ptr %s, %.*s)", env_v, rty, target, env,
             (int)args.len, argtext);
        } else {
          em(f, "  %s = call %s %s(ptr %s)", env_v, rty, target, env);
        }
        enva = env_v;
      }
      em(f, "  br label %%bb_mv_join_%zu", id);
      em(f, "bb_mv_join_%zu:", id);
      char *rv = NULL;
      if (!is_unit) {
        rv = new_val(f);
        if (rv == NULL) {
          anl_buf_free(&args);
          return false;
        }
        em(f, "  %s = phi %s [ %s, %%bb_mv_dir_%zu ], [ %s, %%bb_mv_env_%zu ]",
           rv, rty, direct_v, id, enva, id);
      }
      const size_t cid = f->cc_label++;
      char *hascleanup = new_val(f);
      if (hascleanup == NULL) {
        anl_buf_free(&args);
        return false;
      }
      em(f, "  %s = icmp ne ptr %s, null", hascleanup, dropp);
      em(f, "  br i1 %s, label %%bb_mv_cl_%zu, label %%bb_mv_done_%zu",
         hascleanup, cid, cid);
      em(f, "bb_mv_cl_%zu:", cid);
      em(f, "  call void %s(ptr %s)", dropp, fval);
      em(f, "  br label %%bb_mv_done_%zu", cid);
      em(f, "bb_mv_done_%zu:", cid);
      anl_buf_free(&args);
      *ot = rty;
      *ov = is_unit ? NULL : rv;
      *oct = ret_type;
      return true;
    }
    if (atom_eq(ret_type, "unit")) {
      em(f, "  call i8 %s(%.*s)", fval, (int)args.len,
         args.data ? (char *)args.data : "");
      anl_buf_free(&args);
      *ot = rty; *ov = NULL; *oct = ret_type;
      return true;
    }
    char *v = new_val(f);
    em(f, "  %s = call %s %s(%.*s)", v, rty, fval, (int)args.len,
       args.data ? (char *)args.data : "");
    anl_buf_free(&args);
    *ot = rty; *ov = v; *oct = ret_type;
    return true;
  }
  if (atom_eq(head, "copy") || atom_eq(head, "move")) {
    if (len != 2) return bfail(b, op, "copy/move takes one place");
    *ot = *ov = NULL;
    const anl_sexpr *e = it[1];
    const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, e, ot, ov, &cty)) return false;
    *oct = cty;
    if (cty != NULL) {
      (void)ffi_desc_from_type(f, cty, ofdesc, ofbind);
    }
    size_t ri = 0;
    if (temp_index(e, &ri) && f->temp_deref[ri] != NULL) {
      *oderef = f->temp_deref[ri];
    } else if (is_list(cty) && cty->as.list.len >= 2 &&
               is_atom(cty->as.list.items[0])) {
      const anl_sexpr *ch = cty->as.list.items[0];
      if ((atom_eq(ch, "ref") || atom_eq(ch, "ref-mut")) &&
          cty->as.list.len == 3) {
        *oderef = cty->as.list.items[2];
      } else if (atom_eq(ch, "own") || atom_eq(ch, "shared") ||
                 atom_eq(ch, "ptr") || atom_eq(ch, "ptr-mut")) {
        *oderef = cty->as.list.items[1];
      }
    }
    if (atom_eq(head, "move") && cty != NULL && type_needs_drop(b, cty)) {
      size_t ti = 0;
      if (!(is_atom(e) && temp_index(e, &ti))) {
        const anl_sexpr *pcty = NULL;
        char *pptr = NULL;
        size_t palign = 0;
        if (!place_ptr_ex(f, e, &pcty, &pptr, &palign)) return false;
        char *pty = lltype(b, pcty);
        if (!pty) return false;
        size_t pnat = natural_align_of(b, pcty);
        if (palign > 0 && pnat > 0 && palign < pnat)
          em(f, "  store %s zeroinitializer, ptr %s, align %zu", pty, pptr, palign);
        else
          em(f, "  store %s zeroinitializer, ptr %s", pty, pptr);
      }
    }
    return true;
  }
  if (atom_eq(head, "store")) {
    if (len != 3) return bfail(b, op, "store takes place and value");
    if (f->use_ssa && is_atom(it[1])) {
      blocal *loc = find_local(f, it[1]);
      if (loc != NULL) {
        size_t lidx = (size_t)(loc - f->locals);
        if (lidx < 256u && f->ssa_slot[lidx] >= 0) {
          char *vty = NULL, *val = NULL;
          if (!resolve_operand(f, it[2], &vty, &val, NULL)) return false;
          f->ssa_cur[f->ssa_slot[lidx]] = val;
          if (b->dbg != NULL && f->ssa_var_md[f->ssa_slot[lidx]] != 0)
            em(f, "  call void @llvm.dbg.value(metadata %s %s, metadata !%zu, metadata !DIExpression())",
               loc->lltype, val, f->ssa_var_md[f->ssa_slot[lidx]]);
          return true;
        }
      }
    }
    const anl_sexpr *cty = NULL;
    char *ptr = NULL;
    size_t align = 0;
    if (!place_ptr_ex(f, it[1], &cty, &ptr, &align)) return false;
    char *vty = NULL, *val = NULL;
    if (!resolve_operand(f, it[2], &vty, &val, NULL)) return false;
    char *ty = lltype(b, cty);
    if (!ty) return false;
    size_t nat = natural_align_of(b, cty);
    if (align > 0 && nat > 0 && align < nat)
      em(f, "  store %s %s, ptr %s, align %zu", ty, val, ptr, align);
    else
      em(f, "  store %s %s, ptr %s", ty, val, ptr);
    return true;
  }
  if (atom_eq(head, "ptr.addr")) {
    if (len != 2) return bfail(b, op, "invalid ptr.addr");
    const anl_sexpr *pcty = NULL;
    char *ptr = NULL;
    if (!place_ptr_ex(f, it[1], &pcty, &ptr, NULL)) return false;
    const anl_sexpr *pt = ptr_type_of(b, pcty, true);
    if (!pt) return false;
    *ot = "ptr"; *ov = ptr; *oct = pt; return true;
  }
  if (atom_eq(head, "ptr.load")) {
    if (len != 2) return bfail(b, op, "invalid ptr.load");
    char *pty = NULL, *pv = NULL;
    const anl_sexpr *pcty = NULL;
    if (!resolve_operand(f, it[1], &pty, &pv, &pcty)) return false;
    const anl_sexpr *tgt = rawptr_target_of(pcty);
    if (!tgt) return bfail(b, op, "ptr.load requires a raw pointer");
    size_t al = 0;
    if (!rawptr_alignment(b, tgt, op, &al)) return false;
    if (atom_eq(tgt, "bool")) {
      char *bval = new_val(f);
      char *v = new_val(f);
      em(f, "  %s = load i8, ptr %s, align %zu", bval, pv, al);
      em(f, "  %s = icmp ne i8 %s, 0", v, bval);
      *ot = "i1"; *ov = v; *oct = tgt; return true;
    }
    char *ty = lltype(b, tgt);
    if (!ty) return false;
    char *v = new_val(f);
    em(f, "  %s = load %s, ptr %s, align %zu", v, ty, pv, al);
    *ot = ty; *ov = v; *oct = tgt; return true;
  }
  if (atom_eq(head, "ptr.store")) {
    if (len != 3) return bfail(b, op, "invalid ptr.store");
    char *pty = NULL, *pv = NULL;
    const anl_sexpr *pcty = NULL;
    if (!resolve_operand(f, it[1], &pty, &pv, &pcty)) return false;
    const anl_sexpr *tgt = rawptr_target_of(pcty);
    if (!tgt) return bfail(b, op, "ptr.store requires a mutable raw pointer");
    char *vty = NULL, *val = NULL;
    if (!resolve_operand(f, it[2], &vty, &val, NULL)) return false;
    size_t al = 0;
    if (!rawptr_alignment(b, tgt, op, &al)) return false;
    if (atom_eq(tgt, "bool")) {
      char *bval = new_val(f);
      em(f, "  %s = zext i1 %s to i8", bval, val);
      em(f, "  store i8 %s, ptr %s, align %zu", bval, pv, al);
      return true;
    }
    char *ty = lltype(b, tgt);
    if (!ty) return false;
    em(f, "  store %s %s, ptr %s, align %zu", ty, val, pv, al);
    return true;
  }
  if (atom_eq(head, "ptr.offset")) {
    if (len != 3) return bfail(b, op, "invalid ptr.offset");
    char *pty = NULL, *pv = NULL;
    const anl_sexpr *pcty = NULL;
    if (!resolve_operand(f, it[1], &pty, &pv, &pcty)) return false;
    if (!rawptr_target_of(pcty))
      return bfail(b, op, "ptr.offset requires a raw pointer");
    char *oty = NULL, *offv = NULL;
    if (!resolve_operand(f, it[2], &oty, &offv, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", v, pv, offv);
    *ot = "ptr"; *ov = v; *oct = pcty; return true;
  }
  if (atom_eq(head, "ptr.to_u64")) {
    if (len != 2) return bfail(b, op, "invalid ptr.to_u64");
    char *pty = NULL, *pv = NULL;
    const anl_sexpr *pcty = NULL;
    if (!resolve_operand(f, it[1], &pty, &pv, &pcty)) return false;
    if (!rawptr_target_of(pcty))
      return bfail(b, op, "ptr.to_u64 requires a raw pointer");
    char *v = new_val(f);
    em(f, "  %s = ptrtoint ptr %s to i64", v, pv);
    *ot = "i64"; *ov = v; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "ptr.from_u64")) {
    if (len != 3) return bfail(b, op, "invalid ptr.from_u64");
    const anl_sexpr *pt = ptr_type_of(b, it[1], true);
    if (!pt) return false;
    char *nty = NULL, *nv = NULL;
    if (!resolve_operand(f, it[2], &nty, &nv, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", v, nv);
    *ot = "ptr"; *ov = v; *oct = pt; return true;
  }
  if (atom_eq(head, "ptr.null")) {
    if (len != 2) return bfail(b, op, "invalid ptr.null");
    const anl_sexpr *pt = ptr_type_of(b, it[1], true);
    if (!pt) return false;
    *ot = "ptr"; *ov = "null"; *oct = pt; return true;
  }
  if (atom_eq(head, "ptr.is_null")) {
    if (len != 2) return bfail(b, op, "invalid ptr.is_null");
    char *pty = NULL, *pv = NULL;
    if (!resolve_operand(f, it[1], &pty, &pv, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = icmp eq ptr %s, null", v, pv);
    *ot = "i1"; *ov = v; *oct = btype_atom("bool"); return true;
  }
  if (atom_eq(head, "ptr.eq")) {
    if (len != 3) return bfail(b, op, "invalid ptr.eq");
    char *aty = NULL, *av = NULL, *bty = NULL, *bv = NULL;
    if (!resolve_operand(f, it[1], &aty, &av, NULL) ||
        !resolve_operand(f, it[2], &bty, &bv, NULL))
      return false;
    char *v = new_val(f);
    em(f, "  %s = icmp eq ptr %s, %s", v, av, bv);
    *ot = "i1"; *ov = v; *oct = btype_atom("bool"); return true;
  }
  if (atom_eq(head, "drop")) {
    if (len != 2) return bfail(b, op, "drop takes one operand");
    const anl_sexpr *operand = it[1];
    size_t ti = 0;
    if (is_atom(operand) && temp_index(operand, &ti)) {
      char *ty = NULL, *val = NULL;
      const anl_sexpr *cty = NULL;
      if (!resolve_operand(f, operand, &ty, &val, &cty)) return false;
      if (cty != NULL && type_needs_drop(b, cty)) {
        if (!emit_drop_value(f, cty, ty, val)) return false;
      }
      return true;
    }
    if (is_atom(operand)) {
      blocal *loc = find_local(f, operand);
      if (loc != NULL && !type_needs_drop(b, loc->type)) return true;
    }
    const anl_sexpr *cty = NULL;
    char *ptr = NULL;
    if (!place_ptr_ex(f, operand, &cty, &ptr, NULL)) return false;
    if (cty != NULL && !emit_drop_mem(f, cty, ptr)) return false;
    return true;
  }
  if (atom_eq(head, "loan.end")) return true;
  if (atom_eq(head, "check.cond")) {
    if (len != 2) return bfail(b, op, "check.cond takes one bool");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f, it[1], &t, &v, NULL)) return false;
    size_t id = f->cc_label++;
    em(f, "  br i1 %s, label %%bb_check_ok_%zu, label %%bb_check_fail_%zu", v, id, id);
    em(f, "bb_check_fail_%zu:", id);
    if (!emit_proven_trap(f, ANL_TRAP_CONTRACT_MESSAGE)) return false;
    em(f, "bb_check_ok_%zu:", id);
    return true;
  }
  if (atom_eq(head, "region.open")) {
    if (len != 2 || !is_atom(it[1])) return bfail(b, op, "region.open takes one region name");
    if (f->region_count >= 16) return bfail(b, op, "too many dynamic regions");
    for (size_t k = 0; k < f->region_count; ++k) {
      const anl_sexpr *rn = f->region_names[k];
      if (rn && is_atom(rn) && rn->as.atom.len == it[1]->as.atom.len &&
          memcmp(rn->as.atom.data, it[1]->as.atom.data, rn->as.atom.len) == 0)
        return bfail(b, op, "dynamic region opened more than once");
    }
    char *tok = new_val(f);
    em(f, "  %s = call ptr @anl_region_open()", tok);
    char *slot = new_val(f);
    {
      char line[256];
      int n = snprintf(line, sizeof(line), "  %s = alloca ptr\n", slot);
      if (n < 0 || (size_t)n >= sizeof(line)) { b->oom = true; return false; }
      if (!anl_buf_append(&f->scratch, line, (size_t)n)) { b->oom = true; return false; }
    }
    em(f, "  store ptr %s, ptr %s", tok, slot);
    f->region_names[f->region_count] = it[1];
    f->region_slots[f->region_count] = slot;
    f->region_count++;
    *ot = "ptr"; *ov = tok; *oct = btype_atom("region-token"); return true;
  }
  if (atom_eq(head, "region.close")) {
    if (len != 2) return bfail(b, op, "region.close takes token");
    char *t = NULL, *v = NULL;
    const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[1], &t, &v, &cty)) return false;
    if (cty != NULL && !atom_eq(cty, "region-token"))
      return bfail(b, op, "region.close requires a region token");
    em(f, "  call void @anl_region_close(ptr %s)", v);
    return true;
  }
  if (atom_eq(head, "region.alloc")) {
    if (len != 3 || !is_atom(it[1])) return bfail(b, op, "region.alloc takes region and value");
    char *slot = NULL;
    for (size_t k = 0; k < f->region_count; ++k) {
      const anl_sexpr *rn = f->region_names[k];
      if (rn && is_atom(rn) && rn->as.atom.len == it[1]->as.atom.len &&
          memcmp(rn->as.atom.data, it[1]->as.atom.data, rn->as.atom.len) == 0) {
        slot = f->region_slots[k]; break;
      }
    }
    if (!slot) return bfail(b, op, "unknown dynamic region");
    char *t = NULL, *v = NULL; const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[2], &t, &v, &cty)) return false;
    if (cty == NULL) return bfail(b, op, "region.alloc requires a known value type");
    size_t sz = 1, al = 1;
    if (!type_size_align(b, cty, &sz, &al)) return false;
    size_t nat_al = al > 0 ? al : 1;
    size_t alloc_al = nat_al < 8 ? 8 : nat_al;
    if (alloc_al > 32)
      return bfail(b, op, "region allocation alignment exceeds runtime limit");
    const char *drop_fn = NULL;
    if (type_needs_drop(b, cty)) {
      drop_fn = drop_helper(b, cty);
      if (drop_fn == NULL) return false;
    }
    char *tok = new_val(f);
    em(f, "  %s = load ptr, ptr %s", tok, slot);
    char *cell = new_val(f);
    if (drop_fn != NULL)
      em(f, "  %s = call ptr @anl_region_push(ptr %s, i64 %zu, i64 %zu, ptr @%s)",
         cell, tok, sz, alloc_al, drop_fn);
    else
      em(f, "  %s = call ptr @anl_region_push(ptr %s, i64 %zu, i64 %zu, ptr null)",
         cell, tok, sz, alloc_al);
    em(f, "  store %s %s, ptr %s, align %zu", t, v, cell, nat_al);
    const anl_sexpr *rt = b_region_ref_type(b, "ref-mut", it[1], cty);
    if (rt == NULL) return false;
    *ot = "ptr"; *ov = cell; *oct = rt; *oderef = cty; return true;
  }
  if (atom_eq(head, "own.new") || atom_eq(head, "shared.new")) {
    if (len != 2) return bfail(b, op, "own/shared new takes one value");
    char *t = NULL, *v = NULL; const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[1], &t, &v, &cty)) return false;
    if (cty == NULL) return bfail(b, op, "own/shared new requires a known value type");
    size_t sz = 1, al = 1;
    if (!type_size_align(b, cty, &sz, &al)) return false;
    size_t nat_al = al > 0 ? al : 1;
    size_t alloc_al = nat_al < 8 ? 8 : nat_al;
    if (alloc_al > 32)
      return bfail(b, op, "handle payload alignment exceeds runtime limit");
    char *cell = new_val(f);
    if (atom_eq(head, "own.new"))
      em(f, "  %s = call ptr @anl_obj_alloc_align(i64 %zu, i64 %zu)", cell, sz, alloc_al);
    else
      em(f, "  %s = call ptr @anl_shared_alloc(i64 %zu, i64 %zu)", cell, sz, alloc_al);
    em(f, "  store %s %s, ptr %s, align %zu", t, v, cell, nat_al);
    const anl_sexpr *wt = b_wrap_type(b, atom_eq(head, "own.new") ? "own" : "shared", cty);
    if (wt == NULL) return false;
    *ot = "ptr"; *ov = cell; *oct = wt; *oderef = cty; return true;
  }
  if (atom_eq(head, "own.take")) {
    if (len != 2) return bfail(b, op, "own.take takes handle");
    char *t = NULL, *v = NULL; const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[1], &t, &v, &cty)) return false;
    if (!is_list(cty) || cty->as.list.len != 2 ||
        !atom_eq(cty->as.list.items[0], "own"))
      return bfail(b, op, "own.take requires an own handle");
    const anl_sexpr *inner = cty->as.list.items[1];
    char *ity = lltype(b, inner);
    if (!ity) return false;
    size_t id = f->cc_label++;
    char *isnull = new_val(f);
    char *val = new_val(f);
    em(f, "  %s = icmp eq ptr %s, null", isnull, v);
    em(f, "  br i1 %s, label %%bb_own_take_bad_%zu, label %%bb_own_take_ok_%zu",
       isnull, id, id);
    em(f, "bb_own_take_bad_%zu:", id);
    em(f, "  call void @anl_str_cleanup()");
    em(f, "  call void @abort()");
    em(f, "  unreachable");
    em(f, "bb_own_take_ok_%zu:", id);
    em(f, "  %s = load %s, ptr %s", val, ity, v);
    em(f, "  call void @anl_obj_free(ptr %s)", v);
    em(f, "  br label %%bb_own_take_done_%zu", id);
    em(f, "bb_own_take_done_%zu:", id);
    *ot = ity; *ov = val; *oct = inner; return true;
  }
  if (atom_eq(head, "own.drop") || atom_eq(head, "shared.drop")) {
    const bool is_own = atom_eq(head, "own.drop");
    if (len != 2) return bfail(b, op, "handle drop takes handle");
    char *t = NULL, *v = NULL; const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[1], &t, &v, &cty)) return false;
    if (!is_list(cty) || cty->as.list.len != 2 ||
        !atom_eq(cty->as.list.items[0], is_own ? "own" : "shared"))
      return bfail(b, op, is_own ? "own.drop requires an own handle"
                                 : "shared.drop requires a shared handle");
    if (!emit_drop_value(f, cty, t, v)) return false;
    return true;
  }
  if (atom_eq(head, "shared.clone")) {
    if (len != 2) return bfail(b, op, "shared.clone takes handle");
    char *t = NULL, *v = NULL; const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[1], &t, &v, &cty)) return false;
    if (!is_list(cty) || cty->as.list.len != 2 ||
        !atom_eq(cty->as.list.items[0], "shared"))
      return bfail(b, op, "shared.clone requires a shared handle");
    em(f, "  call void @anl_shared_retain(ptr %s)", v);
    *ot = "ptr"; *ov = v; *oct = cty; *oderef = cty->as.list.items[1]; return true;
  }
  if (atom_eq(head, "shared.borrow")) {
    if (len != 4) return bfail(b, op, "invalid shared.borrow");
    char *t = NULL, *v = NULL; const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[3], &t, &v, &cty)) return false;
    if (!is_list(cty) || cty->as.list.len != 2 ||
        !atom_eq(cty->as.list.items[0], "shared"))
      return bfail(b, op, "shared.borrow requires a shared handle");
    const anl_sexpr *inner = cty->as.list.items[1];
    char *checked = new_val(f);
    em(f, "  %s = call ptr @anl_shared_payload(ptr %s)", checked, v);
    *ot = "ptr"; *ov = checked; *oderef = inner;
    *oct = b_region_ref_type(b, "ref", it[2], inner);
    if (*oct == NULL) return false;
    return true;
  }
  if (atom_eq(head, "reborrow.shared") || atom_eq(head, "reborrow.mut")) {
    if (len != 4) return bfail(b, op, "invalid reborrow");
    size_t ri = 0;
    char *t = NULL, *v = NULL; const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[3], &t, &v, &cty)) return false;
    const anl_sexpr *inner = NULL;
    if (temp_index(it[3], &ri)) inner = f->temp_deref[ri];
    if (inner == NULL && is_list(cty) && cty->as.list.len == 3 &&
        is_atom(cty->as.list.items[0]) &&
        (atom_eq(cty->as.list.items[0], "ref") ||
         atom_eq(cty->as.list.items[0], "ref-mut")))
      inner = cty->as.list.items[2];
    if (inner == NULL) inner = cty;
    if (inner == NULL) return bfail(b, op, "reborrow requires a reference type");
    *ot = "ptr"; *ov = v; *oderef = inner;
    *oct = b_region_ref_type(b, atom_eq(head, "reborrow.mut") ? "ref-mut" : "ref",
                             it[2], inner);
    if (*oct == NULL) return false;
    return true;
  }
  if (atom_eq(head, "borrow.shared") || atom_eq(head, "borrow.mut")) {
    if (len != 4) return bfail(b, op, "invalid borrow");
    const anl_sexpr *cty = NULL;
    char *ptr = NULL;
    if (!place_ptr(f, it[3], &cty, &ptr)) return false;
    *ot = "ptr";
    *ov = ptr;
    *oderef = cty;
    *oct = b_region_ref_type(b, atom_eq(head, "borrow.mut") ? "ref-mut" : "ref",
                             it[2], cty);
    if (*oct == NULL) return false;
    return true;
  }
  if (atom_eq(head, "arith")) {
    if (len != 6) return bfail(b, op, "invalid arith");
    const anl_sexpr *mode = it[1], *aop = it[2], *t = it[3];
    char *ty = lltype(b, t);
    if (!ty) return false;
    char *aty = NULL, *av = NULL, *bty = NULL, *bv = NULL;
    if (!resolve_operand(f, it[4], &aty, &av, NULL) || !resolve_operand(f, it[5], &bty, &bv, NULL))
      return false;
    bool is_float = atom_eq(t, "f32") || atom_eq(t, "f64");
    unsigned bits = 0; bool sgn = false; int_bits(t, &bits, &sgn);
    const char *iop = NULL;
    if (is_float) {
      iop = atom_eq(aop, "add") ? "fadd" : atom_eq(aop, "sub") ? "fsub" :
            atom_eq(aop, "mul") ? "fmul" : atom_eq(aop, "div") ? "fdiv" : "frem";
    } else if (atom_eq(aop, "add")) iop = "add";
    else if (atom_eq(aop, "sub")) iop = "sub";
    else if (atom_eq(aop, "mul")) iop = "mul";
    else if (atom_eq(aop, "div")) iop = sgn ? "sdiv" : "udiv";
    else iop = sgn ? "srem" : "urem";
    if (atom_eq(mode, "checked")) {
      char *res_ty = afmt(b, "{ i1, %s }", ty);
      if (!res_ty) return false;
      char *ok = afmt(b, "true");
      char *val = NULL;
      if (!is_float && bits > 0 && (atom_eq(aop, "div") || atom_eq(aop, "rem"))) {
        char *bad = new_val(f);
        em(f, "  %s = icmp eq %s %s, 0", bad, ty, bv);
        if (sgn && bits <= 64) {
          char *minc = fmt_signed_limit(b, bits, false);
          if (minc == NULL) return false;
          char *is_min = new_val(f), *is_neg1 = new_val(f);
          char *ovf = new_val(f), *merged = new_val(f);
          em(f, "  %s = icmp eq %s %s, %s", is_min, ty, av, minc);
          em(f, "  %s = icmp eq %s %s, -1", is_neg1, ty, bv);
          em(f, "  %s = and i1 %s, %s", ovf, is_min, is_neg1);
          em(f, "  %s = or i1 %s, %s", merged, bad, ovf);
          bad = merged;
        }
        char *safe_b = new_val(f);
        em(f, "  %s = select i1 %s, %s 1, %s %s", safe_b, bad, ty, ty, bv);
        char *v = new_val(f);
        em(f, "  %s = %s %s %s, %s", v, iop, ty, av, safe_b);
        char *okv = new_val(f);
        em(f, "  %s = xor i1 %s, true", okv, bad);
        ok = okv; val = v;
      } else if (!is_float && bits > 0 && (atom_eq(aop, "add") || atom_eq(aop, "sub") || atom_eq(aop, "mul"))) {
        const char *pre = sgn ? "s" : "u";
        const char *opn = atom_eq(aop, "add") ? "add" : atom_eq(aop, "sub") ? "sub" : "mul";
        char *pair = new_val(f);
        char *ovf = new_val(f), *vv = new_val(f), *nv = new_val(f);
        em(f, "  %s = call { %s, i1 } @llvm.%s%s.with.overflow.%s(%s %s, %s %s)",
           pair, ty, pre, opn, ty, ty, av, ty, bv);
        em(f, "  %s = extractvalue { %s, i1 } %s, 1", ovf, ty, pair);
        em(f, "  %s = extractvalue { %s, i1 } %s, 0", vv, ty, pair);
        em(f, "  %s = xor i1 %s, true", nv, ovf);
        ok = nv; val = vv;
      } else {
        char *v = new_val(f);
        em(f, "  %s = %s %s %s, %s", v, iop, ty, av, bv);
        val = v;
      }
      char *r1 = new_val(f), *r2 = new_val(f);
      em(f, "  %s = insertvalue %s undef, i1 %s, 0", r1, res_ty, ok);
      em(f, "  %s = insertvalue %s %s, %s %s, 1", r2, res_ty, r1, ty, val);
      const anl_sexpr *rty = b_wrap_type(b, "result", t);
      if (!rty) return false;
      *ot = res_ty; *ov = r2; *opay = t; *oct = rty;
      return true;
    }
    if (atom_eq(mode, "sat") && !is_float && bits > 0 &&
        (atom_eq(aop, "add") || atom_eq(aop, "sub") || atom_eq(aop, "mul"))) {
      if (atom_eq(aop, "mul") && bits <= 64) {
        const char *pre = sgn ? "s" : "u";
        char *pair = new_val(f);
        char *ovf = new_val(f), *vv = new_val(f);
        em(f, "  %s = call { %s, i1 } @llvm.%smul.with.overflow.%s(%s %s, %s %s)",
           pair, ty, pre, ty, ty, av, ty, bv);
        em(f, "  %s = extractvalue { %s, i1 } %s, 1", ovf, ty, pair);
        em(f, "  %s = extractvalue { %s, i1 } %s, 0", vv, ty, pair);
        char *sat_operand = NULL;
        if (sgn) {
          char *maxc = fmt_signed_limit(b, bits, true);
          char *minc = fmt_signed_limit(b, bits, false);
          if (maxc == NULL || minc == NULL) return false;
          char *aneg = new_val(f), *bneg = new_val(f), *same = new_val(f);
          em(f, "  %s = icmp slt %s %s, 0", aneg, ty, av);
          em(f, "  %s = icmp slt %s %s, 0", bneg, ty, bv);
          em(f, "  %s = icmp eq i1 %s, %s", same, aneg, bneg);
          sat_operand = new_val(f);
          em(f, "  %s = select i1 %s, %s %s, %s %s", sat_operand, same, ty, maxc, ty, minc);
        } else {
          sat_operand = fmt_unsigned_max(b, bits);
          if (sat_operand == NULL) return false;
        }
        char *res = new_val(f);
        em(f, "  %s = select i1 %s, %s %s, %s %s", res, ovf, ty, sat_operand, ty, vv);
        *ot = ty; *ov = res; *oct = t; return true;
      }
      char *v = new_val(f);
      const char *pre = sgn ? "s" : "u";
      const char *opn = atom_eq(aop, "add") ? "add" : atom_eq(aop, "sub") ? "sub" : "mul";
      em(f, "  %s = call %s @llvm.%s%s.sat.%s(%s %s, %s %s)", v, ty, pre, opn,
         ty, ty, av, ty, bv);
      *ot = ty; *ov = v; *oct = t; return true;
    }
    if (atom_eq(mode, "proven") && !is_float && bits > 0 && bits <= 64) {
      if (atom_eq(aop, "div") || atom_eq(aop, "rem")) {
        char *bad = new_val(f);
        em(f, "  %s = icmp eq %s %s, 0", bad, ty, bv);
        size_t id = f->cc_label++;
        em(f, "  br i1 %s, label %%bb_prov_divzero_%zu, label %%bb_prov_divchk_%zu",
           bad, id, id);
        em(f, "bb_prov_divzero_%zu:", id);
        if (!emit_proven_trap(f, ANL_TRAP_DIV_ZERO_MESSAGE)) return false;
        em(f, "bb_prov_divchk_%zu:", id);
        if (sgn) {
          char *minc = fmt_signed_limit(b, bits, false);
          if (minc == NULL) return false;
          char *is_min = new_val(f), *is_neg1 = new_val(f), *ovf = new_val(f);
          em(f, "  %s = icmp eq %s %s, %s", is_min, ty, av, minc);
          em(f, "  %s = icmp eq %s %s, -1", is_neg1, ty, bv);
          em(f, "  %s = and i1 %s, %s", ovf, is_min, is_neg1);
          size_t id2 = f->cc_label++;
          em(f, "  br i1 %s, label %%bb_prov_divovf_%zu, label %%bb_prov_divok_%zu",
             ovf, id2, id2);
          em(f, "bb_prov_divovf_%zu:", id2);
          if (!emit_proven_trap(f, ANL_TRAP_DIV_OVERFLOW_MESSAGE)) return false;
          em(f, "bb_prov_divok_%zu:", id2);
        }
        char *v = new_val(f);
        em(f, "  %s = %s %s %s, %s", v, iop, ty, av, bv);
        *ot = ty; *ov = v; *oct = t; return true;
      }
      if (atom_eq(aop, "add") || atom_eq(aop, "sub") || atom_eq(aop, "mul")) {
        const char *pre = sgn ? "s" : "u";
        const char *opn = atom_eq(aop, "add") ? "add" : atom_eq(aop, "sub") ? "sub" : "mul";
        char *pair = new_val(f);
        char *ovf = new_val(f), *vv = new_val(f);
        em(f, "  %s = call { %s, i1 } @llvm.%s%s.with.overflow.%s(%s %s, %s %s)",
           pair, ty, pre, opn, ty, ty, av, ty, bv);
        em(f, "  %s = extractvalue { %s, i1 } %s, 1", ovf, ty, pair);
        em(f, "  %s = extractvalue { %s, i1 } %s, 0", vv, ty, pair);
        size_t id = f->cc_label++;
        em(f, "  br i1 %s, label %%bb_prov_arith_%zu, label %%bb_prov_arith_ok_%zu",
           ovf, id, id);
        em(f, "bb_prov_arith_%zu:", id);
        if (!emit_proven_trap(f, ANL_TRAP_ARITH_MESSAGE)) return false;
        em(f, "bb_prov_arith_ok_%zu:", id);
        *ot = ty; *ov = vv; *oct = t; return true;
      }
    }
    char *v = new_val(f);
    em(f, "  %s = %s %s %s, %s", v, iop, ty, av, bv);
    *ot = ty; *ov = v; *oct = t; return true;
  }
  if (atom_eq(head, "shift")) {
    if (len != 6) return bfail(b, op, "invalid shift");
    const anl_sexpr *mode = it[1], *sop = it[2], *t = it[3];
    char *ty = lltype(b, t); if (!ty) return false;
    char *aty = NULL, *av = NULL, *bty = NULL, *bv = NULL;
    if (!resolve_operand(f, it[4], &aty, &av, NULL) || !resolve_operand(f, it[5], &bty, &bv, NULL))
      return false;
    unsigned bits = 0; bool sgn = false; int_bits(t, &bits, &sgn);
    const char *llop = atom_eq(sop, "shl") ? "shl" : (sgn ? "ashr" : "lshr");
    char *v = new_val(f);
    if (bits > 0 && bits <= 64) {
      if (atom_eq(mode, "checked")) {
        char *okv = new_val(f);
        em(f, "  %s = icmp ult %s %s, %u", okv, ty, bv, bits);
        char *safe = new_val(f);
        em(f, "  %s = select i1 %s, %s %s, %s 0", safe, okv, ty, bv, ty);
        em(f, "  %s = %s %s %s, %s", v, llop, ty, av, safe);
        char *res_ty = afmt(b, "{ i1, %s }", ty);
        char *r1 = new_val(f), *r2 = new_val(f);
        em(f, "  %s = insertvalue %s undef, i1 %s, 0", r1, res_ty, okv);
        em(f, "  %s = insertvalue %s %s, %s %s, 1", r2, res_ty, r1, ty, v);
        const anl_sexpr *rty = b_wrap_type(b, "result", t);
        if (!rty) return false;
        *ot = res_ty; *ov = r2; *opay = t; *oct = rty; return true;
      }
      if (atom_eq(mode, "proven")) {
        char *okv = new_val(f);
        em(f, "  %s = icmp ult %s %s, %u", okv, ty, bv, bits);
        size_t id = f->cc_label++;
        em(f, "  br i1 %s, label %%bb_prov_shift_ok_%zu, label %%bb_prov_shift_trap_%zu",
           okv, id, id);
        em(f, "bb_prov_shift_trap_%zu:", id);
        if (!emit_proven_trap(f, ANL_TRAP_SHIFT_MESSAGE)) return false;
        em(f, "bb_prov_shift_ok_%zu:", id);
        em(f, "  %s = %s %s %s, %s", v, llop, ty, av, bv);
        *ot = ty; *ov = v; *oct = t; return true;
      }
      char *cnt = new_val(f);
      em(f, "  %s = and %s %s, %u", cnt, ty, bv, bits - 1u);
      em(f, "  %s = %s %s %s, %s", v, llop, ty, av, cnt);
      *ot = ty; *ov = v; *oct = t; return true;
    }
    em(f, "  %s = %s %s %s, %s", v, llop, ty, av, bv);
    if (atom_eq(mode, "checked")) {
      char *res_ty = afmt(b, "{ i1, %s }", ty);
      char *r1 = new_val(f), *r2 = new_val(f);
      em(f, "  %s = insertvalue %s undef, i1 true, 0", r1, res_ty);
      em(f, "  %s = insertvalue %s %s, %s %s, 1", r2, res_ty, r1, ty, v);
      const anl_sexpr *rty = b_wrap_type(b, "result", t);
      if (!rty) return false;
      *ot = res_ty; *ov = r2; *opay = t; *oct = rty; return true;
    }
    *ot = ty; *ov = v; *oct = t; return true;
  }
  if (atom_eq(head, "bit")) {
    if (len != 5) return bfail(b, op, "invalid bit");
    const char *llop = atom_eq(it[1], "and") ? "and" : atom_eq(it[1], "or") ? "or" : "xor";
    const anl_sexpr *t = it[2]; char *ty = lltype(b, t); if (!ty) return false;
    char *aty = NULL, *av = NULL, *bty = NULL, *bv = NULL;
    if (!resolve_operand(f, it[3], &aty, &av, NULL) || !resolve_operand(f, it[4], &bty, &bv, NULL))
      return false;
    char *v = new_val(f);
    em(f, "  %s = %s %s %s, %s", v, llop, ty, av, bv);
    *ot = ty; *ov = v; *oct = t; return true;
  }
  if (atom_eq(head, "unary")) {
    if (len >= 2 && atom_eq(it[1], "bitnot") && len == 4) {
      const anl_sexpr *t = it[2]; char *ty = lltype(b, t); if (!ty) return false;
      char *aty = NULL, *av = NULL;
      if (!resolve_operand(f, it[3], &aty, &av, NULL)) return false;
      char *v = new_val(f);
      em(f, "  %s = xor %s %s, -1", v, ty, av);
      *ot = ty; *ov = v; *oct = t; return true;
    }
    if (len >= 2 && atom_eq(it[1], "fneg") && len == 4) {
      const anl_sexpr *t = it[2]; char *ty = lltype(b, t); if (!ty) return false;
      char *aty = NULL, *av = NULL;
      if (!resolve_operand(f, it[3], &aty, &av, NULL)) return false;
      char *v = new_val(f);
      em(f, "  %s = fneg %s %s", v, ty, av);
      *ot = ty; *ov = v; *oct = t; return true;
    }
    if (len == 5 && atom_eq(it[1], "neg")) {
      const anl_sexpr *mode = it[2], *t = it[3];
      char *ty = lltype(b, t); if (!ty) return false;
      char *aty = NULL, *av = NULL;
      if (!resolve_operand(f, it[4], &aty, &av, NULL)) return false;
      if (atom_eq(mode, "checked")) {
        char *res_ty = afmt(b, "{ i1, %s }", ty);
        char *ok = "true";
        char *val = NULL;
        unsigned bits = 0; bool sgn = false; int_bits(t, &bits, &sgn);
        if (bits > 0 && sgn) {
          char *pair = new_val(f), *ovf = new_val(f), *vv = new_val(f), *nv = new_val(f);
          em(f, "  %s = call { %s, i1 } @llvm.ssub.with.overflow.%s(%s 0, %s %s)",
             pair, ty, ty, ty, ty, av);
          em(f, "  %s = extractvalue { %s, i1 } %s, 1", ovf, ty, pair);
          em(f, "  %s = extractvalue { %s, i1 } %s, 0", vv, ty, pair);
          em(f, "  %s = xor i1 %s, true", nv, ovf);
          ok = nv; val = vv;
        } else {
          val = new_val(f);
          em(f, "  %s = sub %s 0, %s", val, ty, av);
        }
        char *r1 = new_val(f), *r2 = new_val(f);
        em(f, "  %s = insertvalue %s undef, i1 %s, 0", r1, res_ty, ok);
        em(f, "  %s = insertvalue %s %s, %s %s, 1", r2, res_ty, r1, ty, val);
        const anl_sexpr *rty = b_wrap_type(b, "result", t);
        if (!rty) return false;
        *ot = res_ty; *ov = r2; *opay = t; *oct = rty; return true;
      }
      if (atom_eq(mode, "proven")) {
        unsigned bits = 0; bool sgn = false; int_bits(t, &bits, &sgn);
        if (sgn && bits > 0 && bits <= 64) {
          char *minc = fmt_signed_limit(b, bits, false);
          if (minc == NULL) return false;
          char *is_min = new_val(f);
          em(f, "  %s = icmp eq %s %s, %s", is_min, ty, av, minc);
          size_t id = f->cc_label++;
          em(f, "  br i1 %s, label %%bb_prov_neg_trap_%zu, label %%bb_prov_neg_ok_%zu",
             is_min, id, id);
          em(f, "bb_prov_neg_trap_%zu:", id);
          if (!emit_proven_trap(f, ANL_TRAP_NEG_MESSAGE)) return false;
          em(f, "bb_prov_neg_ok_%zu:", id);
        }
      }
      char *v = new_val(f);
      em(f, "  %s = sub %s 0, %s", v, ty, av);
      *ot = ty; *ov = v; *oct = t; return true;
    }
    return bfail(b, op, "unsupported unary op");
  }
  if (atom_eq(head, "float")) {
    if (len != 5) return bfail(b, op, "invalid float op");
    const anl_sexpr *t = it[2]; char *ty = lltype(b, t); if (!ty) return false;
    const char *llop = atom_eq(it[1], "add") ? "fadd" : atom_eq(it[1], "sub") ? "fsub" :
                       atom_eq(it[1], "mul") ? "fmul" : "fdiv";
    char *aty = NULL, *av = NULL, *bty = NULL, *bv = NULL;
    if (!resolve_operand(f, it[3], &aty, &av, NULL) || !resolve_operand(f, it[4], &bty, &bv, NULL))
      return false;
    char *v = new_val(f);
    em(f, "  %s = %s %s %s, %s", v, llop, ty, av, bv);
    *ot = ty; *ov = v; *oct = t; return true;
  }
  if (atom_eq(head, "cmp")) {
    if (len != 5) return bfail(b, op, "invalid cmp");
    const anl_sexpr *opn = it[1], *t = it[2];
    char *ty = lltype(b, t); if (!ty) return false;
    char *aty = NULL, *av = NULL, *bty = NULL, *bv = NULL;
    if (!resolve_operand(f, it[3], &aty, &av, NULL) || !resolve_operand(f, it[4], &bty, &bv, NULL))
      return false;
    bool is_float = atom_eq(t, "f32") || atom_eq(t, "f64");
    char *v = new_val(f);
    if (is_float) {
      const char *pred = atom_eq(opn, "eq") ? "oeq" : atom_eq(opn, "ne") ? "one" :
                         atom_eq(opn, "lt") ? "olt" : atom_eq(opn, "le") ? "ole" :
                         atom_eq(opn, "gt") ? "ogt" : "oge";
      em(f, "  %s = fcmp %s %s %s, %s", v, pred, ty, av, bv);
    } else {
      unsigned bits = 0; bool sgn = false; int_bits(t, &bits, &sgn);
      const char *pred;
      if (atom_eq(opn, "eq")) pred = "eq";
      else if (atom_eq(opn, "ne")) pred = "ne";
      else if (atom_eq(opn, "lt")) pred = sgn ? "slt" : "ult";
      else if (atom_eq(opn, "le")) pred = sgn ? "sle" : "ule";
      else if (atom_eq(opn, "gt")) pred = sgn ? "sgt" : "ugt";
      else pred = sgn ? "sge" : "uge";
      em(f, "  %s = icmp %s %s %s, %s", v, pred, ty, av, bv);
    }
    *ot = "i1"; *ov = v; return true;
  }
  if (atom_eq(head, "select")) {
    if (len != 5) return bfail(b, op, "invalid select");
    const anl_sexpr *t = it[1]; char *ty = lltype(b, t); if (!ty) return false;
    char *cty = NULL, *cv = NULL, *aty = NULL, *av = NULL, *bty = NULL, *bv = NULL;
    if (!resolve_operand(f, it[2], &cty, &cv, NULL) || !resolve_operand(f, it[3], &aty, &av, NULL) ||
        !resolve_operand(f, it[4], &bty, &bv, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = select i1 %s, %s %s, %s %s", v, cv, ty, av, ty, bv);
    *ot = ty; *ov = v; *oct = t; return true;
  }
  if (atom_eq(head, "cast")) {
    if (len != 5) return bfail(b, op, "invalid cast");
    const anl_sexpr *mode = it[1], *from = it[2], *to = it[3];
    char *fty = lltype(b, from), *tty = lltype(b, to);
    if (!fty || !tty) return false;
    char *aty = NULL, *av = NULL;
    if (!resolve_operand(f, it[4], &aty, &av, NULL)) return false;
    char *val = NULL;
    unsigned fb = 0, tb = 0; bool fs = false, ts = false;
    bool f_int = int_bits(from, &fb, &fs), t_int = int_bits(to, &tb, &ts);
    bool f_flt = atom_eq(from, "f32") || atom_eq(from, "f64");
    bool t_flt = atom_eq(to, "f32") || atom_eq(to, "f64");
    const bool checked = atom_eq(mode, "checked");
    char *ok = afmt(b, "true");
    if (!ok) return false;
    if (checked && f_int && t_int && fb > 0 && fb <= 64 && tb > 0 && tb <= 64) {
      char *wide = new_val(f);
      em(f, "  %s = %s %s %s to i128", wide, fs ? "sext" : "zext", fty, av);
      char *lo = ts ? fmt_signed_limit(b, tb, false) : afmt(b, "0");
      char *hi = ts ? fmt_signed_limit(b, tb, true) : fmt_unsigned_max(b, tb);
      if (lo == NULL || hi == NULL) return false;
      char *ge = new_val(f), *le = new_val(f), *okv = new_val(f);
      em(f, "  %s = icmp sge i128 %s, %s", ge, wide, lo);
      em(f, "  %s = icmp sle i128 %s, %s", le, wide, hi);
      em(f, "  %s = and i1 %s, %s", okv, ge, le);
      ok = okv;
    }
    if (checked && f_flt && t_int && tb > 0 && tb <= 64) {
      char *d = av;
      if (atom_eq(from, "f32")) {
        d = new_val(f);
        em(f, "  %s = fpext float %s to double", d, av);
      }
      char *lo = fmt_f64_bound(b, tb, false, ts);
      char *hi = fmt_f64_bound(b, tb, true, ts);
      if (lo == NULL || hi == NULL) return false;
      char *ge = new_val(f), *lt = new_val(f), *okv = new_val(f);
      em(f, "  %s = fcmp oge double %s, %s", ge, d, lo);
      em(f, "  %s = fcmp olt double %s, %s", lt, d, hi);
      em(f, "  %s = and i1 %s, %s", okv, ge, lt);
      char *safe = new_val(f);
      em(f, "  %s = select i1 %s, double %s, double 0.0", safe, okv, d);
      val = new_val(f);
      em(f, "  %s = %s double %s to %s", val, ts ? "fptosi" : "fptoui", safe, tty);
      ok = okv;
    }
    if (val == NULL && atom_eq(mode, "bits") &&
        ((f_flt && t_int) || (f_int && t_flt))) {
      val = new_val(f);
      em(f, "  %s = bitcast %s %s to %s", val, fty, av, tty);
    }
    if (val == NULL) {
      val = av;
      if (f_int && t_int) {
        if (tb < fb) { char *v = new_val(f); em(f, "  %s = trunc %s %s to %s", v, fty, av, tty); val = v; }
        else if (tb > fb) { char *v = new_val(f); em(f, "  %s = %s %s %s to %s", v, fs ? "sext" : "zext", fty, av, tty); val = v; }
      } else if (f_int && t_flt) {
        char *v = new_val(f); em(f, "  %s = %s %s %s to %s", v, fs ? "sitofp" : "uitofp", fty, av, tty); val = v;
      } else if (f_flt && t_int) {
        char *v = new_val(f); em(f, "  %s = %s %s %s to %s", v, ts ? "fptosi" : "fptoui", fty, av, tty); val = v;
      } else if (f_flt && t_flt) {
        if (tb != fb) {
          char *v = new_val(f); em(f, "  %s = %s %s %s to %s", v, tb > fb ? "fpext" : "fptrunc", fty, av, tty); val = v;
        }
      } else return bfail(b, op, "unsupported cast types");
    }
    if (checked) {
      char *res_ty = afmt(b, "{ i1, %s }", tty);
      char *r1 = new_val(f), *r2 = new_val(f);
      em(f, "  %s = insertvalue %s undef, i1 %s, 0", r1, res_ty, ok);
      em(f, "  %s = insertvalue %s %s, %s %s, 1", r2, res_ty, r1, tty, val);
      const anl_sexpr *rty = b_wrap_type(b, "result", to);
      if (!rty) return false;
      *ot = res_ty; *ov = r2; *opay = to; *oct = rty; return true;
    }
    *ot = tty; *ov = val; *oct = to; return true;
  }
  if (atom_eq(head, "make.struct")) {
    if (len < 2 || !is_atom(it[1])) return bfail(b, op, "invalid make.struct");
    const anl_sexpr *decl = find_struct_decl(b, it[1]);
    if (!decl) return bfail(b, it[1], "unknown struct type");
    char *ty = lltype(b, it[1]); if (!ty) return false;
    char *prev = "undef";
    for (size_t i = 2; i < len; ++i) {
      const anl_sexpr *fld = it[i];
      if (!form_is(fld, "field") || fld->as.list.len != 3)
        return bfail(b, fld, "invalid struct field init");
      size_t idx = 0; const anl_sexpr *fty = NULL;
      if (!struct_field(b, decl, fld->as.list.items[1], &idx, &fty)) return false;
      char *fll = lltype(b, fty); if (!fll) return false;
      char *vty = NULL, *val = NULL;
      if (!resolve_operand(f, fld->as.list.items[2], &vty, &val, NULL)) return false;
      char *nv = new_val(f);
      em(f, "  %s = insertvalue %s %s, %s %s, %zu", nv, ty, prev, fll, val, idx);
      prev = nv;
    }
    *ot = ty; *ov = prev; *oct = it[1]; return true;
  }
  if (atom_eq(head, "make.array")) {
    if (len < 2) return bfail(b, op, "invalid make.array");
    const anl_sexpr *aty = it[1];
    char *ty = lltype(b, aty); if (!ty) return false;
    if (!is_list(aty) || aty->as.list.len != 3) return bfail(b, aty, "invalid array type");
    char *ety = lltype(b, aty->as.list.items[1]); if (!ety) return false;
    char *prev = "undef";
    for (size_t i = 2; i < len; ++i) {
      char *vty = NULL, *val = NULL;
      if (!resolve_operand(f, it[i], &vty, &val, NULL)) return false;
      char *nv = new_val(f);
      em(f, "  %s = insertvalue %s %s, %s %s, %zu", nv, ty, prev, ety, val, i - 2u);
      prev = nv;
    }
    *ot = ty; *ov = prev; *oct = aty; return true;
  }
  if (atom_eq(head, "call")) {
    if (len < 2 || !is_atom(it[1])) return bfail(b, op, "invalid call");
    const anl_sexpr *decl = find_fn_decl(b, it[1], NULL);
    if (!decl) return bfail(b, it[1], "unknown function in call");
    const anl_sexpr *retp = fn_part(decl, "ret");
    const anl_sexpr *pp = fn_part(decl, "params");
    if (!retp || retp->as.list.len != 2 || !pp) return bfail(b, op, "invalid callee");
    char *rty = lltype(b, retp->as.list.items[1]); if (!rty) return false;
    anl_buf args; anl_buf_init(&args);
    for (size_t i = 2; i < len; ++i) {
      const anl_sexpr *p = pp->as.list.items[i - 1u];
      if (!is_list(p) || p->as.list.len != 2) return bfail(b, op, "bad call arg");
      char *pty = lltype(b, p->as.list.items[1]); if (!pty) return false;
      char *aty = NULL, *av = NULL;
      if (!resolve_operand(f, it[i], &aty, &av, NULL)) return false;
      if (!b_append(b, &args, "%s%s %s", i == 2 ? "" : ", ", pty, av)) {
        anl_buf_free(&args); return false;
      }
    }
    size_t syml = 0;
    const char *sym = fn_ll_symbol(b, it[1], &syml);
    if (!sym) {
      anl_buf_free(&args);
      return false;
    }
    char *v = new_val(f);
    em(f, "  %s = call %s @%.*s(%.*s)", v, rty,
       (int)syml, sym,
       (int)args.len, args.data ? (char *)args.data : "");
    anl_buf_free(&args);
    *ot = rty; *ov = v; *oct = retp->as.list.items[1]; return true;
  }
  if (atom_eq(head, "result.make-ok")) {
    if (len != 2) return bfail(b, op, "invalid result.make-ok");
    char *ty = NULL, *val = NULL;
    const anl_sexpr *cty = NULL;
    if (!resolve_operand(f, it[1], &ty, &val, &cty)) return false;
    char *res_ty = afmt(b, "{ i1, %s }", ty);
    if (!res_ty) return false;
    const anl_sexpr *rty = b_wrap_type(b, "result", cty);
    if (!rty) return false;
    char *r1 = new_val(f), *r2 = new_val(f);
    if (!r1 || !r2) return false;
    em(f, "  %s = insertvalue %s undef, i1 true, 0", r1, res_ty);
    em(f, "  %s = insertvalue %s %s, %s %s, 1", r2, res_ty, r1, ty, val);
    *ot = res_ty; *ov = r2; *oct = rty; *opay = cty;
    return true;
  }
  if (atom_eq(head, "result.make-err")) {
    if (len != 2) return bfail(b, op, "invalid result.make-err");
    const anl_sexpr *rty = it[1];
    if (!is_list(rty) || rty->as.list.len != 2 ||
        !atom_eq(rty->as.list.items[0], "result"))
      return bfail(b, it[1], "result.make-err requires a (result T) type");
    char *res_ty = lltype(b, rty);
    if (!res_ty) return false;
    char *r = new_val(f);
    if (!r) return false;
    em(f, "  %s = insertvalue %s undef, i1 false, 0", r, res_ty);
    *ot = res_ty; *ov = r; *oct = rty; *opay = rty->as.list.items[1];
    return true;
  }
  if (atom_eq(head, "result.is-ok")) {
    if (len != 2) return bfail(b, op, "invalid result.is-ok");
    char *ty = NULL, *val = NULL;
    if (!resolve_operand(f, it[1], &ty, &val, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = extractvalue %s %s, 0", v, ty, val);
    *ot = "i1"; *ov = v; return true;
  }
  if (atom_eq(head, "result.take-ok")) {
    if (len != 2) return bfail(b, op, "invalid result.take-ok");
    char *ty = NULL, *val = NULL;
    if (!resolve_operand(f, it[1], &ty, &val, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = extractvalue %s %s, 1", v, ty, val);
    size_t ri = 0;
    if (temp_index(it[1], &ri)) {
      *oct = f->temp_payload[ri];
      *oderef = f->temp_payload_deref[ri];
      if (*oct == NULL && *oderef == NULL) {
        const anl_sexpr *rcty = f->temp_ctype[ri];
        if (is_list(rcty) && rcty->as.list.len == 2 &&
            atom_eq(rcty->as.list.items[0], "result")) {
          const anl_sexpr *inner = rcty->as.list.items[1];
          if (is_list(inner) && inner->as.list.len == 3 &&
              is_atom(inner->as.list.items[0]) &&
              (atom_eq(inner->as.list.items[0], "ref") ||
               atom_eq(inner->as.list.items[0], "ref-mut"))) {
            *oderef = inner->as.list.items[2];
          } else {
            *oct = inner;
          }
        }
      }
    }
    if (*oct != NULL) {
      char *pt = lltype(b, *oct); if (!pt) return false;
      *ot = pt;
    } else if (*oderef != NULL) {
      *ot = "ptr";
    } else {
      *ot = "i8";
    }
    *ov = v; return true;
  }
  if (atom_eq(head, "result.take-err")) return true;
  if (atom_eq(head, "slice.len")) {
    if (len != 2) return bfail(b, op, "invalid slice.len");
    char *ty = NULL, *val = NULL;
    if (!resolve_operand(f, it[1], &ty, &val, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = extractvalue %s %s, 1", v, ty, val);
    *ot = "i64"; *ov = v; return true;
  }
  if (atom_eq(head, "slice.from.shared") || atom_eq(head, "slice.from.mut")) {
    if (len != 6) return bfail(b, op, "invalid slice.from");
    const anl_sexpr *cty = NULL; char *base = NULL;
    if (!place_ptr(f, it[3], &cty, &base)) return false;
    if (!is_list(cty) || cty->as.list.len != 3 || !atom_eq(cty->as.list.items[0], "array"))
      return bfail(b, op, "slice.from requires an array place");
    char *aty = lltype(b, cty); if (!aty) return false;
    const anl_sexpr *array_len_atom = cty->as.list.items[2];
    char *array_len = afmt(b, "%.*s", (int)array_len_atom->as.atom.len,
                           array_len_atom->as.atom.data);
    if (!array_len) return false;
    char *start_val = NULL, *len_val = NULL;
    char *start_nonneg = NULL, *len_nonneg = NULL;
    if (!slice_bound_operand(f, it[4], &start_val, &start_nonneg) ||
        !slice_bound_operand(f, it[5], &len_val, &len_nonneg)) {
      return false;
    }
    /* Bounds are checked before the inbounds GEP so an out-of-range or
     * negative runtime bound traps deterministically instead of forming a
     * poison pointer. Compare with subtraction to avoid start + len overflow. */
    char *ok_start = new_val(f), *remain = new_val(f), *ok_len = new_val(f);
    char *ok = new_val(f);
    if (!ok_start || !remain || !ok_len || !ok) return false;
    em(f, "  %s = icmp ule i64 %s, %s", ok_start, start_val, array_len);
    em(f, "  %s = sub i64 %s, %s", remain, array_len, start_val);
    em(f, "  %s = icmp ule i64 %s, %s", ok_len, len_val, remain);
    em(f, "  %s = and i1 %s, %s", ok, ok_start, ok_len);
    if (start_nonneg != NULL) {
      char *next = new_val(f);
      if (!next) return false;
      em(f, "  %s = and i1 %s, %s", next, ok, start_nonneg);
      ok = next;
    }
    if (len_nonneg != NULL) {
      char *next = new_val(f);
      if (!next) return false;
      em(f, "  %s = and i1 %s, %s", next, ok, len_nonneg);
      ok = next;
    }
    size_t id = f->cc_label++;
    em(f, "  br i1 %s, label %%bb_slice_ok_%zu, label %%bb_slice_trap_%zu",
       ok, id, id);
    em(f, "bb_slice_trap_%zu:", id);
    if (!emit_proven_trap(f, ANL_TRAP_SLICE_BOUNDS_MESSAGE)) return false;
    em(f, "bb_slice_ok_%zu:", id);
    char *ep = new_val(f);
    if (!ep) return false;
    em(f, "  %s = getelementptr inbounds %s, ptr %s, i64 0, i64 %s", ep,
       aty, base, start_val);
    char *s1 = new_val(f), *s2 = new_val(f);
    if (!s1 || !s2) return false;
    em(f, "  %s = insertvalue { ptr, i64 } undef, ptr %s, 0", s1, ep);
    em(f, "  %s = insertvalue { ptr, i64 } %s, i64 %s, 1", s2, s1, len_val);
    *ot = "{ ptr, i64 }"; *ov = s2; return true;
  }
  if (atom_eq(head, "index.proven.shared") || atom_eq(head, "index.proven.mut") ||
      atom_eq(head, "index.checked.shared") || atom_eq(head, "index.checked.mut")) {
    bool checked = atom_eq(head, "index.checked.shared") || atom_eq(head, "index.checked.mut");
    bool proven = atom_eq(head, "index.proven.shared") || atom_eq(head, "index.proven.mut");
    if (len != 5) return bfail(b, op, "invalid index instruction");
    /* Resolve place to a base pointer and element/len info. */
    const anl_sexpr *cty = NULL; char *base_ptr = NULL;
    bool is_slice = is_atom(it[3]) && find_local(f, it[3]) &&
                    is_list(find_local(f, it[3])->type) &&
                    find_local(f, it[3])->type->as.list.len == 3 &&
                    (atom_eq(find_local(f, it[3])->type->as.list.items[0], "slice") ||
                     atom_eq(find_local(f, it[3])->type->as.list.items[0], "slice-mut"));
    char *data = NULL;
    char *len_val = NULL;
    const anl_sexpr *elem = NULL;
    if (is_slice) {
      blocal *loc = find_local(f, it[3]);
      elem = loc->type->as.list.items[2];
      char *sv = new_val(f);
      em(f, "  %s = load { ptr, i64 }, ptr %s", sv, loc->slot);
      data = new_val(f); len_val = new_val(f);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 0", data, sv);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 1", len_val, sv);
    } else {
      if (!place_ptr(f, it[3], &cty, &base_ptr)) return false;
      if (is_list(cty) && cty->as.list.len == 3 && atom_eq(cty->as.list.items[0], "array")) {
        elem = cty->as.list.items[1];
        data = base_ptr;
        len_val = afmt(b, "%.*s", (int)cty->as.list.items[2]->as.atom.len,
                       cty->as.list.items[2]->as.atom.data);
      } else return bfail(b, op, "index requires array or slice");
    }
    char *ity = NULL, *iv = NULL;
    if (!resolve_operand(f, it[4], &ity, &iv, NULL)) return false;
    char *idx64 = NULL;
    if (strcmp(ity, "i64") == 0) idx64 = iv;
    else {
      idx64 = new_val(f);
      unsigned bits = 0; bool sgn = false; (void)sgn;
      /* parse iN from ity */
      bits = (unsigned)strtoul(ity + 1, NULL, 10);
      em(f, "  %s = %s %s %s to i64", idx64, bits < 64 ? "zext" : "trunc", ity, iv);
    }
    char *elty = lltype(b, elem); if (!elty) return false;
    if (proven) {
      char *ok = new_val(f);
      em(f, "  %s = icmp ult i64 %s, %s", ok, idx64, len_val);
      size_t id = f->cc_label++;
      em(f, "  br i1 %s, label %%bb_prov_index_ok_%zu, label %%bb_prov_index_trap_%zu",
         ok, id, id);
      em(f, "bb_prov_index_trap_%zu:", id);
      if (!emit_proven_trap(f, ANL_TRAP_BOUNDS_MESSAGE)) return false;
      em(f, "bb_prov_index_ok_%zu:", id);
    }
    char *ep = new_val(f);
    if (checked) {
      /* The result carries the pointer even on out-of-range indices; do not
       * mark this GEP inbounds so forming it stays defined (the pointer is
       * never dereferenced on the err branch). */
      em(f, "  %s = getelementptr %s, ptr %s, i64 %s", ep, elty, data, idx64);
    } else {
      em(f, "  %s = getelementptr inbounds %s, ptr %s, i64 %s", ep, elty, data, idx64);
    }
    if (!checked) {
      *ot = "ptr"; *ov = ep; *oderef = elem; return true;
    }
    char *ok = new_val(f);
    em(f, "  %s = icmp ult i64 %s, %s", ok, idx64, len_val);
    char *r1 = new_val(f), *r2 = new_val(f);
    em(f, "  %s = insertvalue { i1, ptr } undef, i1 %s, 0", r1, ok);
    em(f, "  %s = insertvalue { i1, ptr } %s, ptr %s, 1", r2, r1, ep);
    *ot = "{ i1, ptr }"; *ov = r2; *opayd = elem; return true;
  }
  if (atom_eq(head, "make.enum")) {
    if (len < 3 || !is_atom(it[1]) || !is_atom(it[2]))
      return bfail(b, op, "invalid make.enum");
    const anl_sexpr *ed = find_enum_decl_ll(b, it[1]);
    if (!ed) return bfail(b, it[1], "unknown enum type");
    size_t vidx = 0; const anl_sexpr *vform = NULL;
    if (!find_enum_variant_ll(ed, it[2], &vidx, &vform))
      return bfail(b, it[2], "unknown enum variant");
    char *ety = lltype(b, it[1]); if (!ety) return false;
    size_t po = 0, pb = 0, ea = 0, tot = 0;
    if (!enum_layout(b, ed, &po, &pb, &ea, &tot)) return false;
    char *slot = new_val(f);
    em(f, "  %s = alloca %s", slot, ety);
    em(f, "  store %s zeroinitializer, ptr %s", ety, slot);
    em(f, "  store i32 %zu, ptr %s", vidx, slot);
    for (size_t i = 3; i < len; ++i) {
      const anl_sexpr *fld = it[i];
      if (!form_is(fld, "field") || fld->as.list.len != 3 || !is_atom(fld->as.list.items[1]))
        return bfail(b, fld, "invalid enum field init");
      size_t foff = 0; const anl_sexpr *fty = NULL;
      if (!variant_field_layout(b, vform, fld->as.list.items[1], &foff, &fty)) return false;
      char *fll = lltype(b, fty); if (!fll) return false;
      char *vty = NULL, *val = NULL;
      if (!resolve_operand(f, fld->as.list.items[2], &vty, &val, NULL)) return false;
      char *fp = new_val(f);
      em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", fp, slot, po + foff);
      em(f, "  store %s %s, ptr %s", fll, val, fp);
    }
    char *res = new_val(f);
    em(f, "  %s = load %s, ptr %s", res, ety, slot);
    *ot = ety; *ov = res; *oct = it[1]; return true;
  }
  if (atom_eq(head, "tag")) {
    if (len != 3 || !is_atom(it[1])) return bfail(b, op, "invalid tag");
    char *ety = lltype(b, it[1]); if (!ety) return false;
    char *vty = NULL, *val = NULL;
    if (!resolve_operand(f, it[2], &vty, &val, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = extractvalue %s %s, 0", v, ety, val);
    *ot = "i32"; *ov = v; return true;
  }
  if (atom_eq(head, "string")) {
    if (len != 2 || it[1]->kind != ANL_SEXPR_STRING)
      return bfail(b, op, "string instruction requires a literal");
    char *cn = add_cstring(b, it[1]->as.string.data, it[1]->as.string.len);
    if (!cn) return false;
    char *p1 = new_val(f), *p2 = new_val(f);
    em(f, "  %s = insertvalue { ptr, i64 } undef, ptr %s, 0", p1, cn);
    em(f, "  %s = insertvalue { ptr, i64 } %s, i64 %zu, 1", p2, p1,
       it[1]->as.string.len);
    *ot = "{ ptr, i64 }"; *ov = p2; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.len")) {
    if (len != 2) return bfail(b, op, "str.len takes one string");
    char *ty = NULL, *val = NULL;
    if (!resolve_operand(f, it[1], &ty, &val, NULL)) return false;
    char *v = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", v, val);
    *ot = "i64"; *ov = v; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "str.eq")) {
    if (len != 3) return bfail(b, op, "str.eq takes two strings");
    char *ta = NULL, *va = NULL, *tb = NULL, *vb = NULL;
    if (!resolve_operand(f, it[1], &ta, &va, NULL) ||
        !resolve_operand(f, it[2], &tb, &vb, NULL)) return false;
    if (!ensure_plain_decl(b, "R:memcmp", "declare i32 @memcmp(ptr, ptr, i64) readonly nounwind"))
      return false;
    char *pa = new_val(f), *la = new_val(f), *pb = new_val(f), *lb = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pa, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", la, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pb, vb);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", lb, vb);
    char *eqlen = new_val(f), *v = new_val(f), *eqv = new_val(f);
    em(f, "  %s = icmp eq i64 %s, %s", eqlen, la, lb);
    size_t sid = f->cc_label++;
    em(f, "  br i1 %s, label %%bb_seq_%zu, label %%bb_sne_%zu", eqlen, sid, sid);
    em(f, "bb_seq_%zu:", sid);
    em(f, "  %s = call i1 @anl_str_eq_fast(ptr %s, ptr %s, i64 %s)", eqv, pa, pb, la);
    em(f, "  br label %%bb_sjoin_%zu", sid);
    em(f, "bb_sne_%zu:", sid);
    em(f, "  br label %%bb_sjoin_%zu", sid);
    em(f, "bb_sjoin_%zu:", sid);
    em(f, "  %s = phi i1 [ %s, %%bb_seq_%zu ], [ false, %%bb_sne_%zu ]", v, eqv, sid, sid);
    b->need_str_eqfast = true;
    *ot = "i1"; *ov = v; *oct = btype_atom("bool"); return true;
  }
  if (atom_eq(head, "str.concat")) {
    if (len != 3) return bfail(b, op, "str.concat takes two strings");
    char *ta = NULL, *va = NULL, *tb = NULL, *vb = NULL;
    if (!resolve_operand(f, it[1], &ta, &va, NULL) ||
        !resolve_operand(f, it[2], &tb, &vb, NULL)) return false;
    if (!ensure_plain_decl(b, "R:malloc", "declare ptr @malloc(i64)") ||
        !ensure_plain_decl(b, "R:memcpy", "declare ptr @memcpy(ptr, ptr, i64)"))
      return false;
    char *pa = new_val(f), *la = new_val(f), *pb = new_val(f), *lb = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pa, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", la, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pb, vb);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", lb, vb);
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_concat(ptr %s, i64 %s, ptr %s, i64 %s)",
       r, pa, la, pb, lb);
    b->need_str_concat = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.slice")) {
    if (len != 4) return bfail(b, op, "str.slice takes string, start, len");
    char *ts = NULL, *vs = NULL, *tst = NULL, *vst = NULL, *tln = NULL, *vln = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &tst, &vst, NULL) ||
        !resolve_operand(f, it[3], &tln, &vln, NULL)) return false;
    char *sp = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    char *s1 = new_val(f), *s2 = new_val(f);
    em(f, "  %s = icmp ugt i64 %s, %s", s1, vst, sl);
    em(f, "  %s = select i1 %s, i64 %s, i64 %s", s2, s1, sl, vst);
    char *er = new_val(f), *e1 = new_val(f), *e2 = new_val(f), *nl = new_val(f);
    em(f, "  %s = add i64 %s, %s", er, s2, vln);
    em(f, "  %s = icmp ugt i64 %s, %s", e1, er, sl);
    em(f, "  %s = select i1 %s, i64 %s, i64 %s", e2, e1, sl, er);
    em(f, "  %s = sub i64 %s, %s", nl, e2, s2);
    char *np = new_val(f);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", np, sp, s2);
    char *r1 = new_val(f), *r2 = new_val(f);
    em(f, "  %s = insertvalue { ptr, i64 } undef, ptr %s, 0", r1, np);
    em(f, "  %s = insertvalue { ptr, i64 } %s, i64 %s, 1", r2, r1, nl);
    *ot = "{ ptr, i64 }"; *ov = r2; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.pin")) {
    if (len != 2) return bfail(b, op, "str.pin takes one string");
    char *ts = NULL, *vs = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL)) return false;
    char *pd = new_val(f), *pl = new_val(f), *r = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, vs);
    em(f, "  %s = call i64 @anl_str_pin(ptr %s, i64 %s)", r, pd, pl);
    b->need_str_extra = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("i64"); return true;
  }
  if (atom_eq(head, "str.unpin")) {
    if (len != 2) return bfail(b, op, "str.unpin takes handle");
    char *th = NULL, *vh = NULL;
    if (!resolve_operand(f, it[1], &th, &vh, NULL)) return false;
    em(f, "  call void @anl_str_unpin(i64 %s)", vh);
    b->need_str_extra = true; return true;
  }
  if (atom_eq(head, "str.pinned")) {
    if (len != 2) return bfail(b, op, "str.pinned takes handle");
    char *th = NULL, *vh = NULL;
    if (!resolve_operand(f, it[1], &th, &vh, NULL)) return false;
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_pinned(i64 %s)", r, vh);
    b->need_str_extra = true; *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.find")) {
    if (len != 4) return bfail(b, op, "str.find takes string, needle, start");
    char *ts = NULL, *vs = NULL, *tn = NULL, *vn = NULL, *ti = NULL, *vi = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &tn, &vn, NULL) ||
        !resolve_operand(f, it[3], &ti, &vi, NULL)) return false;
    if (!ensure_plain_decl(b, "R:memmem",
                           "declare ptr @memmem(ptr, i64, ptr, i64) readonly nounwind"))
      return false;
    char *sp = new_val(f), *sl = new_val(f), *np = new_val(f), *nl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", np, vn);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", nl, vn);
    char *ok = new_val(f), *cl = new_val(f), *rem = new_val(f), *base = new_val(f);
    em(f, "  %s = icmp ule i64 %s, %s", ok, vi, sl);
    em(f, "  %s = select i1 %s, i64 %s, i64 %s", cl, ok, vi, sl);
    em(f, "  %s = sub i64 %s, %s", rem, sl, cl);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", base, sp, cl);
    char *found = new_val(f), *fok = new_val(f), *isnull = new_val(f);
    em(f, "  %s = call ptr @memmem(ptr %s, i64 %s, ptr %s, i64 %s)", found, base, rem, np, nl);
    em(f, "  %s = select i1 %s, ptr %s, ptr null", fok, ok, found);
    em(f, "  %s = icmp eq ptr %s, null", isnull, fok);
    char *pi1 = new_val(f), *pi0 = new_val(f), *dif = new_val(f), *idx = new_val(f), *res = new_val(f);
    em(f, "  %s = ptrtoint ptr %s to i64", pi1, fok);
    em(f, "  %s = ptrtoint ptr %s to i64", pi0, base);
    em(f, "  %s = sub i64 %s, %s", dif, pi1, pi0);
    em(f, "  %s = add i64 %s, %s", idx, dif, cl);
    em(f, "  %s = select i1 %s, i64 -1, i64 %s", res, isnull, idx);
    *ot = "i64"; *ov = res; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "slice.sum_u32") || atom_eq(head, "slice.count_u32") ||
      atom_eq(head, "slice.max_u32") || atom_eq(head, "slice.min_u32") ||
      atom_eq(head, "slice.fill_u32") || atom_eq(head, "slice.copy_u32") ||
      atom_eq(head, "slice.set_u32")) {
    const bool is_sum = atom_eq(head, "slice.sum_u32");
    const bool is_count = atom_eq(head, "slice.count_u32");
    const bool is_max = atom_eq(head, "slice.max_u32");
    const bool is_min = atom_eq(head, "slice.min_u32");
    const bool is_fill = atom_eq(head, "slice.fill_u32");
    const bool is_set = atom_eq(head, "slice.set_u32");
    size_t arity = is_sum ? 2u : ((is_fill || is_set || atom_eq(head, "slice.copy_u32")) ? 4u : 3u);
    if (len != arity) return bfail(b, op, "invalid slice op arity");
    char *t1 = NULL, *v1 = NULL; const anl_sexpr *c1 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, &c1)) return false;
    char *data = new_val(f), *cnt = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", data, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cnt, v1);
    b->need_slice_ops = true;
    if (is_sum) {
      char *r = new_val(f);
      em(f, "  %s = call i64 @anl_slice_sum_u32(ptr %s, i64 %s)", r, data, cnt);
      *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
    }
    if (is_count) {
      char *t2 = NULL, *v2 = NULL; const anl_sexpr *c2 = NULL;
      if (!resolve_operand(f, it[2], &t2, &v2, &c2)) return false;
      char *r = new_val(f);
      em(f, "  %s = call i64 @anl_slice_count_u32(ptr %s, i64 %s, i32 %s)", r, data, cnt, v2);
      *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
    }
    if (is_max || is_min) {
      char *t2 = NULL, *v2 = NULL; const anl_sexpr *c2 = NULL;
      if (!resolve_operand(f, it[2], &t2, &v2, &c2)) return false;
      char *r = new_val(f);
      em(f, "  %s = call i32 @anl_slice_%s_u32(ptr %s, i64 %s, i32 %s)", r,
         is_min ? "min" : "max", data, cnt, v2);
      *ot = "i32"; *ov = r; *oct = btype_atom("u32"); return true;
    }
    if (is_fill) {
      char *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL;
      if (!resolve_operand(f, it[2], &t2, &v2, NULL) ||
          !resolve_operand(f, it[3], &t3, &v3, NULL)) return false;
      em(f, "  call void @anl_slice_fill_u32(ptr %s, i64 %s, i64 %s, i32 %s)",
         data, cnt, v2, v3);
      return true;
    }
    if (is_set) {
      char *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL;
      if (!resolve_operand(f, it[2], &t2, &v2, NULL) ||
          !resolve_operand(f, it[3], &t3, &v3, NULL)) return false;
      char *r = new_val(f);
      em(f, "  %s = call i1 @anl_slice_set_u32(ptr %s, i64 %s, i64 %s, i32 %s)",
         r, data, cnt, v2, v3);
      *ot = "i1"; *ov = r; *oct = btype_atom("bool"); return true;
    }
    /* copy_u32: dst, src, n */
    char *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL;
    if (!resolve_operand(f, it[2], &t2, &v2, NULL) ||
        !resolve_operand(f, it[3], &t3, &v3, NULL)) return false;
    char *sd = new_val(f), *sn = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sn, v2);
    em(f, "  call void @anl_slice_copy_u32(ptr %s, i64 %s, ptr %s, i64 %s, i64 %s)",
       data, cnt, sd, sn, v3);
    return true;
  }
  if (atom_eq(head, "slice.swap_u32") || atom_eq(head, "slice.reverse_u32") ||
      atom_eq(head, "slice.sort_u32")) {
    const bool is_swap = atom_eq(head, "slice.swap_u32");
    const bool is_reverse = atom_eq(head, "slice.reverse_u32");
    const size_t arity = is_swap ? 4u : 2u;
    if (len != arity) return bfail(b, op, "invalid slice mutation arity");
    char *t1 = NULL, *v1 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL)) return false;
    char *data = new_val(f), *cnt = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", data, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cnt, v1);
    b->need_slice_ops = true;
    if (is_swap) {
      char *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL;
      if (!resolve_operand(f, it[2], &t2, &v2, NULL) ||
          !resolve_operand(f, it[3], &t3, &v3, NULL)) return false;
      char *r = new_val(f);
      em(f, "  %s = call i1 @anl_slice_swap_u32(ptr %s, i64 %s, i64 %s, i64 %s)",
         r, data, cnt, v2, v3);
      *ot = "i1"; *ov = r; *oct = btype_atom("bool"); return true;
    }
    em(f, "  call void @anl_slice_%s_u32(ptr %s, i64 %s)",
       is_reverse ? "reverse" : "sort", data, cnt);
    return true;
  }
  if (atom_eq(head, "slice.index_of_u32") || atom_eq(head, "slice.last_index_of_u32") ||
      atom_eq(head, "slice.binary_search_u32")) {
    if (len != 3) return bfail(b, op, "slice search takes slice and key");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL)) return false;
    char *data = new_val(f), *cnt = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", data, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cnt, v1);
    const char *helper = atom_eq(head, "slice.index_of_u32") ? "anl_slice_index_of_u32" :
                         atom_eq(head, "slice.last_index_of_u32") ? "anl_slice_last_index_of_u32" :
                         "anl_slice_binary_search_u32";
    char *r = new_val(f);
    em(f, "  %s = call i64 @%s(ptr %s, i64 %s, i32 %s)", r, helper, data, cnt, v2);
    b->need_slice_ops = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "str.from_f64")) {
    if (len != 3) return bfail(b, op, "str.from_f64 takes f64 and u32 precision");
    char *tf=NULL,*vf=NULL,*tp=NULL,*vp=NULL;
    if (!resolve_operand(f,it[1],&tf,&vf,NULL) || !resolve_operand(f,it[2],&tp,&vp,NULL)) return false;
    if (!ensure_plain_decl(b, "R:snprintf", "declare i32 @snprintf(ptr, i64, ptr, ...)")) return false;
    char *fmt = add_cstring(b, "%.*f", 4);
    if (!fmt) return false;
    char *dv = vf;
    if (strcmp(tf, "float") == 0) {
      dv = new_val(f);
      em(f, "  %s = fpext float %s to double", dv, vf);
    }
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_from_f64(double %s, i32 %s, ptr %s)", r, dv, vp, fmt);
    b->need_str_extra = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.from_u64_hex")) {
    if (len != 2) return bfail(b, op, "str.from_u64_hex takes one u64");
    char *t = NULL, *v = NULL;
    if (!resolve_operand(f, it[1], &t, &v, NULL)) return false;
    if (!ensure_plain_decl(b, "R:malloc", "declare ptr @malloc(i64)")) return false;
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_from_u64_hex(i64 %s)", r, v);
    b->need_str_extra = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.from_i64")) {
    if (len != 2) return bfail(b, op, "str.from_i64 takes one i64");
    char *t = NULL, *v = NULL;
    if (!resolve_operand(f, it[1], &t, &v, NULL)) return false;
    if (!ensure_plain_decl(b, "R:malloc", "declare ptr @malloc(i64)")) return false;
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_from_i64(i64 %s)", r, v);
    b->need_str_extra = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.from_u64")) {
    if (len != 2) return bfail(b, op, "str.from_u64 takes one u64");
    char *t = NULL, *v = NULL;
    if (!resolve_operand(f, it[1], &t, &v, NULL)) return false;
    if (!ensure_plain_decl(b, "R:malloc", "declare ptr @malloc(i64)")) return false;
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_from_u64(i64 %s)", r, v);
    b->need_str_extra = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "slice.rotate_left_u32") || atom_eq(head, "slice.rotate_right_u32")) {
    if (len != 3) return bfail(b, op, "slice rotate takes slice and count");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL)) return false;
    char *data = new_val(f), *cnt = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", data, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cnt, v1);
    em(f, "  call void @anl_slice_%s_u32(ptr %s, i64 %s, i64 %s)",
       atom_eq(head, "slice.rotate_left_u32") ? "rotate_left" : "rotate_right",
       data, cnt, v2);
    b->need_slice_ops = true;
    return true;
  }
  if (atom_eq(head, "str.trim_start") || atom_eq(head, "str.trim_end") ||
      atom_eq(head, "str.to_upper") || atom_eq(head, "str.to_lower")) {
    if (len != 2) return bfail(b, op, "string transform takes one string");
    char *ta = NULL, *va = NULL;
    if (!resolve_operand(f, it[1], &ta, &va, NULL)) return false;
    char *pd = new_val(f), *pl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pd, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, va);
    char *r = new_val(f);
    if (atom_eq(head, "str.trim_start")) {
      em(f, "  %s = call { ptr, i64 } @anl_str_trim_start(ptr %s, i64 %s)", r, pd, pl);
    } else if (atom_eq(head, "str.trim_end")) {
      em(f, "  %s = call { ptr, i64 } @anl_str_trim_end(ptr %s, i64 %s)", r, pd, pl);
    } else {
      int upper = atom_eq(head, "str.to_upper") ? 1 : 0;
      em(f, "  %s = call { ptr, i64 } @anl_str_case(ptr %s, i64 %s, i32 %d)",
         r, pd, pl, upper);
    }
    b->need_str_extra = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.compare")) {
    if (len != 3) return bfail(b, op, "str.compare takes two strings");
    char *ta = NULL, *va = NULL, *tb = NULL, *vb = NULL;
    if (!resolve_operand(f, it[1], &ta, &va, NULL) ||
        !resolve_operand(f, it[2], &tb, &vb, NULL)) return false;
    char *ad = new_val(f), *al = new_val(f), *bd = new_val(f), *bl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ad, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", bd, vb);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", bl, vb);
    char *r = new_val(f);
    em(f, "  %s = call i32 @anl_str_compare(ptr %s, i64 %s, ptr %s, i64 %s)",
       r, ad, al, bd, bl);
    b->need_str_extra = true;
    *ot = "i32"; *ov = r; *oct = btype_atom("i32"); return true;
  }
  if (atom_eq(head, "str.rfind")) {
    if (len != 4) return bfail(b, op, "str.rfind takes string, needle, start");
    char *ta = NULL, *va = NULL, *tb = NULL, *vb = NULL, *tc = NULL, *vc = NULL;
    if (!resolve_operand(f, it[1], &ta, &va, NULL) ||
        !resolve_operand(f, it[2], &tb, &vb, NULL) ||
        !resolve_operand(f, it[3], &tc, &vc, NULL)) return false;
    if (!ensure_plain_decl(b, "R:memcmp",
                           "declare i32 @memcmp(ptr, ptr, i64) readonly nounwind"))
      return false;
    char *sd = new_val(f), *sl = new_val(f), *nd = new_val(f), *nl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", nd, vb);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", nl, vb);
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_str_rfind(ptr %s, i64 %s, ptr %s, i64 %s, i64 %s)",
       r, sd, sl, nd, nl, vc);
    b->need_str_extra = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "simd.splat_u8") || atom_eq(head, "simd.splat_u8_32")) {
    const bool wide = atom_eq(head, "simd.splat_u8_32");
    if (len != 2) return bfail(b, op, "simd.splat_u8 takes one u32 value");
    char *tx = NULL, *vx = NULL;
    if (!resolve_operand(f, it[1], &tx, &vx, NULL)) return false;
    char *b8 = new_val(f);
    em(f, "  %s = trunc i32 %s to i8", b8, vx);
    char *v0 = new_val(f);
    char *r = new_val(f);
    if (wide) {
      em(f, "  %s = insertelement <32 x i8> undef, i8 %s, i32 0", v0, b8);
      em(f, "  %s = shufflevector <32 x i8> %s, <32 x i8> undef, <32 x i32> zeroinitializer", r, v0);
      *ot = "<32 x i8>"; *oct = btype_atom("u8x32");
    } else {
      em(f, "  %s = insertelement <16 x i8> undef, i8 %s, i32 0", v0, b8);
      em(f, "  %s = shufflevector <16 x i8> %s, <16 x i8> undef, <16 x i32> zeroinitializer", r, v0);
      *ot = "<16 x i8>"; *oct = btype_atom("u8x16");
    }
    *ov = r; return true;
  }
  if (atom_eq(head, "simd.load_str16") || atom_eq(head, "simd.load_str32") ||
      atom_eq(head, "simd.load_str16_unchecked") || atom_eq(head, "simd.load_str32_unchecked")) {
    const bool unchecked = atom_eq(head, "simd.load_str16_unchecked") ||
                           atom_eq(head, "simd.load_str32_unchecked");
    const bool wide = atom_eq(head, "simd.load_str32") ||
                      atom_eq(head, "simd.load_str32_unchecked");
    if (len != 3) return bfail(b, op, unchecked
        ? "simd.load_str16_unchecked/load_str32_unchecked takes string and u64 offset"
        : "simd.load_str16/load_str32 takes string and u64 offset");
    char *ts = NULL, *vs = NULL, *to = NULL, *vo = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &to, &vo, NULL)) return false;
    if (unchecked) {
      /* Caller guarantees off + width <= len; emit a single unaligned load. */
      char *sd = new_val(f), *p = new_val(f), *r = new_val(f);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
      em(f, "  %s = getelementptr i8, ptr %s, i64 %s", p, sd, vo);
      if (wide) {
        em(f, "  %s = load <32 x i8>, ptr %s, align 1", r, p);
        *ot = "<32 x i8>"; *oct = btype_atom("u8x32");
      } else {
        em(f, "  %s = load <16 x i8>, ptr %s, align 1", r, p);
        *ot = "<16 x i8>"; *oct = btype_atom("u8x16");
      }
      *ov = r; return true;
    }
    char *sd = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    char *r = new_val(f);
    if (wide) {
      em(f, "  %s = call <32 x i8> @anl_simd_load_str32(ptr %s, i64 %s, i64 %s)", r, sd, sl, vo);
      *ot = "<32 x i8>"; *oct = btype_atom("u8x32");
    } else {
      em(f, "  %s = call <16 x i8> @anl_simd_load_str16(ptr %s, i64 %s, i64 %s)", r, sd, sl, vo);
      *ot = "<16 x i8>"; *oct = btype_atom("u8x16");
    }
    b->need_simd = true;
    *ov = r; return true;
  }
  if (atom_eq(head, "simd.shr_u8") || atom_eq(head, "simd.shl_u8")) {
    const bool is_shl = atom_eq(head, "simd.shl_u8");
    if (len != 3) return bfail(b, op, "simd.shr_u8/shl_u8 takes vector and u32 shift");
    char *tv = NULL, *vv = NULL, *tn = NULL, *vn = NULL;
    const anl_sexpr *ctv = NULL;
    if (!resolve_operand(f, it[1], &tv, &vv, &ctv) ||
        !resolve_operand(f, it[2], &tn, &vn, NULL)) return false;
    const bool wide = ctv != NULL && atom_eq(ctv, "u8x32");
    if (ctv == NULL || !(atom_eq(ctv, "u8x16") || atom_eq(ctv, "u8x32")))
      return bfail(b, op, "simd.shr_u8/shl_u8 requires u8x16 or u8x32");
    const char *llty = wide ? "<32 x i8>" : "<16 x i8>";
    const char *llpred = wide ? "<32 x i1>" : "<16 x i1>";
    const char *zeros = wide
        ? "<i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0>"
        : "<i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0, i8 0>";
    char *ok = new_val(f), *n8 = new_val(f), *amt = new_val(f);
    char *va0 = new_val(f), *va = new_val(f), *sh = new_val(f);
    char *vo0 = new_val(f), *vok = new_val(f), *r = new_val(f);
    em(f, "  %s = icmp ult i32 %s, 8", ok, vn);
    em(f, "  %s = trunc i32 %s to i8", n8, vn);
    em(f, "  %s = select i1 %s, i8 %s, i8 0", amt, ok, n8);
    em(f, "  %s = insertelement %s undef, i8 %s, i32 0", va0, llty, amt);
    em(f, "  %s = shufflevector %s %s, %s undef, %s zeroinitializer", va, llty, va0, llty, wide ? "<32 x i32>" : "<16 x i32>");
    em(f, "  %s = %s %s %s, %s", sh, is_shl ? "shl" : "lshr", llty, vv, va);
    em(f, "  %s = insertelement %s undef, i1 %s, i32 0", vo0, llpred, ok);
    em(f, "  %s = shufflevector %s %s, %s undef, %s zeroinitializer", vok, llpred, vo0, llpred, wide ? "<32 x i32>" : "<16 x i32>");
    em(f, "  %s = select %s %s, %s %s, %s %s", r, llpred, vok, llty, sh, llty, zeros);
    *ot = wide ? "<32 x i8>" : "<16 x i8>"; *ov = r;
    *oct = btype_atom(wide ? "u8x32" : "u8x16"); return true;
  }
  if (atom_eq(head, "simd.sub_u8") || atom_eq(head, "simd.add_u8")) {
    const bool is_add = atom_eq(head, "simd.add_u8");
    if (len != 3)
      return bfail(b, op, "simd.sub_u8/add_u8 takes vector and u32 value");
    char *tv = NULL, *vv = NULL, *tk = NULL, *vk = NULL;
    const anl_sexpr *ctv = NULL;
    if (!resolve_operand(f, it[1], &tv, &vv, &ctv) ||
        !resolve_operand(f, it[2], &tk, &vk, NULL)) return false;
    const bool wide = ctv != NULL && atom_eq(ctv, "u8x32");
    if (ctv == NULL || !(atom_eq(ctv, "u8x16") || atom_eq(ctv, "u8x32")))
      return bfail(b, op, "simd.sub_u8/add_u8 requires u8x16 or u8x32");
    const char *llty = wide ? "<32 x i8>" : "<16 x i8>";
    char *k8 = new_val(f), *k0 = new_val(f), *ks = new_val(f);
    char *r = new_val(f);
    em(f, "  %s = trunc i32 %s to i8", k8, vk);
    em(f, "  %s = insertelement %s undef, i8 %s, i32 0", k0, llty, k8);
    em(f, "  %s = shufflevector %s %s, %s undef, %s zeroinitializer",
       ks, llty, k0, llty, wide ? "<32 x i32>" : "<16 x i32>");
    em(f, "  %s = %s %s %s, %s", r, is_add ? "add" : "sub", llty, vv, ks);
    *ot = wide ? "<32 x i8>" : "<16 x i8>"; *ov = r;
    *oct = btype_atom(wide ? "u8x32" : "u8x16"); return true;
  }
  if (atom_eq(head, "simd.eq") || atom_eq(head, "simd.lt") ||
      atom_eq(head, "simd.gt") || atom_eq(head, "simd.and") ||
      atom_eq(head, "simd.or") || atom_eq(head, "simd.xor") ||
      atom_eq(head, "simd.shuffle_u8")) {
    if (len != 3) return bfail(b, op, "simd binary op takes two same-width vector operands");
    char *ta = NULL, *va = NULL, *tb = NULL, *vb = NULL;
    const anl_sexpr *cta = NULL, *ctb = NULL;
    if (!resolve_operand(f, it[1], &ta, &va, &cta) ||
        !resolve_operand(f, it[2], &tb, &vb, &ctb)) return false;
    const bool awide = cta != NULL && atom_eq(cta, "u8x32");
    const bool aok = cta != NULL && (atom_eq(cta, "u8x16") || atom_eq(cta, "u8x32"));
    const bool bok = ctb != NULL && (awide ? atom_eq(ctb, "u8x32") : atom_eq(ctb, "u8x16"));
    if (!aok || !bok)
      return bfail(b, op, "simd binary op requires matching u8x16 or u8x32 operands");
    const char *llty = awide ? "<32 x i8>" : "<16 x i8>";
    char *r = new_val(f);
    if (atom_eq(head, "simd.shuffle_u8")) {
      if (awide) {
        if (b->simd_avx2) {
          if (!ensure_plain_decl(b, "I:avx2_pshufb",
                                 "declare <32 x i8> @llvm.x86.avx2.pshuf.b(<32 x i8>, <32 x i8>)"))
            return false;
          em(f, "  %s = call <32 x i8> @llvm.x86.avx2.pshuf.b(<32 x i8> %s, <32 x i8> %s)", r, va, vb);
        } else {
          char *vlo = new_val(f), *vhi = new_val(f), *mlo = new_val(f), *mhi = new_val(f);
          em(f, "  %s = shufflevector <32 x i8> %s, <32 x i8> undef, <16 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>", vlo, va);
          em(f, "  %s = shufflevector <32 x i8> %s, <32 x i8> undef, <16 x i32> <i32 16, i32 17, i32 18, i32 19, i32 20, i32 21, i32 22, i32 23, i32 24, i32 25, i32 26, i32 27, i32 28, i32 29, i32 30, i32 31>", vhi, va);
          em(f, "  %s = shufflevector <32 x i8> %s, <32 x i8> undef, <16 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>", mlo, vb);
          em(f, "  %s = shufflevector <32 x i8> %s, <32 x i8> undef, <16 x i32> <i32 16, i32 17, i32 18, i32 19, i32 20, i32 21, i32 22, i32 23, i32 24, i32 25, i32 26, i32 27, i32 28, i32 29, i32 30, i32 31>", mhi, vb);
          char *rlo = new_val(f), *rhi = new_val(f);
          if (b->simd_ssse3) {
            if (!ensure_plain_decl(b, "I:ssse3_pshufb",
                                   "declare <16 x i8> @llvm.x86.ssse3.pshuf.b.128(<16 x i8>, <16 x i8>)"))
              return false;
            em(f, "  %s = call <16 x i8> @llvm.x86.ssse3.pshuf.b.128(<16 x i8> %s, <16 x i8> %s)", rlo, vlo, mlo);
            em(f, "  %s = call <16 x i8> @llvm.x86.ssse3.pshuf.b.128(<16 x i8> %s, <16 x i8> %s)", rhi, vhi, mhi);
          } else {
            b->need_simd_shuffle_scalar = true;
            em(f, "  %s = call <16 x i8> @anl_simd_shuffle16_scalar(<16 x i8> %s, <16 x i8> %s)", rlo, vlo, mlo);
            em(f, "  %s = call <16 x i8> @anl_simd_shuffle16_scalar(<16 x i8> %s, <16 x i8> %s)", rhi, vhi, mhi);
          }
          em(f, "  %s = shufflevector <16 x i8> %s, <16 x i8> %s, <32 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15, i32 16, i32 17, i32 18, i32 19, i32 20, i32 21, i32 22, i32 23, i32 24, i32 25, i32 26, i32 27, i32 28, i32 29, i32 30, i32 31>", r, rlo, rhi);
        }
      } else {
        if (b->simd_ssse3) {
          if (!ensure_plain_decl(b, "I:ssse3_pshufb",
                                 "declare <16 x i8> @llvm.x86.ssse3.pshuf.b.128(<16 x i8>, <16 x i8>)"))
            return false;
          em(f, "  %s = call <16 x i8> @llvm.x86.ssse3.pshuf.b.128(<16 x i8> %s, <16 x i8> %s)", r, va, vb);
        } else {
          b->need_simd_shuffle_scalar = true;
          em(f, "  %s = call <16 x i8> @anl_simd_shuffle16_scalar(<16 x i8> %s, <16 x i8> %s)", r, va, vb);
        }
      }
    } else if (atom_eq(head, "simd.and") || atom_eq(head, "simd.or") ||
               atom_eq(head, "simd.xor")) {
      const char *opn = atom_eq(head, "simd.and") ? "and" :
                        atom_eq(head, "simd.or") ? "or" : "xor";
      em(f, "  %s = %s %s %s, %s", r, opn, llty, va, vb);
    } else {
      const char *pred = atom_eq(head, "simd.eq") ? "eq" :
                         atom_eq(head, "simd.lt") ? "ult" : "ugt";
      char *cmp = new_val(f);
      em(f, "  %s = icmp %s %s %s, %s", cmp, pred, llty, va, vb);
      em(f, "  %s = sext %s %s to %s", r, awide ? "<32 x i1>" : "<16 x i1>", cmp, llty);
    }
    *ot = awide ? "<32 x i8>" : "<16 x i8>"; *ov = r;
    *oct = btype_atom(awide ? "u8x32" : "u8x16"); return true;
  }
  if (atom_eq(head, "simd.not")) {
    if (len != 2) return bfail(b, op, "simd.not takes one u8x16/u8x32 operand");
    char *tv = NULL, *vv = NULL;
    const anl_sexpr *ctv = NULL;
    if (!resolve_operand(f, it[1], &tv, &vv, &ctv)) return false;
    const bool wide = ctv != NULL && atom_eq(ctv, "u8x32");
    if (ctv == NULL || !(atom_eq(ctv, "u8x16") || atom_eq(ctv, "u8x32")))
      return bfail(b, op, "simd.not requires u8x16 or u8x32");
    char *r = new_val(f);
    if (wide) {
      em(f, "  %s = xor <32 x i8> %s, <i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1>", r, vv);
      *ot = "<32 x i8>"; *oct = btype_atom("u8x32");
    } else {
      em(f, "  %s = xor <16 x i8> %s, <i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1, i8 -1>", r, vv);
      *ot = "<16 x i8>"; *oct = btype_atom("u8x16");
    }
    *ov = r; return true;
  }
  if (atom_eq(head, "simd.movemask")) {
    if (len != 2) return bfail(b, op, "simd.movemask takes one u8x16/u8x32 operand");
    char *tv = NULL, *vv = NULL;
    const anl_sexpr *ctv = NULL;
    if (!resolve_operand(f, it[1], &tv, &vv, &ctv)) return false;
    const bool wide = ctv != NULL && atom_eq(ctv, "u8x32");
    if (ctv == NULL || !(atom_eq(ctv, "u8x16") || atom_eq(ctv, "u8x32")))
      return bfail(b, op, "simd.movemask requires u8x16 or u8x32");
    char *cmp = new_val(f);
    char *bits = new_val(f);
    char *r = new_val(f);
    if (wide) {
      em(f, "  %s = icmp slt <32 x i8> %s, zeroinitializer", cmp, vv);
      em(f, "  %s = bitcast <32 x i1> %s to i32", bits, cmp);
      em(f, "  %s = or i32 %s, 0", r, bits);
    } else {
      em(f, "  %s = icmp slt <16 x i8> %s, zeroinitializer", cmp, vv);
      em(f, "  %s = bitcast <16 x i1> %s to i16", bits, cmp);
      em(f, "  %s = zext i16 %s to i32", r, bits);
    }
    *ot = "i32"; *ov = r; *oct = btype_atom("u32"); return true;
  }
  if (atom_eq(head, "simd.extract")) {
    if (len != 3) return bfail(b, op, "simd.extract takes u8x16/u8x32 and u64 index");
    char *tv = NULL, *vv = NULL, *ti = NULL, *vi = NULL;
    const anl_sexpr *ctv = NULL;
    if (!resolve_operand(f, it[1], &tv, &vv, &ctv) ||
        !resolve_operand(f, it[2], &ti, &vi, NULL)) return false;
    const bool wide = ctv != NULL && atom_eq(ctv, "u8x32");
    if (ctv == NULL || !(atom_eq(ctv, "u8x16") || atom_eq(ctv, "u8x32")))
      return bfail(b, op, "simd.extract requires u8x16/u8x32 and u64");
    char *ok = new_val(f);
    em(f, "  %s = icmp ult i64 %s, %u", ok, vi, wide ? 32u : 16u);
    char *clamped = new_val(f);
    em(f, "  %s = select i1 %s, i64 %s, i64 0", clamped, ok, vi);
    char *el = new_val(f);
    em(f, "  %s = extractelement %s %s, i64 %s", el, wide ? "<32 x i8>" : "<16 x i8>", vv, clamped);
    char *z = new_val(f);
    em(f, "  %s = zext i8 %s to i32", z, el);
    char *r = new_val(f);
    em(f, "  %s = select i1 %s, i32 %s, i32 0", r, ok, z);
    *ot = "i32"; *ov = r; *oct = btype_atom("u32"); return true;
  }
  if (atom_eq(head, "str.byte_at")) {
    if (len != 3) return bfail(b, op, "str.byte_at takes string and index");
    char *ts = NULL, *vs = NULL, *ti = NULL, *vi = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &ti, &vi, NULL)) return false;
    char *sd = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    char *r = new_val(f);
    em(f, "  %s = call i8 @anl_str_byte_at(ptr %s, i64 %s, i64 %s)", r, sd, sl, vi);
    b->need_str_extra = true;
    *ot = "i8"; *ov = r; *oct = btype_atom("u8"); return true;
  }
  if (atom_eq(head, "str.parse_digits8")) {
    if (len != 3) return bfail(b, op, "str.parse_digits8 takes string and index");
    char *ts = NULL, *vs = NULL, *tp = NULL, *vp = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &tp, &vp, NULL)) return false;
    char *sd = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_str_parse_digits8(ptr %s, i64 %s, i64 %s)", r, sd, sl, vp);
    b->need_str_extra = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "str.count_digits8_unchecked")) {
    if (len != 3)
      return bfail(b, op, "str.count_digits8_unchecked takes string and u64 offset");
    char *ts = NULL, *vs = NULL, *to = NULL, *vo = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &to, &vo, NULL)) return false;
    char *sd = new_val(f), *p = new_val(f), *x = new_val(f);
    char *lo7 = new_val(f), *a = new_val(f), *bb = new_val(f);
    char *nx = new_val(f), *nb = new_val(f), *t1 = new_val(f);
    char *t2 = new_val(f), *dig = new_val(f), *non = new_val(f);
    char *tz = new_val(f), *cnt = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", p, sd, vo);
    em(f, "  %s = load i64, ptr %s, align 1", x, p);
    em(f, "  %s = and i64 %s, 9187201950435737471", lo7, x);
    em(f, "  %s = add i64 %s, 5787213827046133840", a, lo7);
    em(f, "  %s = add i64 %s, 5063812098665367110", bb, lo7);
    em(f, "  %s = xor i64 %s, -1", nx, x);
    em(f, "  %s = xor i64 %s, -1", nb, bb);
    em(f, "  %s = and i64 %s, %s", t1, a, nx);
    em(f, "  %s = and i64 %s, %s", t2, t1, nb);
    em(f, "  %s = and i64 %s, -9187201950435737472", dig, t2);
    em(f, "  %s = xor i64 %s, -9187201950435737472", non, dig);
    em(f, "  %s = call i64 @llvm.cttz.i64(i64 %s, i1 false)", tz, non);
    em(f, "  %s = lshr i64 %s, 3", cnt, tz);
    *ot = "i64"; *ov = cnt; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "str.parse_digits8_unchecked")) {
    if (len != 4)
      return bfail(b, op, "str.parse_digits8_unchecked takes string, offset and count");
    char *ts = NULL, *vs = NULL, *to = NULL, *vo = NULL, *tc = NULL, *vc = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &to, &vo, NULL) ||
        !resolve_operand(f, it[3], &tc, &vc, NULL)) return false;
    size_t id = f->cc_label++;
    char *sd = new_val(f), *sl = new_val(f), *p = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", p, sd, vo);
    char *rem = new_val(f), *can8 = new_val(f);
    em(f, "  %s = sub i64 %s, %s", rem, sl, vo);
    em(f, "  %s = icmp uge i64 %s, 8", can8, rem);
    em(f, "  br i1 %s, label %%bb_p8_fast_%zu, label %%bb_p8_slow_%zu",
       can8, id, id);
    em(f, "bb_p8_fast_%zu:", id);
    char *x = new_val(f), *andx = new_val(f), *shc = new_val(f);
    char *sh = new_val(f), *d = new_val(f), *t0 = new_val(f);
    char *t1 = new_val(f), *t = new_val(f), *a = new_val(f);
    char *b0 = new_val(f), *bb = new_val(f), *p1 = new_val(f);
    char *p2 = new_val(f), *ps = new_val(f), *vf = new_val(f);
    em(f, "  %s = load i64, ptr %s, align 1", x, p);
    em(f, "  %s = and i64 %s, 1085102592571150095", andx, x);
    em(f, "  %s = shl i64 %s, 3", shc, vc);
    em(f, "  %s = sub i64 64, %s", sh, shc);
    em(f, "  %s = shl i64 %s, %s", d, andx, sh);
    em(f, "  %s = mul i64 %s, 10", t0, d);
    em(f, "  %s = lshr i64 %s, 8", t1, d);
    em(f, "  %s = add i64 %s, %s", t, t0, t1);
    em(f, "  %s = and i64 %s, 1095216660735", a, t);
    em(f, "  %s = lshr i64 %s, 16", b0, t);
    em(f, "  %s = and i64 %s, 1095216660735", bb, b0);
    em(f, "  %s = mul i64 %s, 4294967296000100", p1, a);
    em(f, "  %s = mul i64 %s, 42949672960001", p2, bb);
    em(f, "  %s = add i64 %s, %s", ps, p1, p2);
    em(f, "  %s = lshr i64 %s, 32", vf, ps);
    em(f, "  br label %%bb_p8_join_%zu", id);
    em(f, "bb_p8_slow_%zu:", id);
    em(f, "  br label %%bb_p8_loop_%zu", id);
    em(f, "bb_p8_loop_%zu:", id);
    char *i_phi = new_val(f), *acc_phi = new_val(f), *inext = new_val(f);
    char *accnext = new_val(f), *more = new_val(f);
    em(f, "  %s = phi i64 [ 0, %%bb_p8_slow_%zu ], [ %s, %%bb_p8_body_%zu ]",
       i_phi, id, inext, id);
    em(f, "  %s = phi i64 [ 0, %%bb_p8_slow_%zu ], [ %s, %%bb_p8_body_%zu ]",
       acc_phi, id, accnext, id);
    em(f, "  %s = icmp ult i64 %s, %s", more, i_phi, vc);
    em(f, "  br i1 %s, label %%bb_p8_body_%zu, label %%bb_p8_sdone_%zu",
       more, id, id);
    em(f, "bb_p8_body_%zu:", id);
    char *idx = new_val(f), *bp = new_val(f), *ch = new_val(f);
    char *d64 = new_val(f), *dn = new_val(f), *acc10 = new_val(f);
    em(f, "  %s = add i64 %s, %s", idx, vo, i_phi);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", bp, sd, idx);
    em(f, "  %s = load i8, ptr %s, align 1", ch, bp);
    em(f, "  %s = zext i8 %s to i64", d64, ch);
    em(f, "  %s = sub i64 %s, 48", dn, d64);
    em(f, "  %s = mul i64 %s, 10", acc10, acc_phi);
    em(f, "  %s = add i64 %s, %s", accnext, acc10, dn);
    em(f, "  %s = add i64 %s, 1", inext, i_phi);
    em(f, "  br label %%bb_p8_loop_%zu", id);
    em(f, "bb_p8_sdone_%zu:", id);
    em(f, "  br label %%bb_p8_join_%zu", id);
    em(f, "bb_p8_join_%zu:", id);
    char *r = new_val(f);
    em(f, "  %s = phi i64 [ %s, %%bb_p8_fast_%zu ], [ %s, %%bb_p8_sdone_%zu ]",
       r, vf, id, acc_phi, id);
    *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "str.find_special_slow")) {
    if (len != 7) return bfail(b, op, "str.find_special_slow takes string, from and four class bytes");
    char *ts = NULL, *vs = NULL, *tf = NULL, *vf = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &tf, &vf, NULL)) return false;
    char *cls[4];
    for (size_t k = 0; k < 4; ++k) {
      char *ct = NULL;
      if (!resolve_operand(f, it[3 + k], &ct, &cls[k], NULL)) return false;
    }
    char *sd = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_str_find_special_slow(ptr %s, i64 %s, i64 %s, i32 %s, i32 %s, i32 %s, i32 %s)",
       r, sd, sl, vf, cls[0], cls[1], cls[2], cls[3]);
    b->need_str_extra = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "str.scan_quoted")) {
    if (len != 7) return bfail(b, op, "str.scan_quoted takes string, from and four class bytes");
    char *ts = NULL, *vs = NULL, *tf = NULL, *vf = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &tf, &vf, NULL)) return false;
    char *cls[4];
    for (size_t k = 0; k < 4; ++k) {
      char *ct = NULL;
      if (!resolve_operand(f, it[3 + k], &ct, &cls[k], NULL)) return false;
    }
    char *sd = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_str_scan_quoted(ptr %s, i64 %s, i64 %s, i32 %s, i32 %s, i32 %s, i32 %s)",
       r, sd, sl, vf, cls[0], cls[1], cls[2], cls[3]);
    b->need_str_extra = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("i64"); return true;
  }
  if (atom_eq(head, "str.find_special")) {
    if (len != 7) return bfail(b, op, "str.find_special takes string, from and four class bytes");
    char *ts = NULL, *vs = NULL, *tf = NULL, *vf = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &tf, &vf, NULL)) return false;
    char *cls[4];
    for (size_t k = 0; k < 4; ++k) {
      char *ct = NULL;
      if (!resolve_operand(f, it[3 + k], &ct, &cls[k], NULL)) return false;
    }
    char *sd = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_str_find_special(ptr %s, i64 %s, i64 %s, i32 %s, i32 %s, i32 %s, i32 %s)",
       r, sd, sl, vf, cls[0], cls[1], cls[2], cls[3]);
    b->need_str_extra = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "str.load_u32_le") || atom_eq(head, "str.load_u64_le")) {
    const bool is64 = atom_eq(head, "str.load_u64_le");
    if (len != 3) return bfail(b, op, is64 ? "str.load_u64_le takes string and index" : "str.load_u32_le takes string and index");
    char *ts = NULL, *vs = NULL, *ti = NULL, *vi = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &ti, &vi, NULL)) return false;
    char *sd = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vs);
    char *r = new_val(f);
    if (is64) {
      em(f, "  %s = call i64 @anl_str_load_u64_le(ptr %s, i64 %s, i64 %s)", r, sd, sl, vi);
      b->need_str_extra = true; *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
    }
    char *r32 = new_val(f);
    em(f, "  %s = call i32 @anl_str_load_u32_le(ptr %s, i64 %s, i64 %s)", r32, sd, sl, vi);
    b->need_str_extra = true; *ot = "i32"; *ov = r32; *oct = btype_atom("u32"); return true;
  }
  if (atom_eq(head, "str.load_u32_le_unchecked") ||
      atom_eq(head, "str.load_u64_le_unchecked") ||
      atom_eq(head, "str.load_u16_le_unchecked") ||
      atom_eq(head, "str.byte_at_unchecked")) {
    const bool is64 = atom_eq(head, "str.load_u64_le_unchecked");
    const bool is16 = atom_eq(head, "str.load_u16_le_unchecked");
    const bool isbyte = atom_eq(head, "str.byte_at_unchecked");
    const char *opname = is64 ? "str.load_u64_le_unchecked"
                              : (is16 ? "str.load_u16_le_unchecked"
                                      : (isbyte ? "str.byte_at_unchecked"
                                                : "str.load_u32_le_unchecked"));
    if (len != 3) return bfail(b, op, opname);
    char *ts = NULL, *vs = NULL, *ti = NULL, *vi = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &ti, &vi, NULL)) return false;
    char *sd = new_val(f), *p = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vs);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", p, sd, vi);
    if (is64) {
      char *r = new_val(f);
      em(f, "  %s = load i64, ptr %s, align 1", r, p);
      *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
    }
    char *r = new_val(f);
    if (isbyte) {
      char *b8 = new_val(f);
      em(f, "  %s = load i8, ptr %s, align 1", b8, p);
      em(f, "  %s = zext i8 %s to i32", r, b8);
    } else if (is16) {
      char *v16 = new_val(f);
      em(f, "  %s = load i16, ptr %s, align 1", v16, p);
      em(f, "  %s = zext i16 %s to i32", r, v16);
    } else {
      em(f, "  %s = load i32, ptr %s, align 1", r, p);
    }
    *ot = "i32"; *ov = r; *oct = btype_atom("u32"); return true;
  }
  if (atom_eq(head, "str.slice_unchecked")) {
    if (len != 4) return bfail(b, op, "str.slice_unchecked takes string, start and end");
    char *ts = NULL, *vs = NULL, *tb = NULL, *vb = NULL, *te = NULL, *ve = NULL;
    if (!resolve_operand(f, it[1], &ts, &vs, NULL) ||
        !resolve_operand(f, it[2], &tb, &vb, NULL) ||
        !resolve_operand(f, it[3], &te, &ve, NULL)) return false;
    char *sp = new_val(f), *np = new_val(f), *nl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, vs);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", np, sp, vb);
    em(f, "  %s = sub i64 %s, %s", nl, ve, vb);
    char *r1 = new_val(f), *r2 = new_val(f);
    em(f, "  %s = insertvalue { ptr, i64 } undef, ptr %s, 0", r1, np);
    em(f, "  %s = insertvalue { ptr, i64 } %s, i64 %s, 1", r2, r1, nl);
    *ot = "{ ptr, i64 }"; *ov = r2; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.repeat")) {
    if (len != 3) return bfail(b, op, "str.repeat takes string and count");
    char *ta = NULL, *va = NULL, *tn = NULL, *vn = NULL;
    if (!resolve_operand(f, it[1], &ta, &va, NULL) ||
        !resolve_operand(f, it[2], &tn, &vn, NULL)) return false;
    if (!ensure_plain_decl(b, "R:malloc", "declare ptr @malloc(i64)") ||
        !ensure_plain_decl(b, "R:memcpy", "declare ptr @memcpy(ptr, ptr, i64)"))
      return false;
    char *pd = new_val(f), *pl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pd, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, va);
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_repeat(ptr %s, i64 %s, i64 %s)",
       r, pd, pl, vn);
    b->need_str_repeat = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.trim")) {
    if (len != 2) return bfail(b, op, "str.trim takes one string");
    char *ta = NULL, *va = NULL;
    if (!resolve_operand(f, it[1], &ta, &va, NULL)) return false;
    char *pd = new_val(f), *pl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pd, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, va);
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_trim(ptr %s, i64 %s)", r, pd, pl);
    b->need_str_trim = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.join")) {
    if (len != 3) return bfail(b, op, "str.join takes parts and separator");
    char *tparts = NULL, *vparts = NULL, *tsep = NULL, *vsep = NULL;
    if (!resolve_operand(f, it[1], &tparts, &vparts, NULL) ||
        !resolve_operand(f, it[2], &tsep, &vsep, NULL)) return false;
    if (!ensure_plain_decl(b, "R:malloc", "declare ptr @malloc(i64)") ||
        !ensure_plain_decl(b, "R:memcpy", "declare ptr @memcpy(ptr, ptr, i64)") ||
        !ensure_plain_decl(b, "R:memcmp",
                            "declare i32 @memcmp(ptr, ptr, i64) readonly nounwind"))
      return false;
    char *pd = new_val(f), *pn = new_val(f), *sd = new_val(f), *sl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pd, vparts);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pn, vparts);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sd, vsep);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, vsep);
    /* parts slice value contains pointer to string elements; each element is
       { ptr, i64 } laid out consecutively. */
    char *v = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_join(ptr %s, i64 %s, ptr %s, i64 %s)",
       v, pd, pn, sd, sl);
    b->need_str_join = true;
    *ot = "{ ptr, i64 }"; *ov = v; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "str.replace")) {
    if (len != 4) return bfail(b, op, "str.replace takes string, from, to");
    char *a = NULL, *va = NULL, *b2 = NULL, *vb2 = NULL, *c = NULL, *vc = NULL;
    if (!resolve_operand(f, it[1], &a, &va, NULL) ||
        !resolve_operand(f, it[2], &b2, &vb2, NULL) ||
        !resolve_operand(f, it[3], &c, &vc, NULL)) return false;
    if (!ensure_plain_decl(b, "R:malloc", "declare ptr @malloc(i64)") ||
        !ensure_plain_decl(b, "R:memcpy", "declare ptr @memcpy(ptr, ptr, i64)") ||
        !ensure_plain_decl(b, "R:memcmp",
                            "declare i32 @memcmp(ptr, ptr, i64) readonly nounwind"))
      return false;
    char *pd = new_val(f), *pl = new_val(f), *fd = new_val(f), *fl = new_val(f),
         *td = new_val(f), *tl = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pd, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, va);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fd, vb2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, vb2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", td, vc);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", tl, vc);
    char *v = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_str_replace(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       v, pd, pl, fd, fl, td, tl);
    b->need_str_replace = true;
    *ot = "{ ptr, i64 }"; *ov = v; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "vec.new_u32")) {
    if (len != 2) return bfail(b, op, "vec.new_u32 takes capacity");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_vec_new(i64 %s)", r, v);
    b->need_vec = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "vec.push_u32")) {
    if (len != 3) return bfail(b, op, "vec.push_u32 takes handle and value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_push(i64 %s, i32 %s)", r, v1, v2);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.len_u32")) {
    if (len != 2) return bfail(b, op, "vec.len_u32 takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_vec_len(i64 %s)", r, v1);
    b->need_vec = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "vec.data_addr_u32") || atom_eq(head, "bytes.data_addr")) {
    const bool is_vec = atom_eq(head, "vec.data_addr_u32");
    if (len != 2)
      return bfail(b, op, is_vec ? "vec.data_addr_u32 takes handle"
                                 : "bytes.data_addr takes handle");
    char *t1 = NULL, *v1 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL)) return false;
    if (is_vec) { if (!ensure_vec_decls(b)) return false; }
    else { if (!ensure_bytes_decls(b)) return false; }
    size_t id = f->cc_label++;
    char *bad = new_val(f);
    em(f, "  %s = icmp sle i64 %s, 0", bad, v1);
    em(f, "  br i1 %s, label %%bb_da_fail_%zu, label %%bb_da_ok_%zu",
       bad, id, id);
    em(f, "bb_da_fail_%zu:", id);
    em(f, "  br label %%bb_da_join_%zu", id);
    em(f, "bb_da_ok_%zu:", id);
    char *hdr = new_val(f), *data = new_val(f), *addr = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = ptrtoint ptr %s to i64", addr, data);
    em(f, "  br label %%bb_da_join_%zu", id);
    em(f, "bb_da_join_%zu:", id);
    char *r = new_val(f);
    em(f, "  %s = phi i64 [ 0, %%bb_da_fail_%zu ], [ %s, %%bb_da_ok_%zu ]",
       r, id, addr, id);
    if (is_vec) b->need_vec = true; else b->need_bytes = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("u64"); return true;
  }
  if (atom_eq(head, "bytes.zeroize")) {
    if (len != 2) return bfail(b, op, "bytes.zeroize takes handle");
    char *t1 = NULL, *v1 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i1 @anl_bytes_zeroize(i64 %s)", r, v1);
    b->need_bytes = true;
    *ot = "i1"; *ov = r; *oct = btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.borrow_elem.shared") ||
      atom_eq(head, "bytes.borrow_elem.mut")) {
    if (len != 6)
      return bfail(b, op, "bytes.borrow_elem takes type, region, loan, source and index");
    char *sty = NULL, *sval = NULL;
    const anl_sexpr *scty = NULL;
    if (!resolve_operand(f, it[4], &sty, &sval, &scty)) return false;
    const anl_sexpr *vec_ty = NULL;
    if (is_list(scty) && scty->as.list.len == 3 &&
        is_atom(scty->as.list.items[0]) &&
        (atom_eq(scty->as.list.items[0], "ref") ||
         atom_eq(scty->as.list.items[0], "ref-mut"))) {
      vec_ty = scty->as.list.items[2];
    }
    if (vec_ty == NULL) {
      size_t ti = 0;
      if (temp_index(it[4], &ti) && f->temp_deref[ti] != NULL) {
        vec_ty = f->temp_deref[ti];
      }
    }
    if (vec_ty == NULL || !is_atom(vec_ty))
      return bfail(b, op, "bytes.borrow_elem requires a Vec<T> reference");
    const anl_sexpr *vdecl = find_struct_decl(b, vec_ty);
    if (vdecl == NULL)
      return bfail(b, op, "bytes.borrow_elem source is not a Vec struct");
    size_t ibuf = 0, ilen = 0, icap = 0;
    bool hbuf = false, hlen = false, hcap = false;
    size_t fidx = 0;
    for (size_t i = 3; i < vdecl->as.list.len; ++i) {
      const anl_sexpr *fld = vdecl->as.list.items[i];
      if (!form_is(fld, "field") || fld->as.list.len != 3) continue;
      const anl_sexpr *fnm = fld->as.list.items[1];
      if (atom_eq(fnm, "buf")) { ibuf = fidx; hbuf = true; }
      else if (atom_eq(fnm, "len")) { ilen = fidx; hlen = true; }
      else if (atom_eq(fnm, "cap")) { icap = fidx; hcap = true; }
      fidx += 1u;
    }
    if (!hbuf || !hlen || !hcap)
      return bfail(b, op, "bytes.borrow_elem source Vec fields are invalid");
    size_t esz = 0, eal = 1;
    if (!type_size_align(b, it[1], &esz, &eal) ||
        (esz != 1 && esz != 4 && esz != 8))
      return bfail(b, op, "bytes.borrow_elem has unsupported element stride");
    char *vty = lltype(b, vec_ty);
    if (!vty) return false;
    char *bp = new_val(f), *lp = new_val(f), *cp = new_val(f);
    char *bv = new_val(f), *lv = new_val(f), *cv = new_val(f);
    em(f, "  %s = getelementptr inbounds %s, ptr %s, i32 0, i32 %zu",
       bp, vty, sval, ibuf);
    em(f, "  %s = load i64, ptr %s", bv, bp);
    em(f, "  %s = getelementptr inbounds %s, ptr %s, i32 0, i32 %zu",
       lp, vty, sval, ilen);
    em(f, "  %s = load i64, ptr %s", lv, lp);
    em(f, "  %s = getelementptr inbounds %s, ptr %s, i32 0, i32 %zu",
       cp, vty, sval, icap);
    em(f, "  %s = load i64, ptr %s", cv, cp);
    char *ity = NULL, *ival = NULL;
    if (!resolve_operand(f, it[5], &ity, &ival, NULL)) return false;
    if (ity == NULL || strcmp(ity, "i64") != 0)
      return bfail(b, op, "bytes.borrow_elem index must be u64");
    if (!ensure_bytes_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call { i1, ptr } @anl_bytes_borrow_elem(i64 %s, i64 %s, i64 %s, i64 %s, i64 %zu)",
       r, bv, lv, cv, ival, esz);
    b->need_bytes = true;
    b->need_bytes_borrow = true;
    *ot = "{ i1, ptr }";
    *ov = r;
    *opayd = it[1];
    return true;
  }
  if (atom_eq(head, "vec.get_u32")) {
    if (len != 4) return bfail(b, op, "vec.get_u32 takes handle, index, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) || !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i32 @anl_vec_get(i64 %s, i64 %s, i32 %s)", r, v1, v2, v3);
    b->need_vec = true; *ot="i32"; *ov=r; *oct=btype_atom("u32"); return true;
  }
  if (atom_eq(head, "vec.set_u32")) {
    if (len != 4) return bfail(b, op, "vec.set_u32 takes handle, index, value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) || !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_set(i64 %s, i64 %s, i32 %s)", r, v1, v2, v3);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.get_u32_unchecked")) {
    if (len != 3) return bfail(b, op, "vec.get_u32_unchecked takes handle and index");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    size_t id = f->cc_label++;
    char *bad = new_val(f);
    em(f, "  %s = icmp sle i64 %s, 0", bad, v1);
    em(f, "  br i1 %s, label %%bb_vgu_fail_%zu, label %%bb_vgu_ok_%zu", bad, id, id);
    em(f, "bb_vgu_fail_%zu:", id);
    em(f, "  br label %%bb_vgu_join_%zu", id);
    em(f, "bb_vgu_ok_%zu:", id);
    char *hdr = new_val(f), *data = new_val(f), *off = new_val(f), *ep = new_val(f), *val = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = shl i64 %s, 2", off, v2);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", ep, data, off);
    em(f, "  %s = load i32, ptr %s, align 4", val, ep);
    em(f, "  br label %%bb_vgu_join_%zu", id);
    em(f, "bb_vgu_join_%zu:", id);
    char *r = new_val(f);
    em(f, "  %s = phi i32 [ 0, %%bb_vgu_fail_%zu ], [ %s, %%bb_vgu_ok_%zu ]", r, id, val, id);
    b->need_vec = true; *ot="i32"; *ov=r; *oct=btype_atom("u32"); return true;
  }
  if (atom_eq(head, "vec.set_u32_unchecked")) {
    if (len != 4) return bfail(b, op, "vec.set_u32_unchecked takes handle, index and value");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL) ||
        !resolve_operand(f, it[3], &t3, &v3, NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    size_t id = f->cc_label++;
    char *bad = new_val(f);
    em(f, "  %s = icmp sle i64 %s, 0", bad, v1);
    em(f, "  br i1 %s, label %%bb_vsu_fail_%zu, label %%bb_vsu_ok_%zu", bad, id, id);
    em(f, "bb_vsu_fail_%zu:", id);
    em(f, "  br label %%bb_vsu_join_%zu", id);
    em(f, "bb_vsu_ok_%zu:", id);
    char *hdr = new_val(f), *data = new_val(f), *off = new_val(f), *ep = new_val(f), *rt = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = shl i64 %s, 2", off, v2);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", ep, data, off);
    em(f, "  store i32 %s, ptr %s, align 4", v3, ep);
    em(f, "  %s = or i1 true, false", rt);
    em(f, "  br label %%bb_vsu_join_%zu", id);
    em(f, "bb_vsu_join_%zu:", id);
    char *r = new_val(f);
    em(f, "  %s = phi i1 [ false, %%bb_vsu_fail_%zu ], [ %s, %%bb_vsu_ok_%zu ]", r, id, rt, id);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.append_u32_unchecked")) {
    if (len != 3) return bfail(b, op, "vec.append_u32_unchecked takes handle and value");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    size_t id = f->cc_label++;
    char *bad = new_val(f);
    em(f, "  %s = icmp sle i64 %s, 0", bad, v1);
    em(f, "  br i1 %s, label %%bb_vau_fail_%zu, label %%bb_vau_ok_%zu", bad, id, id);
    em(f, "bb_vau_fail_%zu:", id);
    em(f, "  br label %%bb_vau_join_%zu", id);
    em(f, "bb_vau_ok_%zu:", id);
    char *hdr = new_val(f), *lenp = new_val(f), *vlen = new_val(f), *data = new_val(f);
    char *off = new_val(f), *ep = new_val(f), *need = new_val(f), *rt = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = getelementptr i8, ptr %s, i64 8", lenp, hdr);
    em(f, "  %s = load i64, ptr %s", vlen, lenp);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = shl i64 %s, 2", off, vlen);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", ep, data, off);
    em(f, "  store i32 %s, ptr %s, align 4", v2, ep);
    em(f, "  %s = add i64 %s, 1", need, vlen);
    em(f, "  store i64 %s, ptr %s", need, lenp);
    em(f, "  %s = or i1 true, false", rt);
    em(f, "  br label %%bb_vau_join_%zu", id);
    em(f, "bb_vau_join_%zu:", id);
    char *r = new_val(f);
    em(f, "  %s = phi i1 [ false, %%bb_vau_fail_%zu ], [ %s, %%bb_vau_ok_%zu ]", r, id, rt, id);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.pop_u32")) {
    if (len != 2) return bfail(b, op, "vec.pop_u32 takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i32 @anl_vec_pop(i64 %s)", r, v1);
    b->need_vec = true; *ot="i32"; *ov=r; *oct=btype_atom("u32"); return true;
  }
  if (atom_eq(head, "vec.clear_u32")) {
    if (len != 2) return bfail(b, op, "vec.clear_u32 takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    em(f, "  call void @anl_vec_clear(i64 %s)", v1);
    b->need_vec = true; return true;
  }
  if (atom_eq(head, "vec.reserve_u32")) {
    if (len != 3) return bfail(b, op, "vec.reserve_u32 takes handle and capacity");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_reserve(i64 %s, i64 %s)", r, v1, v2);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.swap_u32")) {
    if (len != 3) return bfail(b, op, "vec.swap_u32 takes two handles");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_swap(i64 %s, i64 %s)", r, v1, v2);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.capacity_u32")) {
    if (len != 2) return bfail(b, op, "vec.capacity_u32 takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_vec_capacity(i64 %s)", r, v1);
    b->need_vec = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "vec.shrink_u32")) {
    if (len != 2) return bfail(b, op, "vec.shrink_u32 takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_shrink(i64 %s)", r, v1);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.copy_within_u32")) {
    if (len != 5) return bfail(b, op, "vec.copy_within_u32 takes handle, dst, src, n");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    if (!ensure_plain_decl(b, "I:memmove", "declare void @llvm.memmove.p0.p0.i64(ptr, ptr, i64, i1)")) return false;
    char *r = new_val(f);
    em(f, "  %s = call i1 @anl_vec_copy_within(i64 %s, i64 %s, i64 %s, i64 %s)", r, v1, v2, v3, v4);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.fill_u32")) {
    if (len != 5) return bfail(b, op, "vec.fill_u32 takes handle, dst, value, n");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i1 @anl_vec_fill(i64 %s, i64 %s, i32 %s, i64 %s)", r, v1, v2, v3, v4);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.to_string_u32")) {
    if (len != 2) return bfail(b, op, "vec.to_string_u32 takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_vec_to_string(i64 %s)", r, v1);
    b->need_vec = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "vec.append_str_u32")) {
    if (len != 3) return bfail(b, op, "vec.append_str_u32 takes handle and string");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *sp=new_val(f),*sl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, v2);
    em(f, "  %s = call i1 @anl_vec_append_str(i64 %s, ptr %s, i64 %s)", r, v1, sp, sl);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.slice_to_string_u32")) {
    if (len != 4) return bfail(b, op, "vec.slice_to_string_u32 takes handle, start, len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_vec_slice_to_string(i64 %s, i64 %s, i64 %s)", r, v1, v2, v3);
    b->need_vec = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "vec.append_u32_2")) {
    if (len != 4) return bfail(b, op, "vec.append_u32_2 takes handle and two u32");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL) ||
        !resolve_operand(f,it[3],&t2,&v2,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_append_u32_2(i64 %s, i32 %s, i32 %s)", r, v0, v1, v2);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.pop_u32_2")) {
    if (len != 2) return bfail(b, op, "vec.pop_u32_2 takes handle");
    char *t0=NULL,*v0=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_vec_pop_u32_2(i64 %s)", r, v0);
    b->need_vec = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "vec.set_u32_3")) {
    if (len != 6) return bfail(b, op, "vec.set_u32_3 takes handle, index, three u32");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL) ||
        !resolve_operand(f,it[3],&t2,&v2,NULL) || !resolve_operand(f,it[4],&t3,&v3,NULL) ||
        !resolve_operand(f,it[5],&t4,&v4,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_set3(i64 %s, i64 %s, i32 %s, i32 %s, i32 %s)", r, v0, v1, v2, v3, v4);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.append_u32_5")) {
    if (len != 7) return bfail(b, op, "vec.append_u32_5 takes handle and five u32");
    char *t=NULL,*v=NULL; if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    char *vals[5];
    for (size_t k = 0; k < 5; ++k) {
      char *vt=NULL; if (!resolve_operand(f,it[2+k],&vt,&vals[k],NULL)) return false;
    }
    if (!ensure_vec_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i1 @anl_vec_append_u32_5(i64 %s, i32 %s, i32 %s, i32 %s, i32 %s, i32 %s)",
       r, v, vals[0], vals[1], vals[2], vals[3], vals[4]);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.set_u32_2")) {
    if (len != 5) return bfail(b, op, "vec.set_u32_2 takes handle, index, two u32");
    char *th=NULL,*vh=NULL,*ti=NULL,*vi=NULL,*ta=NULL,*va=NULL,*tb=NULL,*vb=NULL;
    if (!resolve_operand(f,it[1],&th,&vh,NULL) || !resolve_operand(f,it[2],&ti,&vi,NULL) ||
        !resolve_operand(f,it[3],&ta,&va,NULL) || !resolve_operand(f,it[4],&tb,&vb,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i1 @anl_vec_set2(i64 %s, i64 %s, i32 %s, i32 %s)", r, vh, vi, va, vb);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.replace_u32_2")) {
    if (len != 5) return bfail(b, op, "vec.replace_u32_2 takes handle, index, two u32");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL) ||
        !resolve_operand(f,it[3],&t2,&v2,NULL) || !resolve_operand(f,it[4],&t3,&v3,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_vec_replace2(i64 %s, i64 %s, i32 %s, i32 %s)", r, v0, v1, v2, v3);
    b->need_vec = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "vec.write_u32_5")) {
    if (len != 8) return bfail(b, op, "vec.write_u32_5 takes handle, index and five u32");
    char *th=NULL,*vh=NULL,*ti=NULL,*vi=NULL;
    if (!resolve_operand(f,it[1],&th,&vh,NULL) || !resolve_operand(f,it[2],&ti,&vi,NULL)) return false;
    char *vals[5];
    for (size_t k = 0; k < 5; ++k) {
      char *vt=NULL; if (!resolve_operand(f,it[3+k],&vt,&vals[k],NULL)) return false;
    }
    if (!ensure_vec_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i1 @anl_vec_write_u32_5(i64 %s, i64 %s, i32 %s, i32 %s, i32 %s, i32 %s, i32 %s)",
       r, vh, vi, vals[0], vals[1], vals[2], vals[3], vals[4]);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.exchange_u32_2")) {
    if (len != 5) return bfail(b, op, "vec.exchange_u32_2 takes handle, index, two u32");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL) ||
        !resolve_operand(f,it[3],&t2,&v2,NULL) || !resolve_operand(f,it[4],&t3,&v3,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_vec_exchange2(i64 %s, i64 %s, i32 %s, i32 %s)", r, v0, v1, v2, v3);
    b->need_vec = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "vec.set_len_u32")) {
    if (len != 3) return bfail(b, op, "vec.set_len_u32 takes handle and length");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_set_len(i64 %s, i64 %s)", r, v0, v1);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.append_u32_4")) {
    if (len != 6) return bfail(b, op, "vec.append_u32_4 takes handle and four u32");
    char *th=NULL,*vh=NULL;
    if (!resolve_operand(f,it[1],&th,&vh,NULL)) return false;
    char *vals[4];
    for (size_t k = 0; k < 4; ++k) {
      char *vt=NULL; if (!resolve_operand(f,it[2+k],&vt,&vals[k],NULL)) return false;
    }
    if (!ensure_vec_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i1 @anl_vec_append_u32_4(i64 %s, i32 %s, i32 %s, i32 %s, i32 %s)",
       r, vh, vals[0], vals[1], vals[2], vals[3]);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.append_u32_4_unchecked") ||
      atom_eq(head, "vec.append_u32_5_unchecked")) {
    const bool is5 = atom_eq(head, "vec.append_u32_5_unchecked");
    const size_t count = is5 ? 5u : 4u;
    if (len != count + 2u)
      return bfail(b, op, is5 ? "vec.append_u32_5_unchecked takes handle and five u32"
                              : "vec.append_u32_4_unchecked takes handle and four u32");
    char *th = NULL, *vh = NULL;
    if (!resolve_operand(f, it[1], &th, &vh, NULL)) return false;
    char *vals[5];
    for (size_t k = 0; k < count; ++k) {
      char *vt = NULL;
      if (!resolve_operand(f, it[2 + k], &vt, &vals[k], NULL)) return false;
    }
    if (!ensure_vec_decls(b)) return false;
    size_t id = f->cc_label++;
    char *bad = new_val(f);
    em(f, "  %s = icmp sle i64 %s, 0", bad, vh);
    em(f, "  br i1 %s, label %%bb_va4_fail_%zu, label %%bb_va4_ok_%zu", bad, id, id);
    em(f, "bb_va4_fail_%zu:", id);
    em(f, "  br label %%bb_va4_join_%zu", id);
    em(f, "bb_va4_ok_%zu:", id);
    char *hdr = new_val(f), *lenp = new_val(f), *vlen = new_val(f), *data = new_val(f);
    char *off = new_val(f), *p = new_val(f), *p8 = new_val(f), *rt = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, vh);
    em(f, "  %s = getelementptr i8, ptr %s, i64 8", lenp, hdr);
    em(f, "  %s = load i64, ptr %s", vlen, lenp);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = shl i64 %s, 2", off, vlen);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", p, data, off);
    /* Pack pairs of u32 into two little-endian i64 stores. */
    char *a64 = new_val(f), *b64 = new_val(f), *bs = new_val(f), *lo = new_val(f);
    char *c64 = new_val(f), *d64 = new_val(f), *ds = new_val(f), *hi = new_val(f);
    em(f, "  %s = zext i32 %s to i64", a64, vals[0]);
    em(f, "  %s = zext i32 %s to i64", b64, vals[1]);
    em(f, "  %s = shl i64 %s, 32", bs, b64);
    em(f, "  %s = or i64 %s, %s", lo, a64, bs);
    em(f, "  %s = zext i32 %s to i64", c64, vals[2]);
    em(f, "  %s = zext i32 %s to i64", d64, vals[3]);
    em(f, "  %s = shl i64 %s, 32", ds, d64);
    em(f, "  %s = or i64 %s, %s", hi, c64, ds);
    em(f, "  store i64 %s, ptr %s, align 4", lo, p);
    em(f, "  %s = getelementptr i8, ptr %s, i64 8", p8, p);
    em(f, "  store i64 %s, ptr %s, align 4", hi, p8);
    if (is5) {
      char *p16 = new_val(f);
      em(f, "  %s = getelementptr i8, ptr %s, i64 16", p16, p);
      em(f, "  store i32 %s, ptr %s, align 4", vals[4], p16);
    }
    char *need = new_val(f);
    em(f, "  %s = add i64 %s, %zu", need, vlen, count);
    em(f, "  store i64 %s, ptr %s", need, lenp);
    em(f, "  %s = or i1 true, false", rt);
    em(f, "  br label %%bb_va4_join_%zu", id);
    em(f, "bb_va4_join_%zu:", id);
    char *r = new_val(f);
    em(f, "  %s = phi i1 [ false, %%bb_va4_fail_%zu ], [ %s, %%bb_va4_ok_%zu ]", r, id, rt, id);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.append_u32_6")) {
    if (len != 8) return bfail(b, op, "vec.append_u32_6 takes handle and six u32");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL,*t5=NULL,*v5=NULL,*t6=NULL,*v6=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL) ||
        !resolve_operand(f,it[3],&t2,&v2,NULL) || !resolve_operand(f,it[4],&t3,&v3,NULL) ||
        !resolve_operand(f,it[5],&t4,&v4,NULL) || !resolve_operand(f,it[6],&t5,&v5,NULL) ||
        !resolve_operand(f,it[7],&t6,&v6,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_vec_append_u32_6(i64 %s, i32 %s, i32 %s, i32 %s, i32 %s, i32 %s, i32 %s)",
       r, v0, v1, v2, v3, v4, v5, v6);
    b->need_vec = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "vec.free_u32")) {
    if (len != 2) return bfail(b, op, "vec.free_u32 takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_vec_decls(b)) return false;
    em(f, "  call void @anl_vec_free(i64 %s)", v1);
    b->need_vec = true; return true;
  }
  if (atom_eq(head, "bytes.new")) {
    if (len != 2) return bfail(b, op, "bytes.new takes capacity");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_bytes_new(i64 %s)", r, v);
    b->need_bytes = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "bytes.new_from_raw")) {
    if (len != 3) return bfail(b, op, "bytes.new_from_raw takes pointer and length");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_bytes_new_from_raw(ptr %s, i64 %s)", r, v0, v1);
    b->need_bytes = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "bytes.append_raw")) {
    if (len != 4) return bfail(b, op, "bytes.append_raw takes handle, pointer and length");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL) ||
        !resolve_operand(f,it[3],&t2,&v2,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_append_raw(i64 %s, ptr %s, i64 %s)", r, v0, v1, v2);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.copy_to_raw")) {
    if (len != 5) return bfail(b, op, "bytes.copy_to_raw takes handle, offset, pointer and length");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL) ||
        !resolve_operand(f,it[3],&t2,&v2,NULL) || !resolve_operand(f,it[4],&t3,&v3,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_copy_to_raw(i64 %s, i64 %s, ptr %s, i64 %s)", r, v0, v1, v2, v3);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.append_u8")) {
    if (len != 3) return bfail(b, op, "bytes.append_u8 takes handle and u32");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_append_u8(i64 %s, i32 %s)", r, v0, v1);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.append2_u8")) {
    if (len != 4) return bfail(b, op, "bytes.append2_u8 takes handle and two u32");
    char *t0=NULL,*v0=NULL,*t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t0,&v0,NULL) || !resolve_operand(f,it[2],&t1,&v1,NULL) ||
        !resolve_operand(f,it[3],&t2,&v2,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_append2_u8(i64 %s, i32 %s, i32 %s)", r, v0, v1, v2);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.append_str")) {
    if (len != 3) return bfail(b, op, "bytes.append_str takes handle and string");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *sp=new_val(f),*sl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, v2);
    em(f, "  %s = call i1 @anl_bytes_append_str(i64 %s, ptr %s, i64 %s)", r, v1, sp, sl);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.append_range")) {
    if (len != 5) return bfail(b, op, "bytes.append_range takes handle, string, start, end");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *sp=new_val(f),*sl=new_val(f),*s0=new_val(f),*e0=new_val(f),*c1=new_val(f),*c2=new_val(f),*f1=new_val(f),*d1=new_val(f),*lenv=new_val(f),*pp=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, v2);
    em(f, "  %s = icmp ugt i64 %s, %s", c1, v3, sl);
    em(f, "  %s = select i1 %s, i64 %s, i64 %s", s0, c1, sl, v3);
    em(f, "  %s = icmp ugt i64 %s, %s", c2, v4, sl);
    em(f, "  %s = select i1 %s, i64 %s, i64 %s", e0, c2, sl, v4);
    em(f, "  %s = icmp ugt i64 %s, %s", f1, s0, e0);
    em(f, "  %s = sub i64 %s, %s", d1, e0, s0);
    em(f, "  %s = select i1 %s, i64 0, i64 %s", lenv, f1, d1);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", pp, sp, s0);
    em(f, "  %s = call i1 @anl_bytes_append_str(i64 %s, ptr %s, i64 %s)", r, v1, pp, lenv);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.append_range_u8") || atom_eq(head, "bytes.append_range2_u8")) {
    const bool two = atom_eq(head, "bytes.append_range2_u8");
    size_t arity = two ? 7u : 6u;
    if (len != arity) return bfail(b, op, "bytes range append arity");
    char *v[6];
    for (size_t k = 0; k < arity - 1u; ++k) {
      char *tk = NULL;
      if (!resolve_operand(f, it[1 + k], &tk, &v[k], NULL)) return false;
    }
    if (!ensure_bytes_decls(b)) return false;
    char *sp = new_val(f), *sl = new_val(f), *r = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, v[1]);
    if (two)
      em(f, "  %s = call i1 @anl_bytes_append_range2_u8(i64 %s, ptr %s, i64 %s, i64 %s, i64 %s, i32 %s, i32 %s)",
         r, v[0], sp, sl, v[2], v[3], v[4], v[5]);
    else
      em(f, "  %s = call i1 @anl_bytes_append_range_u8(i64 %s, ptr %s, i64 %s, i64 %s, i64 %s, i32 %s)",
         r, v[0], sp, sl, v[2], v[3], v[4]);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.len")) {
    if (len != 2) return bfail(b, op, "bytes.len takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_bytes_len(i64 %s)", r, v1);
    b->need_bytes = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "bytes.is_live")) {
    if (len != 2) return bfail(b, op, "bytes.is_live takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_is_live(i64 %s)", r, v1);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.to_string")) {
    if (len != 2) return bfail(b, op, "bytes.to_string takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_bytes_to_string(i64 %s)", r, v1);
    b->need_bytes = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "bytes.take_string")) {
    if (len != 2) return bfail(b, op, "bytes.take_string takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_bytes_take_string(i64 %s)", r, v1);
    b->need_bytes = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "bytes.free")) {
    if (len != 2) return bfail(b, op, "bytes.free takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    em(f, "  call void @anl_bytes_free(i64 %s)", v1);
    b->need_bytes = true; return true;
  }
  if (atom_eq(head, "bytes.get_u8")) {
    if (len != 4) return bfail(b, op, "bytes.get_u8 takes handle, index, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i32 @anl_bytes_get_u8(i64 %s, i64 %s, i32 %s)", r, v1, v2, v3);
    b->need_bytes = true; *ot="i32"; *ov=r; *oct=btype_atom("u32"); return true;
  }
  if (atom_eq(head, "bytes.set_u8")) {
    if (len != 4) return bfail(b, op, "bytes.set_u8 takes handle, index, value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_set_u8(i64 %s, i64 %s, i32 %s)", r, v1, v2, v3);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.copy_within")) {
    if (len != 5) return bfail(b, op, "bytes.copy_within takes handle, dst, src, n");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    if (!ensure_plain_decl(b, "I:memmove", "declare void @llvm.memmove.p0.p0.i64(ptr, ptr, i64, i1)")) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_copy_within(i64 %s, i64 %s, i64 %s, i64 %s)", r, v1, v2, v3, v4);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.copy_within_unchecked")) {
    if (len != 5) return bfail(b, op, "bytes.copy_within_unchecked takes handle, dst, src, n");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL, *t4 = NULL, *v4 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL) ||
        !resolve_operand(f, it[3], &t3, &v3, NULL) ||
        !resolve_operand(f, it[4], &t4, &v4, NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    size_t id = f->cc_label++;
    char *bad = new_val(f);
    em(f, "  %s = icmp sle i64 %s, 0", bad, v1);
    em(f, "  br i1 %s, label %%bb_bcu_fail_%zu, label %%bb_bcu_ok_%zu", bad, id, id);
    em(f, "bb_bcu_fail_%zu:", id);
    em(f, "  br label %%bb_bcu_join_%zu", id);
    em(f, "bb_bcu_ok_%zu:", id);
    char *hdr = new_val(f), *data = new_val(f), *dp = new_val(f), *sp = new_val(f), *rt = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", dp, data, v2);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", sp, data, v3);
    em(f, "  call void @llvm.memmove.p0.p0.i64(ptr %s, ptr %s, i64 %s, i1 false)", dp, sp, v4);
    em(f, "  %s = or i1 true, false", rt);
    em(f, "  br label %%bb_bcu_join_%zu", id);
    em(f, "bb_bcu_join_%zu:", id);
    char *r = new_val(f);
    em(f, "  %s = phi i1 [ false, %%bb_bcu_fail_%zu ], [ %s, %%bb_bcu_ok_%zu ]", r, id, rt, id);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.copy_from_str_unchecked")) {
    if (len != 6) return bfail(b, op, "bytes.copy_from_str_unchecked takes handle, dst, string, start, len");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL, *t4 = NULL, *v4 = NULL, *t5 = NULL, *v5 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL) ||
        !resolve_operand(f, it[3], &t3, &v3, NULL) ||
        !resolve_operand(f, it[4], &t4, &v4, NULL) ||
        !resolve_operand(f, it[5], &t5, &v5, NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    size_t id = f->cc_label++;
    char *bad = new_val(f);
    em(f, "  %s = icmp sle i64 %s, 0", bad, v1);
    em(f, "  br i1 %s, label %%bb_bcf_fail_%zu, label %%bb_bcf_ok_%zu", bad, id, id);
    em(f, "bb_bcf_fail_%zu:", id);
    em(f, "  br label %%bb_bcf_join_%zu", id);
    em(f, "bb_bcf_ok_%zu:", id);
    char *hdr = new_val(f), *data = new_val(f), *dp = new_val(f);
    char *sp0 = new_val(f), *sp = new_val(f), *rt = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", dp, data, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp0, v3);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", sp, sp0, v4);
    em(f, "  call void @llvm.memmove.p0.p0.i64(ptr %s, ptr %s, i64 %s, i1 false)", dp, sp, v5);
    em(f, "  %s = or i1 true, false", rt);
    em(f, "  br label %%bb_bcf_join_%zu", id);
    em(f, "bb_bcf_join_%zu:", id);
    char *r = new_val(f);
    em(f, "  %s = phi i1 [ false, %%bb_bcf_fail_%zu ], [ %s, %%bb_bcf_ok_%zu ]", r, id, rt, id);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.load_u64_le_unchecked")) {
    if (len != 3) return bfail(b, op, "bytes.load_u64_le_unchecked takes handle and off");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *hdr = new_val(f), *data = new_val(f), *p = new_val(f), *r = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", p, data, v2);
    em(f, "  %s = load i64, ptr %s, align 1", r, p);
    b->need_bytes = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "bytes.store_u64_le_unchecked")) {
    if (len != 4) return bfail(b, op, "bytes.store_u64_le_unchecked takes handle, off and value");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL) ||
        !resolve_operand(f, it[3], &t3, &v3, NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *hdr = new_val(f), *data = new_val(f), *p = new_val(f), *r = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", p, data, v2);
    em(f, "  store i64 %s, ptr %s, align 1", v3, p);
    em(f, "  %s = or i1 true, false", r);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.slice_to_string_unchecked")) {
    if (len != 4) return bfail(b, op, "bytes.slice_to_string_unchecked takes handle, off and len");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL) ||
        !resolve_operand(f, it[3], &t3, &v3, NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *hdr = new_val(f), *data = new_val(f), *p = new_val(f);
    char *r1 = new_val(f), *r2 = new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hdr, v1);
    em(f, "  %s = load ptr, ptr %s", data, hdr);
    em(f, "  %s = getelementptr i8, ptr %s, i64 %s", p, data, v2);
    em(f, "  %s = insertvalue { ptr, i64 } undef, ptr %s, 0", r1, p);
    em(f, "  %s = insertvalue { ptr, i64 } %s, i64 %s, 1", r2, r1, v3);
    b->need_bytes = true; *ot="{ ptr, i64 }"; *ov=r2; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "bytes.xor_pattern") || atom_eq(head, "bytes.xor_pattern_unchecked")) {
    const bool unchecked = atom_eq(head, "bytes.xor_pattern_unchecked");
    if (len != 5) return bfail(b, op, unchecked ? "bytes.xor_pattern_unchecked takes handle, off, len, pattern"
                                                : "bytes.xor_pattern takes handle, off, len, pattern");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *sp=new_val(f), *sl=new_val(f), *r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, v4);
    em(f, "  %s = call i1 @%s(i64 %s, i64 %s, i64 %s, ptr %s, i64 %s)",
       r, unchecked ? "anl_bytes_xor_pattern_unchecked" : "anl_bytes_xor_pattern",
       v1, v2, v3, sp, sl);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.set_len")) {
    if (len != 3) return bfail(b, op, "bytes.set_len takes handle and newlen");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_set_len(i64 %s, i64 %s)", r, v1, v2);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.capacity")) {
    if (len != 2) return bfail(b, op, "bytes.capacity takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_bytes_capacity(i64 %s)", r, v1);
    b->need_bytes = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "bytes.load_u32_le")) {
    if (len != 4) return bfail(b, op, "bytes.load_u32_le takes handle, off, default");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_bytes_load_u32_le(i64 %s, i64 %s, i64 %s)", r, v1, v2, v3);
    b->need_bytes = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "bytes.store_u32_le")) {
    if (len != 4) return bfail(b, op, "bytes.store_u32_le takes handle, off, value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_store_u32_le(i64 %s, i64 %s, i32 %s)", r, v1, v2, v3);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.copy_from_str")) {
    if (len != 6) return bfail(b, op, "bytes.copy_from_str takes handle, dst, string, start, end");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL,*t5=NULL,*v5=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL) ||
        !resolve_operand(f,it[5],&t5,&v5,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *sp=new_val(f), *sl=new_val(f), *r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, v3);
    em(f, "  %s = call i1 @anl_bytes_copy_from_str(i64 %s, i64 %s, ptr %s, i64 %s, i64 %s, i64 %s)",
       r, v1, v2, sp, sl, v4, v5);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.load_u64_le")) {
    if (len != 4) return bfail(b, op, "bytes.load_u64_le takes handle, off, default");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_bytes_load_u64_le(i64 %s, i64 %s, i64 %s)", r, v1, v2, v3);
    b->need_bytes = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "bytes.store_u64_le")) {
    if (len != 4) return bfail(b, op, "bytes.store_u64_le takes handle, off, value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @anl_bytes_store_u64_le(i64 %s, i64 %s, i64 %s)", r, v1, v2, v3);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "bytes.slice_to_string") || atom_eq(head, "bytes.as_string")) {
    const bool is_view = atom_eq(head, "bytes.as_string");
    if (len != 4) return bfail(b, op, is_view ? "bytes.as_string takes handle, start, len"
                                              : "bytes.slice_to_string takes handle, start, len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call { ptr, i64 } @%s(i64 %s, i64 %s, i64 %s)", r,
       is_view ? "anl_bytes_as_string" : "anl_bytes_slice_to_string", v1, v2, v3);
    b->need_bytes = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "bytes.truncate") || atom_eq(head, "bytes.reserve")) {
    const bool is_trunc = atom_eq(head, "bytes.truncate");
    if (len != 3) return bfail(b, op, is_trunc ? "bytes.truncate takes handle and newlen"
                                               : "bytes.reserve takes handle and cap");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_bytes_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i1 @%s(i64 %s, i64 %s)", r,
       is_trunc ? "anl_bytes_truncate" : "anl_bytes_reserve", v1, v2);
    b->need_bytes = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "process.run")) {
    if (len != 2) return bfail(b, op, "process.run takes string");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    char *p=new_val(f),*l=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p, v);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l, v);
    em(f, "  %s = call i64 @anl_process_run(ptr %s, i64 %s)", r, p, l);
    b->need_process = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "process.pid")) {
    if (len != 1) return bfail(b, op, "process.pid takes no operands");
    if (!ensure_process_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_process_pid()", r);
    b->need_process = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "process.cwd")) {
    if (len != 1) return bfail(b, op, "process.cwd takes no operands");
    if (!ensure_process_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_process_cwd()", r);
    b->need_process = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "process.chdir")) {
    if (len != 2) return bfail(b, op, "process.chdir takes path string");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    char *p=new_val(f),*l=new_val(f),*r=new_val(f),*ok=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p, v);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l, v);
    em(f, "  %s = call i64 @anl_process_chdir(ptr %s, i64 %s)", r, p, l);
    em(f, "  %s = icmp sgt i64 %s, 0", ok, r);
    b->need_process = true; *ot="i1"; *ov=ok; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "process.spawn_argv")) {
    if (len != 5) return bfail(b, op, "process.spawn_argv takes argv, input, max_output, timeout_ms");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    char *ap=new_val(f),*al=new_val(f),*ip=new_val(f),*il=new_val(f);
    char *pos=new_val(f),*tout=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ap, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ip, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", il, v2);
    em(f, "  %s = icmp sgt i64 %s, 0", pos, v4);
    em(f, "  %s = select i1 %s, i64 %s, i64 0", tout, pos, v4);
    em(f, "  %s = call i64 @anl_process_capture(ptr %s, i64 %s, ptr %s, i64 %s, i64 %s, i64 %s)",
       r, ap, al, ip, il, v3, tout);
    b->need_process = true; b->need_process_ext = true;
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "process.result_error") || atom_eq(head, "process.result_exit_code") ||
      atom_eq(head, "process.result_signal")) {
    if (len != 2) return bfail(b, op, "process result accessor takes handle");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    const char *fn = atom_eq(head, "process.result_error") ? "anl_process_result_error" :
                     atom_eq(head, "process.result_exit_code") ? "anl_process_result_exit_code" :
                     "anl_process_result_signal";
    char *r=new_val(f);
    em(f, "  %s = call i64 @%s(i64 %s)", r, fn, v);
    b->need_process = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "process.result_stdout") || atom_eq(head, "process.result_stderr")) {
    if (len != 2) return bfail(b, op, "process result string takes handle");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    char *r=new_val(f);
    const char *which = atom_eq(head, "process.result_stdout") ? "0" : "1";
    em(f, "  %s = call { ptr, i64 } @anl_proc_result_string(i64 %s, i64 %s)", r, v, which);
    b->need_process = true; b->need_process_ext = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "process.result_free")) {
    if (len != 2) return bfail(b, op, "process.result_free takes handle");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    char *r=new_val(f),*ok=new_val(f);
    em(f, "  %s = call i32 @anl_process_result_free(i64 %s)", r, v);
    em(f, "  %s = icmp ne i32 %s, 0", ok, r);
    b->need_process = true; *ot="i1"; *ov=ok; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "process.spawn_child")) {
    if (len != 5) return bfail(b, op, "process.spawn_child takes argv, workdir, env, env_mode");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    char *ap=new_val(f),*al=new_val(f),*wp=new_val(f),*wl=new_val(f);
    char *ep=new_val(f),*el=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ap, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", wp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", wl, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ep, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", el, v3);
    em(f, "  %s = call i64 @anl_process_spawn_child(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s, i64 %s)",
       r, ap, al, wp, wl, ep, el, v4);
    b->need_process = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "process.child_info") || atom_eq(head, "process.child_wait") ||
      atom_eq(head, "process.kill_pid") || atom_eq(head, "process.signal_set")) {
    if (len != 3) return bfail(b, op, "process child/signal op takes two i64");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL))
      return false;
    if (!ensure_process_decls(b)) return false;
    const char *fn = atom_eq(head, "process.child_info") ? "anl_process_child_info" :
                     atom_eq(head, "process.child_wait") ? "anl_process_child_wait" :
                     atom_eq(head, "process.kill_pid") ? "anl_process_kill_pid" :
                                                         "anl_process_signal_set";
    char *r=new_val(f);
    em(f, "  %s = call i64 @%s(i64 %s, i64 %s)", r, fn, v1, v2);
    b->need_process = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "process.child_close_io")) {
    if (len != 3) return bfail(b, op, "process.child_close_io takes handle and stream");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL))
      return false;
    if (!ensure_process_decls(b)) return false;
    char *r=new_val(f),*ok=new_val(f);
    em(f, "  %s = call i32 @anl_process_child_close_io(i64 %s, i64 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", ok, r);
    b->need_process = true; *ot="i1"; *ov=ok; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "process.child_free")) {
    if (len != 2) return bfail(b, op, "process.child_free takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    char *r=new_val(f),*ok=new_val(f);
    em(f, "  %s = call i32 @anl_process_child_free(i64 %s)", r, v1);
    em(f, "  %s = icmp ne i32 %s, 0", ok, r);
    b->need_process = true; *ot="i1"; *ov=ok; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "process.child_write")) {
    if (len != 4) return bfail(b, op, "process.child_write takes handle, data, timeout_ms");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_process_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v2);
    em(f, "  %s = call i64 @anl_process_child_write(i64 %s, ptr %s, i64 %s, i64 %s)",
       r, v1, dp, dl, v3);
    b->need_process = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "bit.popcount_u32") || atom_eq(head, "bit.clz_u32") || atom_eq(head, "bit.ctz_u32") ||
      atom_eq(head, "bit.popcount_u64") || atom_eq(head, "bit.clz_u64") || atom_eq(head, "bit.ctz_u64")) {
    if (len != 2) return bfail(b, op, "bit intrinsic takes one operand");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    char *r=new_val(f);
    const char *fn = atom_eq(head, "bit.popcount_u32") ? "anl_bit_popcount32" :
                     atom_eq(head, "bit.clz_u32") ? "anl_bit_clz32" :
                     atom_eq(head, "bit.ctz_u32") ? "anl_bit_ctz32" :
                     atom_eq(head, "bit.popcount_u64") ? "anl_bit_popcount64" :
                     atom_eq(head, "bit.clz_u64") ? "anl_bit_clz64" : "anl_bit_ctz64";
    const bool w64 = atom_eq(head, "bit.popcount_u64") || atom_eq(head, "bit.clz_u64") || atom_eq(head, "bit.ctz_u64");
    em(f, "  %s = call %s @%s(%s %s)", r, w64 ? "i64" : "i32", fn, w64 ? "i64" : "i32", v);
    b->need_bit_ops = true;
    *ot = w64 ? "i64" : "i32"; *ov = r; *oct = btype_atom(w64 ? "u64" : "u32"); return true;
  }
  if (atom_eq(head, "coro.new")) {
    if (len != 3) return bfail(b, op, "coro.new takes state and slots");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *s64=new_val(f),*hp=new_val(f),*r=new_val(f);
    em(f, "  %s = zext i32 %s to i64", s64, v2);
    em(f, "  %s = call ptr @anl_coro_new(i64 %s, i64 %s)", hp, v1, s64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "coro.new_typed")) {
    if (len != 4) return bfail(b, op, "coro.new_typed takes state, slots and type descriptor");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*s64=new_val(f),*hp=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v3);
    em(f, "  %s = zext i32 %s to i64", s64, v2);
    em(f, "  %s = call ptr @anl_coro_new_typed(i64 %s, i64 %s, ptr %s, i64 %s)",
       hp, v1, s64, dp, dl);
    em(f, "  %s = ptrtoint ptr %s to i64", r, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "coro.free")) {
    if (len != 2) return bfail(b, op, "coro.free takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  call void @anl_coro_free(ptr %s)", hp);
    b->need_json = true; return true;
  }
  if (atom_eq(head, "coro.state") || atom_eq(head, "coro.done")) {
    if (len != 2) return bfail(b, op, "coro query takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    if (atom_eq(head, "coro.state")) {
      em(f, "  %s = call i64 @anl_coro_get_state(ptr %s)", r, hp);
      b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
    }
    em(f, "  %s = call i64 @anl_coro_get_done(ptr %s)", r, hp);
    char *c=new_val(f); em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "coro.set_state") || atom_eq(head, "coro.set_done")) {
    if (len != 3) return bfail(b, op, "coro setter takes handle and value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    if (atom_eq(head, "coro.set_state")) em(f, "  call void @anl_coro_set_state(ptr %s, i64 %s)", hp, v2);
    else { char *z=new_val(f); em(f, "  %s = zext i1 %s to i64", z, v2); em(f, "  call void @anl_coro_set_done(ptr %s, i64 %s)", hp, z); }
    b->need_json = true; return true;
  }
  if (atom_eq(head, "coro.slot_get") || atom_eq(head, "coro.slot_set")) {
    const bool setop = atom_eq(head, "coro.slot_set");
    if (len != (setop ? 4u : 3u)) return bfail(b, op, "invalid coro slot op");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (setop && !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*i64v=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = zext i32 %s to i64", i64v, v2);
    if (setop) {
      em(f, "  %s = call i64 @anl_coro_slot_set(ptr %s, i64 %s, i64 %s)", r, hp, i64v, v3);
      char *c=new_val(f); em(f, "  %s = icmp ne i64 %s, 0", c, r);
      b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
    }
    em(f, "  %s = call i64 @anl_coro_slot_get(ptr %s, i64 %s)", r, hp, i64v);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "coro.slot_get_typed") || atom_eq(head, "coro.slot_set_typed")) {
    const bool setop = atom_eq(head, "coro.slot_set_typed");
    if (len != (setop ? 5u : 4u) || !is_atom(it[3]))
      return bfail(b, op, "invalid coro typed slot op");
    const bool string_slot = atom_eq(it[3], "string");
    int code = coro_type_code_ll(it[3]);
    if (code < 0) return bfail(b, it[3], "coro typed slots require a Copy scalar type");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (setop && !resolve_operand(f,it[4],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*i64v=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = zext i32 %s to i64", i64v, v2);
    if (string_slot) {
      if (setop) {
        if (strcmp(t3, "{ ptr, i64 }") != 0)
          return bfail(b, it[4], "coro.slot_set_typed value type mismatch");
        char *dp=new_val(f),*dl=new_val(f),*r=new_val(f),*c=new_val(f);
        em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v3);
        em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v3);
        em(f, "  %s = call i64 @anl_coro_slot_set_string(ptr %s, i64 %s, ptr %s, i64 %s)",
           r, hp, i64v, dp, dl);
        em(f, "  %s = icmp ne i64 %s, 0", c, r);
        b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
      }
      char *r=new_val(f);
      em(f, "  %s = call { ptr, i64 } @anl_coro_slot_get_string(ptr %s, i64 %s)",
         r, hp, i64v);
      b->need_json = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
    }
    char *slt = lltype(b, it[3]);
    if (slt == NULL) return false;
    if (setop) {
      char *ext = v3;
      if (atom_eq(it[3], "f32")) {
        /* Transport IEEE-754 bits verbatim: float <-> i32 <-> i64. */
        char *b32 = new_val(f);
        em(f, "  %s = bitcast float %s to i32", b32, v3);
        ext = new_val(f);
        em(f, "  %s = zext i32 %s to i64", ext, b32);
      } else if (atom_eq(it[3], "f64")) {
        ext = new_val(f);
        em(f, "  %s = bitcast double %s to i64", ext, v3);
      } else if (strcmp(slt, "i64") != 0) {
        ext = new_val(f);
        em(f, "  %s = zext %s %s to i64", ext, slt, v3);
      }
      char *r=new_val(f);
      em(f, "  %s = call i64 @anl_coro_slot_set_typed(ptr %s, i64 %s, i64 %d, i64 %s)",
         r, hp, i64v, code, ext);
      char *c=new_val(f); em(f, "  %s = icmp ne i64 %s, 0", c, r);
      b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
    }
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_coro_slot_get_typed(ptr %s, i64 %s, i64 %d)",
       r, hp, i64v, code);
    if (atom_eq(it[3], "bool")) {
      char *c=new_val(f); em(f, "  %s = icmp ne i64 %s, 0", c, r);
      b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
    }
    if (atom_eq(it[3], "f32")) {
      char *tr=new_val(f), *bc=new_val(f);
      em(f, "  %s = trunc i64 %s to i32", tr, r);
      em(f, "  %s = bitcast i32 %s to float", bc, tr);
      b->need_json = true; *ot="float"; *ov=bc; *oct=it[3]; return true;
    }
    if (atom_eq(it[3], "f64")) {
      char *bc=new_val(f);
      em(f, "  %s = bitcast i64 %s to double", bc, r);
      b->need_json = true; *ot="double"; *ov=bc; *oct=it[3]; return true;
    }
    if (strcmp(slt, "i64") != 0) {
      char *tr=new_val(f);
      em(f, "  %s = trunc i64 %s to %s", tr, r, slt);
      b->need_json = true; *ot=slt; *ov=tr; *oct=it[3]; return true;
    }
    b->need_json = true; *ot="i64"; *ov=r; *oct=it[3]; return true;
  }
  if (atom_eq(head, "coro.slot_type") || atom_eq(head, "coro.slot_width") ||
      atom_eq(head, "coro.slot_align") || atom_eq(head, "coro.slot_offset")) {
    if (len != 3) return bfail(b, op, "coro slot layout query takes handle and index");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    const char *fn = atom_eq(head, "coro.slot_type") ? "anl_coro_slot_type" :
                     atom_eq(head, "coro.slot_width") ? "anl_coro_slot_width" :
                     atom_eq(head, "coro.slot_align") ? "anl_coro_slot_align" :
                                                        "anl_coro_slot_offset";
    char *hp=new_val(f),*i64v=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = zext i32 %s to i64", i64v, v2);
    em(f, "  %s = call i64 @%s(ptr %s, i64 %s)", r, fn, hp, i64v);
    b->need_json = true;
    if (atom_eq(head, "coro.slot_offset")) {
      *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
    }
    char *tr=new_val(f);
    em(f, "  %s = trunc i64 %s to i32", tr, r);
    *ot="i32"; *ov=tr; *oct=btype_atom("u32"); return true;
  }
  if (atom_eq(head, "coro.data_offset") || atom_eq(head, "coro.data_size")) {
    if (len != 2) return bfail(b, op, "coro handle layout query takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    const char *fn = atom_eq(head, "coro.data_offset") ? "anl_coro_data_offset"
                                                        : "anl_coro_data_size";
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call i64 @%s(ptr %s)", r, fn, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "sync.atomic_new_u64") || atom_eq(head, "sync.atomic_new_u32")) {
    const bool u64 = atom_eq(head, "sync.atomic_new_u64");
    if (len != 2) return bfail(b, op, "sync.atomic_new takes initial value");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_sync_atomic_new_%s(%s %s)", r, u64 ? "u64" : "u32", u64 ? "i64" : "i32", v1);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "sync.atomic_free")) {
    if (len != 2) return bfail(b, op, "sync.atomic_free takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = call i32 @anl_sync_atomic_free(i64 %s)", r, v1);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "sync.atomic_load_u64") || atom_eq(head, "sync.atomic_load_u32")) {
    const bool u64 = atom_eq(head, "sync.atomic_load_u64");
    if (len != 3) return bfail(b, op, "sync.atomic_load takes handle and ordering");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call %s @anl_sync_atomic_load_%s(i64 %s, i32 %s)", r, u64 ? "i64" : "i32", u64 ? "u64" : "u32", v1, v2);
    b->need_json = true; *ot = u64 ? "i64" : "i32"; *ov=r; *oct = btype_atom(u64 ? "u64" : "u32"); return true;
  }
  if (atom_eq(head, "sync.atomic_store_u64") || atom_eq(head, "sync.atomic_store_u32") ||
      atom_eq(head, "sync.atomic_add_u64") || atom_eq(head, "sync.atomic_add_u32") ||
      atom_eq(head, "sync.atomic_sub_u64") || atom_eq(head, "sync.atomic_sub_u32")) {
    const bool u64 = atom_eq(head, "sync.atomic_store_u64") || atom_eq(head, "sync.atomic_add_u64") ||
                     atom_eq(head, "sync.atomic_sub_u64");
    const char *opname = (atom_eq(head, "sync.atomic_store_u64") || atom_eq(head, "sync.atomic_store_u32")) ? "store" :
                         (atom_eq(head, "sync.atomic_add_u64") || atom_eq(head, "sync.atomic_add_u32")) ? "add" : "sub";
    if (len != 4) return bfail(b, op, "sync atomic update takes handle, value and ordering");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f);
    if (atom_eq(head, "sync.atomic_store_u64") || atom_eq(head, "sync.atomic_store_u32")) {
      em(f, "  %s = call i32 @anl_sync_atomic_store_%s(i64 %s, %s %s, i32 %s)", r, u64 ? "u64" : "u32", v1,
         u64 ? "i64" : "i32", v2, v3);
      char *c=new_val(f); em(f, "  %s = icmp ne i32 %s, 0", c, r);
      b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
    }
    em(f, "  %s = call %s @anl_sync_atomic_%s_%s(i64 %s, %s %s, i32 %s)", r, u64 ? "i64" : "i32", opname,
       u64 ? "u64" : "u32", v1, u64 ? "i64" : "i32", v2, v3);
    b->need_json = true; *ot = u64 ? "i64" : "i32"; *ov=r; *oct = btype_atom(u64 ? "u64" : "u32"); return true;
  }
  if (atom_eq(head, "sync.atomic_cas_u64") || atom_eq(head, "sync.atomic_cas_u32")) {
    const bool u64 = atom_eq(head, "sync.atomic_cas_u64");
    if (len != 5) return bfail(b, op, "sync.atomic_cas takes handle, expected, desired and ordering");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = call i32 @anl_sync_atomic_cas_%s(i64 %s, %s %s, %s %s, i32 %s)", r,
       u64 ? "u64" : "u32", v1, u64 ? "i64" : "i32", v2, u64 ? "i64" : "i32", v3, v4);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "sync.mutex_new") || atom_eq(head, "sync.condvar_new")) {
    if (len != 1) return bfail(b, op, "sync mutex/condvar new takes no operands");
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_sync_%s()", r, atom_eq(head, "sync.mutex_new") ? "mutex_new" : "condvar_new");
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "sync.mutex_free") || atom_eq(head, "sync.mutex_lock") ||
      atom_eq(head, "sync.mutex_try_lock") || atom_eq(head, "sync.mutex_unlock") ||
      atom_eq(head, "sync.condvar_free") || atom_eq(head, "sync.condvar_signal") ||
      atom_eq(head, "sync.condvar_broadcast")) {
    if (len != 2) return bfail(b, op, "sync handle op takes one handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    const char *fn = atom_eq(head, "sync.mutex_free") ? "anl_sync_mutex_free" :
                     atom_eq(head, "sync.mutex_lock") ? "anl_sync_mutex_lock" :
                     atom_eq(head, "sync.mutex_try_lock") ? "anl_sync_mutex_try_lock" :
                     atom_eq(head, "sync.mutex_unlock") ? "anl_sync_mutex_unlock" :
                     atom_eq(head, "sync.condvar_free") ? "anl_sync_condvar_free" :
                     atom_eq(head, "sync.condvar_signal") ? "anl_sync_condvar_signal" : "anl_sync_condvar_broadcast";
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = call i32 @%s(i64 %s)", r, fn, v1);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "sync.condvar_wait")) {
    if (len != 3) return bfail(b, op, "sync.condvar_wait takes condvar and mutex");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = call i32 @anl_sync_condvar_wait(i64 %s, i64 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "sync.thread_id")) {
    if (len != 1) return bfail(b, op, "sync.thread_id takes no operands");
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_sync_thread_id()", r);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "sync.tls_get")) {
    if (len != 2) return bfail(b, op, "sync.tls_get takes slot");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_sync_tls_get(i32 %s)", r, v1);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "sync.tls_set")) {
    if (len != 3) return bfail(b, op, "sync.tls_set takes slot and value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_sync_decls(b)) return false;
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = call i32 @anl_sync_tls_set(i32 %s, i64 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "thread.spawn")) {
    if (len != 3) return bfail(b, op, "thread.spawn takes a function value and u64");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (strcmp(t1, "ptr") != 0) return bfail(b, op, "thread.spawn requires a function value");
    if (strcmp(t2, "i64") != 0) return bfail(b, op, "thread.spawn argument requires u64");
    if (!ensure_thread_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_thread_spawn(ptr %s, i64 %s)", r, v1, v2);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "thread.join")) {
    if (len != 2) return bfail(b, op, "thread.join takes one handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (strcmp(t1, "i64") != 0) return bfail(b, op, "thread.join handle requires i64");
    if (!ensure_thread_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_thread_join(i64 %s)", r, v1);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "async.timer_new")) {
    if (len != 3) return bfail(b, op, "async.timer_new takes delay and interval");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *rh=new_val(f),*r=new_val(f);
    em(f, "  %s = call ptr @anl_timer_new(i64 %s, i64 %s)", rh, v1, v2);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "async.timer_read")) {
    if (len != 2) return bfail(b, op, "async.timer_read takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call i64 @anl_timer_read(ptr %s)", r, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "async.timer_fd")) {
    if (len != 2) return bfail(b, op, "async.timer_fd takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call i64 @anl_timer_handle_fd(ptr %s)", r, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "async.timer_close")) {
    if (len != 2) return bfail(b, op, "async.timer_close takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  call void @anl_timer_close(ptr %s)", hp);
    b->need_json = true; return true;
  }
  if (atom_eq(head, "async.new")) {
    if (len != 1) return bfail(b, op, "async.new takes no args");
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = call ptr @anl_async_new()", hp);
    em(f, "  %s = ptrtoint ptr %s to i64", r, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "async.add")) {
    if (len != 4) return bfail(b, op, "async.add takes loop, handle, events");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) || !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *lp=new_val(f),*hp=new_val(f),*e64=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", lp, v1);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v2);
    em(f, "  %s = zext i32 %s to i64", e64, v3);
    em(f, "  %s = call i64 @anl_async_add(ptr %s, ptr %s, i64 %s)", r, lp, hp, e64);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "async.remove")) {
    if (len != 3) return bfail(b, op, "async.remove takes loop and handle");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *lp=new_val(f),*hp=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", lp, v1);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v2);
    em(f, "  %s = call i64 @anl_async_remove(ptr %s, ptr %s)", r, lp, hp);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "async.wait") || atom_eq(head, "async.ready_handle") || atom_eq(head, "async.ready_events")) {
    if (len != 3) return bfail(b, op, "async op takes loop and i64");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *lp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", lp, v1);
    if (atom_eq(head, "async.wait")) em(f, "  %s = call i64 @anl_async_wait(ptr %s, i64 %s)", r, lp, v2);
    else em(f, "  %s = call i64 @anl_async_ready_%s(ptr %s, i64 %s)", r, atom_eq(head, "async.ready_handle") ? "handle" : "events", lp, v2);
    if (atom_eq(head, "async.ready_events")) {
      char *r32=new_val(f); em(f, "  %s = trunc i64 %s to i32", r32, r);
      b->need_json = true; *ot="i32"; *ov=r32; *oct=btype_atom("u32"); return true;
    }
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "async.close")) {
    if (len != 2) return bfail(b, op, "async.close takes loop");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *lp=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", lp, v1);
    em(f, "  call void @anl_async_close(ptr %s)", lp);
    b->need_json = true; return true;
  }
  if (atom_eq(head, "async.wake_new")) {
    if (len != 2) return bfail(b, op, "async.wake_new takes loop");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *lp=new_val(f),*wp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", lp, v1);
    em(f, "  %s = call ptr @anl_async_wake_new(ptr %s)", wp, lp);
    em(f, "  %s = ptrtoint ptr %s to i64", r, wp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "async.wake") || atom_eq(head, "async.stop") ||
      atom_eq(head, "async.stopped") || atom_eq(head, "async.wake_close")) {
    if (len != 2) return bfail(b, op, "async wake op takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *wp=new_val(f),*r=new_val(f),*c=new_val(f);
    const char *fn = atom_eq(head,"async.wake") ? "anl_async_wake" :
                     atom_eq(head,"async.stop") ? "anl_async_stop" :
                     atom_eq(head,"async.stopped") ? "anl_async_stopped" : "anl_async_wake_close";
    em(f, "  %s = inttoptr i64 %s to ptr", wp, v1);
    em(f, "  %s = call i64 @%s(ptr %s)", r, fn, wp);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "file.chmod")) {
    if (len != 3) return bfail(b, op, "file.chmod takes path and mode");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *pp=new_val(f),*pl=new_val(f),*m64=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = zext i32 %s to i64", m64, v2);
    em(f, "  %s = call i64 @anl_fs_chmod(ptr %s, i64 %s, i64 %s)", r, pp, pl, m64);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "file.symlink")) {
    if (len != 3) return bfail(b, op, "file.symlink takes target and link path");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *tp=new_val(f),*tl=new_val(f),*lp=new_val(f),*ll=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", tp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", tl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", lp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ll, v2);
    em(f, "  %s = call i64 @anl_fs_symlink(ptr %s, i64 %s, ptr %s, i64 %s)", r, tp, tl, lp, ll);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "file.walk_or")) {
    if (len != 5) return bfail(b, op, "file.walk_or takes root, depth, entries, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*d64=new_val(f),*e64=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = zext i32 %s to i64", d64, v2);
    em(f, "  %s = zext i32 %s to i64", e64, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v4);
    em(f, "  %s = call { ptr, i64 } @anl_file_walk_string(ptr %s, i64 %s, i64 %s, i64 %s, ptr %s, i64 %s)", r, pp, pl, d64, e64, fp, fl);
    b->need_json = true; b->need_fs = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "file.kind") || atom_eq(head, "file.mtime") || atom_eq(head, "file.mode")) {
    if (len != 2) return bfail(b, op, "file metadata op takes path");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    const char *fn = atom_eq(head, "file.kind") ? "anl_fs_kind" : atom_eq(head, "file.mtime") ? "anl_fs_mtime" : "anl_fs_mode";
    em(f, "  %s = call i64 @%s(ptr %s, i64 %s)", r, fn, pp, pl);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "file.list_dir_or") || atom_eq(head, "file.realpath_or")) {
    if (len != 3) return bfail(b, op, "file path query takes path and fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v2);
    em(f, "  %s = call { ptr, i64 } @%s(ptr %s, i64 %s, ptr %s, i64 %s)", r,
       atom_eq(head, "file.list_dir_or") ? "anl_file_list_dir_string" : "anl_file_realpath_string", pp, pl, fp, fl);
    b->need_json = true; b->need_fs = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "net.udp_bind")) {
    if (len != 3) return bfail(b, op, "net.udp_bind takes host and port");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*hl=new_val(f),*p64=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v1);
    em(f, "  %s = zext i32 %s to i64", p64, v2);
    em(f, "  %s = call ptr @anl_net_udp_bind(ptr %s, i64 %s, i64 %s)", rh, hp, hl, p64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.udp_send_last")) {
    if (len != 4) return bfail(b, op, "net.udp_send_last takes handle, data, timeout");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) || !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v2);
    em(f, "  %s = call i64 @anl_net_udp_send_last(ptr %s, ptr %s, i64 %s)", r, hp, dp, dl);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.udp_recvfrom_or")) {
    if (len != 5) return bfail(b, op, "net.udp_recvfrom_or takes handle, max_len, timeout, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v4);
    em(f, "  %s = call { ptr, i64 } @anl_net_udp_recvfrom_string(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)", r, hp, v2, v3, fp, fl);
    b->need_json = true; b->need_net = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "net.udp_connect")) {
    if (len != 3) return bfail(b, op, "net.udp_connect takes host and port");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*hl=new_val(f),*p64=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v1);
    em(f, "  %s = zext i32 %s to i64", p64, v2);
    em(f, "  %s = call ptr @anl_net_udp_connect(ptr %s, i64 %s, i64 %s)", rh, hp, hl, p64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.resolve_or")) {
    if (len != 3) return bfail(b, op, "net.resolve_or takes host and fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*hl=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v2);
    em(f, "  %s = call { ptr, i64 } @anl_net_resolve_string(ptr %s, i64 %s, ptr %s, i64 %s)", r, hp, hl, fp, fl);
    b->need_json = true; b->need_net = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "net.unix_listen")) {
    if (len != 3) return bfail(b, op, "net.unix_listen takes path and backlog");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*b64=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = zext i32 %s to i64", b64, v2);
    em(f, "  %s = call ptr @anl_net_unix_listen(ptr %s, i64 %s, i64 %s)", rh, pp, pl, b64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.unix_connect")) {
    if (len != 3) return bfail(b, op, "net.unix_connect takes path and timeout");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*to64=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = add i64 %s, 0", to64, v2);
    em(f, "  %s = call ptr @anl_net_unix_connect(ptr %s, i64 %s, i64 %s)", rh, pp, pl, to64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.unix_accept")) {
    if (len != 3) return bfail(b, op, "net.unix_accept takes handle and timeout");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*to64=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = add i64 %s, 0", to64, v2);
    em(f, "  %s = call ptr @anl_net_unix_accept(ptr %s, i64 %s)", rh, hp, to64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.unix_dgram_bind") || atom_eq(head, "net.unix_dgram_connect")) {
    const bool bind_op = atom_eq(head, "net.unix_dgram_bind");
    if (len != 2) return bfail(b, op, "net unix dgram endpoint op takes path");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = call ptr @%s(ptr %s, i64 %s)", rh, bind_op ? "anl_net_unix_dgram_bind" : "anl_net_unix_dgram_connect", pp, pl);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.unix_dgram_send_to")) {
    if (len != 5) return bfail(b, op, "net.unix_dgram_send_to takes handle, path, data, timeout");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*pp=new_val(f),*pl=new_val(f),*dp=new_val(f),*dl=new_val(f),*to64=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v3);
    em(f, "  %s = add i64 %s, 0", to64, v4);
    em(f, "  %s = call i64 @anl_net_unix_dgram_send_to(ptr %s, ptr %s, i64 %s, ptr %s, i64 %s, i64 %s)",
       r, hp, pp, pl, dp, dl, to64);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.listen")) {
    if (len != 6) return bfail(b, op, "tls.listen takes host, port, backlog, cert, key");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL,*t5=NULL,*v5=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL) ||
        !resolve_operand(f,it[5],&t5,&v5,NULL)) return false;
    char *hp=new_val(f),*hl=new_val(f),*p64=new_val(f),*b64=new_val(f),*cp=new_val(f),*cl=new_val(f),*kp=new_val(f),*kl=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v1);
    em(f, "  %s = zext i32 %s to i64", p64, v2);
    em(f, "  %s = zext i32 %s to i64", b64, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", kp, v5);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", kl, v5);
    em(f, "  %s = call ptr @anl_tls_listen(ptr %s, i64 %s, i64 %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)", rh, hp, hl, p64, b64, cp, cl, kp, kl);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.accept")) {
    if (len != 3) return bfail(b, op, "tls.accept takes listener and timeout");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *hp=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call ptr @anl_tls_accept(ptr %s, i64 %s)", rh, hp, v2);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "str.parse_f64_or")) {
    if (len != 3) return bfail(b, op, "str.parse_f64_or takes string and fallback");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *sp=new_val(f),*sl=new_val(f),*outp=new_val(f),*rc=new_val(f),*ok=new_val(f),*dv=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, v1);
    em(f, "  %s = alloca double", outp);
    em(f, "  %s = call i64 @anl_parse_f64(ptr %s, i64 %s, ptr %s)", rc, sp, sl, outp);
    em(f, "  %s = icmp ne i64 %s, 0", ok, rc);
    em(f, "  %s = load double, ptr %s", dv, outp);
    em(f, "  %s = select i1 %s, double %s, double %s", r, ok, dv, v2);
    b->need_json = true; *ot="double"; *ov=r; *oct=btype_atom("f64"); return true;
  }
  if (atom_eq(head, "time.utc_part")) {
    if (len != 3) return bfail(b, op, "time.utc_part takes unix seconds and part id");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *p64=new_val(f),*r=new_val(f);
    em(f, "  %s = zext i32 %s to i64", p64, v2);
    em(f, "  %s = call i64 @anl_time_utc_part(i64 %s, i64 %s)", r, v1, p64);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "time.iso8601_utc_or")) {
    if (len != 3) return bfail(b, op, "time.iso8601_utc_or takes unix seconds and fallback");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v2);
    em(f, "  %s = call { ptr, i64 } @anl_time_iso8601_string(i64 %s, ptr %s, i64 %s)", r, v1, fp, fl);
    b->need_json = true; b->need_net = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "tls.connect")) {
    if (len != 6) return bfail(b, op, "tls.connect takes host, port, timeout, ca_file, verify");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL,*t5=NULL,*v5=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL) ||
        !resolve_operand(f,it[5],&t5,&v5,NULL)) return false;
    char *hp=new_val(f),*hl=new_val(f),*p64=new_val(f),*cp=new_val(f),*cl=new_val(f),*v64=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v1);
    em(f, "  %s = zext i32 %s to i64", p64, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v4);
    em(f, "  %s = zext i1 %s to i64", v64, v5);
    em(f, "  %s = call ptr @anl_tls_connect(ptr %s, i64 %s, i64 %s, i64 %s, ptr %s, i64 %s, i64 %s)", rh, hp, hl, p64, v3, cp, cl, v64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.send")) {
    if (len != 4) return bfail(b, op, "tls.send takes handle, data, timeout");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    char *hp=new_val(f),*dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v2);
    em(f, "  %s = call i64 @anl_tls_send(ptr %s, ptr %s, i64 %s, i64 %s)", r, hp, dp, dl, v3);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.recv_or")) {
    if (len != 5) return bfail(b, op, "tls.recv_or takes handle, max_len, timeout, fallback");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    char *hp=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v4);
    em(f, "  %s = call { ptr, i64 } @anl_tls_recv_string(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)", r, hp, v2, v3, fp, fl);
    b->need_json = true; b->need_net = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "tls.close")) {
    if (len != 2) return bfail(b, op, "tls.close takes handle");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    char *hp=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  call void @anl_tls_close(ptr %s)", hp);
    b->need_json = true; return true;
  }
  if (atom_eq(head, "tls.connect_ex")) {
    if (len != 7) return bfail(b, op, "tls.connect_ex takes host, port, timeout, ca_file, verify, alpn");
    if (!ensure_json_decls(b)) return false;
    char *t[6]={0},*v[6]={0};
    for (size_t i = 0; i < 6; ++i)
      if (!resolve_operand(f,it[i+1],&t[i],&v[i],NULL)) return false;
    char *hp=new_val(f),*hl=new_val(f),*p64=new_val(f),*cp=new_val(f),*cl=new_val(f),
         *v64=new_val(f),*ap=new_val(f),*al=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v[0]);
    em(f, "  %s = zext i32 %s to i64", p64, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v[3]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v[3]);
    em(f, "  %s = zext i1 %s to i64", v64, v[4]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ap, v[5]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, v[5]);
    em(f, "  %s = call ptr @anl_tls_connect_alpn(ptr %s, i64 %s, i64 %s, i64 %s, ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)",
       rh, hp, hl, p64, v[2], cp, cl, v64, ap, al);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.listen_alpn")) {
    if (len != 7) return bfail(b, op, "tls.listen_alpn takes host, port, backlog, cert, key, alpn");
    if (!ensure_json_decls(b)) return false;
    char *t[6]={0},*v[6]={0};
    for (size_t i = 0; i < 6; ++i)
      if (!resolve_operand(f,it[i+1],&t[i],&v[i],NULL)) return false;
    char *hp=new_val(f),*hl=new_val(f),*p64=new_val(f),*b64=new_val(f),
         *cp=new_val(f),*cl=new_val(f),*kp=new_val(f),*kl=new_val(f),
         *ap=new_val(f),*al=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v[0]);
    em(f, "  %s = zext i32 %s to i64", p64, v[1]);
    em(f, "  %s = zext i32 %s to i64", b64, v[2]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v[3]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v[3]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", kp, v[4]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", kl, v[4]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ap, v[5]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, v[5]);
    em(f, "  %s = call ptr @anl_tls_listen_alpn(ptr %s, i64 %s, i64 %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       rh, hp, hl, p64, b64, cp, cl, kp, kl, ap, al);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.query_string")) {
    if (len != 5) return bfail(b, op, "tls.query_string takes handle, kind, field, fallback");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    char *hp=new_val(f),*k64=new_val(f),*f64=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = zext i32 %s to i64", k64, v2);
    em(f, "  %s = zext i32 %s to i64", f64, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v4);
    em(f, "  %s = call { ptr, i64 } @anl_tls_query_string_helper(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)",
       r, hp, k64, f64, fp, fl);
    b->need_json = true; b->need_net = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "tls.query_int")) {
    if (len != 5) return bfail(b, op, "tls.query_int takes handle, kind, field, fallback");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    char *hp=new_val(f),*k64=new_val(f),*f64=new_val(f),*outp=new_val(f),*rc=new_val(f),
         *ok=new_val(f),*got=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = zext i32 %s to i64", k64, v2);
    em(f, "  %s = zext i32 %s to i64", f64, v3);
    em(f, "  %s = alloca i64", outp);
    em(f, "  %s = call i64 @anl_tls_query_int(ptr %s, i64 %s, i64 %s, ptr %s)", rc, hp, k64, f64, outp);
    em(f, "  %s = icmp ne i64 %s, 0", ok, rc);
    em(f, "  %s = load i64, ptr %s", got, outp);
    em(f, "  %s = select i1 %s, i64 %s, i64 %s", r, ok, got, v4);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.x509_parse")) {
    if (len != 3) return bfail(b, op, "tls.x509_parse takes data and format");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *dp=new_val(f),*dl=new_val(f),*f64=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v1);
    em(f, "  %s = zext i32 %s to i64", f64, v2);
    em(f, "  %s = call ptr @anl_tls_x509_parse(ptr %s, i64 %s, i64 %s)", rh, dp, dl, f64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.x509_free")) {
    if (len != 2) return bfail(b, op, "tls.x509_free takes handle");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    char *hp=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  call void @anl_tls_x509_free(ptr %s)", hp);
    b->need_json = true; return true;
  }
  if (atom_eq(head, "tls.x509_verify")) {
    if (len != 7) return bfail(b, op, "tls.x509_verify takes leaf, leaf_fmt, ca, ca_fmt, hostname, unix_time");
    if (!ensure_json_decls(b)) return false;
    char *t[6]={0},*v[6]={0};
    for (size_t i = 0; i < 6; ++i)
      if (!resolve_operand(f,it[i+1],&t[i],&v[i],NULL)) return false;
    char *lp=new_val(f),*ll=new_val(f),*lfmt=new_val(f),*cp=new_val(f),*cl=new_val(f),
         *cfmt=new_val(f),*hp=new_val(f),*hl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", lp, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ll, v[0]);
    em(f, "  %s = zext i32 %s to i64", lfmt, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v[2]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v[2]);
    em(f, "  %s = zext i32 %s to i64", cfmt, v[3]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v[4]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v[4]);
    em(f, "  %s = call i64 @anl_tls_x509_verify(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s, i64 %s, ptr %s, i64 %s, i64 %s)",
       r, lp, ll, lfmt, cp, cl, cfmt, hp, hl, v[5]);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.last_error")) {
    if (len != 1) return bfail(b, op, "tls.last_error takes no arguments");
    if (!ensure_json_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_tls_last_error()", r);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.connect_session")) {
    if (len != 8) return bfail(b, op, "tls.connect_session takes host, port, timeout, ca_file, verify, alpn, ticket");
    if (!ensure_json_decls(b)) return false;
    char *t[7]={0},*v[7]={0};
    for (size_t i = 0; i < 7; ++i)
      if (!resolve_operand(f,it[i+1],&t[i],&v[i],NULL)) return false;
    char *hp=new_val(f),*hl=new_val(f),*p64=new_val(f),*cp=new_val(f),*cl=new_val(f),
         *v64=new_val(f),*ap=new_val(f),*al=new_val(f),*tp=new_val(f),*tl=new_val(f),
         *rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v[0]);
    em(f, "  %s = zext i32 %s to i64", p64, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v[3]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v[3]);
    em(f, "  %s = zext i1 %s to i64", v64, v[4]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ap, v[5]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, v[5]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", tp, v[6]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", tl, v[6]);
    em(f, "  %s = call ptr @anl_tls_connect_session(ptr %s, i64 %s, i64 %s, i64 %s, ptr %s, i64 %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       rh, hp, hl, p64, v[2], cp, cl, v64, ap, al, tp, tl);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.client_new")) {
    if (len != 5) return bfail(b, op, "tls.client_new takes host, ca_file, verify, alpn");
    if (!ensure_json_decls(b)) return false;
    char *t[4]={0},*v[4]={0};
    for (size_t i = 0; i < 4; ++i)
      if (!resolve_operand(f,it[i+1],&t[i],&v[i],NULL)) return false;
    char *hp=new_val(f),*hl=new_val(f),*cp=new_val(f),*cl=new_val(f),
         *vf=new_val(f),*ap=new_val(f),*al=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v[1]);
    em(f, "  %s = zext i1 %s to i64", vf, v[2]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ap, v[3]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, v[3]);
    em(f, "  %s = call ptr @anl_tls_mem_client_new(ptr %s, i64 %s, ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)",
       rh, hp, hl, cp, cl, vf, ap, al);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.listen_add_sni") || atom_eq(head, "tls.server_ctx_add_sni")) {
    const char *fn = atom_eq(head, "tls.listen_add_sni") ? "@anl_tls_listen_add_sni"
                                                         : "@anl_tls_mem_server_ctx_add_sni";
    if (len != 5) return bfail(b, op, "tls server add_sni takes handle, hostname, cert, key");
    if (!ensure_json_decls(b)) return false;
    char *t[4]={0},*v[4]={0};
    for (size_t i = 0; i < 4; ++i)
      if (!resolve_operand(f,it[i+1],&t[i],&v[i],NULL)) return false;
    char *hp=new_val(f),*hnp=new_val(f),*hnl=new_val(f),
         *cp=new_val(f),*cl=new_val(f),*kp=new_val(f),*kl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hnp, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hnl, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v[2]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v[2]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", kp, v[3]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", kl, v[3]);
    em(f, "  %s = call i64 %s(ptr %s, ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       r, fn, hp, hnp, hnl, cp, cl, kp, kl);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.listen_set_client_ca") || atom_eq(head, "tls.server_ctx_set_client_ca")) {
    const char *fn = atom_eq(head, "tls.listen_set_client_ca") ? "@anl_tls_listen_set_client_ca"
                                                                : "@anl_tls_mem_server_ctx_set_client_ca";
    if (len != 4) return bfail(b, op, "tls server set_client_ca takes handle, ca_file, require");
    if (!ensure_json_decls(b)) return false;
    char *t[3]={0},*v[3]={0};
    for (size_t i = 0; i < 3; ++i)
      if (!resolve_operand(f,it[i+1],&t[i],&v[i],NULL)) return false;
    char *hp=new_val(f),*cp=new_val(f),*cl=new_val(f),*rf=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v[1]);
    em(f, "  %s = zext i1 %s to i64", rf, v[2]);
    em(f, "  %s = call i64 %s(ptr %s, ptr %s, i64 %s, i64 %s)", r, fn, hp, cp, cl, rf);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.server_ctx_new")) {
    if (len != 4) return bfail(b, op, "tls.server_ctx_new takes cert, key, alpn");
    if (!ensure_json_decls(b)) return false;
    char *t[3]={0},*v[3]={0};
    for (size_t i = 0; i < 3; ++i)
      if (!resolve_operand(f,it[i+1],&t[i],&v[i],NULL)) return false;
    char *cp=new_val(f),*cl=new_val(f),*kp=new_val(f),*kl=new_val(f),
         *ap=new_val(f),*al=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", cp, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", cl, v[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", kp, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", kl, v[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ap, v[2]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, v[2]);
    em(f, "  %s = call ptr @anl_tls_mem_server_ctx_new(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       rh, cp, cl, kp, kl, ap, al);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.server_ctx_free")) {
    if (len != 2) return bfail(b, op, "tls.server_ctx_free takes server context");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    char *hp=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  call void @anl_tls_mem_server_ctx_free(ptr %s)", hp);
    b->need_json = true; return true;
  }
  if (atom_eq(head, "tls.server_new")) {
    if (len != 2) return bfail(b, op, "tls.server_new takes server context");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    char *hp=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call ptr @anl_tls_mem_server_new(ptr %s)", rh, hp);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.handshake_step") || atom_eq(head, "tls.read_step") ||
      atom_eq(head, "tls.write_step")) {
    const char *fn = atom_eq(head, "tls.handshake_step") ? "@anl_tls_mem_step" :
                     atom_eq(head, "tls.read_step") ? "@anl_tls_mem_read_step" :
                                                      "@anl_tls_mem_write_step";
    if (len != 3) return bfail(b, op, "tls step takes handle and string");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *hp=new_val(f),*dp=new_val(f),*dl=new_val(f),*outl=new_val(f),
         *buf=new_val(f),*olen=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v2);
    em(f, "  %s = alloca i64", outl);
    em(f, "  store i64 0, ptr %s", outl);
    em(f, "  %s = call ptr %s(ptr %s, ptr %s, i64 %s, ptr %s)", buf, fn, hp, dp, dl, outl);
    em(f, "  %s = load i64, ptr %s", olen, outl);
    em(f, "  %s = call { ptr, i64 } @anl_tls_buf_string(ptr %s, i64 %s)", r, buf, olen);
    b->need_json = true; b->need_net = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "tls.take_out") || atom_eq(head, "tls.session_ticket")) {
    const char *fn = atom_eq(head, "tls.take_out") ? "@anl_tls_mem_take_out"
                                                   : "@anl_tls_session_ticket";
    if (len != 2) return bfail(b, op, "tls string query takes handle");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    char *hp=new_val(f),*outl=new_val(f),*buf=new_val(f),*olen=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = alloca i64", outl);
    em(f, "  store i64 0, ptr %s", outl);
    em(f, "  %s = call ptr %s(ptr %s, ptr %s)", buf, fn, hp, outl);
    em(f, "  %s = load i64, ptr %s", olen, outl);
    em(f, "  %s = call { ptr, i64 } @anl_tls_buf_string(ptr %s, i64 %s)", r, buf, olen);
    b->need_json = true; b->need_net = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "tls.handshake_done") || atom_eq(head, "tls.deadline_remaining")) {
    const char *fn = atom_eq(head, "tls.handshake_done") ? "@anl_tls_mem_handshake_done"
                                                          : "@anl_tls_mem_deadline_remaining";
    if (len != 2) return bfail(b, op, "tls int query takes handle");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call i64 %s(ptr %s)", r, fn, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.set_deadline")) {
    if (len != 3) return bfail(b, op, "tls.set_deadline takes handle and timeout");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call i64 @anl_tls_mem_set_deadline(ptr %s, i64 %s)", r, hp, v2);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "tls.session_set")) {
    if (len != 3) return bfail(b, op, "tls.session_set takes handle and ticket");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *hp=new_val(f),*dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v2);
    em(f, "  %s = call i64 @anl_tls_session_set(ptr %s, ptr %s, i64 %s)", r, hp, dp, dl);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "math.sin") || atom_eq(head, "math.cos") || atom_eq(head, "math.tan") ||
      atom_eq(head, "math.exp") || atom_eq(head, "math.log") || atom_eq(head, "math.log10")) {
    if (len != 2) return bfail(b, op, "math op takes f64");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    const char *fn = atom_eq(head,"math.sin") ? "sin" : atom_eq(head,"math.cos") ? "cos" :
                     atom_eq(head,"math.tan") ? "tan" : atom_eq(head,"math.exp") ? "exp" :
                     atom_eq(head,"math.log") ? "log" : "log10";
    char decl[64];
    snprintf(decl, sizeof(decl), "declare double @%s(double)", fn);
    if (!ensure_plain_decl(b, fn, decl)) return false;
    char *r=new_val(f);
    em(f, "  %s = call double @%s(double %s)", r, fn, v1);
    *ot="double"; *ov=r; *oct=btype_atom("f64"); return true;
  }
  if (atom_eq(head, "math.atan2") || atom_eq(head, "math.pow")) {
    if (len != 3) return bfail(b, op, "math binary op takes two f64");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    const char *fn = atom_eq(head,"math.atan2") ? "atan2" : "pow";
    char decl[64];
    if (atom_eq(head,"math.atan2")) snprintf(decl, sizeof(decl), "declare double @atan2(double, double)");
    else snprintf(decl, sizeof(decl), "declare double @pow(double, double)");
    if (!ensure_plain_decl(b, fn, decl)) return false;
    char *r=new_val(f);
    em(f, "  %s = call double @%s(double %s, double %s)", r, fn, v1, v2);
    *ot="double"; *ov=r; *oct=btype_atom("f64"); return true;
  }
  if (atom_eq(head, "net.tcp_connect") || atom_eq(head, "net.tcp_listen")) {
    const bool listen = atom_eq(head, "net.tcp_listen");
    if (len != 4) return bfail(b, op, "net endpoint op takes 3 args");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) || !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*hl=new_val(f),*p64=new_val(f),*a64=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", hl, v1);
    em(f, "  %s = zext i32 %s to i64", p64, v2);
    if (listen) em(f, "  %s = zext i32 %s to i64", a64, v3);
    else em(f, "  %s = add i64 %s, 0", a64, v3);
    em(f, "  %s = call ptr @%s(ptr %s, i64 %s, i64 %s, i64 %s)", rh, listen ? "anl_net_tcp_listen" : "anl_net_tcp_connect", hp, hl, p64, a64);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.tcp_accept")) {
    if (len != 3) return bfail(b, op, "net.tcp_accept takes handle and timeout");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*rh=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call ptr @anl_net_tcp_accept(ptr %s, i64 %s)", rh, hp, v2);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.local_port")) {
    if (len != 2) return bfail(b, op, "net.local_port takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call i64 @anl_net_local_port(ptr %s)", r, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.fd")) {
    if (len != 2) return bfail(b, op, "net.fd takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call i64 @anl_net_handle_fd(ptr %s)", r, hp);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.wrap_fd")) {
    if (len != 2) return bfail(b, op, "net.wrap_fd takes fd");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *rh=new_val(f),*r=new_val(f);
    em(f, "  %s = call ptr @anl_net_wrap_fd(i64 %s)", rh, v1);
    em(f, "  %s = ptrtoint ptr %s to i64", r, rh);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.send")) {
    if (len != 4) return bfail(b, op, "net.send takes handle, data, timeout");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) || !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v2);
    em(f, "  %s = call i64 @anl_net_send(ptr %s, ptr %s, i64 %s, i64 %s)", r, hp, dp, dl, v3);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "net.recv_or")) {
    if (len != 5) return bfail(b, op, "net.recv_or takes handle, max_len, timeout, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) || !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v4);
    em(f, "  %s = call { ptr, i64 } @anl_net_recv_string(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)", r, hp, v2, v3, fp, fl);
    b->need_json = true; b->need_net = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "net.wait_read") || atom_eq(head, "net.wait_write")) {
    if (len != 3) return bfail(b, op, "net.wait takes handle and timeout");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = call i64 @anl_net_wait(ptr %s, i64 %s, i64 %s)", r, hp, v2, atom_eq(head, "net.wait_write") ? "1" : "0");
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "net.close")) {
    if (len != 2) return bfail(b, op, "net.close takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  call void @anl_net_close(ptr %s)", hp);
    b->need_json = true; return true;
  }
  if (atom_eq(head, "backend.name")) {
    if (len != 2) return bfail(b, op, "backend.name takes provider");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v);
    em(f, "  %s = call { ptr, i64 } @anl_backend_name_string(ptr %s, i64 %s)", r, pp, pl);
    b->need_json = true; b->need_backend = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "backend.is")) {
    if (len != 3) return bfail(b, op, "backend.is takes provider and name");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*np=new_val(f),*nl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", np, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", nl, v2);
    em(f, "  %s = call i64 @anl_backend_is(ptr %s, i64 %s, ptr %s, i64 %s)", r, pp, pl, np, nl);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "crypto.pbkdf2_sha256_hex_or")) {
    if (len != 6) return bfail(b, op, "crypto.pbkdf2_sha256_hex_or takes password, salt, iterations, out_len, fallback");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*pw=NULL,*t2=NULL,*st=NULL,*t3=NULL,*iv=NULL,*t4=NULL,*olen=NULL,*t5=NULL,*fb=NULL;
    if (!resolve_operand(f,it[1],&t1,&pw,NULL) || !resolve_operand(f,it[2],&t2,&st,NULL) ||
        !resolve_operand(f,it[3],&t3,&iv,NULL) || !resolve_operand(f,it[4],&t4,&olen,NULL) ||
        !resolve_operand(f,it[5],&t5,&fb,NULL)) return false;
    char *pwp=new_val(f),*pwl=new_val(f),*stp=new_val(f),*stl=new_val(f),*fbp=new_val(f),*fbl=new_val(f);
    char *it64=new_val(f),*o64=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pwp, pw);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pwl, pw);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", stp, st);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", stl, st);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fbp, fb);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fbl, fb);
    em(f, "  %s = zext i32 %s to i64", it64, iv);
    em(f, "  %s = zext i32 %s to i64", o64, olen);
    em(f, "  %s = call { ptr, i64 } @anl_crypto_pbkdf2_string(ptr %s, i64 %s, ptr %s, i64 %s, i64 %s, i64 %s, ptr %s, i64 %s)",
       r, pwp, pwl, stp, stl, it64, o64, fbp, fbl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.aes_gcm_encrypt_or") || atom_eq(head, "crypto.aes_gcm_decrypt_or")) {
    if (len != 6) return bfail(b, op, "crypto aead op takes key, nonce, data, aad, fallback");
    if (!ensure_json_decls(b)) return false;
    char *pp[5]; char *ll[5];
    for (size_t i = 0; i < 5; ++i) {
      char *tm=NULL,*vv=NULL;
      if (!resolve_operand(f,it[i+1],&tm,&vv,NULL)) return false;
      pp[i] = new_val(f); ll[i] = new_val(f);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp[i], vv);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ll[i], vv);
    }
    char *r=new_val(f);
    const char *fn = atom_eq(head, "crypto.aes_gcm_encrypt_or") ? "anl_crypto_aes_gcm_encrypt_string" : "anl_crypto_aes_gcm_decrypt_string";
    em(f, "  %s = call { ptr, i64 } @%s(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       r, fn, pp[0], ll[0], pp[1], ll[1], pp[2], ll[2], pp[3], ll[3], pp[4], ll[4]);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.sha512_hex_or") || atom_eq(head, "crypto.sha384_hex_or")) {
    if (len != 3) return bfail(b, op, "crypto digest op takes data and fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v2);
    em(f, "  %s = call { ptr, i64 } @%s(ptr %s, i64 %s, ptr %s, i64 %s)", r,
       atom_eq(head, "crypto.sha512_hex_or") ? "anl_crypto_sha512_string" : "anl_crypto_sha384_string", dp, dl, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.hmac_sha512_hex_or")) {
    if (len != 4) return bfail(b, op, "crypto hmac op takes key, message, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *kp=new_val(f),*kl=new_val(f),*mp=new_val(f),*ml=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", kp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", kl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", mp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ml, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v3);
    em(f, "  %s = call { ptr, i64 } @anl_crypto_hmac512_string(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)", r, kp, kl, mp, ml, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.sha256_hex_or")) {
    if (len != 3) return bfail(b, op, "crypto.sha256_hex_or takes data and fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v2);
    em(f, "  %s = call { ptr, i64 } @anl_crypto_sha256_string(ptr %s, i64 %s, ptr %s, i64 %s)", r, dp, dl, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.hmac_sha256_hex_or")) {
    if (len != 4) return bfail(b, op, "crypto.hmac_sha256_hex_or takes key, message, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *kp=new_val(f),*kl=new_val(f),*mp=new_val(f),*ml=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", kp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", kl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", mp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ml, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v3);
    em(f, "  %s = call { ptr, i64 } @anl_crypto_hmac_string(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)", r, kp, kl, mp, ml, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.random_bytes_or")) {
    if (len != 3) return bfail(b, op, "crypto.random_bytes_or takes length and fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v2);
    em(f, "  %s = call { ptr, i64 } @anl_crypto_random_string(i64 %s, ptr %s, i64 %s)", r, v1, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.sha1_hex_or")) {
    if (len != 3) return bfail(b, op, "crypto.sha1_hex_or takes data and fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v2);
    em(f, "  %s = call { ptr, i64 } @anl_crypto_sha1_string(ptr %s, i64 %s, ptr %s, i64 %s)", r, dp, dl, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.hmac_sha1_hex_or")) {
    if (len != 4) return bfail(b, op, "crypto.hmac_sha1_hex_or takes key, message, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *kp=new_val(f),*kl=new_val(f),*mp=new_val(f),*ml=new_val(f),*fp=new_val(f),*fl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", kp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", kl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", mp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ml, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v3);
    em(f, "  %s = call { ptr, i64 } @anl_crypto_hmac1_string(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)", r, kp, kl, mp, ml, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.chacha20_poly1305_encrypt_or") ||
      atom_eq(head, "crypto.chacha20_poly1305_decrypt_or")) {
    if (len != 6) return bfail(b, op, "crypto chacha op takes key, nonce, data, aad, fallback");
    if (!ensure_json_decls(b)) return false;
    char *pp[5]; char *ll[5];
    for (size_t i = 0; i < 5; ++i) {
      char *tm=NULL,*vv=NULL;
      if (!resolve_operand(f,it[i+1],&tm,&vv,NULL)) return false;
      pp[i] = new_val(f); ll[i] = new_val(f);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp[i], vv);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ll[i], vv);
    }
    char *r=new_val(f);
    const char *fn = atom_eq(head, "crypto.chacha20_poly1305_encrypt_or")
        ? "anl_crypto_chacha_encrypt_string" : "anl_crypto_chacha_decrypt_string";
    em(f, "  %s = call { ptr, i64 } @%s(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       r, fn, pp[0], ll[0], pp[1], ll[1], pp[2], ll[2], pp[3], ll[3], pp[4], ll[4]);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.hkdf_sha256_or") || atom_eq(head, "crypto.hkdf_sha512_or")) {
    if (len != 6) return bfail(b, op, "crypto hkdf op takes ikm, salt, info, out_len, fallback");
    if (!ensure_json_decls(b)) return false;
    char *ts[4]; char *vs[4];
    size_t idxs[4] = {0,1,2,4};
    for (size_t i = 0; i < 4; ++i) {
      if (!resolve_operand(f,it[idxs[i]+1],&ts[i],&vs[i],NULL)) return false;
    }
    char *olen_t=NULL,*olen_v=NULL;
    if (!resolve_operand(f,it[4],&olen_t,&olen_v,NULL)) return false;
    char *p[4]; char *l[4];
    for (size_t i = 0; i < 3; ++i) {
      p[i] = new_val(f); l[i] = new_val(f);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p[i], vs[i]);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l[i], vs[i]);
    }
    char *fp=new_val(f),*fl=new_val(f),*o64=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, vs[3]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, vs[3]);
    em(f, "  %s = zext i32 %s to i64", o64, olen_v);
    const char *fn = atom_eq(head, "crypto.hkdf_sha256_or")
        ? "anl_crypto_hkdf_sha256_string" : "anl_crypto_hkdf_sha512_string";
    em(f, "  %s = call { ptr, i64 } @%s(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)",
       r, fn, p[0], l[0], p[1], l[1], p[2], l[2], o64, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.ct_equal")) {
    if (len != 3) return bfail(b, op, "crypto.ct_equal takes two strings");
    if (!ensure_json_decls(b)) return false;
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    char *ap=new_val(f),*al=new_val(f),*bp=new_val(f),*bl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ap, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", al, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", bp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", bl, v2);
    em(f, "  %s = call i64 @anl_crypto_ct_equal(ptr %s, i64 %s, ptr %s, i64 %s)", r, ap, al, bp, bl);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; b->need_crypto = true;
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "crypto.ed25519_keygen") || atom_eq(head, "crypto.x25519_keygen")) {
    if (len != 1) return bfail(b, op, "crypto keygen takes no arguments");
    if (!ensure_json_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @%s()", r,
       atom_eq(head, "crypto.ed25519_keygen") ? "anl_crypto_ed25519_keygen" : "anl_crypto_x25519_keygen");
    b->need_json = true; b->need_crypto = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("i64"); return true;
  }
  if (atom_eq(head, "crypto.ed25519_key_from_seed") || atom_eq(head, "crypto.x25519_key_from_secret")) {
    if (len != 2) return bfail(b, op, "crypto key import takes string");
    char *t0 = NULL, *v0 = NULL;
    if (!resolve_operand(f, it[1], &t0, &v0, NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *sp = new_val(f), *sl = new_val(f), *r = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sp, v0);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sl, v0);
    em(f, "  %s = call i64 @%s(ptr %s, i64 %s)", r,
       atom_eq(head, "crypto.ed25519_key_from_seed") ? "anl_crypto_ed25519_key_from_seed" : "anl_crypto_x25519_key_from_secret",
       sp, sl);
    b->need_json = true; b->need_crypto = true;
    *ot = "i64"; *ov = r; *oct = btype_atom("i64"); return true;
  }
  if (atom_eq(head, "crypto.ed25519_public_key_or") || atom_eq(head, "crypto.x25519_public_key_or")) {
    if (len != 3) return bfail(b, op, "crypto public key takes handle and fallback");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *fp = new_val(f), *fl = new_val(f), *r = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v2);
    em(f, "  %s = call { ptr, i64 } @%s(i64 %s, ptr %s, i64 %s)", r,
       atom_eq(head, "crypto.ed25519_public_key_or") ? "anl_crypto_ed25519_public_key_string" : "anl_crypto_x25519_public_key_string",
       v1, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.ed25519_sign_or") || atom_eq(head, "crypto.x25519_shared_secret_or")) {
    if (len != 4) return bfail(b, op, "crypto key op takes handle, string, fallback");
    char *t1 = NULL, *v1 = NULL, *t2 = NULL, *v2 = NULL, *t3 = NULL, *v3 = NULL;
    if (!resolve_operand(f, it[1], &t1, &v1, NULL) ||
        !resolve_operand(f, it[2], &t2, &v2, NULL) ||
        !resolve_operand(f, it[3], &t3, &v3, NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *mp = new_val(f), *ml = new_val(f), *fp = new_val(f), *fl = new_val(f), *r = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", mp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ml, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v3);
    em(f, "  %s = call { ptr, i64 } @%s(i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)", r,
       atom_eq(head, "crypto.ed25519_sign_or") ? "anl_crypto_ed25519_sign_string" : "anl_crypto_x25519_shared_secret_string",
       v1, mp, ml, fp, fl);
    b->need_json = true; b->need_crypto = true;
    *ot = "{ ptr, i64 }"; *ov = r; *oct = btype_atom("string"); return true;
  }
  if (atom_eq(head, "crypto.ed25519_verify")) {
    if (len != 4) return bfail(b, op, "crypto.ed25519_verify takes public key, message, signature");
    char *tp[3] = {NULL, NULL, NULL};
    char *vp[3] = {NULL, NULL, NULL};
    for (size_t i = 0; i < 3; ++i) {
      if (!resolve_operand(f, it[i + 1], &tp[i], &vp[i], NULL)) return false;
    }
    if (!ensure_json_decls(b)) return false;
    char *pkp = new_val(f), *pkl = new_val(f);
    char *mp = new_val(f), *ml = new_val(f);
    char *sgp = new_val(f), *sgl = new_val(f);
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pkp, vp[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pkl, vp[0]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", mp, vp[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ml, vp[1]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", sgp, vp[2]);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", sgl, vp[2]);
    em(f, "  %s = call i64 @anl_crypto_ed25519_verify(ptr %s, i64 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       r, pkp, pkl, mp, ml, sgp, sgl);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; b->need_crypto = true;
    *ot = "i1"; *ov = c; *oct = btype_atom("bool"); return true;
  }
  if (atom_eq(head, "crypto.ed25519_free") || atom_eq(head, "crypto.x25519_free")) {
    if (len != 2) return bfail(b, op, "crypto key free takes handle");
    char *t = NULL, *v = NULL;
    if (!resolve_operand(f, it[1], &t, &v, NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    em(f, "  call void @%s(i64 %s)",
       atom_eq(head, "crypto.ed25519_free") ? "anl_crypto_ed25519_free" : "anl_crypto_x25519_free", v);
    b->need_json = true; b->need_crypto = true; return true;
  }
  if (atom_eq(head, "regex.compile")) {
    if (len != 2) return bfail(b, op, "regex.compile takes string");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *p=new_val(f),*l=new_val(f),*h=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p, v);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l, v);
    em(f, "  %s = call ptr @anl_regex_compile(ptr %s, i64 %s)", h, p, l);
    em(f, "  %s = ptrtoint ptr %s to i64", r, h);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "regex.match")) {
    if (len != 3) return bfail(b, op, "regex.match takes handle and string");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*pp=new_val(f),*pl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v2);
    em(f, "  %s = call i64 @anl_regex_match(ptr %s, ptr %s, i64 %s)", r, hp, pp, pl);
    em(f, "  %s = icmp ne i64 %s, 0", c, r);
    b->need_json = true; *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "regex.match_span")) {
    if (len != 4) return bfail(b, op, "regex.match_span takes handle, string, part");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *hp=new_val(f),*pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", hp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v2);
    em(f, "  %s = call i64 @anl_regex_match_span(ptr %s, ptr %s, i64 %s, i64 %s)",
       r, hp, pp, pl, v3);
    b->need_json = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "regex.free")) {
    if (len != 2) return bfail(b, op, "regex.free takes handle");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *p=new_val(f);
    em(f, "  %s = inttoptr i64 %s to ptr", p, v);
    em(f, "  call void @anl_regex_free(ptr %s)", p);
    b->need_json = true; return true;
  }
  if (atom_eq(head, "zlib.compress_or") || atom_eq(head, "zlib.decompress_or") || atom_eq(head, "zlib.gzip_compress_or") || atom_eq(head, "zlib.gzip_decompress_or")) {
    if (len != 4) return bfail(b, op, "zlib op takes data, param, fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_json_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*fp=new_val(f),*fl=new_val(f),*hres=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", fp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", fl, v3);
    if (atom_eq(head, "zlib.compress_or")) {
      em(f, "  %s = call { ptr, i64 } @anl_zlib_compress_string(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)", hres, dp, dl, v2, fp, fl);
    } else if (atom_eq(head, "zlib.gzip_compress_or")) {
      em(f, "  %s = call { ptr, i64 } @anl_gzip_compress_string(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)", hres, dp, dl, v2, fp, fl);
    } else if (atom_eq(head, "zlib.gzip_decompress_or")) {
      em(f, "  %s = call { ptr, i64 } @anl_gzip_decompress_string(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)", hres, dp, dl, v2, fp, fl);
    } else {
      em(f, "  %s = call { ptr, i64 } @anl_zlib_decompress_string(ptr %s, i64 %s, i64 %s, ptr %s, i64 %s)", hres, dp, dl, v2, fp, fl);
    }
    b->need_json = true; b->need_zlib = true;
    *ot="{ ptr, i64 }"; *ov=hres; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "time.unix_s")) {
    if (len != 1) return bfail(b, op, "time.unix_s takes no operands");
    if (!ensure_time_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_time_unix_s()", r);
    b->need_time = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "time.monotonic_ns")) {
    if (len != 1) return bfail(b, op, "time.monotonic_ns takes no operands");
    if (!ensure_time_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_time_monotonic_ns()", r);
    b->need_time = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "time.sleep_ms")) {
    if (len != 2) return bfail(b, op, "time.sleep_ms takes u64");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_time_decls(b)) return false;
    em(f, "  call void @anl_time_sleep_ms(i64 %s)", v);
    b->need_time = true; return true;
  }
  if (atom_eq(head, "time.local_offset_minutes")) {
    if (len != 3) return bfail(b, op, "time.local_offset_minutes takes unix seconds and fallback");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_time_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_time_local_offset_minutes(i64 %s, i64 %s)", r, v1, v2);
    b->need_time = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.epoll_create") || atom_eq(head, "os.eventfd_create") ||
      atom_eq(head, "os.errno")) {
    if (len != 1) return bfail(b, op, "os op takes no operands");
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    const char *fn = atom_eq(head, "os.epoll_create") ? "anl_os_epoll_create" :
                     atom_eq(head, "os.eventfd_create") ? "anl_os_eventfd_create" :
                                                           "anl_os_errno";
    em(f, "  %s = call i64 @%s()", r, fn);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.set_errno")) {
    if (len != 2) return bfail(b, op, "os.set_errno takes value");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_set_errno(i64 %s)", r, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.epoll_add") || atom_eq(head, "os.epoll_mod")) {
    if (len != 5) return bfail(b, op, "os.epoll_add/mod takes epfd, fd, events, token");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    const char *fn = atom_eq(head, "os.epoll_add") ? "anl_os_epoll_add" : "anl_os_epoll_mod";
    em(f, "  %s = call i32 @%s(i64 %s, i64 %s, i32 %s, i64 %s)", r, fn, v1, v2, v3, v4);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.epoll_del")) {
    if (len != 3) return bfail(b, op, "os.epoll_del takes epfd and fd");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_epoll_del(i64 %s, i64 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.epoll_wait")) {
    if (len != 3) return bfail(b, op, "os.epoll_wait takes epfd and timeout_ms");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_epoll_wait(i64 %s, i64 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.epoll_event_token") || atom_eq(head, "os.epoll_event_events")) {
    if (len != 2) return bfail(b, op, "os.epoll_event_* takes index");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    if (atom_eq(head, "os.epoll_event_token")) {
      em(f, "  %s = call i64 @anl_os_epoll_event_token(i64 %s)", r, v1);
      *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
    }
    em(f, "  %s = call i32 @anl_os_epoll_event_events(i64 %s)", r, v1);
    *ot="i32"; *ov=r; *oct=btype_atom("u32"); return true;
  }
  if (atom_eq(head, "os.eventfd_signal")) {
    if (len != 3) return bfail(b, op, "os.eventfd_signal takes fd and value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_eventfd_signal(i64 %s, i64 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.eventfd_drain")) {
    if (len != 2) return bfail(b, op, "os.eventfd_drain takes fd");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_eventfd_drain(i64 %s)", r, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.fd_close") || atom_eq(head, "os.fd_set_nonblock")) {
    if (len != 2) return bfail(b, op, "os fd op takes fd");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    const char *fn = atom_eq(head, "os.fd_close") ? "anl_os_fd_close" : "anl_os_fd_set_nonblock";
    em(f, "  %s = call i32 @%s(i64 %s)", r, fn, v1);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.read") || atom_eq(head, "os.recv")) {
    if (len != 3) return bfail(b, op, "os read/recv takes fd and max_len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    const char *fn = atom_eq(head, "os.read") ? "anl_os_read_string" : "anl_os_recv_string";
    em(f, "  %s = call { ptr, i64 } @%s(i64 %s, i64 %s)", r, fn, v1, v2);
    b->need_os = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "os.write") || atom_eq(head, "os.send")) {
    if (len != 3) return bfail(b, op, "os write/send takes fd and data");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v2);
    const char *fn = atom_eq(head, "os.write") ? "anl_os_write" : "anl_os_send";
    em(f, "  %s = call i64 @%s(i64 %s, ptr %s, i64 %s)", r, fn, v1, dp, dl);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.read_into") || atom_eq(head, "os.write_from") ||
      atom_eq(head, "os.recv_into") || atom_eq(head, "os.send_from") ||
      atom_eq(head, "os.recvfrom_v4_into")) {
    if (len != 5) return bfail(b, op, "os zero-copy I/O takes fd, handle, off, len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b) || !ensure_bytes_decls(b)) return false;
    const int zop = atom_eq(head, "os.read_into") ? 0 :
                    atom_eq(head, "os.recv_into") ? 1 :
                    atom_eq(head, "os.write_from") ? 2 :
                    atom_eq(head, "os.send_from") ? 3 : 4;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_zcopy(i64 %d, i64 %s, i64 %s, i64 %s, i64 %s)",
       r, zop, v1, v2, v3, v4);
    b->need_os = true; b->need_bytes = true;
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.file_open_read") || atom_eq(head, "os.file_open_write") ||
      atom_eq(head, "os.file_open_append")) {
    if (len != 2) return bfail(b, op, "os file open takes path");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    const char *fn = atom_eq(head, "os.file_open_read") ? "anl_os_file_open_read" :
                     atom_eq(head, "os.file_open_write") ? "anl_os_file_open_write" :
                                                            "anl_os_file_open_append";
    em(f, "  %s = call i64 @%s(ptr %s, i64 %s)", r, fn, pp, pl);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.file_open_rw") || atom_eq(head, "os.file_open_dir")) {
    if (len != 2) return bfail(b, op, "os file open rw/dir takes path");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    const char *fn = atom_eq(head, "os.file_open_rw") ? "anl_os_file_open_rw" : "anl_os_file_open_dir";
    em(f, "  %s = call i64 @%s(ptr %s, i64 %s)", r, fn, pp, pl);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.file_open_exclusive")) {
    if (len != 3) return bfail(b, op, "os.file_open_exclusive takes path and mode");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = call i64 @anl_os_file_open_exclusive(ptr %s, i64 %s, i32 %s)", r, pp, pl, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.pread")) {
    if (len != 4) return bfail(b, op, "os.pread takes fd, offset, max_len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_os_pread_string(i64 %s, i64 %s, i64 %s)", r, v1, v2, v3);
    b->need_os = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "os.pwrite")) {
    if (len != 4) return bfail(b, op, "os.pwrite takes fd, offset, data");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v3);
    em(f, "  %s = call i64 @anl_os_pwrite(i64 %s, ptr %s, i64 %s, i64 %s)", r, v1, dp, dl, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.ftruncate")) {
    if (len != 3) return bfail(b, op, "os.ftruncate takes fd and length");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = call i32 @anl_os_ftruncate(i64 %s, i64 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.truncate")) {
    if (len != 3) return bfail(b, op, "os.truncate takes path and length");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = call i32 @anl_os_truncate(ptr %s, i64 %s, i64 %s)", r, pp, pl, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.fsync") || atom_eq(head, "os.fdatasync")) {
    if (len != 2) return bfail(b, op, "os sync op takes fd");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r=new_val(f),*c=new_val(f);
    const char *fn = atom_eq(head, "os.fsync") ? "anl_os_fsync" : "anl_os_fdatasync";
    em(f, "  %s = call i32 @%s(i64 %s)", r, fn, v1);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.chmod")) {
    if (len != 3) return bfail(b, op, "os.chmod takes path and mode");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = call i32 @anl_os_chmod(ptr %s, i64 %s, i32 %s)", r, pp, pl, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.fchmod")) {
    if (len != 3) return bfail(b, op, "os.fchmod takes fd and mode");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = call i32 @anl_os_fchmod(i64 %s, i32 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.chown")) {
    if (len != 4) return bfail(b, op, "os.chown takes path, uid, gid");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = call i32 @anl_os_chown(ptr %s, i64 %s, i64 %s, i64 %s)", r, pp, pl, v2, v3);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.fchown")) {
    if (len != 4) return bfail(b, op, "os.fchown takes fd, uid, gid");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = call i32 @anl_os_fchown(i64 %s, i64 %s, i64 %s)", r, v1, v2, v3);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.flock")) {
    if (len != 3) return bfail(b, op, "os.flock takes fd and op");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_os_flock(i64 %s, i32 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.fcntl_lock")) {
    if (len != 7) return bfail(b, op, "os.fcntl_lock takes fd, cmd, kind, whence, start, len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    char *t4=NULL,*v4=NULL,*t5=NULL,*v5=NULL,*t6=NULL,*v6=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL) ||
        !resolve_operand(f,it[5],&t5,&v5,NULL) ||
        !resolve_operand(f,it[6],&t6,&v6,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_os_fcntl_lock(i64 %s, i32 %s, i32 %s, i32 %s, i64 %s, i64 %s)",
       r, v1, v2, v3, v4, v5, v6);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.seek")) {
    if (len != 4) return bfail(b, op, "os.seek takes fd, offset, whence");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_seek(i64 %s, i64 %s, i32 %s)", r, v1, v2, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.socket_stream") || atom_eq(head, "os.socket_dgram")) {
    if (len != 2) return bfail(b, op, "os socket op takes domain");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    const char *fn = atom_eq(head, "os.socket_stream") ? "anl_os_socket_stream" : "anl_os_socket_dgram";
    em(f, "  %s = call i64 @%s(i32 %s)", r, fn, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.bind_v4") || atom_eq(head, "os.connect_v4")) {
    if (len != 4) return bfail(b, op, "os bind/connect_v4 takes fd, ip, port");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *ip=new_val(f),*ipl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ip, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ipl, v2);
    if (atom_eq(head, "os.bind_v4")) {
      char *c = new_val(f);
      em(f, "  %s = call i32 @anl_os_bind_v4(i64 %s, ptr %s, i64 %s, i32 %s)", r, v1, ip, ipl, v3);
      em(f, "  %s = icmp ne i32 %s, 0", c, r);
      *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
    }
    em(f, "  %s = call i64 @anl_os_connect_v4(i64 %s, ptr %s, i64 %s, i32 %s)", r, v1, ip, ipl, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.sendto_v4")) {
    if (len != 5) return bfail(b, op, "os.sendto_v4 takes fd, data, ip, port");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*ip=new_val(f),*ipl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ip, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ipl, v3);
    em(f, "  %s = call i64 @anl_os_sendto_v4(i64 %s, ptr %s, i64 %s, ptr %s, i64 %s, i32 %s)",
       r, v1, dp, dl, ip, ipl, v4);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.recvfrom_v4")) {
    if (len != 3) return bfail(b, op, "os.recvfrom_v4 takes fd and max_len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_os_recvfrom_v4_string(i64 %s, i64 %s)",
       r, v1, v2);
    b->need_os = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "os.recvfrom_v4_peer_ip")) {
    if (len != 1) return bfail(b, op, "os.recvfrom_v4_peer_ip takes no operands");
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_os_recvfrom_v4_peer_ip_string()", r);
    b->need_os = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "os.recvfrom_v4_peer_port")) {
    if (len != 1) return bfail(b, op, "os.recvfrom_v4_peer_port takes no operands");
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_recvfrom_v4_peer_port()", r);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.listen") || atom_eq(head, "os.shutdown")) {
    if (len != 3) return bfail(b, op, "os listen/shutdown takes fd and u32");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    const char *fn = atom_eq(head, "os.listen") ? "anl_os_listen" : "anl_os_shutdown";
    em(f, "  %s = call i32 @%s(i64 %s, i32 %s)", r, fn, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.accept") || atom_eq(head, "os.local_port") ||
      atom_eq(head, "os.socket_error") || atom_eq(head, "os.set_reuseaddr")) {
    if (len != 2) return bfail(b, op, "os fd op takes fd");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    if (atom_eq(head, "os.set_reuseaddr")) {
      char *r = new_val(f), *c = new_val(f);
      em(f, "  %s = call i32 @anl_os_set_reuseaddr(i64 %s)", r, v1);
      em(f, "  %s = icmp ne i32 %s, 0", c, r);
      *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
    }
    char *r = new_val(f);
    const char *fn = atom_eq(head, "os.accept") ? "anl_os_accept" :
                     atom_eq(head, "os.local_port") ? "anl_os_local_port" :
                                                      "anl_os_socket_error";
    em(f, "  %s = call i64 @%s(i64 %s)", r, fn, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.setsockopt")) {
    if (len != 5)
      return bfail(b, op, "os.setsockopt takes fd, level, optname, optval");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_setsockopt(i64 %s, i32 %s, i32 %s, i32 %s)",
       r, v1, v2, v3, v4);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.setsockopt_ip_mreq")) {
    if (len != 5)
      return bfail(b, op,
                   "os.setsockopt_ip_mreq takes fd, option, group_ip, iface_ip");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *gp=new_val(f),*gl=new_val(f),*ip=new_val(f),*il=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", gp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", gl, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ip, v4);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", il, v4);
    em(f, "  %s = call i64 @anl_os_setsockopt_ip_mreq(i64 %s, i32 %s, ptr %s, i64 %s, ptr %s, i64 %s)",
       r, v1, v2, gp, gl, ip, il);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.setsockopt_ip_u8")) {
    if (len != 4)
      return bfail(b, op, "os.setsockopt_ip_u8 takes fd, option, value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_setsockopt_ip_u8(i64 %s, i32 %s, i32 %s)",
       r, v1, v2, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.getsockopt_ip_u8")) {
    if (len != 3)
      return bfail(b, op, "os.getsockopt_ip_u8 takes fd and option");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_getsockopt_ip_u8(i64 %s, i32 %s)",
       r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.sol_socket") || atom_eq(head, "os.so_reuseaddr") ||
      atom_eq(head, "os.so_reuseport") || atom_eq(head, "os.so_keepalive") ||
      atom_eq(head, "os.ipproto_ip") || atom_eq(head, "os.ip_add_membership") ||
      atom_eq(head, "os.ip_drop_membership") ||
      atom_eq(head, "os.ip_multicast_ttl") ||
      atom_eq(head, "os.ip_multicast_loop")) {
    if (len != 1) return bfail(b, op, "os socket constant op takes no operands");
    unsigned value = atom_eq(head, "os.sol_socket") ? 1u :
                     atom_eq(head, "os.so_reuseaddr") ? 2u :
                     atom_eq(head, "os.so_reuseport") ? 15u :
                     atom_eq(head, "os.so_keepalive") ? 9u :
                     atom_eq(head, "os.ipproto_ip") ? 0u :
                     atom_eq(head, "os.ip_add_membership") ? 35u :
                     atom_eq(head, "os.ip_drop_membership") ? 36u :
                     atom_eq(head, "os.ip_multicast_ttl") ? 33u : 34u;
    char *r = new_val(f);
    em(f, "  %s = add i32 0, %u", r, value);
    *ot="i32"; *ov=r; *oct=btype_atom("u32"); return true;
  }
  if (atom_eq(head, "os.pipe") || atom_eq(head, "os.pipe_write")) {
    if (len != 1) return bfail(b, op, "os pipe op takes no operands");
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    const char *fn = atom_eq(head, "os.pipe") ? "anl_os_pipe" : "anl_os_pipe_write";
    em(f, "  %s = call i64 @%s()", r, fn);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.dup")) {
    if (len != 2) return bfail(b, op, "os.dup takes fd");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_dup(i64 %s)", r, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.dup2")) {
    if (len != 3) return bfail(b, op, "os.dup2 takes oldfd and newfd");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_dup2(i64 %s, i64 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.fcntl")) {
    if (len != 4) return bfail(b, op, "os.fcntl takes fd, cmd, arg");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_fcntl(i64 %s, i32 %s, i64 %s)", r, v1, v2, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.stat_size") || atom_eq(head, "os.stat_mode") ||
      atom_eq(head, "os.stat_mtime") || atom_eq(head, "os.stat_kind")) {
    if (len != 2) return bfail(b, op, "os.stat_* takes path");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    const char *fn = atom_eq(head, "os.stat_size") ? "anl_os_stat_size" :
                     atom_eq(head, "os.stat_mode") ? "anl_os_stat_mode" :
                     atom_eq(head, "os.stat_mtime") ? "anl_os_stat_mtime" :
                                                      "anl_os_stat_kind";
    em(f, "  %s = call i64 @%s(ptr %s, i64 %s)", r, fn, pp, pl);
    if (atom_eq(head, "os.stat_kind")) {
      char *k=new_val(f);
      em(f, "  %s = trunc i64 %s to i32", k, r);
      *ot="i32"; *ov=k; *oct=btype_atom("u32"); return true;
    }
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.fstat_size") || atom_eq(head, "os.fstat_mode") ||
      atom_eq(head, "os.fstat_mtime") || atom_eq(head, "os.fstat_kind")) {
    if (len != 2) return bfail(b, op, "os.fstat_* takes fd");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r=new_val(f);
    const char *fn = atom_eq(head, "os.fstat_size") ? "anl_os_fstat_size" :
                     atom_eq(head, "os.fstat_mode") ? "anl_os_fstat_mode" :
                     atom_eq(head, "os.fstat_mtime") ? "anl_os_fstat_mtime" :
                                                       "anl_os_fstat_kind";
    em(f, "  %s = call i64 @%s(i64 %s)", r, fn, v1);
    if (atom_eq(head, "os.fstat_kind")) {
      char *k=new_val(f);
      em(f, "  %s = trunc i64 %s to i32", k, r);
      *ot="i32"; *ov=k; *oct=btype_atom("u32"); return true;
    }
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.rename") || atom_eq(head, "os.symlink")) {
    if (len != 3) return bfail(b, op, "os rename/symlink takes two paths");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *p1=new_val(f),*l1=new_val(f),*p2=new_val(f),*l2=new_val(f);
    char *r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p1, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l1, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p2, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l2, v2);
    const char *fn = atom_eq(head, "os.rename") ? "anl_os_rename" : "anl_os_symlink";
    em(f, "  %s = call i32 @%s(ptr %s, i64 %s, ptr %s, i64 %s)", r, fn, p1, l1, p2, l2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.unlink") || atom_eq(head, "os.rmdir")) {
    if (len != 2) return bfail(b, op, "os unlink/rmdir takes path");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    const char *fn = atom_eq(head, "os.unlink") ? "anl_os_unlink" : "anl_os_rmdir";
    em(f, "  %s = call i32 @%s(ptr %s, i64 %s)", r, fn, pp, pl);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.mkdir")) {
    if (len != 3) return bfail(b, op, "os.mkdir takes path and mode");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, v1);
    em(f, "  %s = call i32 @anl_os_mkdir(ptr %s, i64 %s, i32 %s)", r, pp, pl, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.io_uring_setup")) {
    if (len != 3) return bfail(b, op, "os.io_uring_setup takes entries and params_addr");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_setup(i32 %s, i64 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.io_uring_enter")) {
    if (len != 5) return bfail(b, op, "os.io_uring_enter takes fd, to_submit, min_complete, flags");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_enter(i64 %s, i32 %s, i32 %s, i32 %s)",
       r, v1, v2, v3, v4);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.io_uring_register")) {
    if (len != 5) return bfail(b, op, "os.io_uring_register takes fd, opcode, arg_addr, nr_args");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_register(i64 %s, i32 %s, i64 %s, i32 %s)",
       r, v1, v2, v3, v4);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.mmap_shared")) {
    if (len != 4) return bfail(b, op, "os.mmap_shared takes fd, offset, len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_mmap_shared(i64 %s, i64 %s, i64 %s)",
       r, v1, v2, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.munmap")) {
    if (len != 3) return bfail(b, op, "os.munmap takes addr and len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_munmap(i64 %s, i64 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.io_uring_init")) {
    if (len != 2) return bfail(b, op, "os.io_uring_init takes entries");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_init(i32 %s)", r, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.io_uring_prep_nop")) {
    if (len != 2) return bfail(b, op, "os.io_uring_prep_nop takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_prep_nop(i64 %s)", r, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.io_uring_prep_timeout")) {
    if (len != 3) return bfail(b, op, "os.io_uring_prep_timeout takes handle and timeout_ms");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_prep_timeout(i64 %s, i64 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.io_uring_prep_read") ||
      atom_eq(head, "os.io_uring_prep_write")) {
    const bool is_read = atom_eq(head, "os.io_uring_prep_read");
    if (len != 6)
      return bfail(b, op, is_read ? "os.io_uring_prep_read takes handle, fd, buf_addr, len and offset"
                                  : "os.io_uring_prep_write takes handle, fd, buf_addr, len and offset");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL,*t5=NULL,*v5=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL) ||
        !resolve_operand(f,it[5],&t5,&v5,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @%s(i64 %s, i64 %s, i64 %s, i32 %s, i64 %s)",
       r, is_read ? "anl_os_io_uring_prep_read" : "anl_os_io_uring_prep_write",
       v1, v2, v3, v4, v5);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.io_uring_prep_poll")) {
    if (len != 4) return bfail(b, op, "os.io_uring_prep_poll takes handle, fd and events");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_prep_poll(i64 %s, i64 %s, i32 %s)",
       r, v1, v2, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.io_uring_prep_close")) {
    if (len != 3) return bfail(b, op, "os.io_uring_prep_close takes handle and fd");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_prep_close(i64 %s, i64 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.io_uring_prep_accept")) {
    if (len != 4) return bfail(b, op, "os.io_uring_prep_accept takes handle, fd and flags");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_prep_accept(i64 %s, i64 %s, i32 %s)",
       r, v1, v2, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.io_uring_prep_connect")) {
    if (len != 5) return bfail(b, op, "os.io_uring_prep_connect takes handle, fd, ip and port");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *ip=new_val(f),*ipl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ip, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ipl, v3);
    em(f, "  %s = call i64 @anl_os_io_uring_prep_connect(i64 %s, i64 %s, ptr %s, i64 %s, i32 %s)",
       r, v1, v2, ip, ipl, v4);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.io_uring_submit")) {
    if (len != 4) return bfail(b, op, "os.io_uring_submit takes handle, min_complete and timeout_ms");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_submit(i64 %s, i64 %s, i64 %s)",
       r, v1, v2, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.io_uring_peek")) {
    if (len != 3) return bfail(b, op, "os.io_uring_peek takes handle and max_events");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_peek(i64 %s, i32 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.io_uring_result")) {
    if (len != 3) return bfail(b, op, "os.io_uring_result takes handle and index");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_result(i64 %s, i64 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.io_uring_user_data")) {
    if (len != 3) return bfail(b, op, "os.io_uring_user_data takes handle and index");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_io_uring_user_data(i64 %s, i64 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.io_uring_destroy")) {
    if (len != 2) return bfail(b, op, "os.io_uring_destroy takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_io_uring_destroy(i64 %s)", r, v1);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.kqueue_create")) {
    if (len != 1) return bfail(b, op, "os.kqueue_create takes no operands");
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_kqueue_create()", r);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.kqueue_close")) {
    if (len != 2) return bfail(b, op, "os.kqueue_close takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_kqueue_close(i64 %s)", r, v1);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.kqueue_add")) {
    if (len != 8) return bfail(b, op, "os.kqueue_add takes handle, fd, filter, flags, fflags, data and token");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,
         *t4=NULL,*v4=NULL,*t5=NULL,*v5=NULL,*t6=NULL,*v6=NULL,
         *t7=NULL,*v7=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL) ||
        !resolve_operand(f,it[5],&t5,&v5,NULL) ||
        !resolve_operand(f,it[6],&t6,&v6,NULL) ||
        !resolve_operand(f,it[7],&t7,&v7,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_kqueue_add(i64 %s, i64 %s, i32 %s, i32 %s, i32 %s, i64 %s, i64 %s)",
       r, v1, v2, v3, v4, v5, v6, v7);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.kqueue_remove")) {
    if (len != 4) return bfail(b, op, "os.kqueue_remove takes handle, fd and filter");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_kqueue_remove(i64 %s, i64 %s, i32 %s)",
       r, v1, v2, v3);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.kqueue_wait")) {
    if (len != 4) return bfail(b, op, "os.kqueue_wait takes handle, cap and timeout_ms");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_kqueue_wait(i64 %s, i32 %s, i64 %s)",
       r, v1, v2, v3);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.kqueue_event_token") ||
      atom_eq(head, "os.kqueue_event_filter") ||
      atom_eq(head, "os.kqueue_event_flags") ||
      atom_eq(head, "os.kqueue_event_data")) {
    if (len != 2) return bfail(b, op, "os.kqueue_event_* takes index");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    if (atom_eq(head, "os.kqueue_event_token")) {
      em(f, "  %s = call i64 @anl_os_kqueue_event_token(i64 %s)", r, v1);
      *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
    }
    if (atom_eq(head, "os.kqueue_event_filter")) {
      em(f, "  %s = call i32 @anl_os_kqueue_event_filter(i64 %s)", r, v1);
      *ot="i32"; *ov=r; *oct=btype_atom("i32"); return true;
    }
    if (atom_eq(head, "os.kqueue_event_flags")) {
      em(f, "  %s = call i32 @anl_os_kqueue_event_flags(i64 %s)", r, v1);
      *ot="i32"; *ov=r; *oct=btype_atom("u32"); return true;
    }
    em(f, "  %s = call i64 @anl_os_kqueue_event_data(i64 %s)", r, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.kqueue_timer_set")) {
    if (len != 5) return bfail(b, op, "os.kqueue_timer_set takes handle, token, timeout_ms and interval_ms");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_kqueue_timer_set(i64 %s, i64 %s, i64 %s, i64 %s)",
       r, v1, v2, v3, v4);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.kqueue_user_trigger")) {
    if (len != 3) return bfail(b, op, "os.kqueue_user_trigger takes handle and token");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_kqueue_user_trigger(i64 %s, i64 %s)", r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_create")) {
    if (len != 2) return bfail(b, op, "os.iocp_create takes concurrency");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_iocp_create(i32 %s)", r, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.iocp_associate")) {
    if (len != 4) return bfail(b, op, "os.iocp_associate takes iocp, handle and key");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_iocp_associate(i64 %s, i64 %s, i64 %s)",
       r, v1, v2, v3);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_post")) {
    if (len != 4) return bfail(b, op, "os.iocp_post takes iocp, key and bytes");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_iocp_post(i64 %s, i64 %s, i64 %s)",
       r, v1, v2, v3);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_cancel")) {
    if (len != 2) return bfail(b, op, "os.iocp_cancel takes handle");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_iocp_cancel(i64 %s)", r, v1);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_wait")) {
    if (len != 3) return bfail(b, op, "os.iocp_wait takes iocp and timeout_ms");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_iocp_wait(i64 %s, i64 %s)", r, v1, v2);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.iocp_event_key") ||
      atom_eq(head, "os.iocp_event_bytes") ||
      atom_eq(head, "os.iocp_event_status") ||
      atom_eq(head, "os.iocp_event_token")) {
    if (len != 2) return bfail(b, op, "os.iocp_event_* takes index");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    const char *fn = atom_eq(head, "os.iocp_event_key")
                         ? "@anl_os_iocp_event_key"
                         : atom_eq(head, "os.iocp_event_bytes")
                               ? "@anl_os_iocp_event_bytes"
                               : atom_eq(head, "os.iocp_event_status")
                                     ? "@anl_os_iocp_event_status"
                                     : "@anl_os_iocp_event_token";
    em(f, "  %s = call i64 %s(i64 %s)", r, fn, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "os.iocp_close")) {
    if (len != 2) return bfail(b, op, "os.iocp_close takes iocp");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_iocp_close(i64 %s)", r, v1);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_overlapped_recv")) {
    if (len != 4) return bfail(b, op, "os.iocp_overlapped_recv takes iocp, fd and max_len");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_iocp_overlapped_recv(i64 %s, i64 %s, i64 %s)",
       r, v1, v2, v3);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_overlapped_send")) {
    if (len != 4) return bfail(b, op, "os.iocp_overlapped_send takes iocp, fd and data");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, v3);
    em(f, "  %s = call i32 @anl_os_iocp_overlapped_send(i64 %s, i64 %s, ptr %s, i64 %s)",
       r, v1, v2, dp, dl);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_overlapped_accept")) {
    if (len != 3) return bfail(b, op, "os.iocp_overlapped_accept takes iocp and listen_fd");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f), *c = new_val(f);
    em(f, "  %s = call i32 @anl_os_iocp_overlapped_accept(i64 %s, i64 %s)",
       r, v1, v2);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_overlapped_connect")) {
    if (len != 5) return bfail(b, op, "os.iocp_overlapped_connect takes iocp, fd, ip and port");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL,*t4=NULL,*v4=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) ||
        !resolve_operand(f,it[2],&t2,&v2,NULL) ||
        !resolve_operand(f,it[3],&t3,&v3,NULL) ||
        !resolve_operand(f,it[4],&t4,&v4,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *ip=new_val(f),*ipl=new_val(f),*r=new_val(f),*c=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", ip, v3);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", ipl, v3);
    em(f, "  %s = call i32 @anl_os_iocp_overlapped_connect(i64 %s, i64 %s, ptr %s, i64 %s, i32 %s)",
       r, v1, v2, ip, ipl, v4);
    em(f, "  %s = icmp ne i32 %s, 0", c, r);
    *ot="i1"; *ov=c; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "os.iocp_event_fd")) {
    if (len != 2) return bfail(b, op, "os.iocp_event_fd takes index");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_os_iocp_event_fd(i64 %s)", r, v1);
    *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "os.iocp_recv_data")) {
    if (len != 2) return bfail(b, op, "os.iocp_recv_data takes index");
    char *t1=NULL,*v1=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL)) return false;
    if (!ensure_os_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_os_iocp_recv_data_string(i64 %s)", r, v1);
    b->need_os = true;
    *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "args.count")) {
    if (len != 1) return bfail(b, op, "args.count takes no operands");
    if (!ensure_args_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call i64 @anl_args_count()", r);
    b->need_args_env = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "args.get")) {
    if (len != 2) return bfail(b, op, "args.get takes u64 index");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_args_decls(b)) return false;
    char *r = new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_args_get(i64 %s)", r, v);
    b->need_args_env = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "env.get")) {
    if (len != 2) return bfail(b, op, "env.get takes string name");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_args_decls(b)) return false;
    char *p=new_val(f),*l=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p, v);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l, v);
    em(f, "  %s = call { ptr, i64 } @anl_env_get(ptr %s, i64 %s)", r, p, l);
    b->need_args_env = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "env.has")) {
    if (len != 2) return bfail(b, op, "env.has takes string name");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_args_decls(b)) return false;
    char *p=new_val(f),*l=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p, v);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l, v);
    em(f, "  %s = call i1 @anl_env_has(ptr %s, i64 %s)", r, p, l);
    b->need_args_env = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "env.unset")) {
    if (len != 2) return bfail(b, op, "env.unset takes string name");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_args_decls(b)) return false;
    char *p=new_val(f),*l=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p, v);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l, v);
    em(f, "  %s = call i1 @anl_env_unset(ptr %s, i64 %s)", r, p, l);
    b->need_args_env = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "env.set")) {
    if (len != 3) return bfail(b, op, "env.set takes name and value");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_args_decls(b)) return false;
    char *p1=new_val(f),*l1=new_val(f),*p2=new_val(f),*l2=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p1, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l1, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p2, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l2, v2);
    em(f, "  %s = call i1 @anl_env_set(ptr %s, i64 %s, ptr %s, i64 %s)", r, p1, l1, p2, l2);
    b->need_args_env = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "env.count")) {
    if (len != 1) return bfail(b, op, "env.count takes no operands");
    if (!ensure_args_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_env_count()", r);
    b->need_args_env = true; *ot="i64"; *ov=r; *oct=btype_atom("u64"); return true;
  }
  if (atom_eq(head, "env.entry_at")) {
    if (len != 2) return bfail(b, op, "env.entry_at takes u64 index");
    char *t=NULL,*v=NULL;
    if (!resolve_operand(f,it[1],&t,&v,NULL)) return false;
    if (!ensure_args_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call { ptr, i64 } @anl_env_entry_string(i64 %s)", r, v);
    b->need_args_env = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "file.open")) {
    if (len != 3) return bfail(b, op, "file.open takes path and mode");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *p1=new_val(f),*l1=new_val(f),*p2=new_val(f),*l2=new_val(f),*r=new_val(f);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 0",p1,v1);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 1",l1,v1);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 0",p2,v2);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 1",l2,v2);
    em(f,"  %s = call i64 @anl_file_open(ptr %s, i64 %s, ptr %s, i64 %s)",r,p1,l1,p2,l2);
    b->need_file_io = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "file.read")) {
    if (len != 3) return bfail(b, op, "file.read takes fd and count");
    char *tf=NULL,*vf=NULL,*tn=NULL,*vn=NULL;
    if (!resolve_operand(f,it[1],&tf,&vf,NULL) || !resolve_operand(f,it[2],&tn,&vn,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *r=new_val(f);
    em(f,"  %s = call { ptr, i64 } @anl_file_read(i64 %s, i64 %s)",r,vf,vn);
    b->need_file_io = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "file.write")) {
    if (len != 3) return bfail(b, op, "file.write takes fd and data");
    char *tf=NULL,*vf=NULL,*td=NULL,*vd=NULL;
    if (!resolve_operand(f,it[1],&tf,&vf,NULL) || !resolve_operand(f,it[2],&td,&vd,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 0",dp,vd);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 1",dl,vd);
    em(f,"  %s = call i64 @anl_file_write(i64 %s, ptr %s, i64 %s)",r,vf,dp,dl);
    b->need_file_io = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "file.flush") || atom_eq(head, "file.close")) {
    if (len != 2) return bfail(b, op, "file flush/close takes fd");
    char *tf=NULL,*vf=NULL;
    if (!resolve_operand(f,it[1],&tf,&vf,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *r=new_val(f);
    em(f,"  %s = call i64 @anl_file_%s(i64 %s)",r,atom_eq(head,"file.flush")?"flush":"close",vf);
    b->need_file_io = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "file.seek")) {
    if (len != 4) return bfail(b, op, "file.seek takes fd, offset, whence");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL,*t3=NULL,*v3=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL) || !resolve_operand(f,it[3],&t3,&v3,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *r=new_val(f);
    em(f,"  %s = call i64 @anl_file_seek(i64 %s, i64 %s, i32 %s)",r,v1,v2,v3);
    b->need_file_io = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "file.read_all")) {
    if (len != 2) return bfail(b, op, "file.read_all takes path");
    char *tp=NULL,*vp=NULL;
    if (!resolve_operand(f,it[1],&tp,&vp,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*mode=add_cstring(b,"rb",2),*r=new_val(f);
    if (!mode) return false;
    em(f,"  %s = extractvalue { ptr, i64 } %s, 0",pp,vp);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 1",pl,vp);
    em(f,"  %s = call { ptr, i64 } @anl_file_read_all(ptr %s, i64 %s, ptr %s, i64 2)",r,pp,pl,mode);
    b->need_file_io = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "file.write_all") || atom_eq(head, "file.append_all")) {
    if (len != 3) return bfail(b, op, "file write_all takes path and data");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*dp=new_val(f),*dl=new_val(f),*r=new_val(f);
    const char *mtext = atom_eq(head,"file.write_all") ? "wb" : "ab";
    char *mode=add_cstring(b,mtext,2);
    if (!mode) return false;
    em(f,"  %s = extractvalue { ptr, i64 } %s, 0",pp,v1);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 1",pl,v1);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 0",dp,v2);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 1",dl,v2);
    em(f,"  %s = call i1 @anl_file_write_all(ptr %s, i64 %s, ptr %s, i64 2, ptr %s, i64 %s)",r,pp,pl,mode,dp,dl);
    b->need_file_io = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "file.last_error")) {
    if (len != 1) return bfail(b, op, "file.last_error takes no operands");
    if (!ensure_file_decls(b)) return false;
    char *r=new_val(f);
    em(f, "  %s = call i64 @anl_file_last_error()", r);
    b->need_file_io = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "file.mkdir") || atom_eq(head, "file.rmdir")) {
    if (len != 2) return bfail(b, op, "file mkdir/rmdir takes path");
    char *tp=NULL,*vp=NULL;
    if (!resolve_operand(f,it[1],&tp,&vp,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, vp);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, vp);
    em(f, "  %s = call i1 @anl_file_%s(ptr %s, i64 %s)", r,
       atom_eq(head, "file.mkdir") ? "mkdir" : "rmdir", pp, pl);
    b->need_file_io = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "file.remove")) {
    if (len != 2) return bfail(b, op, "file.remove takes path");
    char *tp=NULL,*vp=NULL;
    if (!resolve_operand(f,it[1],&tp,&vp,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, vp);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, vp);
    em(f, "  %s = call i1 @anl_file_remove(ptr %s, i64 %s)", r, pp, pl);
    b->need_file_io = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "file.rename")) {
    if (len != 3) return bfail(b, op, "file.rename takes old and new path");
    char *t1=NULL,*v1=NULL,*t2=NULL,*v2=NULL;
    if (!resolve_operand(f,it[1],&t1,&v1,NULL) || !resolve_operand(f,it[2],&t2,&v2,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *p1=new_val(f),*l1=new_val(f),*p2=new_val(f),*l2=new_val(f),*r=new_val(f);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p1, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l1, v1);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", p2, v2);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", l2, v2);
    em(f, "  %s = call i1 @anl_file_rename(ptr %s, i64 %s, ptr %s, i64 %s)", r, p1, l1, p2, l2);
    b->need_file_io = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "file.size")) {
    if (len != 2) return bfail(b, op, "file.size takes path");
    char *tp=NULL,*vp=NULL;
    if (!resolve_operand(f,it[1],&tp,&vp,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*mode=add_cstring(b,"rb",2),*r=new_val(f);
    if (!mode) return false;
    em(f, "  %s = extractvalue { ptr, i64 } %s, 0", pp, vp);
    em(f, "  %s = extractvalue { ptr, i64 } %s, 1", pl, vp);
    em(f, "  %s = call i64 @anl_file_size(ptr %s, i64 %s, ptr %s, i64 2)", r, pp, pl, mode);
    b->need_file_io = true; *ot="i64"; *ov=r; *oct=btype_atom("i64"); return true;
  }
  if (atom_eq(head, "file.exists")) {
    if (len != 2) return bfail(b, op, "file.exists takes path");
    char *tp=NULL,*vp=NULL;
    if (!resolve_operand(f,it[1],&tp,&vp,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *pp=new_val(f),*pl=new_val(f),*mode=add_cstring(b,"rb",2),*r=new_val(f);
    if (!mode) return false;
    em(f,"  %s = extractvalue { ptr, i64 } %s, 0",pp,vp);
    em(f,"  %s = extractvalue { ptr, i64 } %s, 1",pl,vp);
    em(f,"  %s = call i1 @anl_file_exists(ptr %s, i64 %s, ptr %s, i64 2)",r,pp,pl,mode);
    b->need_file_io = true; *ot="i1"; *ov=r; *oct=btype_atom("bool"); return true;
  }
  if (atom_eq(head, "stdin.read")) {
    if (len != 2) return bfail(b, op, "stdin.read takes count");
    char *tn=NULL,*vn=NULL;
    if (!resolve_operand(f,it[1],&tn,&vn,NULL)) return false;
    if (!ensure_file_decls(b)) return false;
    char *r=new_val(f);
    em(f,"  %s = call { ptr, i64 } @anl_stdin_read(i64 %s)",r,vn);
    b->need_file_io = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "stdin.read_line") || atom_eq(head, "stdin.read_all")) {
    if (len != 1) return bfail(b, op, "stdin read takes no operands");
    if (!ensure_file_decls(b)) return false;
    char *r=new_val(f);
    em(f,"  %s = call { ptr, i64 } @anl_%s()",r,atom_eq(head,"stdin.read_line")?"stdin_read_line":"stdin_read_all");
    b->need_file_io = true; *ot="{ ptr, i64 }"; *ov=r; *oct=btype_atom("string"); return true;
  }
  if (atom_eq(head, "print")) {
    if (len != 2) return bfail(b, op, "print takes one operand");
    if (it[1]->kind == ANL_SEXPR_STRING) {
      char *cn = add_cstring(b, it[1]->as.string.data, it[1]->as.string.len);
      if (!cn ||
          !ensure_plain_decl(b, "R:fwrite", "declare i64 @fwrite(ptr, i64, i64, ptr)") ||
          !ensure_plain_decl(b, "R:stdout", "@stdout = external global ptr"))
        return false;
      char *fp = new_val(f), *v = new_val(f);
      em(f, "  %s = load ptr, ptr @stdout", fp);
      em(f, "  %s = call i64 @fwrite(ptr %s, i64 1, i64 %zu, ptr %s)", v, cn,
         it[1]->as.string.len, fp);
      return true;
    }
    char *oty = NULL, *oval = NULL;
    const anl_sexpr *opty = NULL;
    if (!resolve_operand(f, it[1], &oty, &oval, &opty)) return false;
    if (!ensure_plain_decl(b, "R:printf", "declare i32 @printf(ptr, ...)"))
      return false;
    bool is_string = opty ? atom_eq(opty, "string") : false;
    if (is_string) {
      char *dp = new_val(f), *dl = new_val(f), *fp = new_val(f), *fv = new_val(f);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, oval);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, oval);
      if (!ensure_plain_decl(b, "R:fwrite", "declare i64 @fwrite(ptr, i64, i64, ptr)") ||
          !ensure_plain_decl(b, "R:stdout", "@stdout = external global ptr"))
        return false;
      em(f, "  %s = load ptr, ptr @stdout", fp);
      em(f, "  %s = call i64 @fwrite(ptr %s, i64 1, i64 %s, ptr %s)", fv, dp, dl, fp);
      return true;
    }
    bool is_bool = opty ? atom_eq(opty, "bool") : (strcmp(oty, "i1") == 0);
    if (is_bool) {
      char *ts = add_cstring(b, "true", 4);
      char *fs = add_cstring(b, "false", 5);
      char *fmt = add_cstring(b, "%s", 2);
      if (!ts || !fs || !fmt) return false;
      char *sel = new_val(f);
      char *iv = new_val(f);
      em(f, "  %s = select i1 %s, ptr %s, ptr %s", sel, oval, ts, fs);
      em(f, "  %s = call i32 (ptr, ...) @printf(ptr %s, ptr %s)", iv, fmt, sel);
      return true;
    }
    if (strcmp(oty, "float") == 0 || strcmp(oty, "double") == 0) {
      char *dv = oval;
      if (strcmp(oty, "float") == 0) {
        dv = new_val(f);
        em(f, "  %s = fpext float %s to double", dv, oval);
      }
      char *fmt = add_cstring(b, "%g", 2);
      if (!fmt) return false;
      char *iv = new_val(f);
      em(f, "  %s = call i32 (ptr, ...) @printf(ptr %s, double %s)", iv, fmt, dv);
      return true;
    }
    unsigned bits = 0; bool sgn = true;
    if (opty && int_bits(opty, &bits, &sgn)) { } else {
      sgn = true; bits = 32;
      if (strncmp(oty, "i", 1) == 0) bits = (unsigned)strtoul(oty + 1, NULL, 10);
    }
    char *iv = oval;
    if (bits < 64) {
      iv = new_val(f);
      em(f, "  %s = %s %s %s to i64", iv, sgn ? "sext" : "zext", oty, oval);
    }
    char *fmt = add_cstring(b, sgn ? "%lld" : "%llu", sgn ? 4 : 4);
    if (!fmt) return false;
    char *cv = new_val(f);
    em(f, "  %s = call i32 (ptr, ...) @printf(ptr %s, i64 %s)", cv, fmt, iv);
    return true;
  }
  if (atom_eq(head, "eprint")) {
    if (len != 2) return bfail(b, op, "eprint takes one operand");
    if (it[1]->kind == ANL_SEXPR_STRING) {
      char *cn = add_cstring(b, it[1]->as.string.data, it[1]->as.string.len);
      if (!cn ||
          !ensure_plain_decl(b, "R:fwrite", "declare i64 @fwrite(ptr, i64, i64, ptr)") ||
          !ensure_plain_decl(b, "R:stderr", "@stderr = external global ptr"))
        return false;
      char *fp = new_val(f), *v = new_val(f);
      em(f, "  %s = load ptr, ptr @stderr", fp);
      em(f, "  %s = call i64 @fwrite(ptr %s, i64 1, i64 %zu, ptr %s)", v, cn,
         it[1]->as.string.len, fp);
      return true;
    }
    char *oty = NULL, *oval = NULL;
    const anl_sexpr *opty = NULL;
    if (!resolve_operand(f, it[1], &oty, &oval, &opty)) return false;
    if (!ensure_plain_decl(b, "R:dprintf", "declare i32 @dprintf(i32, ptr, ...)"))
      return false;
    bool is_string = opty ? atom_eq(opty, "string") : false;
    if (is_string) {
      char *dp = new_val(f), *dl = new_val(f), *fp = new_val(f), *fv = new_val(f);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 0", dp, oval);
      em(f, "  %s = extractvalue { ptr, i64 } %s, 1", dl, oval);
      if (!ensure_plain_decl(b, "R:fwrite", "declare i64 @fwrite(ptr, i64, i64, ptr)") ||
          !ensure_plain_decl(b, "R:stderr", "@stderr = external global ptr"))
        return false;
      em(f, "  %s = load ptr, ptr @stderr", fp);
      em(f, "  %s = call i64 @fwrite(ptr %s, i64 1, i64 %s, ptr %s)", fv, dp, dl, fp);
      return true;
    }
    bool is_bool = opty ? atom_eq(opty, "bool") : (strcmp(oty, "i1") == 0);
    if (is_bool) {
      char *ts = add_cstring(b, "true", 4);
      char *fs = add_cstring(b, "false", 5);
      char *fmt = add_cstring(b, "%s", 2);
      if (!ts || !fs || !fmt) return false;
      char *sel = new_val(f);
      char *iv = new_val(f);
      em(f, "  %s = select i1 %s, ptr %s, ptr %s", sel, oval, ts, fs);
      em(f, "  %s = call i32 (i32, ptr, ...) @dprintf(i32 2, ptr %s, ptr %s)", iv, fmt, sel);
      return true;
    }
    if (strcmp(oty, "float") == 0 || strcmp(oty, "double") == 0) {
      char *dv = oval;
      if (strcmp(oty, "float") == 0) {
        dv = new_val(f);
        em(f, "  %s = fpext float %s to double", dv, oval);
      }
      char *fmt = add_cstring(b, "%g", 2);
      if (!fmt) return false;
      char *iv = new_val(f);
      em(f, "  %s = call i32 (i32, ptr, ...) @dprintf(i32 2, ptr %s, double %s)", iv, fmt, dv);
      return true;
    }
    unsigned bits = 0; bool sgn = true;
    if (opty && int_bits(opty, &bits, &sgn)) { } else {
      sgn = true; bits = 32;
      if (strncmp(oty, "i", 1) == 0) bits = (unsigned)strtoul(oty + 1, NULL, 10);
    }
    char *iv = oval;
    if (bits < 64) {
      iv = new_val(f);
      em(f, "  %s = %s %s %s to i64", iv, sgn ? "sext" : "zext", oty, oval);
    }
    char *fmt = add_cstring(b, sgn ? "%lld" : "%llu", sgn ? 4 : 4);
    if (!fmt) return false;
    char *cv = new_val(f);
    em(f, "  %s = call i32 (i32, ptr, ...) @dprintf(i32 2, ptr %s, i64 %s)", cv, fmt, iv);
    return true;
  }
  if (atom_eq(head, "call.extern")) {
    if (len < 3 || !is_atom(it[1]) || !is_atom(it[2]))
      return bfail(b, op, "invalid call.extern");
    const anl_ffi_binding *bnd = lookup_bind(f, it[1]);
    if (!bnd) return false;
    const anl_ffi_function *fn = anl_ffi_find_function(bnd, it[2]->as.atom.data,
                                                     it[2]->as.atom.len);
    if (!fn) return bfail(b, it[2], "unknown FFI function");
    const size_t argc = len - 3u;
    if ((!fn->variadic && argc != fn->param_count) ||
        (fn->variadic && argc < fn->param_count))
      return bfail(b, op, "FFI call argument count");
    const char *sym = fn->symbol_len ? fn->symbol : fn->name;
    size_t syml = fn->symbol_len ? fn->symbol_len : fn->name_len;
    return emit_ffi_call_expr(f, fn, it, 3, argc, sym, syml, true, bnd, ot, ov,
                              ofdesc, ofbind);
  }
  if (atom_eq(head, "call.fnptr")) {
    if (len < 2) return bfail(b, op, "invalid call.fnptr");
    size_t fi = 0;
    if (!temp_index(it[1], &fi) || f->temp_ffi_fn[fi] == NULL)
      return bfail(b, it[1], "call.fnptr requires a library function temporary");
    const anl_ffi_function *fn = f->temp_ffi_fn[fi];
    const anl_ffi_binding *bnd = f->temp_ffi_bind[fi];
    char *vty = NULL, *fnval = NULL;
    if (!resolve_operand(f, it[1], &vty, &fnval, NULL)) return false;
    if (f->temp_module_handle[fi] != NULL) {
      if (!ensure_rt_decl(b, "anl_module_require_active")) return false;
      em(f, "  call void @anl_module_require_active(i64 %s)",
         f->temp_module_handle[fi]);
    }
    const size_t argc = len - 2u;
    if ((!fn->variadic && argc != fn->param_count) ||
        (fn->variadic && argc < fn->param_count))
      return bfail(b, op, "fnptr argument count");
    return emit_ffi_call_expr(f, fn, it, 2, argc, fnval, 0, false, bnd, ot, ov,
                              ofdesc, ofbind);
  }
  if (atom_eq(head, "lib.open")) {
    if (len != 3) return bfail(b, op, "invalid lib.open");
    const char *sname = NULL;
    if (!cstr_operand(f, it[2], &sname)) return false;
    const anl_sexpr *ps = it[2];
    const bool native_path =
        is_list(ps) == false && ps->kind == ANL_SEXPR_STRING &&
        ps->as.string.len >= 7u &&
        memcmp(ps->as.string.data + ps->as.string.len - 7u, ".anl.so", 7u) == 0;
    if (native_path) {
      if (!ensure_rt_decl(b, "anl_module_open_checked")) return false;
      char *v = new_val(f);
      if (!v) return false;
      em(f, "  %s = call i64 @anl_module_open_checked(ptr %s)", v, sname);
      *ot = "i64"; *ov = v; *oct = btype_atom("i64");
      return true;
    }
    if (!ensure_rt_decl(b, "dlopen")) return false;
    char *v = new_val(f);
    em(f, "  %s = call ptr @dlopen(ptr %s, i32 2)", v, sname);
    *ot = "ptr"; *ov = v; return true;
  }
  if (atom_eq(head, "lib.symbol") && len == 5 &&
      it[3]->kind == ANL_SEXPR_STRING) {
    char *lty = NULL, *lval = NULL;
    if (!resolve_operand(f, it[2], &lty, &lval, NULL)) return false;
    if (lty == NULL || strcmp(lty, "i64") != 0)
      return bfail(b, op, "typed lib.symbol requires a native module handle");
    if (!is_list(it[4]))
      return bfail(b, it[4], "invalid native module symbol type");
    anl_ffi_function *fn = NULL;
    char err[256];
    err[0] = '\0';
    anl_status sst = anl_ffi_function_parse_type(
        b->arena, "native", 6u, it[3]->as.string.data, it[3]->as.string.len,
        it[4], &fn, err, sizeof err);
    if (sst != ANL_OK || fn == NULL)
      return bfail(b, it[4], "unsupported native module symbol type");
    const char *sn = NULL;
    if (!cstr_operand(f, it[3], &sn) ||
        !ensure_rt_decl(b, "anl_module_symbol_checked"))
      return false;
    char *v = new_val(f);
    if (!v) return false;
    em(f, "  %s = call ptr @anl_module_symbol_checked(i64 %s, ptr %s)", v,
       lval, sn);
    *ot = "ptr"; *ov = v; *offn = fn; *ofbind = NULL;
    if (omodule_handle != NULL) *omodule_handle = lval;
    return true;
  }
  if (atom_eq(head, "lib.symbol")) {
    if (len != 5 || !is_atom(it[3]) || !is_atom(it[4]))
      return bfail(b, op, "invalid lib.symbol");
    char *lty = NULL, *lval = NULL;
    if (!resolve_operand(f, it[2], &lty, &lval, NULL)) return false;
    const anl_ffi_binding *bnd = lookup_bind(f, it[3]);
    if (!bnd) return false;
    const anl_ffi_function *fn = anl_ffi_find_function(bnd, it[4]->as.atom.data,
                                                     it[4]->as.atom.len);
    if (!fn) return bfail(b, it[4], "unknown FFI function");
    const char *sym = fn->symbol_len ? fn->symbol : fn->name;
    size_t syml = fn->symbol_len ? fn->symbol_len : fn->name_len;
    char *sn = add_cstring(b, sym, syml);
    if (!sn || !ensure_rt_decl(b, "dlsym")) return false;
    char *v = new_val(f);
    em(f, "  %s = call ptr @dlsym(ptr %s, ptr %s)", v, lval, sn);
    *ot = "ptr"; *ov = v; *offn = fn; *ofbind = bnd; return true;
  }
  if (atom_eq(head, "lib.close")) {
    if (len != 2) return bfail(b, op, "invalid lib.close");
    char *lty = NULL, *lval = NULL;
    if (!resolve_operand(f, it[1], &lty, &lval, NULL)) return false;
    if (lty != NULL && strcmp(lty, "i64") == 0) {
      if (!ensure_rt_decl(b, "anl_module_close_checked")) return false;
      em(f, "  call void @anl_module_close_checked(i64 %s)", lval);
      return true;
    }
    if (!ensure_rt_decl(b, "dlclose")) return false;
    em(f, "  call i32 @dlclose(ptr %s)", lval);
    return true;
  }
  if (atom_eq(head, "export.fnptr")) {
    if (len != 2 || !is_atom(it[1])) return bfail(b, op, "invalid export.fnptr");
    size_t syml = 0;
    const char *sym = fn_ll_symbol(b, it[1], &syml);
    if (!sym) return false;
    *ot = "ptr";
    *ov = afmt(b, "@%.*s", (int)syml, sym);
    return *ov != NULL;
  }
  if (atom_eq(head, "extern.global.get")) {
    if (len != 3 || !is_atom(it[1]) || !is_atom(it[2]))
      return bfail(b, op, "invalid extern.global.get");
    const anl_ffi_binding *bnd = lookup_bind(f, it[1]);
    if (!bnd) return false;
    const anl_ffi_global *g = anl_ffi_find_global(bnd, it[2]->as.atom.data,
                                                it[2]->as.atom.len);
    if (!g) return bfail(b, it[2], "unknown FFI global");
    char *ty = ffi_ll(b, &g->type);
    const char *sym = g->symbol_len ? g->symbol : g->name;
    size_t syml = g->symbol_len ? g->symbol_len : g->name_len;
    if (!ty || !add_global_decl(b, sym, syml, ty)) return false;
    char *v = new_val(f);
    em(f, "  %s = load %s, ptr @\"%.*s\"", v, ty, (int)syml, sym);
    *ot = ty; *ov = v;
    if (g->type.kind == ANL_FFI_AGGREGATE && g->type.desc) {
      *ofdesc = g->type.desc; *ofbind = bnd;
    }
    return true;
  }
  if (atom_eq(head, "extern.global.set")) {
    if (len != 4 || !is_atom(it[1]) || !is_atom(it[2]))
      return bfail(b, op, "invalid extern.global.set");
    const anl_ffi_binding *bnd = lookup_bind(f, it[1]);
    if (!bnd) return false;
    const anl_ffi_global *g = anl_ffi_find_global(bnd, it[2]->as.atom.data,
                                                it[2]->as.atom.len);
    if (!g) return bfail(b, it[2], "unknown FFI global");
    char *ty = ffi_ll(b, &g->type);
    char *vty = NULL, *val = NULL;
    if (!ty || !resolve_operand(f, it[3], &vty, &val, NULL)) return false;
    const char *sym = g->symbol_len ? g->symbol : g->name;
    size_t syml = g->symbol_len ? g->symbol_len : g->name_len;
    if (!add_global_decl(b, sym, syml, ty)) return false;
    em(f, "  store %s %s, ptr @\"%.*s\"", ty, val, (int)syml, sym);
    return true;
  }
  if (atom_eq(head, "ffi.make")) {
    if (len < 3 || !is_atom(it[1]) || !is_atom(it[2]))
      return bfail(b, op, "invalid ffi.make");
    const anl_ffi_binding *bnd = lookup_bind(f, it[1]);
    if (!bnd) return false;
    const anl_ffi_type_desc *desc = anl_ffi_find_type_desc(
        bnd, it[2]->as.atom.data, it[2]->as.atom.len);
    anl_ffi_type info;
    if (!desc || !anl_ffi_type_desc_info(desc, &info))
      return bfail(b, it[2], "unknown FFI aggregate type");
    char *aggty = ffi_ll(b, &info);
    if (!aggty) return false;
    size_t fc = anl_ffi_type_desc_field_count(desc);
    if (ffi_is_explicit_aggregate(&info)) {
      const size_t al = info.align ? info.align : 1u;
      char *slot = new_val(f);
      if (!slot) return false;
      em(f, "  %s = alloca %s, align %zu", slot, aggty, al);
      em(f, "  store %s zeroinitializer, ptr %s, align %zu", aggty, slot, al);
      /* Resolve operands in source order, then write overlapping promoted
       * fields in declaration order so the interpreter (which encodes the
       * structured aggregate in declaration order) and LLVM agree. */
      const size_t fcap = fc > 0u ? fc : 1u;
      char **fvty =
          (char **)anl_arena_alloc(b->arena, fcap * sizeof(char *),
                                   _Alignof(char *));
      char **fval =
          (char **)anl_arena_alloc(b->arena, fcap * sizeof(char *),
                                   _Alignof(char *));
      if (fvty == NULL || fval == NULL)
        return bfail(b, op, "out of memory");
      memset(fvty, 0, fcap * sizeof(char *));
      memset(fval, 0, fcap * sizeof(char *));
      for (size_t i = 3; i < len; ++i) {
        const anl_sexpr *fld = it[i];
        if (!form_is(fld, "field") || fld->as.list.len != 3 ||
            !is_atom(fld->as.list.items[1]))
          return bfail(b, fld, "invalid ffi.make field");
        const anl_sexpr *fnm = fld->as.list.items[1];
        size_t fk = fc;
        for (size_t k = 0; k < fc; ++k) {
          const anl_ffi_field_info *cand = anl_ffi_type_desc_field(desc, k);
          if (cand && cand->name_len == fnm->as.atom.len &&
              memcmp(cand->name, fnm->as.atom.data, cand->name_len) == 0) {
            fk = k;
            break;
          }
        }
        if (fk == fc) return bfail(b, fnm, "unknown FFI field");
        char *vty = NULL;
        char *val = NULL;
        if (!resolve_operand(f, fld->as.list.items[2], &vty, &val, NULL))
          return false;
        fvty[fk] = vty;
        fval[fk] = val;
      }
      for (size_t k = 0; k < fc; ++k) {
        if (fval[k] == NULL) continue;
        const anl_ffi_field_info *fi = anl_ffi_type_desc_field(desc, k);
        if (fi == NULL) continue;
        char *fp = new_val(f);
        if (!fp) return false;
        em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", fp, slot,
           fi->offset);
        em(f, "  store %s %s, ptr %s, align %zu", fvty[k], fval[k], fp,
           fi->type.align ? fi->type.align : 1u);
      }
      char *res = new_val(f);
      if (!res) return false;
      em(f, "  %s = load %s, ptr %s, align %zu", res, aggty, slot, al);
      *ot = aggty;
      *ov = res;
      *ofdesc = desc;
      *ofbind = bnd;
      return true;
    }
    if (anl_ffi_type_desc_is_union(desc)) {
      if (len < 4u) return bfail(b, op, "ffi.make union requires at least one field");
      char *slot = new_val(f);
      if (!slot) return false;
      size_t al = info.align ? info.align : 1u;
      em(f, "  %s = alloca %s, align %zu", slot, aggty, al);
      em(f, "  store %s zeroinitializer, ptr %s", aggty, slot);
      for (size_t i = 3; i < len; ++i) {
        const anl_sexpr *fld = it[i];
        if (!form_is(fld, "field") || fld->as.list.len != 3 ||
            !is_atom(fld->as.list.items[1]))
          return bfail(b, fld, "invalid ffi.make field");
        const anl_sexpr *fnm = fld->as.list.items[1];
        const anl_ffi_field_info *fi = NULL;
        for (size_t k = 0; k < fc; ++k) {
          const anl_ffi_field_info *cand = anl_ffi_type_desc_field(desc, k);
          if (cand && cand->name_len == fnm->as.atom.len &&
              memcmp(cand->name, fnm->as.atom.data, cand->name_len) == 0) {
            fi = cand; break;
          }
        }
        if (!fi) return bfail(b, fnm, "unknown FFI field");
        char *vty = NULL, *val = NULL;
        if (!resolve_operand(f, fld->as.list.items[2], &vty, &val, NULL))
          return false;
        em(f, "  store %s %s, ptr %s", vty, val, slot);
      }
      char *res = new_val(f);
      if (!res) return false;
      em(f, "  %s = load %s, ptr %s", res, aggty, slot);
      *ot = aggty; *ov = res; *ofdesc = desc; *ofbind = bnd; return true;
    }
    char *prev = "undef";
    for (size_t i = 3; i < len; ++i) {
      const anl_sexpr *fld = it[i];
      if (!form_is(fld, "field") || fld->as.list.len != 3 ||
          !is_atom(fld->as.list.items[1]))
        return bfail(b, fld, "invalid ffi.make field");
      const anl_sexpr *fnm = fld->as.list.items[1];
      size_t fidx = 0; const anl_ffi_field_info *fi = NULL;
      for (size_t k = 0; k < fc; ++k) {
        const anl_ffi_field_info *cand = anl_ffi_type_desc_field(desc, k);
        if (cand && cand->name_len == fnm->as.atom.len &&
            memcmp(cand->name, fnm->as.atom.data, cand->name_len) == 0) {
          fi = cand; fidx = k; break;
        }
      }
      if (!fi) return bfail(b, fnm, "unknown FFI field");
      char *fty = ffi_ll(b, &fi->type);
      char *vty = NULL, *val = NULL;
      if (!fty || !resolve_operand(f, fld->as.list.items[2], &vty, &val, NULL))
        return false;
      char *nv = new_val(f);
      em(f, "  %s = insertvalue %s %s, %s %s, %zu", nv, aggty, prev, fty, val, fidx);
      prev = nv;
    }
    *ot = aggty; *ov = prev; *ofdesc = desc; *ofbind = bnd; return true;
  }
  if (atom_eq(head, "ffi.get")) {
    if (len != 3 || !is_atom(it[2])) return bfail(b, op, "invalid ffi.get");
    size_t ai = 0;
    if (!temp_index(it[1], &ai) || f->temp_ffi_desc[ai] == NULL)
      return bfail(b, it[1], "ffi.get requires an FFI aggregate temporary");
    const anl_ffi_type_desc *desc = f->temp_ffi_desc[ai];
    const anl_ffi_binding *bnd = f->temp_ffi_bind[ai];
    const anl_sexpr *fnm = it[2];
    size_t fc = anl_ffi_type_desc_field_count(desc);
    size_t fidx = 0; const anl_ffi_field_info *fi = NULL;
    for (size_t k = 0; k < fc; ++k) {
      const anl_ffi_field_info *cand = anl_ffi_type_desc_field(desc, k);
      if (cand && cand->name_len == fnm->as.atom.len &&
          memcmp(cand->name, fnm->as.atom.data, cand->name_len) == 0) {
        fi = cand; fidx = k; break;
      }
    }
    if (!fi) return bfail(b, fnm, "unknown FFI field");
    char *vty = NULL, *val = NULL;
    if (!resolve_operand(f, it[1], &vty, &val, NULL)) return false;
    char *fty = ffi_ll(b, &fi->type);
    if (!fty) return false;
    char *v = new_val(f);
    if (!v) return false;
    anl_ffi_type info;
    if (!anl_ffi_type_desc_info(desc, &info))
      return bfail(b, it[1], "unknown FFI aggregate type");
    if (ffi_is_explicit_aggregate(&info)) {
      char *aggty = ffi_ll(b, &info);
      if (!aggty) return false;
      size_t al = info.align ? info.align : 1u;
      char *slot = new_val(f);
      if (!slot) return false;
      em(f, "  %s = alloca %s, align %zu", slot, aggty, al);
      em(f, "  store %s %s, ptr %s, align %zu", vty, val, slot, al);
      char *fp = new_val(f);
      if (!fp) return false;
      em(f, "  %s = getelementptr i8, ptr %s, i64 %zu", fp, slot, fi->offset);
      em(f, "  %s = load %s, ptr %s, align %zu", v, fty, fp,
         fi->type.align ? fi->type.align : 1u);
    } else if (anl_ffi_type_desc_is_union(desc)) {
      char *aggty = ffi_ll(b, &info);
      if (!aggty) return false;
      size_t al = info.align ? info.align : 1u;
      char *slot = new_val(f);
      if (!slot) return false;
      em(f, "  %s = alloca %s, align %zu", slot, aggty, al);
      em(f, "  store %s %s, ptr %s", vty, val, slot);
      em(f, "  %s = load %s, ptr %s", v, fty, slot);
    } else {
      em(f, "  %s = extractvalue %s %s, %zu", v, vty, val, fidx);
    }
    *ot = fty; *ov = v;
    if (fi->type.kind == ANL_FFI_AGGREGATE && fi->type.desc) {
      *ofdesc = fi->type.desc; *ofbind = bnd;
    }
    return true;
  }
  return bfail(b, op, "unsupported Core instruction in LLVM backend");
}

static char *label_target(bctx *b, const anl_sexpr *lab) {
  if (!is_atom(lab) || lab->as.atom.len < 2 || lab->as.atom.data[0] != '@')
    return NULL;
  return afmt(b, "%%bb_%.*s", (int)(lab->as.atom.len - 1u), lab->as.atom.data + 1);
}

static bool emit_main_exit_cleanup(bfn *f) {
  if (!f->is_main) return true;
  if (f->b->need_thread) {
    if (!ensure_plain_decl(f->b, "R:anl_thread_drain",
                           "declare void @anl_thread_drain()"))
      return false;
    em(f, "  call void @anl_thread_drain()");
  }
  em(f, "  call void @anl_str_cleanup()");
  return true;
}

static bool emit_terminator(bfn *f, const anl_sexpr *t, bool *done) {
  bctx *b = f->b;
  *done = false;
  const anl_sexpr **it = (const anl_sexpr **)t->as.list.items;
  size_t len = t->as.list.len;
  if (atom_eq(it[0], "br")) {
    if (len != 2) return bfail(b, t, "invalid br");
    char *l = label_target(b, it[1]);
    if (!l) return bfail(b, t, "invalid branch label");
    em(f, "  br label %s", l);
    *done = true; return true;
  }
  if (atom_eq(it[0], "return")) {
    if (len == 1) {
      if (!atom_eq(f->ret_type, "unit"))
        return bfail(b, t, "non-unit function requires a return value");
      if (!emit_main_exit_cleanup(f)) return false;
      em(f, "  ret i8 0");
      *done = true; return true;
    }
    if (len != 2) return bfail(b, t, "invalid return");
    char *ty = NULL, *val = NULL;
    if (!resolve_operand(f, it[1], &ty, &val, NULL)) return false;
    char *rty = lltype(b, f->ret_type);
    if (!rty) return false;
    if (!emit_main_exit_cleanup(f)) return false;
    if (atom_eq(f->ret_type, "unit")) em(f, "  ret i8 0");
    else em(f, "  ret %s %s", rty, val);
    *done = true; return true;
  }
  if (atom_eq(it[0], "abort")) {
    em(f, "  call void @anl_str_cleanup()");
    em(f, "  call void @abort()");
    em(f, "  unreachable");
    *done = true; return true;
  }
  if (atom_eq(it[0], "switch")) {
    if (len < 3) return bfail(b, t, "invalid switch");
    char *ty = NULL, *val = NULL;
    if (!resolve_operand(f, it[1], &ty, &val, NULL)) return false;
    if (strcmp(ty, "i1") == 0) {
      char *tt = NULL, *tf = NULL;
      for (size_t i = 2; i < len; ++i) {
        const anl_sexpr *c = it[i];
        if (!is_list(c) || c->as.list.len < 2) continue;
        if (atom_eq(c->as.list.items[0], "case") && c->as.list.len == 3) {
          char *lab = label_target(b, c->as.list.items[2]);
          if (atom_eq(c->as.list.items[1], "true")) tt = lab;
          else tf = lab;
        } else if (atom_eq(c->as.list.items[0], "default") && c->as.list.len == 2) {
          char *lab = label_target(b, c->as.list.items[1]);
          if (!tt) tt = lab;
          if (!tf) tf = lab;
        }
      }
      if (!tt || !tf) return bfail(b, t, "bool switch needs both branches");
      em(f, "  br i1 %s, label %s, label %s", val, tt, tf);
      *done = true; return true;
    }
    char *def = "%bb_anl_unreachable";
    anl_buf cases; anl_buf_init(&cases);
    for (size_t i = 2; i < len; ++i) {
      const anl_sexpr *c = it[i];
      if (!is_list(c) || c->as.list.len < 2) continue;
      if (atom_eq(c->as.list.items[0], "default") && c->as.list.len == 2) {
        def = label_target(b, c->as.list.items[1]);
      } else if (atom_eq(c->as.list.items[0], "case") && c->as.list.len == 3) {
        char *lab = label_target(b, c->as.list.items[2]);
        if (!lab) { anl_buf_free(&cases); return bfail(b, c, "invalid switch case"); }
        if (!b_append(b, &cases, "\n    %s %.*s, label %s", ty,
                      (int)c->as.list.items[1]->as.atom.len,
                      c->as.list.items[1]->as.atom.data, lab)) {
          anl_buf_free(&cases); return false;
        }
      }
    }
    em(f, "  switch %s %s, label %s [%.*s\n  ]", ty, val, def,
       (int)cases.len, cases.data ? (char *)cases.data : "");
    anl_buf_free(&cases);
    *done = true; return true;
  }
  return true;
}

static bool emit_block(bfn *f, const anl_sexpr *block) {
  bctx *b = f->b;
  if (!is_list(block) || block->as.list.len < 2 || !is_atom(block->as.list.items[1]))
    return bfail(b, block, "invalid block");
  char *l = label_target(b, block->as.list.items[1]);
  if (!l) return bfail(b, block, "invalid block label");
  em(f, "%s:", l + 1);
  for (size_t i = 2; i < block->as.list.len; ++i) {
    const anl_sexpr *op = block->as.list.items[i];
    if (!is_list(op) || op->as.list.len == 0) return bfail(b, op, "invalid block item");
    dbg_set_node(f, op);
    const anl_sexpr *h = op->as.list.items[0];
    if (atom_eq(h, "return") || atom_eq(h, "br") || atom_eq(h, "switch") ||
        atom_eq(h, "abort")) {
      bool done = false;
      if (!emit_terminator(f, op, &done) || !done) return false;
      break;
    }
    if (atom_eq(h, "let")) {
      if (op->as.list.len != 3) return bfail(b, op, "invalid let");
      size_t ti = 0;
      if (!temp_index(op->as.list.items[1], &ti))
        return bfail(b, op, "invalid temporary index");
      char *ty = NULL, *val = NULL;
      const anl_sexpr *cty = NULL, *deref = NULL, *pay = NULL, *payd = NULL;
      const anl_ffi_type_desc *fdesc = NULL;
      const anl_ffi_binding *fbind = NULL;
      const anl_ffi_function *ffn = NULL;
      char *modh = NULL;
      if (!lower_op(f, op->as.list.items[2], &ty, &val, &cty, &deref, &pay, &payd,
                    &fdesc, &fbind, &ffn, &modh))
        return false;
      if (ty == NULL || val == NULL) return bfail(b, op, "instruction produced no value");
      f->temp_type[ti] = ty;
      f->temp_value[ti] = val;
      f->temp_ctype[ti] = cty;
      f->temp_deref[ti] = deref;
      f->temp_payload[ti] = pay;
      f->temp_payload_deref[ti] = payd;
      f->temp_ffi_desc[ti] = fdesc;
      f->temp_ffi_bind[ti] = fbind;
      f->temp_ffi_fn[ti] = ffn;
      f->temp_module_handle[ti] = modh;
    } else {
      char *ty = NULL, *val = NULL;
      const anl_sexpr *cty = NULL, *deref = NULL, *pay = NULL, *payd = NULL;
      const anl_ffi_type_desc *fdesc = NULL;
      const anl_ffi_binding *fbind = NULL;
      const anl_ffi_function *ffn = NULL;
      char *modh = NULL;
      if (!lower_op(f, op, &ty, &val, &cty, &deref, &pay, &payd, &fdesc, &fbind,
                    &ffn, &modh))
        return false;
    }
  }
  return true;
}

static bool add_local_entry(bfn *f, const anl_sexpr *pair, size_t *out_index) {
  if (!is_list(pair) || pair->as.list.len != 2 || !is_atom(pair->as.list.items[0]) ||
      (!is_list(pair->as.list.items[1]) && !is_atom(pair->as.list.items[1])))
    return bfail(f->b, pair, "invalid local declaration");
  if (f->local_count >= 256) return bfail(f->b, pair, "too many locals");
  blocal *loc = &f->locals[f->local_count];
  loc->name = pair->as.list.items[0];
  loc->type = pair->as.list.items[1];
  loc->decl = pair;
  loc->lltype = lltype(f->b, loc->type);
  if (!loc->lltype) return false;
  loc->slot = afmt(f->b, "%%slot_%.*s", (int)loc->name->as.atom.len,
                   loc->name->as.atom.data);
  if (!loc->slot) return false;
  *out_index = f->local_count++;
  return true;
}

static const anl_checked_instance *dbg_find_instance(bctx *b,
                                                     const anl_sexpr *name) {
  if (b->dbg == NULL || b->dbg->instances == NULL || !is_atom(name)) {
    return NULL;
  }
  for (size_t i = 0; i < b->dbg->instance_count; ++i) {
    const anl_checked_instance *inst = &b->dbg->instances[i];
    if (inst->is_type) continue;
    if (inst->symbol_len == name->as.atom.len &&
        memcmp(inst->symbol, name->as.atom.data, inst->symbol_len) == 0) {
      return inst;
    }
  }
  return NULL;
}

static bool emit_function(bctx *b, const anl_sexpr *fn, anl_buf *out) {
  if (fn->as.list.len < 2 || !is_atom(fn->as.list.items[1]))
    return bfail(b, fn, "invalid function declaration");
  const anl_sexpr *params = fn_part(fn, "params");
  const anl_sexpr *ret = fn_part(fn, "ret");
  const anl_sexpr *locals = fn_part(fn, "locals");
  const anl_sexpr *blocks = fn_part(fn, "blocks");
  if (!params || !ret || ret->as.list.len != 2)
    return bfail(b, fn, "invalid function signature");
  if (!blocks) return true; /* declaration only */
  bfn f;
  memset(&f, 0, sizeof(f));
  f.b = b;
  f.decl = fn;
  f.is_main = atom_eq(fn->as.list.items[1], "main");
  f.ret_type = ret->as.list.items[1];
  anl_buf_init(&f.body);
  anl_buf_init(&f.scratch);
  anl_buf sig; anl_buf_init(&sig);
  size_t pc = 0;
  for (size_t i = 1; i < params->as.list.len; ++i) {
    size_t idx = 0;
    if (!add_local_entry(&f, params->as.list.items[i], &idx)) { anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false; }
    blocal *loc = &f.locals[idx];
    char argname[32];
    snprintf(argname, sizeof(argname), "%%arg%zu", pc);
    if (!b_append(b, &sig, "%s%s %s", pc == 0 ? "" : ", ", loc->lltype, argname)) {
      anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false;
    }
    pc += 1;
  }
  if (locals) {
    for (size_t i = 1; i < locals->as.list.len; ++i) {
      size_t idx = 0;
      if (!add_local_entry(&f, locals->as.list.items[i], &idx)) { anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false; }
    }
  }
  if (f.is_main) {
    if (!b_append(b, &sig, "%si32 %%anl_argc, ptr %%anl_argv", sig.len > 0 ? ", " : "")) {
      anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false;
    }
  }
  char *rty = lltype(b, f.ret_type);
  if (!rty) { anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false; }
  const bool is_main = atom_eq(fn->as.list.items[1], "main");
  const bool is_export = fn_part(fn, "export") != NULL;
  const bool native_export =
      b->native != NULL && b->native->module_id != NULL && !is_main &&
      native_fn_exported(b, fn->as.list.items[1]);
  const bool is_inline = fn_part(fn, "inline") != NULL &&
                         !fn_name_address_taken(b, fn->as.list.items[1]);
  if (b->dbg != NULL) {
    const char *fn_file = NULL;
    if (!dbg_fn_line(b->dbg, fn, &f.fn_line, &f.fn_col, &fn_file)) {
      /* keep the first-statement fallback or line 1 */
    }
    if (f.fn_line == 0) f.fn_line = 1;
    if (f.fn_col == 0) f.fn_col = 1;
    f.sub_file_md = b->file_md;
    if (fn_file != NULL) {
      size_t fmd = dbg_difile(b, fn_file);
      if (fmd != 0) f.sub_file_md = fmd;
    }
    f.sub_md = b->next_md++;
    size_t types_md = b->next_md++;
    size_t arglist_md = b->next_md++;
    char *fnname = afmt(b, "%.*s", (int)fn->as.list.items[1]->as.atom.len,
                        fn->as.list.items[1]->as.atom.data);
    const anl_checked_instance *dinst =
        dbg_find_instance(b, fn->as.list.items[1]);
    const char *sub_name =
        (dinst != NULL && dinst->display != NULL) ? dinst->display : fnname;
    const char *linkage_name =
        (dinst != NULL && dinst->display != NULL) ? fnname : NULL;
    if (!fnname ||
        !dbg_md_line(b, "!%zu = !DISubroutineType(types: !%zu)",
                     types_md, arglist_md) ||
        !dbg_md_line(b, "!%zu = !{null}", arglist_md) ||
        !dbg_subprogram(b, f.sub_md, sub_name, linkage_name, f.fn_line,
                        types_md, f.sub_file_md)) {
      anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false;
    }
    for (size_t i = 0; i < f.local_count; ++i) {
      f.local_var_md[i] = dbg_local_md(&f, i, i < pc ? i + 1u : 0);
      if (f.local_var_md[i] == 0) {
        anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false;
      }
    }
    f.cur_line = f.fn_line;
    f.cur_col = f.fn_col;
    f.cur_loc_md = dbg_loc_id(&f, f.fn_line, f.fn_col);
  }
  anl_buf ptypes;
  anl_buf_init(&ptypes);
  if (native_export && is_export) {
    for (size_t i = 0; i < pc; ++i) {
      if (!b_append(b, &ptypes, "%s%s", i == 0 ? "" : ", ",
                    f.locals[i].lltype)) {
        anl_buf_free(&ptypes);
        anl_buf_free(&f.scratch); anl_buf_free(&f.body);
        anl_buf_free(&sig);
        return false;
      }
    }
  }
  size_t emit_len = 0;
  const char *emit_sym = fn_ll_symbol(b, fn->as.list.items[1], &emit_len);
  if (!emit_sym) {
    anl_buf_free(&ptypes);
    anl_buf_free(&f.scratch); anl_buf_free(&f.body);
    anl_buf_free(&sig);
    return false;
  }
  const char *linkage_name_ll =
      native_export
          ? "define dso_local"
          : ((b->native != NULL && b->native->module_id != NULL && is_main)
                 ? "define internal dso_local"
                 : ((is_main || is_export) ? "define dso_local"
                                           : "define internal dso_local"));
  if (!b_append(b, out, "%s %s @%.*s(%.*s) nounwind%s",
                linkage_name_ll,
                rty, (int)emit_len, emit_sym,
                (int)sig.len, sig.data ? (char *)sig.data : "",
                is_inline ? " alwaysinline" : "")) {
    anl_buf_free(&ptypes);
    anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false;
  }
  if (b->dbg != NULL && !b_append(b, out, " !dbg !%zu", f.sub_md)) {
    anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false;
  }
  if (!b_append(b, out, " {\n")) {
    anl_buf_free(&f.scratch); anl_buf_free(&f.body); anl_buf_free(&sig); return false;
  }
  anl_buf_free(&sig);
  ssa_prepare(&f, blocks, pc);
  if (b->dbg != NULL && f.use_ssa) {
    for (size_t i = 0; i < f.local_count && i < 256u; ++i) {
      int sl = f.ssa_slot[i];
      if (sl >= 0 && (size_t)sl < 64u) f.ssa_var_md[sl] = f.local_var_md[i];
    }
  }
  em(&f, "entry:");
  if (f.is_main) {
    em(&f, "  %%anl_ac = sub i32 %%anl_argc, 1");
    em(&f, "  %%anl_ac64 = sext i32 %%anl_ac to i64");
    em(&f, "  store i64 %%anl_ac64, ptr @anl_argc");
    em(&f, "  %%anl_av = getelementptr ptr, ptr %%anl_argv, i64 1");
    em(&f, "  store ptr %%anl_av, ptr @anl_argv");
  }
  for (size_t i = 0; i < pc; ++i) {
    if (f.use_ssa && f.ssa_slot[i] >= 0) continue;
    em(&f, "  %s = alloca %s", f.locals[i].slot, f.locals[i].lltype);
    em(&f, "  store %s %%arg%zu, ptr %s", f.locals[i].lltype, i, f.locals[i].slot);
    if (b->dbg != NULL && f.local_var_md[i] != 0)
      em(&f, "  call void @llvm.dbg.declare(metadata ptr %s, metadata !%zu, metadata !DIExpression())",
         f.locals[i].slot, f.local_var_md[i]);
  }
  for (size_t i = pc; i < f.local_count; ++i) {
    if (f.use_ssa && f.ssa_slot[i] >= 0) continue;
    em(&f, "  %s = alloca %s", f.locals[i].slot, f.locals[i].lltype);
    if (b->dbg != NULL && f.local_var_md[i] != 0)
      em(&f, "  call void @llvm.dbg.declare(metadata ptr %s, metadata !%zu, metadata !DIExpression())",
         f.locals[i].slot, f.local_var_md[i]);
  }
  if (b->dbg != NULL && f.use_ssa) {
    for (size_t i = 0; i < f.local_count && i < 256u; ++i) {
      int sl = f.ssa_slot[i];
      if (sl < 0) continue;
      const char *iv = f.ssa_entry[0][sl] ? f.ssa_entry[0][sl] : "undef";
      em(&f, "  call void @llvm.dbg.value(metadata %s %s, metadata !%zu, metadata !DIExpression())",
         f.locals[i].lltype, iv, f.local_var_md[i]);
    }
  }
  size_t scratch_pos = f.body.len;
  em(&f, "  br label %%bb_entry");
  for (size_t i = 1; i < blocks->as.list.len; ++i) {
    size_t bi = i - 1u;
    ssa_begin_block(&f, bi);
    if (!emit_block(&f, blocks->as.list.items[i])) {
      anl_buf_free(&f.scratch); anl_buf_free(&f.body); return false;
    }
    if (f.use_ssa && bi < 128u) f.ssa_exit_label[bi] = f.cur_label;
    ssa_end_block(&f, bi);
  }
  if (!ssa_insert_phis(&f)) {
    anl_buf_free(&f.scratch); anl_buf_free(&f.body); return false;
  }
  if (f.scratch.len > 0) {
    anl_buf next;
    anl_buf_init(&next);
    bool ok = anl_buf_append(&next, f.body.data, scratch_pos) &&
              anl_buf_append(&next, f.scratch.data, f.scratch.len) &&
              anl_buf_append(&next, f.body.data + scratch_pos,
                             f.body.len - scratch_pos);
    if (!ok) {
      anl_buf_free(&next);
      anl_buf_free(&f.scratch);
      anl_buf_free(&f.body);
      b->oom = true;
      return false;
    }
    anl_buf_free(&f.body);
    f.body = next;
  }
  anl_buf_free(&f.scratch);
  dbg_set_node(&f, fn);
  em(&f, "bb_anl_unreachable:");
  em(&f, "  unreachable");
  if (!anl_buf_append(out, f.body.data, f.body.len)) b->oom = true;
  anl_buf_free(&f.body);
  if (!b_append(b, out, "}\n")) {
    anl_buf_free(&ptypes);
    return false;
  }
  if (native_export && is_export) {
    if (!b_append(b, out, "@%.*s = alias %s (%.*s), ptr @%.*s\n",
                  (int)fn->as.list.items[1]->as.atom.len,
                  fn->as.list.items[1]->as.atom.data, rty,
                  (int)ptypes.len,
                  ptypes.data ? (char *)ptypes.data : "",
                  (int)emit_len, emit_sym)) {
      anl_buf_free(&ptypes);
      return false;
    }
  }
  anl_buf_free(&ptypes);
  if (!b_append(b, out, "\n")) return false;
  return !b->oom && !b->failed;
}

static const char k_anl_str_join[] =
"define internal dso_local { ptr, i64 } @anl_str_join(ptr %parts, i64 %count, ptr %sepdata, i64 %seplen) nounwind {\n"
"entry:\n"
"  %total = alloca i64\n"
"  %i = alloca i64\n"
"  %pos = alloca i64\n"
"  store i64 0, ptr %total\n"
"  store i64 0, ptr %i\n"
"  br label %calc\n"
"calc:\n"
"  %ci = load i64, ptr %i\n"
"  %cc = icmp ult i64 %ci, %count\n"
"  br i1 %cc, label %calc_body, label %alloc\n"
"calc_body:\n"
"  %coff = mul i64 %ci, 16\n"
"  %cp = getelementptr i8, ptr %parts, i64 %coff\n"
"  %clp = getelementptr i8, ptr %cp, i64 8\n"
"  %cl = load i64, ptr %clp\n"
"  %ct = load i64, ptr %total\n"
"  %ct1 = add i64 %ct, %cl\n"
"  %ov1 = icmp ult i64 %ct1, %ct\n"
"  %cgt = icmp ugt i64 %ci, 0\n"
"  %csep = select i1 %cgt, i64 %seplen, i64 0\n"
"  %ct2 = add i64 %ct1, %csep\n"
"  %ov2 = icmp ult i64 %ct2, %ct1\n"
"  %cov = or i1 %ov1, %ov2\n"
"  br i1 %cov, label %calc_fail, label %calc_ok\n"
"calc_fail:\n"
"  call void @abort()\n"
"  unreachable\n"
"calc_ok:\n"
"  store i64 %ct2, ptr %total\n"
"  %cnext = add i64 %ci, 1\n"
"  store i64 %cnext, ptr %i\n"
"  br label %calc\n"
"alloc:\n"
"  %tot = load i64, ptr %total\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %tot)\n"
"  store i64 0, ptr %i\n"
"  store i64 0, ptr %pos\n"
"  br label %copy\n"
"copy:\n"
"  %ii = load i64, ptr %i\n"
"  %ic = icmp ult i64 %ii, %count\n"
"  br i1 %ic, label %copy_body, label %done\n"
"copy_body:\n"
"  %igt = icmp ugt i64 %ii, 0\n"
"  br i1 %igt, label %sep, label %part\n"
"sep:\n"
"  %spos = load i64, ptr %pos\n"
"  %sdst = getelementptr i8, ptr %buf, i64 %spos\n"
"  %sm = call ptr @memcpy(ptr %sdst, ptr %sepdata, i64 %seplen)\n"
"  %spos2 = add i64 %spos, %seplen\n"
"  store i64 %spos2, ptr %pos\n"
"  br label %part\n"
"part:\n"
"  %ioff = mul i64 %ii, 16\n"
"  %ip = getelementptr i8, ptr %parts, i64 %ioff\n"
"  %iplp = getelementptr i8, ptr %ip, i64 8\n"
"  %ipl = load i64, ptr %iplp\n"
"  %ipd = load ptr, ptr %ip\n"
"  %ppos = load i64, ptr %pos\n"
"  %pdst = getelementptr i8, ptr %buf, i64 %ppos\n"
"  %pm = call ptr @memcpy(ptr %pdst, ptr %ipd, i64 %ipl)\n"
"  %ppos2 = add i64 %ppos, %ipl\n"
"  store i64 %ppos2, ptr %pos\n"
"  %inext = add i64 %ii, 1\n"
"  store i64 %inext, ptr %i\n"
"  br label %copy\n"
"done:\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %tot, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_str_replace[] =
"define internal dso_local { ptr, i64 } @anl_str_replace(ptr %data, i64 %len, ptr %fdata, i64 %flen, ptr %tdata, i64 %tlen) nounwind {\n"
"entry:\n"
"  %zero = icmp eq i64 %flen, 0\n"
"  br i1 %zero, label %same, label %scan_init\n"
"same:\n"
"  %sr1 = insertvalue { ptr, i64 } undef, ptr %data, 0\n"
"  %sr2 = insertvalue { ptr, i64 } %sr1, i64 %len, 1\n"
"  ret { ptr, i64 } %sr2\n"
"scan_init:\n"
"  %cnt = alloca i64\n"
"  %i = alloca i64\n"
"  %pos = alloca i64\n"
"  %outl = alloca i64\n"
"  store i64 0, ptr %cnt\n"
"  store i64 0, ptr %i\n"
"  br label %scan\n"
"scan:\n"
"  %si = load i64, ptr %i\n"
"  %srem = sub i64 %len, %si\n"
"  %scan_ok = icmp uge i64 %srem, %flen\n"
"  br i1 %scan_ok, label %scan_body, label %scan_done\n"
"scan_body:\n"
"  %sptr = getelementptr i8, ptr %data, i64 %si\n"
"  %scmp = call i32 @memcmp(ptr %sptr, ptr %fdata, i64 %flen)\n"
"  %seq = icmp eq i32 %scmp, 0\n"
"  br i1 %seq, label %scan_match, label %scan_next\n"
"scan_match:\n"
"  %c1 = load i64, ptr %cnt\n"
"  %c2 = add i64 %c1, 1\n"
"  store i64 %c2, ptr %cnt\n"
"  %si1 = add i64 %si, %flen\n"
"  store i64 %si1, ptr %i\n"
"  br label %scan\n"
"scan_next:\n"
"  %si2 = add i64 %si, 1\n"
"  store i64 %si2, ptr %i\n"
"  br label %scan\n"
"scan_done:\n"
"  %cntv = load i64, ptr %cnt\n"
"  %grow = icmp uge i64 %tlen, %flen\n"
"  br i1 %grow, label %grow_blk, label %shrink_blk\n"
"grow_blk:\n"
"  %diff = sub i64 %tlen, %flen\n"
"  %mul = call { i64, i1 } @llvm.umul.with.overflow.i64(i64 %cntv, i64 %diff)\n"
"  %extra = extractvalue { i64, i1 } %mul, 0\n"
"  %mov = extractvalue { i64, i1 } %mul, 1\n"
"  %sum = call { i64, i1 } @llvm.uadd.with.overflow.i64(i64 %len, i64 %extra)\n"
"  %outlen = extractvalue { i64, i1 } %sum, 0\n"
"  %aov = extractvalue { i64, i1 } %sum, 1\n"
"  %ov = or i1 %mov, %aov\n"
"  br i1 %ov, label %fail, label %galloc\n"
"fail:\n"
"  call void @abort()\n"
"  unreachable\n"
"galloc:\n"
"  store i64 %outlen, ptr %outl\n"
"  br label %alloc\n"
"shrink_blk:\n"
"  %sdiff = sub i64 %flen, %tlen\n"
"  %sm = mul i64 %cntv, %sdiff\n"
"  %sout = sub i64 %len, %sm\n"
"  store i64 %sout, ptr %outl\n"
"  br label %alloc\n"
"alloc:\n"
"  %ol = load i64, ptr %outl\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %ol)\n"
"  store i64 0, ptr %i\n"
"  store i64 0, ptr %pos\n"
"  br label %build_loop\n"
"build_loop:\n"
"  %bi = load i64, ptr %i\n"
"  %bcond = icmp ult i64 %bi, %len\n"
"  br i1 %bcond, label %build_body, label %build_done\n"
"build_body:\n"
"  %brem = sub i64 %len, %bi\n"
"  %can = icmp uge i64 %brem, %flen\n"
"  br i1 %can, label %try, label %one\n"
"try:\n"
"  %bptr = getelementptr i8, ptr %data, i64 %bi\n"
"  %bcmp = call i32 @memcmp(ptr %bptr, ptr %fdata, i64 %flen)\n"
"  %beq = icmp eq i32 %bcmp, 0\n"
"  br i1 %beq, label %replace, label %one\n"
"replace:\n"
"  %rpos = load i64, ptr %pos\n"
"  %rdst = getelementptr i8, ptr %buf, i64 %rpos\n"
"  %rm = call ptr @memcpy(ptr %rdst, ptr %tdata, i64 %tlen)\n"
"  %rpos2 = add i64 %rpos, %tlen\n"
"  store i64 %rpos2, ptr %pos\n"
"  %rinext = add i64 %bi, %flen\n"
"  store i64 %rinext, ptr %i\n"
"  br label %build_loop\n"
"one:\n"
"  %opos = load i64, ptr %pos\n"
"  %odst = getelementptr i8, ptr %buf, i64 %opos\n"
"  %osrc = getelementptr i8, ptr %data, i64 %bi\n"
"  %omn = call ptr @memcpy(ptr %odst, ptr %osrc, i64 1)\n"
"  %opos2 = add i64 %opos, 1\n"
"  store i64 %opos2, ptr %pos\n"
"  %oinext = add i64 %bi, 1\n"
"  store i64 %oinext, ptr %i\n"
"  br label %build_loop\n"
"build_done:\n"
"  %or1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %or2 = insertvalue { ptr, i64 } %or1, i64 %ol, 1\n"
"  ret { ptr, i64 } %or2\n"
"}\n"
"\n"
;

static const char k_anl_str_pin_helpers[] =
"@anl_str_pin_freelist = internal global ptr null\n"
"@anl_str_pin_empty = internal constant [1 x i8] zeroinitializer\n"
"define internal dso_local i64 @anl_str_pin(ptr %p, i64 %len) nounwind {\n"
"entry:\n"
"  call void @anl_str_lock_acquire()\n"
"  %head = load ptr, ptr @anl_str_pin_freelist\n"
"  %isnull = icmp eq ptr %head, null\n"
"  br i1 %isnull, label %alloc, label %pop\n"
"alloc:\n"
"  %p2 = call ptr @anl_cell_alloc(i64 16)\n"
"  br label %fill\n"
"pop:\n"
"  %nextp = load ptr, ptr %head\n"
"  store ptr %nextp, ptr @anl_str_pin_freelist\n"
"  br label %fill\n"
"fill:\n"
"  %node = phi ptr [ %p2, %alloc ], [ %head, %pop ]\n"
"  store ptr %p, ptr %node\n"
"  %lp = getelementptr i8, ptr %node, i64 8\n"
"  store i64 %len, ptr %lp\n"
"  call void @anl_str_lock_release()\n"
"  %id = ptrtoint ptr %node to i64\n"
"  ret i64 %id\n"
"}\n"
"define internal dso_local void @anl_str_unpin(i64 %id) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %id, 0\n"
"  br i1 %bad, label %done, label %ok\n"
"ok:\n"
"  %node = inttoptr i64 %id to ptr\n"
"  call void @anl_str_lock_acquire()\n"
"  %head = load ptr, ptr @anl_str_pin_freelist\n"
"  store ptr %head, ptr %node\n"
"  store ptr %node, ptr @anl_str_pin_freelist\n"
"  call void @anl_str_lock_release()\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_str_pinned(i64 %id) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %id, 0\n"
"  br i1 %bad, label %empty, label %ok\n"
"empty:\n"
"  %e1 = insertvalue { ptr, i64 } undef, ptr @anl_str_pin_empty, 0\n"
"  %e2 = insertvalue { ptr, i64 } %e1, i64 0, 1\n"
"  ret { ptr, i64 } %e2\n"
"ok:\n"
"  %node = inttoptr i64 %id to ptr\n"
"  %p = load ptr, ptr %node\n"
"  %lp = getelementptr i8, ptr %node, i64 8\n"
"  %len = load i64, ptr %lp\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %p, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %len, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n";

static const char k_anl_str_concat[] =
"define internal dso_local { ptr, i64 } @anl_str_concat(ptr %a, i64 %al, ptr %b, i64 %bl) nounwind {\n"
"entry:\n"
"  %m = call { i64, i1 } @llvm.uadd.with.overflow.i64(i64 %al, i64 %bl)\n"
"  %tot = extractvalue { i64, i1 } %m, 0\n"
"  %ov = extractvalue { i64, i1 } %m, 1\n"
"  br i1 %ov, label %fail, label %alloc\n"
"fail:\n"
"  call void @abort()\n"
"  unreachable\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %tot)\n"
"  %m1 = call ptr @memcpy(ptr %buf, ptr %a, i64 %al)\n"
"  %off = getelementptr i8, ptr %buf, i64 %al\n"
"  %m2 = call ptr @memcpy(ptr %off, ptr %b, i64 %bl)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %tot, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_slice_helpers[] =
"define internal dso_local i64 @anl_slice_sum_u32(ptr %data, i64 %len) nounwind {\n"
"entry:\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %entry ], [ %next, %body ]\n"
"  %acc = phi i64 [ 0, %entry ], [ %acc2, %body ]\n"
"  %cmp = icmp ult i64 %i, %len\n"
"  br i1 %cmp, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %i, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %p\n"
"  %z = zext i32 %v to i64\n"
"  %acc2 = add i64 %acc, %z\n"
"  %next = add i64 %i, 1\n"
"  br label %loop\n"
"done:\n"
"  ret i64 %acc\n"
"}\n"
"define internal dso_local i64 @anl_slice_count_u32(ptr %data, i64 %len, i32 %val) nounwind {\n"
"entry:\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %entry ], [ %next, %body ]\n"
"  %acc = phi i64 [ 0, %entry ], [ %acc2, %body ]\n"
"  %cmp = icmp ult i64 %i, %len\n"
"  br i1 %cmp, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %i, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %p\n"
"  %eq = icmp eq i32 %v, %val\n"
"  %inc = zext i1 %eq to i64\n"
"  %acc2 = add i64 %acc, %inc\n"
"  %next = add i64 %i, 1\n"
"  br label %loop\n"
"done:\n"
"  ret i64 %acc\n"
"}\n"
"define internal dso_local i32 @anl_slice_max_u32(ptr %data, i64 %len, i32 %fallback) nounwind {\n"
"entry:\n"
"  %empty = icmp eq i64 %len, 0\n"
"  br i1 %empty, label %retfb, label %start\n"
"retfb:\n"
"  ret i32 %fallback\n"
"start:\n"
"  %first = load i32, ptr %data\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 1, %start ], [ %next, %body ]\n"
"  %best = phi i32 [ %first, %start ], [ %best2, %body ]\n"
"  %cmp = icmp ult i64 %i, %len\n"
"  br i1 %cmp, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %i, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %p\n"
"  %gt = icmp ugt i32 %v, %best\n"
"  %best2 = select i1 %gt, i32 %v, i32 %best\n"
"  %next = add i64 %i, 1\n"
"  br label %loop\n"
"done:\n"
"  ret i32 %best\n"
"}\n"
"define internal dso_local i32 @anl_slice_min_u32(ptr %data, i64 %len, i32 %fallback) nounwind {\n"
"entry:\n"
"  %empty = icmp eq i64 %len, 0\n"
"  br i1 %empty, label %retfb, label %start\n"
"retfb:\n"
"  ret i32 %fallback\n"
"start:\n"
"  %first = load i32, ptr %data\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 1, %start ], [ %next, %body ]\n"
"  %best = phi i32 [ %first, %start ], [ %best2, %body ]\n"
"  %cmp = icmp ult i64 %i, %len\n"
"  br i1 %cmp, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %i, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %p\n"
"  %lt = icmp ult i32 %v, %best\n"
"  %best2 = select i1 %lt, i32 %v, i32 %best\n"
"  %next = add i64 %i, 1\n"
"  br label %loop\n"
"done:\n"
"  ret i32 %best\n"
"}\n"
"define internal dso_local void @anl_slice_fill_u32(ptr %data, i64 %len, i64 %n, i32 %val) nounwind {\n"
"entry:\n"
"  %uc = icmp ult i64 %n, %len\n"
"  %limit = select i1 %uc, i64 %n, i64 %len\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %entry ], [ %next, %body ]\n"
"  %cmp = icmp ult i64 %i, %limit\n"
"  br i1 %cmp, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %i, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %val, ptr %p\n"
"  %next = add i64 %i, 1\n"
"  br label %loop\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local i1 @anl_slice_set_u32(ptr %data, i64 %len, i64 %idx, i32 %val) nounwind {\n"
"entry:\n"
"  %ok = icmp ult i64 %idx, %len\n"
"  br i1 %ok, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %idx, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %val, ptr %p\n"
"  br label %done\n"
"done:\n"
"  ret i1 %ok\n"
"}\n"
"define internal dso_local void @anl_slice_copy_u32(ptr %dst, i64 %dlen, ptr %src, i64 %slen, i64 %n) nounwind {\n"
"entry:\n"
"  %c1 = icmp ult i64 %n, %dlen\n"
"  %l1 = select i1 %c1, i64 %n, i64 %dlen\n"
"  %c2 = icmp ult i64 %l1, %slen\n"
"  %limit = select i1 %c2, i64 %l1, i64 %slen\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %entry ], [ %next, %body ]\n"
"  %cmp = icmp ult i64 %i, %limit\n"
"  br i1 %cmp, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %i, 4\n"
"  %sp = getelementptr i8, ptr %src, i64 %off\n"
"  %dp = getelementptr i8, ptr %dst, i64 %off\n"
"  %v = load i32, ptr %sp\n"
"  store i32 %v, ptr %dp\n"
"  %next = add i64 %i, 1\n"
"  br label %loop\n"
"done:\n"
"  ret void\n"
"}\n\n";

static const char k_anl_str_repeat[] =
"define internal dso_local { ptr, i64 } @anl_str_repeat(ptr %data, i64 %len, i64 %count) nounwind {\n"
"entry:\n"
"  %mul = call { i64, i1 } @llvm.umul.with.overflow.i64(i64 %len, i64 %count)\n"
"  %total = extractvalue { i64, i1 } %mul, 0\n"
"  %ov = extractvalue { i64, i1 } %mul, 1\n"
"  br i1 %ov, label %ovf, label %alloc\n"
"ovf:\n"
"  call void @abort()\n"
"  unreachable\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %total)\n"
"  %i = alloca i64\n"
"  store i64 0, ptr %i\n"
"  br label %loop\n"
"loop:\n"
"  %iv = load i64, ptr %i\n"
"  %c = icmp ult i64 %iv, %count\n"
"  br i1 %c, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %iv, %len\n"
"  %dst = getelementptr i8, ptr %buf, i64 %off\n"
"  %m = call ptr @memcpy(ptr %dst, ptr %data, i64 %len)\n"
"  %nxt = add i64 %iv, 1\n"
"  store i64 %nxt, ptr %i\n"
"  br label %loop\n"
"done:\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %total, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n\n";

static const char k_anl_str_trim[] =
"define internal dso_local { ptr, i64 } @anl_str_trim(ptr %data, i64 %len) nounwind {\n"
"entry:\n"
"  %s = alloca i64\n"
"  %e = alloca i64\n"
"  store i64 0, ptr %s\n"
"  store i64 %len, ptr %e\n"
"  br label %start\n"
"start:\n"
"  %sv = load i64, ptr %s\n"
"  %sc = icmp ult i64 %sv, %len\n"
"  br i1 %sc, label %start_body, label %start_done\n"
"start_body:\n"
"  %sp = getelementptr i8, ptr %data, i64 %sv\n"
"  %ch = load i8, ptr %sp\n"
"  %ws = icmp ule i8 %ch, 32\n"
"  br i1 %ws, label %start_inc, label %start_done\n"
"start_inc:\n"
"  %sn = add i64 %sv, 1\n"
"  store i64 %sn, ptr %s\n"
"  br label %start\n"
"start_done:\n"
"  %s0 = load i64, ptr %s\n"
"  br label %end\n"
"end:\n"
"  %ev = load i64, ptr %e\n"
"  %ec = icmp ugt i64 %ev, %s0\n"
"  br i1 %ec, label %end_body, label %end_done\n"
"end_body:\n"
"  %ep = sub i64 %ev, 1\n"
"  %pp = getelementptr i8, ptr %data, i64 %ep\n"
"  %ch2 = load i8, ptr %pp\n"
"  %ws2 = icmp ule i8 %ch2, 32\n"
"  br i1 %ws2, label %end_dec, label %end_done\n"
"end_dec:\n"
"  store i64 %ep, ptr %e\n"
"  br label %end\n"
"end_done:\n"
"  %s1 = load i64, ptr %s\n"
"  %e1 = load i64, ptr %e\n"
"  %dif = sub i64 %e1, %s1\n"
"  %np = getelementptr i8, ptr %data, i64 %s1\n"
"  %ir1 = insertvalue { ptr, i64 } undef, ptr %np, 0\n"
"  %ir2 = insertvalue { ptr, i64 } %ir1, i64 %dif, 1\n"
"  ret { ptr, i64 } %ir2\n"
"}\n\n";

static const char k_anl_slice_helpers2[] =
"define internal dso_local i1 @anl_slice_swap_u32(ptr %data, i64 %len, i64 %i, i64 %j) nounwind {\n"
"entry:\n"
"  %o1 = icmp ult i64 %i, %len\n"
"  %o2 = icmp ult i64 %j, %len\n"
"  %ok = and i1 %o1, %o2\n"
"  br i1 %ok, label %body, label %done\n"
"body:\n"
"  %oi = mul i64 %i, 4\n"
"  %pi = getelementptr i8, ptr %data, i64 %oi\n"
"  %oj = mul i64 %j, 4\n"
"  %pj = getelementptr i8, ptr %data, i64 %oj\n"
"  %vi = load i32, ptr %pi\n"
"  %vj = load i32, ptr %pj\n"
"  store i32 %vj, ptr %pi\n"
"  store i32 %vi, ptr %pj\n"
"  br label %done\n"
"done:\n"
"  ret i1 %ok\n"
"}\n"
"define internal dso_local void @anl_slice_reverse_u32(ptr %data, i64 %len) nounwind {\n"
"entry:\n"
"  %i = alloca i64\n"
"  %j = alloca i64\n"
"  store i64 0, ptr %i\n"
"  store i64 %len, ptr %j\n"
"  br label %loop\n"
"loop:\n"
"  %iv = load i64, ptr %i\n"
"  %jv = load i64, ptr %j\n"
"  %cmp = icmp ult i64 %iv, %jv\n"
"  br i1 %cmp, label %body, label %done\n"
"body:\n"
"  %j1 = sub i64 %jv, 1\n"
"  %oj = mul i64 %j1, 4\n"
"  %pj = getelementptr i8, ptr %data, i64 %oj\n"
"  %oi = mul i64 %iv, 4\n"
"  %pi = getelementptr i8, ptr %data, i64 %oi\n"
"  %vi = load i32, ptr %pi\n"
"  %vj = load i32, ptr %pj\n"
"  store i32 %vj, ptr %pi\n"
"  store i32 %vi, ptr %pj\n"
"  %i2 = add i64 %iv, 1\n"
"  store i64 %i2, ptr %i\n"
"  store i64 %j1, ptr %j\n"
"  br label %loop\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local void @anl_slice_sort_u32(ptr %data, i64 %len) nounwind {\n"
"entry:\n"
"  %i = alloca i64\n"
"  %j = alloca i64\n"
"  %key = alloca i32\n"
"  store i64 1, ptr %i\n"
"  br label %outer\n"
"outer:\n"
"  %iv = load i64, ptr %i\n"
"  %oc = icmp ult i64 %iv, %len\n"
"  br i1 %oc, label %body, label %done\n"
"body:\n"
"  %oi = mul i64 %iv, 4\n"
"  %pi = getelementptr i8, ptr %data, i64 %oi\n"
"  %kv = load i32, ptr %pi\n"
"  store i32 %kv, ptr %key\n"
"  %j0 = sub i64 %iv, 1\n"
"  store i64 %j0, ptr %j\n"
"  br label %inner\n"
"inner:\n"
"  %jv = load i64, ptr %j\n"
"  %jok = icmp sge i64 %jv, 0\n"
"  br i1 %jok, label %inner_body, label %inner_done\n"
"inner_body:\n"
"  %oj = mul i64 %jv, 4\n"
"  %pj = getelementptr i8, ptr %data, i64 %oj\n"
"  %vj = load i32, ptr %pj\n"
"  %keyv = load i32, ptr %key\n"
"  %gt = icmp ugt i32 %vj, %keyv\n"
"  br i1 %gt, label %shift, label %inner_done\n"
"shift:\n"
"  %jn = add i64 %jv, 1\n"
"  %ojn = mul i64 %jn, 4\n"
"  %pjn = getelementptr i8, ptr %data, i64 %ojn\n"
"  store i32 %vj, ptr %pjn\n"
"  %jm = sub i64 %jv, 1\n"
"  store i64 %jm, ptr %j\n"
"  br label %inner\n"
"inner_done:\n"
"  %keyf = load i32, ptr %key\n"
"  %jf = load i64, ptr %j\n"
"  %jp = add i64 %jf, 1\n"
"  %ojp = mul i64 %jp, 4\n"
"  %pjp = getelementptr i8, ptr %data, i64 %ojp\n"
"  store i32 %keyf, ptr %pjp\n"
"  %in = add i64 %iv, 1\n"
"  store i64 %in, ptr %i\n"
"  br label %outer\n"
"done:\n"
"  ret void\n"
"}\n\n";

static const char k_anl_str_extra1[] =
"define internal dso_local { ptr, i64 } @anl_str_trim_start(ptr %data, i64 %len) nounwind {\n"
"entry:\n"
"  %s = alloca i64\n"
"  store i64 0, ptr %s\n"
"  br label %loop\n"
"loop:\n"
"  %sv = load i64, ptr %s\n"
"  %c = icmp ult i64 %sv, %len\n"
"  br i1 %c, label %body, label %done\n"
"body:\n"
"  %p = getelementptr i8, ptr %data, i64 %sv\n"
"  %ch = load i8, ptr %p\n"
"  %ws = icmp ule i8 %ch, 32\n"
"  br i1 %ws, label %inc, label %done\n"
"inc:\n"
"  %sn = add i64 %sv, 1\n"
"  store i64 %sn, ptr %s\n"
"  br label %loop\n"
"done:\n"
"  %s0 = load i64, ptr %s\n"
"  %n = sub i64 %len, %s0\n"
"  %np = getelementptr i8, ptr %data, i64 %s0\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %np, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_str_trim_end(ptr %data, i64 %len) nounwind {\n"
"entry:\n"
"  %e = alloca i64\n"
"  store i64 %len, ptr %e\n"
"  br label %loop\n"
"loop:\n"
"  %ev = load i64, ptr %e\n"
"  %c = icmp ugt i64 %ev, 0\n"
"  br i1 %c, label %body, label %done\n"
"body:\n"
"  %ep = sub i64 %ev, 1\n"
"  %p = getelementptr i8, ptr %data, i64 %ep\n"
"  %ch = load i8, ptr %p\n"
"  %ws = icmp ule i8 %ch, 32\n"
"  br i1 %ws, label %dec, label %done\n"
"dec:\n"
"  store i64 %ep, ptr %e\n"
"  br label %loop\n"
"done:\n"
"  %e0 = load i64, ptr %e\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %data, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %e0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_str_case(ptr %data, i64 %len, i32 %upper) nounwind {\n"
"entry:\n"
"  %z = icmp eq i64 %len, 0\n"
"  %sz = select i1 %z, i64 1, i64 %len\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %sz)\n"
"  %i = alloca i64\n"
"  store i64 0, ptr %i\n"
"  br label %loop\n"
"loop:\n"
"  %iv = load i64, ptr %i\n"
"  %c = icmp ult i64 %iv, %len\n"
"  br i1 %c, label %body, label %done\n"
"body:\n"
"  %ip = getelementptr i8, ptr %data, i64 %iv\n"
"  %ch = load i8, ptr %ip\n"
"  %isup = icmp ne i32 %upper, 0\n"
"  %ge_a = icmp uge i8 %ch, 97\n"
"  %le_z = icmp ule i8 %ch, 122\n"
"  %islower = and i1 %ge_a, %le_z\n"
"  %sub = sub i8 %ch, 32\n"
"  %u1 = select i1 %islower, i8 %sub, i8 %ch\n"
"  %ge_A = icmp uge i8 %ch, 65\n"
"  %le_Z = icmp ule i8 %ch, 90\n"
"  %isupper = and i1 %ge_A, %le_Z\n"
"  %add = add i8 %ch, 32\n"
"  %l1 = select i1 %isupper, i8 %add, i8 %ch\n"
"  %res = select i1 %isup, i8 %u1, i8 %l1\n"
"  %op = getelementptr i8, ptr %buf, i64 %iv\n"
"  store i8 %res, ptr %op\n"
"  %in = add i64 %iv, 1\n"
"  store i64 %in, ptr %i\n"
"  br label %loop\n"
"done:\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %len, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
;

static const char k_anl_str_extra2[] =
"define internal dso_local i32 @anl_str_compare(ptr %a, i64 %alen, ptr %b, i64 %blen) nounwind {\n"
"entry:\n"
"  %min = icmp ult i64 %alen, %blen\n"
"  %m = select i1 %min, i64 %alen, i64 %blen\n"
"  %i = alloca i64\n"
"  store i64 0, ptr %i\n"
"  br label %loop\n"
"loop:\n"
"  %iv = load i64, ptr %i\n"
"  %c = icmp ult i64 %iv, %m\n"
"  br i1 %c, label %body, label %done\n"
"body:\n"
"  %pa = getelementptr i8, ptr %a, i64 %iv\n"
"  %pb = getelementptr i8, ptr %b, i64 %iv\n"
"  %ca = load i8, ptr %pa\n"
"  %cb = load i8, ptr %pb\n"
"  %eq = icmp eq i8 %ca, %cb\n"
"  br i1 %eq, label %next, label %diff\n"
"diff:\n"
"  %lt = icmp ult i8 %ca, %cb\n"
"  %r = select i1 %lt, i32 -1, i32 1\n"
"  ret i32 %r\n"
"next:\n"
"  %in = add i64 %iv, 1\n"
"  store i64 %in, ptr %i\n"
"  br label %loop\n"
"done:\n"
"  %l1 = icmp ult i64 %alen, %blen\n"
"  %l2 = icmp ugt i64 %alen, %blen\n"
"  %r1 = select i1 %l1, i32 -1, i32 0\n"
"  %r2 = select i1 %l2, i32 1, i32 %r1\n"
"  ret i32 %r2\n"
"}\n"
"define internal dso_local i64 @anl_str_rfind(ptr %data, i64 %len, ptr %nd, i64 %nl, i64 %start) nounwind {\n"
"entry:\n"
"  %z = icmp eq i64 %nl, 0\n"
"  br i1 %z, label %empty, label %prep\n"
"empty:\n"
"  %ok = icmp ule i64 %start, %len\n"
"  %ev = select i1 %ok, i64 %start, i64 %len\n"
"  ret i64 %ev\n"
"prep:\n"
"  %too = icmp ugt i64 %nl, %len\n"
"  br i1 %too, label %none, label %startblk\n"
"none:\n"
"  ret i64 -1\n"
"startblk:\n"
"  %maxs = sub i64 %len, %nl\n"
"  %cl = icmp ule i64 %start, %maxs\n"
"  %s0 = select i1 %cl, i64 %start, i64 %maxs\n"
"  %i = alloca i64\n"
"  store i64 %s0, ptr %i\n"
"  br label %loop\n"
"loop:\n"
"  %iv = load i64, ptr %i\n"
"  %p = getelementptr i8, ptr %data, i64 %iv\n"
"  %m = call i32 @memcmp(ptr %p, ptr %nd, i64 %nl)\n"
"  %eq = icmp eq i32 %m, 0\n"
"  br i1 %eq, label %found, label %dec\n"
"found:\n"
"  ret i64 %iv\n"
"dec:\n"
"  %zero = icmp eq i64 %iv, 0\n"
"  br i1 %zero, label %retnone, label %dec2\n"
"retnone:\n"
"  ret i64 -1\n"
"dec2:\n"
"  %in = sub i64 %iv, 1\n"
"  store i64 %in, ptr %i\n"
"  br label %loop\n"
"}\n"
"define internal dso_local i8 @anl_str_byte_at(ptr %data, i64 %len, i64 %idx) nounwind {\n"
"entry:\n"
"  %ok = icmp ult i64 %idx, %len\n"
"  br i1 %ok, label %body, label %zero\n"
"body:\n"
"  %p = getelementptr i8, ptr %data, i64 %idx\n"
"  %v = load i8, ptr %p\n"
"  ret i8 %v\n"
"zero:\n"
"  ret i8 0\n"
"}\n"
"\n"
;


static const char k_anl_str_load_le[] =
"define internal dso_local i32 @anl_str_load_u32_le(ptr %data, i64 %len, i64 %pos) nounwind alwaysinline {\n"
"entry:\n"
"  %lenok = icmp sge i64 %len, 4\n"
"  %limit = sub i64 %len, 4\n"
"  %in = icmp ule i64 %pos, %limit\n"
"  %ok = and i1 %lenok, %in\n"
"  br i1 %ok, label %load, label %zero\n"
"load:\n"
"  %p = getelementptr i8, ptr %data, i64 %pos\n"
"  %v = load i32, ptr %p, align 1\n"
"  ret i32 %v\n"
"zero:\n"
"  ret i32 0\n"
"}\n"
"define internal dso_local i64 @anl_str_load_u64_le(ptr %data, i64 %len, i64 %pos) nounwind alwaysinline {\n"
"entry:\n"
"  %lenok = icmp sge i64 %len, 8\n"
"  %limit = sub i64 %len, 8\n"
"  %in = icmp ule i64 %pos, %limit\n"
"  %ok = and i1 %lenok, %in\n"
"  br i1 %ok, label %load, label %zero\n"
"load:\n"
"  %p = getelementptr i8, ptr %data, i64 %pos\n"
"  %v = load i64, ptr %p, align 1\n"
"  ret i64 %v\n"
"zero:\n"
"  ret i64 0\n"
"}\n"
"\n";

static const char k_anl_str_find_special_helpers[] =
"declare i64 @llvm.usub.sat.i64(i64, i64)\n"
"define internal dso_local i64 @anl_str_find_special(ptr %data, i64 %len, i64 %pos, i32 %c1, i32 %c2, i32 %lo, i32 %hi) nounwind alwaysinline {\n"
"entry:\n"
"  %lim = call i64 @llvm.usub.sat.i64(i64 %len, i64 15)\n"
"  %fast = icmp ult i64 %pos, %lim\n"
"  br i1 %fast, label %vec, label %slow, !prof !900007\n"
"vec:\n"
"  %p = getelementptr i8, ptr %data, i64 %pos\n"
"  %v = load <16 x i8>, ptr %p, align 1\n"
"  %c1t = trunc i32 %c1 to i8\n"
"  %c1i = insertelement <16 x i8> undef, i8 %c1t, i32 0\n"
"  %c1s = shufflevector <16 x i8> %c1i, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %c2t = trunc i32 %c2 to i8\n"
"  %c2i = insertelement <16 x i8> undef, i8 %c2t, i32 0\n"
"  %c2s = shufflevector <16 x i8> %c2i, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %lot = trunc i32 %lo to i8\n"
"  %loi = insertelement <16 x i8> undef, i8 %lot, i32 0\n"
"  %los = shufflevector <16 x i8> %loi, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %hit = trunc i32 %hi to i8\n"
"  %rng = sub i8 %hit, %lot\n"
"  %hii = insertelement <16 x i8> undef, i8 %rng, i32 0\n"
"  %his = shufflevector <16 x i8> %hii, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %eq1 = icmp eq <16 x i8> %v, %c1s\n"
"  %eq2 = icmp eq <16 x i8> %v, %c2s\n"
"  %subv = sub <16 x i8> %v, %los\n"
"  %oob = icmp ugt <16 x i8> %subv, %his\n"
"  %o1 = or <16 x i1> %eq1, %eq2\n"
"  %oh = or <16 x i1> %o1, %oob\n"
"  %bits = bitcast <16 x i1> %oh to i16\n"
"  %m = zext i16 %bits to i32\n"
"  %any = icmp ne i32 %m, 0\n"
"  br i1 %any, label %found, label %slow, !prof !900007\n"
"found:\n"
"  %tz = call i32 @llvm.cttz.i32(i32 %m, i1 false)\n"
"  %tz64 = zext i32 %tz to i64\n"
"  %res = add i64 %pos, %tz64\n"
"  ret i64 %res\n"
"slow:\n"
"  %r = call i64 @anl_str_find_special_slow(ptr %data, i64 %len, i64 %pos, i32 %c1, i32 %c2, i32 %lo, i32 %hi) noinline\n"
"  ret i64 %r\n"
"}\n"
"\n";

static const char k_anl_str_find_special_slow_helpers[] =
"define internal dso_local i64 @anl_str_find_special_slow(ptr %data, i64 %len, i64 %pos, i32 %c1, i32 %c2, i32 %lo, i32 %hi) nounwind cold noinline {\n"
"entry:\n"
"  %neg = icmp slt i64 %pos, 0\n"
"  %ge = icmp sge i64 %pos, %len\n"
"  %bad = or i1 %neg, %ge\n"
"  br i1 %bad, label %none, label %vloop\n"
"vloop:\n"
"  %i = phi i64 [ %pos, %entry ], [ %i16, %vnext ]\n"
"  %rem = sub i64 %len, %i\n"
"  %can = icmp uge i64 %rem, 16\n"
"  br i1 %can, label %vbody, label %sloop\n"
"vbody:\n"
"  %vp = getelementptr i8, ptr %data, i64 %i\n"
"  %vv = load <16 x i8>, ptr %vp, align 1\n"
"  %sc1t = trunc i32 %c1 to i8\n"
"  %sc1i = insertelement <16 x i8> undef, i8 %sc1t, i32 0\n"
"  %sc1s = shufflevector <16 x i8> %sc1i, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %sc2t = trunc i32 %c2 to i8\n"
"  %sc2i = insertelement <16 x i8> undef, i8 %sc2t, i32 0\n"
"  %sc2s = shufflevector <16 x i8> %sc2i, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %slot = trunc i32 %lo to i8\n"
"  %sloi = insertelement <16 x i8> undef, i8 %slot, i32 0\n"
"  %slos = shufflevector <16 x i8> %sloi, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %shit = trunc i32 %hi to i8\n"
"  %srng = sub i8 %shit, %slot\n"
"  %shii = insertelement <16 x i8> undef, i8 %srng, i32 0\n"
"  %shis = shufflevector <16 x i8> %shii, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %seq1 = icmp eq <16 x i8> %vv, %sc1s\n"
"  %seq2 = icmp eq <16 x i8> %vv, %sc2s\n"
"  %ssub = sub <16 x i8> %vv, %slos\n"
"  %soob = icmp ugt <16 x i8> %ssub, %shis\n"
"  %so1 = or <16 x i1> %seq1, %seq2\n"
"  %soh = or <16 x i1> %so1, %soob\n"
"  %sbits = bitcast <16 x i1> %soh to i16\n"
"  %sm = zext i16 %sbits to i32\n"
"  %sany = icmp ne i32 %sm, 0\n"
"  br i1 %sany, label %found16, label %vnext\n"
"vnext:\n"
"  %i16 = add i64 %i, 16\n"
"  br label %vloop\n"
"found16:\n"
"  %stz = call i32 @llvm.cttz.i32(i32 %sm, i1 false)\n"
"  %stz64 = zext i32 %stz to i64\n"
"  %sres = add i64 %i, %stz64\n"
"  ret i64 %sres\n"
"sloop:\n"
"  %s = phi i64 [ %i, %vloop ], [ %snext, %snextblk ]\n"
"  %sok = icmp slt i64 %s, %len\n"
"  br i1 %sok, label %sbody, label %none\n"
"sbody:\n"
"  %sp = getelementptr i8, ptr %data, i64 %s\n"
"  %sb = load i8, ptr %sp, align 1\n"
"  %sb32 = zext i8 %sb to i32\n"
"  %beq1 = icmp eq i32 %sb32, %c1\n"
"  %beq2 = icmp eq i32 %sb32, %c2\n"
"  %blt = icmp ult i32 %sb32, %lo\n"
"  %bgt = icmp ugt i32 %sb32, %hi\n"
"  %bo1 = or i1 %beq1, %beq2\n"
"  %bo2 = or i1 %blt, %bgt\n"
"  %bo = or i1 %bo1, %bo2\n"
"  br i1 %bo, label %found1, label %snextblk\n"
"snextblk:\n"
"  %snext = add i64 %s, 1\n"
"  br label %sloop\n"
"found1:\n"
"  ret i64 %s\n"
"none:\n"
"  ret i64 -1\n"
"}\n"
"\n";

static const char k_anl_str_parse_digits8_helpers[] =
"define internal dso_local i64 @anl_str_parse_digits8(ptr %data, i64 %len, i64 %pos) nounwind alwaysinline {\n"
"entry:\n"
"  %neg = icmp slt i64 %pos, 0\n"
"  %ge = icmp sge i64 %pos, %len\n"
"  %bad = or i1 %neg, %ge\n"
"  br i1 %bad, label %zero, label %body\n"
"zero:\n"
"  ret i64 0\n"
"body:\n"
"  %rem = sub i64 %len, %pos\n"
"  %can8 = icmp sge i64 %rem, 8\n"
"  br i1 %can8, label %vec, label %sloop0\n"
"vec:\n"
"  %p = getelementptr i8, ptr %data, i64 %pos\n"
"  %x = load i64, ptr %p, align 1\n"
"  %hi = and i64 %x, -9187201950435737472\n"
"  %hiok = icmp eq i64 %hi, 0\n"
"  br i1 %hiok, label %swar, label %sloop0\n"
"swar:\n"
"  %g30 = add i64 %x, 5787213827046133840\n"
"  %ge30 = and i64 %g30, -9187201950435737472\n"
"  %l46 = add i64 %x, 5063812098665367110\n"
"  %lnot = xor i64 %l46, -1\n"
"  %le39 = and i64 %lnot, -9187201950435737472\n"
"  %dm = and i64 %ge30, %le39\n"
"  %ninv = xor i64 %dm, -1\n"
"  %non = and i64 %ninv, -9187201950435737472\n"
"  %ctz = call i64 @llvm.cttz.i64(i64 %non, i1 false)\n"
"  %k = lshr i64 %ctz, 3\n"
"  %kzero = icmp eq i64 %k, 0\n"
"  br i1 %kzero, label %zero, label %sw\n"
"sw:\n"
"  %v = and i64 %x, 1085102592571150095\n"
"  switch i64 %k, label %sloop0 [\n"
"    i64 1, label %k1\n"
"    i64 2, label %k2\n"
"    i64 3, label %k3\n"
"    i64 4, label %k4\n"
"    i64 5, label %k5\n"
"    i64 6, label %k6\n"
"    i64 7, label %k7\n"
"    i64 8, label %k8\n"
"  ]\n"
"k1:\n"
"  %k1_v = and i64 %v, 15\n"
"  %k1_psh = shl i64 %k1_v, 4\n"
"  %k1_pp = or i64 %k1_psh, 1\n"
"  ret i64 %k1_pp\n"
"k2:\n"
"  %k2_a1 = and i64 %v, 15\n"
"  %k2_a2 = lshr i64 %v, 8\n"
"  %k2_a2m = and i64 %k2_a2, 15\n"
"  %k2_a3 = mul i64 %k2_a1, 10\n"
"  %k2_v = add i64 %k2_a3, %k2_a2m\n"
"  %k2_psh = shl i64 %k2_v, 4\n"
"  %k2_pp = or i64 %k2_psh, 2\n"
"  ret i64 %k2_pp\n"
"k3:\n"
"  %k3_a1 = and i64 %v, 15\n"
"  %k3_a2 = lshr i64 %v, 8\n"
"  %k3_a2m = and i64 %k3_a2, 15\n"
"  %k3_a3 = lshr i64 %v, 16\n"
"  %k3_a3m = and i64 %k3_a3, 15\n"
"  %k3_a4 = mul i64 %k3_a1, 100\n"
"  %k3_a5 = mul i64 %k3_a2m, 10\n"
"  %k3_a6 = add i64 %k3_a4, %k3_a5\n"
"  %k3_v = add i64 %k3_a6, %k3_a3m\n"
"  %k3_psh = shl i64 %k3_v, 4\n"
"  %k3_pp = or i64 %k3_psh, 3\n"
"  ret i64 %k3_pp\n"
"k4:\n"
"  %k4_a1 = and i64 %v, 15\n"
"  %k4_a2 = lshr i64 %v, 8\n"
"  %k4_a2m = and i64 %k4_a2, 15\n"
"  %k4_a3 = lshr i64 %v, 16\n"
"  %k4_a3m = and i64 %k4_a3, 15\n"
"  %k4_a4 = lshr i64 %v, 24\n"
"  %k4_a4m = and i64 %k4_a4, 15\n"
"  %k4_p0a = mul i64 %k4_a1, 10\n"
"  %k4_p0 = add i64 %k4_p0a, %k4_a2m\n"
"  %k4_p1a = mul i64 %k4_a3m, 10\n"
"  %k4_p1 = add i64 %k4_p1a, %k4_a4m\n"
"  %k4_q = mul i64 %k4_p0, 100\n"
"  %k4_v4 = add i64 %k4_q, %k4_p1\n"
"  %k4_psh = shl i64 %k4_v4, 4\n"
"  %k4_pp = or i64 %k4_psh, 4\n"
"  ret i64 %k4_pp\n"
"k5:\n"
"  %k5_a1 = and i64 %v, 15\n"
"  %k5_a2 = lshr i64 %v, 8\n"
"  %k5_a2m = and i64 %k5_a2, 15\n"
"  %k5_a3 = lshr i64 %v, 16\n"
"  %k5_a3m = and i64 %k5_a3, 15\n"
"  %k5_a4 = lshr i64 %v, 24\n"
"  %k5_a4m = and i64 %k5_a4, 15\n"
"  %k5_p0a = mul i64 %k5_a1, 10\n"
"  %k5_p0 = add i64 %k5_p0a, %k5_a2m\n"
"  %k5_p1a = mul i64 %k5_a3m, 10\n"
"  %k5_p1 = add i64 %k5_p1a, %k5_a4m\n"
"  %k5_q = mul i64 %k5_p0, 100\n"
"  %k5_v4 = add i64 %k5_q, %k5_p1\n"
"  %k5_b1 = lshr i64 %v, 32\n"
"  %k5_b1m = and i64 %k5_b1, 15\n"
"  %k5_b2 = mul i64 %k5_v4, 10\n"
"  %k5_v = add i64 %k5_b2, %k5_b1m\n"
"  %k5_psh = shl i64 %k5_v, 4\n"
"  %k5_pp = or i64 %k5_psh, 5\n"
"  ret i64 %k5_pp\n"
"k6:\n"
"  %k6_a1 = and i64 %v, 15\n"
"  %k6_a2 = lshr i64 %v, 8\n"
"  %k6_a2m = and i64 %k6_a2, 15\n"
"  %k6_a3 = lshr i64 %v, 16\n"
"  %k6_a3m = and i64 %k6_a3, 15\n"
"  %k6_a4 = lshr i64 %v, 24\n"
"  %k6_a4m = and i64 %k6_a4, 15\n"
"  %k6_p0a = mul i64 %k6_a1, 10\n"
"  %k6_p0 = add i64 %k6_p0a, %k6_a2m\n"
"  %k6_p1a = mul i64 %k6_a3m, 10\n";

static const char k_anl_str_parse_digits8_helpers2[] =
"  %k6_p1 = add i64 %k6_p1a, %k6_a4m\n"
"  %k6_q = mul i64 %k6_p0, 100\n"
"  %k6_v4 = add i64 %k6_q, %k6_p1\n"
"  %k6_b1 = lshr i64 %v, 32\n"
"  %k6_b1m = and i64 %k6_b1, 15\n"
"  %k6_b2 = lshr i64 %v, 40\n"
"  %k6_b2m = and i64 %k6_b2, 15\n"
"  %k6_b3 = mul i64 %k6_b1m, 10\n"
"  %k6_b4 = add i64 %k6_b3, %k6_b2m\n"
"  %k6_b5 = mul i64 %k6_v4, 100\n"
"  %k6_v = add i64 %k6_b5, %k6_b4\n"
"  %k6_psh = shl i64 %k6_v, 4\n"
"  %k6_pp = or i64 %k6_psh, 6\n"
"  ret i64 %k6_pp\n"
"k7:\n"
"  %k7_a1 = and i64 %v, 15\n"
"  %k7_a2 = lshr i64 %v, 8\n"
"  %k7_a2m = and i64 %k7_a2, 15\n"
"  %k7_a3 = lshr i64 %v, 16\n"
"  %k7_a3m = and i64 %k7_a3, 15\n"
"  %k7_a4 = lshr i64 %v, 24\n"
"  %k7_a4m = and i64 %k7_a4, 15\n"
"  %k7_p0a = mul i64 %k7_a1, 10\n"
"  %k7_p0 = add i64 %k7_p0a, %k7_a2m\n"
"  %k7_p1a = mul i64 %k7_a3m, 10\n"
"  %k7_p1 = add i64 %k7_p1a, %k7_a4m\n"
"  %k7_q = mul i64 %k7_p0, 100\n"
"  %k7_v4 = add i64 %k7_q, %k7_p1\n"
"  %k7_b1 = lshr i64 %v, 32\n"
"  %k7_b1m = and i64 %k7_b1, 15\n"
"  %k7_b2 = lshr i64 %v, 40\n"
"  %k7_b2m = and i64 %k7_b2, 15\n"
"  %k7_b3 = lshr i64 %v, 48\n"
"  %k7_b3m = and i64 %k7_b3, 15\n"
"  %k7_b4 = mul i64 %k7_b1m, 10\n"
"  %k7_b5 = add i64 %k7_b4, %k7_b2m\n"
"  %k7_b6 = mul i64 %k7_v4, 100\n"
"  %k7_b7 = add i64 %k7_b6, %k7_b5\n"
"  %k7_b8 = mul i64 %k7_b7, 10\n"
"  %k7_v = add i64 %k7_b8, %k7_b3m\n"
"  %k7_psh = shl i64 %k7_v, 4\n"
"  %k7_pp = or i64 %k7_psh, 7\n"
"  ret i64 %k7_pp\n"
"k8:\n"
"  %k8_a1 = and i64 %v, 15\n"
"  %k8_a2 = lshr i64 %v, 8\n"
"  %k8_a2m = and i64 %k8_a2, 15\n"
"  %k8_a3 = lshr i64 %v, 16\n"
"  %k8_a3m = and i64 %k8_a3, 15\n"
"  %k8_a4 = lshr i64 %v, 24\n"
"  %k8_a4m = and i64 %k8_a4, 15\n"
"  %k8_p0a = mul i64 %k8_a1, 10\n"
"  %k8_p0 = add i64 %k8_p0a, %k8_a2m\n"
"  %k8_p1a = mul i64 %k8_a3m, 10\n"
"  %k8_p1 = add i64 %k8_p1a, %k8_a4m\n"
"  %k8_q = mul i64 %k8_p0, 100\n"
"  %k8_v4 = add i64 %k8_q, %k8_p1\n"
"  %k8_b1 = lshr i64 %v, 32\n"
"  %k8_b1m = and i64 %k8_b1, 15\n"
"  %k8_b2 = lshr i64 %v, 40\n"
"  %k8_b2m = and i64 %k8_b2, 15\n"
"  %k8_b3 = lshr i64 %v, 48\n"
"  %k8_b3m = and i64 %k8_b3, 15\n"
"  %k8_b4 = lshr i64 %v, 56\n"
"  %k8_b4m = and i64 %k8_b4, 15\n"
"  %k8_c1 = mul i64 %k8_b1m, 10\n"
"  %k8_c2 = add i64 %k8_c1, %k8_b2m\n"
"  %k8_c3 = mul i64 %k8_b3m, 10\n"
"  %k8_c4 = add i64 %k8_c3, %k8_b4m\n"
"  %k8_c5 = mul i64 %k8_c2, 100\n"
"  %k8_c6 = add i64 %k8_c5, %k8_c4\n"
"  %k8_c7 = mul i64 %k8_v4, 10000\n"
"  %k8_v = add i64 %k8_c7, %k8_c6\n"
"  %k8_psh = shl i64 %k8_v, 4\n"
"  %k8_pp = or i64 %k8_psh, 8\n"
"  ret i64 %k8_pp\n"
"sloop0:\n"
"  br label %sloop\n"
"sloop:\n"
"  %sj = phi i64 [ 0, %sloop0 ], [ %sj2, %scont ]\n"
"  %sval = phi i64 [ 0, %sloop0 ], [ %sval2, %scont ]\n"
"  %idx = add i64 %pos, %sj\n"
"  %in = icmp slt i64 %idx, %len\n"
"  br i1 %in, label %sbody, label %sdone\n"
"sbody:\n"
"  %bp = getelementptr i8, ptr %data, i64 %idx\n"
"  %bb = load i8, ptr %bp, align 1\n"
"  %b32 = zext i8 %bb to i32\n"
"  %sd = sub i32 %b32, 48\n"
"  %isd = icmp ult i32 %sd, 10\n"
"  br i1 %isd, label %sacc, label %sdone\n"
"sacc:\n"
"  %sd64 = zext i32 %sd to i64\n"
"  %smul = mul i64 %sval, 10\n"
"  %sval2 = add i64 %smul, %sd64\n"
"  %sj2 = add i64 %sj, 1\n"
"  %smore = icmp ult i64 %sj2, 8\n"
"  br i1 %smore, label %scont, label %sdone\n"
"scont:\n"
"  br label %sloop\n"
"sdone:\n"
"  %scnt = phi i64 [ %sj, %sloop ], [ %sj, %sbody ], [ %sj2, %sacc ]\n"
"  %sv = phi i64 [ %sval, %sloop ], [ %sval, %sbody ], [ %sval2, %sacc ]\n"
"  %ssz = icmp eq i64 %scnt, 0\n"
"  br i1 %ssz, label %zero2, label %spack\n"
"zero2:\n"
"  ret i64 0\n"
"spack:\n"
"  %ssh = shl i64 %sv, 4\n"
"  %sp = or i64 %ssh, %scnt\n"
"  ret i64 %sp\n"
"}\n"
"\n";

static const char k_anl_str_scan_quoted_helpers[] =
"define internal dso_local i64 @anl_str_scan_quoted(ptr %data, i64 %len, i64 %pos, i32 %quote, i32 %esc, i32 %lo, i32 %hi) nounwind alwaysinline {\n"
"entry:\n"
"  %lim = call i64 @llvm.usub.sat.i64(i64 %len, i64 15)\n"
"  %fast = icmp ult i64 %pos, %lim\n"
"  br i1 %fast, label %vec, label %slow, !prof !900007\n"
"vec:\n"
"  %p = getelementptr i8, ptr %data, i64 %pos\n"
"  %v = load <16 x i8>, ptr %p, align 1\n"
"  %qt = trunc i32 %quote to i8\n"
"  %qi = insertelement <16 x i8> undef, i8 %qt, i32 0\n"
"  %qs = shufflevector <16 x i8> %qi, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %et = trunc i32 %esc to i8\n"
"  %ei = insertelement <16 x i8> undef, i8 %et, i32 0\n"
"  %es = shufflevector <16 x i8> %ei, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %lt = trunc i32 %lo to i8\n"
"  %li = insertelement <16 x i8> undef, i8 %lt, i32 0\n"
"  %ls = shufflevector <16 x i8> %li, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %ht = trunc i32 %hi to i8\n"
"  %rng = sub i8 %ht, %lt\n"
"  %hi282 = insertelement <16 x i8> undef, i8 %rng, i32 0\n"
"  %rs = shufflevector <16 x i8> %hi282, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %eqq = icmp eq <16 x i8> %v, %qs\n"
"  %eqe = icmp eq <16 x i8> %v, %es\n"
"  %subv = sub <16 x i8> %v, %ls\n"
"  %oob = icmp ugt <16 x i8> %subv, %rs\n"
"  %o1 = or <16 x i1> %eqq, %eqe\n"
"  %oh = or <16 x i1> %o1, %oob\n"
"  %bits = bitcast <16 x i1> %oh to i16\n"
"  %m = zext i16 %bits to i32\n"
"  %any = icmp ne i32 %m, 0\n"
"  br i1 %any, label %found, label %slow, !prof !900007\n"
"found:\n"
"  %tz = call i32 @llvm.cttz.i32(i32 %m, i1 false)\n"
"  %tz64 = zext i32 %tz to i64\n"
"  %idx = add i64 %pos, %tz64\n"
"  %qbits16 = bitcast <16 x i1> %eqq to i16\n"
"  %qbits = zext i16 %qbits16 to i32\n"
"  %bit = shl i32 1, %tz\n"
"  %isq = and i32 %qbits, %bit\n"
"  %isqz = icmp ne i32 %isq, 0\n"
"  %nidx = add i64 %idx, 1\n"
"  %neg = sub i64 0, %nidx\n"
"  %res = select i1 %isqz, i64 %nidx, i64 %neg\n"
"  ret i64 %res\n"
"slow:\n"
"  %r = call i64 @anl_str_scan_quoted_slow(ptr %data, i64 %len, i64 %pos, i32 %quote, i32 %esc, i32 %lo, i32 %hi) noinline cold\n"
"  ret i64 %r\n"
"}\n"
"\n";

static const char k_anl_str_scan_quoted_slow_helpers[] =
"define internal dso_local i64 @anl_str_scan_quoted_slow(ptr %data, i64 %len, i64 %pos, i32 %quote, i32 %esc, i32 %lo, i32 %hi) nounwind cold noinline {\n"
"entry:\n"
"  %neg = icmp slt i64 %pos, 0\n"
"  %ge = icmp sge i64 %pos, %len\n"
"  %bad = or i1 %neg, %ge\n"
"  br i1 %bad, label %none, label %vloop\n"
"vloop:\n"
"  %i = phi i64 [ %pos, %entry ], [ %i16, %vnext ]\n"
"  %rem = sub i64 %len, %i\n"
"  %can = icmp uge i64 %rem, 16\n"
"  br i1 %can, label %vbody, label %sloop\n"
"vbody:\n"
"  %vp = getelementptr i8, ptr %data, i64 %i\n"
"  %vv = load <16 x i8>, ptr %vp, align 1\n"
"  %sqt = trunc i32 %quote to i8\n"
"  %sqi = insertelement <16 x i8> undef, i8 %sqt, i32 0\n"
"  %sqs = shufflevector <16 x i8> %sqi, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %set = trunc i32 %esc to i8\n"
"  %sei = insertelement <16 x i8> undef, i8 %set, i32 0\n"
"  %ses = shufflevector <16 x i8> %sei, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %slt = trunc i32 %lo to i8\n"
"  %sli = insertelement <16 x i8> undef, i8 %slt, i32 0\n"
"  %sls = shufflevector <16 x i8> %sli, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %sht = trunc i32 %hi to i8\n"
"  %srng = sub i8 %sht, %slt\n"
"  %shi = insertelement <16 x i8> undef, i8 %srng, i32 0\n"
"  %srs = shufflevector <16 x i8> %shi, <16 x i8> undef, <16 x i32> zeroinitializer\n"
"  %seq1 = icmp eq <16 x i8> %vv, %sqs\n"
"  %seq2 = icmp eq <16 x i8> %vv, %ses\n"
"  %ssub = sub <16 x i8> %vv, %sls\n"
"  %soob = icmp ugt <16 x i8> %ssub, %srs\n"
"  %so1 = or <16 x i1> %seq1, %seq2\n"
"  %soh = or <16 x i1> %so1, %soob\n"
"  %sbits = bitcast <16 x i1> %soh to i16\n"
"  %sm = zext i16 %sbits to i32\n"
"  %sany = icmp ne i32 %sm, 0\n"
"  br i1 %sany, label %found16, label %vnext\n"
"vnext:\n"
"  %i16 = add i64 %i, 16\n"
"  br label %vloop\n"
"found16:\n"
"  %stz = call i32 @llvm.cttz.i32(i32 %sm, i1 false)\n"
"  %stz64 = zext i32 %stz to i64\n"
"  %sidx = add i64 %i, %stz64\n"
"  %sidx1 = add i64 %sidx, 1\n"
"  %sneg = sub i64 0, %sidx1\n"
"  %sqbits16 = bitcast <16 x i1> %seq1 to i16\n"
"  %sqbits = zext i16 %sqbits16 to i32\n"
"  %sbit = shl i32 1, %stz\n"
"  %sisq = and i32 %sqbits, %sbit\n"
"  %sisqz = icmp ne i32 %sisq, 0\n"
"  %sres = select i1 %sisqz, i64 %sidx1, i64 %sneg\n"
"  ret i64 %sres\n"
"sloop:\n"
"  %s = phi i64 [ %i, %vloop ], [ %snext, %snextblk ]\n"
"  %sok = icmp slt i64 %s, %len\n"
"  br i1 %sok, label %sbody, label %none\n"
"sbody:\n"
"  %sp = getelementptr i8, ptr %data, i64 %s\n"
"  %sb = load i8, ptr %sp, align 1\n"
"  %sb32 = zext i8 %sb to i32\n"
"  %isqscalar = icmp eq i32 %sb32, %quote\n"
"  %isp = add i64 %s, 1\n"
"  %ineg = sub i64 0, %isp\n"
"  br i1 %isqscalar, label %foundq, label %chkother\n"
"chkother:\n"
"  %beq = icmp eq i32 %sb32, %esc\n"
"  %blt = icmp ult i32 %sb32, %lo\n"
"  %bgt = icmp ugt i32 %sb32, %hi\n"
"  %bo1 = or i1 %beq, %blt\n"
"  %bo = or i1 %bo1, %bgt\n"
"  br i1 %bo, label %foundo, label %snextblk\n"
"foundq:\n"
"  ret i64 %isp\n"
"foundo:\n"
"  ret i64 %ineg\n"
"snextblk:\n"
"  %snext = add i64 %s, 1\n"
"  br label %sloop\n"
"none:\n"
"  ret i64 0\n"
"}\n"
"\n";

static const char k_anl_simd_helpers[] =
"define internal dso_local <16 x i8> @anl_simd_load_str16(ptr %data, i64 %len, i64 %off) nounwind alwaysinline {\n"
"entry:\n"
"  %lenok = icmp uge i64 %len, 16\n"
"  %maxoff = sub i64 %len, 16\n"
"  %inrange = icmp ule i64 %off, %maxoff\n"
"  %fast = and i1 %lenok, %inrange\n"
"  br i1 %fast, label %fast_block, label %slow\n"
"fast_block:\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load <16 x i8>, ptr %p, align 1\n"
"  ret <16 x i8> %v\n"
"slow:\n"
"  %r = call <16 x i8> @anl_simd_load_str16_slow(ptr %data, i64 %len, i64 %off) noinline\n"
"  ret <16 x i8> %r\n"
"}\n"
"define internal dso_local <16 x i8> @anl_simd_load_str16_slow(ptr %data, i64 %len, i64 %off) nounwind {\n"
"entry:\n"
"  %buf = alloca [16 x i8], align 1\n"
"  %offok = icmp ult i64 %off, %len\n"
"  %rem = sub i64 %len, %off\n"
"  %limit = select i1 %offok, i64 %rem, i64 0\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %entry ], [ %next, %store_done ]\n"
"  %valid = icmp ult i64 %i, %limit\n"
"  br i1 %valid, label %load_byte, label %zero_byte\n"
"load_byte:\n"
"  %idx = add i64 %off, %i\n"
"  %bp = getelementptr i8, ptr %data, i64 %idx\n"
"  %b = load i8, ptr %bp\n"
"  br label %store_done\n"
"zero_byte:\n"
"  br label %store_done\n"
"store_done:\n"
"  %byte = phi i8 [ %b, %load_byte ], [ 0, %zero_byte ]\n"
"  %dst = getelementptr i8, ptr %buf, i64 %i\n"
"  store i8 %byte, ptr %dst\n"
"  %next = add i64 %i, 1\n"
"  %done = icmp eq i64 %next, 16\n"
"  br i1 %done, label %finish, label %loop\n"
"finish:\n"
"  %res = load <16 x i8>, ptr %buf, align 1\n"
"  ret <16 x i8> %res\n"
"}\n"
"\n";

static const char k_anl_simd_load32[] =
"define internal dso_local <32 x i8> @anl_simd_load_str32(ptr %data, i64 %len, i64 %off) nounwind {\n"
"entry:\n"
"  %lenok = icmp uge i64 %len, 32\n"
"  %maxoff = sub i64 %len, 32\n"
"  %inrange = icmp ule i64 %off, %maxoff\n"
"  %fast = and i1 %lenok, %inrange\n"
"  br i1 %fast, label %fast_block, label %slow\n"
"fast_block:\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load <32 x i8>, ptr %p, align 1\n"
"  ret <32 x i8> %v\n"
"slow:\n"
"  %buf = alloca [32 x i8], align 1\n"
"  %offok = icmp ult i64 %off, %len\n"
"  %rem = sub i64 %len, %off\n"
"  %limit = select i1 %offok, i64 %rem, i64 0\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %slow ], [ %next, %store_done ]\n"
"  %valid = icmp ult i64 %i, %limit\n"
"  br i1 %valid, label %load_byte, label %zero_byte\n"
"load_byte:\n"
"  %idx = add i64 %off, %i\n"
"  %bp = getelementptr i8, ptr %data, i64 %idx\n"
"  %b = load i8, ptr %bp\n"
"  br label %store_done\n"
"zero_byte:\n"
"  br label %store_done\n"
"store_done:\n"
"  %byte = phi i8 [ %b, %load_byte ], [ 0, %zero_byte ]\n"
"  %dst = getelementptr i8, ptr %buf, i64 %i\n"
"  store i8 %byte, ptr %dst\n"
"  %next = add i64 %i, 1\n"
"  %done = icmp eq i64 %next, 32\n"
"  br i1 %done, label %finish, label %loop\n"
"finish:\n"
"  %res = load <32 x i8>, ptr %buf, align 1\n"
"  ret <32 x i8> %res\n"
"}\n"
"\n";

static const char k_anl_simd_shuffle_scalar[] =
"define internal dso_local <16 x i8> @anl_simd_shuffle16_scalar(<16 x i8> %v, <16 x i8> %m) nounwind {\n"
"entry:\n"
"  %buf = alloca [16 x i8], align 1\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %entry ], [ %next, %loop ]\n"
"  %mb = extractelement <16 x i8> %m, i64 %i\n"
"  %hi = and i8 %mb, -128\n"
"  %iszero = icmp ne i8 %hi, 0\n"
"  %idx8 = and i8 %mb, 15\n"
"  %idx = zext i8 %idx8 to i64\n"
"  %vb = extractelement <16 x i8> %v, i64 %idx\n"
"  %res = select i1 %iszero, i8 0, i8 %vb\n"
"  %p = getelementptr i8, ptr %buf, i64 %i\n"
"  store i8 %res, ptr %p\n"
"  %next = add i64 %i, 1\n"
"  %done = icmp eq i64 %next, 16\n"
"  br i1 %done, label %finish, label %loop\n"
"finish:\n"
"  %r = load <16 x i8>, ptr %buf, align 1\n"
"  ret <16 x i8> %r\n"
"}\n"
"\n";

static const char k_anl_slice_search[] =
"define internal dso_local i64 @anl_slice_index_of_u32(ptr %data, i64 %len, i32 %key) nounwind {\n"
"entry:\n"
"  %i = alloca i64\n"
"  store i64 0, ptr %i\n"
"  br label %loop\n"
"loop:\n"
"  %iv = load i64, ptr %i\n"
"  %c = icmp ult i64 %iv, %len\n"
"  br i1 %c, label %body, label %none\n"
"body:\n"
"  %off = mul i64 %iv, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %p\n"
"  %eq = icmp eq i32 %v, %key\n"
"  br i1 %eq, label %found, label %next\n"
"found:\n"
"  ret i64 %iv\n"
"next:\n"
"  %in = add i64 %iv, 1\n"
"  store i64 %in, ptr %i\n"
"  br label %loop\n"
"none:\n"
"  ret i64 -1\n"
"}\n"
"define internal dso_local i64 @anl_slice_last_index_of_u32(ptr %data, i64 %len, i32 %key) nounwind {\n"
"entry:\n"
"  %i = alloca i64\n"
"  store i64 %len, ptr %i\n"
"  br label %loop\n"
"loop:\n"
"  %iv = load i64, ptr %i\n"
"  %c = icmp ugt i64 %iv, 0\n"
"  br i1 %c, label %body, label %none\n"
"body:\n"
"  %ip = sub i64 %iv, 1\n"
"  %off = mul i64 %ip, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %p\n"
"  %eq = icmp eq i32 %v, %key\n"
"  br i1 %eq, label %found, label %next\n"
"found:\n"
"  ret i64 %ip\n"
"next:\n"
"  store i64 %ip, ptr %i\n"
"  br label %loop\n"
"none:\n"
"  ret i64 -1\n"
"}\n"
"define internal dso_local i64 @anl_slice_binary_search_u32(ptr %data, i64 %len, i32 %key) nounwind {\n"
"entry:\n"
"  %lo = alloca i64\n"
"  %hi = alloca i64\n"
"  store i64 0, ptr %lo\n"
"  store i64 %len, ptr %hi\n"
"  br label %loop\n"
"loop:\n"
"  %lv = load i64, ptr %lo\n"
"  %hv = load i64, ptr %hi\n"
"  %c = icmp ult i64 %lv, %hv\n"
"  br i1 %c, label %body, label %none\n"
"body:\n"
"  %sum = add i64 %lv, %hv\n"
"  %mid = lshr i64 %sum, 1\n"
"  %off = mul i64 %mid, 4\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %p\n"
"  %eq = icmp eq i32 %v, %key\n"
"  br i1 %eq, label %found, label %cont\n"
"found:\n"
"  ret i64 %mid\n"
"cont:\n"
"  %lt = icmp ult i32 %v, %key\n"
"  br i1 %lt, label %lower, label %higher\n"
"lower:\n"
"  %nlo = add i64 %mid, 1\n"
"  store i64 %nlo, ptr %lo\n"
"  br label %loop\n"
"higher:\n"
"  store i64 %mid, ptr %hi\n"
"  br label %loop\n"
"none:\n"
"  ret i64 -1\n"
"}\n"
"\n"
;

static const char k_anl_str_from_u64[] =
"define internal dso_local { ptr, i64 } @anl_str_from_u64(i64 %value) nounwind {\n"
"entry:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 20)\n"
"  %pos = alloca i64\n"
"  store i64 20, ptr %pos\n"
"  %zero = icmp eq i64 %value, 0\n"
"  br i1 %zero, label %zcase, label %loop\n"
"zcase:\n"
"  %zpos = sub i64 20, 1\n"
"  %zp = getelementptr i8, ptr %buf, i64 %zpos\n"
"  store i8 48, ptr %zp\n"
"  %zr1 = insertvalue { ptr, i64 } undef, ptr %zp, 0\n"
"  %zr2 = insertvalue { ptr, i64 } %zr1, i64 1, 1\n"
"  ret { ptr, i64 } %zr2\n"
"loop:\n"
"  %v = phi i64 [ %value, %entry ], [ %vn, %loop ]\n"
"  %p0 = load i64, ptr %pos\n"
"  %d = urem i64 %v, 10\n"
"  %d64 = add i64 %d, 48\n"
"  %d8 = trunc i64 %d64 to i8\n"
"  %p1 = sub i64 %p0, 1\n"
"  store i64 %p1, ptr %pos\n"
"  %pp = getelementptr i8, ptr %buf, i64 %p1\n"
"  store i8 %d8, ptr %pp\n"
"  %vn = udiv i64 %v, 10\n"
"  %more = icmp ne i64 %vn, 0\n"
"  br i1 %more, label %loop, label %done\n"
"done:\n"
"  %pf = load i64, ptr %pos\n"
"  %ptr = getelementptr i8, ptr %buf, i64 %pf\n"
"  %len = sub i64 20, %pf\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %ptr, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %len, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_slice_rotate[] =
"define internal dso_local void @anl_slice_rotate_left_u32(ptr %data, i64 %len, i64 %k) nounwind {\n"
"entry:\n"
"  %zlen = icmp eq i64 %len, 0\n"
"  br i1 %zlen, label %done, label %prep\n"
"prep:\n"
"  %k0 = urem i64 %k, %len\n"
"  %z = icmp eq i64 %k0, 0\n"
"  br i1 %z, label %done, label %body\n"
"body:\n"
"  call void @anl_slice_reverse_u32(ptr %data, i64 %k0)\n"
"  %off = mul i64 %k0, 4\n"
"  %rp = getelementptr i8, ptr %data, i64 %off\n"
"  %rest = sub i64 %len, %k0\n"
"  call void @anl_slice_reverse_u32(ptr %rp, i64 %rest)\n"
"  call void @anl_slice_reverse_u32(ptr %data, i64 %len)\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local void @anl_slice_rotate_right_u32(ptr %data, i64 %len, i64 %k) nounwind {\n"
"entry:\n"
"  %zlen = icmp eq i64 %len, 0\n"
"  br i1 %zlen, label %done, label %prep\n"
"prep:\n"
"  %k0 = urem i64 %k, %len\n"
"  %z = icmp eq i64 %k0, 0\n"
"  br i1 %z, label %done, label %body\n"
"body:\n"
"  %l = sub i64 %len, %k0\n"
"  call void @anl_slice_reverse_u32(ptr %data, i64 %l)\n"
"  %off = mul i64 %l, 4\n"
"  %rp = getelementptr i8, ptr %data, i64 %off\n"
"  call void @anl_slice_reverse_u32(ptr %rp, i64 %k0)\n"
"  call void @anl_slice_reverse_u32(ptr %data, i64 %len)\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"\n"
;

static const char k_anl_alloc_helper[] =
"@anl_str_head = internal global ptr null\n"
"@anl_str_lock = internal global i32 0\n"
"@anl_argc = internal global i64 0\n"
"@anl_argv = internal global ptr null\n"
"@anl_region_tokens = internal global ptr null\n"
"define internal void @anl_str_lock_acquire() nounwind {\n"
"entry:\n"
"  br label %try\n"
"try:\n"
"  %old = atomicrmw xchg ptr @anl_str_lock, i32 1 seq_cst\n"
"  %busy = icmp ne i32 %old, 0\n"
"  br i1 %busy, label %wait, label %done\n"
"wait:\n"
"  %st = load atomic i32, ptr @anl_str_lock seq_cst, align 4\n"
"  %still = icmp ne i32 %st, 0\n"
"  br i1 %still, label %wait, label %try\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal void @anl_str_lock_release() nounwind {\n"
"entry:\n"
"  store atomic i32 0, ptr @anl_str_lock seq_cst, align 4\n"
"  ret void\n"
"}\n"
"define internal ptr @anl_alloc_or_abort(i64 %size) nounwind {\n"
"entry:\n"
"  %z = icmp eq i64 %size, 0\n"
"  %sz0 = select i1 %z, i64 1, i64 %size\n"
"  %sz = add i64 %sz0, 16\n"
"  %ov = icmp ult i64 %sz, %sz0\n"
"  br i1 %ov, label %fail, label %alloc\n"
"alloc:\n"
"  %raw = call ptr @malloc(i64 %sz)\n"
"  %null = icmp eq ptr %raw, null\n"
"  br i1 %null, label %fail, label %ok\n"
"fail:\n"
"  call void @abort()\n"
"  unreachable\n"
"ok:\n"
"  call void @anl_str_lock_acquire()\n"
"  %old = load ptr, ptr @anl_str_head\n"
"  store ptr %old, ptr %raw\n"
"  store ptr %raw, ptr @anl_str_head\n"
"  call void @anl_str_lock_release()\n"
"  %p = getelementptr i8, ptr %raw, i64 16\n"
"  ret ptr %p\n"
"}\n"
"define internal dso_local void @anl_str_cleanup() nounwind {\n"
"entry:\n"
"  call void @anl_str_lock_acquire()\n"
"  %h = load ptr, ptr @anl_str_head\n"
"  store ptr null, ptr @anl_str_head\n"
"  %rt = load ptr, ptr @anl_region_tokens\n"
"  store ptr null, ptr @anl_region_tokens\n"
"  call void @anl_str_lock_release()\n"
"  br label %loop\n"
"loop:\n"
"  %p = phi ptr [ %h, %entry ], [ %next, %body ]\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %rtloop_pre, label %body\n"
"body:\n"
"  %next = load ptr, ptr %p\n"
"  call void @free(ptr %p)\n"
"  br label %loop\n"
"rtloop_pre:\n"
"  br label %rtloop\n"
"rtloop:\n"
"  %tp = phi ptr [ %rt, %rtloop_pre ], [ %tnext, %rtbody ]\n"
"  %tisnull = icmp eq ptr %tp, null\n"
"  br i1 %tisnull, label %done, label %rtbody\n"
"rtbody:\n"
"  %tnext = load ptr, ptr %tp\n"
"  call void @anl_obj_free(ptr %tp)\n"
"  br label %rtloop\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local ptr @anl_obj_alloc_align(i64 %size, i64 %align) nounwind {\n"
"entry:\n"
"  %small = icmp ult i64 %align, 8\n"
"  %a0 = select i1 %small, i64 8, i64 %align\n"
"  %z = icmp eq i64 %size, 0\n"
"  %s0 = select i1 %z, i64 1, i64 %size\n"
"  %t1 = add i64 %s0, %a0\n"
"  %ov1 = icmp ult i64 %t1, %s0\n"
"  %rawsz = add i64 %t1, 8\n"
"  %ov2 = icmp ult i64 %rawsz, %t1\n"
"  %am1 = sub i64 %a0, 1\n"
"  %pow = and i64 %a0, %am1\n"
"  %np = icmp ne i64 %pow, 0\n"
"  %b1 = or i1 %ov1, %ov2\n"
"  %bad = or i1 %b1, %np\n"
"  br i1 %bad, label %fail, label %alloc\n"
"alloc:\n"
"  %raw = call ptr @malloc(i64 %rawsz)\n"
"  %null = icmp eq ptr %raw, null\n"
"  br i1 %null, label %fail, label %alignit\n"
"alignit:\n"
"  %rawi = ptrtoint ptr %raw to i64\n"
"  %off = add i64 %rawi, 8\n"
"  %sum = add i64 %off, %am1\n"
"  %ov3 = icmp ult i64 %sum, %off\n"
"  br i1 %ov3, label %fail, label %alignedb\n"
"alignedb:\n"
"  %neg = xor i64 %am1, -1\n";
static const char k_anl_alloc_helper_b[] =
"  %alignedi = and i64 %sum, %neg\n"
"  %aligned = inttoptr i64 %alignedi to ptr\n"
"  %back = getelementptr i8, ptr %aligned, i64 -8\n"
"  store ptr %raw, ptr %back\n"
"  ret ptr %aligned\n"
"fail:\n"
"  call void @abort()\n"
"  unreachable\n"
"}\n"
"define internal dso_local ptr @anl_cell_alloc(i64 %size) nounwind {\n"
"entry:\n"
"  %z = icmp eq i64 %size, 0\n"
"  %sz = select i1 %z, i64 1, i64 %size\n"
"  %p = call ptr @malloc(i64 %sz)\n"
"  %n = icmp eq ptr %p, null\n"
"  br i1 %n, label %fail, label %ok\n"
"fail:\n"
"  call void @abort()\n"
"  unreachable\n"
"ok:\n"
"  ret ptr %p\n"
"}\n"
"define internal dso_local void @anl_cell_free(ptr %p) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %done, label %body\n"
"body:\n"
"  call void @free(ptr %p)\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local void @anl_obj_free(ptr %p) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %done, label %body\n"
"body:\n"
"  %back = getelementptr i8, ptr %p, i64 -8\n"
"  %raw = load ptr, ptr %back\n"
"  call void @free(ptr %raw)\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local ptr @anl_shared_alloc(i64 %size, i64 %align) nounwind {\n"
"entry:\n"
"  %toobig = icmp ugt i64 %align, 32\n"
"  br i1 %toobig, label %fail, label %checksize\n"
"checksize:\n"
"  %z = icmp eq i64 %size, 0\n"
"  %s0 = select i1 %z, i64 1, i64 %size\n"
"  %tot = add i64 %s0, 32\n"
"  %ov = icmp ult i64 %tot, %s0\n"
"  br i1 %ov, label %fail, label %ok\n"
"ok:\n"
"  %base = call ptr @anl_obj_alloc_align(i64 %tot, i64 32)\n"
"  store i64 1, ptr %base, align 8\n"
"  %p = getelementptr i8, ptr %base, i64 32\n"
"  ret ptr %p\n"
"fail:\n"
"  call void @abort()\n"
"  unreachable\n"
"}\n"
"define internal dso_local void @anl_shared_retain(ptr %p) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %fail, label %ok\n"
"ok:\n"
"  %base = getelementptr i8, ptr %p, i64 -32\n"
"  %old = atomicrmw add ptr %base, i64 1 acq_rel\n"
"  %low = icmp slt i64 %old, 1\n"
"  %max = icmp eq i64 %old, 9223372036854775807\n"
"  %bad = or i1 %low, %max\n"
"  br i1 %bad, label %fail, label %done\n"
"done:\n"
"  ret void\n"
"fail:\n"
"  call void @anl_str_cleanup()\n"
"  call void @abort()\n"
"  unreachable\n"
"}\n"
"define internal dso_local ptr @anl_shared_payload(ptr %p) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %fail, label %ok\n"
"ok:\n"
"  ret ptr %p\n"
"fail:\n"
"  call void @anl_str_cleanup()\n"
"  call void @abort()\n"
"  unreachable\n"
"}\n"
"define internal dso_local ptr @anl_region_open() nounwind {\n"
"entry:\n"
"  %tok = call ptr @anl_obj_alloc_align(i64 24, i64 8)\n"
"  store ptr null, ptr %tok\n"
"  %sp = getelementptr i8, ptr %tok, i64 8\n"
"  store i64 1, ptr %sp\n"
"  %hp = getelementptr i8, ptr %tok, i64 16\n"
"  store ptr null, ptr %hp\n"
"  call void @anl_str_lock_acquire()\n"
"  %old = load ptr, ptr @anl_region_tokens\n"
"  store ptr %old, ptr %tok\n"
"  store ptr %tok, ptr @anl_region_tokens\n"
"  call void @anl_str_lock_release()\n"
"  ret ptr %tok\n"
"}\n"
"define internal dso_local ptr @anl_region_push(ptr %tok, i64 %size, i64 %align, ptr %dropfn) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %tok, null\n"
"  br i1 %isnull, label %fail, label %chkstate\n"
"chkstate:\n"
"  %sp = getelementptr i8, ptr %tok, i64 8\n";
static const char k_anl_alloc_helper_c[] =
"  %st = load i64, ptr %sp\n"
"  %isopen = icmp eq i64 %st, 1\n"
"  br i1 %isopen, label %chkargs, label %fail\n"
"chkargs:\n"
"  %alow = icmp ult i64 %align, 8\n"
"  %ahigh = icmp ugt i64 %align, 32\n"
"  %am1 = sub i64 %align, 1\n"
"  %pow = and i64 %align, %am1\n"
"  %np = icmp ne i64 %pow, 0\n"
"  %b1 = or i1 %alow, %ahigh\n"
"  %bad = or i1 %b1, %np\n"
"  br i1 %bad, label %fail, label %calc\n"
"calc:\n"
"  %z = icmp eq i64 %size, 0\n"
"  %s0 = select i1 %z, i64 1, i64 %size\n"
"  %tot = add i64 %s0, 32\n"
"  %ov = icmp ult i64 %tot, %s0\n"
"  br i1 %ov, label %fail, label %alloc\n"
"alloc:\n"
"  %base = call ptr @anl_obj_alloc_align(i64 %tot, i64 32)\n"
"  %hp = getelementptr i8, ptr %tok, i64 16\n"
"  %old = load ptr, ptr %hp\n"
"  store ptr %old, ptr %base\n"
"  %dp = getelementptr i8, ptr %base, i64 8\n"
"  store ptr %dropfn, ptr %dp\n"
"  store ptr %base, ptr %hp\n"
"  %payload = getelementptr i8, ptr %base, i64 32\n"
"  ret ptr %payload\n"
"fail:\n"
"  call void @anl_str_cleanup()\n"
"  call void @abort()\n"
"  unreachable\n"
"}\n"
"define internal dso_local void @anl_region_close(ptr %tok) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %tok, null\n"
"  br i1 %isnull, label %fail, label %chk\n"
"chk:\n"
"  %sp = getelementptr i8, ptr %tok, i64 8\n"
"  %st = load i64, ptr %sp\n"
"  %isopen = icmp eq i64 %st, 1\n"
"  br i1 %isopen, label %ok, label %fail\n"
"ok:\n"
"  store i64 2, ptr %sp\n"
"  %hp = getelementptr i8, ptr %tok, i64 16\n"
"  %head = load ptr, ptr %hp\n"
"  store ptr null, ptr %hp\n"
"  br label %loop\n"
"loop:\n"
"  %p = phi ptr [ %head, %ok ], [ %next, %freeit ]\n"
"  %isn = icmp eq ptr %p, null\n"
"  br i1 %isn, label %done, label %body\n"
"body:\n"
"  %next = load ptr, ptr %p\n"
"  %dp = getelementptr i8, ptr %p, i64 8\n"
"  %fn = load ptr, ptr %dp\n"
"  %hasfn = icmp ne ptr %fn, null\n"
"  br i1 %hasfn, label %dropit, label %freeit\n"
"dropit:\n"
"  %payload = getelementptr i8, ptr %p, i64 32\n"
"  call void %fn(ptr %payload)\n"
"  br label %freeit\n"
"freeit:\n"
"  call void @anl_obj_free(ptr %p)\n"
"  br label %loop\n"
"done:\n"
"  ret void\n"
"fail:\n"
"  call void @anl_str_cleanup()\n"
"  call void @abort()\n"
"  unreachable\n"
"}\n";

static const char k_anl_str_from_i64[] =
"define internal dso_local { ptr, i64 } @anl_str_from_i64(i64 %value) nounwind {\n"
"entry:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 21)\n"
"  %pos = alloca i64\n"
"  store i64 21, ptr %pos\n"
"  %neg = icmp slt i64 %value, 0\n"
"  %zero_sub = sub i64 0, %value\n"
"  %mag = select i1 %neg, i64 %zero_sub, i64 %value\n"
"  %iszero = icmp eq i64 %mag, 0\n"
"  br i1 %iszero, label %zcase, label %loop\n"
"zcase:\n"
"  %zpos = sub i64 21, 1\n"
"  %zp = getelementptr i8, ptr %buf, i64 %zpos\n"
"  store i8 48, ptr %zp\n"
"  store i64 %zpos, ptr %pos\n"
"  br label %signblock\n"
"loop:\n"
"  %v = phi i64 [ %mag, %entry ], [ %vn, %loop ]\n"
"  %p0 = load i64, ptr %pos\n"
"  %d = urem i64 %v, 10\n"
"  %d64 = add i64 %d, 48\n"
"  %d8 = trunc i64 %d64 to i8\n"
"  %p1 = sub i64 %p0, 1\n"
"  store i64 %p1, ptr %pos\n"
"  %pp = getelementptr i8, ptr %buf, i64 %p1\n"
"  store i8 %d8, ptr %pp\n"
"  %vn = udiv i64 %v, 10\n"
"  %more = icmp ne i64 %vn, 0\n"
"  br i1 %more, label %loop, label %signblock\n"
"signblock:\n"
"  %pf0 = load i64, ptr %pos\n"
"  br i1 %neg, label %addsign, label %finish\n"
"addsign:\n"
"  %ps = sub i64 %pf0, 1\n"
"  store i64 %ps, ptr %pos\n"
"  %psp = getelementptr i8, ptr %buf, i64 %ps\n"
"  store i8 45, ptr %psp\n"
"  br label %finish\n"
"finish:\n"
"  %pf = load i64, ptr %pos\n"
"  %ptr = getelementptr i8, ptr %buf, i64 %pf\n"
"  %len = sub i64 21, %pf\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %ptr, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %len, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_str_from_u64_hex[] =
"define internal dso_local { ptr, i64 } @anl_str_from_u64_hex(i64 %value) nounwind {\n"
"entry:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 16)\n"
"  %pos = alloca i64\n"
"  store i64 16, ptr %pos\n"
"  %zero = icmp eq i64 %value, 0\n"
"  br i1 %zero, label %zcase, label %loop\n"
"zcase:\n"
"  %zpos = sub i64 16, 1\n"
"  %zp = getelementptr i8, ptr %buf, i64 %zpos\n"
"  store i8 48, ptr %zp\n"
"  %zr1 = insertvalue { ptr, i64 } undef, ptr %zp, 0\n"
"  %zr2 = insertvalue { ptr, i64 } %zr1, i64 1, 1\n"
"  ret { ptr, i64 } %zr2\n"
"loop:\n"
"  %v = phi i64 [ %value, %entry ], [ %vn, %loop ]\n"
"  %p0 = load i64, ptr %pos\n"
"  %d = urem i64 %v, 16\n"
"  %isdig = icmp ult i64 %d, 10\n"
"  %d0 = add i64 %d, 48\n"
"  %d1 = add i64 %d, 87\n"
"  %dc = select i1 %isdig, i64 %d0, i64 %d1\n"
"  %d8 = trunc i64 %dc to i8\n"
"  %p1 = sub i64 %p0, 1\n"
"  store i64 %p1, ptr %pos\n"
"  %pp = getelementptr i8, ptr %buf, i64 %p1\n"
"  store i8 %d8, ptr %pp\n"
"  %vn = udiv i64 %v, 16\n"
"  %more = icmp ne i64 %vn, 0\n"
"  br i1 %more, label %loop, label %done\n"
"done:\n"
"  %pf = load i64, ptr %pos\n"
"  %ptr = getelementptr i8, ptr %buf, i64 %pf\n"
"  %len = sub i64 16, %pf\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %ptr, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %len, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_str_from_f64[] =
"define internal dso_local { ptr, i64 } @anl_str_from_f64(double %value, i32 %prec, ptr %fmt) nounwind {\n"
"entry:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 128)\n"
"  %n = call i32 (ptr, i64, ptr, ...) @snprintf(ptr %buf, i64 127, ptr %fmt, i32 %prec, double %value)\n"
"  %neg = icmp slt i32 %n, 0\n"
"  %n64 = sext i32 %n to i64\n"
"  %n0 = select i1 %neg, i64 0, i64 %n64\n"
"  %big = icmp sgt i64 %n0, 127\n"
"  %len = select i1 %big, i64 127, i64 %n0\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %len, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_file_io1[] =
"define internal dso_local i64 @anl_file_open(ptr %path, i64 %plen, ptr %mode, i64 %mlen) nounwind {\n"
"entry:\n"
"  %pc = call ptr @anl_cstr(ptr %path, i64 %plen)\n"
"  %mc = call ptr @anl_cstr(ptr %mode, i64 %mlen)\n"
"  %fp = call ptr @fopen(ptr %pc, ptr %mc)\n"
"  %isnull = icmp eq ptr %fp, null\n"
"  br i1 %isnull, label %fail, label %ok\n"
"fail:\n"
"  ret i64 -1\n"
"ok:\n"
"  %v = ptrtoint ptr %fp to i64\n"
"  ret i64 %v\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_file_read(i64 %fd, i64 %n) nounwind {\n"
"entry:\n"
"  %bad = icmp slt i64 %fd, 0\n"
"  %neg = icmp slt i64 %n, 0\n"
"  %anybad = or i1 %bad, %neg\n"
"  br i1 %anybad, label %empty, label %read\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"read:\n"
"  %fp = inttoptr i64 %fd to ptr\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %got = call i64 @fread(ptr %buf, i64 1, i64 %n, ptr %fp)\n"
"  %gneg = icmp slt i64 %got, 0\n"
"  %glen = select i1 %gneg, i64 0, i64 %got\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %glen, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local i64 @anl_file_write(i64 %fd, ptr %data, i64 %len) nounwind {\n"
"entry:\n"
"  %bad = icmp slt i64 %fd, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i64 -1\n"
"ok:\n"
"  %fp = inttoptr i64 %fd to ptr\n"
"  %w = call i64 @fwrite(ptr %data, i64 1, i64 %len, ptr %fp)\n"
"  %neg = icmp slt i64 %w, 0\n"
"  %r = select i1 %neg, i64 -1, i64 %w\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i64 @anl_file_flush(i64 %fd) nounwind {\n"
"entry:\n"
"  %bad = icmp slt i64 %fd, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i64 -1\n"
"ok:\n"
"  %fp = inttoptr i64 %fd to ptr\n"
"  %rc = call i32 @fflush(ptr %fp)\n"
"  %good = icmp eq i32 %rc, 0\n"
"  %r = select i1 %good, i64 0, i64 -1\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i64 @anl_file_close(i64 %fd) nounwind {\n"
"entry:\n"
"  %bad = icmp slt i64 %fd, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i64 -1\n"
"ok:\n"
"  %fp = inttoptr i64 %fd to ptr\n"
"  %rc = call i32 @fclose(ptr %fp)\n"
"  %good = icmp eq i32 %rc, 0\n"
"  %r = select i1 %good, i64 0, i64 -1\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i64 @anl_file_seek(i64 %fd, i64 %off, i32 %whence) nounwind {\n"
"entry:\n"
"  %bad = icmp slt i64 %fd, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i64 -1\n"
"ok:\n"
"  %fp = inttoptr i64 %fd to ptr\n"
"  %rc = call i32 @fseek(ptr %fp, i64 %off, i32 %whence)\n"
"  %good = icmp eq i32 %rc, 0\n"
"  br i1 %good, label %pos, label %fail2\n"
"fail2:\n"
"  ret i64 -1\n"
"pos:\n"
"  %p = call i64 @ftell(ptr %fp)\n"
"  ret i64 %p\n"
"}\n";

static const char k_anl_file_io2[] =
"define internal dso_local { ptr, i64 } @anl_file_read_all(ptr %path, i64 %plen, ptr %mode, i64 %mlen) nounwind {\n"
"entry:\n"
"  %pc = call ptr @anl_cstr(ptr %path, i64 %plen)\n"
"  %mc = call ptr @anl_cstr(ptr %mode, i64 %mlen)\n"
"  %fp = call ptr @fopen(ptr %pc, ptr %mc)\n"
"  %isnull = icmp eq ptr %fp, null\n"
"  br i1 %isnull, label %fail, label %open_ok\n"
"fail:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"open_ok:\n"
"  %sr = call i32 @fseek(ptr %fp, i64 0, i32 2)\n"
"  %ferr = icmp ne i32 %sr, 0\n"
"  br i1 %ferr, label %close_fail, label %size_ok\n"
"close_fail:\n"
"  %cf = call i32 @fclose(ptr %fp)\n"
"  %eb2 = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er3 = insertvalue { ptr, i64 } undef, ptr %eb2, 0\n"
"  %er4 = insertvalue { ptr, i64 } %er3, i64 0, 1\n"
"  ret { ptr, i64 } %er4\n"
"size_ok:\n"
"  %sz = call i64 @ftell(ptr %fp)\n"
"  %szneg = icmp slt i64 %sz, 0\n"
"  br i1 %szneg, label %close_fail2, label %do_read\n"
"close_fail2:\n"
"  %cf2 = call i32 @fclose(ptr %fp)\n"
"  %eb3 = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er5 = insertvalue { ptr, i64 } undef, ptr %eb3, 0\n"
"  %er6 = insertvalue { ptr, i64 } %er5, i64 0, 1\n"
"  ret { ptr, i64 } %er6\n"
"do_read:\n"
"  %rw = call i32 @fseek(ptr %fp, i64 0, i32 0)\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %sz)\n"
"  %got = call i64 @fread(ptr %buf, i64 1, i64 %sz, ptr %fp)\n"
"  %cf3 = call i32 @fclose(ptr %fp)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %got, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local i1 @anl_file_write_all(ptr %path, i64 %plen, ptr %mode, i64 %mlen, ptr %data, i64 %dlen) nounwind {\n"
"entry:\n"
"  %pc = call ptr @anl_cstr(ptr %path, i64 %plen)\n"
"  %mc = call ptr @anl_cstr(ptr %mode, i64 %mlen)\n"
"  %fp = call ptr @fopen(ptr %pc, ptr %mc)\n"
"  %isnull = icmp eq ptr %fp, null\n"
"  br i1 %isnull, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %w = call i64 @fwrite(ptr %data, i64 1, i64 %dlen, ptr %fp)\n"
"  %cl = call i32 @fclose(ptr %fp)\n"
"  %wok = icmp eq i64 %w, %dlen\n"
"  %cok = icmp eq i32 %cl, 0\n"
"  %res = and i1 %wok, %cok\n"
"  ret i1 %res\n"
"}\n"
"define internal dso_local i1 @anl_file_exists(ptr %path, i64 %plen, ptr %mode, i64 %mlen) nounwind {\n"
"entry:\n"
"  %pc = call ptr @anl_cstr(ptr %path, i64 %plen)\n"
"  %mc = call ptr @anl_cstr(ptr %mode, i64 %mlen)\n"
"  %fp = call ptr @fopen(ptr %pc, ptr %mc)\n"
"  %isnull = icmp eq ptr %fp, null\n"
"  br i1 %isnull, label %no, label %yes\n"
"no:\n"
"  ret i1 false\n"
"yes:\n"
"  %cl = call i32 @fclose(ptr %fp)\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_stdin_read(i64 %n) nounwind {\n"
"entry:\n"
"  %neg = icmp slt i64 %n, 0\n"
"  br i1 %neg, label %empty, label %read\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"read:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %in = load ptr, ptr @stdin\n"
"  %got = call i64 @fread(ptr %buf, i64 1, i64 %n, ptr %in)\n";

static const char k_anl_file_io3[] =
"  %gneg = icmp slt i64 %got, 0\n"
"  %glen = select i1 %gneg, i64 0, i64 %got\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %glen, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_stdin_read_line() nounwind {\n"
"entry:\n"
"  %lp = alloca ptr\n"
"  %cap = alloca i64\n"
"  store ptr null, ptr %lp\n"
"  store i64 0, ptr %cap\n"
"  %in = load ptr, ptr @stdin\n"
"  %n = call i64 @getline(ptr %lp, ptr %cap, ptr %in)\n"
"  %neg = icmp slt i64 %n, 0\n"
"  br i1 %neg, label %eof, label %got\n"
"eof:\n"
"  %p0 = load ptr, ptr %lp\n"
"  %nullp = icmp eq ptr %p0, null\n"
"  br i1 %nullp, label %eof2, label %eoffree\n"
"eoffree:\n"
"  call void @free(ptr %p0)\n"
"  br label %eof2\n"
"eof2:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"got:\n"
"  %line = load ptr, ptr %lp\n"
"  %gt0 = icmp sgt i64 %n, 0\n"
"  br i1 %gt0, label %stripnl, label %copy\n"
"stripnl:\n"
"  %i1 = sub i64 %n, 1\n"
"  %p1 = getelementptr i8, ptr %line, i64 %i1\n"
"  %c1 = load i8, ptr %p1\n"
"  %isnl = icmp eq i8 %c1, 10\n"
"  %n1 = select i1 %isnl, i64 %i1, i64 %n\n"
"  br label %checkcr\n"
"copy:\n"
"  br label %final\n"
"checkcr:\n"
"  %gt1 = icmp sgt i64 %n1, 0\n"
"  br i1 %gt1, label %stripcr, label %finaln\n"
"stripcr:\n"
"  %i2 = sub i64 %n1, 1\n"
"  %p2 = getelementptr i8, ptr %line, i64 %i2\n"
"  %c2 = load i8, ptr %p2\n"
"  %iscr = icmp eq i8 %c2, 13\n"
"  %n2 = select i1 %iscr, i64 %i2, i64 %n1\n"
"  br label %final\n"
"finaln:\n"
"  br label %final\n"
"final:\n"
"  %fn = phi i64 [ %n, %copy ], [ %n1, %finaln ], [ %n2, %stripcr ]\n"
"  %out = call ptr @anl_alloc_or_abort(i64 %fn)\n"
"  %cp = call ptr @memcpy(ptr %out, ptr %line, i64 %fn)\n"
"  call void @free(ptr %line)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %out, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %fn, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_stdin_read_all() nounwind {\n"
"entry:\n"
"  %cap = alloca i64\n"
"  %len = alloca i64\n"
"  %buf = alloca ptr\n"
"  store i64 4096, ptr %cap\n"
"  store i64 0, ptr %len\n"
"  %raw = call ptr @malloc(i64 4096)\n"
"  %rawz = icmp eq ptr %raw, null\n"
"  br i1 %rawz, label %oom, label %init\n"
"oom:\n"
"  call void @abort()\n"
"  unreachable\n"
"init:\n"
"  store ptr %raw, ptr %buf\n"
"  br label %loop\n"
"loop:\n"
"  %l = load i64, ptr %len\n"
"  %c = load i64, ptr %cap\n"
"  %full = icmp uge i64 %l, %c\n"
"  br i1 %full, label %grow, label %read\n"
"grow:\n"
"  %c2 = mul i64 %c, 2\n"
"  %b = load ptr, ptr %buf\n"
"  %nb = call ptr @realloc(ptr %b, i64 %c2)\n"
"  %nbz = icmp eq ptr %nb, null\n"
"  br i1 %nbz, label %oom2, label %growok\n"
"oom2:\n"
"  %b2 = load ptr, ptr %buf\n"
"  call void @free(ptr %b2)\n"
"  call void @abort()\n"
"  unreachable\n"
"growok:\n"
"  store i64 %c2, ptr %cap\n"
"  store ptr %nb, ptr %buf\n"
"  br label %loop\n"
"read:\n"
"  %l2 = load i64, ptr %len\n"
"  %c3 = load i64, ptr %cap\n"
"  %b3 = load ptr, ptr %buf\n"
"  %ptr = getelementptr i8, ptr %b3, i64 %l2\n"
"  %rem = sub i64 %c3, %l2\n"
"  %in = load ptr, ptr @stdin\n";

static const char k_anl_file_io4[] =
"  %got = call i64 @fread(ptr %ptr, i64 1, i64 %rem, ptr %in)\n"
"  %l3 = add i64 %l2, %got\n"
"  store i64 %l3, ptr %len\n"
"  %z = icmp eq i64 %got, 0\n"
"  br i1 %z, label %done, label %loop\n"
"done:\n"
"  %lf = load i64, ptr %len\n"
"  %bf = load ptr, ptr %buf\n"
"  %out = call ptr @anl_alloc_or_abort(i64 %lf)\n"
"  %cp = call ptr @memcpy(ptr %out, ptr %bf, i64 %lf)\n"
"  call void @free(ptr %bf)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %out, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %lf, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n";

static const char k_anl_io_common[] =
"define internal dso_local ptr @anl_cstr(ptr %data, i64 %len) nounwind {\n"
"entry:\n"
"  %n = add i64 %len, 1\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %nz = icmp eq i64 %len, 0\n"
"  br i1 %nz, label %term, label %copy\n"
"copy:\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %data, i64 %len)\n"
"  br label %term\n"
"term:\n"
"  %end = getelementptr i8, ptr %buf, i64 %len\n"
"  store i8 0, ptr %end\n"
"  ret ptr %buf\n"
"}\n"
"\n"
;

static const char k_anl_args_env[] =
"define internal dso_local i64 @anl_args_count() nounwind {\n"
"entry:\n"
"  %c = load i64, ptr @anl_argc\n"
"  ret i64 %c\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_args_get(i64 %idx) nounwind {\n"
"entry:\n"
"  %c = load i64, ptr @anl_argc\n"
"  %neg = icmp slt i64 %idx, 0\n"
"  br i1 %neg, label %empty, label %chk\n"
"chk:\n"
"  %oob = icmp uge i64 %idx, %c\n"
"  br i1 %oob, label %empty2, label %ok\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"empty2:\n"
"  %eb2 = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er3 = insertvalue { ptr, i64 } undef, ptr %eb2, 0\n"
"  %er4 = insertvalue { ptr, i64 } %er3, i64 0, 1\n"
"  ret { ptr, i64 } %er4\n"
"ok:\n"
"  %av = load ptr, ptr @anl_argv\n"
"  %pp = getelementptr ptr, ptr %av, i64 %idx\n"
"  %sp = load ptr, ptr %pp\n"
"  %isn = icmp eq ptr %sp, null\n"
"  br i1 %isn, label %empty3, label %len\n"
"empty3:\n"
"  %eb3 = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er5 = insertvalue { ptr, i64 } undef, ptr %eb3, 0\n"
"  %er6 = insertvalue { ptr, i64 } %er5, i64 0, 1\n"
"  ret { ptr, i64 } %er6\n"
"len:\n"
"  %n = call i64 @strlen(ptr %sp)\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %nz = icmp eq i64 %n, 0\n"
"  br i1 %nz, label %done, label %copy\n"
"copy:\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %sp, i64 %n)\n"
"  br label %done\n"
"done:\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_env_get(ptr %name, i64 %nlen) nounwind {\n"
"entry:\n"
"  %nc = call ptr @anl_cstr(ptr %name, i64 %nlen)\n"
"  %v = call ptr @getenv(ptr %nc)\n"
"  %isn = icmp eq ptr %v, null\n"
"  br i1 %isn, label %empty, label %got\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"got:\n"
"  %n = call i64 @strlen(ptr %v)\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %nz = icmp eq i64 %n, 0\n"
"  br i1 %nz, label %done, label %copy\n"
"copy:\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %v, i64 %n)\n"
"  br label %done\n"
"done:\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local i1 @anl_env_has(ptr %name, i64 %nlen) nounwind {\n"
"entry:\n"
"  %nc = call ptr @anl_cstr(ptr %name, i64 %nlen)\n"
"  %v = call ptr @getenv(ptr %nc)\n"
"  %isn = icmp eq ptr %v, null\n"
"  br i1 %isn, label %no, label %yes\n"
"no:\n"
"  ret i1 false\n"
"yes:\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_env_set(ptr %name, i64 %nlen, ptr %val, i64 %vlen) nounwind {\n"
"entry:\n"
"  %nc = call ptr @anl_cstr(ptr %name, i64 %nlen)\n"
"  %vc = call ptr @anl_cstr(ptr %val, i64 %vlen)\n"
"  %rc = call i32 @setenv(ptr %nc, ptr %vc, i32 1)\n"
"  %ok = icmp eq i32 %rc, 0\n"
"  ret i1 %ok\n"
"}\n"
"\n"
;

static const char k_anl_file_io5[] =
"define internal dso_local i1 @anl_file_remove(ptr %path, i64 %plen) nounwind {\n"
"entry:\n"
"  %pc = call ptr @anl_cstr(ptr %path, i64 %plen)\n"
"  %rc = call i32 @remove(ptr %pc)\n"
"  %ok = icmp eq i32 %rc, 0\n"
"  ret i1 %ok\n"
"}\n"
"define internal dso_local i1 @anl_file_rename(ptr %oldp, i64 %olen, ptr %newp, i64 %nlen) nounwind {\n"
"entry:\n"
"  %oc = call ptr @anl_cstr(ptr %oldp, i64 %olen)\n"
"  %nc = call ptr @anl_cstr(ptr %newp, i64 %nlen)\n"
"  %rc = call i32 @rename(ptr %oc, ptr %nc)\n"
"  %ok = icmp eq i32 %rc, 0\n"
"  ret i1 %ok\n"
"}\n"
"define internal dso_local i64 @anl_file_size(ptr %path, i64 %plen, ptr %mode, i64 %mlen) nounwind {\n"
"entry:\n"
"  %pc = call ptr @anl_cstr(ptr %path, i64 %plen)\n"
"  %mc = call ptr @anl_cstr(ptr %mode, i64 %mlen)\n"
"  %fp = call ptr @fopen(ptr %pc, ptr %mc)\n"
"  %isnull = icmp eq ptr %fp, null\n"
"  br i1 %isnull, label %fail, label %open_ok\n"
"fail:\n"
"  ret i64 -1\n"
"open_ok:\n"
"  %sr = call i32 @fseek(ptr %fp, i64 0, i32 2)\n"
"  %ferr = icmp ne i32 %sr, 0\n"
"  br i1 %ferr, label %fail2, label %size_ok\n"
"fail2:\n"
"  %cf = call i32 @fclose(ptr %fp)\n"
"  ret i64 -1\n"
"size_ok:\n"
"  %sz = call i64 @ftell(ptr %fp)\n"
"  %cf2 = call i32 @fclose(ptr %fp)\n"
"  %neg = icmp slt i64 %sz, 0\n"
"  %r = select i1 %neg, i64 -1, i64 %sz\n"
"  ret i64 %r\n"
"}\n"
"\n"
;

static const char k_anl_bytes_zeroize_helper[] =
"define internal dso_local i1 @anl_bytes_zeroize(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %check\n"
"check:\n"
"  %live = call i1 @anl_bytes_is_live(i64 %h)\n"
"  br i1 %live, label %do, label %fail\n"
"fail:\n"
"  ret i1 false\n"
"do:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cap = load i64, ptr %capp\n"
"  %data = load ptr, ptr %hdr\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %do ], [ %next, %body ]\n"
"  %more = icmp ult i64 %i, %cap\n"
"  br i1 %more, label %body, label %done\n"
"body:\n"
"  %p = getelementptr i8, ptr %data, i64 %i\n"
"  store volatile i8 0, ptr %p\n"
"  %next = add i64 %i, 1\n"
"  br label %loop\n"
"done:\n"
"  ret i1 true\n"
"}\n"
"\n"
;

static const char k_anl_bytes_live_helpers[] =
"define internal dso_local i1 @anl_bytes_is_live(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %no, label %walk\n"
"walk:\n"
"  call void @anl_str_lock_acquire()\n"
"  %head = load ptr, ptr @anl_bytes_live_head\n"
"  br label %loop\n"
"loop:\n"
"  %cur = phi ptr [ %head, %walk ], [ %next, %step ]\n"
"  %isnull = icmp eq ptr %cur, null\n"
"  br i1 %isnull, label %notfound, label %check\n"
"check:\n"
"  %curi = ptrtoint ptr %cur to i64\n"
"  %eq = icmp eq i64 %curi, %h\n"
"  br i1 %eq, label %yes, label %step\n"
"step:\n"
"  %nxtp = getelementptr i8, ptr %cur, i64 24\n"
"  %next = load ptr, ptr %nxtp\n"
"  br label %loop\n"
"yes:\n"
"  call void @anl_str_lock_release()\n"
"  ret i1 true\n"
"notfound:\n"
"  call void @anl_str_lock_release()\n"
"  br label %no\n"
"no:\n"
"  ret i1 false\n"
"}\n"
"define internal dso_local i1 @anl_bytes_unlink(ptr %hdr) nounwind {\n"
"entry:\n"
"  %pp = alloca ptr\n"
"  call void @anl_str_lock_acquire()\n"
"  store ptr @anl_bytes_live_head, ptr %pp\n"
"  br label %loop\n"
"loop:\n"
"  %link = load ptr, ptr %pp\n"
"  %cur = load ptr, ptr %link\n"
"  %isnull = icmp eq ptr %cur, null\n"
"  br i1 %isnull, label %notfound, label %check\n"
"check:\n"
"  %match = icmp eq ptr %cur, %hdr\n"
"  br i1 %match, label %found, label %next\n"
"found:\n"
"  %nxtp = getelementptr i8, ptr %cur, i64 24\n"
"  %nxt = load ptr, ptr %nxtp\n"
"  store ptr %nxt, ptr %link\n"
"  call void @anl_str_lock_release()\n"
"  ret i1 true\n"
"next:\n"
"  %curnext = getelementptr i8, ptr %cur, i64 24\n"
"  store ptr %curnext, ptr %pp\n"
"  br label %loop\n"
"notfound:\n"
"  call void @anl_str_lock_release()\n"
"  ret i1 false\n"
"}\n"
;

static const char k_anl_os_zcopy_helpers[] =
"define internal dso_local i64 @anl_os_zcopy(i64 %op, i64 %fd, i64 %h, i64 %off, i64 %len) nounwind {\n"
"entry:\n"
"  %live = call i1 @anl_bytes_is_live(i64 %h)\n"
"  br i1 %live, label %liveok, label %bad\n"
"bad:\n"
"  %fail = call i64 @anl_os_fail_einval()\n"
"  ret i64 %fail\n"
"liveok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %hlen = load i64, ptr %lenp\n"
"  %offok = icmp ule i64 %off, %hlen\n"
"  %rem = sub i64 %hlen, %off\n"
"  %lenok = icmp ule i64 %len, %rem\n"
"  %ok = and i1 %offok, %lenok\n"
"  br i1 %ok, label %rangeok, label %bad\n"
"rangeok:\n"
"  %zero = icmp eq i64 %len, 0\n"
"  br i1 %zero, label %retzero, label %doop\n"
"retzero:\n"
"  ret i64 0\n"
"doop:\n"
"  %data = load ptr, ptr %hdr\n"
"  %buf = getelementptr i8, ptr %data, i64 %off\n"
"  %isread = icmp eq i64 %op, 0\n"
"  br i1 %isread, label %doread, label %chkrecv\n"
"doread:\n"
"  %r0 = call i64 @anl_os_read_into(i64 %fd, ptr %buf, i64 %len)\n"
"  ret i64 %r0\n"
"chkrecv:\n"
"  %isrecv = icmp eq i64 %op, 1\n"
"  br i1 %isrecv, label %dorecv, label %chkwrite\n"
"dorecv:\n"
"  %r1 = call i64 @anl_os_recv_into(i64 %fd, ptr %buf, i64 %len)\n"
"  ret i64 %r1\n"
"chkwrite:\n"
"  %iswrite = icmp eq i64 %op, 2\n"
"  br i1 %iswrite, label %dowrite, label %chksend\n"
"dowrite:\n"
"  %r2 = call i64 @anl_os_write(i64 %fd, ptr %buf, i64 %len)\n"
"  ret i64 %r2\n"
"chksend:\n"
"  %issend = icmp eq i64 %op, 3\n"
"  br i1 %issend, label %dosend, label %dorecvfrom\n"
"dosend:\n"
"  %r3 = call i64 @anl_os_send(i64 %fd, ptr %buf, i64 %len)\n"
"  ret i64 %r3\n"
"dorecvfrom:\n"
"  %r4 = call i64 @anl_os_recvfrom_v4(i64 %fd, ptr %buf, i64 %len)\n"
"  ret i64 %r4\n"
"}\n"
;

static const char k_anl_bytes_helpers_a[] =
"@anl_bytes_live_head = internal global ptr null\n"
"define internal dso_local void @anl_str_free_tracked(ptr %p) nounwind {\n"
"entry:\n"
"  %base = getelementptr i8, ptr %p, i64 -16\n"
"  call void @anl_str_lock_acquire()\n"
"  %head = load ptr, ptr @anl_str_head\n"
"  %ishead = icmp eq ptr %head, %base\n"
"  br i1 %ishead, label %unhead, label %search\n"
"unhead:\n"
"  %next0 = load ptr, ptr %base\n"
"  store ptr %next0, ptr @anl_str_head\n"
"  call void @anl_str_lock_release()\n"
"  call void @free(ptr %base)\n"
"  ret void\n"
"search:\n"
"  %cur = phi ptr [ %head, %entry ], [ %nxt, %step ]\n"
"  %isnull = icmp eq ptr %cur, null\n"
"  br i1 %isnull, label %done, label %body\n"
"body:\n"
"  %nxt = load ptr, ptr %cur\n"
"  %match = icmp eq ptr %nxt, %base\n"
"  br i1 %match, label %unlink, label %step\n"
"unlink:\n"
"  %nn = load ptr, ptr %base\n"
"  store ptr %nn, ptr %cur\n"
"  call void @anl_str_lock_release()\n"
"  call void @free(ptr %base)\n"
"  ret void\n"
"step:\n"
"  br label %search\n"
"done:\n"
"  call void @anl_str_lock_release()\n"
"  ret void\n"
"}\n"
"\n"
"define internal dso_local void @anl_bytes_copy(ptr %dst, ptr %src, i64 %n) nounwind alwaysinline {\n"
"entry:\n"
"  %c16 = icmp uge i64 %n, 16\n"
"  br i1 %c16, label %vloop, label %small0\n"
"vloop:\n"
"  %vi = phi i64 [ 0, %entry ], [ %vn, %vloop ]\n"
"  %vs = getelementptr i8, ptr %src, i64 %vi\n"
"  %vd = getelementptr i8, ptr %dst, i64 %vi\n"
"  %v = load <16 x i8>, ptr %vs, align 1\n"
"  store <16 x i8> %v, ptr %vd, align 1\n"
"  %vn = add i64 %vi, 16\n"
"  %vrem = sub i64 %n, %vn\n"
"  %vmore = icmp uge i64 %vrem, 16\n"
"  br i1 %vmore, label %vloop, label %vtail\n"
"vtail:\n"
"  %vs2 = getelementptr i8, ptr %src, i64 %vn\n"
"  %vd2 = getelementptr i8, ptr %dst, i64 %vn\n"
"  br label %small\n"
"small0:\n"
"  br label %small\n"
"small:\n"
"  %rem0 = phi i64 [ %vrem, %vtail ], [ %n, %small0 ]\n"
"  %sp0 = phi ptr [ %vs2, %vtail ], [ %src, %small0 ]\n"
"  %dp0 = phi ptr [ %vd2, %vtail ], [ %dst, %small0 ]\n"
"  %c8 = icmp uge i64 %rem0, 8\n"
"  br i1 %c8, label %do8, label %after8\n"
"do8:\n"
"  %l8 = load i64, ptr %sp0, align 1\n"
"  store i64 %l8, ptr %dp0, align 1\n"
"  %sp8 = getelementptr i8, ptr %sp0, i64 8\n"
"  %dp8 = getelementptr i8, ptr %dp0, i64 8\n"
"  %rem8 = sub i64 %rem0, 8\n"
"  br label %after8\n"
"after8:\n"
"  %rem1 = phi i64 [ %rem0, %small ], [ %rem8, %do8 ]\n"
"  %sp1 = phi ptr [ %sp0, %small ], [ %sp8, %do8 ]\n"
"  %dp1 = phi ptr [ %dp0, %small ], [ %dp8, %do8 ]\n"
"  %c4 = icmp uge i64 %rem1, 4\n"
"  br i1 %c4, label %do4, label %after4\n"
"do4:\n"
"  %l4 = load i32, ptr %sp1, align 1\n"
"  store i32 %l4, ptr %dp1, align 1\n"
"  %sp4 = getelementptr i8, ptr %sp1, i64 4\n"
"  %dp4 = getelementptr i8, ptr %dp1, i64 4\n"
"  %rem4 = sub i64 %rem1, 4\n"
"  br label %after4\n"
"after4:\n"
"  %rem2 = phi i64 [ %rem1, %after8 ], [ %rem4, %do4 ]\n"
"  %sp2 = phi ptr [ %sp1, %after8 ], [ %sp4, %do4 ]\n"
"  %dp2 = phi ptr [ %dp1, %after8 ], [ %dp4, %do4 ]\n"
"  %c2 = icmp uge i64 %rem2, 2\n"
"  br i1 %c2, label %do2, label %after2\n"
"do2:\n"
"  %l2 = load i16, ptr %sp2, align 1\n"
"  store i16 %l2, ptr %dp2, align 1\n"
"  %sp2b = getelementptr i8, ptr %sp2, i64 2\n"
"  %dp2b = getelementptr i8, ptr %dp2, i64 2\n"
"  %rem2b = sub i64 %rem2, 2\n"
;

static const char k_anl_bytes_helpers_b[] =
"  br label %after2\n"
"after2:\n"
"  %rem3 = phi i64 [ %rem2, %after4 ], [ %rem2b, %do2 ]\n"
"  %sp3 = phi ptr [ %sp2, %after4 ], [ %sp2b, %do2 ]\n"
"  %dp3 = phi ptr [ %dp2, %after4 ], [ %dp2b, %do2 ]\n"
"  %c1 = icmp uge i64 %rem3, 1\n"
"  br i1 %c1, label %do1, label %done\n"
"do1:\n"
"  %l1 = load i8, ptr %sp3, align 1\n"
"  store i8 %l1, ptr %dp3, align 1\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local i64 @anl_bytes_new(i64 %cap) nounwind {\n"
"entry:\n"
"  %z = icmp sle i64 %cap, 0\n"
"  %c0 = select i1 %z, i64 4, i64 %cap\n"
"  %alloc = add i64 %c0, 16\n"
"  %aov = icmp ult i64 %alloc, %c0\n"
"  br i1 %aov, label %oom, label %go\n"
"oom:\n"
"  call void @abort()\n"
"  unreachable\n"
"go:\n"
"  %data = call ptr @anl_alloc_or_abort(i64 %alloc)\n"
"  %hdr = call ptr @anl_cell_alloc(i64 32)\n"
"  store ptr %data, ptr %hdr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  store i64 0, ptr %lenp\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  store i64 %c0, ptr %capp\n"
"  %nextp = getelementptr i8, ptr %hdr, i64 24\n"
"  call void @anl_str_lock_acquire()\n"
"  %oldhead = load ptr, ptr @anl_bytes_live_head\n"
"  store ptr %oldhead, ptr %nextp\n"
"  store ptr %hdr, ptr @anl_bytes_live_head\n"
"  call void @anl_str_lock_release()\n"
"  %h = ptrtoint ptr %hdr to i64\n"
"  ret i64 %h\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append_str(i64 %h, ptr %sp, i64 %slen) nounwind alwaysinline {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  %badl = icmp slt i64 %slen, 0\n"
"  %bad = or i1 %badh, %badl\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %room = sub i64 %cap, %len\n"
"  %fits = icmp uge i64 %room, %slen\n"
"  br i1 %fits, label %copy, label %slow\n"
"slow:\n"
"  %r = call i1 @anl_bytes_append_str_slow(i64 %h, ptr %sp, i64 %slen) noinline\n"
"  ret i1 %r\n"
"copy:\n"
"  %data = load ptr, ptr %hdr\n"
"  %dst = getelementptr i8, ptr %data, i64 %len\n"
"  call void @anl_bytes_copy(ptr %dst, ptr %sp, i64 %slen)\n"
"  %need = add i64 %len, %slen\n"
"  store i64 %need, ptr %lenp\n"
;

static const char k_anl_bytes_helpers2[] =
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append_str_slow(i64 %h, ptr %sp, i64 %slen) nounwind cold noinline {\n"
"entry:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, %slen\n"
"  %ov = icmp ult i64 %need, %len\n"
"  br i1 %ov, label %fail, label %grow\n"
"fail:\n"
"  ret i1 false\n"
"grow:\n"
"  %dbl = shl i64 %cap, 1\n"
"  %dblov = icmp ult i64 %dbl, %cap\n"
"  %dblok = icmp uge i64 %dbl, %need\n"
"  %nodblov = xor i1 %dblov, true\n"
"  %pick = and i1 %dblok, %nodblov\n"
"  %newcap = select i1 %pick, i64 %dbl, i64 %need\n"
"  %pos = icmp sgt i64 %newcap, 0\n"
"  %alloc = add i64 %newcap, 16\n"
"  %aov = icmp ult i64 %alloc, %newcap\n"
"  %nav = xor i1 %aov, true\n"
"  %pok = and i1 %pos, %nav\n"
"  br i1 %pok, label %do_realloc, label %fail2\n"
"fail2:\n"
"  ret i1 false\n"
"do_realloc:\n"
"  %old = load ptr, ptr %hdr\n"
"  %nd = call ptr @anl_alloc_or_abort(i64 %alloc)\n"
"  store ptr %nd, ptr %hdr\n"
"  store i64 %newcap, ptr %capp\n"
"  call void @anl_bytes_copy(ptr %nd, ptr %old, i64 %len)\n"
"  call void @anl_str_free_tracked(ptr %old)\n"
"  %dst = getelementptr i8, ptr %nd, i64 %len\n"
"  call void @anl_bytes_copy(ptr %dst, ptr %sp, i64 %slen)\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append_u8(i64 %h, i32 %v) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %fits = icmp ult i64 %len, %cap\n"
"  br i1 %fits, label %store, label %slow\n"
"slow:\n"
"  %r = call i1 @anl_bytes_append_u8_slow(i64 %h, i32 %v) noinline\n"
"  ret i1 %r\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %dst = getelementptr i8, ptr %data, i64 %len\n"
"  %b = trunc i32 %v to i8\n"
"  store i8 %b, ptr %dst\n"
"  %ni = add i64 %len, 1\n"
"  store i64 %ni, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append_u8_slow(i64 %h, i32 %v) nounwind cold noinline {\n"
"entry:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 1\n"
;

static const char k_anl_bytes_helpers3[] =
"  %ov = icmp ule i64 %need, %len\n"
"  br i1 %ov, label %fail, label %grow\n"
"fail:\n"
"  ret i1 false\n"
"grow:\n"
"  %dbl = shl i64 %cap, 1\n"
"  %dblov = icmp ult i64 %dbl, %cap\n"
"  %dblok = icmp uge i64 %dbl, %need\n"
"  %nodblov = xor i1 %dblov, true\n"
"  %pick = and i1 %dblok, %nodblov\n"
"  %newcap = select i1 %pick, i64 %dbl, i64 %need\n"
"  %pos = icmp sgt i64 %newcap, 0\n"
"  %alloc = add i64 %newcap, 16\n"
"  %aov = icmp ult i64 %alloc, %newcap\n"
"  %nav = xor i1 %aov, true\n"
"  %pok = and i1 %pos, %nav\n"
"  br i1 %pok, label %do_realloc, label %fail2\n"
"fail2:\n"
"  ret i1 false\n"
"do_realloc:\n"
"  %old = load ptr, ptr %hdr\n"
"  %nd = call ptr @anl_alloc_or_abort(i64 %alloc)\n"
"  store ptr %nd, ptr %hdr\n"
"  store i64 %newcap, ptr %capp\n"
"  call void @anl_bytes_copy(ptr %nd, ptr %old, i64 %len)\n"
"  call void @anl_str_free_tracked(ptr %old)\n"
"  %dst = getelementptr i8, ptr %nd, i64 %len\n"
"  %b = trunc i32 %v to i8\n"
"  store i8 %b, ptr %dst\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append2_u8(i64 %h, i32 %v0, i32 %v1) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %room = sub i64 %cap, %len\n"
"  %fits = icmp uge i64 %room, 2\n"
"  br i1 %fits, label %store, label %slow\n"
"slow:\n"
"  %r = call i1 @anl_bytes_append2_u8_slow(i64 %h, i32 %v0, i32 %v1) noinline\n"
"  ret i1 %r\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %dst = getelementptr i8, ptr %data, i64 %len\n"
"  %b0 = trunc i32 %v0 to i8\n"
"  %b1 = trunc i32 %v1 to i8\n"
"  store i8 %b0, ptr %dst\n"
"  %dst1 = getelementptr i8, ptr %dst, i64 1\n"
"  store i8 %b1, ptr %dst1\n"
"  %ni = add i64 %len, 2\n"
"  store i64 %ni, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append2_u8_slow(i64 %h, i32 %v0, i32 %v1) nounwind cold noinline {\n"
"entry:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 2\n"
"  %ov = icmp ult i64 %need, %len\n"
"  br i1 %ov, label %fail, label %grow\n"
"fail:\n"
"  ret i1 false\n"
"grow:\n"
"  %dbl = shl i64 %cap, 1\n"
"  %dblov = icmp ult i64 %dbl, %cap\n"
"  %dblok = icmp uge i64 %dbl, %need\n"
;

static const char k_anl_bytes_helpers4[] =
"  %nodblov = xor i1 %dblov, true\n"
"  %pick = and i1 %dblok, %nodblov\n"
"  %newcap = select i1 %pick, i64 %dbl, i64 %need\n"
"  %pos = icmp sgt i64 %newcap, 0\n"
"  %alloc = add i64 %newcap, 16\n"
"  %aov = icmp ult i64 %alloc, %newcap\n"
"  %nav = xor i1 %aov, true\n"
"  %pok = and i1 %pos, %nav\n"
"  br i1 %pok, label %do_realloc, label %fail2\n"
"fail2:\n"
"  ret i1 false\n"
"do_realloc:\n"
"  %old = load ptr, ptr %hdr\n"
"  %nd = call ptr @anl_alloc_or_abort(i64 %alloc)\n"
"  store ptr %nd, ptr %hdr\n"
"  store i64 %newcap, ptr %capp\n"
"  call void @anl_bytes_copy(ptr %nd, ptr %old, i64 %len)\n"
"  call void @anl_str_free_tracked(ptr %old)\n"
"  %dst = getelementptr i8, ptr %nd, i64 %len\n"
"  %b0 = trunc i32 %v0 to i8\n"
"  %b1 = trunc i32 %v1 to i8\n"
"  store i8 %b0, ptr %dst\n"
"  %dst1 = getelementptr i8, ptr %dst, i64 1\n"
"  store i8 %b1, ptr %dst1\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i64 @anl_bytes_len(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %zero, label %ok\n"
"zero:\n"
"  ret i64 0\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  ret i64 %len\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_bytes_to_string(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %empty, label %ok\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %n = load i64, ptr %lenp\n"
"  %data = load ptr, ptr %hdr\n"
"  %out = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  call void @anl_bytes_copy(ptr %out, ptr %data, i64 %n)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %out, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local void @anl_bytes_free(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %done, label %ok\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %live = call i1 @anl_bytes_unlink(ptr %hdr)\n"
"  br i1 %live, label %free, label %done\n"
"free:\n"
"  %data = load ptr, ptr %hdr\n"
"  %isnull = icmp eq ptr %data, null\n"
"  br i1 %isnull, label %skip, label %freedata\n"
"freedata:\n"
"  call void @anl_str_free_tracked(ptr %data)\n"
"  br label %skip\n"
"skip:\n"
"  call void @anl_cell_free(ptr %hdr)\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_bytes_take_string(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %empty, label %ok\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %n = load i64, ptr %lenp\n"
"  %data = load ptr, ptr %hdr\n"
"  store ptr null, ptr %hdr\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %data, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
;

static const char k_anl_bytes_range_helpers_a[] =
"define internal dso_local i1 @anl_bytes_append_range_u8_slow(i64 %h, ptr %sp, i64 %slen, i64 %start, i64 %end, i32 %v) nounwind cold noinline {\n"
"entry:\n"
"  %c1 = icmp ugt i64 %start, %slen\n"
"  %s0 = select i1 %c1, i64 %slen, i64 %start\n"
"  %c2 = icmp ugt i64 %end, %slen\n"
"  %e0 = select i1 %c2, i64 %slen, i64 %end\n"
"  %f1 = icmp ugt i64 %s0, %e0\n"
"  %d1 = sub i64 %e0, %s0\n"
"  %seg = select i1 %f1, i64 0, i64 %d1\n"
"  %src = getelementptr i8, ptr %sp, i64 %s0\n"
"  %r1 = call i1 @anl_bytes_append_str(i64 %h, ptr %src, i64 %seg)\n"
"  br i1 %r1, label %s2, label %sfail\n"
"s2:\n"
"  %r2 = call i1 @anl_bytes_append_u8(i64 %h, i32 %v)\n"
"  ret i1 %r2\n"
"sfail:\n"
"  ret i1 false\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append_range_u8(i64 %h, ptr %sp, i64 %slen, i64 %start, i64 %end, i32 %v) nounwind alwaysinline {\n"
"entry:\n"
"  %aok = icmp ule i64 %start, %end\n"
"  %bok = icmp ule i64 %end, %slen\n"
"  %hok = icmp sgt i64 %h, 0\n"
"  %ok1 = and i1 %aok, %bok\n"
"  %inr = and i1 %ok1, %hok\n"
"  br i1 %inr, label %fast, label %slow\n"
"fast:\n"
"  %seg = sub i64 %end, %start\n"
"  %seg1 = add i64 %seg, 1\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %room = sub i64 %cap, %len\n"
"  %fits = icmp uge i64 %room, %seg1\n"
"  br i1 %fits, label %shortcheck, label %slow\n"
"shortcheck:\n"
"  %shortseg = icmp ult i64 %seg, 16\n"
"  %send = add i64 %start, 16\n"
"  %srcok = icmp ule i64 %send, %slen\n"
"  %vok = and i1 %shortseg, %srcok\n"
"  br i1 %vok, label %vshort, label %copy\n"
"slow:\n"
"  %rs = call i1 @anl_bytes_append_range_u8_slow(i64 %h, ptr %sp, i64 %slen, i64 %start, i64 %end, i32 %v) noinline\n"
"  ret i1 %rs\n"
"vshort:\n"
"  %vhdr = inttoptr i64 %h to ptr\n"
"  %vlenp = getelementptr i8, ptr %vhdr, i64 8\n"
"  %vlen = load i64, ptr %vlenp\n"
"  %vdata = load ptr, ptr %vhdr\n"
"  %vdst = getelementptr i8, ptr %vdata, i64 %vlen\n"
"  %vsrc = getelementptr i8, ptr %sp, i64 %start\n"
"  %vblk = load <16 x i8>, ptr %vsrc, align 1\n"
"  store <16 x i8> %vblk, ptr %vdst, align 1\n"
"  %vp0 = getelementptr i8, ptr %vdst, i64 %seg\n"
"  %vb0 = trunc i32 %v to i8\n"
"  store i8 %vb0, ptr %vp0\n"
"  %vneed = add i64 %vlen, %seg1\n"
"  store i64 %vneed, ptr %vlenp\n"
"  ret i1 true\n"
"copy:\n"
"  %data = load ptr, ptr %hdr\n"
"  %dst = getelementptr i8, ptr %data, i64 %len\n"
"  %src = getelementptr i8, ptr %sp, i64 %start\n"
"  call void @anl_bytes_copy(ptr %dst, ptr %src, i64 %seg)\n"
"  %p0 = getelementptr i8, ptr %dst, i64 %seg\n"
"  %b0 = trunc i32 %v to i8\n"
"  store i8 %b0, ptr %p0\n"
"  %need = add i64 %len, %seg1\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append_range2_u8_slow(i64 %h, ptr %sp, i64 %slen, i64 %start, i64 %end, i32 %v0, i32 %v1) nounwind cold noinline {\n"
"entry:\n"
"  %c1 = icmp ugt i64 %start, %slen\n"
"  %s0 = select i1 %c1, i64 %slen, i64 %start\n"
"  %c2 = icmp ugt i64 %end, %slen\n"
;

static const char k_anl_bytes_range_helpers_b[] =
"  %e0 = select i1 %c2, i64 %slen, i64 %end\n"
"  %f1 = icmp ugt i64 %s0, %e0\n"
"  %d1 = sub i64 %e0, %s0\n"
"  %seg = select i1 %f1, i64 0, i64 %d1\n"
"  %src = getelementptr i8, ptr %sp, i64 %s0\n"
"  %r1 = call i1 @anl_bytes_append_str(i64 %h, ptr %src, i64 %seg)\n"
"  br i1 %r1, label %s2, label %sfail\n"
"s2:\n"
"  %r2 = call i1 @anl_bytes_append2_u8(i64 %h, i32 %v0, i32 %v1)\n"
"  ret i1 %r2\n"
"sfail:\n"
"  ret i1 false\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append_range2_u8(i64 %h, ptr %sp, i64 %slen, i64 %start, i64 %end, i32 %v0, i32 %v1) nounwind alwaysinline {\n"
"entry:\n"
"  %aok = icmp ule i64 %start, %end\n"
"  %bok = icmp ule i64 %end, %slen\n"
"  %inr = and i1 %aok, %bok\n"
"  br i1 %inr, label %rok, label %rclamp\n"
"rok:\n"
"  %seg0 = sub i64 %end, %start\n"
"  br label %rjoin\n"
"rclamp:\n"
"  %c3 = icmp ugt i64 %start, %slen\n"
"  %s1 = select i1 %c3, i64 %slen, i64 %start\n"
"  %c4 = icmp ugt i64 %end, %slen\n"
"  %e1 = select i1 %c4, i64 %slen, i64 %end\n"
"  %f1 = icmp ugt i64 %s1, %e1\n"
"  %d1 = sub i64 %e1, %s1\n"
"  %segc = select i1 %f1, i64 0, i64 %d1\n"
"  br label %rjoin\n"
"rjoin:\n"
"  %seg = phi i64 [ %seg0, %rok ], [ %segc, %rclamp ]\n"
"  %s0 = phi i64 [ %start, %rok ], [ %s1, %rclamp ]\n"
"  %badh = icmp sle i64 %h, 0\n"
"  %seg2 = add i64 %seg, 2\n"
"  %ov = icmp ult i64 %seg2, %seg\n"
"  %bad = or i1 %badh, %ov\n"
"  br i1 %bad, label %slow, label %fast\n"
"fast:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %room = sub i64 %cap, %len\n"
"  %fits = icmp uge i64 %room, %seg2\n"
"  br i1 %fits, label %copy, label %slow\n"
"slow:\n"
"  %rs = call i1 @anl_bytes_append_range2_u8_slow(i64 %h, ptr %sp, i64 %slen, i64 %start, i64 %end, i32 %v0, i32 %v1) noinline\n"
"  ret i1 %rs\n"
"copy:\n"
"  %data = load ptr, ptr %hdr\n"
"  %dst = getelementptr i8, ptr %data, i64 %len\n"
"  %src = getelementptr i8, ptr %sp, i64 %s0\n"
"  call void @anl_bytes_copy(ptr %dst, ptr %src, i64 %seg)\n"
"  %p0 = getelementptr i8, ptr %dst, i64 %seg\n"
"  %b0 = trunc i32 %v0 to i8\n"
"  store i8 %b0, ptr %p0\n"
"  %p1 = getelementptr i8, ptr %p0, i64 1\n"
"  %b1 = trunc i32 %v1 to i8\n"
"  store i8 %b1, ptr %p1\n"
"  %need = add i64 %len, %seg2\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
;

static const char k_anl_bytes_ops1[] =
"define internal dso_local i32 @anl_bytes_get_u8(i64 %h, i64 %idx, i32 %fb) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %retfb, label %ok\n"
"retfb:\n"
"  ret i32 %fb\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %oob = icmp uge i64 %idx, %len\n"
"  br i1 %oob, label %retfb, label %hit\n"
"hit:\n"
"  %data = load ptr, ptr %hdr\n"
"  %p = getelementptr i8, ptr %data, i64 %idx\n"
"  %b = load i8, ptr %p, align 1\n"
"  %z = zext i8 %b to i32\n"
"  ret i32 %z\n"
"}\n"
"define internal dso_local i1 @anl_bytes_set_u8(i64 %h, i64 %idx, i32 %v) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %oob = icmp uge i64 %idx, %len\n"
"  br i1 %oob, label %fail, label %hit\n"
"hit:\n"
"  %data = load ptr, ptr %hdr\n"
"  %p = getelementptr i8, ptr %data, i64 %idx\n"
"  %b = trunc i32 %v to i8\n"
"  store i8 %b, ptr %p\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_copy_within(i64 %h, i64 %dst, i64 %src, i64 %n) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %dok = icmp ule i64 %dst, %len\n"
"  %sok = icmp ule i64 %src, %len\n"
"  %remd = sub i64 %len, %dst\n"
"  %rems = sub i64 %len, %src\n"
"  %ndok = icmp ule i64 %n, %remd\n"
"  %nsok = icmp ule i64 %n, %rems\n"
"  %a1 = and i1 %dok, %sok\n"
"  %a2 = and i1 %ndok, %nsok\n"
"  %allok = and i1 %a1, %a2\n"
"  br i1 %allok, label %copy, label %fail\n"
"copy:\n"
"  %zero = icmp eq i64 %n, 0\n"
"  br i1 %zero, label %done, label %chk_same\n"
"chk_same:\n"
"  %same = icmp eq i64 %dst, %src\n"
"  br i1 %same, label %done, label %do_move\n"
"do_move:\n"
"  %data = load ptr, ptr %hdr\n"
"  %dp = getelementptr i8, ptr %data, i64 %dst\n"
"  %sp = getelementptr i8, ptr %data, i64 %src\n"
"  call void @llvm.memmove.p0.p0.i64(ptr %dp, ptr %sp, i64 %n, i1 false)\n"
"  br label %done\n"
"done:\n"
"  ret i1 true\n"
"}\n"
;

static const char k_anl_bytes_ops2[] =
"define internal dso_local { ptr, i64 } @anl_bytes_slice_to_string(i64 %h, i64 %start, i64 %len) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %empty, label %ok\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %n = load i64, ptr %lenp\n"
"  %sbig = icmp ugt i64 %start, %n\n"
"  %s0 = select i1 %sbig, i64 %n, i64 %start\n"
"  %rem = sub i64 %n, %s0\n"
"  %tbig = icmp ugt i64 %len, %rem\n"
"  %cnt = select i1 %tbig, i64 %rem, i64 %len\n"
"  %data = load ptr, ptr %hdr\n"
"  %src = getelementptr i8, ptr %data, i64 %s0\n"
"  %out = call ptr @anl_alloc_or_abort(i64 %cnt)\n"
"  call void @anl_bytes_copy(ptr %out, ptr %src, i64 %cnt)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %out, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %cnt, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_bytes_as_string(i64 %h, i64 %start, i64 %len) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %empty, label %ok\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %n = load i64, ptr %lenp\n"
"  %sbig = icmp ugt i64 %start, %n\n"
"  %s0 = select i1 %sbig, i64 %n, i64 %start\n"
"  %rem = sub i64 %n, %s0\n"
"  %tbig = icmp ugt i64 %len, %rem\n"
"  %cnt = select i1 %tbig, i64 %rem, i64 %len\n"
"  %data = load ptr, ptr %hdr\n"
"  %src = getelementptr i8, ptr %data, i64 %s0\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %src, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %cnt, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local i1 @anl_bytes_truncate(i64 %h, i64 %newlen) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %oklen = icmp ule i64 %newlen, %len\n"
"  br i1 %oklen, label %setlen, label %fail\n"
"setlen:\n"
"  store i64 %newlen, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_reserve(i64 %h, i64 %cap) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cur = load i64, ptr %capp\n"
"  %fits = icmp ule i64 %cap, %cur\n"
"  br i1 %fits, label %good, label %grow\n"
"grow:\n"
"  %neg = icmp slt i64 %cap, 0\n"
"  br i1 %neg, label %fail, label %alloc\n"
"alloc:\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %n = load i64, ptr %lenp\n"
"  %old = load ptr, ptr %hdr\n"
"  %nd = call ptr @anl_alloc_or_abort(i64 %cap)\n"
"  call void @anl_bytes_copy(ptr %nd, ptr %old, i64 %n)\n"
"  call void @anl_str_free_tracked(ptr %old)\n"
"  store ptr %nd, ptr %hdr\n"
"  store i64 %cap, ptr %capp\n"
"  br label %good\n"
"good:\n"
"  ret i1 true\n"
"}\n"
"\n";


static const char k_anl_bytes_ops3a[] =
"define internal dso_local i1 @anl_bytes_xor_pattern_impl(ptr %dst, i64 %len, ptr %pp, i64 %plen) nounwind alwaysinline {\n"
"entry:\n"
"  %c1 = icmp eq i64 %plen, 1\n"
"  br i1 %c1, label %pat1, label %chk4\n"
"pat1:\n"
"  %b0 = load i8, ptr %pp, align 1\n"
"  %s0 = insertelement <32 x i8> undef, i8 %b0, i32 0\n"
"  %v1 = shufflevector <32 x i8> %s0, <32 x i8> undef, <32 x i32> zeroinitializer\n"
"  br label %vstart\n"
"chk4:\n"
"  %c4 = icmp eq i64 %plen, 4\n"
"  br i1 %c4, label %pat4, label %chk16\n"
"pat4:\n"
"  %q = load <4 x i8>, ptr %pp, align 1\n"
"  %v4 = shufflevector <4 x i8> %q, <4 x i8> undef, <32 x i32> <i32 0, i32 1, i32 2, i32 3, i32 0, i32 1, i32 2, i32 3, i32 0, i32 1, i32 2, i32 3, i32 0, i32 1, i32 2, i32 3, i32 0, i32 1, i32 2, i32 3, i32 0, i32 1, i32 2, i32 3, i32 0, i32 1, i32 2, i32 3, i32 0, i32 1, i32 2, i32 3>\n"
"  br label %vstart\n"
"chk16:\n"
"  %c16 = icmp eq i64 %plen, 16\n"
"  br i1 %c16, label %pat16, label %scalar_entry\n"
"pat16:\n"
"  %w = load <16 x i8>, ptr %pp, align 1\n"
"  %v16 = shufflevector <16 x i8> %w, <16 x i8> undef, <32 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15, i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>\n"
"  br label %vstart\n"
"vstart:\n"
"  %vp = phi <32 x i8> [ %v1, %pat1 ], [ %v4, %pat4 ], [ %v16, %pat16 ]\n"
"  %n128 = and i64 %len, -128\n"
"  %n32 = and i64 %len, -32\n"
"  %has128 = icmp ne i64 %n128, 0\n"
"  br i1 %has128, label %loop128, label %check32\n"
"loop128:\n"
"  %i128 = phi i64 [ 0, %vstart ], [ %i128n, %loop128 ]\n"
"  %s0p = getelementptr i8, ptr %dst, i64 %i128\n"
"  %s1p = getelementptr i8, ptr %s0p, i64 32\n"
"  %s2p = getelementptr i8, ptr %s0p, i64 64\n"
"  %s3p = getelementptr i8, ptr %s0p, i64 96\n"
"  %a0 = load <32 x i8>, ptr %s0p, align 1\n"
"  %a1 = load <32 x i8>, ptr %s1p, align 1\n"
"  %a2 = load <32 x i8>, ptr %s2p, align 1\n"
"  %a3 = load <32 x i8>, ptr %s3p, align 1\n"
"  %x0 = xor <32 x i8> %a0, %vp\n"
"  %x1 = xor <32 x i8> %a1, %vp\n"
"  %x2 = xor <32 x i8> %a2, %vp\n"
"  %x3 = xor <32 x i8> %a3, %vp\n"
"  store <32 x i8> %x0, ptr %s0p, align 1\n"
"  store <32 x i8> %x1, ptr %s1p, align 1\n"
"  store <32 x i8> %x2, ptr %s2p, align 1\n"
"  store <32 x i8> %x3, ptr %s3p, align 1\n"
"  %i128n = add i64 %i128, 128\n"
"  %more128 = icmp ult i64 %i128n, %n128\n"
"  br i1 %more128, label %loop128, label %check32\n"
"check32:\n"
"  %i32 = phi i64 [ 0, %vstart ], [ %n128, %loop128 ], [ %i32n, %loop32 ]\n"
"  %has32 = icmp ult i64 %i32, %n32\n"
"  br i1 %has32, label %loop32, label %vtail\n"
"loop32:\n"
"  %vs = getelementptr i8, ptr %dst, i64 %i32\n"
"  %vb = load <32 x i8>, ptr %vs, align 1\n"
"  %vx = xor <32 x i8> %vb, %vp\n"
"  store <32 x i8> %vx, ptr %vs, align 1\n"
"  %i32n = add i64 %i32, 32\n"
"  br label %check32\n"
"vtail:\n"
"  br label %scalar\n"
"scalar_entry:\n"
"  br label %scalar\n"
"scalar:\n"
"  %si = phi i64 [ %n32, %vtail ], [ 0, %scalar_entry ], [ %si1, %sbody ]\n"
"  %pi = phi i64 [ 0, %vtail ], [ 0, %scalar_entry ], [ %pi2, %sbody ]\n"
"  %more = icmp ult i64 %si, %len\n"
"  br i1 %more, label %sbody, label %done\n"
"sbody:\n"
"  %bp = getelementptr i8, ptr %dst, i64 %si\n"
"  %cur = load i8, ptr %bp, align 1\n"
"  %patp = getelementptr i8, ptr %pp, i64 %pi\n"
"  %pb = load i8, ptr %patp, align 1\n"
"  %nx = xor i8 %cur, %pb\n"
"  store i8 %nx, ptr %bp, align 1\n"
"  %si1 = add i64 %si, 1\n"
"  %pi1 = add i64 %pi, 1\n"
"  %wrap = icmp uge i64 %pi1, %plen\n"
"  %pi2 = select i1 %wrap, i64 0, i64 %pi1\n"
"  br label %scalar\n"
"done:\n"
"  ret i1 true\n"
"}\n"
;
static const char k_anl_bytes_ops3b[] =
"define internal dso_local i1 @anl_bytes_xor_pattern(i64 %h, i64 %off, i64 %len, ptr %pp, i64 %plen) nounwind alwaysinline {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %hlen = load i64, ptr %lenp\n"
"  %offok = icmp ule i64 %off, %hlen\n"
"  %rem = sub i64 %hlen, %off\n"
"  %lenok = icmp ule i64 %len, %rem\n"
"  %okb = and i1 %offok, %lenok\n"
"  br i1 %okb, label %valid, label %fail\n"
"valid:\n"
"  %zlen = icmp eq i64 %len, 0\n"
"  %zpat = icmp sle i64 %plen, 0\n"
"  %noop = or i1 %zlen, %zpat\n"
"  br i1 %noop, label %done, label %go\n"
"go:\n"
"  %data = load ptr, ptr %hdr\n"
"  %dst = getelementptr i8, ptr %data, i64 %off\n"
"  %r = call i1 @anl_bytes_xor_pattern_impl(ptr %dst, i64 %len, ptr %pp, i64 %plen)\n"
"  ret i1 true\n"
"done:\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_bytes_xor_pattern_unchecked(i64 %h, i64 %off, i64 %len, ptr %pp, i64 %plen) nounwind alwaysinline {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %zlen = icmp eq i64 %len, 0\n"
"  %zpat = icmp sle i64 %plen, 0\n"
"  %noop = or i1 %zlen, %zpat\n"
"  br i1 %noop, label %done, label %go\n"
"go:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %data = load ptr, ptr %hdr\n"
"  %dst = getelementptr i8, ptr %data, i64 %off\n"
"  %r = call i1 @anl_bytes_xor_pattern_impl(ptr %dst, i64 %len, ptr %pp, i64 %plen)\n"
"  ret i1 true\n"
"done:\n"
"  ret i1 true\n"
"}\n"
;

static const char k_anl_bytes_ops4[] =
"define internal dso_local i1 @anl_bytes_copy_from_str(i64 %h, i64 %dst, ptr %sp, i64 %slen, i64 %start, i64 %end) nounwind {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %hlen = load i64, ptr %lenp\n"
"  %sbig = icmp ugt i64 %start, %slen\n"
"  %s0 = select i1 %sbig, i64 %slen, i64 %start\n"
"  %ebig = icmp ugt i64 %end, %slen\n"
"  %e0 = select i1 %ebig, i64 %slen, i64 %end\n"
"  %f1 = icmp ugt i64 %s0, %e0\n"
"  %d1 = sub i64 %e0, %s0\n"
"  %cnt = select i1 %f1, i64 0, i64 %d1\n"
"  %dok = icmp ule i64 %dst, %hlen\n"
"  %drem = sub i64 %hlen, %dst\n"
"  %nok = icmp ule i64 %cnt, %drem\n"
"  %allok = and i1 %dok, %nok\n"
"  br i1 %allok, label %copy, label %fail\n"
"copy:\n"
"  %z = icmp eq i64 %cnt, 0\n"
"  br i1 %z, label %done, label %domove\n"
"domove:\n"
"  %data = load ptr, ptr %hdr\n"
"  %dp = getelementptr i8, ptr %data, i64 %dst\n"
"  %src = getelementptr i8, ptr %sp, i64 %s0\n"
"  call void @llvm.memmove.p0.p0.i64(ptr %dp, ptr %src, i64 %cnt, i1 false)\n"
"  br label %done\n"
"done:\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i64 @anl_bytes_load_u64_le(i64 %h, i64 %off, i64 %dflt) nounwind {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %retdef, label %ok\n"
"retdef:\n"
"  ret i64 %dflt\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %hlen = load i64, ptr %lenp\n"
"  %offok = icmp ule i64 %off, %hlen\n"
"  %rem = sub i64 %hlen, %off\n"
"  %nok = icmp uge i64 %rem, 8\n"
"  %allok = and i1 %offok, %nok\n"
"  br i1 %allok, label %load, label %retdef\n"
"load:\n"
"  %data = load ptr, ptr %hdr\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i64, ptr %p, align 1\n"
"  ret i64 %v\n"
"}\n"
"define internal dso_local i1 @anl_bytes_store_u64_le(i64 %h, i64 %off, i64 %v) nounwind {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %hlen = load i64, ptr %lenp\n"
"  %offok = icmp ule i64 %off, %hlen\n"
"  %rem = sub i64 %hlen, %off\n"
"  %nok = icmp uge i64 %rem, 8\n"
"  %allok = and i1 %offok, %nok\n"
"  br i1 %allok, label %store, label %fail\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i64 %v, ptr %p, align 1\n"
"  ret i1 true\n"
"}\n"
"\n";

static const char k_anl_bytes_ops5[] =
"define internal dso_local i64 @anl_bytes_capacity(i64 %h) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %zero, label %ok\n"
"zero:\n"
"  ret i64 0\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cap = load i64, ptr %capp\n"
"  ret i64 %cap\n"
"}\n"
"define internal dso_local i1 @anl_bytes_set_len(i64 %h, i64 %n) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cap = load i64, ptr %capp\n"
"  %over = icmp ugt i64 %n, %cap\n"
"  br i1 %over, label %fail, label %inrange\n"
"inrange:\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %grow = icmp ugt i64 %n, %len\n"
"  br i1 %grow, label %zero, label %set\n"
"zero:\n"
"  %data = load ptr, ptr %hdr\n"
"  %start = getelementptr i8, ptr %data, i64 %len\n"
"  %cnt = sub i64 %n, %len\n"
"  call void @llvm.memset.p0.i64(ptr %start, i8 0, i64 %cnt, i1 false)\n"
"  br label %set\n"
"set:\n"
"  store i64 %n, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i64 @anl_bytes_load_u32_le(i64 %h, i64 %off, i64 %dflt) nounwind alwaysinline {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %retdef, label %ok\n"
"retdef:\n"
"  ret i64 %dflt\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %hlen = load i64, ptr %lenp\n"
"  %offok = icmp ule i64 %off, %hlen\n"
"  %rem = sub i64 %hlen, %off\n"
"  %nok = icmp uge i64 %rem, 4\n"
"  %allok = and i1 %offok, %nok\n"
"  br i1 %allok, label %load, label %retdef\n"
"load:\n"
"  %data = load ptr, ptr %hdr\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %v32 = load i32, ptr %p, align 1\n"
"  %v = zext i32 %v32 to i64\n"
"  ret i64 %v\n"
"}\n"
"define internal dso_local i1 @anl_bytes_store_u32_le(i64 %h, i64 %off, i32 %v) nounwind alwaysinline {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %hlen = load i64, ptr %lenp\n"
"  %offok = icmp ule i64 %off, %hlen\n"
"  %rem = sub i64 %hlen, %off\n"
"  %nok = icmp uge i64 %rem, 4\n"
"  %allok = and i1 %offok, %nok\n"
"  br i1 %allok, label %store, label %fail\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v, ptr %p, align 1\n"
"  ret i1 true\n"
"}\n"
"\n";

static const char k_anl_bytes_borrow_helpers[] =
"define internal dso_local { i1, ptr } @anl_bytes_borrow_elem(i64 %h, i64 %vlen, i64 %vcap, i64 %idx, i64 %esz) nounwind alwaysinline {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %fail, label %ck_size\n"
"ck_size:\n"
"  %es1 = icmp eq i64 %esz, 1\n"
"  %es4 = icmp eq i64 %esz, 4\n"
"  %es8 = icmp eq i64 %esz, 8\n"
"  %esok1 = or i1 %es1, %es4\n"
"  %esok = or i1 %esok1, %es8\n"
"  br i1 %esok, label %ck_cap, label %fail\n"
"ck_cap:\n"
"  %cl = icmp sge i64 %vcap, 1\n"
"  %ch = icmp sle i64 %vcap, 1048576\n"
"  %cok = and i1 %cl, %ch\n"
"  br i1 %cok, label %ok, label %fail\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %data = load ptr, ptr %hdr\n"
"  %dn = icmp eq ptr %data, null\n"
"  br i1 %dn, label %fail, label %hdr_ok\n"
"hdr_ok:\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %blen = load i64, ptr %lenp\n"
"  %hcap = load i64, ptr %data\n"
"  %hlenp = getelementptr i8, ptr %data, i64 8\n"
"  %hlen = load i64, ptr %hlenp\n"
"  %cm1 = icmp sge i64 %hcap, 1\n"
"  %cm2 = icmp sle i64 %hcap, 1048576\n"
"  %cm = and i1 %cm1, %cm2\n"
"  %cmeq = icmp eq i64 %hcap, %vcap\n"
"  %call = and i1 %cm, %cmeq\n"
"  br i1 %call, label %ck_len, label %fail\n"
"ck_len:\n"
"  %le = icmp ule i64 %hlen, %hcap\n"
"  %leq = icmp eq i64 %hlen, %vlen\n"
"  %lall = and i1 %le, %leq\n"
"  br i1 %lall, label %ck_blen, label %fail\n"
"ck_blen:\n"
"  %want = mul i64 %hcap, %esz\n"
"  %want2 = add i64 %want, 16\n"
"  %beq = icmp eq i64 %blen, %want2\n"
"  br i1 %beq, label %ck_idx, label %fail\n"
"ck_idx:\n"
"  %in = icmp ult i64 %idx, %hlen\n"
"  br i1 %in, label %good, label %fail\n"
"good:\n"
"  %off = mul i64 %idx, %esz\n"
"  %off2 = add i64 %off, 16\n"
"  %ep = getelementptr i8, ptr %data, i64 %off2\n"
"  %r0 = insertvalue { i1, ptr } undef, i1 true, 0\n"
"  %r1 = insertvalue { i1, ptr } %r0, ptr %ep, 1\n"
"  ret { i1, ptr } %r1\n"
"fail:\n"
"  ret { i1, ptr } zeroinitializer\n"
"}\n";

static const char k_anl_bytes_raw_helpers[] =
"define internal dso_local i64 @anl_bytes_new_from_raw(ptr %p, i64 %len) nounwind {\n"
"entry:\n"
"  %too_big = icmp ugt i64 %len, 281474976710656\n"
"  %neg = icmp slt i64 %len, 0\n"
"  %badlen = or i1 %too_big, %neg\n"
"  br i1 %badlen, label %fail, label %cknull\n"
"cknull:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %nz = icmp ne i64 %len, 0\n"
"  %badnull = and i1 %isnull, %nz\n"
"  br i1 %badnull, label %fail, label %alloc\n"
"alloc:\n"
"  %iszero = icmp eq i64 %len, 0\n"
"  %cap = select i1 %iszero, i64 4, i64 %len\n"
"  %size = add i64 %cap, 16\n"
"  %ov = icmp ult i64 %size, %cap\n"
"  br i1 %ov, label %fail, label %dodata\n"
"dodata:\n"
"  %raw = call ptr @malloc(i64 %size)\n"
"  %rawnull = icmp eq ptr %raw, null\n"
"  br i1 %rawnull, label %fail, label %link\n"
"link:\n"
"  call void @anl_str_lock_acquire()\n"
"  %old = load ptr, ptr @anl_str_head\n"
"  store ptr %old, ptr %raw\n"
"  store ptr %raw, ptr @anl_str_head\n"
"  call void @anl_str_lock_release()\n"
"  %data = getelementptr i8, ptr %raw, i64 16\n"
"  %hdr = call ptr @malloc(i64 32)\n"
"  %hdrnull = icmp eq ptr %hdr, null\n"
"  br i1 %hdrnull, label %fail_hdr, label %init\n"
"fail_hdr:\n"
"  call void @anl_str_free_tracked(ptr %data)\n"
"  br label %fail\n"
"init:\n"
"  store ptr %data, ptr %hdr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  store i64 %len, ptr %lenp\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  store i64 %cap, ptr %capp\n"
"  %nextp = getelementptr i8, ptr %hdr, i64 24\n"
"  call void @anl_str_lock_acquire()\n"
"  %oldhead = load ptr, ptr @anl_bytes_live_head\n"
"  store ptr %oldhead, ptr %nextp\n"
"  store ptr %hdr, ptr @anl_bytes_live_head\n"
"  call void @anl_str_lock_release()\n"
"  br i1 %iszero, label %done, label %copy\n"
"copy:\n"
"  call void @anl_bytes_copy(ptr %data, ptr %p, i64 %len)\n"
"  br label %done\n"
"done:\n"
"  %h = ptrtoint ptr %hdr to i64\n"
"  ret i64 %h\n"
"fail:\n"
"  ret i64 0\n"
"}\n"
"define internal dso_local i1 @anl_bytes_append_raw(i64 %h, ptr %p, i64 %len) nounwind alwaysinline {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %fail, label %cknull\n"
"cknull:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %nz = icmp ne i64 %len, 0\n"
"  %badnull = and i1 %isnull, %nz\n"
"  br i1 %badnull, label %fail, label %cklen\n"
"cklen:\n"
"  %too_big = icmp ugt i64 %len, 281474976710656\n"
"  %neg = icmp slt i64 %len, 0\n"
"  %badlen = or i1 %too_big, %neg\n"
"  br i1 %badlen, label %fail, label %ok\n"
"ok:\n"
"  %r = call i1 @anl_bytes_append_str(i64 %h, ptr %p, i64 %len)\n"
"  ret i1 %r\n"
"fail:\n"
"  ret i1 false\n"
"}\n"
"define internal dso_local i1 @anl_bytes_copy_to_raw(i64 %h, i64 %src_off, ptr %dst, i64 %len) nounwind {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  br i1 %badh, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %hlen = load i64, ptr %lenp\n"
"  %offok = icmp ule i64 %src_off, %hlen\n"
"  %rem = sub i64 %hlen, %src_off\n"
"  %lenok = icmp ule i64 %len, %rem\n"
"  %rangeok = and i1 %offok, %lenok\n"
"  br i1 %rangeok, label %range, label %fail\n"
"range:\n"
"  %iszero = icmp eq i64 %len, 0\n"
"  br i1 %iszero, label %done, label %ckdst\n"
"ckdst:\n"
"  %dstnull = icmp eq ptr %dst, null\n"
"  br i1 %dstnull, label %fail, label %domove\n"
"domove:\n"
"  %data = load ptr, ptr %hdr\n"
"  %src = getelementptr i8, ptr %data, i64 %src_off\n"
"  call void @llvm.memmove.p0.p0.i64(ptr %dst, ptr %src, i64 %len, i1 false)\n"
"  br label %done\n"
"done:\n"
"  ret i1 true\n"
"}\n";
static const char k_anl_str_eq_fast[] =
"define internal dso_local i1 @anl_str_eq_fast(ptr %a, ptr %b, i64 %n) nounwind alwaysinline {\n"
"entry:\n"
"  %z = icmp eq i64 %n, 0\n"
"  br i1 %z, label %true0, label %c4\n"
"true0:\n"
"  ret i1 true\n"
"c4:\n"
"  %lt4 = icmp ult i64 %n, 4\n"
"  br i1 %lt4, label %small, label %c9\n"
"small:\n"
"  %a0 = load i8, ptr %a, align 1\n"
"  %b0 = load i8, ptr %b, align 1\n"
"  %e0 = icmp eq i8 %a0, %b0\n"
"  %n1 = icmp eq i64 %n, 1\n"
"  br i1 %n1, label %s_done1, label %small_last\n"
"s_done1:\n"
"  ret i1 %e0\n"
"small_last:\n"
"  %nm1 = sub i64 %n, 1\n"
"  %ap = getelementptr i8, ptr %a, i64 %nm1\n"
"  %bp = getelementptr i8, ptr %b, i64 %nm1\n"
"  %al = load i8, ptr %ap, align 1\n"
"  %bl = load i8, ptr %bp, align 1\n"
"  %el = icmp eq i8 %al, %bl\n"
"  %e0l = and i1 %e0, %el\n"
"  %n2 = icmp eq i64 %n, 2\n"
"  br i1 %n2, label %s_done2, label %small_mid\n"
"s_done2:\n"
"  ret i1 %e0l\n"
"small_mid:\n"
"  %ap1 = getelementptr i8, ptr %a, i64 1\n"
"  %bp1 = getelementptr i8, ptr %b, i64 1\n"
"  %a1 = load i8, ptr %ap1, align 1\n"
"  %b1 = load i8, ptr %bp1, align 1\n"
"  %e1 = icmp eq i8 %a1, %b1\n"
"  %eall = and i1 %e0l, %e1\n"
"  ret i1 %eall\n"
"c9:\n"
"  %lt9 = icmp ult i64 %n, 9\n"
"  br i1 %lt9, label %m48, label %c17\n"
"m48:\n"
"  %af = load i32, ptr %a, align 1\n"
"  %bf = load i32, ptr %b, align 1\n"
"  %ef = icmp eq i32 %af, %bf\n"
"  %nm4 = sub i64 %n, 4\n"
"  %ap4 = getelementptr i8, ptr %a, i64 %nm4\n"
"  %bp4 = getelementptr i8, ptr %b, i64 %nm4\n"
"  %al4 = load i32, ptr %ap4, align 1\n"
"  %bl4 = load i32, ptr %bp4, align 1\n"
"  %el4 = icmp eq i32 %al4, %bl4\n"
"  %e48 = and i1 %ef, %el4\n"
"  ret i1 %e48\n"
"c17:\n"
"  %lt17 = icmp ult i64 %n, 17\n"
"  br i1 %lt17, label %m916, label %big\n"
"m916:\n"
"  %af8 = load i64, ptr %a, align 1\n"
"  %bf8 = load i64, ptr %b, align 1\n"
"  %ef8 = icmp eq i64 %af8, %bf8\n"
"  %nm8 = sub i64 %n, 8\n"
"  %ap8 = getelementptr i8, ptr %a, i64 %nm8\n"
"  %bp8 = getelementptr i8, ptr %b, i64 %nm8\n"
"  %al8 = load i64, ptr %ap8, align 1\n"
"  %bl8 = load i64, ptr %bp8, align 1\n"
"  %el8 = icmp eq i64 %al8, %bl8\n"
"  %e916 = and i1 %ef8, %el8\n"
"  ret i1 %e916\n"
"big:\n"
"  %cmp = call i32 @memcmp(ptr %a, ptr %b, i64 %n)\n"
"  %eqb = icmp eq i32 %cmp, 0\n"
"  ret i1 %eqb\n"
"}\n"
;

static const char k_anl_vec[] =
"define internal dso_local i64 @anl_vec_new(i64 %cap) nounwind {\n"
"entry:\n"
"  %z = icmp sle i64 %cap, 0\n"
"  %c0 = select i1 %z, i64 4, i64 %cap\n"
"  %bytes = mul i64 %c0, 4\n"
"  %data = call ptr @anl_cell_alloc(i64 %bytes)\n"
"  %hdr = call ptr @anl_cell_alloc(i64 24)\n"
"  store ptr %data, ptr %hdr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  store i64 0, ptr %lenp\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  store i64 %c0, ptr %capp\n"
"  %h = ptrtoint ptr %hdr to i64\n"
"  ret i64 %h\n"
"}\n"
"define internal dso_local i1 @anl_vec_push(i64 %h, i32 %val) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = icmp uge i64 %len, %cap\n"
"  br i1 %need, label %grow, label %push\n"
"grow:\n"
"  %nc = mul i64 %cap, 2\n"
"  %old = load ptr, ptr %hdr\n"
"  %bytes = mul i64 %nc, 4\n"
"  %nd = call ptr @realloc(ptr %old, i64 %bytes)\n"
"  %nnull = icmp eq ptr %nd, null\n"
"  br i1 %nnull, label %fail2, label %growok\n"
"fail2:\n"
"  ret i1 false\n"
"growok:\n"
"  store ptr %nd, ptr %hdr\n"
"  store i64 %nc, ptr %capp\n"
"  br label %push\n"
"push:\n"
"  %len2 = load i64, ptr %lenp\n"
"  %data2 = load ptr, ptr %hdr\n"
"  %off = mul i64 %len2, 4\n"
"  %ep = getelementptr i8, ptr %data2, i64 %off\n"
"  store i32 %val, ptr %ep\n"
"  %len3 = add i64 %len2, 1\n"
"  store i64 %len3, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i64 @anl_vec_len(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %zero, label %ok\n"
"zero:\n"
"  ret i64 0\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  ret i64 %len\n"
"}\n"
"define internal dso_local i32 @anl_vec_get(i64 %h, i64 %idx, i32 %fallback) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fb, label %ok\n"
"fb:\n"
"  ret i32 %fallback\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %neg = icmp slt i64 %idx, 0\n"
"  %oob = icmp uge i64 %idx, %len\n"
"  %badidx = or i1 %neg, %oob\n"
"  br i1 %badidx, label %fb2, label %get\n"
"fb2:\n"
"  ret i32 %fallback\n"
"get:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = mul i64 %idx, 4\n"
"  %ep = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %ep\n"
"  ret i32 %v\n"
"}\n"
"define internal dso_local i1 @anl_vec_set(i64 %h, i64 %idx, i32 %val) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %neg = icmp slt i64 %idx, 0\n"
"  %oob = icmp uge i64 %idx, %len\n"
"  %badidx = or i1 %neg, %oob\n"
"  br i1 %badidx, label %fail2, label %set\n"
"fail2:\n"
"  ret i1 false\n"
"set:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = mul i64 %idx, 4\n"
"  %ep = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %val, ptr %ep\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local void @anl_vec_free(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %done, label %ok\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %data = load ptr, ptr %hdr\n"
"  call void @anl_cell_free(ptr %data)\n"
"  call void @anl_cell_free(ptr %hdr)\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"\n"
;

static const char k_anl_vec_ext[] =
"define internal dso_local i32 @anl_vec_pop(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %zero, label %ok\n"
"zero:\n"
"  ret i32 0\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %empty = icmp eq i64 %len, 0\n"
"  br i1 %empty, label %zero2, label %pop\n"
"zero2:\n"
"  ret i32 0\n"
"pop:\n"
"  %nl = sub i64 %len, 1\n"
"  store i64 %nl, ptr %lenp\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = mul i64 %nl, 4\n"
"  %ep = getelementptr i8, ptr %data, i64 %off\n"
"  %v = load i32, ptr %ep\n"
"  ret i32 %v\n"
"}\n"
"define internal dso_local void @anl_vec_clear(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %done, label %ok\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  store i64 0, ptr %lenp\n"
"  br label %done\n"
"done:\n"
"  ret void\n"
"}\n"
"define internal dso_local i1 @anl_vec_reserve(i64 %h, i64 %want) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cap = load i64, ptr %capp\n"
"  %enough = icmp ule i64 %want, %cap\n"
"  br i1 %enough, label %yes, label %grow\n"
"yes:\n"
"  ret i1 true\n"
"grow:\n"
"  %bytes = mul i64 %want, 4\n"
"  %old = load ptr, ptr %hdr\n"
"  %nd = call ptr @realloc(ptr %old, i64 %bytes)\n"
"  %nnull = icmp eq ptr %nd, null\n"
"  br i1 %nnull, label %fail2, label %growok\n"
"fail2:\n"
"  ret i1 false\n"
"growok:\n"
"  store ptr %nd, ptr %hdr\n"
"  store i64 %want, ptr %capp\n"
"  ret i1 true\n"
"}\n"
"\n"
;

static const char k_anl_vec_tostr[] =
"define internal dso_local { ptr, i64 } @anl_vec_to_string(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %empty, label %ok\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %n = load i64, ptr %lenp\n"
"  %data = load ptr, ptr %hdr\n"
"  %out = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %i = alloca i64\n"
"  store i64 0, ptr %i\n"
"  %canvec = icmp uge i64 %n, 16\n"
"  br i1 %canvec, label %vloop, label %tail\n"
"vloop:\n"
"  %vi = phi i64 [ 0, %ok ], [ %vnext, %vloop ]\n"
"  %soff = shl i64 %vi, 2\n"
"  %sp = getelementptr i8, ptr %data, i64 %soff\n"
"  %v = load <16 x i32>, ptr %sp, align 1\n"
"  %t = trunc <16 x i32> %v to <16 x i8>\n"
"  %dp = getelementptr i8, ptr %out, i64 %vi\n"
"  store <16 x i8> %t, ptr %dp, align 1\n"
"  %vnext = add i64 %vi, 16\n"
"  %vrem = sub i64 %n, %vnext\n"
"  %vmore = icmp uge i64 %vrem, 16\n"
"  br i1 %vmore, label %vloop, label %vdone\n"
"vdone:\n"
"  store i64 %vnext, ptr %i\n"
"  br label %tail\n"
"tail:\n"
"  %ii = load i64, ptr %i\n"
"  %more = icmp ult i64 %ii, %n\n"
"  br i1 %more, label %body, label %done\n"
"body:\n"
"  %off = mul i64 %ii, 4\n"
"  %sp2 = getelementptr i8, ptr %data, i64 %off\n"
"  %v32 = load i32, ptr %sp2\n"
"  %v8 = trunc i32 %v32 to i8\n"
"  %dp2 = getelementptr i8, ptr %out, i64 %ii\n"
"  store i8 %v8, ptr %dp2\n"
"  %ni = add i64 %ii, 1\n"
"  store i64 %ni, ptr %i\n"
"  br label %tail\n"
"done:\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %out, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
;

static const char k_anl_file_io6[] =
"define internal dso_local i1 @anl_file_mkdir(ptr %path, i64 %plen) nounwind {\n"
"entry:\n"
"  %pc = call ptr @anl_cstr(ptr %path, i64 %plen)\n"
"  %rc = call i32 @mkdir(ptr %pc, i32 493)\n"
"  %ok = icmp eq i32 %rc, 0\n"
"  ret i1 %ok\n"
"}\n"
"define internal dso_local i1 @anl_file_rmdir(ptr %path, i64 %plen) nounwind {\n"
"entry:\n"
"  %pc = call ptr @anl_cstr(ptr %path, i64 %plen)\n"
"  %rc = call i32 @rmdir(ptr %pc)\n"
"  %ok = icmp eq i32 %rc, 0\n"
"  ret i1 %ok\n"
"}\n"
"\n"
;

static const char k_anl_env_unset[] =
"define internal dso_local i1 @anl_env_unset(ptr %name, i64 %nlen) nounwind {\n"
"entry:\n"
"  %nc = call ptr @anl_cstr(ptr %name, i64 %nlen)\n"
"  %rc = call i32 @unsetenv(ptr %nc)\n"
"  %ok = icmp eq i32 %rc, 0\n"
"  ret i1 %ok\n"
"}\n"
"\n"
;

static const char k_anl_env_ext[] =
"define internal dso_local { ptr, i64 } @anl_env_take_string(ptr %p, ptr %lenp) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %empty, label %nonnull\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %e1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %e2 = insertvalue { ptr, i64 } %e1, i64 0, 1\n"
"  ret { ptr, i64 } %e2\n"
"nonnull:\n"
"  %n = load i64, ptr %lenp\n"
"  %dst = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %nz = icmp sgt i64 %n, 0\n"
"  br i1 %nz, label %copy, label %done\n"
"copy:\n"
"  %cp = call ptr @memcpy(ptr %dst, ptr %p, i64 %n)\n"
"  br label %done\n"
"done:\n"
"  call void @anl_process_free_buf(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %dst, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_env_entry_string(i64 %idx) nounwind {\n"
"entry:\n"
"  %lenp = alloca i64\n"
"  store i64 0, ptr %lenp\n"
"  %p = call ptr @anl_env_entry_at(i64 %idx, ptr %lenp)\n"
"  %r = call { ptr, i64 } @anl_env_take_string(ptr %p, ptr %lenp)\n"
"  ret { ptr, i64 } %r\n"
"}\n"
"\n"
;

static const char k_anl_time[] =
"define internal dso_local i64 @anl_time_unix_s() nounwind {\n"
"entry:\n"
"  %t = call i64 @time(ptr null)\n"
"  ret i64 %t\n"
"}\n"
"define internal dso_local i64 @anl_time_monotonic_ns() nounwind {\n"
"entry:\n"
"  %ts = alloca [2 x i64]\n"
"  %ts0 = getelementptr i64, ptr %ts, i64 0\n"
"  %rc = call i32 @clock_gettime(i32 1, ptr %ts)\n"
"  %sec = load i64, ptr %ts0\n"
"  %ns0 = getelementptr i64, ptr %ts, i64 1\n"
"  %nsec = load i64, ptr %ns0\n"
"  %a = mul i64 %sec, 1000000000\n"
"  %r = add i64 %a, %nsec\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local void @anl_time_sleep_ms(i64 %ms) nounwind {\n"
"entry:\n"
"  %ts = alloca [2 x i64]\n"
"  %s = udiv i64 %ms, 1000\n"
"  %rem = urem i64 %ms, 1000\n"
"  %ns = mul i64 %rem, 1000000\n"
"  %ts0 = getelementptr i64, ptr %ts, i64 0\n"
"  store i64 %s, ptr %ts0\n"
"  %ts1 = getelementptr i64, ptr %ts, i64 1\n"
"  store i64 %ns, ptr %ts1\n"
"  %rc = call i32 @nanosleep(ptr %ts, ptr null)\n"
"  ret void\n"
"}\n"
"\n"
;

static const char k_anl_time_win[] =
"define internal dso_local i64 @anl_time_unix_s() nounwind {\n"
"entry:\n"
"  %t = call i64 @time(ptr null)\n"
"  ret i64 %t\n"
"}\n"
"define internal dso_local i64 @anl_time_monotonic_ns() nounwind {\n"
"entry:\n"
"  %ts = alloca [2 x i64]\n"
"  store i64 0, ptr %ts\n"
"  %ts1zero = getelementptr i64, ptr %ts, i64 1\n"
"  store i64 0, ptr %ts1zero\n"
"  %rc = call i32 @clock_gettime(i32 1, ptr %ts)\n"
"  %sec = load i64, ptr %ts\n"
"  %ns32p = getelementptr i8, ptr %ts, i64 8\n"
"  %ns32 = load i32, ptr %ns32p\n"
"  %nsec = zext i32 %ns32 to i64\n"
"  %a = mul i64 %sec, 1000000000\n"
"  %r = add i64 %a, %nsec\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local void @anl_time_sleep_ms(i64 %ms) nounwind {\n"
"entry:\n"
"  %ts = alloca [2 x i64]\n"
"  store i64 0, ptr %ts\n"
"  %ts1zero = getelementptr i64, ptr %ts, i64 1\n"
"  store i64 0, ptr %ts1zero\n"
"  %s = udiv i64 %ms, 1000\n"
"  %rem = urem i64 %ms, 1000\n"
"  %ns = mul i64 %rem, 1000000\n"
"  store i64 %s, ptr %ts\n"
"  %ns32 = trunc i64 %ns to i32\n"
"  %ns32p = getelementptr i8, ptr %ts, i64 8\n"
"  store i32 %ns32, ptr %ns32p\n"
"  %rc = call i32 @nanosleep(ptr %ts, ptr null)\n"
"  ret void\n"
"}\n"
"\n";

static const char k_anl_process[] =
"define internal dso_local i64 @anl_process_run(ptr %cmd, i64 %len) nounwind {\n"
"entry:\n"
"  %c = call ptr @anl_cstr(ptr %cmd, i64 %len)\n"
"  %rc = call i32 @system(ptr %c)\n"
"  %neg = icmp slt i32 %rc, 0\n"
"  br i1 %neg, label %fail, label %chk\n"
"fail:\n"
"  ret i64 -1\n"
"chk:\n"
"  %low = and i32 %rc, 127\n"
"  %exited = icmp eq i32 %low, 0\n"
"  br i1 %exited, label %ok, label %fail2\n"
"fail2:\n"
"  ret i64 -1\n"
"ok:\n"
"  %s = ashr i32 %rc, 8\n"
"  %s2 = and i32 %s, 255\n"
"  %r = sext i32 %s2 to i64\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i64 @anl_process_pid() nounwind {\n"
"entry:\n"
"  %p = call i32 @getpid()\n"
"  %r = sext i32 %p to i64\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_process_cwd() nounwind {\n"
"entry:\n"
"  %buf = alloca [4096 x i8]\n"
"  %p = call ptr @getcwd(ptr %buf, i64 4096)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %fail, label %ok\n"
"fail:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"ok:\n"
"  %n = call i64 @strlen(ptr %p)\n"
"  %out = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %cp = call ptr @memcpy(ptr %out, ptr %p, i64 %n)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %out, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_process_win[] =
"define internal dso_local i64 @anl_process_run(ptr %cmd, i64 %len) nounwind {\n"
"entry:\n"
"  %c = call ptr @anl_cstr(ptr %cmd, i64 %len)\n"
"  %rc = call i32 @system(ptr %c)\n"
"  %neg = icmp slt i32 %rc, 0\n"
"  br i1 %neg, label %fail, label %ok\n"
"fail:\n"
"  ret i64 -1\n"
"ok:\n"
"  %r = sext i32 %rc to i64\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i64 @anl_process_pid() nounwind {\n"
"entry:\n"
"  %p = call i32 @getpid()\n"
"  %r = sext i32 %p to i64\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_process_cwd() nounwind {\n"
"entry:\n"
"  %buf = alloca [4096 x i8]\n"
"  %p = call ptr @getcwd(ptr %buf, i64 4096)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %fail, label %ok\n"
"fail:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"ok:\n"
"  %n = call i64 @strlen(ptr %p)\n"
"  br label %loop\n"
"loop:\n"
"  %i = phi i64 [ 0, %ok ], [ %i2, %next ]\n"
"  %done = icmp uge i64 %i, %n\n"
"  br i1 %done, label %copy, label %body\n"
"body:\n"
"  %cp = getelementptr i8, ptr %p, i64 %i\n"
"  %ch = load i8, ptr %cp\n"
"  %isbs = icmp eq i8 %ch, 92\n"
"  %newch = select i1 %isbs, i8 47, i8 %ch\n"
"  store i8 %newch, ptr %cp\n"
"  br label %next\n"
"next:\n"
"  %i2 = add i64 %i, 1\n"
"  br label %loop\n"
"copy:\n"
"  %out = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %cp2 = call ptr @memcpy(ptr %out, ptr %p, i64 %n)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %out, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n";

static const char k_anl_process_ext[] =
"define internal dso_local { ptr, i64 } @anl_proc_take_string(ptr %p, ptr %lenp) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %empty, label %nonnull\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %e1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %e2 = insertvalue { ptr, i64 } %e1, i64 0, 1\n"
"  ret { ptr, i64 } %e2\n"
"nonnull:\n"
"  %n = load i64, ptr %lenp\n"
"  %dst = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %nz = icmp sgt i64 %n, 0\n"
"  br i1 %nz, label %copy, label %done\n"
"copy:\n"
"  %cp = call ptr @memcpy(ptr %dst, ptr %p, i64 %n)\n"
"  br label %done\n"
"done:\n"
"  call void @anl_process_free_buf(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %dst, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"define internal dso_local { ptr, i64 } @anl_proc_result_string(i64 %h, i64 %which) nounwind {\n"
"entry:\n"
"  %lenp = alloca i64\n"
"  store i64 0, ptr %lenp\n"
"  %p = call ptr @anl_process_result_string(i64 %h, i64 %which, ptr %lenp)\n"
"  %r = call { ptr, i64 } @anl_proc_take_string(ptr %p, ptr %lenp)\n"
"  ret { ptr, i64 } %r\n"
"}\n"
"\n"
;

static const char k_anl_file_errno[] =
"define internal dso_local i64 @anl_file_last_error() nounwind {\n"
"entry:\n"
"  %p = call ptr @__errno_location()\n"
"  %v = load i32, ptr %p\n"
"  %r = sext i32 %v to i64\n"
"  ret i64 %r\n"
"}\n"
"\n"
;

static const char k_anl_bit_ops[] =
"define internal dso_local i32 @anl_bit_popcount32(i32 %x) nounwind {\n"
"entry:\n"
"  %r = call i32 @llvm.ctpop.i32(i32 %x)\n"
"  ret i32 %r\n"
"}\n"
"define internal dso_local i32 @anl_bit_clz32(i32 %x) nounwind {\n"
"entry:\n"
"  %r = call i32 @llvm.ctlz.i32(i32 %x, i1 false)\n"
"  ret i32 %r\n"
"}\n"
"define internal dso_local i32 @anl_bit_ctz32(i32 %x) nounwind {\n"
"entry:\n"
"  %r = call i32 @llvm.cttz.i32(i32 %x, i1 false)\n"
"  ret i32 %r\n"
"}\n"
"define internal dso_local i64 @anl_bit_popcount64(i64 %x) nounwind {\n"
"entry:\n"
"  %r = call i64 @llvm.ctpop.i64(i64 %x)\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i64 @anl_bit_clz64(i64 %x) nounwind {\n"
"entry:\n"
"  %r = call i64 @llvm.ctlz.i64(i64 %x, i1 false)\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i64 @anl_bit_ctz64(i64 %x) nounwind {\n"
"entry:\n"
"  %r = call i64 @llvm.cttz.i64(i64 %x, i1 false)\n"
"  ret i64 %r\n"
"}\n"
"\n"
;

static const char k_anl_vec_ops2[] =
"define internal dso_local i1 @anl_vec_append_u32_2(i64 %h, i32 %v0, i32 %v1) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 2\n"
"  %room = sub i64 %cap, %len\n"
"  %enough = icmp uge i64 %room, 2\n"
"  br i1 %enough, label %store, label %slow, !prof !900007\n"
"slow:\n"
"  %r = call i1 @anl_vec_append_u32_2_slow(i64 %h, i32 %v0, i32 %v1) noinline\n"
"  ret i1 %r\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %len, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_vec_append_u32_2_slow(i64 %h, i32 %v0, i32 %v1) nounwind cold noinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 2\n"
"  %ov = icmp ult i64 %need, %len\n"
"  br i1 %ov, label %fail2, label %reserve\n"
"fail2:\n"
"  ret i1 false\n"
"reserve:\n"
"  %cap2 = shl i64 %cap, 1\n"
"  %capov = icmp ult i64 %cap2, %cap\n"
"  %use2 = select i1 %capov, i64 %need, i64 %cap2\n"
"  %big = icmp uge i64 %use2, %need\n"
"  %want = select i1 %big, i64 %use2, i64 %need\n"
"  %okr = call i1 @anl_vec_reserve(i64 %h, i64 %want)\n"
"  br i1 %okr, label %store, label %fail3\n"
"fail3:\n"
"  ret i1 false\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %len, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i64 @anl_vec_pop_u32_2(i64 %h) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %zero, label %ok\n"
"zero:\n"
"  ret i64 0\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %small = icmp ult i64 %len, 2\n"
"  br i1 %small, label %zero2, label %pop\n"
"zero2:\n"
"  ret i64 0\n"
"pop:\n"
"  %nl = sub i64 %len, 2\n"
"  store i64 %nl, ptr %lenp\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %nl, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %a = load i32, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  %b = load i32, ptr %p1\n"
"  %a64 = zext i32 %a to i64\n"
"  %b64 = zext i32 %b to i64\n"
"  %bs = shl i64 %b64, 32\n"
"  %r = or i64 %a64, %bs\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i1 @anl_vec_set3(i64 %h, i64 %idx, i32 %v0, i32 %v1, i32 %v2) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %end = add i64 %idx, 3\n"
"  %ov = icmp ult i64 %end, %idx\n"
"  %in = icmp ule i64 %end, %len\n"
"  %notov = xor i1 %ov, true\n"
"  %ok3 = and i1 %in, %notov\n"
"  br i1 %ok3, label %set, label %fail2\n"
"fail2:\n"
"  ret i1 false\n"
"set:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %idx, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  %p2 = getelementptr i8, ptr %p, i64 8\n"
"  store i32 %v2, ptr %p2\n"
"  ret i1 true\n"
"}\n"
"\n";

static const char k_anl_vec_append6[] =
"define internal dso_local i1 @anl_vec_append_u32_6(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3, i32 %v4, i32 %v5) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 6\n"
"  %room = sub i64 %cap, %len\n"
"  %fast = icmp uge i64 %room, 6\n"
"  br i1 %fast, label %store, label %slow, !prof !900007\n"
"slow:\n"
"  %r = call i1 @anl_vec_append_u32_6_slow(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3, i32 %v4, i32 %v5) noinline\n"
"  ret i1 %r\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %len, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  %p2 = getelementptr i8, ptr %p, i64 8\n"
"  store i32 %v2, ptr %p2\n"
"  %p3 = getelementptr i8, ptr %p, i64 12\n"
"  store i32 %v3, ptr %p3\n"
"  %p4 = getelementptr i8, ptr %p, i64 16\n"
"  store i32 %v4, ptr %p4\n"
"  %p5 = getelementptr i8, ptr %p, i64 20\n"
"  store i32 %v5, ptr %p5\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_vec_append_u32_6_slow(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3, i32 %v4, i32 %v5) nounwind cold noinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 6\n"
"  %ov = icmp ult i64 %need, %len\n"
"  br i1 %ov, label %fail2, label %reserve\n"
"fail2:\n"
"  ret i1 false\n"
"reserve:\n"
"  %cap2 = shl i64 %cap, 1\n"
"  %capov = icmp ult i64 %cap2, %cap\n"
"  %use2 = select i1 %capov, i64 %need, i64 %cap2\n"
"  %big = icmp uge i64 %use2, %need\n"
"  %want = select i1 %big, i64 %use2, i64 %need\n"
"  %okr = call i1 @anl_vec_reserve(i64 %h, i64 %want)\n"
"  br i1 %okr, label %store, label %fail3\n"
"fail3:\n"
"  ret i1 false\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %len, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  %p2 = getelementptr i8, ptr %p, i64 8\n"
"  store i32 %v2, ptr %p2\n"
"  %p3 = getelementptr i8, ptr %p, i64 12\n"
"  store i32 %v3, ptr %p3\n"
"  %p4 = getelementptr i8, ptr %p, i64 16\n"
"  store i32 %v4, ptr %p4\n"
"  %p5 = getelementptr i8, ptr %p, i64 20\n"
"  store i32 %v5, ptr %p5\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
;

static const char k_anl_vec_append5[] =
"define internal dso_local i1 @anl_vec_append_u32_5(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3, i32 %v4) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 5\n"
"  %room = sub i64 %cap, %len\n"
"  %fast = icmp uge i64 %room, 5\n"
"  br i1 %fast, label %store, label %slow, !prof !900007\n"
"slow:\n"
"  %r = call i1 @anl_vec_append_u32_5_slow(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3, i32 %v4) noinline\n"
"  ret i1 %r\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %len, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  %p2 = getelementptr i8, ptr %p, i64 8\n"
"  store i32 %v2, ptr %p2\n"
"  %p3 = getelementptr i8, ptr %p, i64 12\n"
"  store i32 %v3, ptr %p3\n"
"  %p4 = getelementptr i8, ptr %p, i64 16\n"
"  store i32 %v4, ptr %p4\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_vec_append_u32_5_slow(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3, i32 %v4) nounwind cold noinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 5\n"
"  %ov = icmp ult i64 %need, %len\n"
"  br i1 %ov, label %fail2, label %reserve\n"
"fail2:\n"
"  ret i1 false\n"
"reserve:\n"
"  %cap2 = shl i64 %cap, 1\n"
"  %capov = icmp ult i64 %cap2, %cap\n"
"  %use2 = select i1 %capov, i64 %need, i64 %cap2\n"
"  %big = icmp uge i64 %use2, %need\n"
"  %want = select i1 %big, i64 %use2, i64 %need\n"
"  %okr = call i1 @anl_vec_reserve(i64 %h, i64 %want)\n"
"  br i1 %okr, label %store, label %fail3\n"
"fail3:\n"
"  ret i1 false\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %len, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  %p2 = getelementptr i8, ptr %p, i64 8\n"
"  store i32 %v2, ptr %p2\n"
"  %p3 = getelementptr i8, ptr %p, i64 12\n"
"  store i32 %v3, ptr %p3\n"
"  %p4 = getelementptr i8, ptr %p, i64 16\n"
"  store i32 %v4, ptr %p4\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_vec_set2(i64 %h, i64 %idx, i32 %v0, i32 %v1) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %lenok = icmp sge i64 %len, 2\n"
"  %limit = sub i64 %len, 2\n"
"  %in = icmp ule i64 %idx, %limit\n"
"  %ok2 = and i1 %in, %lenok\n"
"  br i1 %ok2, label %set, label %fail2\n"
"fail2:\n"
"  ret i1 false\n"
"set:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %idx, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  ret i1 true\n"
"}\n"
;

static const char k_anl_vec_replace2[] =
"define internal dso_local i64 @anl_vec_replace2(i64 %h, i64 %idx, i32 %n0, i32 %n1) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i64 0\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %end = add i64 %idx, 2\n"
"  %ov = icmp ult i64 %end, %idx\n"
"  %in = icmp ule i64 %end, %len\n"
"  %notov = xor i1 %ov, true\n"
"  %ok2 = and i1 %in, %notov\n"
"  br i1 %ok2, label %body, label %fail2\n"
"fail2:\n"
"  ret i64 0\n"
"body:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %idx, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %o0 = load i32, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  %o1 = load i32, ptr %p1\n"
"  store i32 %n0, ptr %p\n"
"  store i32 %n1, ptr %p1\n"
"  %z0 = zext i32 %o0 to i64\n"
"  %z1 = zext i32 %o1 to i64\n"
"  %s1 = shl i64 %z1, 32\n"
"  %r = or i64 %z0, %s1\n"
"  ret i64 %r\n"
"}\n"
"\n";

static const char k_anl_vec_cursor[] =
"define internal dso_local i1 @anl_vec_write_u32_5(i64 %h, i64 %idx, i32 %v0, i32 %v1, i32 %v2, i32 %v3, i32 %v4) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cap = load i64, ptr %capp\n"
"  %end = add i64 %idx, 5\n"
"  %ov = icmp ult i64 %end, %idx\n"
"  %in = icmp ule i64 %end, %cap\n"
"  %notov = xor i1 %ov, true\n"
"  %ok2 = and i1 %in, %notov\n"
"  br i1 %ok2, label %store, label %growblk, !prof !900007\n"
"growblk:\n"
"  %cap2 = shl i64 %cap, 1\n"
"  %capov = icmp ult i64 %cap2, %cap\n"
"  %use2 = select i1 %capov, i64 %end, i64 %cap2\n"
"  %big = icmp uge i64 %use2, %end\n"
"  %want = select i1 %big, i64 %use2, i64 %end\n"
"  %okr = call i1 @anl_vec_reserve(i64 %h, i64 %want) noinline cold\n"
"  br i1 %okr, label %store, label %fail2\n"
"fail2:\n"
"  ret i1 false\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %idx, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  %p2 = getelementptr i8, ptr %p, i64 8\n"
"  store i32 %v2, ptr %p2\n"
"  %p3 = getelementptr i8, ptr %p, i64 12\n"
"  store i32 %v3, ptr %p3\n"
"  %p4 = getelementptr i8, ptr %p, i64 16\n"
"  store i32 %v4, ptr %p4\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i64 @anl_vec_exchange2(i64 %h, i64 %idx, i32 %n0, i32 %n1) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i64 0\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cap = load i64, ptr %capp\n"
"  %lenok = icmp sge i64 %cap, 2\n"
"  %limit = sub i64 %cap, 2\n"
"  %in = icmp ule i64 %idx, %limit\n"
"  %ok2 = and i1 %in, %lenok\n"
"  br i1 %ok2, label %body, label %fail2\n"
"fail2:\n"
"  ret i64 0\n"
"body:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %idx, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  %o0 = load i32, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  %o1 = load i32, ptr %p1\n"
"  store i32 %n0, ptr %p\n"
"  store i32 %n1, ptr %p1\n"
"  %z0 = zext i32 %o0 to i64\n"
"  %z1 = zext i32 %o1 to i64\n"
"  %s1 = shl i64 %z1, 32\n"
"  %r = or i64 %z0, %s1\n"
"  ret i64 %r\n"
"}\n"
"define internal dso_local i1 @anl_vec_set_len(i64 %h, i64 %nl) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cap = load i64, ptr %capp\n"
"  %in = icmp ule i64 %nl, %cap\n"
"  br i1 %in, label %set, label %fail2\n"
"fail2:\n"
"  ret i1 false\n"
"set:\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  store i64 %nl, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"\n";

static const char k_anl_vec_append4[] =
"define internal dso_local i1 @anl_vec_append_u32_4(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3) nounwind alwaysinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 4\n"
"  %room = sub i64 %cap, %len\n"
"  %fast = icmp uge i64 %room, 4\n"
"  br i1 %fast, label %store, label %slow, !prof !900007\n"
"slow:\n"
"  %r = call i1 @anl_vec_append_u32_4_slow(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3) noinline\n"
"  ret i1 %r\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %len, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  %p2 = getelementptr i8, ptr %p, i64 8\n"
"  store i32 %v2, ptr %p2\n"
"  %p3 = getelementptr i8, ptr %p, i64 12\n"
"  store i32 %v3, ptr %p3\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_vec_append_u32_4_slow(i64 %h, i32 %v0, i32 %v1, i32 %v2, i32 %v3) nounwind cold noinline {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, 4\n"
"  %ov = icmp ult i64 %need, %len\n"
"  br i1 %ov, label %fail2, label %reserve\n"
"fail2:\n"
"  ret i1 false\n"
"reserve:\n"
"  %cap2 = shl i64 %cap, 1\n"
"  %capov = icmp ult i64 %cap2, %cap\n"
"  %use2 = select i1 %capov, i64 %need, i64 %cap2\n"
"  %big = icmp uge i64 %use2, %need\n"
"  %want = select i1 %big, i64 %use2, i64 %need\n"
"  %okr = call i1 @anl_vec_reserve(i64 %h, i64 %want)\n"
"  br i1 %okr, label %store, label %fail3\n"
"fail3:\n"
"  ret i1 false\n"
"store:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %len, 2\n"
"  %p = getelementptr i8, ptr %data, i64 %off\n"
"  store i32 %v0, ptr %p\n"
"  %p1 = getelementptr i8, ptr %p, i64 4\n"
"  store i32 %v1, ptr %p1\n"
"  %p2 = getelementptr i8, ptr %p, i64 8\n"
"  store i32 %v2, ptr %p2\n"
"  %p3 = getelementptr i8, ptr %p, i64 12\n"
"  store i32 %v3, ptr %p3\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"\n";

static const char k_anl_vec_bytes[] =
"define internal dso_local i1 @anl_vec_append_str(i64 %h, ptr %sp, i64 %slen) nounwind alwaysinline {\n"
"entry:\n"
"  %badh = icmp sle i64 %h, 0\n"
"  %badl = icmp slt i64 %slen, 0\n"
"  %bad = or i1 %badh, %badl\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %room = sub i64 %cap, %len\n"
"  %fits = icmp uge i64 %room, %slen\n"
"  br i1 %fits, label %copy, label %slow, !prof !900007\n"
"slow:\n"
"  %r = call i1 @anl_vec_append_str_slow(i64 %h, ptr %sp, i64 %slen) noinline\n"
"  ret i1 %r\n"
"copy:\n"
"  %data = load ptr, ptr %hdr\n"
"  %baseoff = shl i64 %len, 2\n"
"  %base = getelementptr i8, ptr %data, i64 %baseoff\n"
"  %canvec = icmp uge i64 %slen, 16\n"
"  br i1 %canvec, label %vloop, label %tail\n"
"vloop:\n"
"  %vi = phi i64 [ 0, %copy ], [ %vnext, %vloop ]\n"
"  %spv = getelementptr i8, ptr %sp, i64 %vi\n"
"  %v = load <16 x i8>, ptr %spv, align 1\n"
"  %w = zext <16 x i8> %v to <16 x i32>\n"
"  %doff = shl i64 %vi, 2\n"
"  %dp = getelementptr i8, ptr %base, i64 %doff\n"
"  store <16 x i32> %w, ptr %dp, align 1\n"
"  %vnext = add i64 %vi, 16\n"
"  %vrem = sub i64 %slen, %vnext\n"
"  %vmore = icmp uge i64 %vrem, 16\n"
"  br i1 %vmore, label %vloop, label %vdone\n"
"vdone:\n"
"  br label %tail\n"
"tail:\n"
"  %ii = phi i64 [ 0, %copy ], [ %vnext, %vdone ], [ %next2, %body ]\n"
"  %more = icmp ult i64 %ii, %slen\n"
"  br i1 %more, label %body, label %finish\n"
"body:\n"
"  %spi = getelementptr i8, ptr %sp, i64 %ii\n"
"  %b = load i8, ptr %spi\n"
"  %z = zext i8 %b to i32\n"
"  %doff2 = shl i64 %ii, 2\n"
"  %dp2 = getelementptr i8, ptr %base, i64 %doff2\n"
"  store i32 %z, ptr %dp2, align 1\n"
"  %next2 = add i64 %ii, 1\n"
"  br label %tail\n"
"finish:\n"
"  %need = add i64 %len, %slen\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_vec_append_str_slow(i64 %h, ptr %sp, i64 %slen) nounwind cold noinline {\n"
"entry:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %need = add i64 %len, %slen\n"
"  %ov = icmp ult i64 %need, %len\n"
"  br i1 %ov, label %fail, label %grow\n"
"fail:\n"
"  ret i1 false\n"
"grow:\n"
"  %dbl = shl i64 %cap, 1\n"
"  %c1 = icmp uge i64 %dbl, %need\n"
"  %newcap = select i1 %c1, i64 %dbl, i64 %need\n"
"  %bytes = shl i64 %newcap, 2\n"
"  %shr = lshr i64 %bytes, 2\n"
"  %byok = icmp eq i64 %shr, %newcap\n"
"  %capok = icmp ugt i64 %newcap, 0\n"
"  %ok2 = and i1 %byok, %capok\n"
"  br i1 %ok2, label %do_realloc, label %fail2\n"
"fail2:\n"
"  ret i1 false\n"
"do_realloc:\n"
"  %old = load ptr, ptr %hdr\n"
"  %nd = call ptr @realloc(ptr %old, i64 %bytes)\n"
"  %null = icmp eq ptr %nd, null\n"
"  br i1 %null, label %fail3, label %growok\n"
"fail3:\n"
"  ret i1 false\n"
"growok:\n"
"  store ptr %nd, ptr %hdr\n"
"  store i64 %newcap, ptr %capp\n"
"  %baseoff = shl i64 %len, 2\n"
"  %base = getelementptr i8, ptr %nd, i64 %baseoff\n"
"  br label %loop\n"
"loop:\n"
"  %ii = phi i64 [ 0, %growok ], [ %next, %body ]\n"
"  %more = icmp ult i64 %ii, %slen\n"
"  br i1 %more, label %body, label %finish\n"
"body:\n"
"  %spi = getelementptr i8, ptr %sp, i64 %ii\n"
"  %b = load i8, ptr %spi\n"
"  %z = zext i8 %b to i32\n"
"  %doff = shl i64 %ii, 2\n"
"  %dp = getelementptr i8, ptr %base, i64 %doff\n"
"  store i32 %z, ptr %dp, align 1\n"
"  %next = add i64 %ii, 1\n"
"  br label %loop\n"
"finish:\n"
"  store i64 %need, ptr %lenp\n"
"  ret i1 true\n"
"}\n"
;

static const char k_anl_vec_slice[] =
"define internal dso_local { ptr, i64 } @anl_vec_slice_to_string(i64 %h, i64 %start, i64 %len) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %empty, label %ok\n"
"empty:\n"
"  %eb = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %er1 = insertvalue { ptr, i64 } undef, ptr %eb, 0\n"
"  %er2 = insertvalue { ptr, i64 } %er1, i64 0, 1\n"
"  ret { ptr, i64 } %er2\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %n = load i64, ptr %lenp\n"
"  %bigstart = icmp ugt i64 %start, %n\n"
"  %s0 = select i1 %bigstart, i64 %n, i64 %start\n"
"  %rem = sub i64 %n, %s0\n"
"  %biglen = icmp ugt i64 %len, %rem\n"
"  %take = select i1 %biglen, i64 %rem, i64 %len\n"
"  %zero = icmp eq i64 %take, 0\n"
"  br i1 %zero, label %empty2, label %alloc\n"
"empty2:\n"
"  %eb2 = call ptr @anl_alloc_or_abort(i64 0)\n"
"  %e21 = insertvalue { ptr, i64 } undef, ptr %eb2, 0\n"
"  %e22 = insertvalue { ptr, i64 } %e21, i64 0, 1\n"
"  ret { ptr, i64 } %e22\n"
"alloc:\n"
"  %out = call ptr @anl_alloc_or_abort(i64 %take)\n"
"  %data = load ptr, ptr %hdr\n"
"  %i = alloca i64\n"
"  store i64 0, ptr %i\n"
"  %canvec = icmp uge i64 %take, 16\n"
"  br i1 %canvec, label %vloop, label %tail\n"
"vloop:\n"
"  %vi = phi i64 [ 0, %alloc ], [ %vnext, %vloop ]\n"
"  %si = add i64 %s0, %vi\n"
"  %soff = shl i64 %si, 2\n"
"  %sp = getelementptr i8, ptr %data, i64 %soff\n"
"  %v = load <16 x i32>, ptr %sp, align 1\n"
"  %t = trunc <16 x i32> %v to <16 x i8>\n"
"  %dp = getelementptr i8, ptr %out, i64 %vi\n"
"  store <16 x i8> %t, ptr %dp, align 1\n"
"  %vnext = add i64 %vi, 16\n"
"  %vrem = sub i64 %take, %vnext\n"
"  %vmore = icmp uge i64 %vrem, 16\n"
"  br i1 %vmore, label %vloop, label %vdone\n"
"vdone:\n"
"  store i64 %vnext, ptr %i\n"
"  br label %tail\n"
"tail:\n"
"  %ii = load i64, ptr %i\n"
"  %more = icmp ult i64 %ii, %take\n"
"  br i1 %more, label %body, label %done\n"
"body:\n"
"  %si2 = add i64 %s0, %ii\n"
"  %soff2 = shl i64 %si2, 2\n"
"  %sp2 = getelementptr i8, ptr %data, i64 %soff2\n"
"  %v32 = load i32, ptr %sp2\n"
"  %v8 = trunc i32 %v32 to i8\n"
"  %dp2 = getelementptr i8, ptr %out, i64 %ii\n"
"  store i8 %v8, ptr %dp2\n"
"  %ni = add i64 %ii, 1\n"
"  store i64 %ni, ptr %i\n"
"  br label %tail\n"
"done:\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %out, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %take, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
;

static const char k_anl_vec_bulk[] =
"define internal dso_local i1 @anl_vec_copy_within(i64 %h, i64 %dst, i64 %src, i64 %n) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %dok = icmp ule i64 %dst, %len\n"
"  %sok = icmp ule i64 %src, %len\n"
"  %remd = sub i64 %len, %dst\n"
"  %rems = sub i64 %len, %src\n"
"  %ndok = icmp ule i64 %n, %remd\n"
"  %nsok = icmp ule i64 %n, %rems\n"
"  %a1 = and i1 %dok, %sok\n"
"  %a2 = and i1 %ndok, %nsok\n"
"  %allok = and i1 %a1, %a2\n"
"  br i1 %allok, label %copy, label %fail\n"
"copy:\n"
"  %zero = icmp eq i64 %n, 0\n"
"  br i1 %zero, label %done, label %do_move\n"
"do_move:\n"
"  %data = load ptr, ptr %hdr\n"
"  %doff = shl i64 %dst, 2\n"
"  %soff = shl i64 %src, 2\n"
"  %dp = getelementptr i8, ptr %data, i64 %doff\n"
"  %sp = getelementptr i8, ptr %data, i64 %soff\n"
"  %bytes = shl i64 %n, 2\n"
"  call void @llvm.memmove.p0.p0.i64(ptr %dp, ptr %sp, i64 %bytes, i1 false)\n"
"  br label %done\n"
"done:\n"
"  ret i1 true\n"
"}\n"
"define internal dso_local i1 @anl_vec_fill(i64 %h, i64 %dst, i32 %val, i64 %n) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %len = load i64, ptr %lenp\n"
"  %dok = icmp ule i64 %dst, %len\n"
"  %rem = sub i64 %len, %dst\n"
"  %nok = icmp ule i64 %n, %rem\n"
"  %allok = and i1 %dok, %nok\n"
"  br i1 %allok, label %fill, label %fail\n"
"fill:\n"
"  %data = load ptr, ptr %hdr\n"
"  %off = shl i64 %dst, 2\n"
"  %base = getelementptr i8, ptr %data, i64 %off\n"
"  %i = alloca i64\n"
"  store i64 0, ptr %i\n"
"  br label %loop\n"
"loop:\n"
"  %iv = load i64, ptr %i\n"
"  %more = icmp ult i64 %iv, %n\n"
"  br i1 %more, label %body, label %done\n"
"body:\n"
"  %boff = shl i64 %iv, 2\n"
"  %ep = getelementptr i8, ptr %base, i64 %boff\n"
"  store i32 %val, ptr %ep\n"
"  %next = add i64 %iv, 1\n"
"  store i64 %next, ptr %i\n"
"  br label %loop\n"
"done:\n"
"  ret i1 true\n"
"}\n"
"\n";

static const char k_anl_vec_more[] =
"define internal dso_local i64 @anl_vec_capacity(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %zero, label %ok\n"
"zero:\n"
"  ret i64 0\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %cap = load i64, ptr %capp\n"
"  ret i64 %cap\n"
"}\n"
"define internal dso_local i1 @anl_vec_shrink(i64 %h) nounwind {\n"
"entry:\n"
"  %bad = icmp sle i64 %h, 0\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %hdr = inttoptr i64 %h to ptr\n"
"  %lenp = getelementptr i8, ptr %hdr, i64 8\n"
"  %capp = getelementptr i8, ptr %hdr, i64 16\n"
"  %len = load i64, ptr %lenp\n"
"  %cap = load i64, ptr %capp\n"
"  %big = icmp ugt i64 %len, 4\n"
"  %want = select i1 %big, i64 %len, i64 4\n"
"  %nochange = icmp uge i64 %want, %cap\n"
"  br i1 %nochange, label %yes, label %grow\n"
"yes:\n"
"  ret i1 true\n"
"grow:\n"
"  %bytes = mul i64 %want, 4\n"
"  %old = load ptr, ptr %hdr\n"
"  %nd = call ptr @realloc(ptr %old, i64 %bytes)\n"
"  %nnull = icmp eq ptr %nd, null\n"
"  br i1 %nnull, label %fail2, label %growok\n"
"fail2:\n"
"  ret i1 false\n"
"growok:\n"
"  store ptr %nd, ptr %hdr\n"
"  store i64 %want, ptr %capp\n"
"  ret i1 true\n"
"}\n"
"\n"
;


static const char k_anl_zlib_helpers[] =
"define internal dso_local { ptr, i64 } @anl_zlib_compress_string(ptr %data, i64 %len, i64 %level, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_zlib_compress(ptr %data, i64 %len, i64 %level, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_zlib_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_zlib_decompress_string(ptr %data, i64 %len, i64 %maxout, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_zlib_decompress(ptr %data, i64 %len, i64 %maxout, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_zlib_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_crypto_helpers[] =
"define internal dso_local { ptr, i64 } @anl_crypto_sha256_string(ptr %data, i64 %len, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 65\n"
"  %rc = call i64 @anl_crypto_sha256_hex(ptr %data, i64 %len, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 64)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 64)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 64, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_hmac_string(ptr %key, i64 %klen, ptr %msg, i64 %mlen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 65\n"
"  %rc = call i64 @anl_crypto_hmac_sha256_hex(ptr %key, i64 %klen, ptr %msg, i64 %mlen, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 64)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 64)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 64, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_random_string(i64 %len, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %neg = icmp slt i64 %len, 0\n"
"  %big = icmp ugt i64 %len, 16777216\n"
"  %bad0 = or i1 %neg, %big\n"
"  br i1 %bad0, label %fallback, label %checkzero\n"
"checkzero:\n"
"  %zero = icmp eq i64 %len, 0\n"
"  br i1 %zero, label %empty, label %alloc\n"
"empty:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %len)\n"
"  %rc = call i64 @anl_crypto_random(ptr %buf, i64 %len)\n"
"  %fail = icmp eq i64 %rc, 0\n"
"  br i1 %fail, label %fallback, label %done\n"
"done:\n"
"  %d1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %d2 = insertvalue { ptr, i64 } %d1, i64 %len, 1\n"
"  ret { ptr, i64 } %d2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_backend_helpers[] =
"define internal dso_local { ptr, i64 } @anl_backend_name_string(ptr %prov, i64 %plen) nounwind {\n"
"entry:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 64)\n"
"  %rc = call i64 @anl_backend_name_copy(ptr %prov, i64 %plen, ptr %buf, i64 64)\n"
"  %bad = icmp slt i64 %rc, 0\n"
"  %len = select i1 %bad, i64 0, i64 %rc\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %len, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_net_helpers[] =
"define internal dso_local { ptr, i64 } @anl_net_recv_string(ptr %h, i64 %maxlen, i64 %timeout, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %toolarge = icmp ugt i64 %maxlen, 1048576\n"
"  br i1 %toolarge, label %fallback, label %checkzero\n"
"checkzero:\n"
"  %iszero = icmp eq i64 %maxlen, 0\n"
"  br i1 %iszero, label %zero, label %alloc\n"
"zero:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %zres = call i64 @anl_net_recv(ptr %h, ptr %zbuf, i64 0, i64 %timeout)\n"
"  %zbad = icmp slt i64 %zres, 0\n"
"  br i1 %zbad, label %fallback, label %done0\n"
"done0:\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %maxlen)\n"
"  %n = call i64 @anl_net_recv(ptr %h, ptr %buf, i64 %maxlen, i64 %timeout)\n"
"  %bad = icmp slt i64 %n, 0\n"
"  br i1 %bad, label %fallback, label %done\n"
"done:\n"
"  %d1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %d2 = insertvalue { ptr, i64 } %d1, i64 %n, 1\n"
"  ret { ptr, i64 } %d2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_os_helpers[] =
"define internal dso_local { ptr, i64 } @anl_os_pread_string(i64 %fd, i64 %off, i64 %maxlen) nounwind {\n"
"entry:\n"
"  %toolarge = icmp ugt i64 %maxlen, 16777216\n"
"  %clamped = select i1 %toolarge, i64 16777216, i64 %maxlen\n"
"  %iszero = icmp eq i64 %clamped, 0\n"
"  br i1 %iszero, label %empty, label %alloc\n"
"empty:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %zcall = call i64 @anl_os_pread(i64 %fd, ptr %zbuf, i64 0, i64 %off)\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %clamped)\n"
"  %n = call i64 @anl_os_pread(i64 %fd, ptr %buf, i64 %clamped, i64 %off)\n"
"  %neg = icmp slt i64 %n, 0\n"
"  %n0 = select i1 %neg, i64 0, i64 %n\n"
"  %toomuch = icmp sgt i64 %n0, %clamped\n"
"  %n1 = select i1 %toomuch, i64 %clamped, i64 %n0\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n1, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_os_read_string(i64 %fd, i64 %maxlen) nounwind {\n"
"entry:\n"
"  %toolarge = icmp ugt i64 %maxlen, 16777216\n"
"  %clamped = select i1 %toolarge, i64 16777216, i64 %maxlen\n"
"  %iszero = icmp eq i64 %clamped, 0\n"
"  br i1 %iszero, label %empty, label %alloc\n"
"empty:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %clamped)\n"
"  %n = call i64 @anl_os_read(i64 %fd, ptr %buf, i64 %clamped)\n"
"  %neg = icmp slt i64 %n, 0\n"
"  %n0 = select i1 %neg, i64 0, i64 %n\n"
"  %toomuch = icmp sgt i64 %n0, %clamped\n"
"  %n1 = select i1 %toomuch, i64 %clamped, i64 %n0\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n1, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_os_recv_string(i64 %fd, i64 %maxlen) nounwind {\n"
"entry:\n"
"  %toolarge = icmp ugt i64 %maxlen, 16777216\n"
"  %clamped = select i1 %toolarge, i64 16777216, i64 %maxlen\n"
"  %iszero = icmp eq i64 %clamped, 0\n"
"  br i1 %iszero, label %empty, label %alloc\n"
"empty:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %clamped)\n"
"  %n = call i64 @anl_os_recv(i64 %fd, ptr %buf, i64 %clamped)\n"
"  %neg = icmp slt i64 %n, 0\n"
"  %n0 = select i1 %neg, i64 0, i64 %n\n"
"  %toomuch = icmp sgt i64 %n0, %clamped\n"
"  %n1 = select i1 %toomuch, i64 %clamped, i64 %n0\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n1, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_os_iocp_recv_data_string(i64 %idx) nounwind {\n"
"entry:\n"
"  %need = call i64 @anl_os_iocp_recv_data(i64 %idx, ptr null, i64 0)\n"
"  %has = icmp sgt i64 %need, 0\n"
"  br i1 %has, label %alloc, label %empty\n"
"empty:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %zcall = call i64 @anl_os_iocp_recv_data(i64 %idx, ptr %zbuf, i64 0)\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %need)\n"
"  %got = call i64 @anl_os_iocp_recv_data(i64 %idx, ptr %buf, i64 %need)\n"
"  %neg = icmp slt i64 %got, 0\n"
"  %g0 = select i1 %neg, i64 0, i64 %got\n"
"  %toomuch = icmp sgt i64 %g0, %need\n"
"  %glen = select i1 %toomuch, i64 %need, i64 %g0\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %glen, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_os_udp_helpers[] =
"define internal dso_local { ptr, i64 } @anl_os_recvfrom_v4_string(i64 %fd, i64 %maxlen) nounwind {\n"
"entry:\n"
"  %toolarge = icmp ugt i64 %maxlen, 16777216\n"
"  %clamped = select i1 %toolarge, i64 16777216, i64 %maxlen\n"
"  %iszero = icmp eq i64 %clamped, 0\n"
"  br i1 %iszero, label %empty, label %alloc\n"
"empty:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %zcall = call i64 @anl_os_recvfrom_v4(i64 %fd, ptr %zbuf, i64 0)\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %clamped)\n"
"  %n = call i64 @anl_os_recvfrom_v4(i64 %fd, ptr %buf, i64 %clamped)\n"
"  %neg = icmp slt i64 %n, 0\n"
"  %n0 = select i1 %neg, i64 0, i64 %n\n"
"  %toomuch = icmp sgt i64 %n0, %clamped\n"
"  %n1 = select i1 %toomuch, i64 %clamped, i64 %n0\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n1, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_os_recvfrom_v4_peer_ip_string() nounwind {\n"
"entry:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 16)\n"
"  %n = call i64 @anl_os_recvfrom_v4_peer_ip(ptr %buf, i64 16)\n"
"  %neg = icmp slt i64 %n, 0\n"
"  %n0 = select i1 %neg, i64 0, i64 %n\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_fs_helpers[] =
"define internal dso_local { ptr, i64 } @anl_file_list_dir_string(ptr %path, i64 %plen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_fs_list_dir(ptr %path, i64 %plen, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_fs_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_file_realpath_string(ptr %path, i64 %plen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_fs_realpath(ptr %path, i64 %plen, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_fs_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_net_resolve_helpers[] =
"define internal dso_local { ptr, i64 } @anl_net_resolve_string(ptr %host, i64 %hlen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %buf = alloca i8, i64 64\n"
"  %n = call i64 @anl_net_resolve(ptr %host, i64 %hlen, ptr %buf, i64 64)\n"
"  %good = icmp sgt i64 %n, 0\n"
"  br i1 %good, label %ok, label %fallback\n"
"ok:\n"
"  %dst = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %cp = call ptr @memcpy(ptr %dst, ptr %buf, i64 %n)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %dst, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_vec_swap_helper[] =
"define internal dso_local i1 @anl_vec_swap(i64 %a, i64 %b) nounwind {\n"
"entry:\n"
"  %bad1 = icmp sle i64 %a, 0\n"
"  %bad2 = icmp sle i64 %b, 0\n"
"  %bad = or i1 %bad1, %bad2\n"
"  br i1 %bad, label %fail, label %ok\n"
"fail:\n"
"  ret i1 false\n"
"ok:\n"
"  %ha = inttoptr i64 %a to ptr\n"
"  %hb = inttoptr i64 %b to ptr\n"
"  %da = load ptr, ptr %ha\n"
"  %db = load ptr, ptr %hb\n"
"  %la = getelementptr i8, ptr %ha, i64 8\n"
"  %lb = getelementptr i8, ptr %hb, i64 8\n"
"  %lva = load i64, ptr %la\n"
"  %lvb = load i64, ptr %lb\n"
"  %ca = getelementptr i8, ptr %ha, i64 16\n"
"  %cb = getelementptr i8, ptr %hb, i64 16\n"
"  %cva = load i64, ptr %ca\n"
"  %cvb = load i64, ptr %cb\n"
"  store ptr %db, ptr %ha\n"
"  store ptr %da, ptr %hb\n"
"  store i64 %lvb, ptr %la\n"
"  store i64 %lva, ptr %lb\n"
"  store i64 %cvb, ptr %ca\n"
"  store i64 %cva, ptr %cb\n"
"  ret i1 true\n"
"}\n"
"\n"
;

static const char k_anl_crypto_more[] =
"define internal dso_local { ptr, i64 } @anl_crypto_sha512_string(ptr %data, i64 %len, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 129\n"
"  %rc = call i64 @anl_crypto_sha512_hex(ptr %data, i64 %len, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 128)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 128)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 128, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_sha384_string(ptr %data, i64 %len, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 97\n"
"  %rc = call i64 @anl_crypto_sha384_hex(ptr %data, i64 %len, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 96)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 96)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 96, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_hmac512_string(ptr %key, i64 %klen, ptr %msg, i64 %mlen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 129\n"
"  %rc = call i64 @anl_crypto_hmac_sha512_hex(ptr %key, i64 %klen, ptr %msg, i64 %mlen, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 128)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 128)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 128, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_fs_walk_helper[] =
"define internal dso_local { ptr, i64 } @anl_file_walk_string(ptr %path, i64 %plen, i64 %depth, i64 %entries, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_fs_walk(ptr %path, i64 %plen, i64 %depth, i64 %entries, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_fs_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_crypto_aead[] =
"define internal dso_local { ptr, i64 } @anl_crypto_aes_gcm_encrypt_string(ptr %key, i64 %klen, ptr %nonce, i64 %nlen, ptr %data, i64 %dlen, ptr %aad, i64 %alen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_crypto_aes_gcm_encrypt(ptr %key, i64 %klen, ptr %nonce, i64 %nlen, ptr %data, i64 %dlen, ptr %aad, i64 %alen, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_crypto_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_aes_gcm_decrypt_string(ptr %key, i64 %klen, ptr %nonce, i64 %nlen, ptr %data, i64 %dlen, ptr %aad, i64 %alen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_crypto_aes_gcm_decrypt(ptr %key, i64 %klen, ptr %nonce, i64 %nlen, ptr %data, i64 %dlen, ptr %aad, i64 %alen, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_crypto_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_crypto_safe_helpers_a[] =
"define internal dso_local { ptr, i64 } @anl_crypto_sha1_string(ptr %data, i64 %len, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 41\n"
"  %rc = call i64 @anl_crypto_sha1_hex(ptr %data, i64 %len, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 40)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 40)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 40, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_hmac1_string(ptr %key, i64 %klen, ptr %msg, i64 %mlen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 41\n"
"  %rc = call i64 @anl_crypto_hmac_sha1_hex(ptr %key, i64 %klen, ptr %msg, i64 %mlen, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 40)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 40)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 40, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_chacha_encrypt_string(ptr %key, i64 %klen, ptr %nonce, i64 %nlen, ptr %data, i64 %dlen, ptr %aad, i64 %alen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_crypto_chacha20_poly1305_encrypt(ptr %key, i64 %klen, ptr %nonce, i64 %nlen, ptr %data, i64 %dlen, ptr %aad, i64 %alen, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_crypto_zeroize(ptr %p, i64 %l0)\n"
"  call void @anl_crypto_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_chacha_decrypt_string(ptr %key, i64 %klen, ptr %nonce, i64 %nlen, ptr %data, i64 %dlen, ptr %aad, i64 %alen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_crypto_chacha20_poly1305_decrypt(ptr %key, i64 %klen, ptr %nonce, i64 %nlen, ptr %data, i64 %dlen, ptr %aad, i64 %alen, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_crypto_zeroize(ptr %p, i64 %l0)\n"
"  call void @anl_crypto_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_crypto_safe_helpers_b[] =
"define internal dso_local { ptr, i64 } @anl_crypto_hkdf_sha256_string(ptr %ikm, i64 %il, ptr %salt, i64 %sl, ptr %info, i64 %inl, i64 %olen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %p = call ptr @anl_crypto_hkdf_sha256(ptr %ikm, i64 %il, ptr %salt, i64 %sl, ptr %info, i64 %inl, i64 %olen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %olen)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %olen)\n"
"  call void @anl_crypto_zeroize(ptr %p, i64 %olen)\n"
"  call void @anl_crypto_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %olen, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_hkdf_sha512_string(ptr %ikm, i64 %il, ptr %salt, i64 %sl, ptr %info, i64 %inl, i64 %olen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %p = call ptr @anl_crypto_hkdf_sha512(ptr %ikm, i64 %il, ptr %salt, i64 %sl, ptr %info, i64 %inl, i64 %olen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %olen)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %olen)\n"
"  call void @anl_crypto_zeroize(ptr %p, i64 %olen)\n"
"  call void @anl_crypto_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %olen, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static const char k_anl_net_udp_helper[] =
"define internal dso_local { ptr, i64 } @anl_net_udp_recvfrom_string(ptr %h, i64 %maxlen, i64 %timeout, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %toolarge = icmp ugt i64 %maxlen, 1048576\n"
"  br i1 %toolarge, label %fallback, label %checkzero\n"
"checkzero:\n"
"  %iszero = icmp eq i64 %maxlen, 0\n"
"  br i1 %iszero, label %zero, label %alloc\n"
"zero:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %zres = call i64 @anl_net_udp_recvfrom(ptr %h, ptr %zbuf, i64 0, i64 %timeout)\n"
"  %zbad = icmp slt i64 %zres, 0\n"
"  br i1 %zbad, label %fallback, label %done0\n"
"done0:\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %maxlen)\n"
"  %n = call i64 @anl_net_udp_recvfrom(ptr %h, ptr %buf, i64 %maxlen, i64 %timeout)\n"
"  %bad = icmp slt i64 %n, 0\n"
"  br i1 %bad, label %fallback, label %done\n"
"done:\n"
"  %d1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %d2 = insertvalue { ptr, i64 } %d1, i64 %n, 1\n"
"  ret { ptr, i64 } %d2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_crypto_pbkdf2[] =
"define internal dso_local { ptr, i64 } @anl_crypto_pbkdf2_string(ptr %pass, i64 %plen, ptr %salt, i64 %slen, i64 %iter, i64 %olen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 129\n"
"  %rc = call i64 @anl_crypto_pbkdf2_sha256_hex(ptr %pass, i64 %plen, ptr %salt, i64 %slen, i64 %iter, i64 %olen, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %hexlen = mul i64 %olen, 2\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %hexlen)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 %hexlen)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %hexlen, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_crypto_pkey[] =
"define internal dso_local { ptr, i64 } @anl_crypto_ed25519_public_key_string(i64 %h, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 32\n"
"  %rc = call i64 @anl_crypto_ed25519_public_key(i64 %h, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 32)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 32)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 32, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_x25519_public_key_string(i64 %h, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 32\n"
"  %rc = call i64 @anl_crypto_x25519_public_key(i64 %h, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 32)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 32)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 32, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_ed25519_sign_string(i64 %h, ptr %msg, i64 %mlen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 64\n"
"  %rc = call i64 @anl_crypto_ed25519_sign(i64 %h, ptr %msg, i64 %mlen, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 64)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 64)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 64, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_crypto_x25519_shared_secret_string(i64 %h, ptr %peer, i64 %plen, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %out = alloca i8, i64 32\n"
"  %rc = call i64 @anl_crypto_x25519_shared_secret(i64 %h, ptr %peer, i64 %plen, ptr %out)\n"
"  %ok = icmp ne i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 32)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %out, i64 32)\n"
"  call void @anl_crypto_zeroize(ptr %out, i64 32)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 32, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_tls_helper[] =
"define internal dso_local { ptr, i64 } @anl_tls_recv_string(ptr %h, i64 %maxlen, i64 %timeout, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %toolarge = icmp ugt i64 %maxlen, 1048576\n"
"  br i1 %toolarge, label %fallback, label %checkzero\n"
"checkzero:\n"
"  %iszero = icmp eq i64 %maxlen, 0\n"
"  br i1 %iszero, label %empty, label %alloc\n"
"empty:\n"
"  %zbuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %z1 = insertvalue { ptr, i64 } undef, ptr %zbuf, 0\n"
"  %z2 = insertvalue { ptr, i64 } %z1, i64 0, 1\n"
"  ret { ptr, i64 } %z2\n"
"alloc:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %maxlen)\n"
"  %n = call i64 @anl_tls_recv(ptr %h, ptr %buf, i64 %maxlen, i64 %timeout)\n"
"  %bad = icmp slt i64 %n, 0\n"
"  br i1 %bad, label %fallback, label %done\n"
"done:\n"
"  %d1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %d2 = insertvalue { ptr, i64 } %d1, i64 %n, 1\n"
"  ret { ptr, i64 } %d2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_tls_query_string_helper(ptr %h, i64 %kind, i64 %field, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %buf = alloca i8, i64 16384\n"
"  %rc = call i64 @anl_tls_query_string(ptr %h, i64 %kind, i64 %field, ptr %buf, i64 16384)\n"
"  %ok = icmp sge i64 %rc, 0\n"
"  br i1 %ok, label %good, label %fallback\n"
"good:\n"
"  %zero = icmp eq i64 %rc, 0\n"
"  %alloclen = select i1 %zero, i64 1, i64 %rc\n"
"  %dst = call ptr @anl_alloc_or_abort(i64 %alloclen)\n"
"  %cp = call ptr @memcpy(ptr %dst, ptr %buf, i64 %rc)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %dst, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %rc, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_tls_buf_helper[] =
"define internal dso_local { ptr, i64 } @anl_tls_buf_string(ptr %p, i64 %len) nounwind {\n"
"entry:\n"
"  %isnull = icmp eq ptr %p, null\n"
"  br i1 %isnull, label %empty, label %copy\n"
"empty:\n"
"  %ebuf = call ptr @anl_alloc_or_abort(i64 1)\n"
"  %e1 = insertvalue { ptr, i64 } undef, ptr %ebuf, 0\n"
"  %e2 = insertvalue { ptr, i64 } %e1, i64 0, 1\n"
"  ret { ptr, i64 } %e2\n"
"copy:\n"
"  %zero = icmp eq i64 %len, 0\n"
"  %alloclen = select i1 %zero, i64 1, i64 %len\n"
"  %dst = call ptr @anl_alloc_or_abort(i64 %alloclen)\n"
"  %cp = call ptr @memcpy(ptr %dst, ptr %p, i64 %len)\n"
"  call void @anl_tls_free_buf(ptr %p, i64 %len)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %dst, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %len, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n";

static const char k_anl_time_iso_helper[] =
"define internal dso_local { ptr, i64 } @anl_time_iso8601_string(i64 %ts, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %buf = alloca i8, i64 33\n"
"  %n = call i64 @anl_time_format_utc(i64 %ts, ptr %buf, i64 33)\n"
"  %good = icmp sge i64 %n, 0\n"
"  br i1 %good, label %ok, label %fallback\n"
"ok:\n"
"  %dst = call ptr @anl_alloc_or_abort(i64 %n)\n"
"  %cp = call ptr @memcpy(ptr %dst, ptr %buf, i64 %n)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %dst, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %n, 1\n"
"  ret { ptr, i64 } %r2\n"
"fallback:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %f1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %f2 = insertvalue { ptr, i64 } %f1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %f2\n"
"}\n"
"\n"
;

static const char k_anl_gzip_helpers[] =
"define internal dso_local { ptr, i64 } @anl_gzip_compress_string(ptr %data, i64 %len, i64 %level, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_gzip_compress(ptr %data, i64 %len, i64 %level, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_zlib_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
"define internal dso_local { ptr, i64 } @anl_gzip_decompress_string(ptr %data, i64 %len, i64 %maxout, ptr %fb, i64 %fblen) nounwind {\n"
"entry:\n"
"  %outlen = alloca i64\n"
"  %p = call ptr @anl_gzip_decompress(ptr %data, i64 %len, i64 %maxout, ptr %outlen)\n"
"  %isnull = icmp eq ptr %p, null\n"
"  %l0 = load i64, ptr %outlen\n"
"  %neg = icmp slt i64 %l0, 0\n"
"  %bad = or i1 %isnull, %neg\n"
"  br i1 %bad, label %fb_label, label %ok\n"
"fb_label:\n"
"  %fbuf = call ptr @anl_alloc_or_abort(i64 %fblen)\n"
"  %fcp = call ptr @memcpy(ptr %fbuf, ptr %fb, i64 %fblen)\n"
"  %fr1 = insertvalue { ptr, i64 } undef, ptr %fbuf, 0\n"
"  %fr2 = insertvalue { ptr, i64 } %fr1, i64 %fblen, 1\n"
"  ret { ptr, i64 } %fr2\n"
"ok:\n"
"  %buf = call ptr @anl_alloc_or_abort(i64 %l0)\n"
"  %cp = call ptr @memcpy(ptr %buf, ptr %p, i64 %l0)\n"
"  call void @anl_zlib_free(ptr %p)\n"
"  %r1 = insertvalue { ptr, i64 } undef, ptr %buf, 0\n"
"  %r2 = insertvalue { ptr, i64 } %r1, i64 %l0, 1\n"
"  ret { ptr, i64 } %r2\n"
"}\n"
"\n"
;

static bool rewrite_helper_line(const unsigned char *line, size_t len,
                                anl_buf *out) {
  if (len >= 16u && memcmp(line, "define internal ", 16u) == 0) {
    return anl_buf_append(out, "define linkonce_odr ", 20u) &&
           anl_buf_append(out, line + 16u, len - 16u);
  }
  static const char intern_global[] = " = internal global ";
  static const char intern_const[] = " = internal constant ";
  static const char weak_global[] = " = linkonce_odr global ";
  static const char weak_const[] = " = linkonce_odr constant ";
  size_t rem = len;
  for (size_t i = 0; i + sizeof(intern_global) - 1u <= rem; ++i) {
    if (memcmp(line + i, intern_global, sizeof(intern_global) - 1u) == 0) {
      return anl_buf_append(out, line, i) &&
             anl_buf_append(out, weak_global, sizeof(weak_global) - 1u) &&
             anl_buf_append(out, line + i + sizeof(intern_global) - 1u,
                            rem - i - (sizeof(intern_global) - 1u));
    }
    if (memcmp(line + i, intern_const, sizeof(intern_const) - 1u) == 0) {
      return anl_buf_append(out, line, i) &&
             anl_buf_append(out, weak_const, sizeof(weak_const) - 1u) &&
             anl_buf_append(out, line + i + sizeof(intern_const) - 1u,
                            rem - i - (sizeof(intern_const) - 1u));
    }
  }
  return anl_buf_append(out, line, len);
}

static bool rewrite_native_helpers(anl_buf *out, size_t begin, size_t end) {
  if (begin > end || end > out->len) return false;
  anl_buf next;
  anl_buf_init(&next);
  bool ok = (begin == 0u ||
             anl_buf_append(&next, out->data, begin));
  size_t pos = begin;
  while (ok && pos < end) {
    size_t e = pos;
    while (e < end && out->data[e] != '\n') e += 1u;
    ok = rewrite_helper_line(out->data + pos, e - pos, &next);
    if (ok && e < end) ok = anl_buf_append_byte(&next, (unsigned char)'\n');
    pos = e < end ? e + 1u : end;
  }
  if (ok && end < out->len) {
    ok = anl_buf_append(&next, out->data + end, out->len - end);
  }
  if (!ok) {
    anl_buf_free(&next);
    return false;
  }
  anl_buf_free(out);
  *out = next;
  return true;
}

anl_llvm_target anl_llvm_host_target(void) {
#ifdef _WIN32
  return ANL_LLVM_TARGET_WINDOWS_GNU;
#else
  return ANL_LLVM_TARGET_LINUX;
#endif
}

const char *anl_llvm_target_triple(anl_llvm_target target) {
  switch (target) {
  case ANL_LLVM_TARGET_WINDOWS_GNU:
    return "x86_64-pc-windows-gnu";
  case ANL_LLVM_TARGET_LINUX:
  default:
    return "x86_64-pc-linux-gnu";
  }
}

const char *anl_llvm_target_datalayout(anl_llvm_target target) {
  switch (target) {
  case ANL_LLVM_TARGET_WINDOWS_GNU:
    return "e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128";
  case ANL_LLVM_TARGET_LINUX:
  default:
    return NULL;
  }
}

const char *anl_llvm_target_effective_datalayout(anl_llvm_target target) {
  const char *dl = anl_llvm_target_datalayout(target);
  if (dl != NULL) return dl;
  return "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128";
}

static anl_status llvm_emit_impl(anl_arena *arena, const anl_core_module *module,
                                const anl_ffi_env *ffi, const anl_llvm_debug *dbg,
                                const char *cpu,
                                const anl_llvm_native_config *native,
                                anl_llvm_target target,
                                anl_buf *out, anl_diag_list *diags) {
  if (!arena || !module || !out) return ANL_ERR_INVALID_ARGUMENT;
  bctx b;
  memset(&b, 0, sizeof(b));
  b.arena = arena;
  b.diags = diags;
  b.module = module;
  b.ffi = ffi;
  b.dbg = dbg;
  b.native = native;
  b.target = target;
  if (cpu != NULL && (strcmp(cpu, "x86-64-v2") == 0 ||
                      strcmp(cpu, "x86-64-v3") == 0 ||
                      strcmp(cpu, "native") == 0)) {
    b.simd_ssse3 = true;
  }
  if (cpu != NULL && (strcmp(cpu, "x86-64-v3") == 0 ||
                      strcmp(cpu, "native") == 0)) {
    b.simd_avx2 = true;
  }
  anl_buf_init(&b.globals);
  anl_buf_init(&b.declares);
  anl_buf_init(&b.drop_defs);
  anl_buf_init(&b.dyn_defs);
  anl_buf_init(&b.method_defs);
  anl_buf_init(&b.dbg_md);
  if (is_list(module->functions)) scan_fnrefs(&b, module->functions);
  if (is_list(module->imports)) scan_fnrefs(&b, module->imports);
  {
    bool found = false;
    if (is_list(module->functions))
      scan_method_values(module->functions, &found);
    if (!found && is_list(module->imports))
      scan_method_values(module->imports, &found);
    b.has_method_values = found;
  }
  {
    bool found = false;
    if (is_list(module->functions))
      scan_thread_ops(module->functions, &found);
    if (!found && is_list(module->imports))
      scan_thread_ops(module->imports, &found);
    b.need_thread = found;
  }
  if (dbg != NULL) {
    b.next_md = 1;
    b.file_md = b.next_md++;
    b.cu_md = b.next_md++;
    b.flag1_md = b.next_md++;
    b.flag2_md = b.next_md++;
    if (!anl_buf_append(&b.dbg_md, "!", 1)) return ANL_ERR_OOM;
    char tmp[128];
    int n = snprintf(tmp, sizeof(tmp), "%zu = !DIFile(filename: ", b.file_md);
    if (n < 0 || (size_t)n >= sizeof(tmp) ||
        !anl_buf_append(&b.dbg_md, tmp, (size_t)n) ||
        !md_quote_buf(&b.dbg_md, dbg->filename != NULL ? dbg->filename : "") ||
        !anl_buf_append(&b.dbg_md, ", directory: ", 13) ||
        !md_quote_buf(&b.dbg_md, dbg->directory != NULL ? dbg->directory : ".") ||
        !anl_buf_append(&b.dbg_md, ")\n", 2)) return ANL_ERR_OOM;
    if (!dbg_md_line(&b,
            "!%zu = distinct !DICompileUnit(language: DW_LANG_C11, file: !%zu, "
            "producer: \"anlangc\", isOptimized: false, emissionKind: FullDebug)",
            b.cu_md, b.file_md)) return ANL_ERR_OOM;
    if (!dbg_md_line(&b, "!%zu = !{i32 7, !\"Dwarf Version\", i32 5}",
                     b.flag1_md) ||
        !dbg_md_line(&b, "!%zu = !{i32 2, !\"Debug Info Version\", i32 3}",
                     b.flag2_md)) return ANL_ERR_OOM;
  }
  out->len = 0;
  if (dbg != NULL) {
    if (!anl_buf_append(out, "source_filename = ", 18) ||
        !md_quote_buf(out, dbg->filename != NULL ? dbg->filename : "") ||
        !anl_buf_append(out, "\n", 1)) return ANL_ERR_OOM;
  }
  {
    const char *datalayout = anl_llvm_target_datalayout(target);
    const char *triple = anl_llvm_target_triple(target);
    if (datalayout != NULL) {
      if (!b_append(&b, out,
                    "; anlang LLVM IR v1\ntarget datalayout = \"%s\"\ntarget triple = \"%s\"\n\n",
                    datalayout, triple)) return ANL_ERR_OOM;
    } else {
      if (!b_append(&b, out,
                    "; anlang LLVM IR v1\ntarget triple = \"%s\"\n\n",
                    triple)) return ANL_ERR_OOM;
    }
  }
  if (is_list(module->types)) {
    for (size_t i = 1; i < module->types->as.list.len; ++i) {
      const anl_sexpr *t = module->types->as.list.items[i];
      if (!form_is(t, "type") || t->as.list.len < 3) continue;
      if (atom_eq(t->as.list.items[1], "enum")) {
        size_t po = 0, pb = 0, ea = 0, tot = 0;
        if (!enum_layout(&b, t, &po, &pb, &ea, &tot)) return ANL_ERR_CHECK;
        size_t arrlen = (po - 4u) + pb;
        if (arrlen == 0) arrlen = 1;
        if (!b_append(&b, out, "%%enum.%.*s = type { i32, [%zu x i8] }\n",
                      (int)t->as.list.items[2]->as.atom.len,
                      t->as.list.items[2]->as.atom.data, arrlen)) return ANL_ERR_OOM;
        continue;
      }
      if (!atom_eq(t->as.list.items[1], "struct")) {
        bfail(&b, t, "opaque types are not supported by LLVM backend yet");
        return ANL_ERR_CHECK;
      }
      anl_repr_kind repr = ANL_REPR_NONE;
      if (!anl_layout_decl_repr(t, &repr)) {
        bfail(&b, t, "invalid repr annotation");
        return ANL_ERR_CHECK;
      }
      const bool packed = repr == ANL_REPR_C_PACKED;
      if (!b_append(&b, out, packed ? "%%struct.%.*s = type <{ " : "%%struct.%.*s = type { ",
                    (int)t->as.list.items[2]->as.atom.len,
                    t->as.list.items[2]->as.atom.data)) return ANL_ERR_OOM;
      bool first = true;
      for (size_t j = 3; j < t->as.list.len; ++j) {
        const anl_sexpr *fl = t->as.list.items[j];
        if (!form_is(fl, "field") || fl->as.list.len != 3) continue;
        char *fty = lltype(&b, fl->as.list.items[2]);
        if (!fty) return ANL_ERR_CHECK;
        if (!b_append(&b, out, "%s%s", first ? "" : ", ", fty)) return ANL_ERR_OOM;
        first = false;
      }
      if (!b_append(&b, out, packed ? " }>\n" : " }\n")) return ANL_ERR_OOM;
    }
    if (!b_append(&b, out, "\n")) return ANL_ERR_OOM;
  }
  if (is_list(module->imports)) {
    for (size_t i = 1; i < module->imports->as.list.len; ++i) {
      const anl_sexpr *fn = module->imports->as.list.items[i];
      if (!form_is(fn, "fn") || fn->as.list.len < 2 ||
          !is_atom(fn->as.list.items[1])) {
        continue;
      }
      const anl_sexpr *params = fn_part(fn, "params");
      const anl_sexpr *ret = fn_part(fn, "ret");
      if (!params || !ret || ret->as.list.len != 2) {
        bfail(&b, fn, "malformed imported function signature");
        return ANL_ERR_CHECK;
      }
      char *rty = lltype(&b, ret->as.list.items[1]);
      if (!rty) return b.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      anl_buf pts;
      anl_buf_init(&pts);
      for (size_t j = 1; j < params->as.list.len; ++j) {
        const anl_sexpr *p = params->as.list.items[j];
        if (!is_list(p) || p->as.list.len != 2) {
          anl_buf_free(&pts);
          bfail(&b, p, "malformed imported function parameter");
          return ANL_ERR_CHECK;
        }
        char *pty = lltype(&b, p->as.list.items[1]);
        if (!pty) {
          anl_buf_free(&pts);
          return b.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
        }
        if (!b_append(&b, &pts, "%s%s", j == 1 ? "" : ", ", pty)) {
          anl_buf_free(&pts);
          return ANL_ERR_OOM;
        }
      }
      bool ok = b_append(&b, out, "declare %s @%.*s(%.*s) nounwind\n", rty,
                         (int)fn->as.list.items[1]->as.atom.len,
                         fn->as.list.items[1]->as.atom.data,
                         (int)pts.len,
                         pts.data ? (char *)pts.data : "");
      anl_buf_free(&pts);
      if (!ok) return ANL_ERR_OOM;
    }
    if (!b_append(&b, out, "\n")) return ANL_ERR_OOM;
  }
  if (is_list(module->functions)) {
    for (size_t i = 1; i < module->functions->as.list.len; ++i) {
      if (!emit_function(&b, module->functions->as.list.items[i], out))
        return b.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  if (b.drop_defs.len > 0 &&
      !anl_buf_append(out, b.drop_defs.data, b.drop_defs.len))
    return ANL_ERR_OOM;
  if (b.dyn_defs.len > 0 &&
      !anl_buf_append(out, b.dyn_defs.data, b.dyn_defs.len))
    return ANL_ERR_OOM;
  if (b.method_defs.len > 0 &&
      !anl_buf_append(out, b.method_defs.data, b.method_defs.len))
    return ANL_ERR_OOM;
  size_t helpers_begin = out->len;
  if (b.need_str_join)
    if (!anl_buf_append(out, k_anl_str_join, strlen(k_anl_str_join))) return ANL_ERR_OOM;
  if (b.need_str_replace)
    if (!anl_buf_append(out, k_anl_str_replace, strlen(k_anl_str_replace))) return ANL_ERR_OOM;
  if (b.need_str_eqfast)
    if (!anl_buf_append(out, k_anl_str_eq_fast, strlen(k_anl_str_eq_fast))) return ANL_ERR_OOM;
  if (b.need_str_concat)
    if (!anl_buf_append(out, k_anl_str_concat, strlen(k_anl_str_concat))) return ANL_ERR_OOM;
  if (b.need_slice_ops) {
    if (!anl_buf_append(out, k_anl_slice_helpers, strlen(k_anl_slice_helpers))) return ANL_ERR_OOM;
    if (!anl_buf_append(out, k_anl_slice_helpers2, strlen(k_anl_slice_helpers2))) return ANL_ERR_OOM;
    if (!anl_buf_append(out, k_anl_slice_search, strlen(k_anl_slice_search)) ||
        !anl_buf_append(out, k_anl_slice_rotate, strlen(k_anl_slice_rotate))) return ANL_ERR_OOM;
  }
  if (b.need_str_repeat)
    if (!anl_buf_append(out, k_anl_str_repeat, strlen(k_anl_str_repeat))) return ANL_ERR_OOM;
  if (b.need_str_trim)
    if (!anl_buf_append(out, k_anl_str_trim, strlen(k_anl_str_trim))) return ANL_ERR_OOM;
  if (b.need_file_io || b.need_args_env) {
    if (!anl_buf_append(out, k_anl_io_common, strlen(k_anl_io_common))) return ANL_ERR_OOM;
  }
  if (b.need_args_env) {
    if (!anl_buf_append(out, k_anl_args_env, strlen(k_anl_args_env)) ||
        !anl_buf_append(out, k_anl_env_unset, strlen(k_anl_env_unset)) ||
        !anl_buf_append(out, k_anl_env_ext, strlen(k_anl_env_ext))) return ANL_ERR_OOM;
  }
  if (b.need_zlib) {
    if (!anl_buf_append(out, k_anl_zlib_helpers, strlen(k_anl_zlib_helpers)) ||
        !anl_buf_append(out, k_anl_gzip_helpers, strlen(k_anl_gzip_helpers))) return ANL_ERR_OOM;
  }
  if (b.need_crypto) {
    if (!anl_buf_append(out, k_anl_crypto_helpers, strlen(k_anl_crypto_helpers)) ||
        !anl_buf_append(out, k_anl_crypto_more, strlen(k_anl_crypto_more)) ||
        !anl_buf_append(out, k_anl_crypto_aead, strlen(k_anl_crypto_aead)) ||
        !anl_buf_append(out, k_anl_crypto_safe_helpers_a, strlen(k_anl_crypto_safe_helpers_a)) ||
        !anl_buf_append(out, k_anl_crypto_safe_helpers_b, strlen(k_anl_crypto_safe_helpers_b)) ||
        !anl_buf_append(out, k_anl_crypto_pbkdf2, strlen(k_anl_crypto_pbkdf2)) ||
        !anl_buf_append(out, k_anl_crypto_pkey, strlen(k_anl_crypto_pkey))) return ANL_ERR_OOM;
  }
  if (b.need_backend) {
    if (!anl_buf_append(out, k_anl_backend_helpers, strlen(k_anl_backend_helpers))) return ANL_ERR_OOM;
  }
  if (b.need_net) {
    if (!anl_buf_append(out, k_anl_net_helpers, strlen(k_anl_net_helpers)) ||
        !anl_buf_append(out, k_anl_net_resolve_helpers, strlen(k_anl_net_resolve_helpers)) ||
        !anl_buf_append(out, k_anl_net_udp_helper, strlen(k_anl_net_udp_helper)) ||
        !anl_buf_append(out, k_anl_tls_helper, strlen(k_anl_tls_helper)) ||
        !anl_buf_append(out, k_anl_tls_buf_helper, strlen(k_anl_tls_buf_helper)) ||
        !anl_buf_append(out, k_anl_time_iso_helper, strlen(k_anl_time_iso_helper))) return ANL_ERR_OOM;
  }
  if (b.need_fs) {
    if (!anl_buf_append(out, k_anl_fs_helpers, strlen(k_anl_fs_helpers)) ||
        !anl_buf_append(out, k_anl_fs_walk_helper, strlen(k_anl_fs_walk_helper))) return ANL_ERR_OOM;
  }
  if (b.need_os) {
    if (!anl_buf_append(out, k_anl_os_helpers, strlen(k_anl_os_helpers)) ||
        !anl_buf_append(out, k_anl_os_udp_helpers, strlen(k_anl_os_udp_helpers))) return ANL_ERR_OOM;
  }
  if (b.need_os && b.need_bytes) {
    if (!anl_buf_append(out, k_anl_os_zcopy_helpers, strlen(k_anl_os_zcopy_helpers))) return ANL_ERR_OOM;
  }
  if (b.need_bit_ops) {
    if (!anl_buf_append(out, k_anl_bit_ops, strlen(k_anl_bit_ops))) return ANL_ERR_OOM;
  }
  if (b.need_simd) {
    if (!anl_buf_append(out, k_anl_simd_helpers, strlen(k_anl_simd_helpers)) ||
        !anl_buf_append(out, k_anl_simd_load32, strlen(k_anl_simd_load32))) return ANL_ERR_OOM;
  }
  if (b.need_simd_shuffle_scalar) {
    if (!anl_buf_append(out, k_anl_simd_shuffle_scalar,
                        strlen(k_anl_simd_shuffle_scalar))) return ANL_ERR_OOM;
  }
  if (b.need_process) {
    const char *proc_helpers =
        b.target == ANL_LLVM_TARGET_WINDOWS_GNU ? k_anl_process_win
                                                : k_anl_process;
    if (!anl_buf_append(out, proc_helpers, strlen(proc_helpers)))
      return ANL_ERR_OOM;
  }
  if (b.need_process_ext) {
    if (!anl_buf_append(out, k_anl_process_ext, strlen(k_anl_process_ext))) return ANL_ERR_OOM;
  }
  if (b.need_time) {
    const char *time_helpers =
        b.target == ANL_LLVM_TARGET_WINDOWS_GNU ? k_anl_time_win : k_anl_time;
    if (!anl_buf_append(out, time_helpers, strlen(time_helpers)))
      return ANL_ERR_OOM;
  }
  if (b.need_vec) {
    if (!anl_buf_append(out, k_anl_vec, strlen(k_anl_vec)) ||
        !anl_buf_append(out, k_anl_vec_ext, strlen(k_anl_vec_ext)) ||
        !anl_buf_append(out, k_anl_vec_tostr, strlen(k_anl_vec_tostr)) ||
        !anl_buf_append(out, k_anl_vec_more, strlen(k_anl_vec_more)) ||
        !anl_buf_append(out, k_anl_vec_append6, strlen(k_anl_vec_append6)) ||
        !anl_buf_append(out, k_anl_vec_append5, strlen(k_anl_vec_append5)) ||
        !anl_buf_append(out, k_anl_vec_replace2, strlen(k_anl_vec_replace2)) ||
        !anl_buf_append(out, k_anl_vec_cursor, strlen(k_anl_vec_cursor)) ||
        !anl_buf_append(out, k_anl_vec_append4, strlen(k_anl_vec_append4)) ||
        !anl_buf_append(out, k_anl_vec_ops2, strlen(k_anl_vec_ops2)) ||
        !anl_buf_append(out, k_anl_vec_bytes, strlen(k_anl_vec_bytes)) ||
        !anl_buf_append(out, k_anl_vec_slice, strlen(k_anl_vec_slice)) ||
        !anl_buf_append(out, k_anl_vec_bulk, strlen(k_anl_vec_bulk)) ||
        !anl_buf_append(out, k_anl_vec_swap_helper, strlen(k_anl_vec_swap_helper))) return ANL_ERR_OOM;
  }
  if (b.need_bytes) {
    if (!anl_buf_append(out, k_anl_bytes_helpers_a, strlen(k_anl_bytes_helpers_a)) ||
        !anl_buf_append(out, k_anl_bytes_helpers_b, strlen(k_anl_bytes_helpers_b)) ||
        !anl_buf_append(out, k_anl_bytes_helpers2, strlen(k_anl_bytes_helpers2)) ||
        !anl_buf_append(out, k_anl_bytes_helpers3, strlen(k_anl_bytes_helpers3)) ||
        !anl_buf_append(out, k_anl_bytes_helpers4, strlen(k_anl_bytes_helpers4)) ||
        !anl_buf_append(out, k_anl_bytes_range_helpers_a, strlen(k_anl_bytes_range_helpers_a)) ||
        !anl_buf_append(out, k_anl_bytes_range_helpers_b, strlen(k_anl_bytes_range_helpers_b)) ||
        !anl_buf_append(out, k_anl_bytes_ops1, strlen(k_anl_bytes_ops1)) ||
        !anl_buf_append(out, k_anl_bytes_ops2, strlen(k_anl_bytes_ops2)) ||
        !anl_buf_append(out, k_anl_bytes_ops3a, strlen(k_anl_bytes_ops3a)) ||
        !anl_buf_append(out, k_anl_bytes_ops3b, strlen(k_anl_bytes_ops3b)) ||
        !anl_buf_append(out, k_anl_bytes_ops4, strlen(k_anl_bytes_ops4)) ||
        !anl_buf_append(out, k_anl_bytes_ops5, strlen(k_anl_bytes_ops5)) ||
        !anl_buf_append(out, k_anl_bytes_raw_helpers, strlen(k_anl_bytes_raw_helpers)) ||
        !anl_buf_append(out, k_anl_bytes_zeroize_helper, strlen(k_anl_bytes_zeroize_helper)) ||
        !anl_buf_append(out, k_anl_bytes_live_helpers, strlen(k_anl_bytes_live_helpers))) return ANL_ERR_OOM;
  }
  if (b.need_bytes_borrow) {
    if (!anl_buf_append(out, k_anl_bytes_borrow_helpers,
                        strlen(k_anl_bytes_borrow_helpers))) return ANL_ERR_OOM;
  }
  if (b.need_file_io) {
    if (!anl_buf_append(out, k_anl_file_io1, strlen(k_anl_file_io1)) ||
        !anl_buf_append(out, k_anl_file_io2, strlen(k_anl_file_io2)) ||
        !anl_buf_append(out, k_anl_file_io3, strlen(k_anl_file_io3)) ||
        !anl_buf_append(out, k_anl_file_io4, strlen(k_anl_file_io4)) ||
        !anl_buf_append(out, k_anl_file_io5, strlen(k_anl_file_io5)) ||
        !anl_buf_append(out, k_anl_file_io6, strlen(k_anl_file_io6)) ||
        !anl_buf_append(out, k_anl_file_errno, strlen(k_anl_file_errno))) return ANL_ERR_OOM;
  }
  if (b.need_str_extra) {
    if (!anl_buf_append(out, k_anl_str_pin_helpers, strlen(k_anl_str_pin_helpers)) ||
        !anl_buf_append(out, k_anl_str_extra1, strlen(k_anl_str_extra1)) ||
        !anl_buf_append(out, k_anl_str_extra2, strlen(k_anl_str_extra2)) ||
        !anl_buf_append(out, k_anl_str_load_le, strlen(k_anl_str_load_le)) ||
        !anl_buf_append(out, k_anl_str_find_special_helpers, strlen(k_anl_str_find_special_helpers)) ||
        !anl_buf_append(out, k_anl_str_find_special_slow_helpers, strlen(k_anl_str_find_special_slow_helpers)) ||
        !anl_buf_append(out, k_anl_str_parse_digits8_helpers, strlen(k_anl_str_parse_digits8_helpers)) ||
        !anl_buf_append(out, k_anl_str_parse_digits8_helpers2, strlen(k_anl_str_parse_digits8_helpers2)) ||
        !anl_buf_append(out, k_anl_str_scan_quoted_helpers, strlen(k_anl_str_scan_quoted_helpers)) ||
        !anl_buf_append(out, k_anl_str_scan_quoted_slow_helpers, strlen(k_anl_str_scan_quoted_slow_helpers)) ||
        !anl_buf_append(out, k_anl_str_from_u64, strlen(k_anl_str_from_u64)) ||
        !anl_buf_append(out, k_anl_str_from_i64, strlen(k_anl_str_from_i64)) ||
        !anl_buf_append(out, k_anl_str_from_u64_hex, strlen(k_anl_str_from_u64_hex)) ||
        !anl_buf_append(out, k_anl_str_from_f64, strlen(k_anl_str_from_f64))) return ANL_ERR_OOM;
    if (!ensure_plain_decl(&b, "R:malloc", "declare ptr @malloc(i64)") ||
        !ensure_plain_decl(&b, "R:memcmp", "declare i32 @memcmp(ptr, ptr, i64) readonly nounwind") ||
        !ensure_plain_decl(&b, "R:snprintf", "declare i32 @snprintf(ptr, i64, ptr, ...)"))
      return ANL_ERR_OOM;
  }
  if (!ensure_plain_decl(&b, "R:malloc", "declare ptr @malloc(i64)") ||
      !ensure_plain_decl(&b, "R:free", "declare void @free(ptr)")) return ANL_ERR_OOM;
  if (!anl_buf_append(out, k_anl_alloc_helper, strlen(k_anl_alloc_helper))) return ANL_ERR_OOM;
  if (!anl_buf_append(out, k_anl_alloc_helper_b, strlen(k_anl_alloc_helper_b))) return ANL_ERR_OOM;
  if (!anl_buf_append(out, k_anl_alloc_helper_c, strlen(k_anl_alloc_helper_c))) return ANL_ERR_OOM;
  size_t helpers_end = out->len;
  if (!b_append(&b, out, "declare void @abort()\n")) return ANL_ERR_OOM;
  if (dbg != NULL &&
      !b_append(&b, out,
                "declare void @llvm.dbg.declare(metadata, metadata, metadata)\n"
                "declare void @llvm.dbg.value(metadata, metadata, metadata)\n"))
    return ANL_ERR_OOM;
  if (b.globals.len > 0 && !anl_buf_append(out, b.globals.data, b.globals.len))
    return ANL_ERR_OOM;
  if (b.declares.len > 0 && !anl_buf_append(out, b.declares.data, b.declares.len))
    return ANL_ERR_OOM;
  if (dbg != NULL) {
    if (!dbg_md_line(&b, "!llvm.dbg.cu = !{!%zu}", b.cu_md) ||
        !dbg_md_line(&b, "!llvm.module.flags = !{!%zu, !%zu}",
                     b.flag1_md, b.flag2_md)) return ANL_ERR_OOM;
    if (b.dbg_md.len > 0 && !anl_buf_append(out, b.dbg_md.data, b.dbg_md.len))
      return ANL_ERR_OOM;
  }
  if (!b_append(&b, out,
      "!900000 = !{!\"anl.tbaa.root\"}\n"
      "!900001 = !{!\"anl.vec.hdr\", !900000, i64 0}\n"
      "!900002 = !{!\"anl.vec.data\", !900000, i64 0}\n"
      "!900003 = !{!\"anl.str.data\", !900000, i64 0}\n"
      "!900004 = !{!900001, !900001, i64 0}\n"
      "!900005 = !{!900002, !900002, i64 0}\n"
      "!900006 = !{!900003, !900003, i64 0}\n")) return ANL_ERR_OOM;
  if (!b_append(&b, out,
      "!900007 = !{!\"branch_weights\", i32 10000, i32 1}\n"
      "!900008 = !{!\"anl.vec.hdrptr\", !900000, i64 0}\n"
      "!900009 = !{!\"anl.vec.hdrlen\", !900000, i64 0}\n"
      "!900010 = !{!\"anl.vec.hdrcap\", !900000, i64 0}\n"
      "!900011 = !{!900008, !900008, i64 0}\n"
      "!900012 = !{!900009, !900009, i64 0}\n"
      "!900013 = !{!900010, !900010, i64 0}\n")) return ANL_ERR_OOM;
  if (b.native != NULL && b.native->shared_runtime) {
    if (!rewrite_native_helpers(out, helpers_begin, helpers_end)) {
      b.oom = true;
    }
  }
  if (b.native != NULL && b.native->abi_symbol_count > 0u &&
      b.native->abi_symbols != NULL) {
    if (b.native->abi_define) {
      for (size_t i = 0; i < b.native->abi_symbol_count; ++i) {
        const char *sym = b.native->abi_symbols[i];
        if (sym == NULL || !b_append(&b, out, "@%s = global i8 0\n",
                                     sym)) {
          b.oom = true;
          break;
        }
      }
    } else {
      for (size_t i = 0; i < b.native->abi_symbol_count; ++i) {
        const char *sym = b.native->abi_symbols[i];
        if (sym == NULL ||
            !b_append(&b, out, "@%s = external global i8\n", sym) ||
            !b_append(&b, out, "@__anl_abi_ref_%zu = private global ptr @%s\n",
                      i, sym)) {
          b.oom = true;
          break;
        }
      }
      if (!b.oom) {
        if (!b_append(&b, out, "@llvm.compiler.used = appending global [%zu x ptr]"
                           " [", b.native->abi_symbol_count)) {
          b.oom = true;
        }
        for (size_t i = 0; i < b.native->abi_symbol_count && !b.oom; ++i) {
          if (!b_append(&b, out, "%sptr @__anl_abi_ref_%zu",
                        i == 0u ? "" : ", ", i)) {
            b.oom = true;
          }
        }
        if (!b.oom &&
            !b_append(&b, out, "], section \"llvm.metadata\"\n")) {
          b.oom = true;
        }
      }
    }
    if (!b.oom) {
      if (!anl_buf_append_byte(out, (unsigned char)'\n')) b.oom = true;
    }
  }
  if (b.native != NULL && !b.native->abi_define &&
      b.native->abi_import_symbol_count > 0u &&
      b.native->abi_import_symbols != NULL) {
    for (size_t i = 0; i < b.native->abi_import_symbol_count; ++i) {
      const char *sym = b.native->abi_import_symbols[i];
      if (sym == NULL ||
          !b_append(&b, out, "@%s = external global i8\n", sym) ||
          !b_append(&b, out, "@__anl_abi_dep_ref_%zu = private global ptr @%s\n",
                    i, sym)) {
        b.oom = true;
        break;
      }
    }
    if (!b.oom) {
      if (!b_append(&b, out,
                    "@llvm.compiler.used = appending global [%zu x ptr] [",
                    b.native->abi_import_symbol_count)) {
        b.oom = true;
      }
    }
    for (size_t i = 0; i < b.native->abi_import_symbol_count && !b.oom; ++i) {
      if (!b_append(&b, out, "%sptr @__anl_abi_dep_ref_%zu",
                    i == 0u ? "" : ", ", i)) {
        b.oom = true;
      }
    }
    if (!b.oom &&
        !b_append(&b, out, "], section \"llvm.metadata\"\n\n")) {
      b.oom = true;
    }
  }
  anl_buf_free(&b.globals);
  anl_buf_free(&b.declares);
  anl_buf_free(&b.drop_defs);
  anl_buf_free(&b.dyn_defs);
  anl_buf_free(&b.method_defs);
  anl_buf_free(&b.dbg_md);
  if (b.failed) return ANL_ERR_CHECK;
  return b.oom ? ANL_ERR_OOM : ANL_OK;
}

anl_status anl_llvm_emit(anl_arena *arena, const anl_core_module *module,
                      anl_buf *out, anl_diag_list *diags) {
  return llvm_emit_impl(arena, module, NULL, NULL, NULL, NULL,
                        anl_llvm_host_target(), out, diags);
}

anl_status anl_llvm_emit_cpu(anl_arena *arena, const anl_core_module *module,
                             const char *cpu, anl_buf *out,
                             anl_diag_list *diags) {
  return llvm_emit_impl(arena, module, NULL, NULL, cpu, NULL,
                        anl_llvm_host_target(), out, diags);
}

anl_status anl_llvm_emit_ffi(anl_arena *arena, const anl_core_module *module,
                           const anl_ffi_env *ffi, anl_buf *out,
                           anl_diag_list *diags) {
  return llvm_emit_impl(arena, module, ffi, NULL, NULL, NULL,
                        anl_llvm_host_target(), out, diags);
}

anl_status anl_llvm_emit_ffi_target(anl_arena *arena,
                                    const anl_core_module *module,
                                    const anl_ffi_env *ffi,
                                    anl_llvm_target target,
                                    anl_buf *out, anl_diag_list *diags) {
  return llvm_emit_impl(arena, module, ffi, NULL, NULL, NULL, target,
                        out, diags);
}

anl_status anl_llvm_emit_debug(anl_arena *arena, const anl_core_module *module,
                               const anl_llvm_debug *dbg, anl_buf *out,
                               anl_diag_list *diags) {
  return llvm_emit_impl(arena, module, NULL, dbg, NULL, NULL,
                        anl_llvm_host_target(), out, diags);
}

anl_status anl_llvm_emit_debug_cpu(anl_arena *arena, const anl_core_module *module,
                                   const anl_llvm_debug *dbg, const char *cpu,
                                   anl_buf *out, anl_diag_list *diags) {
  return llvm_emit_impl(arena, module, NULL, dbg, cpu, NULL,
                        anl_llvm_host_target(), out, diags);
}

anl_status anl_llvm_emit_native_cpu(anl_arena *arena,
                                    const anl_core_module *module,
                                    const anl_llvm_debug *dbg, const char *cpu,
                                    const anl_llvm_native_config *native,
                                    anl_buf *out, anl_diag_list *diags) {
  return llvm_emit_impl(arena, module, NULL, dbg, cpu, native,
                        anl_llvm_host_target(), out, diags);
}

anl_status anl_llvm_emit_target(anl_arena *arena,
                                const anl_core_module *module,
                                const anl_llvm_debug *dbg, const char *cpu,
                                const anl_llvm_native_config *native,
                                anl_llvm_target target,
                                anl_buf *out, anl_diag_list *diags) {
  return llvm_emit_impl(arena, module, NULL, dbg, cpu, native, target,
                        out, diags);
}
