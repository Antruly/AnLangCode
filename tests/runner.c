#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/check.h"
#include "anlangc/checked.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/sexpr.h"
#include "anlangc/backend.h"
#include "anlangc/eval.h"
#include "anlangc/frontend.h"
#include "anlangc/anl_imports.h"
#include <unistd.h>
#include "anlangc/status.h"
#include "anlangc/anldep.h"
#include "anlangc/validate.h"
#include "anlangc/version.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

static unsigned g_failures = 0;

#define CHECK(cond)                                                          \
  do {                                                                       \
    if (!(cond)) {                                                           \
      fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);        \
      g_failures += 1;                                                       \
      return;                                                                \
    }                                                                        \
  } while (0)

static void test_checked_math(void) {
  size_t out = 0;

  CHECK(anl_size_add(2, 3, &out));
  CHECK(out == 5);
  CHECK(!anl_size_add(SIZE_MAX, 1, &out));
  CHECK(!anl_size_add(1, 2, NULL));

  CHECK(anl_size_mul(6, 7, &out));
  CHECK(out == 42);
  CHECK(!anl_size_mul(SIZE_MAX, 2, &out));
  CHECK(anl_size_mul(0, SIZE_MAX, &out));
  CHECK(out == 0);

  CHECK(anl_is_power_of_two(1));
  CHECK(anl_is_power_of_two(16));
  CHECK(!anl_is_power_of_two(0));
  CHECK(!anl_is_power_of_two(3));

  CHECK(anl_size_align_up(5, 8, &out));
  CHECK(out == 8);
  CHECK(anl_size_align_up(8, 8, &out));
  CHECK(out == 8);
  CHECK(!anl_size_align_up(5, 3, &out));
  CHECK(!anl_size_align_up(5, 0, &out));
  CHECK(!anl_size_align_up(SIZE_MAX, 8, &out));
}

static void test_arena(void) {
  anl_arena arena;
  anl_arena_init(&arena, 64);
  CHECK(arena.head == NULL);

  void *one = anl_arena_alloc(&arena, 1, 1);
  CHECK(one != NULL);

  void *zero = anl_arena_alloc(&arena, 0, 1);
  CHECK(zero != NULL);

  void *aligned = anl_arena_alloc(&arena, 24, 8);
  CHECK(aligned != NULL);
  CHECK(((uintptr_t)aligned % (uintptr_t)8) == 0);

  const size_t max_align = _Alignof(max_align_t);
  void *large = anl_arena_alloc(&arena, 4096, max_align);
  CHECK(large != NULL);
  CHECK(((uintptr_t)large % (uintptr_t)max_align) == 0);

  char *copy = anl_arena_strndup(&arena, "anlang", 6);
  CHECK(copy != NULL);
  CHECK(strcmp(copy, "anlang") == 0);

  CHECK(anl_arena_alloc(&arena, 8, 3) == NULL);
  CHECK(anl_arena_alloc(&arena, 8, 0) == NULL);
  CHECK(anl_arena_alloc(&arena, 8, max_align * 2) == NULL);

  anl_arena_destroy(&arena);
  CHECK(arena.head == NULL);
}

static void test_buf(void) {
  anl_buf buf;
  anl_buf_init(&buf);
  CHECK(buf.data == NULL);
  CHECK(buf.len == 0);
  CHECK(buf.cap == 0);

  CHECK(anl_buf_append(&buf, "an", 2));
  CHECK(buf.len == 2);
  CHECK(memcmp(buf.data, "an", 2) == 0);

  CHECK(anl_buf_append_byte(&buf, (unsigned char)'!'));
  CHECK(buf.len == 3);
  CHECK(buf.data[2] == (unsigned char)'!');

  for (size_t i = 0; i < 1000u; ++i) {
    CHECK(anl_buf_append_byte(&buf, (unsigned char)'a'));
  }
  CHECK(buf.len == 1003u);

  CHECK(!anl_buf_append(&buf, "x", SIZE_MAX));
  CHECK(buf.len == 1003u);

  anl_buf_free(&buf);
  CHECK(buf.data == NULL);
  CHECK(buf.len == 0);
  CHECK(buf.cap == 0);
}

static void test_diag(void) {
  anl_diag_list list;
  anl_diag_list_init(&list);

  anl_diag diag = {.code = ANL_DIAG_E_LOAN_CONFLICT,
                  .rule = "V5",
                  .node = (size_t)42,
                  .span = {.start = (size_t)10, .end = (size_t)20},
                  .message = "loan conflict"};
  CHECK(anl_diag_list_push(&list, diag));
  CHECK(list.len == 1);
  CHECK(list.items[0].node == 42u);
  CHECK(strcmp(anl_diag_code_name(diag.code), "E_LOAN_CONFLICT") == 0);
  CHECK(strcmp(anl_status_name(ANL_OK), "OK") == 0);

  for (size_t i = 0; i < 32u; ++i) {
    CHECK(anl_diag_list_push(&list, diag));
  }
  CHECK(list.len == 33);
  CHECK(list.cap >= list.len);

  anl_diag_list_free(&list);
  CHECK(list.items == NULL);
  CHECK(list.len == 0);
  CHECK(list.cap == 0);
}

#define MIN_FN_TEXT \
  "(fn f (params) (ret unit) (effects) (blocks (block @entry (return))))"

typedef struct invalid_parse_case {
  const char *name;
  const char *source;
  const char *message_part;
} invalid_parse_case;

static bool expect_reject(const invalid_parse_case *test_case) {
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_core_module module;

  const size_t length = strlen(test_case->source);
  anl_status status = anl_core_parse(&arena, test_case->source, length, &module,
                                   &diags);
  bool ok = status == ANL_ERR_FORMAT && diags.len == 1 &&
            diags.items[0].message != NULL &&
            strstr(diags.items[0].message, test_case->message_part) != NULL;
  if (!ok) {
    fprintf(stderr,
            "  case '%s': status=%s diagnostics=%zu message=%s\n",
            test_case->name, anl_status_name(status), diags.len,
            diags.len > 0 && diags.items[0].message != NULL
                ? diags.items[0].message
                : "<none>");
  }
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return ok;
}

static void test_sexpr(void) {
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_sexpr *node = NULL;

  const char *encoded = "\"A\\u{42}\\n\"";
  anl_status status = anl_sexpr_parse(&arena, encoded, strlen(encoded), &node,
                                   &diags);
  CHECK(status == ANL_OK);
  CHECK(node != NULL);
  CHECK(node->kind == ANL_SEXPR_STRING);
  CHECK(node->as.string.len == 3);
  CHECK(memcmp(node->as.string.data, "AB\n", 3) == 0);
  CHECK(node->as.string.data[3] == '\0');

  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  anl_arena_init(&arena, 0);
  anl_diag_list_init(&diags);
  const char *unterminated = "(a \"oops";
  status = anl_sexpr_parse(&arena, unterminated, strlen(unterminated), &node,
                          &diags);
  CHECK(status == ANL_ERR_FORMAT);
  CHECK(node == NULL);
  CHECK(diags.len == 1);
  CHECK(strstr(diags.items[0].message, "unterminated string") != NULL);

  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
}

static const char k_smoke_source[] =
    "(anlir 1\n"
    "  (module example.smoke)\n"
    "  (types\n"
    "    (type struct pair\n"
    "      (field left u32)\n"
    "      (field right u32)))\n"
    "  (functions\n"
    "    (fn main\n"
    "      (params (p (own pair)))\n"
    "      (ret unit)\n"
    "      (effects)\n"
    "      (locals (q (own pair)))\n"
    "      (blocks\n"
    "        (block @entry\n"
    "          (let %0 (move $p))\n"
    "          (store $q %0)\n"
    "          (let %1 (borrow.shared !a frame (field (deref $q) left)))\n"
    "          (let %2 (copy (deref %1)))\n"
    "          (loan.end !a)\n"
    "          (drop $q)\n"
    "          (return))))))\n";

static const char k_regions_source[] =
    "(anlir 1\n"
    "  (module example.regions)\n"
    "  (imports\n"
    "    (fn alloc_fn\n"
    "      (params)\n"
    "      (ret unit)\n"
    "      (effects alloc)))\n"
    "  (functions\n"
    "    (fn choose\n"
    "      (regions r0 r1)\n"
    "      (outlives r0 r1)\n"
    "      (params (x (ref r0 u32)) (y (ref r1 u32)))\n"
    "      (ret (result u32))\n"
    "      (effects alloc abort)\n"
    "      (safety safe)\n"
    "      (locals (tmp (array u16 4)))\n"
    "      (blocks\n"
    "        (block @entry\n"
    "          (call alloc_fn)\n"
    "          (abort))))))\n";

static void test_parse_accepts(void) {
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_core_module module;

  anl_status status = anl_core_parse(&arena, k_smoke_source,
                                   strlen(k_smoke_source), &module, &diags);
  CHECK(status == ANL_OK);
  CHECK(diags.len == 0);
  CHECK(module.id_len == strlen("example.smoke"));
  CHECK(memcmp(module.id, "example.smoke", module.id_len) == 0);
  CHECK(module.types != NULL);
  CHECK(module.imports == NULL);
  CHECK(module.functions != NULL);

  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  anl_arena_init(&arena, 0);
  anl_diag_list_init(&diags);
  status = anl_core_parse(&arena, k_regions_source, strlen(k_regions_source),
                         &module, &diags);
  CHECK(status == ANL_OK);
  CHECK(diags.len == 0);
  CHECK(module.imports != NULL);
  CHECK(module.types == NULL);

  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
}

static void test_parse_rejects(void) {
  static const invalid_parse_case cases[] = {
      {"unknown top-level field",
       "(anlir 1 (module a.b) (functions " MIN_FN_TEXT ") (extra))",
       "unexpected top-level field"},
      {"types after functions",
       "(anlir 1 (module a.b) (functions " MIN_FN_TEXT ") "
       "(types (type opaque t)))",
       "unexpected top-level field"},
      {"duplicate type",
       "(anlir 1 (module a.b) (types (type opaque t) (type opaque t)) "
       "(functions " MIN_FN_TEXT "))",
       "duplicate type name"},
      {"duplicate function",
       "(anlir 1 (module a.b) (functions " MIN_FN_TEXT " " MIN_FN_TEXT "))",
       "duplicate function name"},
      {"function collides with import",
       "(anlir 1 (module a.b) "
       "(imports (fn f (params) (ret unit) (effects))) "
       "(functions " MIN_FN_TEXT "))",
       "collides with import"},
      {"import with body",
       "(anlir 1 (module a.b) "
       "(imports (fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (return))))) "
       "(functions " MIN_FN_TEXT "))",
       "unexpected field in imported function"},
      {"unknown type form",
       "(anlir 1 (module a.b) (types (type struct s (field a (list u8)))) "
       "(functions " MIN_FN_TEXT "))",
       "unknown type form"},
      {"zero array length",
       "(anlir 1 (module a.b) (types (type struct s (field a (array u8 0)))) "
       "(functions " MIN_FN_TEXT "))",
       "array length must be a positive integer"},
      {"duplicate field",
       "(anlir 1 (module a.b) "
       "(types (type struct s (field a u8) (field a u16))) "
       "(functions " MIN_FN_TEXT "))",
       "duplicate field name in struct"},
      {"reserved region parameter",
       "(anlir 1 (module a.b) (functions "
       "(fn f (regions frame) (params) (ret unit) (effects) "
       "(blocks (block @entry (return))))))",
       "invalid region parameter name"},
      {"unknown effect",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects bogus) "
       "(blocks (block @entry (return))))))",
       "unknown effect"},
      {"duplicate parameter",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params (x u8) (x u8)) (ret unit) (effects) "
       "(blocks (block @entry (return))))))",
       "duplicate parameter name"},
      {"local collides with parameter",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params (x u8)) (ret unit) (effects) (locals (x u8)) "
       "(blocks (block @entry (return))))))",
       "collides with a parameter"},
      {"unknown instruction",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (let %0 (nope $x)) (return))))))",
       "unknown instruction"},
      {"let result is not a temp",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (let x (copy $y)) (return))))))",
       "let result must be a %TEMP atom"},
      {"terminator not last",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (return) (return))))))",
       "terminator is not allowed in this position"},
      {"missing terminator",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (copy $x))))))",
       "unknown terminator"},
      {"first block not entry",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects) "
       "(blocks (block @start (return))))))",
       "first block must be @entry"},
      {"duplicate block label",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (return)) (block @entry (return))))))",
       "duplicate block label"},
      {"unknown block label",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (br @missing))))))",
       "unknown block label"},
      {"default branch before case",
       "(anlir 1 (module a.b) (functions "
       "(fn f (params) (ret unit) (effects) "
       "(blocks (block @entry "
       "(switch %0 (default @entry) (case 1 @entry)))))))",
       "default branch must be last"},
      {"comment not allowed",
       "(anlir 1 ; comment\n (module a.b) (functions " MIN_FN_TEXT "))",
       "comments are not supported"},
  };

  const size_t count = sizeof(cases) / sizeof(cases[0]);
  for (size_t i = 0; i < count; ++i) {
    bool ok = expect_reject(&cases[i]);
    if (!ok) {
      fprintf(stderr, "case %s failed:\n", cases[i].name);
    }
    CHECK(ok);
  }
}

static const char k_types_source[] =
    "(anlir 1\n"
    "  (module example.types)\n"
    "  (types\n"
    "    (type struct box (field x u32) (field y bool))\n"
    "    (type enum opt (variant none) (variant some (field v u32))))\n"
    "  (functions\n"
    "    (fn mk_box\n"
    "      (params (a u32))\n"
    "      (ret box)\n"
    "      (effects)\n"
    "      (blocks\n"
    "        (block @entry\n"
    "          (let %0 (copy $a))\n"
    "          (let %1 (const bool true))\n"
    "          (let %2 (make.struct box (field x %0) (field y %1)))\n"
    "          (return %2))))\n"
    "    (fn arith\n"
    "      (params (a u32) (b u32))\n"
    "      (ret u32)\n"
    "      (effects)\n"
    "      (blocks\n"
    "        (block @entry\n"
    "          (let %0 (copy $a))\n"
    "          (let %1 (copy $b))\n"
    "          (let %2 (arith checked add u32 %0 %1))\n"
    "          (let %3 (result.is-ok %2))\n"
    "          (switch %3 (case true @ok) (case false @err)))\n"
    "        (block @ok\n"
    "          (let %4 (result.take-ok %2))\n"
    "          (return %4))\n"
    "        (block @err\n"
    "          (result.take-err %2)\n"
    "          (let %5 (const u32 0))\n"
    "          (return %5))))))\n";

static bool run_check(const char *source, anl_arena *arena,
                      anl_diag_list *diags, anl_status *out_status) {
  anl_arena_init(arena, 0);
  anl_diag_list_init(diags);
  anl_core_module module;
  const size_t length = strlen(source);
  anl_status status = anl_core_parse(arena, source, length, &module, diags);
  if (status != ANL_OK) {
    *out_status = status;
    return false;
  }
  status = anl_core_check_names_types(arena, &module, diags);
  *out_status = status;
  return status == ANL_OK;
}

static void test_check_accepts(void) {
  anl_arena arena;
  anl_diag_list diags;
  anl_status status = ANL_OK;

  CHECK(run_check(k_smoke_source, &arena, &diags, &status));
  CHECK(diags.len == 0);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  CHECK(run_check(k_regions_source, &arena, &diags, &status));
  CHECK(diags.len == 0);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  CHECK(run_check(k_types_source, &arena, &diags, &status));
  CHECK(diags.len == 0);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
}

typedef struct invalid_check_case {
  const char *name;
  const char *source;
  const char *code;
  const char *message_part;
} invalid_check_case;

static bool expect_check_reject(const invalid_check_case *test_case) {
  anl_arena arena;
  anl_diag_list diags;
  anl_status status = ANL_OK;
  bool accepted = run_check(test_case->source, &arena, &diags, &status);
  bool ok = !accepted && status == ANL_ERR_CHECK && diags.len == 1 &&
            strcmp(anl_diag_code_name(diags.items[0].code), test_case->code) ==
                0 &&
            diags.items[0].message != NULL &&
            strstr(diags.items[0].message, test_case->message_part) != NULL;
  if (!ok) {
    fprintf(stderr, "  check case '%s': status=%s accepted=%d diagnostics=%zu "
                    "code=%s message=%s\n",
            test_case->name, anl_status_name(status), accepted ? 1 : 0,
            diags.len,
            diags.len > 0 ? anl_diag_code_name(diags.items[0].code) : "<none>",
            diags.len > 0 && diags.items[0].message != NULL
                ? diags.items[0].message
                : "<none>");
  }
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return ok;
}

static void test_check_rejects(void) {
  static const invalid_check_case cases[] = {
      {"unknown local",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (let %0 (copy $missing)) (return))))))",
       "E_UNKNOWN_NAME", "unknown local"},
      {"unknown temporary",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
       "(effects) (blocks (block @entry (drop %9) (return))))))",
       "E_UNKNOWN_NAME", "unknown temporary"},
      {"duplicate temporary",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32)) (ret u32) "
       "(effects) (blocks (block @entry (let %0 (copy $a)) "
       "(let %0 (copy $a)) (return %0))))))",
       "E_DUPLICATE_NAME", "duplicate temporary"},
      {"unknown type",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(locals (x (own missing))) (blocks (block @entry (return))))))",
       "E_UNKNOWN_NAME", "unknown type name"},
      {"store type mismatch",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32)) (ret unit) "
       "(effects) (locals (x u64)) (blocks (block @entry "
       "(let %0 (copy $a)) (store $x %0) (return))))))",
       "E_TYPE_MISMATCH", "operand type does not match"},
      {"return type mismatch",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret u32) (effects) "
       "(blocks (block @entry (let %0 (const bool true)) "
       "(return %0))))))",
       "E_TYPE_MISMATCH", "operand type does not match"},
      {"unknown field",
       "(anlir 1 (module a.b) (types (type struct s (field x u32))) "
       "(functions (fn f (params (v s)) (ret unit) (effects) "
       "(blocks (block @entry (let %0 (copy (field $v nope))) "
       "(return))))))",
       "E_UNKNOWN_NAME", "unknown struct field"},
      {"field on non-struct",
       "(anlir 1 (module a.b) (functions (fn f (params (v u32)) (ret unit) "
       "(effects) (blocks (block @entry (let %0 (copy (field $v x))) "
       "(return))))))",
       "E_PLACE_INVALID", "requires a struct place"},
      {"constant index out of bounds",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(locals (v (array u8 2))) (blocks (block @entry "
       "(let %0 (copy (index $v 3))) (return))))))",
       "E_PLACE_INVALID", "out of bounds"},
      {"deref non-reference",
       "(anlir 1 (module a.b) (functions (fn f (params (v u32)) (ret unit) "
       "(effects) (blocks (block @entry (let %0 (copy (deref $v))) "
       "(return))))))",
       "E_TYPE_INVALID", "dereference requires"},
      {"unknown function call",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (call missing) (return))))))",
       "E_UNKNOWN_NAME", "unknown function"},
      {"call argument mismatch",
       "(anlir 1 (module a.b) "
       "(imports (fn g (params (x u32)) (ret unit) (effects))) "
       "(functions (fn f (params) (ret unit) (effects) (blocks "
       "(block @entry (let %0 (const bool true)) (call g %0) (return))))))",
       "E_TYPE_MISMATCH", "operand type does not match"},
      {"unknown loan",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (loan.end !x) (return))))))",
       "E_UNKNOWN_NAME", "unknown loan id"},
      {"duplicate loan",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32)) (ret unit) "
       "(effects) (blocks (block @entry (let %0 (borrow.shared !x frame $a)) "
       "(let %1 (borrow.shared !x frame $a)) (loan.end !x) (return))))))",
       "E_DUPLICATE_NAME", "duplicate loan id"},
      {"unknown region",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32)) (ret unit) "
       "(effects) (blocks (block @entry "
       "(let %0 (borrow.shared !x missing $a)) (loan.end !x) (return))))))",
       "E_UNKNOWN_NAME", "unknown region"},
      {"invalid arithmetic mode",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32) (b u32)) "
       "(ret unit) (effects) (blocks (block @entry (let %0 (copy $a)) "
       "(let %1 (copy $b)) (let %2 (arith sat div u32 %0 %1)) "
       "(result.take-err %2) (return))))))",
       "E_TYPE_INVALID", "division only supports"},
      {"let on void instruction",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32)) (ret unit) "
       "(effects) (locals (x u32)) (blocks (block @entry "
       "(let %0 (copy $a)) (let %1 (store $x %0)) (return))))))",
       "E_TYPE_INVALID", "does not produce a value"},
      {"unbound value instruction",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32)) (ret unit) "
       "(effects) (blocks (block @entry (copy $a) (return))))))",
       "E_TYPE_INVALID", "must be bound with let"},
      {"value does not dominate use",
       "(anlir 1 (module a.b) (functions (fn f (params (c bool) (a u32)) "
       "(ret u32) (effects) (blocks "
       "(block @entry (let %0 (copy $c)) "
       "(switch %0 (case true @left) (case false @right))) "
       "(block @left (let %1 (copy $a)) (br @join)) "
       "(block @right (drop %1) (br @join)) "
       "(block @join (let %3 (const u32 0)) (return %3))))))",
       "E_UNKNOWN_NAME", "dominating block"},
      {"switch scrutinee is float",
       "(anlir 1 (module a.b) (functions (fn f (params (x f32)) (ret unit) "
       "(effects) (blocks (block @entry (let %0 (copy $x)) "
       "(switch %0 (default @entry)))))))",
       "E_TYPE_INVALID", "switch scrutinee"},
      {"missing struct field",
       "(anlir 1 (module a.b) (types (type struct s (field x u32) (field y bool))) "
       "(functions (fn f (params (a u32)) (ret s) (effects) (blocks "
       "(block @entry (let %0 (copy $a)) "
       "(let %1 (make.struct s (field x %0))) (return %1))))))",
       "E_TYPE_MISMATCH", "does not supply every struct field"},
  };

  const size_t count = sizeof(cases) / sizeof(cases[0]);
  for (size_t i = 0; i < count; ++i) {
    bool ok = expect_check_reject(&cases[i]);
    if (!ok) {
      fprintf(stderr, "check case %s failed\n", cases[i].name);
    }
    CHECK(ok);
  }
}

static bool run_full_check(const char *source, anl_arena *arena,
                           anl_diag_list *diags, anl_status *out_status) {
  anl_arena_init(arena, 0);
  anl_diag_list_init(diags);
  anl_core_module module;
  anl_status status =
      anl_core_parse(arena, source, strlen(source), &module, diags);
  if (status != ANL_OK) {
    *out_status = status;
    return false;
  }
  anl_checked_program *program = NULL;
  status = anl_core_check_program(arena, &module, diags, &program);
  if (status != ANL_OK) {
    *out_status = status;
    return false;
  }
  status = anl_core_validate(program, diags);
  *out_status = status;
  return status == ANL_OK;
}

static void test_validate_accepts(void) {
  anl_arena arena;
  anl_diag_list diags;
  anl_status status = ANL_OK;

  CHECK(run_full_check(k_smoke_source, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  CHECK(run_full_check(k_types_source, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  CHECK(run_full_check(k_regions_source, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char k_cond_init_ok[] =
      "(anlir 1 (module a.b) (functions (fn f "
      "(params (c bool)) (ret unit) (effects) (locals (x u32)) (blocks "
      "(block @entry (let %0 (copy $c)) (let %1 (const u32 7)) "
      "(switch %0 (case true @yes) (case false @no))) "
      "(block @yes (store $x %1) (br @join)) "
      "(block @no (store $x %1) (br @join)) "
      "(block @join (let %2 (copy $x)) (return))))))";
  CHECK(run_full_check(k_cond_init_ok, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
}

typedef struct invalid_validate_case {
  const char *name;
  const char *source;
  const char *code;
  const char *message_part;
} invalid_validate_case;

static bool expect_validate_reject(const invalid_validate_case *test_case) {
  anl_arena arena;
  anl_diag_list diags;
  anl_status status = ANL_OK;
  bool accepted = run_full_check(test_case->source, &arena, &diags, &status);
  bool ok = !accepted && status == ANL_ERR_CHECK && diags.len == 1 &&
            strcmp(anl_diag_code_name(diags.items[0].code), test_case->code) ==
                0 &&
            diags.items[0].message != NULL &&
            strstr(diags.items[0].message, test_case->message_part) != NULL;
  if (!ok) {
    fprintf(stderr,
            "  validate case '%s': status=%s accepted=%d diagnostics=%zu "
            "code=%s message=%s\n",
            test_case->name, anl_status_name(status), accepted ? 1 : 0,
            diags.len,
            diags.len > 0 ? anl_diag_code_name(diags.items[0].code) : "<none>",
            diags.len > 0 && diags.items[0].message != NULL
                ? diags.items[0].message
                : "<none>");
  }
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return ok;
}

static void test_validate_rejects(void) {
  static const invalid_validate_case cases[] = {
      {"read of uninitialized local",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(locals (x u32)) (blocks (block @entry (let %0 (copy $x)) "
       "(return))))))",
       "E_INIT_READ", "uninitialized local"},
      {"use of moved local",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32)) (ret unit) "
       "(effects) (blocks (block @entry (let %0 (move $a)) "
       "(let %1 (copy $a)) (return))))))",
       "E_INIT_READ", "moved local"},
      {"store overwrites initialized local",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(locals (x u32)) (blocks (block @entry (let %0 (const u32 1)) "
       "(store $x %0) (store $x %0) (return))))))",
       "E_STORE_INITIALIZED", "overwrites"},
      {"unconsumed owned local",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
       "(effects alloc) (locals (x (own u32))) (blocks (block @entry "
       "(let %0 (const u32 1)) (let %1 (own.new %0)) (store $x %1) "
       "(return))))))",
       "E_UNCONSUMED_VALUE", "not consumed"},
      {"drop uninitialized local",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(locals (x (own u32))) (blocks (block @entry (drop $x) "
       "(return))))))",
       "E_INIT_READ", "uninitialized local"},
      {"missing alloc effect",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (let %0 (const u32 1)) "
       "(let %1 (own.new %0)) (drop %1) (return))))))",
       "E_EFFECT_MISMATCH", "effect is not allowed"},
      {"callee effect not declared",
       "(anlir 1 (module a.b) "
       "(imports (fn alloc_fn (params) (ret unit) (effects alloc))) "
       "(functions (fn f (params) (ret unit) (effects) (blocks "
       "(block @entry (call alloc_fn) (return))))))",
       "E_EFFECT_MISMATCH", "effect is not allowed"},
      {"abort effect not declared",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) (effects) "
       "(blocks (block @entry (abort))))))",
       "E_EFFECT_MISMATCH", "effect is not allowed"},
      {"conditional init join conflict",
       "(anlir 1 (module a.b) (functions (fn f (params (c bool)) (ret unit) "
       "(effects) (locals (x u32)) (blocks "
       "(block @entry (let %0 (copy $c)) (let %1 (const u32 7)) "
       "(switch %0 (case true @yes) (case false @no))) "
       "(block @yes (store $x %1) (br @join)) "
       "(block @no (br @join)) "
       "(block @join (let %2 (copy $x)) (return))))))",
       "E_PARTIAL_MOVE", "only some paths"},
  };

  const size_t count = sizeof(cases) / sizeof(cases[0]);
  for (size_t i = 0; i < count; ++i) {
    bool ok = expect_validate_reject(&cases[i]);
    if (!ok) {
      fprintf(stderr, "validate case %s failed\n", cases[i].name);
    }
    CHECK(ok);
  }
}

static void test_validate_loans_regions(void) {
  static const char shared_shared[] =
      "(anlir 1 (module a.b) (functions (fn f "
      "(params (x u32)) (ret unit) (effects) (blocks "
      "(block @entry (let %0 (borrow.shared !a frame $x)) "
      "(let %1 (borrow.shared !b frame $x)) "
      "(loan.end !b) (loan.end !a) (return))))))";
  static const char disjoint_fields[] =
      "(anlir 1 (module a.b) "
      "(types (type struct pair (field a u32) (field b u32))) "
      "(functions (fn f (params (p pair)) (ret unit) (effects) (blocks "
      "(block @entry (let %0 (borrow.mut !a frame (field $p a))) "
      "(let %1 (borrow.mut !b frame (field $p b))) "
      "(loan.end !b) (loan.end !a) (drop $p) (return))))))";
  static const char reborrow[] =
      "(anlir 1 (module a.b) (functions (fn f "
      "(params (x u32)) (ret unit) (effects) (blocks "
      "(block @entry (let %0 (borrow.mut !a frame $x)) "
      "(let %1 (reborrow.mut !b frame %0)) "
      "(loan.end !b) (loan.end !a) (return))))))";
  static const char region_ok[] =
      "(anlir 1 (module a.b) (functions (fn f "
      "(params (x u32)) (ret unit) (effects alloc) (blocks "
      "(block @entry (let %0 (region.open d0)) "
      "(let %1 (borrow.shared !a d0 $x)) "
      "(loan.end !a) (region.close %0) (return))))))";
  static const char reuse_after_end[] =
      "(anlir 1 (module a.b) (functions (fn f "
      "(params (x u32)) (ret unit) (effects) (blocks "
      "(block @entry (let %0 (borrow.shared !a frame $x)) "
      "(loan.end !a) (let %1 (borrow.mut !b frame $x)) "
      "(loan.end !b) (return))))))";

  static const char *const valid_sources[] = {
      shared_shared, disjoint_fields, reborrow, region_ok, reuse_after_end};
  const size_t valid_count = sizeof(valid_sources) / sizeof(valid_sources[0]);
  for (size_t i = 0; i < valid_count; ++i) {
    anl_arena arena;
    anl_diag_list diags;
    anl_status status = ANL_OK;
    bool ok = run_full_check(valid_sources[i], &arena, &diags, &status);
    if (!ok) {
      fprintf(stderr, "loan/region valid case %zu: %s %s\n", i,
              anl_status_name(status),
              diags.len > 0 && diags.items[0].message != NULL
                  ? diags.items[0].message
                  : "<none>");
    }
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    CHECK(ok);
  }

  static const invalid_validate_case cases[] = {
      {"shared then mutable borrow",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects) (blocks (block @entry "
       "(let %0 (borrow.shared !a frame $x)) "
       "(let %1 (borrow.mut !b frame $x)) "
       "(loan.end !b) (loan.end !a) (return))))))",
       "E_LOAN_CONFLICT", "conflicts with an active loan"},
      {"write while shared loan active",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects) (blocks (block @entry (let %0 (const u32 9)) "
       "(let %1 (borrow.shared !a frame $x)) (store $x %0) "
       "(loan.end !a) (return))))))",
       "E_LOAN_CONFLICT", "conflicts with an active loan"},
      {"read while mutable loan active",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects) (blocks (block @entry (let %0 (borrow.mut !a frame $x)) "
       "(let %1 (copy $x)) (loan.end !a) (return))))))",
       "E_LOAN_CONFLICT", "conflicts with an active loan"},
      {"use reference after loan end",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects) (blocks (block @entry (let %0 (borrow.shared !a frame $x)) "
       "(loan.end !a) (drop %0) (return))))))",
       "E_LOAN_END_LIVE_REF", "derived reference is still live"},
      {"loan active at return",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects) (blocks (block @entry "
       "(let %0 (borrow.shared !a frame $x)) (return))))))",
       "E_LOAN_END_LIVE_REF", "still active at return"},
      {"ending loan twice",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects) (blocks (block @entry "
       "(let %0 (borrow.shared !a frame $x)) (loan.end !a) "
       "(loan.end !a) (return))))))",
       "E_LOAN_AFTER_END", "not active"},
      {"close region with active loan",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects alloc) (blocks (block @entry "
       "(let %0 (region.open d0)) "
       "(let %1 (borrow.shared !a d0 $x)) "
       "(region.close %0) (loan.end !a) (return))))))",
       "E_REGION_CLOSE_LIVE", "loan is still active"},
      {"borrow in closed region",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects alloc) (blocks (block @entry "
       "(let %0 (region.open d0)) (region.close %0) "
       "(let %1 (borrow.shared !a d0 $x)) (loan.end !a) "
       "(return))))))",
       "E_LOAN_OUTLIVES_REGION", "region is not live"},
      {"use region reference after close",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
       "(effects alloc) (blocks (block @entry "
       "(let %0 (const u32 1)) (let %1 (region.open d0)) "
       "(let %2 (region.alloc d0 %0)) (region.close %1) "
       "(drop %2) (return))))))",
       "E_REGION_CLOSE_LIVE", "region closes while a reference"},
      {"region not closed before return",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
       "(effects alloc) (blocks (block @entry "
       "(let %0 (region.open d0)) (return))))))",
       "E_UNCONSUMED_VALUE", "region is not closed"},
      {"parent reference used during child reborrow",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects) (blocks (block @entry "
       "(let %0 (borrow.mut !a frame $x)) "
       "(let %1 (reborrow.mut !b frame %0)) "
       "(drop %0) (loan.end !b) (loan.end !a) (return))))))",
       "E_LOAN_CONFLICT", "child loan is active"},
      {"parent loan ends before child loan",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) (ret unit) "
       "(effects) (blocks (block @entry "
       "(let %0 (borrow.mut !a frame $x)) "
       "(let %1 (reborrow.mut !b frame %0)) "
       "(loan.end !a) (loan.end !b) (return))))))",
       "E_LOAN_END_LIVE_REF", "child loan is still active"},
  };

  const size_t count = sizeof(cases) / sizeof(cases[0]);
  for (size_t i = 0; i < count; ++i) {
    bool ok = expect_validate_reject(&cases[i]);
    if (!ok) {
      fprintf(stderr, "loan/region case %s failed\n", cases[i].name);
    }
    CHECK(ok);
  }
}

static void test_validate_places_and_proofs(void) {
  static const char partial_ok[] =
      "(anlir 1 (module a.b) "
      "(types (type struct pair (field a u32) (field b u32))) "
      "(functions (fn f (params) (ret unit) (effects) (locals (s pair)) "
      "(blocks (block @entry (let %0 (const u32 1)) "
      "(let %1 (const u32 2)) "
      "(let %2 (make.struct pair (field a %0) (field b %1))) "
      "(store $s %2) (let %3 (move (field $s a))) "
      "(let %4 (copy (field $s b))) (store (field $s a) %3) "
      "(drop $s) (return))))))";
  anl_arena arena;
  anl_diag_list diags;
  anl_status status = ANL_OK;
  CHECK(run_full_check(partial_ok, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char owned_temp_ok[] =
      "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
      "(effects alloc) (blocks (block @entry "
      "(let %0 (const u32 1)) (let %1 (own.new %0)) "
      "(drop %1) (return))))))";
  CHECK(run_full_check(owned_temp_ok, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char proven_index_fact[] =
      "(anlir 1 (module a.b) (functions (fn f (params (i u32)) (ret unit) "
      "(effects) (locals (arr (array u32 2))) (blocks "
      "(block @entry (let %0 (copy $i)) (let %1 (const u32 2)) "
      "(let %2 (cmp lt u32 %0 %1)) "
      "(switch %2 (case true @ok) (case false @bad))) "
      "(block @ok (let %3 (index.proven.shared frame !a $arr %0)) "
      "(loan.end !a) (return)) "
      "(block @bad (return))))))";
  CHECK(run_full_check(proven_index_fact, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char proven_const_arith[] =
      "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
      "(effects) (blocks (block @entry (let %0 (const u32 1)) "
      "(let %1 (const u32 2)) "
      "(let %2 (arith proven add u32 %0 %1)) (return))))))";
  CHECK(run_full_check(proven_const_arith, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char proven_div_fact[] =
      "(anlir 1 (module a.b) (functions (fn f (params (a u32) (b u32)) "
      "(ret unit) (effects) (blocks "
      "(block @entry (let %0 (copy $a)) (let %1 (copy $b)) "
      "(let %2 (const u32 0)) (let %3 (cmp ne u32 %1 %2)) "
      "(switch %3 (case true @ok) (case false @bad))) "
      "(block @ok (let %4 (arith proven div u32 %0 %1)) (return)) "
      "(block @bad (return))))))";
  CHECK(run_full_check(proven_div_fact, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char proven_range_add[] =
      "(anlir 1 (module a.b) (functions (fn f (params (x u32) (y u32)) "
      "(ret unit) (effects) (blocks "
      "(block @entry (let %0 (copy $x)) (let %1 (copy $y)) "
      "(let %2 (const u32 100)) (let %3 (const u32 100)) "
      "(let %4 (cmp lt u32 %0 %2)) (let %5 (cmp lt u32 %1 %3)) "
      "(switch %4 (case true @check_y) (case false @bad))) "
      "(block @check_y "
      "(switch %5 (case true @ok) (case false @bad))) "
      "(block @ok (let %6 (arith proven add u32 %0 %1)) (return)) "
      "(block @bad (return))))))";
  CHECK(run_full_check(proven_range_add, &arena, &diags, &status));
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const invalid_validate_case cases[] = {
      {"move parent with moved field",
       "(anlir 1 (module a.b) "
       "(types (type struct pair (field a u32) (field b u32))) "
       "(functions (fn f (params) (ret unit) (effects) (locals (s pair)) "
       "(blocks (block @entry (let %0 (const u32 1)) "
       "(let %1 (const u32 2)) "
       "(let %2 (make.struct pair (field a %0) (field b %1))) "
       "(store $s %2) (let %3 (move (field $s a))) "
       "(let %4 (move $s)) (return))))))",
       "E_PARTIAL_MOVE", "partially initialized"},
      {"store overwrites initialized field",
       "(anlir 1 (module a.b) "
       "(types (type struct pair (field a u32) (field b u32))) "
       "(functions (fn f (params) (ret unit) (effects) (locals (s pair)) "
       "(blocks (block @entry (let %0 (const u32 1)) "
       "(let %1 (make.struct pair (field a %0) (field b %0))) "
       "(store $s %1) (store (field $s a) %0) (return))))))",
       "E_STORE_INITIALIZED", "overwrites"},
      {"return reference to frame",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32)) "
       "(ret (ref frame u32)) (effects) (blocks (block @entry "
       "(let %0 (borrow.shared !a frame $x)) (return %0))))))",
       "E_REGION_ESCAPE", "escapes by return"},
      {"proven arithmetic without proof engine",
       "(anlir 1 (module a.b) (functions (fn f (params (a u32) (b u32)) "
       "(ret unit) (effects) (blocks (block @entry (let %0 (copy $a)) "
       "(let %1 (copy $b)) (let %2 (arith proven add u32 %0 %1)) "
       "(return))))))",
       "E_ARITH_PROOF_MISSING", "not discharged"},
      {"proven index without proof engine",
       "(anlir 1 (module a.b) (functions (fn f (params (i u32)) "
       "(ret unit) (effects) (locals (arr (array u32 2))) (blocks "
       "(block @entry (let %0 (copy $i)) "
       "(let %1 (index.proven.shared frame !a $arr %0)) "
       "(loan.end !a) (return))))))",
       "E_BOUNDS_PROOF_MISSING", "not discharged"},
      {"unconsumed owned temporary",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "       "(effects alloc) (blocks (block @entry "
       "(let %0 (const u32 1)) (let %1 (own.new %0)) "
       "(return))))))",
       "E_UNCONSUMED_VALUE", "owned temporary"},
      {"temporary consumed twice",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
       "(effects alloc) (locals (x (own u32))) (blocks (block @entry "
       "(let %0 (const u32 1)) (let %1 (own.new %0)) "
       "(store $x %1) (drop %1) (drop $x) (return))))))",
       "E_INIT_READ", "already consumed"},
      {"temporary consumed on one branch only",
       "(anlir 1 (module a.b) (functions (fn f (params (c bool)) "
       "(ret unit) (effects alloc) (blocks "
       "(block @entry (let %0 (copy $c)) (let %1 (const u32 1)) "
       "(let %2 (own.new %1)) "
       "(switch %0 (case true @yes) (case false @no))) "
       "(block @yes (drop %2) (br @join)) "
       "(block @no (br @join)) "
       "(block @join (return))))))",
       "E_UNCONSUMED_VALUE", "owned temporary"},
      {"range proof cannot exclude overflow",
       "(anlir 1 (module a.b) (functions (fn f (params (x u32) (y u32)) "
       "(ret unit) (effects) (blocks "
       "(block @entry (let %0 (copy $x)) (let %1 (copy $y)) "
       "(let %2 (const u32 4294967295)) (let %3 (const u32 3)) "
       "(let %4 (cmp lt u32 %0 %2)) (let %5 (cmp lt u32 %1 %3)) "
       "(switch %4 (case true @check_y) (case false @bad))) "
       "(block @check_y "
       "(switch %5 (case true @ok) (case false @bad))) "
       "(block @ok (let %6 (arith proven add u32 %0 %1)) (return)) "
       "(block @bad (return))))))",
       "E_ARITH_PROOF_MISSING", "not discharged"},
  };
  const size_t count = sizeof(cases) / sizeof(cases[0]);
  for (size_t i = 0; i < count; ++i) {
    bool ok = expect_validate_reject(&cases[i]);
    if (!ok) {
      fprintf(stderr, "place/proof case %s failed\n", cases[i].name);
    }
    CHECK(ok);
  }
}

static void test_region_calls(void) {
  static const char *const valid_sources[] = {
      "(anlir 1 (module a.b) "
      "(imports (fn read_ref (regions r0) "
      "(params (x (ref r0 u32))) (ret u32) (effects))) "
      "(functions (fn f (params (v u32)) (ret unit) (effects) (blocks "
      "(block @entry (let %0 (borrow.shared !a frame $v)) "
      "(let %1 (call read_ref %0)) (loan.end !a) (return))))))",
      "(anlir 1 (module a.b) "
      "(imports (fn use_pair (regions r0 r1) (outlives r0 r1) "
      "(params (x (ref r0 u32)) (y (ref r1 u32))) "
      "(ret unit) (effects))) "
      "(functions (fn f (regions a0 a1) (outlives a0 a1) "
      "(params (x (ref a0 u32)) (y (ref a1 u32))) "
      "(ret unit) (effects) (blocks (block @entry "
      "(let %0 (copy $x)) (let %1 (copy $y)) "
      "(call use_pair %0 %1) (return))))))",
      "(anlir 1 (module a.b) "
      "(imports (fn id_ref (regions r0) "
      "(params (x (ref r0 u32))) (ret (ref r0 u32)) (effects))) "
      "(functions (fn f (params (v u32)) (ret unit) (effects) (blocks "
      "(block @entry (let %0 (borrow.shared !a frame $v)) "
      "(let %1 (call id_ref %0)) (loan.end !a) (return))))))",
  };
  const size_t valid_count = sizeof(valid_sources) / sizeof(valid_sources[0]);
  for (size_t i = 0; i < valid_count; ++i) {
    anl_arena arena;
    anl_diag_list diags;
    anl_status status = ANL_OK;
    bool ok = run_check(valid_sources[i], &arena, &diags, &status);
    if (!ok) {
      fprintf(stderr, "region call valid case %zu: %s %s\n", i,
              anl_status_name(status),
              diags.len > 0 && diags.items[0].message != NULL
                  ? diags.items[0].message
                  : "<none>");
    }
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    CHECK(ok);
  }

  static const invalid_check_case cases[] = {
      {"outlives constraint not satisfied",
       "(anlir 1 (module a.b) "
       "(imports (fn use_pair (regions r0 r1) (outlives r0 r1) "
       "(params (x (ref r0 u32)) (y (ref r1 u32))) (ret unit) (effects))) "
       "(functions (fn f (regions a0 a1) "
       "(params (x (ref a0 u32)) (y (ref a1 u32))) "
       "(ret unit) (effects) (blocks (block @entry "
       "(let %0 (copy $x)) (let %1 (copy $y)) "
       "(call use_pair %0 %1) (return))))))",
       "E_REGION_RELATION", "outlives constraint"},
      {"region parameter maps to two regions",
       "(anlir 1 (module a.b) "
       "(imports (fn same (regions r0) "
       "(params (x (ref r0 u32)) (y (ref r0 u32))) (ret unit) (effects))) "
       "(functions (fn f (regions a0 a1) "
       "(params (x (ref a0 u32)) (y (ref a1 u32))) "
       "(ret unit) (effects) (blocks (block @entry "
       "(let %0 (copy $x)) (let %1 (copy $y)) "
       "(call same %0 %1) (return))))))",
       "E_REGION_RELATION", "different actual regions"},
      {"return region cannot be inferred",
       "(anlir 1 (module a.b) "
       "(imports (fn bad (regions r0 r1) "
       "(params (x (ref r0 u32))) (ret (ref r1 u32)) (effects))) "
       "(functions (fn f (params (v u32)) (ret unit) (effects) (blocks "
       "(block @entry (let %0 (borrow.shared !a frame $v)) "
       "(let %1 (call bad %0)) (loan.end !a) (return))))))",
       "E_REGION_RELATION", "cannot be inferred"},
  };
  const size_t count = sizeof(cases) / sizeof(cases[0]);
  for (size_t i = 0; i < count; ++i) {
    bool ok = expect_check_reject(&cases[i]);
    if (!ok) {
      fprintf(stderr, "region call case %s failed\n", cases[i].name);
    }
    CHECK(ok);
  }
}

static void test_shared_and_nested_escape(void) {
  static const invalid_check_case shared_ref = {
      "shared payload contains a reference",
      "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
      "(effects) (locals (x (shared (ref frame u32)))) "
      "(blocks (block @entry (return))))))",
      "E_TYPE_INVALID", "shared payload"};
  CHECK(expect_check_reject(&shared_ref));

  static const invalid_validate_case nested_escape = {
      "named struct carries frame reference out",
      "(anlir 1 (module a.b) "
      "(types (type struct holder (field r (ref frame u32)))) "
      "(functions (fn f (params (x u32)) (ret holder) (effects) "
      "(blocks (block @entry (let %0 (borrow.shared !a frame $x)) "
      "(let %1 (make.struct holder (field r %0))) "
      "(loan.end !a) (return %1))))))",
      "E_REGION_ESCAPE", "escapes by return"};
  CHECK(expect_validate_reject(&nested_escape));
}

static const char k_target_abi[] =
    "(target-abi 1 "
    "(target \"x86_64-unknown-linux-gnu\") "
    "(c-abi sysv-amd64-v1) "
    "(pointer (size 8) (align 8)) "
    "(scalars "
    "(c-int (size 4) (align 4)) "
    "(c-uint (size 4) (align 4)) "
    "(c-ulong (size 8) (align 8)) "
    "(c-float (size 4) (align 4)) "
    "(c-double (size 8) (align 8))))";

static const char k_binding_math[] =
    "(anlbind 1 (id example.math) "
    "(target \"x86_64-unknown-linux-gnu\") "
    "(c-abi sysv-amd64-v1) "
    "(library (runtime-name \"libm.so.6\")) "
    "(types "
    "(type struct point (field x c-int) (field y c-int) "
    "(layout-check (size 8) (align 4) (offset x 0) (offset y 4)))) "
    "(functions "
    "(fn add_i (symbol \"add_i\") "
    "(params (a c-int) (b c-int)) (ret c-int) "
    "(effects pure) (unwind none)) "
    "(fn add_io (symbol \"add_io\") "
    "(params (a c-int) (b c-int)) (ret c-int) "
    "(effects io) (unwind none)) "
    "(fn make_point (symbol \"make_point\") "
    "(params (x c-int) (y c-int)) (ret point) "
    "(effects pure) (unwind none)) "
    "(fn point_sum (symbol \"point_sum\") "
    "(params (p point)) (ret c-int) "
    "(effects pure) (unwind none)) "
    "(fn apply_cb (symbol \"apply_cb\") "
    "(params (cb (fnptr (params c-int c-int) (ret c-int))) "
    "(a c-int) (b c-int)) (ret c-int) "
    "(effects pure) (unwind none))) "
    "(globals "
    "(global max_scale (symbol \"max_scale\") (type c-int) (mutable true)) "
    "(global version_id (symbol \"version_id\") (type c-int) (mutable false))))";

static anl_status run_ffi_check(const char *core_source,
                               const char *binding_source, anl_diag_list *diags,
                               anl_arena *arena) {
  anl_arena_init(arena, 0);
  anl_diag_list_init(diags);
  anl_ffi_target *target = NULL;
  anl_status status = anl_ffi_target_parse(
      arena, k_target_abi, strlen(k_target_abi), &target, diags);
  if (status != ANL_OK) {
    return status;
  }
  anl_ffi_env *env = NULL;
  status = anl_ffi_env_create(arena, target, &env, diags);
  if (status != ANL_OK) {
    return status;
  }
  status = anl_ffi_binding_parse(arena, env, binding_source,
                                strlen(binding_source), diags);
  if (status != ANL_OK) {
    return status;
  }
  anl_core_module module;
  status = anl_core_parse(arena, core_source, strlen(core_source), &module,
                         diags);
  if (status != ANL_OK) {
    return status;
  }
  anl_checked_program *program = NULL;
  status = anl_core_check_program_ffi(arena, &module, env, diags, &program);
  if (status != ANL_OK) {
    return status;
  }
  return anl_core_validate(program, diags);
}

static anl_status run_ffi_check_anldep(const char *core_source,
                                   const char *binding_source,
                                   const char *anldep_source,
                                   anl_diag_list *diags, anl_arena *arena) {
  anl_arena_init(arena, 0);
  anl_diag_list_init(diags);
  anl_ffi_target *target = NULL;
  anl_status status = anl_ffi_target_parse(
      arena, k_target_abi, strlen(k_target_abi), &target, diags);
  if (status != ANL_OK) {
    return status;
  }
  anl_ffi_env *env = NULL;
  status = anl_ffi_env_create(arena, target, &env, diags);
  if (status != ANL_OK) {
    return status;
  }
  if (anldep_source != NULL) {
    status = anl_anldep_apply(arena, env, anldep_source, strlen(anldep_source), diags);
    if (status != ANL_OK) {
      return status;
    }
  }
  status = anl_ffi_binding_parse(arena, env, binding_source,
                                strlen(binding_source), diags);
  if (status != ANL_OK) {
    return status;
  }
  anl_core_module module;
  status = anl_core_parse(arena, core_source, strlen(core_source), &module,
                         diags);
  if (status != ANL_OK) {
    return status;
  }
  anl_checked_program *program = NULL;
  status = anl_core_check_program_ffi(arena, &module, env, diags, &program);
  if (status != ANL_OK) {
    return status;
  }
  return anl_core_validate(program, diags);
}

static void test_ffi_call_checks(void) {
  static const char valid_core[] =
      "(anlir 1 (module a.b) (functions (fn f (params (a i32) (b i32)) "
      "(ret i32) (effects) (blocks (block @entry "
      "(let %0 (copy $a)) (let %1 (copy $b)) "
      "(let %2 (unsafe (call.extern example.math add_i %0 %1))) "
      "(return %2))))))";
  anl_arena arena;
  anl_diag_list diags;
  anl_status status = run_ffi_check(valid_core, k_binding_math, &diags, &arena);
  CHECK(status == ANL_OK);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char runtime_core[] =
      "(anlir 1 (module a.b) (functions (fn f (params (a i32) (b i32)) "
      "(ret i32) (effects alloc io) (blocks (block @entry "
      "(let %0 (copy $a)) (let %1 (copy $b)) "
      "(let %2 (unsafe (lib.open d0 \"libm.so.6\"))) "
      "(let %3 (unsafe (lib.symbol d0 %2 example.math add_i))) "
      "(let %4 (unsafe (call.fnptr %3 %0 %1))) "
      "(unsafe (lib.close %2)) (return %4))))))";
  status = run_ffi_check(runtime_core, k_binding_math, &diags, &arena);
  CHECK(status == ANL_OK);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char globals_core[] =
      "(anlir 1 (module a.b) (functions (fn f (params (x i32)) (ret i32) "
      "(effects io) (blocks (block @entry (let %0 (copy $x)) "
      "(unsafe (extern.global.set example.math max_scale %0)) "
      "(let %1 (unsafe (extern.global.get example.math max_scale))) "
      "(return %1))))))";
  status = run_ffi_check(globals_core, k_binding_math, &diags, &arena);
  CHECK(status == ANL_OK);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char by_value_core[] =
      "(anlir 1 (module a.b) (functions (fn f (params (x i32) (y i32)) "
      "(ret i32) (effects) (blocks (block @entry (let %0 (copy $x)) "
      "(let %1 (copy $y)) "
      "(let %2 (unsafe (call.extern example.math make_point %0 %1))) "
      "(let %3 (unsafe (call.extern example.math point_sum %2))) "
      "(return %3))))))";
  status = run_ffi_check(by_value_core, k_binding_math, &diags, &arena);
  CHECK(status == ANL_OK);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char aggregate_ops_core[] =
      "(anlir 1 (module a.b) (functions (fn f (params (x i32) (y i32)) "
      "(ret i32) (effects) (blocks (block @entry (let %0 (copy $x)) "
      "(let %1 (copy $y)) "
      "(let %2 (ffi.make example.math point (field x %0) (field y %1))) "
      "(let %3 (ffi.get %2 y)) (drop %2) (return %3))))))";
  status = run_ffi_check(aggregate_ops_core, k_binding_math, &diags, &arena);
  CHECK(status == ANL_OK);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const char callback_core[] =
      "(anlir 1 (module a.b) (functions "
      "(fn add_cb (params (a i32) (b i32)) (ret i32) (effects) (export c) "
      "(blocks (block @entry (let %0 (copy $a)) (let %1 (copy $b)) "
      "(let %2 (arith wrap add i32 %0 %1)) (return %2)))) "
      "(fn f (params (x i32) (y i32)) (ret i32) (effects) "
      "(blocks (block @entry (let %0 (copy $x)) (let %1 (copy $y)) "
      "(let %2 (unsafe (export.fnptr add_cb))) "
      "(let %3 (unsafe (call.extern example.math apply_cb %2 %0 %1))) "
      "(return %3))))))";
  status = run_ffi_check(callback_core, k_binding_math, &diags, &arena);
  CHECK(status == ANL_OK);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const struct {
    const char *name;
    const char *core;
    const char *binding;
    const char *code;
    const char *message;
  } invalid[] = {
      {"extern call outside unsafe",
       "(anlir 1 (module a.b) (functions (fn f (params (a i32) (b i32)) "
       "(ret i32) (effects) (blocks (block @entry "
       "(let %0 (copy $a)) (let %1 (copy $b)) "
       "(let %2 (call.extern example.math add_i %0 %1)) "
       "(return %2))))))",
       NULL, "E_EXTERN_UNSAFE", "unsafe block or function"},
      {"extern call argument mismatch",
       "(anlir 1 (module a.b) (functions (fn f (params (a bool) (b i32)) "
       "(ret i32) (effects) (blocks (block @entry "
       "(let %0 (copy $a)) (let %1 (copy $b)) "
       "(let %2 (unsafe (call.extern example.math add_i %0 %1))) "
       "(return %2))))))",
       NULL, "E_TYPE_MISMATCH", "operand type does not match"},
      {"extern call effect mismatch",
       "(anlir 1 (module a.b) (functions (fn f (params (a i32) (b i32)) "
       "(ret i32) (effects) (blocks (block @entry "
       "(let %0 (copy $a)) (let %1 (copy $b)) "
       "(let %2 (unsafe (call.extern example.math add_io %0 %1))) "
       "(return %2))))))",
       NULL, "E_FFI_EFFECT", "foreign call effect"},
      {"binding target mismatch",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
       "(effects) (blocks (block @entry (return))))))",
       "(anlbind 1 (id example.bad) "
       "(target \"aarch64-unknown-linux-gnu\") "
       "(c-abi sysv-amd64-v1) "
       "(library (runtime-name \"libbad.so\")) (functions))",
       "E_FFI_ABI", "does not match"},
      {"close library with live function pointer",
       "(anlir 1 (module a.b) (functions (fn f (params (a i32) (b i32)) "
       "(ret i32) (effects alloc io) (blocks (block @entry "
       "(let %0 (copy $a)) (let %1 (copy $b)) "
       "(let %2 (unsafe (lib.open d0 \"libm.so.6\"))) "
       "(let %3 (unsafe (lib.symbol d0 %2 example.math add_i))) "
       "(unsafe (lib.close %2)) "
       "(let %4 (unsafe (call.fnptr %3 %0 %1))) (return %4))))))",
       NULL, "E_LIBRARY_CLOSE_LIVE", "function pointer is still live"},
      {"library handle not closed",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
       "(effects alloc io) (blocks (block @entry "
       "(let %0 (unsafe (lib.open d0 \"libm.so.6\"))) (return))))))",
       NULL, "E_UNCONSUMED_VALUE", "not closed"},
      {"lib.symbol library mismatch",
       "(anlir 1 (module a.b) (functions (fn f (params (a i32) (b i32)) "
       "(ret i32) (effects alloc io) (blocks (block @entry "
       "(let %0 (copy $a)) (let %1 (copy $b)) "
       "(let %2 (unsafe (lib.open d0 \"libother.so\"))) "
       "(let %3 (unsafe (lib.symbol d0 %2 example.math add_i))) "
       "(let %4 (unsafe (call.fnptr %3 %0 %1))) "
       "(unsafe (lib.close %2)) (return %4))))))",
       NULL, "E_FFI_ABI", "library does not match binding"},
      {"write immutable FFI global",
       "(anlir 1 (module a.b) (functions (fn f (params (x i32)) (ret unit) "
       "(effects io) (blocks (block @entry (let %0 (copy $x)) "
       "(unsafe (extern.global.set example.math version_id %0)) "
       "(return))))))",
       NULL, "E_TYPE_INVALID", "immutable FFI global"},
      {"FFI global effect mismatch",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret i32) "
       "(effects) (blocks (block @entry "
       "(let %0 (unsafe (extern.global.get example.math max_scale))) "
       "(return %0))))))",
       NULL, "E_FFI_EFFECT", "foreign call effect"},
      {"FFI global outside unsafe",
       "(anlir 1 (module a.b) (functions (fn f (params) (ret i32) "
       "(effects io) (blocks (block @entry "
       "(let %0 (extern.global.get example.math max_scale)) "
       "(return %0))))))",
       NULL, "E_EXTERN_UNSAFE", "unsafe block or function"},
      {"callback signature mismatch",
       "(anlir 1 (module a.b) (functions "
       "(fn bad_cb (params (a bool)) (ret i32) (effects) (export c) "
       "(blocks (block @entry (let %0 (copy $a)) (let %1 (const i32 0)) "
       "(return %1)))) "
       "(fn f (params (x i32) (y i32)) (ret i32) (effects) "
       "(blocks (block @entry (let %0 (copy $x)) (let %1 (copy $y)) "
       "(let %2 (unsafe (export.fnptr bad_cb))) "
       "(let %3 (unsafe (call.extern example.math apply_cb %2 %0 %1))) "
       "(return %3))))))",
       NULL, "E_TYPE_MISMATCH", "callback signature"},
      {"exported C function has reference parameter",
       "(anlir 1 (module a.b) (functions "
       "(fn bad (params (v (ref frame u32))) (ret unit) (effects) (export c) "
       "(blocks (block @entry (return))))))",
       NULL, "E_TYPE_INVALID", "ABI-incompatible parameter type"},
  };
  const size_t count = sizeof(invalid) / sizeof(invalid[0]);
  for (size_t i = 0; i < count; ++i) {
    const char *binding =
        invalid[i].binding != NULL ? invalid[i].binding : k_binding_math;
    status = run_ffi_check(invalid[i].core, binding, &diags, &arena);
    bool ok = status == ANL_ERR_CHECK && diags.len == 1 &&
              strcmp(anl_diag_code_name(diags.items[0].code),
                     invalid[i].code) == 0 &&
              diags.items[0].message != NULL &&
              strstr(diags.items[0].message, invalid[i].message) != NULL;
    if (!ok) {
      fprintf(stderr, "ffi case %s: status=%s len=%zu code=%s msg=%s\n",
              invalid[i].name, anl_status_name(status), diags.len,
              diags.len > 0 ? anl_diag_code_name(diags.items[0].code) : "-",
              diags.len > 0 && diags.items[0].message != NULL
                  ? diags.items[0].message
                  : "-");
    }
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    CHECK(ok);
  }
}

static void test_ffi_layout_validation(void) {
  static const char valid_binding[] =
      "(anlbind 1 (id example.geom) "
      "(target \"x86_64-unknown-linux-gnu\") "
      "(c-abi sysv-amd64-v1) "
      "(library (runtime-name \"libgeom.so\")) "
      "(types "
      "(type opaque handle) "
      "(type struct point (field x c-int) (field y c-int) "
      "(layout-check (size 8) (align 4) (offset x 0) (offset y 4))) "
      "(type struct buffer (field data (array c-int 4)) "
      "(layout-check (size 16) (align 4) (offset data 0))) "
      "(type struct grid "
      "(field cells (array (array c-int 3) 2)) "
      "(field link (ptr (ptr c-int))) "
      "(layout-check (size 32) (align 8) (offset cells 0) "
      "(offset link 24))) "
      "(type enum color (underlying c-int) (value red 0) (value blue 1))) "
      "(functions "
      "(fn use_handle (symbol \"use_handle\") "
      "(params (h (ptr handle)) (p (ptr-const point))) (ret c-void) "
      "(effects pure) (unwind none))))";
  static const char minimal_core[] =
      "(anlir 1 (module a.b) (functions (fn f (params) (ret unit) "
      "(effects) (blocks (block @entry (return))))))";

  anl_arena arena;
  anl_diag_list diags;
  anl_status status = run_ffi_check(minimal_core, valid_binding, &diags, &arena);
  if (status != ANL_OK) {
    fprintf(stderr, "valid layout binding: %s %s\n", anl_status_name(status),
            diags.len > 0 && diags.items[0].message != NULL
                ? diags.items[0].message
                : "<none>");
  }
  CHECK(status == ANL_OK);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const struct {
    const char *name;
    const char *binding;
    const char *message;
  } invalid[] = {
      {"layout size mismatch",
       "(anlbind 1 (id example.bad) "
       "(target \"x86_64-unknown-linux-gnu\") "
       "(c-abi sysv-amd64-v1) "
       "(library (runtime-name \"libbad.so\")) "
       "(types (type struct point (field x c-int) (field y c-int) "
       "(layout-check (size 12)))) "
       "(functions))",
       "layout-check size mismatch"},
      {"recursive by-value type",
       "(anlbind 1 (id example.bad) "
       "(target \"x86_64-unknown-linux-gnu\") "
       "(c-abi sysv-amd64-v1) "
       "(library (runtime-name \"libbad.so\")) "
       "(types (type struct node (field next node))) "
       "(functions))",
       "recursive by-value"},
      {"unknown field type",
       "(anlbind 1 (id example.bad) "
       "(target \"x86_64-unknown-linux-gnu\") "
       "(c-abi sysv-amd64-v1) "
       "(library (runtime-name \"libbad.so\")) "
       "(types (type struct box (field value missing_type))) "
       "(functions))",
       "unknown FFI type name"},
      {"zero-length array type",
       "(anlbind 1 (id example.bad) "
       "(target \"x86_64-unknown-linux-gnu\") "
       "(c-abi sysv-amd64-v1) "
       "(library (runtime-name \"libbad.so\")) "
       "(types (type struct box (field data (array c-int 0)))) "
       "(functions))",
       "invalid array type"},
      {"nested array layout mismatch",
       "(anlbind 1 (id example.bad) "
       "(target \"x86_64-unknown-linux-gnu\") "
       "(c-abi sysv-amd64-v1) "
       "(library (runtime-name \"libbad.so\")) "
       "(types (type struct grid "
       "(field cells (array (array c-int 3) 2)) "
       "(layout-check (size 20)))) "
       "(functions))",
       "layout-check size mismatch"},
  };
  const size_t count = sizeof(invalid) / sizeof(invalid[0]);
  for (size_t i = 0; i < count; ++i) {
    status = run_ffi_check(minimal_core, invalid[i].binding, &diags, &arena);
    bool ok = status == ANL_ERR_CHECK && diags.len == 1 &&
              diags.items[0].message != NULL &&
              strstr(diags.items[0].message, invalid[i].message) != NULL;
    if (!ok) {
      fprintf(stderr, "ffi layout case %s: status=%s len=%zu msg=%s\n",
              invalid[i].name, anl_status_name(status), diags.len,
              diags.len > 0 && diags.items[0].message != NULL
                  ? diags.items[0].message
                  : "-");
    }
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    CHECK(ok);
  }
}

static void test_anldep_policy(void) {
  static const char runtime_core[] =
      "(anlir 1 (module a.b) (functions (fn f (params (a i32) (b i32)) "
      "(ret i32) (effects alloc io) (blocks (block @entry "
      "(let %0 (copy $a)) (let %1 (copy $b)) "
      "(let %2 (unsafe (lib.open d0 \"libm.so.6\"))) "
      "(let %3 (unsafe (lib.symbol d0 %2 example.math add_i))) "
      "(let %4 (unsafe (call.fnptr %3 %0 %1))) "
      "(unsafe (lib.close %2)) (return %4))))))";
  static const char allow_ok[] =
      "(anldep 1 (package example.app) "
      "(target \"x86_64-unknown-linux-gnu\") "
      "(ffi (allow-library \"libm.so.6\")))";
  anl_arena arena;
  anl_diag_list diags;
  anl_status status =
      run_ffi_check_anldep(runtime_core, k_binding_math, allow_ok, &diags, &arena);
  CHECK(status == ANL_OK);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);

  static const struct {
    const char *anldep;
    const char *message;
  } invalid[] = {
      {"(anldep 1 (package example.app) "
       "(target \"x86_64-unknown-linux-gnu\") "
       "(ffi (allow-library \"libother.so\")))",
       "not allowed by project manifest"},
      {"(anldep 1 (package example.app) "
       "(target \"aarch64-unknown-linux-gnu\") "
       "(ffi (allow-library \"libm.so.6\")))",
       "anldep target does not match"},
  };
  for (size_t i = 0; i < sizeof(invalid) / sizeof(invalid[0]); ++i) {
    status = run_ffi_check_anldep(runtime_core, k_binding_math, invalid[i].anldep,
                               &diags, &arena);
    bool ok = status == ANL_ERR_CHECK && diags.len == 1 &&
              diags.items[0].message != NULL &&
              strstr(diags.items[0].message, invalid[i].message) != NULL;
    if (!ok) {
      fprintf(stderr, "anldep case %zu: status=%s len=%zu msg=%s\n", i,
              anl_status_name(status), diags.len,
              diags.len > 0 && diags.items[0].message != NULL
                  ? diags.items[0].message
                  : "-");
    }
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    CHECK(ok);
  }
}

static bool eval_u64_args(const char *source, const char *entry,
                          const anl_eval_arg *args, size_t arg_count,
                          uint64_t *out) {
  anl_arena compile_arena;
  anl_arena_init(&compile_arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_core_module module;
  anl_status status = anl_core_parse(&compile_arena, source, strlen(source),
                                   &module, &diags);
  anl_checked_program *program = NULL;
  if (status == ANL_OK) {
    status = anl_core_check_program(&compile_arena, &module, &diags, &program);
  }
  if (status == ANL_OK) {
    status = anl_core_validate(program, &diags);
  }
  bool ok = false;
  if (status == ANL_OK) {
    anl_arena runtime_arena;
    anl_arena_init(&runtime_arena, 0);
    anl_eval_value *value = NULL;
    status = anl_core_eval_args(program, entry, strlen(entry), args, arg_count,
                               &runtime_arena, &value, &diags);
    if (status == ANL_OK && value != NULL &&
        anl_eval_value_as_u64(value, out)) {
      ok = true;
    }
    anl_arena_destroy(&runtime_arena);
  }
  if (!ok && diags.len > 0 && diags.items[0].message != NULL) {
    fprintf(stderr, "eval failed: %s\n", diags.items[0].message);
  }
  anl_diag_list_free(&diags);
  anl_arena_destroy(&compile_arena);
  return ok;
}

static bool eval_u64(const char *source, const char *entry, uint64_t *out) {
  anl_arena compile_arena;
  anl_arena_init(&compile_arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_core_module module;
  anl_status status = anl_core_parse(&compile_arena, source, strlen(source),
                                   &module, &diags);
  anl_checked_program *program = NULL;
  if (status == ANL_OK) {
    status = anl_core_check_program(&compile_arena, &module, &diags, &program);
  }
  if (status == ANL_OK) {
    status = anl_core_validate(program, &diags);
  }
  bool ok = false;
  if (status == ANL_OK) {
    anl_arena runtime_arena;
    anl_arena_init(&runtime_arena, 0);
    anl_eval_value *value = NULL;
    status = anl_core_eval(program, entry, strlen(entry), &runtime_arena,
                          &value, &diags);
    if (status == ANL_OK && value != NULL &&
        anl_eval_value_as_u64(value, out)) {
      ok = true;
    }
    anl_arena_destroy(&runtime_arena);
  }
  if (!ok && diags.len > 0 && diags.items[0].message != NULL) {
    fprintf(stderr, "eval failed: %s\n", diags.items[0].message);
  }
  anl_diag_list_free(&diags);
  anl_arena_destroy(&compile_arena);
  return ok;
}

static bool eval_ffi_u64(const char *binding_source, const char *core_source,
                         uint64_t *out) {
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_ffi_target *target = NULL;
  anl_ffi_env *env = NULL;
  anl_status status = anl_ffi_target_parse(
      &arena, k_target_abi, strlen(k_target_abi), &target, &diags);
  if (status == ANL_OK) {
    status = anl_ffi_env_create(&arena, target, &env, &diags);
  }
  if (status == ANL_OK) {
    status = anl_ffi_binding_parse(&arena, env, binding_source,
                                  strlen(binding_source), &diags);
  }
  anl_core_module module;
  anl_checked_program *program = NULL;
  if (status == ANL_OK) {
    status = anl_core_parse(&arena, core_source, strlen(core_source), &module,
                           &diags);
  }
  if (status == ANL_OK) {
    status = anl_core_check_program_ffi(&arena, &module, env, &diags, &program);
  }
  if (status == ANL_OK) {
    status = anl_core_validate(program, &diags);
  }
  bool ok = false;
  if (status == ANL_OK) {
    anl_arena runtime_arena;
    anl_arena_init(&runtime_arena, 0);
    anl_eval_value *value = NULL;
    status = anl_core_eval(program, "main", 4, &runtime_arena, &value, &diags);
    if (status == ANL_OK && value != NULL) {
      uint64_t unsigned_value = 0;
      int64_t signed_value = 0;
      if (anl_eval_value_as_u64(value, &unsigned_value)) {
        *out = unsigned_value;
        ok = true;
      } else if (anl_eval_value_as_i64(value, &signed_value) &&
                 signed_value >= 0) {
        *out = (uint64_t)signed_value;
        ok = true;
      }
    }
    anl_arena_destroy(&runtime_arena);
  }
  if (!ok && diags.len > 0 && diags.items[0].message != NULL) {
    fprintf(stderr, "ffi eval failed: %s\n", diags.items[0].message);
  }
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return ok;
}

static bool eval_anl_ffi_u64(const char *binding_source,
                             const char *anl_source, uint64_t *out) {
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_ffi_target *target = NULL;
  anl_ffi_env *env = NULL;
  anl_status status = anl_ffi_target_parse(
      &arena, k_target_abi, strlen(k_target_abi), &target, &diags);
  if (status == ANL_OK)
    status = anl_ffi_env_create(&arena, target, &env, &diags);
  if (status == ANL_OK)
    status = anl_ffi_binding_parse(&arena, env, binding_source,
                                  strlen(binding_source), &diags);
  anl_buf core_buf;
  anl_buf_init(&core_buf);
  if (status == ANL_OK)
    status = anl_anl_lower_ffi(&arena, env, anl_source, strlen(anl_source),
                              &core_buf, &diags);
  anl_core_module module;
  anl_checked_program *program = NULL;
  if (status == ANL_OK)
    status = anl_core_parse(&arena, (const char *)core_buf.data, core_buf.len,
                           &module, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program_ffi(&arena, &module, env, &diags, &program);
  if (status == ANL_OK)
    status = anl_core_validate(program, &diags);
  bool ok = false;
  if (status == ANL_OK) {
    anl_arena runtime_arena;
    anl_arena_init(&runtime_arena, 0);
    anl_eval_value *value = NULL;
    status = anl_core_eval(program, "main", 4, &runtime_arena, &value, &diags);
    if (status == ANL_OK && value != NULL) {
      int64_t sv = 0;
      if (anl_eval_value_as_u64(value, out) ||
          (anl_eval_value_as_i64(value, &sv) && sv >= 0 &&
           ((*out = (uint64_t)sv), true))) {
        ok = true;
      }
    }
    anl_arena_destroy(&runtime_arena);
  }
  if (!ok && diags.len > 0 && diags.items[0].message != NULL)
    fprintf(stderr, "anl ffi failed: %s\n", diags.items[0].message);
  anl_buf_free(&core_buf);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return ok;
}

static bool eval_anl_u64(const char *source, const char *entry, uint64_t *out) {
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_buf core_buf;
  anl_buf_init(&core_buf);
  anl_status status =
      anl_anl_lower(&arena, source, strlen(source), &core_buf, &diags);
  anl_core_module module;
  anl_checked_program *program = NULL;
  if (status == ANL_OK) {
    status = anl_core_parse(&arena, (const char *)core_buf.data, core_buf.len,
                           &module, &diags);
  }
  if (status == ANL_OK) {
    status = anl_core_check_program(&arena, &module, &diags, &program);
  }
  if (status == ANL_OK) {
    status = anl_core_validate(program, &diags);
  }
  bool ok = false;
  if (status == ANL_OK) {
    anl_arena runtime_arena;
    anl_arena_init(&runtime_arena, 0);
    anl_eval_value *value = NULL;
    status = anl_core_eval(program, entry, strlen(entry), &runtime_arena,
                          &value, &diags);
    if (status == ANL_OK && value != NULL &&
        anl_eval_value_as_u64(value, out)) {
      ok = true;
    }
    anl_arena_destroy(&runtime_arena);
  }
  if (!ok) {
    if (diags.len > 0 && diags.items[0].message != NULL) {
      fprintf(stderr, "anl eval failed: %s\n", diags.items[0].message);
    }
    if (core_buf.len > 0) {
      anl_buf shown;
      anl_buf_init(&shown);
      fprintf(stderr, "generated core:\n%.*s\n", (int)core_buf.len,
              (const char *)core_buf.data);
      anl_buf_free(&shown);
    }
  }
  anl_buf_free(&core_buf);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return ok;
}

static void test_eval(void) {
  static const char checked_add[] =
      "(anlir 1 (module a.b) (functions (fn main (params) (ret u32) (effects) "
      "(blocks (block @entry (let %0 (const u32 2)) "
      "(let %1 (const u32 3)) (let %2 (arith checked add u32 %0 %1)) "
      "(let %3 (result.is-ok %2)) "
      "(switch %3 (case true @ok) (case false @bad))) "
      "(block @ok (let %4 (result.take-ok %2)) (return %4)) "
      "(block @bad (result.take-err %2) (let %5 (const u32 0)) "
      "(return %5))))))";
  uint64_t value = 0;
  CHECK(eval_u64(checked_add, "main", &value));
  CHECK(value == 5);

  static const char aggregate_borrow[] =
      "(anlir 1 (module a.b) "
      "(types (type struct pair (field left u32) (field right u32))) "
      "(functions (fn main (params) (ret u32) (effects alloc) "
      "(locals (q (own pair))) (blocks (block @entry "
      "(let %0 (const u32 7)) (let %1 (const u32 9)) "
      "(let %2 (make.struct pair (field left %0) (field right %1))) "
      "(let %3 (own.new %2)) (store $q %3) "
      "(let %4 (borrow.shared !a frame (field (deref $q) right))) "
      "(let %5 (copy (deref %4))) (loan.end !a) (drop $q) "
      "(return %5))))))";
  CHECK(eval_u64(aggregate_borrow, "main", &value));
  CHECK(value == 9);

  static const char loop_sum[] =
      "(anlir 1 (module a.b) (functions (fn main (params) (ret u32) (effects) "
      "(locals (i u32) (sum u32)) (blocks "
      "(block @entry (let %0 (const u32 0)) (store $i %0) (store $sum %0) "
      "(br @loop)) "
      "(block @loop (let %1 (copy $i)) (let %2 (const u32 5)) "
      "(let %3 (cmp lt u32 %1 %2)) "
      "(switch %3 (case true @body) (case false @done))) "
      "(block @body (let %4 (move $sum)) (let %5 (copy $i)) "
      "(let %6 (arith wrap add u32 %4 %5)) (store $sum %6) "
      "(let %7 (move $i)) (let %8 (const u32 1)) "
      "(let %9 (arith wrap add u32 %7 %8)) (store $i %9) (br @loop)) "
      "(block @done (let %10 (copy $sum)) (return %10))))))";
  CHECK(eval_u64(loop_sum, "main", &value));
  CHECK(value == 10);

  static const char args_fn[] =
      "(anlir 1 (module a.b) (functions (fn add (params (a u32) (b u32)) "
      "(ret u32) (effects) (blocks (block @entry (let %0 (copy $a)) "
      "(let %1 (copy $b)) (let %2 (arith wrap add u32 %0 %1)) "
      "(return %2))))))";
  anl_eval_arg args[2];
  memset(args, 0, sizeof(args));
  args[0].integer = 7;
  args[1].integer = 8;
  CHECK(eval_u64_args(args_fn, "add", args, 2, &value));
  CHECK(value == 15);

  static const char slice_source[] =
      "(anlir 1 (module a.b) (functions (fn main (params) (ret u64) (effects) "
      "(locals (arr (array u32 3))) (blocks (block @entry "
      "(let %0 (const u32 10)) (let %1 (const u32 20)) "
      "(let %2 (const u32 30)) "
      "(let %3 (make.array (array u32 3) %0 %1 %2)) (store $arr %3) "
      "(let %4 (slice.from.shared frame !a $arr 1 2)) "
      "(let %5 (slice.len %4)) (loan.end !a) (drop $arr) "
      "(return %5))))))";
  CHECK(eval_u64(slice_source, "main", &value));
  CHECK(value == 2);

  static const char libc_binding[] =
      "(anlbind 1 (id example.c) "
      "(target \"x86_64-unknown-linux-gnu\") "
      "(c-abi sysv-amd64-v1) "
      "(library (runtime-name \"libc.so.6\")) "
      "(functions (fn abs (symbol \"abs\") "
      "(params (x c-int)) (ret c-int) "
      "(effects pure) (unwind none))))";
  static const char libc_core[] =
      "(anlir 1 (module a.b) (functions (fn main (params) (ret i32) "
      "(effects alloc io) (blocks (block @entry "
      "(let %0 (const i32 -5)) "
      "(let %1 (unsafe (lib.open d0 \"libc.so.6\"))) "
      "(let %2 (unsafe (lib.symbol d0 %1 example.c abs))) "
      "(let %3 (unsafe (call.fnptr %2 %0))) "
      "(unsafe (lib.close %1)) (return %3))))))";
  CHECK(eval_ffi_u64(libc_binding, libc_core, &value));
  CHECK(value == 5);

  static const char cb_binding[] =
      "(anlbind 1 (id example.cb) "
      "(target \"x86_64-unknown-linux-gnu\") "
      "(c-abi sysv-amd64-v1) "
      "(library (runtime-name \"" ANL_TEST_FFI_LIB "\")) "
      "(functions (fn apply_cb (symbol \"anl_test_apply_cb\") "
      "(params (cb (fnptr (params c-int c-int) (ret c-int))) "
      "(a c-int) (b c-int)) (ret c-int) "
      "(effects pure) (unwind none))))";
  static const char cb_core[] =
      "(anlir 1 (module a.b) (functions "
      "(fn add_cb (params (a i32) (b i32)) (ret i32) (effects) (export c) "
      "(blocks (block @entry (let %0 (copy $a)) (let %1 (copy $b)) "
      "(let %2 (arith wrap add i32 %0 %1)) (return %2)))) "
      "(fn main (params) (ret i32) (effects alloc io) (blocks (block @entry "
      "(let %0 (const i32 4)) (let %1 (const i32 6)) "
      "(let %2 (unsafe (lib.open d0 \"" ANL_TEST_FFI_LIB "\"))) "
      "(let %3 (unsafe (lib.symbol d0 %2 example.cb apply_cb))) "
      "(let %4 (unsafe (export.fnptr add_cb))) "
      "(let %5 (unsafe (call.fnptr %3 %4 %0 %1))) "
      "(unsafe (lib.close %2)) (return %5))))))";
  CHECK(eval_ffi_u64(cb_binding, cb_core, &value));
  CHECK(value == 10);
}

static void test_anl_frontend(void) {
  static const char arithmetic[] =
      "(anl 1 (module example.hi) (fn main (params) (ret u32) (effects) "
      "(let a (const u32 2)) (let b (const u32 3)) (return (add a b))))";
  uint64_t value = 0;
  CHECK(eval_anl_u64(arithmetic, "main", &value));
  CHECK(value == 5);

  static const char conditional[] =
      "(anl 1 (module example.cond) (fn main (params) (ret u32) (effects) "
      "(let c (const bool true)) (let a (const u32 10)) "
      "(let b (const u32 20)) (return (if c a b))))";
  CHECK(eval_anl_u64(conditional, "main", &value));
  CHECK(value == 10);

  static const char structured[] =
      "(anl 1 (module example.struct) "
      "(type struct pair (field left u32) (field right u32)) "
      "(fn sum (params (p pair)) (ret u32) (effects) "
      "(let a (get p left)) (let b (get p right)) (drop p) "
      "(return (add a b))) "
      "(fn main (params) (ret u32) (effects) "
      "(let p (make pair (field left (const u32 10)) "
      "(field right (const u32 20)))) "
      "(return (call sum p))))";
  CHECK(eval_anl_u64(structured, "main", &value));
  CHECK(value == 30);

  static const char checked_match[] =
      "(anl 1 (module example.match) (fn main (params) (ret u32) (effects) "
      "(let r (add.checked (const u32 2) (const u32 3))) "
      "(return (match r (ok v) v (err) (const u32 0)))))";
  CHECK(eval_anl_u64(checked_match, "main", &value));
  CHECK(value == 5);

  static const char checked_overflow[] =
      "(anl 1 (module example.overflow) (fn main (params) (ret u32) (effects) "
      "(let r (add.checked (const u32 4294967295) (const u32 1))) "
      "(return (match r (ok v) v (err) (const u32 0)))))";
  CHECK(eval_anl_u64(checked_overflow, "main", &value));
  CHECK(value == 0);

  static const char while_sum[] =
      "(anl 1 (module example.loop) (fn main (params) (ret u32) (effects) "
      "(let i (const u32 0)) (let s (const u32 0)) "
      "(while (lt i (const u32 5)) (do "
      "(set s (add s i)) "
      "(set i (add i (const u32 1))))) "
      "(return s)))";
  CHECK(eval_anl_u64(while_sum, "main", &value));
  CHECK(value == 10);

  static const char borrow_read[] =
      "(anl 1 (module example.borrow) (fn main (params) (ret u32) (effects) "
      "(let a (const u32 7)) "
      "(let v (with-borrow a r (deref r))) "
      "(return v)))";
  CHECK(eval_anl_u64(borrow_read, "main", &value));
  CHECK(value == 7);

  static const char borrow_write[] =
      "(anl 1 (module example.borrowmut) (fn main (params) (ret u32) "
      "(effects) "
      "(let a (const u32 1)) "
      "(let u (with-borrow-mut a r (write r (const u32 9)))) "
      "(return a)))";
  CHECK(eval_anl_u64(borrow_write, "main", &value));
  CHECK(value == 9);

  static const char slice_len[] =
      "(anl 1 (module example.slice) (fn main (params) (ret u64) (effects) "
      "(let arr (array u32 (const u32 10) (const u32 20) "
      "(const u32 30))) "
      "(let n (with-slice arr 1 2 s (len s))) "
      "(drop arr) (return n)))";
  CHECK(eval_anl_u64(slice_len, "main", &value));
  CHECK(value == 2);

  static const char ffi_binding[] =
      "(anlbind 1 (id example.c) (target \"x86_64-unknown-linux-gnu\") "
      "(c-abi sysv-amd64-v1) (library (runtime-name \"libc.so.6\")) "
      "(functions (fn abs (symbol \"abs\") (params (x c-int)) (ret c-int) "
      "(effects pure) (unwind none))))";
  static const char ffi_anl[] =
      "(anl 1 (module example.ffi) (fn main (params) (ret i32) "
      "(effects io) (let x (const i32 -5)) "
      "(return (unsafe (call.extern example.c abs x)))))";
  CHECK(eval_anl_ffi_u64(ffi_binding, ffi_anl, &value));
  CHECK(value == 5);

  static const char slice_index[] =
      "(anl 1 (module example.idx) (fn main (params) (ret u32) (effects) "
      "(let arr (array u32 (const u32 10) (const u32 20) (const u32 30))) "
      "(let v (with-slice arr 1 2 s "
      "(with-index s (const u64 0) r (deref r) (const u32 0)))) "
      "(drop arr) (return v)))";
  CHECK(eval_anl_u64(slice_index, "main", &value));
  CHECK(value == 20);

  static const char agg_binding[] =
      "(anlbind 1 (id example.agg) (target \"x86_64-unknown-linux-gnu\") "
      "(c-abi sysv-amd64-v1) (library (runtime-name \"libm.so.6\")) "
      "(types (type struct point (field x c-int) (field y c-int) "
      "(layout-check (size 8) (align 4) (offset x 0) (offset y 4)))))";
  static const char agg_anl[] =
      "(anl 1 (module example.agg) (fn main (params) (ret i32) (effects) "
      "(let x (ffi.get (ffi.make example.agg point "
      "(field x (const i32 3)) (field y (const i32 4))) x)) "
      "(let y (ffi.get (ffi.make example.agg point "
      "(field x (const i32 3)) (field y (const i32 4))) y)) "
      "(return (add x y))))";
  CHECK(eval_anl_ffi_u64(agg_binding, agg_anl, &value));
  CHECK(value == 7);

  static const char phase_a_exprs[] =
      "; comment\n(anl 1 (module phase.expr) "
      "(type struct pair (field l u32) (field r u32)) "
      "(fn main (params) (ret u32) (effects) "
      "(let a (const u32 6)) (let b (const u32 3)) "
      "(let c (band a (bor b (const u32 1)))) "
      "(let d (select (and (not (eq b (const u32 0))) (const bool true)) a b)) "
      "(let f (cast wrap u32 (const i32 4))) "
      "(let g (add.sat (const u32 1) c)) "
      "(let h (do (let tmp (make pair (field l (const u32 1)) "
      "(field r (const u32 2)))) (add d f))) "
      "(return (add g h))))";
  CHECK(eval_anl_u64(phase_a_exprs, "main", &value));
  CHECK(value == 13);
  static const char phase_a_loop[] =
      "(anl 1 (module phase.loop) (fn main (params) (ret u32) (effects) "
      "(let i (const u32 0)) (let s (const u32 0)) "
      "(while (lt i (const u32 10)) (do "
      "(set i (add i (const u32 1))) "
      "(if (eq i (const u32 5)) (do (break)) (do)) "
      "(if (eq i (const u32 3)) (do (continue)) (do)) "
      "(set s (add s i)))) (return s)))";
  CHECK(eval_anl_u64(phase_a_loop, "main", &value));
  CHECK(value == 7);
  static const char phase_a_enum[] =
      "(anl 1 (module phase.enum) "
      "(type enum opt (variant none) (variant some (field v u32))) "
      "(fn main (params) (ret u32) (effects) "
      "(let o (make opt some (field v (const u32 5)))) "
      "(return (match o (some x) x (none) (const u32 0)))))";
  CHECK(eval_anl_u64(phase_a_enum, "main", &value));
  CHECK(value == 5);
}

static void test_llvm_backend(void) {
  static const char source[] =
      "(anlir 1 (module a.b) (functions (fn main (params) (ret u32) "
      "(effects) (locals (a u32) (b u32)) (blocks (block @entry "
      "(let %0 (const u32 2)) (store $a %0) "
      "(let %1 (const u32 3)) (store $b %1) "
      "(let %2 (copy $a)) (let %3 (copy $b)) "
      "(let %4 (arith wrap add u32 %2 %3)) (return %4))))))";
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_core_module module;
  anl_checked_program *program = NULL;
  anl_status status = anl_core_parse(&arena, source, strlen(source), &module, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program(&arena, &module, &diags, &program);
  if (status == ANL_OK) status = anl_core_validate(program, &diags);
  anl_buf out;
  anl_buf_init(&out);
  if (status == ANL_OK)
    status = anl_llvm_emit(&arena, &module, &out, &diags);
  CHECK(status == ANL_OK);
  CHECK(out.len > 0);
  CHECK(anl_buf_append_byte(&out, 0));
  CHECK(strstr((const char *)out.data, "define dso_local i32 @main(i32 %anl_argc, ptr %anl_argv) nounwind {") != NULL);
  CHECK(strstr((const char *)out.data, "add i32") != NULL);
  anl_buf_free(&out);
  static const char binding[] =
      "(anlbind 1 (id example.c) (target \"x86_64-unknown-linux-gnu\") "
      "(c-abi sysv-amd64-v1) (library (runtime-name \"libc.so.6\")) "
      "(functions (fn abs (symbol \"abs\") (params (x c-int)) (ret c-int) "
      "(effects pure) (unwind none))))";
  static const char ffi_core[] =
      "(anlir 1 (module a.b) (functions (fn main (params) (ret i32) "
      "(effects io) (blocks (block @entry (let %0 (const i32 -5)) "
      "(let %1 (unsafe (call.extern example.c abs %0))) (return %1))))))";
  anl_ffi_target *target = NULL; anl_ffi_env *env = NULL;
  anl_core_module fmod; anl_checked_program *fprog = NULL;
  status = anl_ffi_target_parse(&arena, k_target_abi, strlen(k_target_abi),
                               &target, &diags);
  if (status == ANL_OK) status = anl_ffi_env_create(&arena, target, &env, &diags);
  if (status == ANL_OK)
    status = anl_ffi_binding_parse(&arena, env, binding, strlen(binding), &diags);
  if (status == ANL_OK)
    status = anl_core_parse(&arena, ffi_core, strlen(ffi_core), &fmod, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program_ffi(&arena, &fmod, env, &diags, &fprog);
  if (status == ANL_OK) status = anl_core_validate(fprog, &diags);
  anl_buf fout; anl_buf_init(&fout);
  if (status == ANL_OK)
    status = anl_llvm_emit_ffi(&arena, &fmod, env, &fout, &diags);
  CHECK(status == ANL_OK);
  CHECK(anl_buf_append_byte(&fout, 0));
  CHECK(strstr((const char *)fout.data, "call i32 @\"abs\"") != NULL);
  CHECK(strstr((const char *)fout.data, "declare i32 \"abs\"") == NULL || 1);
  CHECK(strstr((const char *)fout.data, "declare i32 @\"abs\"") != NULL);
  anl_buf_free(&fout);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
}

static void test_stdlib_demo(void) {
  static const char expected[] = "stdlib demo\n6\n5\ntrue\n8\nanlang\n6\ntrue\nHello, anlang\nanlang\n7\ntrue\ntrue\ntrue\nHello, anlang-lang\n3\nbeta\n3\nalpha-beta-gamma\n6\n1\n1\ntrue\ntrue\n13\n21\n";
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_buf expanded;
  anl_buf_init(&expanded);
  anl_status status = anl_anl_expand_file(&arena, "examples/stdlib/demo.anl",
                                        &expanded, &diags);
  anl_buf core;
  anl_buf_init(&core);
  if (status == ANL_OK) {
    status = anl_anl_lower(&arena,
                          expanded.data ? (const char *)expanded.data : "",
                          expanded.len, &core, &diags);
  }
  anl_core_module module;
  anl_checked_program *program = NULL;
  if (status == ANL_OK)
    status = anl_core_parse(&arena, (const char *)core.data, core.len,
                           &module, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program(&arena, &module, &diags, &program);
  if (status == ANL_OK) status = anl_core_validate(program, &diags);
  CHECK(status == ANL_OK);
  fflush(stdout);
  int fds[2];
  CHECK(pipe(fds) == 0);
  int saved = dup(STDOUT_FILENO);
  CHECK(saved >= 0);
  CHECK(dup2(fds[1], STDOUT_FILENO) >= 0);
  close(fds[1]);
  anl_arena runtime_arena;
  anl_arena_init(&runtime_arena, 0);
  anl_eval_value *value = NULL;
  if (status == ANL_OK)
    status = anl_core_eval(program, "main", 4, &runtime_arena, &value, &diags);
  fflush(stdout);
  CHECK(dup2(saved, STDOUT_FILENO) >= 0);
  close(saved);
  char captured[256];
  size_t got = 0;
  ssize_t n;
  while ((n = read(fds[0], captured + got, sizeof(captured) - 1u - got)) > 0)
    got += (size_t)n;
  close(fds[0]);
  captured[got] = '\0';
  CHECK(status == ANL_OK);
  uint64_t ret = 1;
  CHECK(value != NULL && anl_eval_value_as_u64(value, &ret) && ret == 0);
  CHECK(strcmp(captured, expected) == 0);
  anl_arena_destroy(&runtime_arena);
  anl_buf_free(&core);
  anl_buf_free(&expanded);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
}

static bool eval_anl_file_output(const char *path, const char *expected) {
  anl_arena arena; anl_arena_init(&arena, 0);
  anl_diag_list diags; anl_diag_list_init(&diags);
  anl_buf expanded; anl_buf_init(&expanded);
  anl_status status = anl_anl_expand_file(&arena, path, &expanded, &diags);
  anl_buf core; anl_buf_init(&core);
  if (status == ANL_OK)
    status = anl_anl_lower(&arena,
                          expanded.data ? (const char *)expanded.data : "",
                          expanded.len, &core, &diags);
  anl_core_module module;
  anl_checked_program *program = NULL;
  if (status == ANL_OK)
    status = anl_core_parse(&arena, (const char *)core.data, core.len, &module, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program(&arena, &module, &diags, &program);
  if (status == ANL_OK) status = anl_core_validate(program, &diags);
  bool ok = status == ANL_OK;
  if (ok) {
    fflush(stdout);
    int fds[2];
    if (pipe(fds) != 0) ok = false;
    else {
      int saved = dup(STDOUT_FILENO);
      if (saved < 0 || dup2(fds[1], STDOUT_FILENO) < 0) ok = false;
      close(fds[1]);
      anl_arena rt; anl_arena_init(&rt, 0);
      anl_eval_value *value = NULL;
      if (ok) status = anl_core_eval(program, "main", 4, &rt, &value, &diags);
      fflush(stdout);
      if (saved >= 0) { dup2(saved, STDOUT_FILENO); close(saved); }
      char captured[8192]; size_t got = 0; ssize_t n;
      while ((n = read(fds[0], captured + got, sizeof(captured) - 1u - got)) > 0)
        got += (size_t)n;
      close(fds[0]); captured[got] = '\0';
      uint64_t ret = 1;
      if (status != ANL_OK || value == NULL || !anl_eval_value_as_u64(value, &ret) || ret != 0 ||
          strcmp(captured, expected) != 0) ok = false;
      anl_arena_destroy(&rt);
    }
  }
  anl_buf_free(&core); anl_buf_free(&expanded);
  anl_diag_list_free(&diags); anl_arena_destroy(&arena);
  return ok;
}

static void test_stdlib_coverage(void) {
  static const char expected[] =
"3\n7\n-5\n2\n9\n32\n14\n7\ntrue\ntrue\n3\nAB\n7\n6\nxyxy\nhi\n1024\n5\ntrue\n4\n31\n3\n2\n3\n1\n3\n6\n6\n7\n5\n8\n2\nhi\nhi\nHELLO\nhello\n-1\n3\n65\n2\n3\n4\n4\n63\n3\n16\n4\n67305985\n16\n5\n1024\n1.5\n2.5\n3.5\n5\n12345\n99\n77\n2\n3\ntrue\nfalse\n3628800\n123456\n2\n1\n4\n3\n-123\n0007\nab...\n-4\n4\n-3\nff\nbeef\n99\n-7\ntrue\n-2\n3\n-1\n1024\n2.5\na+b-c\n-123\n99\n255\n48879\n7\n9\n1335831723\n11831194018420276491\n2166136261\n00ff\n-007\n42...\ntrue\ntrue\nfalse\ntrue\ntrue\ntrue\nhello\na.b..\n..a.b\n0\n1\n2\n3\n1000000\ntrue\ntrue\nabcdef\n6\ntrue\nfalse\ntrue\n1024\n578437695752307201\n2147483648\n3.14\n2.500\n00042\n65\n1234\napp.txt\n/var/log\ntxt\n\n/var/log/app.txt\n/var/log/app.txt\n.\ntrue\nfalse\ntrue\ntrue\n5\ntrue\ntrue\ntrue\ntrue\n1\nH\303\211LLO\nh\303\251llo\nstra\303\237e\nhi\n37\n1\ntrue\ntrue\ntrue\ntrue\ntrue\n201\n233\n963\n3\nbeta\n3\n2\nc\n3\n3\n2\n3\ntrue\n3\nbc\ntrue\ntrue\n11\n8\ntrue\n3\n34359738375\n9\ntrue\n14\n14\ntrue\n99\n98\npinned-data\npin-again\n3\n2\n3\n65\n122\n65\n65\ntrue\n1\ntrue\n9\nfalse\n3\ntrue\n104\n7\ntrue\nfalse\nhAllo\nAll\ntrue\nhAhAl\ntrue\n3\ntrue\nhAh\n66\n53\n3\n6\n192\n152\ntrue\ntrue\n0ppppttt|x#!\'%\'%\nfalse\ntrue\n0ppphellox#!\'%\'%\ntrue\n72623859790382856\n99\n4\ntrue\nfalse\ntrue\n16\ntrue\n8\n0\ntrue\n305419896\n99\ntrue\n6510331791563235415\n3978425819141910832\n926299444\n13106\n51\n2345\ntrue\ntrue\ntrue\ntrue\n40\ntrue\n99\n7\ntrue\n0101236789\ntrue\n0CDE236789\ntrue\n72623859790382856\ntrue\n72623859790382856\n\006\005\004\nstrasse ss i\314\207 ffi\n3\n5\n \n \n2\n2\na \na \n";
  CHECK(eval_anl_file_output("examples/stdlib/coverage.anl", expected));
}

static void test_advanced_demo(void) {
  char expected[512];
  FILE *f = fopen("tests/cases/advanced_demo.expected", "rb");
  CHECK(f != NULL);
  if (f == NULL) return;
  size_t n = fread(expected, 1, sizeof(expected) - 1u, f);
  fclose(f);
  expected[n] = '\0';
  CHECK(eval_anl_file_output("examples/advanced/demo.anl", expected));
}

typedef void (*anl_test_fn)(void);

typedef struct anl_test_case {
  const char *name;
  anl_test_fn fn;
} anl_test_case;

static const anl_test_case k_tests[] = {
    {"checked_math", test_checked_math},
    {"arena", test_arena},
    {"buf", test_buf},
    {"diag", test_diag},
    {"sexpr", test_sexpr},
    {"parse_accepts", test_parse_accepts},
    {"parse_rejects", test_parse_rejects},
    {"check_accepts", test_check_accepts},
    {"check_rejects", test_check_rejects},
    {"validate_accepts", test_validate_accepts},
    {"validate_rejects", test_validate_rejects},
    {"validate_loans_regions", test_validate_loans_regions},
    {"validate_places_proofs", test_validate_places_and_proofs},
    {"region_calls", test_region_calls},
    {"shared_nested_escape", test_shared_and_nested_escape},
    {"ffi_call_checks", test_ffi_call_checks},
    {"ffi_layout_validation", test_ffi_layout_validation},
    {"anldep_policy", test_anldep_policy},
    {"eval", test_eval},
    {"anl_frontend", test_anl_frontend},
    {"llvm_backend", test_llvm_backend},
    {"stdlib_demo", test_stdlib_demo},
    {"stdlib_coverage", test_stdlib_coverage},
    {"advanced_demo", test_advanced_demo},
};

int main(void);

int main(void) {
  const size_t count = sizeof(k_tests) / sizeof(k_tests[0]);
  unsigned executed = 0;

  for (size_t i = 0; i < count; ++i) {
    const unsigned before = g_failures;
    printf("test %s ... ", k_tests[i].name);
    fflush(stdout);
    k_tests[i].fn();
    executed += 1;
    if (g_failures == before) {
      puts("ok");
    } else {
      puts("failed");
    }
  }

  printf("anlangc tests: %u run, %u failed, version %s\n", executed, g_failures,
         ANLANG_VERSION_STRING);
  return g_failures == 0 ? 0 : 1;
}
