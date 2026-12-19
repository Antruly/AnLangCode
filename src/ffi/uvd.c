#include "anlangc/uvd.h"
#include "anlangc/sexpr.h"

#include <string.h>

typedef struct uvd_parser {
  uv_arena *arena;
  uv_diag_list *diags;
  bool failed;
  bool oom;
} uvd_parser;

static bool uvd_fail(uvd_parser *p, const uv_sexpr *at, const char *message) {
  if (!p->failed && p->diags != NULL) {
    uv_diag diag = {.code = UV_DIAG_E_FFI_ABI,
                    .rule = "FFI",
                    .node = (size_t)-1,
                    .span = at->span,
                    .message = message};
    if (!uv_diag_list_push(p->diags, diag)) {
      p->oom = true;
    }
  }
  p->failed = true;
  return false;
}

static bool is_list(const uv_sexpr *e) {
  return e != NULL && e->kind == UV_SEXPR_LIST;
}

static bool is_atom(const uv_sexpr *e) {
  return e != NULL && e->kind == UV_SEXPR_ATOM;
}

static bool is_string(const uv_sexpr *e) {
  return e != NULL && e->kind == UV_SEXPR_STRING;
}

static bool atom_is(const uv_sexpr *e, const char *text) {
  if (!is_atom(e)) {
    return false;
  }
  const size_t n = strlen(text);
  return e->as.atom.len == n && memcmp(e->as.atom.data, text, n) == 0;
}

static bool is_form(const uv_sexpr *e, const char *name) {
  return is_list(e) && e->as.list.len > 0 &&
         atom_is(e->as.list.items[0], name);
}

uv_status uv_uvd_apply(uv_arena *arena, uv_ffi_env *env, const char *source,
                       size_t length, uv_diag_list *diags) {
  if (arena == NULL || env == NULL || source == NULL) {
    return UV_ERR_INVALID_ARGUMENT;
  }
  uv_sexpr *root = NULL;
  uv_status status = uv_sexpr_parse(arena, source, length, &root, diags);
  if (status != UV_OK) {
    return status;
  }
  uvd_parser p = {.arena = arena, .diags = diags, .failed = false, .oom = false};
  if (!is_list(root) || root->as.list.len < 2 ||
      !atom_is(root->as.list.items[0], "uvd") ||
      !atom_is(root->as.list.items[1], "1")) {
    uvd_fail(&p, root, "expected (uvd 1 ...)");
    return p.oom ? UV_ERR_OOM : UV_ERR_CHECK;
  }

  const uv_sexpr *ffi_section = NULL;
  bool have_target = false;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const uv_sexpr *field = root->as.list.items[i];
    if (!is_list(field) || field->as.list.len == 0 ||
        !is_atom(field->as.list.items[0])) {
      uvd_fail(&p, field, "malformed uvd field");
      return p.oom ? UV_ERR_OOM : UV_ERR_CHECK;
    }
    const uv_sexpr *head = field->as.list.items[0];
    if (atom_is(head, "package") && field->as.list.len == 2 &&
        is_atom(field->as.list.items[1])) {
      continue;
    }
    if (atom_is(head, "target") && field->as.list.len == 2 &&
        is_string(field->as.list.items[1])) {
      const uv_sexpr *target = field->as.list.items[1];
      if (!uv_ffi_target_matches(env, target->as.string.data,
                                 target->as.string.len)) {
        uvd_fail(&p, target, "uvd target does not match loaded target ABI");
        return p.oom ? UV_ERR_OOM : UV_ERR_CHECK;
      }
      have_target = true;
      continue;
    }
    if (atom_is(head, "ffi")) {
      ffi_section = field;
      continue;
    }
    uvd_fail(&p, head, "unknown uvd field");
    return p.oom ? UV_ERR_OOM : UV_ERR_CHECK;
  }
  if (!have_target) {
    uvd_fail(&p, root, "uvd is missing target");
    return p.oom ? UV_ERR_OOM : UV_ERR_CHECK;
  }
  if (ffi_section == NULL) {
    return UV_OK;
  }

  for (size_t i = 1; i < ffi_section->as.list.len; ++i) {
    const uv_sexpr *entry = ffi_section->as.list.items[i];
    if (!is_form(entry, "allow-library") || entry->as.list.len != 2 ||
        !is_string(entry->as.list.items[1])) {
      uvd_fail(&p, entry, "ffi entry must be (allow-library \"NAME\")");
      return p.oom ? UV_ERR_OOM : UV_ERR_CHECK;
    }
    const uv_sexpr *name = entry->as.list.items[1];
    uv_ffi_allowed_library *lib = (uv_ffi_allowed_library *)uv_arena_alloc(
        arena, sizeof(uv_ffi_allowed_library),
        _Alignof(uv_ffi_allowed_library));
    if (lib == NULL) {
      return UV_ERR_OOM;
    }
    lib->name = name->as.string.data;
    lib->name_len = name->as.string.len;
    lib->next = env->allowed_libraries;
    env->allowed_libraries = lib;
  }
  env->restrict_libraries = true;
  return UV_OK;
}
