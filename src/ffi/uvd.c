#include "anlangc/uvd.h"
#include "anlangc/sexpr.h"

#include <string.h>

typedef struct uvd_parser {
  anl_arena *arena;
  anl_diag_list *diags;
  bool failed;
  bool oom;
} uvd_parser;

static bool uvd_fail(uvd_parser *p, const anl_sexpr *at, const char *message) {
  if (!p->failed && p->diags != NULL) {
    anl_diag diag = {.code = ANL_DIAG_E_FFI_ABI,
                    .rule = "FFI",
                    .node = (size_t)-1,
                    .span = at->span,
                    .message = message};
    if (!anl_diag_list_push(p->diags, diag)) {
      p->oom = true;
    }
  }
  p->failed = true;
  return false;
}

static bool is_list(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_LIST;
}

static bool is_atom(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_ATOM;
}

static bool is_string(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_STRING;
}

static bool atom_is(const anl_sexpr *e, const char *text) {
  if (!is_atom(e)) {
    return false;
  }
  const size_t n = strlen(text);
  return e->as.atom.len == n && memcmp(e->as.atom.data, text, n) == 0;
}

static bool is_form(const anl_sexpr *e, const char *name) {
  return is_list(e) && e->as.list.len > 0 &&
         atom_is(e->as.list.items[0], name);
}

anl_status anl_uvd_apply(anl_arena *arena, anl_ffi_env *env, const char *source,
                       size_t length, anl_diag_list *diags) {
  if (arena == NULL || env == NULL || source == NULL) {
    return ANL_ERR_INVALID_ARGUMENT;
  }
  anl_sexpr *root = NULL;
  anl_status status = anl_sexpr_parse(arena, source, length, &root, diags);
  if (status != ANL_OK) {
    return status;
  }
  uvd_parser p = {.arena = arena, .diags = diags, .failed = false, .oom = false};
  if (!is_list(root) || root->as.list.len < 2 ||
      !atom_is(root->as.list.items[0], "uvd") ||
      !atom_is(root->as.list.items[1], "1")) {
    uvd_fail(&p, root, "expected (uvd 1 ...)");
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }

  const anl_sexpr *ffi_section = NULL;
  bool have_target = false;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *field = root->as.list.items[i];
    if (!is_list(field) || field->as.list.len == 0 ||
        !is_atom(field->as.list.items[0])) {
      uvd_fail(&p, field, "malformed uvd field");
      return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
    const anl_sexpr *head = field->as.list.items[0];
    if (atom_is(head, "package") && field->as.list.len == 2 &&
        is_atom(field->as.list.items[1])) {
      continue;
    }
    if (atom_is(head, "target") && field->as.list.len == 2 &&
        is_string(field->as.list.items[1])) {
      const anl_sexpr *target = field->as.list.items[1];
      if (!anl_ffi_target_matches(env, target->as.string.data,
                                 target->as.string.len)) {
        uvd_fail(&p, target, "uvd target does not match loaded target ABI");
        return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
      have_target = true;
      continue;
    }
    if (atom_is(head, "ffi")) {
      ffi_section = field;
      continue;
    }
    uvd_fail(&p, head, "unknown uvd field");
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  if (!have_target) {
    uvd_fail(&p, root, "uvd is missing target");
    return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  if (ffi_section == NULL) {
    return ANL_OK;
  }

  for (size_t i = 1; i < ffi_section->as.list.len; ++i) {
    const anl_sexpr *entry = ffi_section->as.list.items[i];
    if (!is_form(entry, "allow-library") || entry->as.list.len != 2 ||
        !is_string(entry->as.list.items[1])) {
      uvd_fail(&p, entry, "ffi entry must be (allow-library \"NAME\")");
      return p.oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
    const anl_sexpr *name = entry->as.list.items[1];
    anl_ffi_allowed_library *lib = (anl_ffi_allowed_library *)anl_arena_alloc(
        arena, sizeof(anl_ffi_allowed_library),
        _Alignof(anl_ffi_allowed_library));
    if (lib == NULL) {
      return ANL_ERR_OOM;
    }
    lib->name = name->as.string.data;
    lib->name_len = name->as.string.len;
    lib->next = env->allowed_libraries;
    env->allowed_libraries = lib;
  }
  env->restrict_libraries = true;
  return ANL_OK;
}
