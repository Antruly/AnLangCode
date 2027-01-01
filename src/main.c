#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "anlangc/win_compat.h"
#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/check.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/eval.h"
#include "anlangc/frontend.h"
#include "anlangc/backend.h"
#include "anlangc/format.h"
#include "anlangc/summary.h"
#include "anlangc/anl_imports.h"
#include "anlangc/sexpr.h"
#include "anlangc/status.h"
#include "anlangc/anldep.h"
#include "anlangc/bindgen.h"
#include "anlangc/layout.h"
#include "anlangc/validate.h"
#include "anlangc/version.h"
#include "anlangc/sha256.h"
#include "anlangc/anl_manifest.h"
#include "anlangc/dual_abi.h"
#include "anlangc/anla_archive.h"
#include "anlangc/anl_module_graph.h"
#include "anlangc/repro_manifest.h"

#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#ifndef _WIN32
#include <dirent.h>
#include <sys/file.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

static void print_usage(FILE *stream) {
  fputs("usage: anlangc <command>\n"
        "\n"
        "commands:\n"
        "  parse <file>   parse and structurally check a .anlir fixture\n"
        "  check <file>   parse and validate a .anlir/.anl file\n"
        "  run <file> [-- program-args...] | run <file> <function> [args...]\n"
        "                 validate and execute a Core or .anl file\n"
        "  lower <file.anl>\n"
        "                 print generated Core text for a .anl file\n"
        "  emit-llvm <file> [out.ll]\n"
        "                 emit textual LLVM IR\n"
        "  build <file> [-o output] [--shared|--static|--anl-shared] [--anh out.anh]\n"
        "               [--debug|-O0|-O2] [--cpu PROFILE] [--force] [--dry-run]\n"
        "               [--repro-manifest <file>]\n"
        "                 compile a native executable with clang\n"
        "                 (--shared: build a C ABI shared library; default output\n"
        "                  lib<stem>.so, or .dll for --target windows)\n"
        "                 (--static: build a C ABI static library archive; default\n"
        "                  output lib<stem>.anla in the current directory)\n"
        "                 (--anl-shared: build a native AnLang ABI shared library\n"
        "                  lib<stem>.anl.so with embedded .anlmeta and companion\n"
        "                  .anh interface; optional --anh selects the header path)\n"
        "                 (--cpu: baseline|x86-64-v2|x86-64-v3|native; default baseline)\n"
        "                 (--target windows: emit x86_64-pc-windows-gnu IR/COFF and\n"
        "                  cross-link with MinGW gcc from ANLANG_MINGW_GCC)\n"
        "                 (--dry-run: print clang/ar/linker arguments without running)\n"
        "                 (--module-graph-json PATH: write module rebuild decisions JSON;\n"
        "                  '-' writes JSON to stdout)\n"
        "                 (--module-graph-log: print rebuilt/reused module decisions to stderr)\n"
        "                 (--repro-manifest FILE: write a deterministic build manifest JSON\n"
        "                  with source/toolchain/artifact hashes; see\n"
        "                  docs/REPRODUCIBLE_BUILDS.md)\n"
        "  verify-repro-manifest <manifest.json> [--artifact <path>] [--source <path>]\n"
        "                 verify a deterministic build manifest against the compiler,\n"
        "                 source expansion and artifact bytes\n",
        stream);
  fputs("  native-run <file> [program-args...]\n"
        "                 compile and execute a native program\n"
        "  ffi-check <abi> <binding.anlbind> <file> [manifest.anldep]\n"
        "                 validate a Core/.anl file against ABI and binding\n"
        "  ffi-run <abi> <binding.anlbind> <file> [manifest.anldep]\n"
        "                 validate and execute main with FFI support\n"
        "  ffi-emit-llvm <abi> <binding.anlbind> <file> [out.ll]\n"
        "                 emit LLVM IR with FFI bindings\n"
        "  bindgen <header.h> --id <qname> --target <triple> --c-abi <profile>\n"
        "          --runtime-name <name> [--link-name <name>] [-o out.anlbind]\n"
        "          [--include-dir DIR | -I DIR]...\n"
        "                 generate an .anlbind from a restricted C header\n"
        "                 (scalars, pointers, typedefs, struct/union/enum,\n"
        "                  fixed array fields, callbacks, external globals;\n"
        "                  quoted includes resolve relative to the including\n"
        "                  header; angle includes search explicit --include-dir/\n"
        "                  -I directories in order and stay skipped when not\n"
        "                  found or when no directories are given; rejects\n"
        "                  variadics, bitfields and definitions)\n"
        "  fmt <file> [out] | fmt -w <file>\n"
        "                 canonical S-expression formatting\n"
        "  summary <file> [symbol]\n"
        "  deps <file>\n"
        "                 emit module/import dependency JSON\n"
        "  manifest <file>\n"
        "                 emit manifest and resolved import mapping JSON\n"
        "  anhi <file> [out.anhi]\n"
        "                 emit machine-readable .anhi interface JSON\n"
        "  anh <file> [out.anh] | anh <file> -o <out.anh>\n"
        "                 emit canonical S-expression .anh module interface\n"
        "  anh --native <file> [out.anh] | anh --native <file> -o <out.anh>\n"
        "                 emit native ABI .anh interface with metadata/hashes\n"
        "  anh --check <interface.anh> <file>\n"
        "                 regenerate interface and compare with .anh file\n"
        "  anlo <file.anl> [-o out.anlo] [--anh out.anh] [--debug|-O0|-O2]\n"
        "                 emit a native ABI object (.anlo) with .anlmeta\n"
        "  anla create <in.anlo> --anh <in.anh> [-o out.anla] [--json]\n"
        "                 package a deterministic .anla archive with checksums\n"
        "  anla list <archive.anla> [--json]\n"
        "                 verify and list .anla archive members/metadata\n"
        "  anla extract <archive.anla> [-o dir] [--json]\n"
        "                 verify and extract .anla archive members\n"
        "                 metadata and a companion .anh interface\n"
        "  --cpu PROFILE  target CPU profile (baseline|x86-64-v2|x86-64-v3|native)\n"
        "  --target TARGET  LLVM target platform: host|linux|windows|\n"
        "                   x86_64-pc-linux-gnu|x86_64-pc-windows-gnu\n"
        "                   (default: host; env ANLANG_TARGET; --target windows\n"
        "                    cross-compiles on Linux via ANLANG_MINGW_GCC)\n"
        "  --dry-run      print external tool command lines without spawning them\n"
        "  --manifest PATH  load manifest from PATH instead of searching upward\n"
        "  --json         emit diagnostics as JSON lines\n"
        "  --version      print compiler version\n"
        "  --help         show this message\n",
        stream);
}

static anl_status read_file(const char *path, anl_buf *out) {
  FILE *file = fopen(path, "rb");
  if (file == NULL) {
    return ANL_ERR_IO;
  }

  unsigned char chunk[4096];
  anl_status status = ANL_OK;
  for (;;) {
    size_t got = fread(chunk, 1, sizeof chunk, file);
    if (got > 0 && !anl_buf_append(out, chunk, got)) {
      status = ANL_ERR_OOM;
      break;
    }
    if (got < sizeof chunk) {
      if (ferror(file) != 0) {
        status = ANL_ERR_IO;
      }
      break;
    }
  }

  if (fclose(file) != 0 && status == ANL_OK) {
    status = ANL_ERR_IO;
  }
  return status;
}

static void print_diagnostic(FILE *stream, const char *source, size_t length,
                             const anl_diag *diag) {
  size_t line = 1;
  size_t column = 1;
  const size_t stop =
      diag->span.start < length ? diag->span.start : length;
  for (size_t i = 0; i < stop; ++i) {
    if (source[i] == '\n') {
      line += 1;
      column = 1;
    } else {
      column += 1;
    }
  }
  fprintf(stream, "%s [%s] at %zu:%zu: %s\n",
          anl_diag_code_name(diag->code),
          diag->rule != NULL ? diag->rule : "-", line, column,
          diag->message != NULL ? diag->message : "unknown error");
}

static bool path_has_suffix(const char *path, const char *suffix) {
  const size_t plen = strlen(path);
  const size_t slen = strlen(suffix);
  return plen >= slen && memcmp(path + plen - slen, suffix, slen) == 0;
}

static anl_anl_line_map g_map;
static anl_expand_origin *g_exp_origins = NULL;
static size_t g_exp_origin_count = 0;
static bool g_json_diags = false;
static const char *g_cpu = "baseline";
static anl_llvm_target g_target = ANL_LLVM_TARGET_LINUX;
static bool g_dry_run = false;
static const char *g_module_graph_json_path = NULL;
static bool g_module_graph_log = false;
static const char *g_diag_file = "";
static const char *g_map_src = NULL;
static size_t g_map_src_len = 0;
static const char *g_map_core = NULL;
static size_t g_map_core_len = 0;
static char g_verified_interface_key[4096];

static int build_verify_interfaces(const char *input);
static int verify_interfaces_once(const char *input);
static bool anh_check_public_closure_interface(anl_diag_list *diags,
                                               const anl_core_module *m);

static size_t line_of_offset(const char *text, size_t len, size_t off) {
  size_t line = 1;
  if (!text) return 1;
  if (off > len) off = len;
  for (size_t i = 0; i < off; ++i) if (text[i] == '\n') line += 1;
  return line;
}

static const char *diag_suggestion(const anl_diag *diag) {
  const char *m = diag->message != NULL ? diag->message : "";
  const char *r = diag->rule != NULL ? diag->rule : "";
  if (strstr(m, "expected a %TEMP") != NULL)
    return "materialize the value into a temporary, e.g. (let %0 (const ...))";
  if (strcmp(r, "ANL-IMPORT") == 0 && strstr(m, "not exported") != NULL)
    return "make the symbol public (default or (pub)) or import an exported symbol";
  if (strstr(m, "effect") != NULL)
    return "add the required effect to (effects ...) or remove the restricted operation";
  if (strstr(m, "bounds") != NULL || strstr(m, "bound") != NULL)
    return "add a bounds check or a proven range condition before indexing";
  if (strstr(m, "uninitialized") != NULL)
    return "initialize the local/place before reading it";
  if (strstr(m, "moved") != NULL)
    return "re-bind or move the value only once; copy Copy types explicitly";
  if (strstr(m, "unknown field") != NULL || strstr(m, "field") != NULL)
    return "check the struct/enum field declaration and spelling";
  if (strstr(m, "type") != NULL || strstr(m, "operand") != NULL)
    return "check operand types; use an explicit (cast ...) when required";
  return NULL;
}

static void print_diag_json(FILE *stream, const char *source, size_t length,
                            const anl_diag *diag) {
  size_t pos = diag->span.start;
  if (pos > length) pos = length;
  size_t line = 1, column = 1;
  for (size_t i = 0; i < pos; ++i) {
    if (source[i] == '\n') { line += 1; column = 1; }
    else column += 1;
  }
  fprintf(stream, "{\"code\":\"%s\",\"rule\":\"%s\",\"file\":\"%s\","
                  "\"line\":%zu,\"column\":%zu,\"message\":\"",
          anl_diag_code_name(diag->code),
          diag->rule != NULL ? diag->rule : "-",
          g_diag_file != NULL ? g_diag_file : "", line, column);
  const char *m = diag->message != NULL ? diag->message : "unknown error";
  for (; *m != '\0'; ++m) {
    if (*m == '"' || *m == '\\') fputc('\\', stream);
    if (*m == '\n') fputs("\\n", stream);
    else fputc(*m, stream);
  }
  fputs("\"", stream);
  const char *sug = diag_suggestion(diag);
  if (sug != NULL) {
    fputs(",\"suggestion\":\"", stream);
    for (const char *q = sug; *q != '\0'; ++q) {
      if (*q == '"' || *q == '\\') fputc('\\', stream);
      if (*q == '\n') fputs("\\n", stream);
      else fputc(*q, stream);
    }
    fputs("\"", stream);
  }
  fputs("}\n", stream);
}

static void report_diags(FILE *stream, const char *source, size_t length,
                         anl_diag_list *diags, const char *fallback,
                         anl_status status) {
  if (diags->len == 0) {
    if (g_json_diags)
      fprintf(stream, "{\"code\":\"%s\",\"rule\":\"CLI\",\"file\":\"%s\","
                      "\"line\":0,\"column\":0,\"message\":\"%s: %s\"}\n",
              anl_status_name(status), g_diag_file ? g_diag_file : "", fallback,
              anl_status_name(status));
    else
      fprintf(stream, "anlangc: %s: %s\n", fallback, anl_status_name(status));
    return;
  }
  for (size_t i = 0; i < diags->len; ++i) {
    anl_diag d = diags->items[i];
    bool mapped = false;
    if (g_map.count > 0 && g_map_src != NULL && source == g_map_core &&
        length == g_map_core_len) {
      size_t line = line_of_offset(source, length, d.span.start);
      for (size_t k = 0; k < g_map.count; ++k) {
        if (g_map.entries[k].core_line == line) {
          d.span.start = g_map.entries[k].src_start;
          d.span.end = g_map.entries[k].src_end;
          mapped = true;
          break;
        }
      }
    }
    if (g_json_diags) {
      if (mapped) print_diag_json(stream, g_map_src, g_map_src_len, &d);
      else print_diag_json(stream, source, length, &d);
    } else if (mapped) print_diagnostic(stream, g_map_src, g_map_src_len, &d);
    else print_diagnostic(stream, source, length, &d);
  }
}

static void print_json_quoted(FILE *stream, const char *text) {
  fputc('"', stream);
  const char *s = text != NULL ? text : "";
  for (; *s != '\0'; ++s) {
    unsigned char c = (unsigned char)*s;
    switch (c) {
      case '"': fputs("\\\"", stream); break;
      case '\\': fputs("\\\\", stream); break;
      case '\b': fputs("\\b", stream); break;
      case '\f': fputs("\\f", stream); break;
      case '\n': fputs("\\n", stream); break;
      case '\r': fputs("\\r", stream); break;
      case '\t': fputs("\\t", stream); break;
      default:
        if (c < 0x20u) {
          fprintf(stream, "\\u%04x", (unsigned)c);
        } else {
          fputc((int)c, stream);
        }
        break;
    }
  }
  fputc('"', stream);
}

static void report_cli_manifest_io(const char *path, const char *message) {
  const char *p = path != NULL ? path : "";
  const char *m = message != NULL ? message : "cannot load manifest";
  if (g_json_diags) {
    fputs("{\"code\":\"IO\",\"rule\":\"MANIFEST\",\"file\":", stderr);
    print_json_quoted(stderr, p);
    fputs(",\"line\":0,\"column\":0,\"message\":", stderr);
    print_json_quoted(stderr, m);
    fputs("}\n", stderr);
  } else {
    fprintf(stderr, "IO [MANIFEST] at %s:0:0: %s\n", p, m);
  }
}

static anl_arena g_manifest_arena;
static anl_manifest *g_manifest = NULL;
static anl_import_context g_cli_import_context;
static bool g_import_cleanup_registered = false;

static void free_cli_import_context(void) {
  if (g_cli_import_context.resolutions != NULL) {
    anl_resolution_map_free(g_cli_import_context.resolutions);
    g_cli_import_context.resolutions = NULL;
  }
}

static int ensure_resolution_map(void) {
  if (g_cli_import_context.resolutions != NULL) {
    return 0;
  }
  struct anl_resolution_map *map = anl_resolution_map_new();
  if (map == NULL) {
    fprintf(stderr, "anlangc: out of memory\n");
    return 1;
  }
  g_cli_import_context.resolutions = map;
  if (!g_import_cleanup_registered) {
    g_import_cleanup_registered = true;
    (void)atexit(free_cli_import_context);
  }
  return 0;
}

static int install_cli_manifest(anl_manifest *manifest) {
  g_manifest = manifest;
  g_cli_import_context.manifest = manifest;
  g_cli_import_context.resolutions = NULL;
  return ensure_resolution_map();
}

static anl_diag_code manifest_status_code(anl_status status) {
  if (status == ANL_ERR_FORMAT) return ANL_DIAG_FORMAT;
  if (status == ANL_ERR_IO) return ANL_DIAG_IO;
  if (status == ANL_ERR_OOM) return ANL_DIAG_OUT_OF_MEMORY;
  return ANL_DIAG_TYPE_INVALID;
}

static void print_manifest_diagnostic(FILE *stream, const char *manifest_path,
                                      const char *source, size_t length,
                                      const anl_diag *diag) {
  size_t line = 1;
  size_t column = 1;
  const size_t stop =
      diag->span.start < length ? diag->span.start : length;
  for (size_t i = 0; i < stop; ++i) {
    if (source[i] == '\n') {
      line += 1;
      column = 1;
    } else {
      column += 1;
    }
  }
  fprintf(stream, "%s [%s] at %s:%zu:%zu: %s\n",
          anl_diag_code_name(diag->code),
          diag->rule != NULL ? diag->rule : "-",
          manifest_path != NULL ? manifest_path : "", line, column,
          diag->message != NULL ? diag->message : "unknown error");
}

static void report_manifest_diags(const char *manifest_path,
                                  const char *source, size_t length,
                                  anl_diag_list *diags, anl_status status) {
  g_diag_file = manifest_path != NULL ? manifest_path : "";
  if (diags->len == 0) {
    anl_diag fallback;
    memset(&fallback, 0, sizeof fallback);
    fallback.code = manifest_status_code(status);
    fallback.rule = "MANIFEST";
    fallback.span.start = 0;
    fallback.span.end = 0;
    fallback.message = anl_status_name(status);
    if (g_json_diags) {
      print_diag_json(stderr, source, length, &fallback);
    } else {
      print_manifest_diagnostic(stderr, g_diag_file, source, length,
                                &fallback);
    }
    return;
  }
  for (size_t i = 0; i < diags->len; ++i) {
    anl_diag d = diags->items[i];
    if (g_json_diags) {
      print_diag_json(stderr, source, length, &d);
    } else {
      print_manifest_diagnostic(stderr, g_diag_file, source, length, &d);
    }
  }
}

static void manifest_msg_append(anl_buf *buf, const char *text) {
  if (text != NULL) {
    (void)anl_buf_append(buf, text, strlen(text));
  }
}

static int ensure_manifest_override(const char *override_path) {
  anl_arena_init(&g_manifest_arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  errno = 0;
  char *canonical = realpath(override_path, NULL);
  if (canonical == NULL) {
    int err = errno;
    anl_buf msg;
    anl_buf_init(&msg);
    manifest_msg_append(&msg, "cannot resolve manifest '");
    manifest_msg_append(&msg, override_path);
    manifest_msg_append(&msg, "': ");
    manifest_msg_append(&msg, strerror(err));
    anl_buf_append_byte(&msg, (unsigned char)'\0');
    report_cli_manifest_io(override_path,
                           msg.data != NULL ? (const char *)msg.data : NULL);
    anl_buf_free(&msg);
    anl_diag_list_free(&diags);
    return 1;
  }
  errno = 0;
  struct stat st;
  bool stat_ok = stat(canonical, &st) == 0;
  int stat_err = errno;
  if (!stat_ok || !S_ISREG(st.st_mode)) {
    anl_buf msg;
    anl_buf_init(&msg);
    if (!stat_ok) {
      manifest_msg_append(&msg, "cannot inspect manifest '");
      manifest_msg_append(&msg, override_path);
      manifest_msg_append(&msg, "': ");
      manifest_msg_append(&msg, strerror(stat_err));
    } else {
      manifest_msg_append(&msg, "manifest path '");
      manifest_msg_append(&msg, override_path);
      manifest_msg_append(
          &msg,
          "' is not a readable regular file (expected a regular file)");
    }
    anl_buf_append_byte(&msg, (unsigned char)'\0');
    report_cli_manifest_io(override_path,
                           msg.data != NULL ? (const char *)msg.data : NULL);
    anl_buf_free(&msg);
    free(canonical);
    anl_diag_list_free(&diags);
    return 1;
  }
  anl_buf source;
  anl_buf_init(&source);
  if (read_file(canonical, &source) != ANL_OK) {
    anl_buf msg;
    anl_buf_init(&msg);
    manifest_msg_append(&msg, "cannot read manifest '");
    manifest_msg_append(&msg, override_path);
    manifest_msg_append(&msg, "'");
    anl_buf_append_byte(&msg, (unsigned char)'\0');
    report_cli_manifest_io(override_path,
                           msg.data != NULL ? (const char *)msg.data : NULL);
    anl_buf_free(&msg);
    anl_buf_free(&source);
    free(canonical);
    anl_diag_list_free(&diags);
    return 1;
  }
  const char *src = source.data != NULL ? (const char *)source.data : "";
  g_diag_file = canonical;
  anl_manifest *manifest = NULL;
  anl_status status =
      anl_manifest_load(&g_manifest_arena, canonical, &manifest, &diags);
  int rc = 0;
  if (status != ANL_OK) {
    if (status == ANL_ERR_IO && diags.len > 0 &&
        diags.items[0].code == ANL_DIAG_IO) {
      report_cli_manifest_io(override_path, diags.items[0].message);
    } else {
      report_manifest_diags(canonical, src, source.len, &diags, status);
    }
    rc = 1;
  } else if (install_cli_manifest(manifest) != 0) {
    rc = 1;
  }
  anl_buf_free(&source);
  anl_diag_list_free(&diags);
  free(canonical);
  return rc;
}

static int ensure_entry_manifest(const char *entry,
                                 const char *manifest_override) {
  if (manifest_override != NULL) {
    return ensure_manifest_override(manifest_override);
  }
  if (entry == NULL || !path_has_suffix(entry, ".anl")) {
    return 0;
  }
  anl_arena_init(&g_manifest_arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  char *manifest_path = NULL;
  char *root_dir = NULL;
  anl_status status = anl_manifest_find_root(
      &g_manifest_arena, entry, &manifest_path, &root_dir, &diags);
  if (status != ANL_OK) {
    const char *path = manifest_path != NULL ? manifest_path : entry;
    report_manifest_diags(path, "", 0u, &diags, status);
    anl_diag_list_free(&diags);
    return 1;
  }
  if (manifest_path == NULL) {
    anl_diag_list_free(&diags);
    return 0;
  }
  anl_buf source;
  anl_buf_init(&source);
  struct stat mst;
  if (stat(manifest_path, &mst) == 0 && S_ISREG(mst.st_mode) &&
      mst.st_size >= 0 && (long long)mst.st_size <= 1048576LL) {
    (void)read_file(manifest_path, &source);
  }
  const char *src = source.data != NULL ? (const char *)source.data : "";
  g_diag_file = manifest_path;
  anl_manifest *manifest = NULL;
  status = anl_manifest_load(&g_manifest_arena, manifest_path, &manifest,
                             &diags);
  int rc = 0;
  if (status != ANL_OK) {
    report_manifest_diags(manifest_path, src, source.len, &diags, status);
    rc = 1;
  } else if (install_cli_manifest(manifest) != 0) {
    rc = 1;
  }
  anl_buf_free(&source);
  anl_diag_list_free(&diags);
  return rc;
}

static const char *cli_entry_path(int argc, char **argv) {
  if (argc < 3) {
    return NULL;
  }
  const char *cmd = argv[1];
  if (strcmp(cmd, "parse") == 0 || strcmp(cmd, "check") == 0 ||
      strcmp(cmd, "lower") == 0 || strcmp(cmd, "deps") == 0 ||
      strcmp(cmd, "manifest") == 0) {
    return argc == 3 ? argv[2] : NULL;
  }
  if (strcmp(cmd, "summary") == 0) {
    return (argc == 3 || argc == 4) ? argv[2] : NULL;
  }
  if (strcmp(cmd, "emit-llvm") == 0) {
    return (argc == 3 || argc == 4) ? argv[2] : NULL;
  }
  if (strcmp(cmd, "run") == 0 || strcmp(cmd, "native-run") == 0 ||
      strcmp(cmd, "run-native") == 0) {
    return argv[2];
  }
  if (strcmp(cmd, "anhi") == 0) {
    if (argc == 3 || argc == 4) return argv[2];
    if (argc == 5 && strcmp(argv[3], "-o") == 0) return argv[2];
    return NULL;
  }
  if (strcmp(cmd, "anh") == 0) {
    if (argc >= 3 && strcmp(argv[2], "--check") == 0) {
      return argc == 5 ? argv[4] : NULL;
    }
    if (argc >= 4 && strcmp(argv[2], "--native") == 0) {
      if (argc == 4) return argv[3];
      if (argc == 5 && strcmp(argv[4], "-o") == 0) return argv[3];
      if (argc == 5) return argv[3];
      if (argc == 6 && strcmp(argv[4], "-o") == 0) return argv[3];
      return NULL;
    }
    if (argc == 3 || argc == 4) return argv[2];
    if (argc == 5 && strcmp(argv[3], "-o") == 0) return argv[2];
    return NULL;
  }
  if (strcmp(cmd, "anlo") == 0) {
    for (int i = 2; i < argc; ++i) {
      if (strcmp(argv[i], "-o") == 0 || strcmp(argv[i], "--anh") == 0) {
        i += 1;
        continue;
      }
      if (argv[i][0] == '-') continue;
      return argv[i];
    }
    return NULL;
  }
  if (strcmp(cmd, "ffi-check") == 0 || strcmp(cmd, "ffi-run") == 0) {
    return (argc == 5 || argc == 6) ? argv[4] : NULL;
  }
  if (strcmp(cmd, "ffi-emit-llvm") == 0) {
    return (argc == 5 || argc == 6) ? argv[4] : NULL;
  }
  if (strcmp(cmd, "build") == 0) {
    for (int i = 2; i < argc; ++i) {
      if (strcmp(argv[i], "-o") == 0 || strcmp(argv[i], "--anh") == 0 ||
          strcmp(argv[i], "--repro-manifest") == 0) {
        i += 1;
        continue;
      }
      if (argv[i][0] == '-') continue;
      return argv[i];
    }
    return NULL;
  }
  return NULL;
}

static bool anh_collect_public_root_consts(
    anl_arena *arena, const char *raw_text, size_t raw_len,
    const anl_export_const_list *all, anl_export_const_list *out);

static anl_status load_core_source_ex(
    const char *path, anl_arena *arena, anl_buf *raw, anl_buf *lowered,
    anl_diag_list *diags, const char **out_text, size_t *out_len,
    const char **out_diag_text, size_t *out_diag_len,
    anl_export_const_list *consts_out) {
  anl_buf_init(raw);
  anl_buf_init(lowered);
  if (consts_out != NULL) {
    consts_out->items = NULL;
    consts_out->count = 0;
  }
  g_diag_file = path;
  g_map.count = 0; g_map.entries = NULL; g_map_src = NULL; g_map_src_len = 0;
  g_map_core = NULL; g_map_core_len = 0;
  g_exp_origins = NULL; g_exp_origin_count = 0;
  anl_status status = read_file(path, raw);
  if (status != ANL_OK) {
    return status;
  }
  const char *raw_text =
      raw->data != NULL ? (const char *)raw->data : "";
  if (path_has_suffix(path, ".anl")) {
    anl_buf expanded;
    anl_buf_init(&expanded);
    status = anl_anl_expand_file_mapped_ctx(arena, &g_cli_import_context,
                                             path, &expanded, &g_exp_origins,
                                             &g_exp_origin_count, diags);
    anl_anl_line_map lmap;
    lmap.entries = NULL;
    lmap.count = 0;
    const char *esrc = expanded.data != NULL ? (const char *)expanded.data : "";
    anl_export_const_list all_consts;
    all_consts.items = NULL;
    all_consts.count = 0;
    if (status == ANL_OK)
      status = anl_anl_lower_mapped_consts(
          arena, esrc, expanded.len, lowered, &lmap,
          consts_out != NULL ? &all_consts : NULL, diags);
    if (status == ANL_OK && consts_out != NULL) {
      if (!anh_collect_public_root_consts(arena, raw_text, raw->len,
                                          &all_consts, consts_out)) {
        status = ANL_ERR_FORMAT;
      }
    }
    if (status == ANL_OK) {
      char *copy = (char *)anl_arena_alloc(arena, expanded.len + 1u, 1);
      if (copy == NULL) status = ANL_ERR_OOM;
      else {
        memcpy(copy, esrc, expanded.len);
        copy[expanded.len] = '\0';
        g_map = lmap;
        g_map_src = copy;
        g_map_src_len = expanded.len;
        g_map_core = lowered->data != NULL ? (const char *)lowered->data : "";
        g_map_core_len = lowered->len;
      }
    }
    anl_buf_free(&expanded);
    if (status != ANL_OK) {
      *out_diag_text = raw_text;
      *out_diag_len = raw->len;
      return status;
    }
    *out_text = lowered->data != NULL ? (const char *)lowered->data : "";
    *out_len = lowered->len;
    *out_diag_text = *out_text;
    *out_diag_len = *out_len;
    return ANL_OK;
  }
  *out_text = raw_text;
  *out_len = raw->len;
  *out_diag_text = raw_text;
  *out_diag_len = raw->len;
  return ANL_OK;
}

static anl_status load_core_source(const char *path, anl_arena *arena,
                                  anl_buf *raw, anl_buf *lowered,
                                  anl_diag_list *diags, const char **out_text,
                                  size_t *out_len, const char **out_diag_text,
                                  size_t *out_diag_len) {
  return load_core_source_ex(path, arena, raw, lowered, diags, out_text,
                             out_len, out_diag_text, out_diag_len, NULL);
}

static int parse_file(const char *path, bool check_semantics) {
  if (check_semantics && verify_interfaces_once(path) != 0) return 1;
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diagnostics;
  anl_diag_list_init(&diagnostics);
  anl_buf raw;
  anl_buf lowered;
  const char *text = NULL;
  const char *diag_text = NULL;
  size_t text_len = 0;
  size_t diag_len = 0;
  anl_status status = load_core_source(path, &arena, &raw, &lowered,
                                      &diagnostics, &text, &text_len,
                                      &diag_text, &diag_len);
  if (status != ANL_OK) {
    report_diags(stderr, diag_text, diag_len, &diagnostics, "parse failed",
                 status);
    anl_buf_free(&raw);
    anl_buf_free(&lowered);
    anl_diag_list_free(&diagnostics);
    anl_arena_destroy(&arena);
    return 1;
  }
  anl_core_module module;
  status = anl_core_parse(&arena, text, text_len, &module, &diagnostics);
  int exit_code = 0;
  if (status != ANL_OK) {
    report_diags(stderr, diag_text, diag_len, &diagnostics, "parse failed",
                 status);
    exit_code = 1;
  } else if (check_semantics) {
    anl_checked_program *program = NULL;
    status = anl_core_check_program(&arena, &module, &diagnostics, &program);
    if (status == ANL_OK) {
      status = anl_core_validate(program, &diagnostics);
    }
    if (status != ANL_OK) {
      report_diags(stderr, diag_text, diag_len, &diagnostics, "check failed",
                   status);
      exit_code = 1;
    } else {
      fputs("check ok: ", stdout);
      if (module.id_len > 0) {
        fwrite(module.id, 1, module.id_len, stdout);
      }
      fputc('\n', stdout);
    }
  } else {
    fputs("parse ok: ", stdout);
    if (module.id_len > 0) {
      fwrite(module.id, 1, module.id_len, stdout);
    }
    fputc('\n', stdout);
  }
  anl_diag_list_free(&diagnostics);
  anl_buf_free(&raw);
  anl_buf_free(&lowered);
  anl_arena_destroy(&arena);
  return exit_code;
}

static int ffi_check_files(const char *abi_path, const char *binding_path,
                           const char *core_path, const char *anldep_path,
                           bool execute) {
  anl_buf abi_source;
  anl_buf binding_source;
  anl_buf core_source;
  anl_buf lowered;
  anl_buf anldep_source;
  anl_buf_init(&lowered);
  anl_buf_init(&abi_source);
  anl_buf_init(&binding_source);
  anl_buf_init(&core_source);
  anl_buf_init(&anldep_source);

  anl_status status = read_file(abi_path, &abi_source);
  if (status == ANL_OK) {
    status = read_file(binding_path, &binding_source);
  }
  if (status == ANL_OK) {
    status = read_file(core_path, &core_source);
  }
  if (status == ANL_OK && anldep_path != NULL) {
    status = read_file(anldep_path, &anldep_source);
  }
  if (status != ANL_OK) {
    fprintf(stderr, "anlangc: cannot read input: %s\n", anl_status_name(status));
    anl_buf_free(&abi_source);
    anl_buf_free(&binding_source);
    anl_buf_free(&core_source);
    anl_buf_free(&anldep_source);
    return 1;
  }

  const char *abi_text =
      abi_source.data != NULL ? (const char *)abi_source.data : "";
  const char *binding_text =
      binding_source.data != NULL ? (const char *)binding_source.data : "";
  const char *core_text =
      core_source.data != NULL ? (const char *)core_source.data : "";
  const char *anldep_text =
      anldep_source.data != NULL ? (const char *)anldep_source.data : "";

  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diagnostics;
  anl_diag_list_init(&diagnostics);
  anl_ffi_target *target = NULL;
  anl_ffi_env *env = NULL;
  anl_core_module module;
  anl_checked_program *program = NULL;

  status = anl_ffi_target_parse(&arena, abi_text, abi_source.len, &target,
                               &diagnostics);
  if (status == ANL_OK) {
    status = anl_ffi_env_create(&arena, target, &env, &diagnostics);
  }
  if (status == ANL_OK && anldep_path != NULL) {
    status = anl_anldep_apply(&arena, env, anldep_text, anldep_source.len, &diagnostics);
  }
  if (status == ANL_OK) {
    status = anl_ffi_binding_parse(&arena, env, binding_text,
                                  binding_source.len, &diagnostics);
  }
  if (status == ANL_OK && path_has_suffix(core_path, ".anl")) {
    anl_buf expanded;
    anl_buf_init(&expanded);
    status = anl_anl_expand_file_ctx(&arena, &g_cli_import_context, core_path,
                                     &expanded, &diagnostics);
    if (status == ANL_OK)
      status = anl_anl_lower_ffi(&arena, env,
                                expanded.data != NULL ? (const char *)expanded.data : "",
                                expanded.len, &lowered, &diagnostics);
    anl_buf_free(&expanded);
    if (status == ANL_OK) {
      core_text = lowered.data != NULL ? (const char *)lowered.data : "";
      core_source.len = lowered.len;
    }
  }
  if (status == ANL_OK) {
    status = anl_core_parse(&arena, core_text, core_source.len, &module,
                           &diagnostics);
  }
  if (status == ANL_OK) {
    status = anl_core_check_program_ffi(&arena, &module, env, &diagnostics,
                                       &program);
  }
  if (status == ANL_OK) {
    status = anl_core_validate(program, &diagnostics);
  }

  int exit_code = 0;
  if (status != ANL_OK) {
    exit_code = 1;
    if (diagnostics.len == 0) {
      fprintf(stderr, "anlangc: ffi check failed: %s\n",
              anl_status_name(status));
    } else {
      for (size_t i = 0; i < diagnostics.len; ++i) {
        print_diagnostic(stderr, core_text, core_source.len,
                         &diagnostics.items[i]);
      }
    }
  } else if (execute) {
    anl_arena runtime_arena;
    anl_arena_init(&runtime_arena, 0);
    anl_eval_value *value = NULL;
    status = anl_core_eval(program, "main", 4, &runtime_arena, &value,
                          &diagnostics);
    if (status != ANL_OK) {
      const char *trap = anl_eval_last_trap_message();
      if (trap != NULL) {
        fprintf(stderr, "%s\n", trap);
        exit_code = anl_eval_last_trap_exit_code();
      } else if (diagnostics.len == 0) {
        exit_code = 1;
        fprintf(stderr, "anlangc: run failed: %s\n", anl_status_name(status));
      } else {
        exit_code = 1;
        for (size_t i = 0; i < diagnostics.len; ++i) {
          print_diagnostic(stderr, core_text, core_source.len,
                           &diagnostics.items[i]);
        }
      }
    } else if (anl_eval_value_is_unit(value)) {
      puts("unit");
    } else {
      bool b = false;
      int64_t sv = 0;
      uint64_t u64v = 0;
      double f64v = 0.0;
      if (anl_eval_value_as_bool(value, &b)) {
        puts(b ? "true" : "false");
      } else if (anl_eval_value_as_i64(value, &sv)) {
        printf("%lld\n", (long long)sv);
      } else if (anl_eval_value_as_u64(value, &u64v)) {
        printf("%llu\n", (unsigned long long)u64v);
      } else if (anl_eval_value_as_f64(value, &f64v)) {
        printf("%g\n", f64v);
      } else {
        puts("<value>");
      }
    }
    anl_arena_destroy(&runtime_arena);
  } else {
    fputs("ffi check ok: ", stdout);
    if (module.id_len > 0) {
      fwrite(module.id, 1, module.id_len, stdout);
    }
    fputc('\n', stdout);
  }

  anl_diag_list_free(&diagnostics);
  anl_arena_destroy(&arena);
  anl_buf_free(&abi_source);
  anl_buf_free(&binding_source);
  anl_buf_free(&core_source);
  anl_buf_free(&lowered);
  anl_buf_free(&anldep_source);
  return exit_code;
}

static int emit_llvm_file(const char *path, const char *out_path, bool debug,
                          const char *cpu);
static void dry_run_print_argv(char *const argv[]);

static int run_process(char *const argv[]) {
  if (g_dry_run) {
    dry_run_print_argv(argv);
    return 0;
  }
#ifdef _WIN32
  errno = 0;
  int rc = anl_win_spawnvp(argv);
  if (rc < 0) {
    fprintf(stderr, "anlangc: spawn '%s' failed: %s\n", argv[0],
            strerror(errno));
    return 127;
  }
  return rc;
#else
  pid_t pid = fork();
  if (pid < 0) {
    fprintf(stderr, "anlangc: fork failed: %s\n", strerror(errno));
    return 1;
  }
  if (pid == 0) {
    execvp(argv[0], argv);
    fprintf(stderr, "anlangc: exec '%s' failed: %s\n", argv[0], strerror(errno));
    _exit(127);
  }
  int status = 0;
  if (waitpid(pid, &status, 0) < 0) {
    fprintf(stderr, "anlangc: waitpid failed: %s\n", strerror(errno));
    return 1;
  }
  if (WIFEXITED(status)) return WEXITSTATUS(status);
  if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
  return 1;
#endif
}

static bool parse_target_name(const char *value, anl_llvm_target *out) {
  if (value == NULL || value[0] == '\0') return false;
  if (strcmp(value, "host") == 0) {
    *out = anl_llvm_host_target();
    return true;
  }
  if (strcmp(value, "linux") == 0 ||
      strcmp(value, "x86_64-pc-linux-gnu") == 0) {
    *out = ANL_LLVM_TARGET_LINUX;
    return true;
  }
  if (strcmp(value, "windows") == 0 || strcmp(value, "windows-gnu") == 0 ||
      strcmp(value, "x86_64-pc-windows-gnu") == 0 ||
      strcmp(value, "x86_64-w64-windows-gnu") == 0) {
    *out = ANL_LLVM_TARGET_WINDOWS_GNU;
    return true;
  }
  return false;
}

static const char *clang_command(void) {
  const char *env = getenv("ANLANG_CLANG");
  if (env != NULL && env[0] != '\0') return env;
  return "clang";
}

static void append_clang_target(char **argv, int *ai) {
  if (g_target == ANL_LLVM_TARGET_WINDOWS_GNU) {
    argv[(*ai)++] = "--target=x86_64-pc-windows-gnu";
  }
}

static void dry_run_print_arg(const char *arg) {
  bool simple = arg != NULL && arg[0] != '\0';
  if (simple) {
    for (const char *p = arg; *p != '\0'; ++p) {
      char c = *p;
      bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                (c >= '0' && c <= '9') ||
                strchr("_-./:=+,@", c) != NULL;
      if (!ok) {
        simple = false;
        break;
      }
    }
  }
  if (simple) {
    fputs(arg, stdout);
    return;
  }
  fputc('\'', stdout);
  for (const char *p = arg != NULL ? arg : ""; *p != '\0'; ++p) {
    if (*p == '\'') {
      fputs("'\\''", stdout);
    } else {
      fputc(*p, stdout);
    }
  }
  fputc('\'', stdout);
}

static void dry_run_print_argv(char *const argv[]) {
  fputs("dry-run:", stdout);
  for (size_t i = 0; argv != NULL && argv[i] != NULL; ++i) {
    fputc(' ', stdout);
    dry_run_print_arg(argv[i]);
  }
  fputc('\n', stdout);
  fflush(stdout);
}

#ifndef _WIN32
static bool command_on_path(const char *cmd) {
  if (cmd == NULL || cmd[0] == '\0') return false;
  if (strchr(cmd, '/') != NULL
#ifdef _WIN32
      || strchr(cmd, '\\') != NULL
#endif
  ) {
    return access(cmd, X_OK) == 0;
  }
  const char *path = getenv("PATH");
  if (path == NULL) return false;
  const size_t cmd_len = strlen(cmd);
  const char *p = path;
  while (*p != '\0') {
#ifdef _WIN32
    const char *end = strchr(p, ';');
    const char sep = ';';
#else
    const char *end = strchr(p, ':');
    const char sep = ':';
#endif
    const size_t seg_len = end != NULL ? (size_t)(end - p) : strlen(p);
    if (seg_len > 0u && seg_len + 1u + cmd_len + 1u < 4096u) {
      char cand[4096];
      memcpy(cand, p, seg_len);
      cand[seg_len] = '/';
      memcpy(cand + seg_len + 1u, cmd, cmd_len + 1u);
      if (access(cand, X_OK) == 0) return true;
    }
    if (end == NULL) break;
    p = end + 1;
    (void)sep;
  }
  return false;
}
#endif

static const char *win_linker_command(void) {
  const char *env = getenv("ANLANG_MINGW_GCC");
  if (env != NULL && env[0] != '\0') return env;
#ifdef _WIN32
  return "gcc";
#else
  static const char *const candidates[] = {
      "x86_64-w64-mingw32-gcc",
      "x86_64-w64-mingw32-gcc-16-posix",
      "x86_64-w64-mingw32-gcc-posix",
      "x86_64-w64-mingw32-gcc-8.1.0",
  };
  for (size_t i = 0; i < sizeof(candidates) / sizeof(candidates[0]); ++i) {
    if (command_on_path(candidates[i])) return candidates[i];
  }
  return candidates[0];
#endif
}

static const char *ar_command(void) {
  if (g_target == ANL_LLVM_TARGET_WINDOWS_GNU) {
    const char *env = getenv("ANLANG_MINGW_AR");
    if (env != NULL && env[0] != '\0') return env;
#ifndef _WIN32
    static const char *const candidates[] = {
        "x86_64-w64-mingw32-ar",
        "x86_64-w64-mingw32-ar-posix",
    };
    for (size_t i = 0; i < sizeof(candidates) / sizeof(candidates[0]); ++i) {
      if (command_on_path(candidates[i])) return candidates[i];
    }
    return candidates[0];
#else
    return "ar";
#endif
  }
  return "ar";
}

static bool runtime_shared_path(char *buf, size_t n) {
  const char *env = getenv("ANLANG_RUNTIME_SHARED");
  if (env != NULL && env[0] != '\0') {
    if (access(env, R_OK) == 0) {
      snprintf(buf, n, "%s", env);
      return true;
    }
  }
#ifndef _WIN32
  ssize_t len = readlink("/proc/self/exe", buf, n - 1u);
  if (len > 0) {
    buf[len] = '\0';
    char *slash = strrchr(buf, '/');
    if (slash) {
      snprintf(slash + 1, n - (size_t)(slash + 1 - buf),
               "libanlangrt.so.1");
      if (access(buf, R_OK) == 0) return true;
    }
  }
#endif
  if (access("build/libanlangrt.so.1", R_OK) == 0) {
    snprintf(buf, n, "build/libanlangrt.so.1");
    return true;
  }
  return false;
}

static bool runtime_shared_dir(char *buf, size_t n) {
  char path[2048];
  if (!runtime_shared_path(path, sizeof path)) return false;
  char *slash = strrchr(path, '/');
  if (slash == NULL) {
    snprintf(buf, n, ".");
    return true;
  }
  size_t len = slash == path ? 1u : (size_t)(slash - path);
  if (len + 1u >= n) return false;
  memcpy(buf, path, len);
  buf[len] = '\0';
  return true;
}

static bool runtime_archive_path(char *buf, size_t n) {
  const char *env = getenv("ANLANG_RUNTIME_ARCHIVE");
  if (env != NULL && env[0] != '\0' && access(env, R_OK) == 0) {
    snprintf(buf, n, "%s", env);
    return true;
  }
#ifndef _WIN32
  if (g_target == ANL_LLVM_TARGET_LINUX) {
#endif
    ssize_t len = readlink("/proc/self/exe", buf, n - 1u);
    if (len > 0) {
      buf[len] = '\0';
      char *slash = strrchr(buf, '/');
      if (slash) {
        snprintf(slash + 1, n - (size_t)(slash + 1 - buf), "libanlangrt.a");
        if (access(buf, R_OK) == 0) return true;
      }
    }
#ifndef _WIN32
  }
#endif
  if (g_target == ANL_LLVM_TARGET_WINDOWS_GNU) {
    if (access("build-win/libanlangrt.a", R_OK) == 0) {
      snprintf(buf, n, "build-win/libanlangrt.a");
      return true;
    }
#ifdef _WIN32
    if (access("build/libanlangrt.a", R_OK) == 0) {
      snprintf(buf, n, "build/libanlangrt.a");
      return true;
    }
#endif
    return false;
  }
  if (access("build/libanlangrt.a", R_OK) == 0) {
    snprintf(buf, n, "build/libanlangrt.a");
    return true;
  }
  return false;
}

typedef enum {
  BUILD_KIND_EXE = 0,
  BUILD_KIND_SHARED = 1,
  BUILD_KIND_STATIC = 2,
  BUILD_KIND_ANL_SHARED = 3,
} build_kind;

typedef struct build_native_lib {
  char *anh_path;
  char *bin_path;
  char *module_id;
  char *abi_symbol;
  bool dynamic;
  char anh_sha[65];
  char bin_sha[65];
} build_native_lib;

typedef struct build_native_lib_list {
  build_native_lib *items;
  size_t len;
  size_t cap;
} build_native_lib_list;

static void build_native_lib_list_free(build_native_lib_list *l);
static int build_collect_native_libs(const char *input,
                                     build_native_lib_list *out);
static int anl_library_emit(const char *input, const char *out_path,
                            const char *final_output, const char *anh_path,
                            bool debug, const char *cpu, bool shared);

static int emit_llvm_file_ex(const char *path, const char *out_path,
                             bool debug, const char *cpu,
                             const anl_llvm_native_config *native);

static const char *build_kind_name(build_kind kind) {
  switch (kind) {
  case BUILD_KIND_SHARED: return "shared";
  case BUILD_KIND_STATIC: return "static";
  case BUILD_KIND_ANL_SHARED: return "anl-shared";
  default: return "exe";
  }
}

static const char *const *build_abi_symbols_alloc(
    const build_native_lib_list *libs, size_t *out_count) {
  if (out_count != NULL) *out_count = 0u;
  if (libs == NULL || libs->len == 0u) return NULL;
  const char **items =
      (const char **)malloc(libs->len * sizeof(const char *));
  if (items == NULL) return NULL;
  size_t n = 0;
  for (size_t i = 0; i < libs->len; ++i) {
    if (libs->items[i].abi_symbol != NULL) {
      items[n++] = libs->items[i].abi_symbol;
    }
  }
  if (n == 0u) {
    free(items);
    return NULL;
  }
  if (out_count != NULL) *out_count = n;
  return (const char *const *)items;
}

static int run_process_stdin(char *const argv[], const char *stdin_path) {
  if (g_dry_run) {
    dry_run_print_argv(argv);
    return 0;
  }
#ifdef _WIN32
  int saved = _dup(0);
  if (saved < 0) {
    fprintf(stderr, "anlangc: cannot duplicate stdin: %s\n", strerror(errno));
    return 1;
  }
  int fd = _open(stdin_path, _O_RDONLY | _O_BINARY);
  if (fd < 0) {
    fprintf(stderr, "anlangc: cannot open '%s': %s\n", stdin_path,
            strerror(errno));
    _close(saved);
    return 127;
  }
  if (_dup2(fd, 0) < 0) {
    fprintf(stderr, "anlangc: dup2 failed: %s\n", strerror(errno));
    _close(fd);
    _close(saved);
    return 127;
  }
  _close(fd);
  errno = 0;
  int rc = anl_win_spawnvp(argv);
  if (rc < 0) {
    fprintf(stderr, "anlangc: spawn '%s' failed: %s\n", argv[0],
            strerror(errno));
    rc = 127;
  }
  (void)_dup2(saved, 0);
  _close(saved);
  return rc;
#else
  pid_t pid = fork();
  if (pid < 0) {
    fprintf(stderr, "anlangc: fork failed: %s\n", strerror(errno));
    return 1;
  }
  if (pid == 0) {
    int fd = open(stdin_path, O_RDONLY);
    if (fd < 0) {
      fprintf(stderr, "anlangc: cannot open '%s': %s\n", stdin_path,
              strerror(errno));
      _exit(127);
    }
    if (dup2(fd, STDIN_FILENO) < 0) {
      fprintf(stderr, "anlangc: dup2 failed: %s\n", strerror(errno));
      _exit(127);
    }
    close(fd);
    execvp(argv[0], argv);
    fprintf(stderr, "anlangc: exec '%s' failed: %s\n", argv[0], strerror(errno));
    _exit(127);
  }
  int status = 0;
  if (waitpid(pid, &status, 0) < 0) {
    fprintf(stderr, "anlangc: waitpid failed: %s\n", strerror(errno));
    return 1;
  }
  if (WIFEXITED(status)) return WEXITSTATUS(status);
  if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
  return 1;
#endif
}

/* --- atomic artifacts and concurrent build safety ---------------------- */

static bool anl_temp_dir_create(char *buf, size_t cap, const char *tag) {
  const char *tmp = getenv("TMPDIR");
  if (tmp == NULL || tmp[0] == '\0') tmp = "/tmp";
  int n = snprintf(buf, cap, "%s/anlangc-%s-XXXXXX", tmp,
                   tag != NULL ? tag : "tmp");
  if (n <= 0 || (size_t)n >= cap) return false;
  return mkdtemp(buf) != NULL;
}

static char *anl_create_temp_beside(const char *path, int *out_fd) {
  const char *slash = strrchr(path, '/');
#ifdef _WIN32
  const char *bslash = strrchr(path, '\\');
  if (bslash != NULL && (slash == NULL || bslash > slash)) slash = bslash;
#endif
  const size_t dir_len =
      slash != NULL ? (size_t)(slash - path) + 1u : 0u;
  static const char suffix[] = ".anlangc-tmp-XXXXXX";
  const size_t total = dir_len + sizeof suffix;
  char *tmpl = (char *)malloc(total);
  if (tmpl == NULL) return NULL;
  if (dir_len > 0u) memcpy(tmpl, path, dir_len);
  memcpy(tmpl + dir_len, suffix, sizeof suffix);
  int fd = mkstemp(tmpl);
  if (fd < 0) {
    free(tmpl);
    return NULL;
  }
  if (out_fd != NULL) {
    *out_fd = fd;
  } else {
    close(fd);
  }
  return tmpl;
}

static bool anl_replace_path(const char *tmp, const char *dst) {
#ifdef _WIN32
  (void)remove(dst);
#endif
  return rename(tmp, dst) == 0;
}

static bool anl_write_file_atomic(const char *path, const void *data,
                                  size_t len) {
  int fd = -1;
  char *tmpl = anl_create_temp_beside(path, &fd);
  if (tmpl == NULL) return false;
  FILE *f = fdopen(fd, "wb");
  bool ok = f != NULL;
  if (f != NULL) {
    if (len > 0u && fwrite(data, 1, len, f) != len) ok = false;
    if (fclose(f) != 0) ok = false;
  } else {
    close(fd);
  }
  if (!ok || !anl_replace_path(tmpl, path)) {
    unlink(tmpl);
    free(tmpl);
    return false;
  }
  free(tmpl);
  return true;
}

static void anl_copy_cstr(char *out, size_t cap, const char *src) {
  if (cap == 0u) return;
  size_t n = strlen(src);
  if (n >= cap) n = cap - 1u;
  memcpy(out, src, n);
  out[n] = '\0';
}

static void anl_canonical_output_key(const char *output, char *out,
                                     size_t cap) {
  char *rp = realpath(output, NULL);
  if (rp != NULL) {
    anl_copy_cstr(out, cap, rp);
    free(rp);
    return;
  }
  const char *slash = strrchr(output, '/');
  char dirbuf[4096];
  const char *dir = NULL;
  const char *base = output;
  if (slash != NULL) {
    size_t dl = (size_t)(slash - output);
    if (dl == 0u) {
      snprintf(dirbuf, sizeof dirbuf, "/");
    } else {
      if (dl >= sizeof dirbuf) dl = sizeof dirbuf - 1u;
      memcpy(dirbuf, output, dl);
      dirbuf[dl] = '\0';
    }
    char *dr = realpath(dirbuf, NULL);
    if (dr != NULL) {
      size_t rl = strlen(dr);
      if (rl < sizeof dirbuf) {
        memcpy(dirbuf, dr, rl + 1u);
        dir = dirbuf;
      }
      free(dr);
    }
    base = slash + 1;
  } else if (getcwd(dirbuf, sizeof dirbuf) != NULL) {
    dir = dirbuf;
  }
  if (dir != NULL) {
    size_t dl = strlen(dir), bl = strlen(base);
    if (dl + 1u + bl < cap) {
      memcpy(out, dir, dl);
      out[dl] = '/';
      memcpy(out + dl + 1u, base, bl + 1u);
      return;
    }
  }
  anl_copy_cstr(out, cap, output);
}

#ifndef _WIN32
static int anl_acquire_output_lock(const char *output) {
  char key[4096];
  anl_canonical_output_key(output, key, sizeof key);
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  anl_sha256_update(&ctx, (const uint8_t *)key, strlen(key));
  char hex[65];
  anl_sha256_final_hex(&ctx, hex);
  const char *tmpdir = getenv("TMPDIR");
  if (tmpdir == NULL || tmpdir[0] == '\0') tmpdir = "/tmp";
  char lock_path[512];
  int n = snprintf(lock_path, sizeof lock_path, "%s/anlangc-build-%s.lock",
                   tmpdir, hex);
  if (n <= 0 || (size_t)n >= sizeof lock_path) return -1;
  int fd = open(lock_path, O_CREAT | O_RDWR, 0600);
  if (fd < 0 && strcmp(tmpdir, "/tmp") != 0) {
    n = snprintf(lock_path, sizeof lock_path, "/tmp/anlangc-build-%s.lock",
                 hex);
    if (n > 0 && (size_t)n < sizeof lock_path) {
      fd = open(lock_path, O_CREAT | O_RDWR, 0600);
    }
  }
  if (fd < 0) return -1;
  while (flock(fd, LOCK_EX) != 0) {
    if (errno == EINTR) continue;
    close(fd);
    return -1;
  }
  return fd;
}
#else
static int anl_acquire_output_lock(const char *output) {
  (void)output;
  return -1;
}
#endif

static int build_static_archive(const char *input, const char *output,
                                bool debug, const char *cpu,
                                const build_native_lib_list *libs) {
  char dir_tmpl[1024];
  if (!anl_temp_dir_create(dir_tmpl, sizeof dir_tmpl, "static")) {
    fprintf(stderr, "anlangc: cannot create temporary directory: %s\n",
            strerror(errno));
    return 1;
  }
  char *dir = dir_tmpl;
  char ir_path[1200];
  char obj_path[1200];
  char mri_path[1200];
  snprintf(ir_path, sizeof ir_path, "%s/module.ll", dir);
  snprintf(obj_path, sizeof obj_path, "%s/module.o", dir);
  snprintf(mri_path, sizeof mri_path, "%s/link.mri", dir);
  anl_llvm_native_config ncfg;
  memset(&ncfg, 0, sizeof ncfg);
  ncfg.shared_runtime = libs != NULL && libs->len > 0u;
  size_t abi_symbol_count = 0u;
  const char *const *abi_symbols =
      build_abi_symbols_alloc(libs, &abi_symbol_count);
  if (libs != NULL && libs->len > 0u && abi_symbols == NULL) {
    fprintf(stderr, "anlangc: out of memory\n");
    unlink(ir_path);
    unlink(obj_path);
    unlink(mri_path);
    rmdir(dir);
    return 1;
  }
  ncfg.abi_symbols = abi_symbols;
  ncfg.abi_symbol_count = abi_symbol_count;
  ncfg.abi_define = false;
  const anl_llvm_native_config *nptr = ncfg.shared_runtime ? &ncfg : NULL;
  int rc = emit_llvm_file_ex(input, ir_path, debug, cpu, nptr);
  if (rc == 0) {
    char *argv[24];
    int ai = 0;
    char march[64];
    argv[ai++] = (char *)clang_command();
    argv[ai++] = debug ? "-O0" : "-O2";
    if (debug) argv[ai++] = "-g";
    append_clang_target(argv, &ai);
    if (cpu != NULL && strcmp(cpu, "baseline") != 0) {
      snprintf(march, sizeof march, "-march=%s", cpu);
      argv[ai++] = march;
    }
    argv[ai++] = "-c";
    argv[ai++] = "-x";
    argv[ai++] = "ir";
    argv[ai++] = ir_path;
    argv[ai++] = "-o";
    argv[ai++] = obj_path;
    argv[ai] = NULL;
    rc = run_process(argv);
  }
  if (rc == 0) {
    char runtime[1024];
    bool have_runtime = runtime_archive_path(runtime, sizeof runtime);
    if (!have_runtime) {
      fprintf(stderr,
              "anlangc: warning: libanlangrt.a not found; static library %s "
              "will not include AnLang runtime objects\n",
              output);
    }
    FILE *f = fopen(mri_path, "wb");
    if (f == NULL) {
      fprintf(stderr, "anlangc: cannot write MRI script: %s\n", strerror(errno));
      rc = 1;
    } else {
      fprintf(f, "CREATE %s\n", output);
      fprintf(f, "ADDMOD %s\n", obj_path);
      if (libs != NULL) {
        for (size_t i = 0; i < libs->len; ++i) {
          if (path_has_suffix(libs->items[i].bin_path, ".anlo")) {
            fprintf(f, "ADDMOD %s\n", libs->items[i].bin_path);
          } else {
            fprintf(f, "ADDLIB %s\n", libs->items[i].bin_path);
          }
        }
      }
      if (have_runtime) fprintf(f, "ADDLIB %s\n", runtime);
      fprintf(f, "SAVE\nEND\n");
      if (fclose(f) != 0) {
        fprintf(stderr, "anlangc: cannot write MRI script: %s\n", strerror(errno));
        rc = 1;
      }
    }
    if (rc == 0) {
      unlink(output);
      char *argv[5];
      argv[0] = (char *)ar_command();
      argv[1] = "-M";
      argv[2] = NULL;
      rc = run_process_stdin(argv, mri_path);
    }
  }
  unlink(ir_path);
  unlink(obj_path);
  unlink(mri_path);
  rmdir(dir);
  free((void *)abi_symbols);
  return rc;
}

static bool stage_anla_for_link(const char *src, const char *dir,
                                size_t index, char *out, size_t cap) {
  anl_buf raw;
  anl_buf_init(&raw);
  if (read_file(src, &raw) != ANL_OK || raw.len == 0u) {
    anl_buf_free(&raw);
    return false;
  }
  int n = snprintf(out, cap, "%s/link-%zu.a", dir, index);
  if (n <= 0 || (size_t)n >= cap) {
    anl_buf_free(&raw);
    return false;
  }
  FILE *f = fopen(out, "wb");
  if (f == NULL) {
    anl_buf_free(&raw);
    return false;
  }
  bool ok = fwrite(raw.data, 1u, raw.len, f) == raw.len;
  if (fclose(f) != 0) ok = false;
  anl_buf_free(&raw);
  if (!ok) {
    unlink(out);
    return false;
  }
  char *argv[4];
  argv[0] = (char *)ar_command();
  argv[1] = "s";
  argv[2] = out;
  argv[3] = NULL;
  if (run_process(argv) != 0) {
    unlink(out);
    return false;
  }
  return true;
}

static int build_native_file_direct(const char *input, const char *output,
                                    bool debug, const char *cpu,
                                    build_kind kind,
                                    const build_native_lib_list *libs,
                                    const char *anh_out,
                                    const char *final_output) {
  if (kind == BUILD_KIND_STATIC) {
    return build_static_archive(input, output, debug, cpu, libs);
  }
  if (kind == BUILD_KIND_ANL_SHARED) {
    return anl_library_emit(input, output, final_output, anh_out, debug, cpu,
                            true);
  }
  char ir_dir[1024];
  char tmpl[1200];
  char obj_path[1200];
  char staged[160][1024];
  size_t staged_count = 0;
  obj_path[0] = '\0';
  if (!anl_temp_dir_create(ir_dir, sizeof ir_dir, "ir")) {
    fprintf(stderr, "anlangc: cannot create temporary IR directory: %s\n",
            strerror(errno));
    return 1;
  }
  snprintf(tmpl, sizeof tmpl, "%s/module.ll", ir_dir);
  anl_llvm_native_config ncfg;
  memset(&ncfg, 0, sizeof ncfg);
  ncfg.shared_runtime = libs != NULL && libs->len > 0u;
  size_t abi_symbol_count = 0u;
  const char *const *abi_symbols =
      build_abi_symbols_alloc(libs, &abi_symbol_count);
  if (libs != NULL && libs->len > 0u && abi_symbols == NULL) {
    fprintf(stderr, "anlangc: out of memory\n");
    unlink(tmpl);
    rmdir(ir_dir);
    return 1;
  }
  ncfg.abi_symbols = abi_symbols;
  ncfg.abi_symbol_count = abi_symbol_count;
  ncfg.abi_define = false;
  const anl_llvm_native_config *nptr = ncfg.shared_runtime ? &ncfg : NULL;
  int rc = emit_llvm_file_ex(input, tmpl, debug, cpu, nptr);
  if (rc == 0 && g_target == ANL_LLVM_TARGET_WINDOWS_GNU) {
    snprintf(obj_path, sizeof obj_path, "%s/module.o", ir_dir);
    char *argv[64];
    int ai = 0;
    char march[64];
    argv[ai++] = (char *)clang_command();
    argv[ai++] = debug ? "-O0" : "-O2";
    if (debug) argv[ai++] = "-g";
    if (kind == BUILD_KIND_SHARED) argv[ai++] = "-fPIC";
    append_clang_target(argv, &ai);
    if (cpu != NULL && strcmp(cpu, "baseline") != 0) {
      snprintf(march, sizeof march, "-march=%s", cpu);
      argv[ai++] = march;
    }
    argv[ai++] = "-c";
    argv[ai++] = "-x";
    argv[ai++] = "ir";
    argv[ai++] = tmpl;
    argv[ai++] = "-o";
    argv[ai++] = obj_path;
    argv[ai] = NULL;
    rc = run_process(argv);
    if (rc == 0) {
      char *largv[160];
      int li = 0;
      char lib[1024];
      largv[li++] = (char *)win_linker_command();
      if (kind == BUILD_KIND_SHARED) {
        largv[li++] = "-shared";
      } else {
        largv[li++] = "-static";
      }
      largv[li++] = "-o";
      largv[li++] = (char *)output;
      largv[li++] = obj_path;
      if (runtime_archive_path(lib, sizeof lib)) {
        largv[li++] = lib;
      }
      if (libs != NULL) {
        for (size_t i = 0; i < libs->len && li < 150; ++i) {
          const char *lp = libs->items[i].bin_path;
          if (path_has_suffix(lp, ".anla") && staged_count < 160u) {
            if (!stage_anla_for_link(lp, ir_dir, staged_count,
                                     staged[staged_count],
                                     sizeof staged[staged_count])) {
              rc = 1;
              break;
            }
            lp = staged[staged_count++];
          }
          largv[li++] = (char *)lp;
        }
      }
      largv[li++] = "-lws2_32";
      largv[li++] = "-ladvapi32";
      largv[li++] = "-lz";
      largv[li++] = "-lm";
      largv[li++] = "-lpthread";
      largv[li] = NULL;
      rc = run_process(largv);
    }
    unlink(obj_path);
  } else if (rc == 0) {
    char *argv[192];
    int ai = 0;
    char lib[1024];
    char march[64];
    bool has_dynamic = false;
    if (libs != NULL) {
      for (size_t i = 0; i < libs->len; ++i) {
        if (libs->items[i].dynamic) has_dynamic = true;
      }
    }
    argv[ai++] = (char *)clang_command();
    argv[ai++] = debug ? "-O0" : "-O2";
    if (debug) argv[ai++] = "-g";
    if (kind == BUILD_KIND_SHARED) {
      argv[ai++] = "-shared";
      argv[ai++] = "-fPIC";
    }
    if (has_dynamic) {
      argv[ai++] = "-Wl,--export-dynamic";
      argv[ai++] = "-Wl,-rpath,$ORIGIN";
    }
    argv[ai++] = "-Wl,--as-needed";
    if (cpu != NULL && strcmp(cpu, "baseline") != 0) {
      snprintf(march, sizeof march, "-march=%s", cpu);
      argv[ai++] = march;
    }
    argv[ai++] = "-x";
    argv[ai++] = "ir";
    argv[ai++] = tmpl;
    bool have_runtime = runtime_archive_path(lib, sizeof(lib));
    if (have_runtime || (libs != NULL && libs->len > 0u)) {
      argv[ai++] = "-x";
      argv[ai++] = "none";
    }
    if (have_runtime) {
      if (has_dynamic) {
        argv[ai++] = "-Wl,--whole-archive";
        argv[ai++] = lib;
        argv[ai++] = "-Wl,--no-whole-archive";
      } else {
        argv[ai++] = lib;
      }
    }
    char rt_so[2048];
    char rt_dir[2048];
    char rt_l[2100];
    char rt_rpath_link[2100];
    if (runtime_shared_path(rt_so, sizeof rt_so) &&
        runtime_shared_dir(rt_dir, sizeof rt_dir) && ai < 170) {
      snprintf(rt_l, sizeof rt_l, "-L%s", rt_dir);
      snprintf(rt_rpath_link, sizeof rt_rpath_link, "-Wl,-rpath-link,%s",
               rt_dir);
      argv[ai++] = rt_l;
      argv[ai++] = rt_rpath_link;
    }
    if (libs != NULL) {
      for (size_t i = 0; i < libs->len && ai < 180; ++i) {
        const char *lp = libs->items[i].bin_path;
        if (path_has_suffix(lp, ".anla") && staged_count < 160u) {
          if (!stage_anla_for_link(lp, ir_dir, staged_count,
                                   staged[staged_count],
                                   sizeof staged[staged_count])) {
            rc = 1;
            break;
          }
          lp = staged[staged_count++];
        }
        argv[ai++] = (char *)lp;
      }
    }
    argv[ai++] = "-lz";
    argv[ai++] = "-ldl";
    argv[ai++] = "-lm";
    argv[ai++] = "-lpthread";
    argv[ai++] = "-o";
    argv[ai++] = (char *)output;
    argv[ai] = NULL;
    if (rc == 0) rc = run_process(argv);
  }
  for (size_t si = 0; si < staged_count; ++si) unlink(staged[si]);
  unlink(tmpl);
  if (obj_path[0] != '\0') unlink(obj_path);
  rmdir(ir_dir);
  free((void *)abi_symbols);
  return rc;
}

static int build_native_file_opt(const char *input, const char *output,
                                 bool debug, const char *cpu, build_kind kind,
                                 const build_native_lib_list *libs,
                                 const char *anh_out) {
  if (g_dry_run) {
    return build_native_file_direct(input, output, debug, cpu, kind, libs,
                                    anh_out, output);
  }
  int out_fd = -1;
  char *tmp = anl_create_temp_beside(output, &out_fd);
  if (tmp == NULL) {
    fprintf(stderr, "anlangc: cannot create temporary output for '%s': %s\n",
            output, strerror(errno));
    return 1;
  }
  if (out_fd >= 0) close(out_fd);
  if (kind == BUILD_KIND_STATIC) unlink(tmp);
  int rc = build_native_file_direct(input, tmp, debug, cpu, kind, libs, anh_out,
                                    output);
  if (rc == 0) {
    if (!anl_replace_path(tmp, output)) {
      fprintf(stderr, "anlangc: cannot replace output '%s': %s\n", output,
              strerror(errno));
      unlink(tmp);
      rc = 1;
    }
  } else {
    unlink(tmp);
  }
  free(tmp);
  return rc;
}

/* --- incremental build cache ------------------------------------------- */

static void hash_field(anl_sha256_ctx *ctx, const char *label,
                       const void *data, size_t len) {
  anl_sha256_update(ctx, (const uint8_t *)label, strlen(label));
  anl_sha256_update(ctx, (const uint8_t *)"\n", 1);
  char lenbuf[32];
  int n = snprintf(lenbuf, sizeof lenbuf, "%zu\n", len);
  if (n > 0) anl_sha256_update(ctx, (const uint8_t *)lenbuf, (size_t)n);
  if (len > 0) anl_sha256_update(ctx, (const uint8_t *)data, len);
  anl_sha256_update(ctx, (const uint8_t *)"\n", 1);
}

static void resolve_executable_path(const char *cmd, char *out, size_t cap) {
  char *rp = realpath(cmd, NULL);
  if (rp != NULL) {
    if (strlen(rp) < cap) snprintf(out, cap, "%s", rp);
    else snprintf(out, cap, "%s", cmd);
    free(rp);
    return;
  }
  if (strchr(cmd, '/') == NULL) {
    const char *path_env = getenv("PATH");
    if (path_env != NULL) {
      const char *p = path_env;
      const size_t cmdlen = strlen(cmd);
      while (*p != '\0') {
        const char *colon = strchr(p, ':');
        size_t seglen = colon != NULL ? (size_t)(colon - p) : strlen(p);
        if (seglen > 0 && seglen + 1u + cmdlen + 1u < 4096u) {
          char cand[4096];
          memcpy(cand, p, seglen);
          cand[seglen] = '/';
          memcpy(cand + seglen + 1u, cmd, cmdlen + 1u);
          if (access(cand, X_OK) == 0) {
            rp = realpath(cand, NULL);
            if (rp != NULL) {
              if (strlen(rp) < cap) snprintf(out, cap, "%s", rp);
              else snprintf(out, cap, "%s", cmd);
              free(rp);
              return;
            }
          }
        }
        if (colon == NULL) break;
        p = colon + 1;
      }
    }
  }
  snprintf(out, cap, "%s", cmd);
}

/* --- deterministic build manifests (docs/REPRODUCIBLE_BUILDS.md) ------- */

static void repro_abs_path(const char *path, char *out, size_t cap) {
  if (path == NULL) path = "";
  char *rp = realpath(path, NULL);
  if (rp != NULL) {
    anl_copy_cstr(out, cap, rp);
    free(rp);
    return;
  }
  anl_copy_cstr(out, cap, path);
}

static bool repro_hex_equal(const char *a, const char *b) {
  return a != NULL && b != NULL && strlen(a) == 64u && strlen(b) == 64u &&
         memcmp(a, b, 64u) == 0;
}

typedef struct repro_path_list {
  char **items;
  size_t len;
  size_t cap;
} repro_path_list;

static void repro_path_list_free(repro_path_list *l) {
  for (size_t i = 0; i < l->len; ++i) free(l->items[i]);
  free(l->items);
  l->items = NULL;
  l->len = 0;
  l->cap = 0;
}

static bool repro_path_list_add(repro_path_list *l, const char *path) {
  if (path == NULL || path[0] == '\0') return false;
  for (size_t i = 0; i < l->len; ++i) {
    if (strcmp(l->items[i], path) == 0) return true;
  }
  if (l->len == l->cap) {
    size_t next = l->cap == 0u ? 8u : l->cap * 2u;
    if (next > 4096u) return false;
    char **grown = (char **)realloc(l->items, next * sizeof(char *));
    if (grown == NULL) return false;
    l->items = grown;
    l->cap = next;
  }
  size_t n = strlen(path);
  char *copy = (char *)malloc(n + 1u);
  if (copy == NULL) return false;
  memcpy(copy, path, n + 1u);
  l->items[l->len++] = copy;
  return true;
}

static int repro_path_cmp(const void *a, const void *b) {
  const char *const *pa = (const char *const *)a;
  const char *const *pb = (const char *const *)b;
  return strcmp(*pa, *pb);
}

static void repro_source_files_free(anl_repro_source_file *files,
                                    size_t count) {
  if (files == NULL) return;
  for (size_t i = 0; i < count; ++i) free((void *)files[i].path);
  free(files);
}

static bool repro_source_hashes(const char *path, char entry_hex[65],
                                char expanded_hex[65],
                                anl_repro_source_file **out_files,
                                size_t *out_count, char *err,
                                size_t errcap) {
  if (out_files != NULL) *out_files = NULL;
  if (out_count != NULL) *out_count = 0u;
  uint64_t size = 0u;
  if (!anl_repro_sha256_file(path, entry_hex, &size)) {
    snprintf(err, errcap, "cannot read source '%s'", path);
    return false;
  }
  repro_path_list paths = {0};
  char canonical[4096];
  repro_abs_path(path, canonical, sizeof canonical);
  if (!repro_path_list_add(&paths, canonical)) {
    snprintf(err, errcap, "out of memory collecting source files");
    repro_path_list_free(&paths);
    return false;
  }
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_buf expanded;
  anl_buf_init(&expanded);
  bool ok = true;
  if (path_has_suffix(path, ".anl")) {
    anl_expand_origin *origins = NULL;
    size_t origin_count = 0u;
    g_diag_file = path;
    anl_status status = anl_anl_expand_file_mapped_ctx(
        &arena, &g_cli_import_context, path, &expanded, &origins,
        &origin_count, &diags);
    if (status != ANL_OK) {
      const char *msg =
          (diags.len > 0u && diags.items[0].message != NULL)
              ? diags.items[0].message
              : anl_status_name(status);
      snprintf(err, errcap, "cannot expand source '%s': %s", path, msg);
      ok = false;
    } else {
      anl_sha256_ctx ctx;
      anl_sha256_init(&ctx);
      if (expanded.len > 0u) {
        anl_sha256_update(&ctx, expanded.data, expanded.len);
      }
      anl_sha256_final_hex(&ctx, expanded_hex);
      for (size_t i = 0; i < origin_count; ++i) {
        char obuf[4096];
        repro_abs_path(origins[i].file, obuf, sizeof obuf);
        if (!repro_path_list_add(&paths, obuf)) {
          snprintf(err, errcap, "out of memory collecting source files");
          ok = false;
          break;
        }
      }
    }
  } else {
    memcpy(expanded_hex, entry_hex, 65u);
  }
  anl_repro_source_file *files = NULL;
  size_t file_count = 0u;
  if (ok) {
    qsort(paths.items, paths.len, sizeof(char *), repro_path_cmp);
    files = (anl_repro_source_file *)calloc(
        paths.len, sizeof(anl_repro_source_file));
    if (files == NULL) {
      snprintf(err, errcap, "out of memory collecting source files");
      ok = false;
    } else {
      for (size_t i = 0; i < paths.len; ++i) {
        files[i].path = paths.items[i];
        paths.items[i] = NULL;
        uint64_t fsize = 0u;
        if (!anl_repro_sha256_file(files[i].path, files[i].sha256, &fsize)) {
          snprintf(err, errcap, "cannot read source file '%s'",
                   files[i].path);
          ok = false;
          break;
        }
        file_count++;
      }
    }
  }
  size_t path_total = paths.len;
  repro_path_list_free(&paths);
  anl_buf_free(&expanded);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  if (!ok) {
    repro_source_files_free(files, path_total);
    return false;
  }
  if (out_files != NULL) *out_files = files;
  else repro_source_files_free(files, file_count);
  if (out_count != NULL) *out_count = file_count;
  return true;
}

static int write_repro_manifest(const char *input, const char *output,
                                bool debug, const char *cpu, build_kind kind,
                                const char *manifest_path) {
  anl_repro_manifest m;
  memset(&m, 0, sizeof m);
  m.schema_version = ANL_REPRO_MANIFEST_SCHEMA_VERSION;
  m.schema = ANL_REPRO_MANIFEST_SCHEMA;
  m.compiler_name = "anlangc";
  m.compiler_version = ANLANG_VERSION_STRING;
  if (!anl_repro_self_sha256(m.compiler_sha256)) {
    fprintf(stderr,
            "anlangc: repro manifest failed: cannot hash compiler executable\n");
    return 1;
  }
  char src_abs[4096];
  char art_abs[4096];
  repro_abs_path(input, src_abs, sizeof src_abs);
  repro_abs_path(output, art_abs, sizeof art_abs);
  m.source_path = src_abs;
  char err[512];
  m.target_triple = anl_llvm_target_triple(g_target);
  m.target_datalayout = anl_llvm_target_effective_datalayout(g_target);
  m.optimization = debug ? "O0" : "O2";
  m.debug = debug;
  m.debug_info = debug;
  m.cpu = cpu != NULL ? cpu : "baseline";
  m.kind = build_kind_name(kind);

  char clang_buf[4096];
  char clang_abs[4096];
  resolve_executable_path(clang_command(), clang_buf, sizeof clang_buf);
  repro_abs_path(clang_buf, clang_abs, sizeof clang_abs);
  m.clang_path = clang_abs;
  if (!anl_repro_sha256_file(clang_abs, m.clang_sha256, NULL)) {
    fprintf(stderr,
            "anlangc: repro manifest failed: cannot hash clang '%s'\n",
            clang_abs);
    return 1;
  }
  char clang_ver[512];
  if (!anl_repro_clang_version(clang_abs, clang_ver, sizeof clang_ver)) {
    fprintf(stderr,
            "anlangc: repro manifest failed: cannot determine clang version "
            "for '%s'\n",
            clang_abs);
    return 1;
  }
  m.clang_version = clang_ver;
  m.artifact_path = art_abs;
  if (!anl_repro_sha256_file(output, m.artifact_sha256, &m.artifact_size)) {
    fprintf(stderr,
            "anlangc: repro manifest failed: cannot hash artifact '%s'\n",
            output);
    return 1;
  }
  anl_repro_source_file *source_files = NULL;
  size_t source_file_count = 0u;
  if (!repro_source_hashes(input, m.source_entry_sha256,
                           m.source_expanded_sha256, &source_files,
                           &source_file_count, err, sizeof err)) {
    fprintf(stderr, "anlangc: repro manifest failed: %s\n", err);
    return 1;
  }
  m.source_files = source_files;
  m.source_file_count = source_file_count;
  anl_buf out;
  anl_buf_init(&out);
  if (!anl_repro_manifest_render(&m, &out)) {
    fprintf(stderr, "anlangc: repro manifest failed: out of memory\n");
    anl_buf_free(&out);
    repro_source_files_free(source_files, source_file_count);
    return 1;
  }
  bool ok = anl_write_file_atomic(
      manifest_path, out.data != NULL ? (const void *)out.data : (const void *)"",
      out.len);
  anl_buf_free(&out);
  repro_source_files_free(source_files, source_file_count);
  if (!ok) {
    fprintf(stderr, "anlangc: cannot write repro manifest '%s'\n",
            manifest_path);
    return 1;
  }
  return 0;
}

static int repro_verify_error(const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  fputs("anlangc: repro manifest verification failed: ", stderr);
  vfprintf(stderr, fmt, ap);
  fputc('\n', stderr);
  va_end(ap);
  return 1;
}

static bool repro_target_known(const char *triple, const char *datalayout) {
  const anl_llvm_target targets[2] = {ANL_LLVM_TARGET_LINUX,
                                      ANL_LLVM_TARGET_WINDOWS_GNU};
  for (size_t i = 0; i < 2u; ++i) {
    if (strcmp(triple, anl_llvm_target_triple(targets[i])) == 0 &&
        strcmp(datalayout,
               anl_llvm_target_effective_datalayout(targets[i])) == 0) {
      return true;
    }
  }
  return false;
}

static int repro_hash_cmp(const void *a, const void *b) {
  return memcmp(a, b, 64u);
}

static bool repro_hash_multiset_equal(const anl_repro_source_file *a,
                                      size_t ac,
                                      const anl_repro_source_file *b,
                                      size_t bc) {
  if (ac != bc) return false;
  if (ac == 0u) return true;
  char *ha = (char *)malloc(ac * 65u);
  char *hb = (char *)malloc(bc * 65u);
  if (ha == NULL || hb == NULL) {
    free(ha);
    free(hb);
    return false;
  }
  for (size_t i = 0; i < ac; ++i) memcpy(ha + i * 65u, a[i].sha256, 65u);
  for (size_t i = 0; i < bc; ++i) memcpy(hb + i * 65u, b[i].sha256, 65u);
  qsort(ha, ac, 65u, repro_hash_cmp);
  qsort(hb, bc, 65u, repro_hash_cmp);
  bool equal = memcmp(ha, hb, ac * 65u) == 0;
  free(ha);
  free(hb);
  return equal;
}

static int verify_repro_manifest_file(const char *manifest_path,
                                      const char *artifact_override,
                                      const char *source_override) {
  anl_buf raw;
  anl_buf_init(&raw);
  anl_status read_status = read_file(manifest_path, &raw);
  if (read_status != ANL_OK) {
    anl_buf_free(&raw);
    return repro_verify_error("cannot read manifest '%s': %s", manifest_path,
                              anl_status_name(read_status));
  }
  if (raw.len == 0u || raw.len > (1024u * 1024u)) {
    anl_buf_free(&raw);
    return repro_verify_error("manifest '%s' is empty or too large",
                              manifest_path);
  }
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_repro_manifest m;
  char err[512];
  anl_status status = anl_repro_manifest_parse(
      &arena, raw.data != NULL ? (const char *)raw.data : "", raw.len, &m,
      err, sizeof err);
  anl_buf_free(&raw);
  if (status != ANL_OK) {
    anl_arena_destroy(&arena);
    return repro_verify_error("%s", err);
  }

  char self_sha[65];
  if (!anl_repro_self_sha256(self_sha)) {
    anl_arena_destroy(&arena);
    return repro_verify_error("cannot hash compiler executable");
  }
  if (strcmp(m.compiler_version, ANLANG_VERSION_STRING) != 0) {
    anl_arena_destroy(&arena);
    return repro_verify_error("compiler version mismatch: manifest=%s current=%s",
                              m.compiler_version, ANLANG_VERSION_STRING);
  }
  if (!repro_hex_equal(m.compiler_sha256, self_sha)) {
    anl_arena_destroy(&arena);
    return repro_verify_error("compiler sha256 mismatch: manifest=%s current=%s",
                              m.compiler_sha256, self_sha);
  }
  if (!repro_target_known(m.target_triple, m.target_datalayout)) {
    anl_arena_destroy(&arena);
    return repro_verify_error("unsupported target triple/datalayout: %s %s",
                              m.target_triple, m.target_datalayout);
  }

  char clang_buf[4096];
  char clang_abs[4096];
  resolve_executable_path(clang_command(), clang_buf, sizeof clang_buf);
  repro_abs_path(clang_buf, clang_abs, sizeof clang_abs);
  if (strcmp(clang_abs, m.clang_path) != 0) {
    anl_arena_destroy(&arena);
    return repro_verify_error("clang path mismatch: manifest=%s current=%s",
                              m.clang_path, clang_abs);
  }
  char clang_sha[65];
  if (!anl_repro_sha256_file(clang_abs, clang_sha, NULL)) {
    anl_arena_destroy(&arena);
    return repro_verify_error("cannot hash clang '%s'", clang_abs);
  }
  if (!repro_hex_equal(clang_sha, m.clang_sha256)) {
    anl_arena_destroy(&arena);
    return repro_verify_error("clang sha256 mismatch: manifest=%s current=%s",
                              m.clang_sha256, clang_sha);
  }
  char clang_ver[512];
  if (!anl_repro_clang_version(clang_abs, clang_ver, sizeof clang_ver)) {
    anl_arena_destroy(&arena);
    return repro_verify_error("cannot determine clang version for '%s'",
                              clang_abs);
  }
  if (strcmp(clang_ver, m.clang_version) != 0) {
    anl_arena_destroy(&arena);
    return repro_verify_error("clang version mismatch: manifest=%s current=%s",
                              m.clang_version, clang_ver);
  }

  const char *source_path =
      source_override != NULL ? source_override : m.source_path;
  if (g_cli_import_context.manifest == NULL &&
      g_cli_import_context.resolutions == NULL) {
    if (ensure_entry_manifest(source_path, NULL) != 0) {
      anl_arena_destroy(&arena);
      return 1;
    }
  }
  char entry_sha[65];
  char expanded_sha[65];
  anl_repro_source_file *source_files = NULL;
  size_t source_file_count = 0u;
  if (!repro_source_hashes(source_path, entry_sha, expanded_sha,
                           &source_files, &source_file_count, err,
                           sizeof err)) {
    anl_arena_destroy(&arena);
    return repro_verify_error("%s", err);
  }
  char source_err[512];
  source_err[0] = '\0';
  if (source_file_count != m.source_file_count) {
    snprintf(source_err, sizeof source_err,
             "source file count mismatch: manifest=%zu current=%zu",
             m.source_file_count, source_file_count);
  } else if (source_override == NULL) {
    for (size_t i = 0; i < source_file_count; ++i) {
      if (strcmp(source_files[i].path, m.source_files[i].path) != 0) {
        snprintf(source_err, sizeof source_err,
                 "source file path mismatch: manifest=%s current=%s",
                 m.source_files[i].path, source_files[i].path);
        break;
      }
      if (!repro_hex_equal(source_files[i].sha256,
                           m.source_files[i].sha256)) {
        snprintf(source_err, sizeof source_err,
                 "source file sha256 mismatch for '%s': manifest=%s current=%s",
                 m.source_files[i].path, m.source_files[i].sha256,
                 source_files[i].sha256);
        break;
      }
    }
  } else if (!repro_hash_multiset_equal(m.source_files, m.source_file_count,
                                        source_files, source_file_count)) {
    snprintf(source_err, sizeof source_err,
             "source file hash set mismatch with --source override");
  }
  if (source_err[0] == '\0' &&
      !repro_hex_equal(entry_sha, m.source_entry_sha256)) {
    snprintf(source_err, sizeof source_err,
             "source entry sha256 mismatch: manifest=%s current=%s",
             m.source_entry_sha256, entry_sha);
  }
  if (source_err[0] == '\0' &&
      !repro_hex_equal(expanded_sha, m.source_expanded_sha256)) {
    snprintf(source_err, sizeof source_err,
             "source expanded sha256 mismatch: manifest=%s current=%s",
             m.source_expanded_sha256, expanded_sha);
  }
  repro_source_files_free(source_files, source_file_count);
  if (source_err[0] != '\0') {
    anl_arena_destroy(&arena);
    return repro_verify_error("%s", source_err);
  }

  const char *artifact_path =
      artifact_override != NULL ? artifact_override : m.artifact_path;
  char artifact_sha[65];
  uint64_t artifact_size = 0u;
  if (!anl_repro_sha256_file(artifact_path, artifact_sha, &artifact_size)) {
    anl_arena_destroy(&arena);
    return repro_verify_error("cannot read artifact '%s'", artifact_path);
  }
  if (artifact_size != m.artifact_size) {
    anl_arena_destroy(&arena);
    return repro_verify_error(
        "artifact size mismatch: manifest=%llu current=%llu",
        (unsigned long long)m.artifact_size,
        (unsigned long long)artifact_size);
  }
  if (!repro_hex_equal(artifact_sha, m.artifact_sha256)) {
    anl_arena_destroy(&arena);
    return repro_verify_error(
        "artifact sha256 mismatch: manifest=%s current=%s",
        m.artifact_sha256, artifact_sha);
  }
  anl_repro_debug_scan scan = anl_repro_file_debug_scan(artifact_path);
  if (!m.debug_info && scan == ANL_REPRO_DEBUG_SCAN_PRESENT) {
    anl_arena_destroy(&arena);
    return repro_verify_error(
        "release manifest declares debug_info=false but artifact contains "
        "debug sections");
  }
  if (m.debug_info && scan == ANL_REPRO_DEBUG_SCAN_NONE) {
    anl_arena_destroy(&arena);
    return repro_verify_error(
        "debug manifest declares debug_info=true but artifact has no debug "
        "sections");
  }
  printf("repro manifest ok: sha256=%s size=%llu debug=%s kind=%s\n",
         artifact_sha, (unsigned long long)artifact_size,
         m.debug ? "true" : "false", m.kind);
  anl_arena_destroy(&arena);
  return 0;
}

#define ANLINSTCACHE_FORMAT "anlangc-instance-cache 1"

typedef struct build_inst_entry {
  char *symbol;
  char key[65];
} build_inst_entry;

typedef struct build_inst_list {
  build_inst_entry *items;
  size_t len;
  size_t cap;
} build_inst_list;

/*
 * Deterministic fingerprints of the module's trait/impl declarations
 * (BA-005 stage 2C).  Trait contract hashes cover signatures, associated
 * items, supertraits and generic impl headers without trait default bodies;
 * codegen hashes additionally cover trait default bodies.  Impl method
 * bodies are excluded from both so impl-only edits reuse the instance cache.
 */
typedef struct build_trait_fingerprint {
  bool has_traits;
  bool has_impls;
  char traits_contract[65];
  char traits_codegen[65];
  char impls_contract[65];
  char impls_codegen[65];
} build_trait_fingerprint;

static bool anh_emit_template_type_canonical(anl_buf *o, const anl_sexpr *t,
                                             bool *ok);
static bool anh_emit_template_fn_canonical(anl_buf *o, const anl_sexpr *fn,
                                           bool *ok);
static bool anh_emit_trait_decl_canonical(anl_buf *o, const anl_sexpr *t,
                                          bool include_bodies, bool *ok);
static bool anh_emit_impl_decl_canonical(anl_buf *o, const anl_sexpr *impl,
                                         bool *ok);
static bool build_trait_fingerprint_from_module(const anl_core_module *m,
                                                build_trait_fingerprint *out);
static bool build_parse_trait_fingerprint(anl_arena *arena, const char *input,
                                          const char *src, size_t src_len,
                                          anl_diag_list *diags,
                                          build_trait_fingerprint *out);

static void build_inst_list_free(build_inst_list *l) {
  for (size_t i = 0; i < l->len; ++i) free(l->items[i].symbol);
  free(l->items);
  l->items = NULL;
  l->len = 0;
  l->cap = 0;
}

static int build_inst_entry_cmp(const void *a, const void *b) {
  const build_inst_entry *ea = (const build_inst_entry *)a;
  const build_inst_entry *eb = (const build_inst_entry *)b;
  return strcmp(ea->symbol, eb->symbol);
}

static bool build_inst_list_push(build_inst_list *l, const char *symbol,
                                 const char *key) {
  if (l->len == l->cap) {
    size_t ncap = l->cap ? l->cap * 2u : 8u;
    build_inst_entry *grown =
        (build_inst_entry *)realloc(l->items, ncap * sizeof *grown);
    if (grown == NULL) return false;
    l->items = grown;
    l->cap = ncap;
  }
  size_t slen = strlen(symbol);
  char *copy = (char *)malloc(slen + 1u);
  if (copy == NULL) return false;
  memcpy(copy, symbol, slen + 1u);
  l->items[l->len].symbol = copy;
  memcpy(l->items[l->len].key, key, 65u);
  l->len += 1u;
  return true;
}

static bool bytes_contains(const char *data, size_t len, const char *needle) {
  const size_t nlen = strlen(needle);
  if (nlen == 0u || len < nlen) return false;
  for (size_t i = 0; i + nlen <= len; ++i) {
    if (memcmp(data + i, needle, nlen) == 0) return true;
  }
  return false;
}

static bool build_template_codegen_hash(const anl_checked_instance *ci,
                                        char out_hex[65]) {
  anl_buf b;
  anl_buf_init(&b);
  bool emitted = false;
  bool ok = ci->is_type
                ? anh_emit_template_type_canonical(&b, ci->tpl_decl, &emitted)
                : anh_emit_template_fn_canonical(&b, ci->tpl_decl, &emitted);
  if (!ok || !emitted) {
    anl_buf_free(&b);
    return false;
  }
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  if (b.len > 0u) anl_sha256_update(&ctx, (const uint8_t *)b.data, b.len);
  anl_sha256_final_hex(&ctx, out_hex);
  anl_buf_free(&b);
  return true;
}

static bool build_instance_key(const anl_checked_instance *ci,
                               const build_trait_fingerprint *tfp, bool debug,
                               const char *cpu, const char *clang_path,
                               const char *clang_stat, char out_hex[65]) {
  char tpl_hash[65];
  if (!build_template_codegen_hash(ci, tpl_hash)) return false;
  const char *cpu_name =
      (cpu != NULL && cpu[0] != '\0') ? cpu : "baseline";
  const char *mode = debug ? "debug" : "release";
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  hash_field(&ctx, "cache_format", ANLINSTCACHE_FORMAT,
             strlen(ANLINSTCACHE_FORMAT));
  hash_field(&ctx, "version", ANLANG_VERSION_STRING,
             strlen(ANLANG_VERSION_STRING));
  hash_field(&ctx, "mode", mode, strlen(mode));
  const char *abi = anl_llvm_target_triple(g_target);
  hash_field(&ctx, "abi", abi, strlen(abi));
  hash_field(&ctx, "cpu", cpu_name, strlen(cpu_name));
  hash_field(&ctx, "clang_path", clang_path, strlen(clang_path));
  hash_field(&ctx, "clang_stat", clang_stat, strlen(clang_stat));
  hash_field(&ctx, "template_codegen", tpl_hash, 64u);
  if (tfp != NULL && tfp->has_traits) {
    hash_field(&ctx, "traits_contract", tfp->traits_contract, 64u);
    hash_field(&ctx, "traits_codegen", tfp->traits_codegen, 64u);
  }
  if (tfp != NULL && tfp->has_impls) {
    hash_field(&ctx, "impls_contract", tfp->impls_contract, 64u);
    hash_field(&ctx, "impls_codegen", tfp->impls_codegen, 64u);
  }
  for (size_t i = 0; i < ci->arg_count; ++i) {
    const char *arg =
        (ci->arg_texts != NULL && ci->arg_texts[i] != NULL)
            ? ci->arg_texts[i]
            : "";
    hash_field(&ctx, "type_arg", arg, strlen(arg));
  }
  const char *region =
      ci->region_shape != NULL ? ci->region_shape : "";
  size_t region_len = ci->region_shape != NULL ? ci->region_shape_len : 0u;
  hash_field(&ctx, "region_shape", region, region_len);
  anl_sha256_final_hex(&ctx, out_hex);
  return true;
}

static bool build_scan_instances(anl_arena *arena, const char *input,
                                 const char *src, size_t src_len,
                                 bool debug, const char *cpu,
                                 const char *clang_path,
                                 const char *clang_stat,
                                 anl_diag_list *diags,
                                 build_inst_list *out) {
  anl_buf lowered;
  anl_buf_init(&lowered);
  const char *core = src;
  size_t core_len = src_len;
  bool ok = true;
  if (path_has_suffix(input, ".anl")) {
    if (anl_anl_lower(arena, src, src_len, &lowered, diags) != ANL_OK) {
      ok = false;
    } else {
      core = lowered.data != NULL ? (const char *)lowered.data : "";
      core_len = lowered.len;
    }
  }
  anl_core_module module;
  anl_checked_program *program = NULL;
  anl_status st = ANL_OK;
  build_trait_fingerprint tfp;
  memset(&tfp, 0, sizeof tfp);
  if (ok) {
    st = anl_core_parse(arena, core, core_len, &module, diags);
  }
  if (ok && st == ANL_OK) {
    if (!build_trait_fingerprint_from_module(&module, &tfp)) ok = false;
  }
  if (ok && st == ANL_OK) {
    st = anl_core_check_program(arena, &module, diags, &program);
  }
  if (ok && st == ANL_OK && program != NULL) {
    size_t count = 0;
    const anl_checked_instance *insts =
        anl_checked_program_instances(program, &count);
    for (size_t i = 0; i < count; ++i) {
      char key[65];
      if (!build_instance_key(&insts[i], &tfp, debug, cpu, clang_path,
                              clang_stat, key) ||
          !build_inst_list_push(out, insts[i].symbol, key)) {
        ok = false;
        break;
      }
    }
    if (ok && out->len > 1u) {
      qsort(out->items, out->len, sizeof *out->items, build_inst_entry_cmp);
    }
  } else {
    ok = false;
  }
  anl_buf_free(&lowered);
  return ok;
}


static int build_line_cmp(const void *a, const void *b) {
  const char *const *x = (const char *const *)a;
  const char *const *y = (const char *const *)b;
  return strcmp(*x, *y);
}

static bool build_manifest_fingerprint_fields(anl_sha256_ctx *hf) {
  const anl_manifest *m = g_cli_import_context.manifest;
  if (m == NULL) {
    return true;
  }
  hash_field(hf, "manifest_path", m->manifest_path,
             strlen(m->manifest_path));
  hash_field(hf, "manifest_sha256", m->manifest_sha256, 64u);
  anl_buf roots;
  anl_buf_init(&roots);
  bool ok = anl_buf_append(&roots, "package::", 9u) &&
            anl_buf_append(&roots, m->root_dir, strlen(m->root_dir)) &&
            anl_buf_append_byte(&roots, (unsigned char)'\n');
  for (size_t i = 0; i < m->include_count && ok; ++i) {
    ok = anl_buf_append(&roots, "include::", 9u) &&
         anl_buf_append(&roots, m->includes[i], strlen(m->includes[i])) &&
         anl_buf_append_byte(&roots, (unsigned char)'\n');
  }
  for (size_t i = 0; i < m->dep_count && ok; ++i) {
    ok = anl_buf_append(&roots, "dependency:", 11u) &&
         anl_buf_append(&roots, m->deps[i].name, strlen(m->deps[i].name)) &&
         anl_buf_append_byte(&roots, (unsigned char)':') &&
         anl_buf_append(&roots, m->deps[i].canonical_dir,
                        strlen(m->deps[i].canonical_dir)) &&
         anl_buf_append_byte(&roots, (unsigned char)'\n');
  }
  if (!ok) {
    anl_buf_free(&roots);
    return false;
  }
  hash_field(hf, "manifest_roots",
             roots.data != NULL ? (const char *)roots.data : "", roots.len);
  anl_buf_free(&roots);

  const struct anl_resolution_map *map = g_cli_import_context.resolutions;
  size_t count = anl_resolution_map_count(map);
  char **lines = NULL;
  size_t line_count = 0;
  bool resolved_ok = true;
  if (count > 0u) {
    lines = (char **)calloc(count, sizeof(*lines));
    if (lines == NULL) {
      return false;
    }
  }
  for (size_t i = 0; i < count && resolved_ok; ++i) {
    const anl_resolved_import *e = anl_resolution_map_at(map, i);
    if (e == NULL || e->status != ANL_OK || e->resolved_path == NULL) {
      continue;
    }
    anl_buf line;
    anl_buf_init(&line);
    bool line_ok =
        anl_buf_append(&line, e->from_path, strlen(e->from_path)) &&
        anl_buf_append_byte(&line, (unsigned char)'\t') &&
        anl_buf_append(&line, e->spec, e->spec_len) &&
        anl_buf_append_byte(&line, (unsigned char)'\t') &&
        anl_buf_append(&line, e->resolved_path, strlen(e->resolved_path)) &&
        anl_buf_append_byte(&line, (unsigned char)'\t') &&
        anl_buf_append(&line, e->root_kind != NULL ? e->root_kind : "",
                       e->root_kind != NULL ? strlen(e->root_kind) : 0u) &&
        anl_buf_append_byte(&line, (unsigned char)'\n');
    if (!line_ok) {
      anl_buf_free(&line);
      resolved_ok = false;
      break;
    }
    char *copy = (char *)malloc(line.len + 1u);
    if (copy == NULL) {
      anl_buf_free(&line);
      resolved_ok = false;
      break;
    }
    memcpy(copy, line.data, line.len);
    copy[line.len] = '\0';
    anl_buf_free(&line);
    lines[line_count++] = copy;
  }
  anl_buf resolved;
  anl_buf_init(&resolved);
  if (resolved_ok && line_count > 1u) {
    qsort(lines, line_count, sizeof(*lines), build_line_cmp);
  }
  if (resolved_ok) {
    for (size_t i = 0; i < line_count && resolved_ok; ++i) {
      bool dup = i > 0u && strcmp(lines[i], lines[i - 1u]) == 0;
      if (!dup) {
        resolved_ok = anl_buf_append(&resolved, lines[i], strlen(lines[i]));
      }
    }
  }
  for (size_t i = 0; i < line_count; ++i) {
    free(lines[i]);
  }
  free(lines);
  if (!resolved_ok) {
    anl_buf_free(&resolved);
    return false;
  }
  hash_field(hf, "resolved_imports",
             resolved.data != NULL ? (const char *)resolved.data : "",
             resolved.len);
  anl_buf_free(&resolved);
  return true;
}

static bool build_fingerprint(const char *input, bool debug, const char *cpu,
                              build_kind kind,
                              const build_native_lib_list *libs,
                              build_inst_list *insts_out,
                              char out_hex[65]) {
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_buf expanded;
  anl_buf_init(&expanded);
  anl_buf raw;
  anl_buf_init(&raw);
  anl_buf canonical;
  anl_buf_init(&canonical);
  const char *src = "";
  size_t src_len = 0;
  bool ok = true;
  if (path_has_suffix(input, ".anl")) {
    if (anl_anl_expand_file_ctx(&arena, &g_cli_import_context, input,
                                &expanded, &diags) != ANL_OK) {
      ok = false;
    } else {
      src = expanded.data != NULL ? (const char *)expanded.data : "";
      src_len = expanded.len;
    }
  } else if (read_file(input, &raw) == ANL_OK) {
    src = raw.data != NULL ? (const char *)raw.data : "";
    src_len = raw.len;
  } else {
    ok = false;
  }
  build_trait_fingerprint tfp;
  memset(&tfp, 0, sizeof tfp);
  if (ok) {
    (void)build_parse_trait_fingerprint(&arena, input, src, src_len, &diags,
                                        &tfp);
  }
  if (ok) {
    char *abs = realpath(input, NULL);
    const char *abs_path = abs != NULL ? abs : input;
    char clang_path[4096];
    resolve_executable_path(clang_command(), clang_path, sizeof clang_path);
    char clang_stat[128] = "";
    struct stat cst;
    if (stat(clang_path, &cst) == 0) {
#ifdef _WIN32
      snprintf(clang_stat, sizeof clang_stat, "%lld|%lld.%ld|%llu",
               (long long)cst.st_size,
               (long long)cst.st_mtime, 0L,
               (unsigned long long)cst.st_ino);
#else
      snprintf(clang_stat, sizeof clang_stat, "%lld|%lld.%ld|%llu",
               (long long)cst.st_size,
               (long long)cst.st_mtim.tv_sec, (long)cst.st_mtim.tv_nsec,
               (unsigned long long)cst.st_ino);
#endif
    }
    if (insts_out != NULL &&
        bytes_contains(src, src_len, "type-params")) {
      if (!build_scan_instances(&arena, input, src, src_len, debug, cpu,
                                clang_path, clang_stat, &diags, insts_out)) {
        build_inst_list_free(insts_out);
      }
    }
    anl_sha256_ctx ctx;
    anl_sha256_init(&ctx);
    const char *hash_src = src;
    size_t hash_len = src_len;
    if (path_has_suffix(input, ".anl") &&
        anl_sexpr_format(&arena, src, src_len, true, &canonical, &diags) ==
            ANL_OK) {
      hash_src = canonical.data != NULL ? (const char *)canonical.data : "";
      hash_len = canonical.len;
    }
    hash_field(&ctx, "version", ANLANG_VERSION_STRING,
               strlen(ANLANG_VERSION_STRING));
    hash_field(&ctx, "mode", debug ? "debug" : "release",
               debug ? 5u : 7u);
    const char *kind_name = build_kind_name(kind);
    hash_field(&ctx, "kind", kind_name, strlen(kind_name));
    const char *target_name = anl_llvm_target_triple(g_target);
    hash_field(&ctx, "target", target_name, strlen(target_name));
    hash_field(&ctx, "input", abs_path, strlen(abs_path));
    hash_field(&ctx, "clang_path", clang_path, strlen(clang_path));
    hash_field(&ctx, "clang_stat", clang_stat, strlen(clang_stat));
    hash_field(&ctx, "cpu", cpu != NULL ? cpu : "baseline",
               strlen(cpu != NULL ? cpu : "baseline"));
    hash_field(&ctx, "source", hash_src, hash_len);
    if (tfp.has_traits) {
      hash_field(&ctx, "traits_contract", tfp.traits_contract, 64u);
      hash_field(&ctx, "traits_codegen", tfp.traits_codegen, 64u);
    }
    if (tfp.has_impls) {
      hash_field(&ctx, "impls_contract", tfp.impls_contract, 64u);
      hash_field(&ctx, "impls_codegen", tfp.impls_codegen, 64u);
    }
    if (libs != NULL) {
      for (size_t i = 0; i < libs->len; ++i) {
        const build_native_lib *nl = &libs->items[i];
        hash_field(&ctx, "native.module", nl->module_id,
                   strlen(nl->module_id));
        hash_field(&ctx, "native.interface", nl->anh_sha, 64u);
        hash_field(&ctx, "native.object", nl->bin_sha, 64u);
      }
    }
    if (insts_out != NULL && insts_out->len > 0u) {
      anl_buf lines;
      anl_buf_init(&lines);
      bool lines_ok = true;
      for (size_t i = 0; i < insts_out->len && lines_ok; ++i) {
        const build_inst_entry *e = &insts_out->items[i];
        lines_ok = anl_buf_append(&lines, e->symbol, strlen(e->symbol)) &&
                   anl_buf_append_byte(&lines, (unsigned char)' ') &&
                   anl_buf_append(&lines, e->key, 64u) &&
                   anl_buf_append_byte(&lines, (unsigned char)'\n');
      }
      if (lines_ok) {
        hash_field(&ctx, "instances",
                   lines.data != NULL ? (const char *)lines.data : "",
                   lines.len);
      }
      anl_buf_free(&lines);
    }
    if (!build_manifest_fingerprint_fields(&ctx)) {
      ok = false;
    }
    anl_sha256_final_hex(&ctx, out_hex);
    free(abs);
  }
  anl_buf_free(&expanded);
  anl_buf_free(&raw);
  anl_buf_free(&canonical);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return ok;
}

#define ANLCACHE_MAX_BYTES 8192u

static bool hex64_valid(const char *s, size_t len) {
  if (len != 64u) return false;
  for (size_t i = 0; i < len; ++i) {
    char c = s[i];
    bool d = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
             (c >= 'A' && c <= 'F');
    if (!d) return false;
  }
  return true;
}

static bool cache_is_fresh(const char *cache_path, const char *output,
                           const char *fingerprint, build_kind kind) {
  struct stat cst;
  if (lstat(cache_path, &cst) != 0 || !S_ISREG(cst.st_mode)) return false;
  if (cst.st_size < 0 || (uintmax_t)cst.st_size > ANLCACHE_MAX_BYTES)
    return false;
  FILE *f = fopen(cache_path, "rb");
  if (f == NULL) return false;
  char buf[ANLCACHE_MAX_BYTES + 1u];
  size_t n = fread(buf, 1, ANLCACHE_MAX_BYTES + 1u, f);
  int extra = fgetc(f);
  fclose(f);
  if (extra != EOF || n > ANLCACHE_MAX_BYTES) return false;
  if (memchr(buf, '\0', n) != NULL) return false;
  bool have_fp = false, have_ver = false, fp_match = false;
  size_t pos = 0;
  while (pos < n) {
    size_t end = pos;
    while (end < n && buf[end] != '\n') ++end;
    size_t len = end - pos;
    if (len > 0 && buf[pos + len - 1u] == '\r') len -= 1u;
    if (len >= 12u && memcmp(buf + pos, "fingerprint=", 12u) == 0) {
      if (have_fp) return false;
      have_fp = true;
      if (hex64_valid(buf + pos + 12u, len - 12u))
        fp_match = memcmp(buf + pos + 12u, fingerprint, 64u) == 0;
    } else if (len >= 8u && memcmp(buf + pos, "version=", 8u) == 0) {
      have_ver = true;
      char ver[128];
      if (len - 8u >= sizeof ver) return false;
      memcpy(ver, buf + pos + 8u, len - 8u);
      ver[len - 8u] = '\0';
      if (strcmp(ver, ANLANG_VERSION_STRING) != 0) have_ver = false;
    }
    pos = end + 1u;
  }
  if (!have_fp || !have_ver || !fp_match) return false;
  struct stat ost;
  if (stat(output, &ost) != 0 || !S_ISREG(ost.st_mode)) return false;
  if (kind == BUILD_KIND_EXE) {
    if ((ost.st_mode & (S_IXUSR | S_IXGRP | S_IXOTH)) == 0) return false;
    if (access(output, X_OK) != 0) return false;
  }
  return true;
}

static bool write_cache_file(const char *cache_path, const char *fingerprint) {
  char buf[512];
  int n = snprintf(buf, sizeof buf,
                   "anlangc-build-cache 1\nversion=%s\nfingerprint=%s\n",
                   ANLANG_VERSION_STRING, fingerprint);
  if (n <= 0 || (size_t)n >= sizeof buf) return false;
  return anl_write_file_atomic(cache_path, buf, (size_t)n);
}

static bool build_manifest_buf(anl_buf *out, const build_inst_list *insts) {
  if (!anl_buf_append(out, ANLINSTCACHE_FORMAT,
                      strlen(ANLINSTCACHE_FORMAT)) ||
      !anl_buf_append_byte(out, (unsigned char)'\n') ||
      !anl_buf_append(out, "version=", 8u) ||
      !anl_buf_append(out, ANLANG_VERSION_STRING,
                      strlen(ANLANG_VERSION_STRING)) ||
      !anl_buf_append_byte(out, (unsigned char)'\n')) {
    return false;
  }
  for (size_t i = 0; i < insts->len; ++i) {
    const build_inst_entry *e = &insts->items[i];
    if (!anl_buf_append(out, "instance=", 9u) ||
        !anl_buf_append(out, e->symbol, strlen(e->symbol)) ||
        !anl_buf_append(out, " key=", 5u) ||
        !anl_buf_append(out, e->key, 64u) ||
        !anl_buf_append_byte(out, (unsigned char)'\n')) {
      return false;
    }
  }
  return true;
}

static bool write_instcache_file(const char *path,
                                 const build_inst_list *insts) {
  anl_buf out;
  anl_buf_init(&out);
  if (!build_manifest_buf(&out, insts)) {
    anl_buf_free(&out);
    return false;
  }
  bool ok = anl_write_file_atomic(
      path, out.data != NULL ? (const void *)out.data : (const void *)"",
      out.len);
  anl_buf_free(&out);
  return ok;
}

static bool instcache_matches(const char *path,
                              const build_inst_list *insts) {
  anl_buf expected;
  anl_buf_init(&expected);
  if (!build_manifest_buf(&expected, insts)) {
    anl_buf_free(&expected);
    return false;
  }
  struct stat st;
  bool match = false;
  if (lstat(path, &st) == 0 && S_ISREG(st.st_mode) &&
      (uintmax_t)st.st_size == (uintmax_t)expected.len) {
    anl_buf got;
    anl_buf_init(&got);
    if (read_file(path, &got) == ANL_OK && got.len == expected.len &&
        (expected.len == 0u ||
         memcmp(got.data, expected.data, expected.len) == 0)) {
      match = true;
    }
    anl_buf_free(&got);
  }
  anl_buf_free(&expected);
  return match;
}

static int build_verify_interfaces(const char *input);

static int build_module_graph_finish(anl_module_graph_session *mg, int rc) {
  anl_module_graph_set_active(NULL);
  int report_rc = 0;
  if (mg != NULL && rc == 0 &&
      (g_module_graph_json_path != NULL || g_module_graph_log)) {
    report_rc = anl_module_graph_write_report(mg, g_module_graph_json_path,
                                              g_module_graph_log);
  }
  anl_module_graph_session_free(mg);
  return rc == 0 ? report_rc : rc;
}

static int build_native_file_cached(const char *input, const char *output,
                                    bool debug, bool force, const char *cpu,
                                    build_kind kind, const char *anh_out) {
  if (path_has_suffix(input, ".anl")) {
    int vrc = verify_interfaces_once(input);
    if (vrc != 0) return vrc;
  }
  build_native_lib_list libs = {0};
  if (build_collect_native_libs(input, &libs) != 0) {
    build_native_lib_list_free(&libs);
    return 1;
  }
  int lock_fd = -1;
  if (!g_dry_run) lock_fd = anl_acquire_output_lock(output);
  anl_module_graph_session *mg = NULL;
  if (path_has_suffix(input, ".anl") && !g_dry_run) {
    mg = anl_module_graph_session_new(input, output);
    anl_module_graph_set_active(mg);
  }
  char fingerprint[65];
  build_inst_list insts = {0};
  bool have_fp =
      build_fingerprint(input, debug, cpu, kind, &libs, &insts, fingerprint);
  if (have_fp && mg != NULL) (void)anl_module_graph_commit(mg);
  const size_t olen = strlen(output);
  const size_t clen = olen + 10u;
  char *cache_path = (char *)malloc(clen);
  if (cache_path != NULL) {
    memcpy(cache_path, output, olen);
    memcpy(cache_path + olen, ".anlcache", 10u);
  }
  const size_t mlen = olen + 14u;
  char *manifest_path = (char *)malloc(mlen);
  if (manifest_path != NULL) {
    memcpy(manifest_path, output, olen);
    memcpy(manifest_path + olen, ".anlinstcache", 14u);
  }
  bool anh_present = true;
  if (kind == BUILD_KIND_ANL_SHARED && anh_out != NULL) {
    struct stat ast;
    anh_present = stat(anh_out, &ast) == 0 && S_ISREG(ast.st_mode);
  }
  if (!g_dry_run && cache_path != NULL && have_fp && !force && anh_present &&
      cache_is_fresh(cache_path, output, fingerprint, kind) &&
      (insts.len == 0u ||
       (manifest_path != NULL &&
        instcache_matches(manifest_path, &insts)))) {
    fprintf(stderr, "anlangc: up to date (%s)\n", output);
    if (lock_fd >= 0) close(lock_fd);
    free(cache_path);
    free(manifest_path);
    build_inst_list_free(&insts);
    build_native_lib_list_free(&libs);
    return build_module_graph_finish(mg, 0);
  }
  int rc = build_native_file_opt(input, output, debug, cpu, kind, &libs,
                                 anh_out);
  if (rc == 0 && !g_dry_run) {
    bool manifest_ok = true;
    if (manifest_path != NULL) {
      if (insts.len > 0u) {
        manifest_ok = write_instcache_file(manifest_path, &insts);
      } else {
        unlink(manifest_path);
      }
    }
    if (manifest_ok && cache_path != NULL && have_fp) {
      write_cache_file(cache_path, fingerprint);
    }
  }
  if (rc == 0 && !g_dry_run && mg != NULL)
    (void)anl_module_graph_commit(mg);
  if (lock_fd >= 0) close(lock_fd);
  free(cache_path);
  free(manifest_path);
  build_inst_list_free(&insts);
  build_native_lib_list_free(&libs);
  return build_module_graph_finish(mg, rc);
}

static int build_native_file(const char *input, const char *output,
                             const char *cpu) {
  build_native_lib_list libs = {0};
  if (build_collect_native_libs(input, &libs) != 0) {
    build_native_lib_list_free(&libs);
    return 1;
  }
  int rc = build_native_file_opt(input, output, false, cpu, BUILD_KIND_EXE,
                                 &libs, NULL);
  build_native_lib_list_free(&libs);
  return rc;
}

static int native_run_file(const char *input, int extra_count, char **extra,
                           const char *cpu) {
#ifndef _WIN32
  if (g_target == ANL_LLVM_TARGET_WINDOWS_GNU) {
    fprintf(stderr,
            "anlangc: cannot execute a Windows-target program on a non-Windows "
            "host; use 'anlangc build --target windows' and run the .exe on "
            "Windows\n");
    return 2;
  }
#endif
  char tmpl[1024] = "/tmp/anlangc-exe-XXXXXX";
  int fd = mkstemp(tmpl);
  if (fd < 0) {
    fprintf(stderr, "anlangc: cannot create temporary executable path: %s\n", strerror(errno));
    return 1;
  }
  close(fd);
  unlink(tmpl);
#ifdef _WIN32
  if (g_target == ANL_LLVM_TARGET_WINDOWS_GNU) {
    size_t tl = strlen(tmpl);
    if (tl + 5u < sizeof tmpl) memcpy(tmpl + tl, ".exe", 5u);
  }
#endif
  build_native_lib_list libs = {0};
  if (build_collect_native_libs(input, &libs) != 0) {
    build_native_lib_list_free(&libs);
    unlink(tmpl);
    return 1;
  }
  int rc = build_native_file(input, tmpl, cpu);
  if (rc == 0) {
    int total = extra_count + 2;
    char **exec_argv = (char **)malloc(sizeof(char *) * (size_t)total);
    if (exec_argv == NULL) {
      fprintf(stderr, "anlangc: out of memory\n");
      unlink(tmpl);
      build_native_lib_list_free(&libs);
      return 1;
    }
    exec_argv[0] = tmpl;
    for (int i = 0; i < extra_count; ++i) exec_argv[1 + i] = extra[i];
    exec_argv[extra_count + 1] = NULL;
    anl_buf ld_dirs;
    anl_buf_init(&ld_dirs);
    bool have_dyn = false;
    for (size_t i = 0; i < libs.len; ++i) {
      if (!libs.items[i].dynamic) continue;
      const char *slash = strrchr(libs.items[i].bin_path, '/');
      if (slash == NULL) continue;
      size_t dlen = (size_t)(slash - libs.items[i].bin_path);
      if (dlen == 0u) dlen = 1u;
      if (!have_dyn || anl_buf_append_byte(&ld_dirs, (unsigned char)':')) {
        if (!anl_buf_append(&ld_dirs, libs.items[i].bin_path, dlen)) {
          have_dyn = false;
          break;
        }
        have_dyn = true;
      }
    }
    char *saved_ld = NULL;
    if (have_dyn) {
      char rt_dir[2048];
      if (runtime_shared_dir(rt_dir, sizeof rt_dir)) {
        if (!anl_buf_append_byte(&ld_dirs, (unsigned char)':') ||
            !anl_buf_append(&ld_dirs, rt_dir, strlen(rt_dir))) {
          have_dyn = false;
        }
      }
      const char *cur = getenv("LD_LIBRARY_PATH");
      if (cur != NULL && cur[0] != '\0') {
        size_t cl = strlen(cur);
        saved_ld = (char *)malloc(cl + 1u);
        if (saved_ld != NULL) memcpy(saved_ld, cur, cl + 1u);
        if (!anl_buf_append_byte(&ld_dirs, (unsigned char)':') ||
            !anl_buf_append(&ld_dirs, cur, cl)) {
          have_dyn = false;
        }
      }
      if (have_dyn &&
          (ld_dirs.data == NULL ||
           setenv("LD_LIBRARY_PATH", (const char *)ld_dirs.data, 1) != 0)) {
        have_dyn = false;
      }
    }
    rc = run_process(exec_argv);
    if (have_dyn) {
      if (saved_ld != NULL) setenv("LD_LIBRARY_PATH", saved_ld, 1);
      else unsetenv("LD_LIBRARY_PATH");
    }
    free(saved_ld);
    anl_buf_free(&ld_dirs);
    free(exec_argv);
  }
  build_native_lib_list_free(&libs);
  unlink(tmpl);
  return rc;
}

static int ffi_emit_llvm_files(const char *abi_path, const char *binding_path,
                              const char *core_path, const char *out_path) {
  anl_buf abi_src, bind_src, core_src, lowered, expanded;
  anl_buf_init(&abi_src); anl_buf_init(&bind_src); anl_buf_init(&core_src);
  anl_buf_init(&lowered); anl_buf_init(&expanded);
  anl_status status = read_file(abi_path, &abi_src);
  if (status == ANL_OK) status = read_file(binding_path, &bind_src);
  if (status == ANL_OK) status = read_file(core_path, &core_src);
  if (status != ANL_OK) {
    fprintf(stderr, "anlangc: cannot read input: %s\n", anl_status_name(status));
    anl_buf_free(&abi_src); anl_buf_free(&bind_src); anl_buf_free(&core_src);
    return 1;
  }
  anl_arena arena; anl_arena_init(&arena, 0);
  anl_diag_list diags; anl_diag_list_init(&diags);
  anl_ffi_target *target = NULL; anl_ffi_env *env = NULL;
  anl_core_module module; anl_checked_program *program = NULL;
  const char *abi_text = abi_src.data ? (const char *)abi_src.data : "";
  const char *bind_text = bind_src.data ? (const char *)bind_src.data : "";
  const char *core_text = core_src.data ? (const char *)core_src.data : "";
  size_t core_len = core_src.len;
  status = anl_ffi_target_parse(&arena, abi_text, abi_src.len, &target, &diags);
  if (status == ANL_OK) status = anl_ffi_env_create(&arena, target, &env, &diags);
  if (status == ANL_OK)
    status = anl_ffi_binding_parse(&arena, env, bind_text, bind_src.len, &diags);
  if (status == ANL_OK && path_has_suffix(core_path, ".anl")) {
    status = anl_anl_expand_file_ctx(&arena, &g_cli_import_context, core_path,
                                     &expanded, &diags);
    if (status == ANL_OK)
      status = anl_anl_lower_ffi(&arena, env,
                                expanded.data ? (const char *)expanded.data : "",
                                expanded.len, &lowered, &diags);
    if (status == ANL_OK) {
      core_text = lowered.data ? (const char *)lowered.data : "";
      core_len = lowered.len;
    }
  }
  if (status == ANL_OK)
    status = anl_core_parse(&arena, core_text, core_len, &module, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program_ffi(&arena, &module, env, &diags, &program);
  if (status == ANL_OK)
    status = anl_core_validate(program, &diags);
  anl_buf ll; anl_buf_init(&ll);
  const anl_core_module *effective =
      program != NULL ? anl_checked_program_module(program) : NULL;
  if (effective == NULL) effective = &module;
  if (status == ANL_OK)
    status = anl_llvm_emit_ffi_target(&arena, effective, env, g_target, &ll,
                                      &diags);
  int rc = 0;
  if (status != ANL_OK) {
    report_diags(stderr, core_text, core_len, &diags, "ffi llvm failed", status);
    rc = 1;
  } else if (out_path) {
    FILE *f = fopen(out_path, "wb");
    if (!f) { fprintf(stderr, "anlangc: cannot write '%s'\n", out_path); rc = 1; }
    else { fwrite(ll.data, 1, ll.len, f); fclose(f); }
  } else if (ll.len > 0) {
    fwrite(ll.data, 1, ll.len, stdout);
  }
  anl_buf_free(&ll); anl_buf_free(&expanded); anl_buf_free(&lowered);
  anl_diag_list_free(&diags); anl_arena_destroy(&arena);
  anl_buf_free(&abi_src); anl_buf_free(&bind_src); anl_buf_free(&core_src);
  return rc;
}

static bool parse_cli_arg(const char *text, anl_eval_arg *out) {
  if (strcmp(text, "true") == 0 || strcmp(text, "false") == 0) {
    out->is_bool = true;
    out->boolean = strcmp(text, "true") == 0;
    out->integer = 0;
    return true;
  }
  errno = 0;
  char *end = NULL;
  uint64_t value = 0;
  if (text[0] == '-') {
    long long signed_value = strtoll(text, &end, 0);
    if (errno != 0 || end == text || *end != '\0') {
      return false;
    }
    value = (uint64_t)signed_value;
  } else {
    value = strtoull(text, &end, 0);
    if (errno != 0 || end == text || *end != '\0') {
      return false;
    }
  }
  out->is_bool = false;
  out->boolean = false;
  out->integer = value;
  return true;
}

static int fmt_file(const char *path, const char *out_path) {
  anl_buf src; anl_buf_init(&src);
  anl_status status = read_file(path, &src);
  if (status != ANL_OK) {
    fprintf(stderr, "anlangc: cannot read '%s': %s\n", path, anl_status_name(status));
    anl_buf_free(&src); return 1;
  }
  anl_arena arena; anl_arena_init(&arena, 0);
  anl_diag_list diags; anl_diag_list_init(&diags);
  anl_buf out; anl_buf_init(&out);
  const char *text = src.data ? (const char *)src.data : "";
  status = anl_sexpr_format(&arena, text, src.len, path_has_suffix(path, ".anl"),
                           &out, &diags);
  int rc = 0;
  if (status != ANL_OK) {
    report_diags(stderr, text, src.len, &diags, "fmt failed", status);
    rc = 1;
  } else if (out_path != NULL && strcmp(out_path, "-") != 0) {
    FILE *f = fopen(out_path, "wb");
    if (!f) { fprintf(stderr, "anlangc: cannot write '%s'\n", out_path); rc = 1; }
    else { fwrite(out.data, 1, out.len, f); fclose(f); }
  } else if (out.len > 0) {
    fwrite(out.data, 1, out.len, stdout);
  }
  anl_buf_free(&out); anl_diag_list_free(&diags); anl_arena_destroy(&arena);
  anl_buf_free(&src);
  return rc;
}

static int summary_file(const char *path, const char *filter) {
  if (verify_interfaces_once(path) != 0) return 1;
  anl_arena arena; anl_arena_init(&arena, 0);
  anl_diag_list diags; anl_diag_list_init(&diags);
  anl_buf raw, lowered;
  const char *text = NULL, *diag_text = NULL;
  size_t text_len = 0, diag_len = 0;
  anl_status status = load_core_source(path, &arena, &raw, &lowered, &diags,
                                      &text, &text_len, &diag_text, &diag_len);
  anl_core_module module; anl_checked_program *program = NULL;
  if (status == ANL_OK)
    status = anl_core_parse(&arena, text, text_len, &module, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program(&arena, &module, &diags, &program);
  if (status == ANL_OK) status = anl_core_validate(program, &diags);
  anl_buf json; anl_buf_init(&json);
  if (status == ANL_OK)
    status = anl_core_summary_json(&arena, &module, filter, &json, &diags);
  int rc = 0;
  if (status != ANL_OK) {
    report_diags(stderr, diag_text, diag_len, &diags, "summary failed", status);
    rc = 1;
  } else if (json.len > 0) {
    fwrite(json.data, 1, json.len, stdout);
  }
  anl_buf_free(&json);
  anl_diag_list_free(&diags);
  anl_buf_free(&raw); anl_buf_free(&lowered);
  anl_arena_destroy(&arena);
  return rc;
}

static int anhi_file(const char *path, const char *out_path) {
  if (verify_interfaces_once(path) != 0) return 1;
  anl_arena arena; anl_arena_init(&arena, 0);
  anl_diag_list diags; anl_diag_list_init(&diags);
  anl_buf raw, lowered;
  const char *text = NULL, *diag_text = NULL;
  size_t text_len = 0, diag_len = 0;
  anl_status status = load_core_source(path, &arena, &raw, &lowered, &diags,
                                      &text, &text_len, &diag_text, &diag_len);
  anl_core_module module; anl_checked_program *program = NULL;
  if (status == ANL_OK)
    status = anl_core_parse(&arena, text, text_len, &module, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program(&arena, &module, &diags, &program);
  if (status == ANL_OK) status = anl_core_validate(program, &diags);
  if (status == ANL_OK && !anh_check_public_closure_interface(&diags, &module))
    status = ANL_ERR_CHECK;
  anl_buf summary; anl_buf_init(&summary);
  if (status == ANL_OK)
    status = anl_core_summary_json(&arena, &module, NULL, &summary, &diags);
  int rc = 0;
  if (status != ANL_OK) {
    report_diags(stderr, diag_text, diag_len, &diags, "anhi failed", status);
    rc = 1;
  } else {
    anl_buf out; anl_buf_init(&out);
    const char *prefix = "{\"anhi\":1,\"schema\":\"anlang.interface/1\",";
    anl_buf_append(&out, prefix, strlen(prefix));
    size_t start = 1, end = summary.len;
    while (end > start && (summary.data[end - 1u] == '\n' || summary.data[end - 1u] == '\r' || summary.data[end - 1u] == ' ')) end--;
    if (end > start && summary.data[end - 1u] == '}') end--;
    if (end > start) anl_buf_append(&out, (const char *)summary.data + start, end - start);
    anl_buf_append_byte(&out, '}');
    if (out_path) {
      if (!anl_write_file_atomic(
              out_path,
              out.data != NULL ? (const void *)out.data : (const void *)"",
              out.len)) {
        fprintf(stderr, "anlangc: cannot write '%s'\n", out_path);
        rc = 1;
      }
    } else if (out.len > 0) {
      fwrite(out.data, 1, out.len, stdout);
    }
    anl_buf_free(&out);
  }
  anl_buf_free(&summary);
  anl_diag_list_free(&diags);
  anl_buf_free(&raw); anl_buf_free(&lowered);
  anl_arena_destroy(&arena);
  return rc;
}

static bool anh_puts(anl_buf *o, const char *s) {
  return anl_buf_append(o, s, strlen(s));
}

static void diag_line_col(const char *text, size_t len, size_t off,
                          size_t *line, size_t *column) {
  size_t ln = 1;
  size_t col = 1;
  if (text != NULL) {
    size_t stop = off < len ? off : len;
    for (size_t i = 0; i < stop; ++i) {
      if (text[i] == '\n') {
        ln += 1;
        col = 1;
      } else {
        col += 1;
      }
    }
  }
  *line = ln;
  *column = col;
}

static bool anh_form(const anl_sexpr *e, const char *h) {
  if (!e || e->kind != ANL_SEXPR_LIST || e->as.list.len == 0 ||
      e->as.list.items[0]->kind != ANL_SEXPR_ATOM) return false;
  size_t n = strlen(h);
  return e->as.list.items[0]->as.atom.len == n &&
         memcmp(e->as.list.items[0]->as.atom.data, h, n) == 0;
}

static bool anh_atom_eq(const anl_sexpr *e, const char *s) {
  if (!e || e->kind != ANL_SEXPR_ATOM) return false;
  size_t n = strlen(s);
  return e->as.atom.len == n && memcmp(e->as.atom.data, s, n) == 0;
}

static bool anh_write_string(anl_buf *o, const char *s, size_t n) {
  if (!anl_buf_append_byte(o, (unsigned char)'"')) return false;
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c == '"' || c == '\\') {
      if (!anl_buf_append_byte(o, (unsigned char)'\\') ||
          !anl_buf_append_byte(o, c)) return false;
    } else if (c == '\n') {
      if (!anh_puts(o, "\\n")) return false;
    } else if (c == '\t') {
      if (!anh_puts(o, "\\t")) return false;
    } else if (c == '\r') {
      if (!anh_puts(o, "\\r")) return false;
    } else if (c < 32) {
      if (!anl_buf_append_byte(o, (unsigned char)'?')) return false;
    } else if (!anl_buf_append_byte(o, c)) {
      return false;
    }
  }
  return anl_buf_append_byte(o, (unsigned char)'"');
}

static bool anh_write_expr(anl_buf *o, const anl_sexpr *e, size_t depth) {
  if (!e || depth > 256u) return false;
  if (e->kind == ANL_SEXPR_ATOM) {
    return anl_buf_append(o, e->as.atom.data, e->as.atom.len);
  }
  if (e->kind == ANL_SEXPR_STRING) {
    return anh_write_string(o, e->as.string.data, e->as.string.len);
  }
  if (e->kind != ANL_SEXPR_LIST) return false;
  if (!anl_buf_append_byte(o, (unsigned char)'(')) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0 && !anl_buf_append_byte(o, (unsigned char)' ')) return false;
    if (!anh_write_expr(o, e->as.list.items[i], depth + 1u)) return false;
  }
  return anl_buf_append_byte(o, (unsigned char)')');
}

static bool anh_valid_type_expr(const anl_sexpr *e, size_t depth);
static bool anh_valid_body_expr(const anl_sexpr *e, size_t depth);

typedef struct anh_priv_name {
  const char *s;
  size_t len;
  struct anh_priv_name *next;
} anh_priv_name;

typedef struct anh_private_generics {
  anh_priv_name *types;
  anh_priv_name *fns;
  const char *visited[64];
  size_t visited_count;
  anl_diag_list *diags;
  anl_status status;
} anh_private_generics;

static bool anh_priv_push(anl_arena *arena, anh_priv_name **head,
                          const anl_sexpr *atom) {
  if (!atom || atom->kind != ANL_SEXPR_ATOM) return true;
  char *copy = (char *)anl_arena_alloc(arena, atom->as.atom.len + 1u, 1);
  anh_priv_name *node = (anh_priv_name *)anl_arena_alloc(
      arena, sizeof *node, _Alignof(anh_priv_name));
  if (!copy || !node) return false;
  memcpy(copy, atom->as.atom.data, atom->as.atom.len);
  copy[atom->as.atom.len] = '\0';
  node->s = copy;
  node->len = atom->as.atom.len;
  node->next = *head;
  *head = node;
  return true;
}

static bool anh_priv_has(const anh_priv_name *head, const anl_sexpr *atom) {
  if (!atom || atom->kind != ANL_SEXPR_ATOM) return false;
  for (const anh_priv_name *n = head; n; n = n->next) {
    if (n->len == atom->as.atom.len &&
        memcmp(n->s, atom->as.atom.data, atom->as.atom.len) == 0)
      return true;
  }
  return false;
}

static bool anh_decl_has_form(const anl_sexpr *decl, const char *name) {
  if (!decl || decl->kind != ANL_SEXPR_LIST) return false;
  for (size_t i = 1; i < decl->as.list.len; ++i)
    if (anh_form(decl->as.list.items[i], name)) return true;
  return false;
}

typedef struct native_dep_info {
  char *module_id;
  char *contract_hash;
  char *codegen_hash;
  char *bin_path;
  char *abi_symbol;
  bool dynamic;
} native_dep_info;

typedef struct native_source_info {
  anh_priv_name *private_fns;
  anh_priv_name *private_types;
  char *export_names[512];
  const char *exports[512];
  size_t export_count;
  const char *type_exports[512];
  size_t type_export_count;
  native_dep_info deps[64];
  size_t dep_count;
  bool has_import;
  bool has_coro;
  bool public_generic;
  bool public_trait;
  bool public_trait_object;
  bool public_closure;
  char generic_kind[16];
  char generic_name[128];
  char trait_name[128];
  bool ok;
} native_source_info;

typedef struct native_scan_visited {
  const char *paths[64];
  size_t count;
} native_scan_visited;

typedef struct native_dep_stack {
  const char *ids[65];
  size_t count;
} native_dep_stack;

static bool native_lib_find_binary(const char *anh_path, char *out,
                                   size_t cap, char *err, size_t errcap);
static bool native_scan_import_anh(anl_arena *arena, const char *import_path,
                                   const char *resolved,
                                   native_source_info *info,
                                   native_dep_stack *stack,
                                   const char *root_module_id,
                                   char *err, size_t errcap);
static int native_dep_info_cmp(const void *a, const void *b);

static bool native_name_in_list(const char *const *names, size_t count,
                                const anl_sexpr *atom) {
  if (atom == NULL || atom->kind != ANL_SEXPR_ATOM) return false;
  for (size_t i = 0; i < count; ++i) {
    const char *name = names[i];
    if (name == NULL) continue;
    if (strlen(name) == atom->as.atom.len &&
        memcmp(name, atom->as.atom.data, atom->as.atom.len) == 0) {
      return true;
    }
  }
  return false;
}

static bool native_fn_exported_info(const native_source_info *info,
                                    const anl_sexpr *name) {
  if (info == NULL) return false;
  return native_name_in_list(info->exports, info->export_count, name);
}

static bool native_type_exported_info(const native_source_info *info,
                                      const anl_sexpr *name) {
  if (info == NULL) return false;
  return native_name_in_list(info->type_exports, info->type_export_count,
                             name);
}

static char *native_dup_atom(anl_arena *arena, const anl_sexpr *atom) {
  if (!atom || atom->kind != ANL_SEXPR_ATOM) return NULL;
  return anl_arena_strndup(arena, atom->as.atom.data, atom->as.atom.len);
}

static bool native_type_contains_dyn(const anl_sexpr *e) {
  if (e == NULL || e->kind != ANL_SEXPR_LIST || e->as.list.len == 0) {
    return false;
  }
  if (e->as.list.len >= 2u &&
      e->as.list.items[0]->kind == ANL_SEXPR_ATOM &&
      anh_atom_eq(e->as.list.items[0], "dyn")) {
    return true;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (native_type_contains_dyn(e->as.list.items[i])) return true;
  }
  return false;
}

static bool native_type_contains_closure(const anl_sexpr *e) {
  if (e == NULL || e->kind != ANL_SEXPR_LIST || e->as.list.len == 0) {
    return false;
  }
  if (e->as.list.items[0]->kind == ANL_SEXPR_ATOM &&
      (anh_atom_eq(e->as.list.items[0], "closure") ||
       anh_atom_eq(e->as.list.items[0], "capture-env"))) {
    return true;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (native_type_contains_closure(e->as.list.items[i])) return true;
  }
  return false;
}

/* Returns 1 when the path was newly added, 0 when it was already visited,
   and -1 on allocation failure. */
static int native_scan_visited_add(anl_arena *arena, native_scan_visited *v,
                                   const char *path) {
  char *canon = realpath(path, NULL);
  const char *key = canon != NULL ? canon : path;
  for (size_t i = 0; i < v->count; ++i) {
    if (strcmp(v->paths[i], key) == 0) {
      free(canon);
      return 0;
    }
  }
  if (v->count >= 64u) {
    free(canon);
    return 0;
  }
  size_t n = strlen(key);
  char *copy = (char *)anl_arena_alloc(arena, n + 1u, 1);
  if (copy == NULL) {
    free(canon);
    return -1;
  }
  memcpy(copy, key, n + 1u);
  v->paths[v->count++] = copy;
  free(canon);
  return 1;
}

static bool native_scan_source_rec(anl_arena *arena, const char *path,
                                   bool is_root, native_source_info *info,
                                   native_scan_visited *visited,
                                   native_dep_stack *dep_stack,
                                   const char *root_module_id, int depth,
                                   char *err, size_t errcap) {
  if (depth > 32) {
    snprintf(err, errcap, "native module %s: import nesting is too deep",
             path);
    return false;
  }
  int added = native_scan_visited_add(arena, visited, path);
  if (added < 0) {
    snprintf(err, errcap, "out of memory");
    return false;
  }
  if (added == 0) return true;
  if (!path_has_suffix(path, ".anl")) {
    if (is_root) {
      snprintf(err, errcap, "native ABI v1 requires .anl source input");
      return false;
    }
    return true;
  }
  anl_buf raw;
  anl_buf_init(&raw);
  if (read_file(path, &raw) != ANL_OK) {
    anl_buf_free(&raw);
    if (!is_root) return true;
    snprintf(err, errcap, "cannot read source file");
    return false;
  }
  char *text = (char *)anl_arena_alloc(arena, raw.len + 1u, 1);
  if (text == NULL) {
    anl_buf_free(&raw);
    snprintf(err, errcap, "out of memory");
    return false;
  }
  if (raw.len > 0) memcpy(text, raw.data, raw.len);
  text[raw.len] = '\0';
  size_t text_len = raw.len;
  anl_buf_free(&raw);
  anl_sexpr *root = NULL;
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_status st = anl_sexpr_parse_comments(arena, text, text_len, &root, &diags);
  anl_diag_list_free(&diags);
  if (st != ANL_OK || root == NULL || root->kind != ANL_SEXPR_LIST ||
      root->as.list.len < 3 || !anh_atom_eq(root->as.list.items[0], "anl") ||
      !anh_atom_eq(root->as.list.items[1], "1")) {
    if (!is_root) return true;
    snprintf(err, errcap, "invalid .anl source");
    return false;
  }
  char *local_root_id = (char *)root_module_id;
  if (is_root && local_root_id == NULL) {
    for (size_t i = 2; i < root->as.list.len; ++i) {
      const anl_sexpr *item = root->as.list.items[i];
      if (anh_form(item, "module") && item->as.list.len >= 2u &&
          item->as.list.items[1]->kind == ANL_SEXPR_ATOM) {
        local_root_id = native_dup_atom(arena, item->as.list.items[1]);
        break;
      }
    }
  }
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (anh_form(item, "import")) {
      info->has_import = true;
      const anl_sexpr *str = item->as.list.len >= 2
                                 ? item->as.list.items[1] : NULL;
      if (str == NULL || str->kind != ANL_SEXPR_STRING) continue;
      size_t line = 1, col = 1;
      diag_line_col(text, text_len, str->span.start, &line, &col);
      char *resolved = NULL;
      anl_diag_list rdiags;
      anl_diag_list_init(&rdiags);
      anl_status rst = anl_resolve_import_at(
          arena, &g_cli_import_context, path, str->as.string.data,
          str->as.string.len, line, col, &resolved, &rdiags);
      anl_diag_list_free(&rdiags);
      if (rst == ANL_ERR_OOM) {
        snprintf(err, errcap, "out of memory");
        return false;
      }
      if (rst != ANL_OK || resolved == NULL) {
        /* Resolution diagnostics are reported by the frontend expansion. */
        continue;
      }
      if (path_has_suffix(resolved, ".anh")) {
        if (!native_scan_import_anh(arena, path, resolved, info, dep_stack,
                                    local_root_id, err, errcap)) {
          return false;
        }
        continue;
      }
      if (access(resolved, R_OK) != 0) continue;
      if (!native_scan_source_rec(arena, resolved, false, info, visited,
                                  dep_stack, local_root_id, depth + 1, err,
                                  errcap)) {
        return false;
      }
      continue;
    }
    if (anh_form(item, "coro")) {
      info->has_coro = true;
      continue;
    }
    if (anh_form(item, "trait") || anh_form(item, "impl")) {
      if (!info->public_trait) {
        const anl_sexpr *tn = item->as.list.len >= 2 &&
                item->as.list.items[1]->kind == ANL_SEXPR_ATOM
            ? item->as.list.items[1] : NULL;
        if (tn != NULL) {
          size_t n = tn->as.atom.len < sizeof info->trait_name - 1u
                         ? tn->as.atom.len : sizeof info->trait_name - 1u;
          memcpy(info->trait_name, tn->as.atom.data, n);
          info->trait_name[n] = '\0';
        } else {
          snprintf(info->trait_name, sizeof info->trait_name, "?");
        }
      }
      info->public_trait = true;
      continue;
    }
    if (anh_form(item, "type") && item->as.list.len >= 3 &&
        item->as.list.items[2]->kind == ANL_SEXPR_ATOM) {
      const anl_sexpr *name = item->as.list.items[2];
      bool priv = anh_decl_has_form(item, "private");
      bool generic = anh_decl_has_form(item, "type-params");
      if (priv) {
        if (is_root &&
            !anh_priv_push(arena, &info->private_types, name)) {
          snprintf(err, errcap, "out of memory");
          return false;
        }
      } else if (generic) {
        if (!info->public_generic) {
          snprintf(info->generic_kind, sizeof info->generic_kind, "type");
          snprintf(info->generic_name, sizeof info->generic_name, "%.*s",
                   (int)name->as.atom.len, name->as.atom.data);
        }
        info->public_generic = true;
      } else if (is_root) {
        if (info->type_export_count >= 512u) {
          snprintf(err, errcap, "too many native type exports");
          return false;
        }
        char *copy = native_dup_atom(arena, name);
        if (copy == NULL) {
          snprintf(err, errcap, "out of memory");
          return false;
        }
        info->type_exports[info->type_export_count++] = copy;
        for (size_t j = 3u; j < item->as.list.len; ++j) {
          const anl_sexpr *part = item->as.list.items[j];
          if ((anh_form(part, "field") || anh_form(part, "variant")) &&
              native_type_contains_closure(part)) {
            info->public_closure = true;
          }
        }
      }
      continue;
    }
    if (anh_form(item, "fn") && item->as.list.len >= 2 &&
        item->as.list.items[1]->kind == ANL_SEXPR_ATOM) {
      const anl_sexpr *name = item->as.list.items[1];
      bool priv = anh_decl_has_form(item, "private");
      bool generic = anh_decl_has_form(item, "type-params");
      if (priv) {
        if (is_root && !anh_priv_push(arena, &info->private_fns, name)) {
          snprintf(err, errcap, "out of memory");
          return false;
        }
      } else if (generic) {
        if (!info->public_generic) {
          snprintf(info->generic_kind, sizeof info->generic_kind, "function");
          snprintf(info->generic_name, sizeof info->generic_name, "%.*s",
                   (int)name->as.atom.len, name->as.atom.data);
        }
        info->public_generic = true;
      } else if (is_root && !anh_atom_eq(name, "main")) {
        for (size_t j = 2; j < item->as.list.len; ++j) {
          const anl_sexpr *part = item->as.list.items[j];
          if ((anh_form(part, "params") || anh_form(part, "ret")) &&
              native_type_contains_dyn(part)) {
            info->public_trait_object = true;
          }
          if ((anh_form(part, "params") || anh_form(part, "ret")) &&
              native_type_contains_closure(part)) {
            info->public_closure = true;
          }
        }
        if (info->export_count >= 512u) {
          snprintf(err, errcap, "too many native exports");
          return false;
        }
        char *copy = native_dup_atom(arena, name);
        if (copy == NULL) {
          snprintf(err, errcap, "out of memory");
          return false;
        }
        info->export_names[info->export_count] = copy;
        info->exports[info->export_count] = copy;
        info->export_count += 1u;
      }
      continue;
    }
  }
  info->ok = true;
  return true;
}

static int native_dep_info_cmp(const void *a, const void *b) {
  const native_dep_info *x = (const native_dep_info *)a;
  const native_dep_info *y = (const native_dep_info *)b;
  return strcmp(x->module_id != NULL ? x->module_id : "",
                y->module_id != NULL ? y->module_id : "");
}

static bool native_scan_source(anl_arena *arena, const char *path,
                               native_source_info *info, char *err,
                               size_t errcap) {
  memset(info, 0, sizeof *info);
  if (arena == NULL || path == NULL) return false;
  native_scan_visited visited;
  memset(&visited, 0, sizeof visited);
  native_dep_stack dep_stack;
  memset(&dep_stack, 0, sizeof dep_stack);
  bool ok = native_scan_source_rec(arena, path, true, info, &visited,
                                   &dep_stack, NULL, 0, err, errcap);
  if (ok && info->dep_count > 1u) {
    qsort(info->deps, info->dep_count, sizeof info->deps[0],
          native_dep_info_cmp);
  }
  return ok;
}

static bool native_source_check_supported(const native_source_info *info,
                                          const char *path, char *err,
                                          size_t errcap) {
  if (info->has_coro) {
    snprintf(err, errcap,
             "native module %s: coroutines are not supported in native ABI v1",
             path);
    return false;
  }
  if (info->public_trait_object) {
    snprintf(err, errcap,
             "native module %s: trait-object type is not allowed in C ABI "
             "signatures",
             path);
    return false;
  }
  if (info->public_closure) {
    snprintf(err, errcap,
             "native module %s: closure types are not allowed in module "
             "interfaces in this version",
             path);
    return false;
  }
  if (info->public_trait) {
    snprintf(err, errcap,
             "native module %s: public trait %s is not supported in "
             "native ABI v1",
             path, info->trait_name);
    return false;
  }
  if (info->public_generic) {
    snprintf(err, errcap,
             "native module %s: public generic %s %s is not supported in "
             "native ABI v1",
             path, info->generic_kind, info->generic_name);
    return false;
  }
  return true;
}

static bool anh_scan_private_file(anl_arena *arena,
                                  anh_private_generics *priv,
                                  const char *path, int depth) {
  if (depth > 32) return true;
  char *canon = realpath(path, NULL);
  const char *key = canon != NULL ? canon : path;
  for (size_t i = 0; i < priv->visited_count; ++i) {
    if (strcmp(priv->visited[i], key) == 0) {
      free(canon);
      return true;
    }
  }
  if (priv->visited_count < 64u) {
    size_t kl = strlen(key);
    char *copy = (char *)anl_arena_alloc(arena, kl + 1u, 1);
    if (copy == NULL) { free(canon); return false; }
    memcpy(copy, key, kl + 1u);
    priv->visited[priv->visited_count++] = copy;
  }
  anl_buf src;
  anl_buf_init(&src);
  if (read_file(path, &src) != ANL_OK) {
    anl_buf_free(&src);
    free(canon);
    return true;
  }
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_sexpr *root = NULL;
  const char *text = src.data != NULL ? (const char *)src.data : "";
  anl_status st = anl_sexpr_parse_comments(arena, text, src.len, &root, &diags);
  bool ok = true;
  if (st == ANL_OK && root != NULL && root->kind == ANL_SEXPR_LIST) {
    for (size_t i = 2; i < root->as.list.len && ok; ++i) {
      const anl_sexpr *item = root->as.list.items[i];
      if (!item || item->kind != ANL_SEXPR_LIST || item->as.list.len < 2)
        continue;
      if (anh_form(item, "type")) {
        if (item->as.list.len >= 3 &&
            anh_decl_has_form(item, "private") &&
            anh_decl_has_form(item, "type-params"))
          ok = anh_priv_push(arena, &priv->types, item->as.list.items[2]);
      } else if (anh_form(item, "fn")) {
        if (anh_decl_has_form(item, "private") &&
            anh_decl_has_form(item, "type-params"))
          ok = anh_priv_push(arena, &priv->fns, item->as.list.items[1]);
      } else if (anh_form(item, "import") && item->as.list.len >= 2) {
        const anl_sexpr *str = item->as.list.items[1];
        if (str != NULL && str->kind == ANL_SEXPR_STRING) {
          size_t line = 1;
          size_t col = 1;
          diag_line_col(text, src.len, str->span.start, &line, &col);
          char *resolved = NULL;
          size_t diag_before =
              priv->diags != NULL ? priv->diags->len : 0u;
          anl_status rst = anl_resolve_import_at(
              arena, &g_cli_import_context, path, str->as.string.data,
              str->as.string.len, line, col, &resolved, priv->diags);
          if (rst != ANL_OK) {
            if (priv->diags != NULL && priv->diags->len > diag_before) {
              priv->diags->items[diag_before].span.start = str->span.start;
              priv->diags->items[diag_before].span.end = str->span.end;
            }
            if (g_cli_import_context.manifest != NULL) {
              priv->status = rst;
              ok = false;
              break;
            }
          } else if (resolved != NULL &&
                     path_has_suffix(resolved, ".anl")) {
            ok = anh_scan_private_file(arena, priv, resolved, depth + 1);
          }
        }
      }
    }
  }
  anl_diag_list_free(&diags);
  anl_buf_free(&src);
  free(canon);
  return ok;
}

static const anl_sexpr *anh_find_child(const anl_sexpr *form, const char *name) {
  if (!form || form->kind != ANL_SEXPR_LIST) return NULL;
  for (size_t i = 2; i < form->as.list.len; ++i) {
    if (anh_form(form->as.list.items[i], name)) return form->as.list.items[i];
  }
  return NULL;
}

static bool anh_type_is_generic(const anl_sexpr *t) {
  if (!t || t->kind != ANL_SEXPR_LIST) return false;
  for (size_t i = 3; i < t->as.list.len; ++i)
    if (anh_form(t->as.list.items[i], "type-params")) return true;
  return false;
}

static bool anh_fn_is_generic(const anl_sexpr *fn) {
  if (!fn || fn->kind != ANL_SEXPR_LIST) return false;
  for (size_t i = 2; i < fn->as.list.len; ++i)
    if (anh_form(fn->as.list.items[i], "type-params")) return true;
  return false;
}

static bool anh_valid_name_atom(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_ATOM && e->as.atom.len > 0;
}

static bool anh_valid_ident_atom(const anl_sexpr *e) {
  if (!anh_valid_name_atom(e)) return false;
  unsigned char c0 = (unsigned char)e->as.atom.data[0];
  if (!((c0 >= 'A' && c0 <= 'Z') || (c0 >= 'a' && c0 <= 'z'))) return false;
  for (size_t i = 1; i < e->as.atom.len; ++i) {
    unsigned char c = (unsigned char)e->as.atom.data[i];
    if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
          (c >= '0' && c <= '9') || c == '_'))
      return false;
  }
  return true;
}

static bool anh_valid_type_params_form(const anl_sexpr *p) {
  if (!anh_form(p, "type-params") || p->as.list.len != 2u) return false;
  const anl_sexpr *inner = p->as.list.items[1];
  if (!inner || inner->kind != ANL_SEXPR_LIST || inner->as.list.len == 0)
    return false;
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *a = inner->as.list.items[i];
    if (!anh_valid_ident_atom(a)) return false;
    for (size_t j = 0; j < i; ++j) {
      const anl_sexpr *b = inner->as.list.items[j];
      if (a->as.atom.len == b->as.atom.len &&
          memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0)
        return false;
    }
  }
  return true;
}

static bool anh_valid_repr_form(const anl_sexpr *r) {
  if (!anh_form(r, "repr") || r->as.list.len < 2 || r->as.list.len > 3)
    return false;
  if (!anh_atom_eq(r->as.list.items[1], "c")) return false;
  if (r->as.list.len == 3 && !anh_atom_eq(r->as.list.items[2], "packed"))
    return false;
  return true;
}

static bool anh_valid_body_expr(const anl_sexpr *e, size_t depth) {
  if (!e || depth > 256u) return false;
  if (e->kind == ANL_SEXPR_ATOM || e->kind == ANL_SEXPR_STRING) return true;
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0) return false;
  for (size_t i = 0; i < e->as.list.len; ++i)
    if (!anh_valid_body_expr(e->as.list.items[i], depth + 1u)) return false;
  return true;
}
static bool anh_valid_template_type(const anl_sexpr *t) {
  if (!anh_form(t, "type") || t->as.list.len < 5u) return false;
  const anl_sexpr *kind = t->as.list.items[1];
  if (!anh_atom_eq(kind, "struct") && !anh_atom_eq(kind, "enum")) return false;
  if (!anh_valid_ident_atom(t->as.list.items[2])) return false;
  if (!anh_valid_type_params_form(t->as.list.items[3])) return false;
  bool is_struct = anh_atom_eq(kind, "struct");
  size_t i = 4;
  if (i < t->as.list.len && anh_form(t->as.list.items[i], "repr")) {
    if (!is_struct || !anh_valid_repr_form(t->as.list.items[i])) return false;
    i += 1u;
  }
  if (i >= t->as.list.len) return false;
  for (; i < t->as.list.len; ++i) {
    const anl_sexpr *part = t->as.list.items[i];
    if (anh_form(part, "type-params") || anh_form(part, "repr")) return false;
    if (is_struct) {
      if (!anh_form(part, "field") || part->as.list.len != 3u ||
          !anh_valid_name_atom(part->as.list.items[1]) ||
          !anh_valid_type_expr(part->as.list.items[2], 0))
        return false;
      for (size_t j = 4; j < i; ++j) {
        const anl_sexpr *prev = t->as.list.items[j];
        if (anh_form(prev, "field") && prev->as.list.len == 3u &&
            prev->as.list.items[1]->as.atom.len ==
                part->as.list.items[1]->as.atom.len &&
            memcmp(prev->as.list.items[1]->as.atom.data,
                   part->as.list.items[1]->as.atom.data,
                   part->as.list.items[1]->as.atom.len) == 0)
          return false;
      }
    } else {
      if (!anh_form(part, "variant") || part->as.list.len < 2u ||
          !anh_valid_name_atom(part->as.list.items[1]))
        return false;
      for (size_t j = 2; j < part->as.list.len; ++j) {
        const anl_sexpr *f = part->as.list.items[j];
        if (!anh_form(f, "field") || f->as.list.len != 3u ||
            !anh_valid_name_atom(f->as.list.items[1]) ||
            !anh_valid_type_expr(f->as.list.items[2], 0))
          return false;
      }
      for (size_t j = 4; j < i; ++j) {
        const anl_sexpr *prev = t->as.list.items[j];
        if (anh_form(prev, "variant") && prev->as.list.len >= 2u &&
            prev->as.list.items[1]->kind == ANL_SEXPR_ATOM &&
            prev->as.list.items[1]->as.atom.len ==
                part->as.list.items[1]->as.atom.len &&
            memcmp(prev->as.list.items[1]->as.atom.data,
                   part->as.list.items[1]->as.atom.data,
                   part->as.list.items[1]->as.atom.len) == 0)
          return false;
      }
    }
  }
  return true;
}

static bool anh_valid_locals_list(const anl_sexpr *form) {
  if (!anh_form(form, "locals")) return false;
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *l = form->as.list.items[i];
    if (!l || l->kind != ANL_SEXPR_LIST || l->as.list.len != 2u ||
        !anh_valid_name_atom(l->as.list.items[0]) ||
        !anh_valid_type_expr(l->as.list.items[1], 0))
      return false;
  }
  return true;
}

static bool anh_valid_blocks_list(const anl_sexpr *form) {
  if (!anh_form(form, "blocks") || form->as.list.len < 2u) return false;
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *b = form->as.list.items[i];
    if (!anh_form(b, "block") || b->as.list.len < 3u ||
        !anh_valid_name_atom(b->as.list.items[1]))
      return false;
    if (b->as.list.items[1]->kind == ANL_SEXPR_ATOM &&
        b->as.list.items[1]->as.atom.len > 0 &&
        b->as.list.items[1]->as.atom.data[0] != '@')
      return false;
    for (size_t j = 2; j < b->as.list.len; ++j)
      if (!anh_valid_body_expr(b->as.list.items[j], 0)) return false;
  }
  return true;
}

static bool anh_valid_template_fn(const anl_sexpr *fn) {
  if (!anh_form(fn, "fn") || fn->as.list.len < 2u ||
      !anh_valid_name_atom(fn->as.list.items[1]))
    return false;
  bool seen_tparams = false, seen_regions = false, seen_outlives = false;
  bool seen_params = false, seen_ret = false, seen_eff = false;
  bool seen_doc = false, seen_inline = false, seen_safety = false;
  bool seen_locals = false, seen_blocks = false;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *c = fn->as.list.items[i];
    if (anh_form(c, "type-params")) {
      if (seen_tparams || !anh_valid_type_params_form(c)) return false;
      seen_tparams = true;
    } else if (anh_form(c, "regions")) {
      if (seen_regions) return false;
      seen_regions = true;
      for (size_t j = 1; j < c->as.list.len; ++j)
        if (!anh_valid_name_atom(c->as.list.items[j])) return false;
    } else if (anh_form(c, "outlives")) {
      if (seen_outlives || !anh_valid_body_expr(c, 0)) return false;
      seen_outlives = true;
    } else if (anh_form(c, "params")) {
      if (seen_params) return false;
      seen_params = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        const anl_sexpr *p = c->as.list.items[j];
        if (!p || p->kind != ANL_SEXPR_LIST || p->as.list.len != 2u ||
            !anh_valid_name_atom(p->as.list.items[0]) ||
            !anh_valid_type_expr(p->as.list.items[1], 0))
          return false;
      }
    } else if (anh_form(c, "ret")) {
      if (seen_ret || c->as.list.len != 2u ||
          !anh_valid_type_expr(c->as.list.items[1], 0))
        return false;
      seen_ret = true;
    } else if (anh_form(c, "effects")) {
      if (seen_eff) return false;
      seen_eff = true;
      for (size_t j = 1; j < c->as.list.len; ++j)
        if (!anh_valid_name_atom(c->as.list.items[j])) return false;
    } else if (anh_form(c, "doc")) {
      if (seen_doc || c->as.list.len != 2u ||
          c->as.list.items[1]->kind != ANL_SEXPR_STRING)
        return false;
      seen_doc = true;
    } else if (anh_form(c, "inline")) {
      if (seen_inline || c->as.list.len != 1u) return false;
      seen_inline = true;
    } else if (anh_form(c, "safety")) {
      if (seen_safety || c->as.list.len != 2u ||
          (!anh_atom_eq(c->as.list.items[1], "safe") &&
           !anh_atom_eq(c->as.list.items[1], "unsafe")))
        return false;
      seen_safety = true;
    } else if (anh_form(c, "locals")) {
      if (seen_locals || !anh_valid_locals_list(c)) return false;
      seen_locals = true;
    } else if (anh_form(c, "blocks")) {
      if (seen_blocks || !anh_valid_blocks_list(c)) return false;
      seen_blocks = true;
    } else {
      return false;
    }
  }
  return seen_tparams && seen_params && seen_ret && seen_eff && seen_blocks;
}

static bool anh_emit_template_type_canonical(anl_buf *o, const anl_sexpr *t,
                                             bool *ok) {
  *ok = false;
  if (!anh_form(t, "type") || t->as.list.len < 5u) return false;
  const anl_sexpr *kind = t->as.list.items[1];
  const anl_sexpr *name = t->as.list.items[2];
  if (kind == NULL || kind->kind != ANL_SEXPR_ATOM ||
      name == NULL || name->kind != ANL_SEXPR_ATOM)
    return false;
  const anl_sexpr *tparams = NULL;
  const anl_sexpr *repr = NULL;
  for (size_t i = 3; i < t->as.list.len; ++i) {
    const anl_sexpr *part = t->as.list.items[i];
    if (anh_form(part, "type-params")) {
      if (tparams != NULL) return false;
      tparams = part;
    } else if (anh_form(part, "repr")) {
      if (repr != NULL) return false;
      repr = part;
    }
  }
  if (tparams == NULL) return false;
  if (!anh_puts(o, "(type ") ||
      !anl_buf_append(o, kind->as.atom.data, kind->as.atom.len) ||
      !anh_puts(o, " ") ||
      !anl_buf_append(o, name->as.atom.data, name->as.atom.len) ||
      !anh_puts(o, " ") ||
      !anh_write_expr(o, tparams, 0)) return false;
  if (repr != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, repr, 0))) return false;
  for (size_t i = 3; i < t->as.list.len; ++i) {
    const anl_sexpr *part = t->as.list.items[i];
    if (part == tparams || part == repr) continue;
    if (!anh_form(part, "field") && !anh_form(part, "variant")) return false;
    if (!anh_puts(o, " ") || !anh_write_expr(o, part, 0)) return false;
  }
  if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
  *ok = true;
  return true;
}

static bool anh_emit_template_fn_canonical(anl_buf *o, const anl_sexpr *fn,
                                           bool *ok) {
  *ok = false;
  if (!anh_form(fn, "fn") || fn->as.list.len < 2u) return false;
  const anl_sexpr *name = fn->as.list.items[1];
  if (name == NULL || name->kind != ANL_SEXPR_ATOM) return false;
  const anl_sexpr *tparams = NULL, *regions = NULL, *outlives = NULL;
  const anl_sexpr *params = NULL, *ret = NULL, *eff = NULL;
  const anl_sexpr *doc = NULL, *inl = NULL, *safety = NULL;
  const anl_sexpr *locals = NULL, *blocks = NULL;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *c = fn->as.list.items[i];
    if (anh_form(c, "type-params")) {
      if (tparams != NULL) return false;
      tparams = c;
    } else if (anh_form(c, "regions")) {
      if (regions != NULL) return false;
      regions = c;
    } else if (anh_form(c, "outlives")) {
      if (outlives != NULL) return false;
      outlives = c;
    } else if (anh_form(c, "params")) {
      if (params != NULL) return false;
      params = c;
    } else if (anh_form(c, "ret")) {
      if (ret != NULL) return false;
      ret = c;
    } else if (anh_form(c, "effects")) {
      if (eff != NULL) return false;
      eff = c;
    } else if (anh_form(c, "doc")) {
      if (doc != NULL) return false;
      doc = c;
    } else if (anh_form(c, "inline")) {
      if (inl != NULL) return false;
      inl = c;
    } else if (anh_form(c, "safety")) {
      if (safety != NULL) return false;
      safety = c;
    } else if (anh_form(c, "locals")) {
      if (locals != NULL) return false;
      locals = c;
    } else if (anh_form(c, "blocks")) {
      if (blocks != NULL) return false;
      blocks = c;
    } else {
      return false;
    }
  }
  if (tparams == NULL || params == NULL || ret == NULL || eff == NULL ||
      blocks == NULL)
    return false;
  if (!anh_puts(o, "(fn ") ||
      !anl_buf_append(o, name->as.atom.data, name->as.atom.len) ||
      !anh_puts(o, " ") ||
      !anh_write_expr(o, tparams, 0)) return false;
  if (regions != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, regions, 0))) return false;
  if (outlives != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, outlives, 0))) return false;
  if (!anh_puts(o, " ") || !anh_write_expr(o, params, 0)) return false;
  if (!anh_puts(o, " ") || !anh_write_expr(o, ret, 0)) return false;
  if (!anh_puts(o, " ") || !anh_write_expr(o, eff, 0)) return false;
  if (doc != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, doc, 0))) return false;
  if (inl != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, inl, 0))) return false;
  if (safety != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, safety, 0))) return false;
  if (locals != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, locals, 0))) return false;
  if (!anh_puts(o, " ") || !anh_write_expr(o, blocks, 0)) return false;
  if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
  *ok = true;
  return true;
}

static bool anh_source_type_ok(const anl_sexpr *t) {
  return anh_form(t, "type") && t->as.list.len >= 3 &&
         t->as.list.items[1]->kind == ANL_SEXPR_ATOM &&
         t->as.list.items[2]->kind == ANL_SEXPR_ATOM;
}

static bool anh_source_fn_ok(const anl_sexpr *fn) {
  if (!anh_form(fn, "fn") || fn->as.list.len < 2 ||
      fn->as.list.items[1]->kind != ANL_SEXPR_ATOM) {
    return false;
  }
  const anl_sexpr *name = fn->as.list.items[1];
  if (name->as.atom.len >= 12u &&
      memcmp(name->as.atom.data, "anl_closure_", 12u) == 0) {
    return false;
  }
  return true;
}

static bool anh_emit_type_canonical(anl_buf *o, const anl_sexpr *t,
                                    bool from_source) {
  (void)from_source;
  if (!t || t->kind != ANL_SEXPR_LIST || t->as.list.len < 3u) return false;
  const anl_sexpr *kind = t->as.list.items[1];
  const anl_sexpr *nm = t->as.list.items[2];
  if (!kind || kind->kind != ANL_SEXPR_ATOM ||
      !nm || nm->kind != ANL_SEXPR_ATOM) return false;
  if (!anh_puts(o, "(type ") ||
      !anl_buf_append(o, kind->as.atom.data, kind->as.atom.len) ||
      !anh_puts(o, " ") ||
      !anl_buf_append(o, nm->as.atom.data, nm->as.atom.len)) return false;
  for (size_t j = 3u; j < t->as.list.len; ++j) {
    const anl_sexpr *part = t->as.list.items[j];
    if (anh_form(part, "private") || anh_form(part, "pub") ||
        anh_form(part, "type-params")) {
      continue;
    }
    if (!anh_form(part, "field") && !anh_form(part, "variant") &&
        !anh_form(part, "repr")) {
      return false;
    }
    if (!anh_puts(o, " ") || !anh_write_expr(o, part, 0)) return false;
  }
  return anl_buf_append_byte(o, (unsigned char)')');
}

static bool anh_emit_fn_canonical(anl_buf *o, const anl_sexpr *fn,
                                  const char *name, size_t name_len,
                                  bool *ok) {
  *ok = false;
  const anl_sexpr *regions = anh_find_child(fn, "regions");
  const anl_sexpr *outlives = anh_find_child(fn, "outlives");
  const anl_sexpr *params = anh_find_child(fn, "params");
  const anl_sexpr *ret = anh_find_child(fn, "ret");
  const anl_sexpr *eff = anh_find_child(fn, "effects");
  const anl_sexpr *safety = anh_find_child(fn, "safety");
  const anl_sexpr *exp = anh_find_child(fn, "export");
  const anl_sexpr *doc = anh_find_child(fn, "doc");
  if (!anh_puts(o, "(fn ") ||
      !anl_buf_append(o, name, name_len)) return false;
  if (regions && regions->kind == ANL_SEXPR_LIST) {
    if (!anh_puts(o, " ") || !anh_write_expr(o, regions, 0)) return false;
  }
  if (outlives && outlives->kind == ANL_SEXPR_LIST) {
    if (!anh_puts(o, " ") || !anh_write_expr(o, outlives, 0)) return false;
  }
  if (!anh_puts(o, " (params")) return false;
  if (params && params->kind == ANL_SEXPR_LIST) {
    for (size_t j = 1; j < params->as.list.len; ++j) {
      const anl_sexpr *p = params->as.list.items[j];
      if (!p || p->kind != ANL_SEXPR_LIST || p->as.list.len != 2 ||
          p->as.list.items[0]->kind != ANL_SEXPR_ATOM) continue;
      if (!anh_puts(o, " (") ||
          !anl_buf_append(o, p->as.list.items[0]->as.atom.data,
                          p->as.list.items[0]->as.atom.len) ||
          !anl_buf_append_byte(o, (unsigned char)' ') ||
          !anh_write_expr(o, p->as.list.items[1], 0) ||
          !anl_buf_append_byte(o, (unsigned char)')')) return false;
    }
  }
  if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
  if (!anh_puts(o, " (ret ")) return false;
  if (ret && ret->kind == ANL_SEXPR_LIST && ret->as.list.len == 2) {
    if (!anh_write_expr(o, ret->as.list.items[1], 0)) return false;
  } else if (!anh_puts(o, "unit")) {
    return false;
  }
  if (!anh_puts(o, ") (effects")) return false;
  if (eff && eff->kind == ANL_SEXPR_LIST) {
    for (size_t j = 1; j < eff->as.list.len; ++j) {
      const anl_sexpr *e = eff->as.list.items[j];
      if (!e || e->kind != ANL_SEXPR_ATOM) continue;
      if (!anl_buf_append_byte(o, (unsigned char)' ') ||
          !anl_buf_append(o, e->as.atom.data, e->as.atom.len)) return false;
    }
  }
  if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
  if (safety && safety->kind == ANL_SEXPR_LIST) {
    if (!anh_puts(o, " ") || !anh_write_expr(o, safety, 0)) return false;
  }
  if (exp && exp->kind == ANL_SEXPR_LIST) {
    if (!anh_puts(o, " ") || !anh_write_expr(o, exp, 0)) return false;
  }
  if (doc && doc->kind == ANL_SEXPR_LIST && doc->as.list.len == 2 &&
      doc->as.list.items[1]->kind == ANL_SEXPR_STRING) {
    if (!anh_puts(o, " (doc ") ||
        !anh_write_string(o, doc->as.list.items[1]->as.string.data,
                          doc->as.list.items[1]->as.string.len) ||
        !anl_buf_append_byte(o, (unsigned char)')')) return false;
  }
  if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
  *ok = true;
  return true;
}

static bool anh_valid_type_expr(const anl_sexpr *e, size_t depth) {
  if (!e || depth > 256u) return false;
  if (e->kind == ANL_SEXPR_ATOM) return true;
  if (e->kind != ANL_SEXPR_LIST) return false;
  if (e->as.list.len == 0) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (!anh_valid_type_expr(e->as.list.items[i], depth + 1u)) return false;
  }
  return true;
}

static bool anh_validate_type(const anl_sexpr *t) {
  if (!anh_form(t, "type") || t->as.list.len < 3 ||
      t->as.list.items[1]->kind != ANL_SEXPR_ATOM ||
      t->as.list.items[2]->kind != ANL_SEXPR_ATOM) return false;
  const anl_sexpr *kind = t->as.list.items[1];
  if (!anh_atom_eq(kind, "struct") && !anh_atom_eq(kind, "enum") &&
      !anh_atom_eq(kind, "opaque")) return false;
  if (anh_atom_eq(kind, "opaque")) return t->as.list.len == 3;
  for (size_t i = 3; i < t->as.list.len; ++i) {
    const anl_sexpr *f = t->as.list.items[i];
    if (anh_form(f, "repr")) {
      if (!anh_atom_eq(kind, "struct") || f->as.list.len < 2 ||
          f->as.list.len > 3 || !anh_atom_eq(f->as.list.items[1], "c") ||
          (f->as.list.len == 3 && !anh_atom_eq(f->as.list.items[2], "packed")))
        return false;
    } else if (anh_form(f, "field")) {
      if (!anh_atom_eq(kind, "struct") || f->as.list.len != 3 ||
          f->as.list.items[1]->kind != ANL_SEXPR_ATOM ||
          !anh_valid_type_expr(f->as.list.items[2], 0)) return false;
    } else if (anh_form(f, "variant")) {
      if (!anh_atom_eq(kind, "enum") || f->as.list.len < 2 ||
          f->as.list.items[1]->kind != ANL_SEXPR_ATOM) return false;
      for (size_t j = 2; j < f->as.list.len; ++j) {
        const anl_sexpr *vf = f->as.list.items[j];
        if (!anh_form(vf, "field") || vf->as.list.len != 3 ||
            vf->as.list.items[1]->kind != ANL_SEXPR_ATOM ||
            !anh_valid_type_expr(vf->as.list.items[2], 0)) return false;
      }
    } else {
      return false;
    }
  }
  return true;
}

static bool anh_validate_fn(const anl_sexpr *fn) {
  if (!anh_form(fn, "fn") || fn->as.list.len < 2 ||
      fn->as.list.items[1]->kind != ANL_SEXPR_ATOM) return false;
  bool seen_params = false, seen_ret = false, seen_eff = false, seen_doc = false;
  bool seen_regions = false, seen_outlives = false, seen_safety = false;
  bool seen_export = false;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *c = fn->as.list.items[i];
    if (anh_form(c, "regions")) {
      if (seen_regions) return false;
      seen_regions = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        if (c->as.list.items[j]->kind != ANL_SEXPR_ATOM) return false;
      }
    } else if (anh_form(c, "outlives")) {
      if (seen_outlives || c->as.list.len != 3 ||
          c->as.list.items[1]->kind != ANL_SEXPR_ATOM ||
          c->as.list.items[2]->kind != ANL_SEXPR_ATOM) return false;
      seen_outlives = true;
    } else if (anh_form(c, "params")) {
      if (seen_params) return false;
      seen_params = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        const anl_sexpr *p = c->as.list.items[j];
        if (!p || p->kind != ANL_SEXPR_LIST || p->as.list.len != 2 ||
            p->as.list.items[0]->kind != ANL_SEXPR_ATOM ||
            !anh_valid_type_expr(p->as.list.items[1], 0)) return false;
      }
    } else if (anh_form(c, "ret")) {
      if (seen_ret || c->as.list.len != 2 ||
          !anh_valid_type_expr(c->as.list.items[1], 0)) return false;
      seen_ret = true;
    } else if (anh_form(c, "effects")) {
      if (seen_eff) return false;
      seen_eff = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        if (!c->as.list.items[j] ||
            c->as.list.items[j]->kind != ANL_SEXPR_ATOM) return false;
      }
    } else if (anh_form(c, "safety")) {
      if (seen_safety || c->as.list.len != 2 ||
          (!anh_atom_eq(c->as.list.items[1], "safe") &&
           !anh_atom_eq(c->as.list.items[1], "unsafe"))) return false;
      seen_safety = true;
    } else if (anh_form(c, "export")) {
      if (seen_export || c->as.list.len != 2 ||
          !anh_atom_eq(c->as.list.items[1], "c")) return false;
      seen_export = true;
    } else if (anh_form(c, "doc")) {
      if (seen_doc || c->as.list.len != 2 ||
          c->as.list.items[1]->kind != ANL_SEXPR_STRING) return false;
      seen_doc = true;
    } else {
      return false;
    }
  }
  return seen_params && seen_ret && seen_eff;
}

static bool anh_valid_trait_method(const anl_sexpr *fn) {
  if (!anh_form(fn, "fn") || fn->as.list.len < 2u ||
      !anh_valid_name_atom(fn->as.list.items[1])) return false;
  bool seen_regions = false, seen_outlives = false, seen_params = false;
  bool seen_ret = false, seen_eff = false, seen_safety = false;
  bool seen_locals = false, seen_blocks = false;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *c = fn->as.list.items[i];
    if (anh_form(c, "regions")) {
      if (seen_regions) return false;
      seen_regions = true;
      for (size_t j = 1; j < c->as.list.len; ++j)
        if (!anh_valid_name_atom(c->as.list.items[j])) return false;
    } else if (anh_form(c, "outlives")) {
      if (seen_outlives || c->as.list.len != 3u ||
          !anh_valid_name_atom(c->as.list.items[1]) ||
          !anh_valid_name_atom(c->as.list.items[2])) return false;
      seen_outlives = true;
    } else if (anh_form(c, "params")) {
      if (seen_params) return false;
      seen_params = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        const anl_sexpr *p = c->as.list.items[j];
        if (!p || p->kind != ANL_SEXPR_LIST || p->as.list.len != 2u ||
            !anh_valid_name_atom(p->as.list.items[0]) ||
            !anh_valid_type_expr(p->as.list.items[1], 0)) return false;
      }
    } else if (anh_form(c, "ret")) {
      if (seen_ret || c->as.list.len != 2u ||
          !anh_valid_type_expr(c->as.list.items[1], 0)) return false;
      seen_ret = true;
    } else if (anh_form(c, "effects")) {
      if (seen_eff) return false;
      seen_eff = true;
      for (size_t j = 1; j < c->as.list.len; ++j)
        if (!anh_valid_name_atom(c->as.list.items[j])) return false;
    } else if (anh_form(c, "safety")) {
      if (seen_safety || c->as.list.len != 2u ||
          (!anh_atom_eq(c->as.list.items[1], "safe") &&
           !anh_atom_eq(c->as.list.items[1], "unsafe"))) return false;
      seen_safety = true;
    } else if (anh_form(c, "locals")) {
      if (seen_locals || !anh_valid_locals_list(c)) return false;
      seen_locals = true;
    } else if (anh_form(c, "blocks")) {
      if (seen_blocks || !anh_valid_blocks_list(c)) return false;
      seen_blocks = true;
    } else {
      return false;
    }
  }
  return seen_params && seen_ret && seen_eff;
}

static bool anh_sp_atom(const anl_sexpr *e) {
  return e != NULL && e->kind == ANL_SEXPR_ATOM;
}

static bool anh_int_scalar_type_info(const anl_sexpr *t, unsigned *bits,
                                     bool *is_signed) {
  if (!anh_sp_atom(t)) return false;
  static const struct {
    const char *name;
    unsigned bits;
    bool is_signed;
  } table[] = {
      {"i8", 8, true},   {"i16", 16, true},  {"i32", 32, true},
      {"i64", 64, true}, {"u8", 8, false},   {"u16", 16, false},
      {"u32", 32, false}, {"u64", 64, false},
  };
  for (size_t i = 0; i < sizeof(table) / sizeof(table[0]); ++i) {
    if (anh_atom_eq(t, table[i].name)) {
      *bits = table[i].bits;
      *is_signed = table[i].is_signed;
      return true;
    }
  }
  return false;
}

static bool anh_int_literal_atom_ok(const anl_sexpr *lit) {
  if (!anh_sp_atom(lit) || lit->as.atom.len == 0u) return false;
  const char *text = lit->as.atom.data;
  const size_t len = lit->as.atom.len;
  size_t start = 0;
  bool negative = false;
  if (text[0] == '-') {
    if (len == 1u) return false;
    negative = true;
    start = 1u;
  }
  uint64_t magnitude = 0;
  for (size_t i = start; i < len; ++i) {
    unsigned char c = (unsigned char)text[i];
    if (c < '0' || c > '9') return false;
    uint64_t digit = (uint64_t)(c - '0');
    if (magnitude > (UINT64_MAX - digit) / 10u) return false;
    magnitude = magnitude * 10u + digit;
  }
  if (negative && magnitude > ((uint64_t)1u << 63u)) return false;
  return true;
}

static bool anh_valid_assoc_const_value(const anl_sexpr *type,
                                        const anl_sexpr *value) {
  unsigned bits = 0;
  bool is_signed = false;
  if (!anh_int_scalar_type_info(type, &bits, &is_signed)) return false;
  const anl_sexpr *lit = NULL;
  if (anh_sp_atom(value)) {
    lit = value;
  } else if (anh_form(value, "const") && value->as.list.len == 3u &&
             anh_sp_atom(value->as.list.items[1]) &&
             anh_sp_atom(value->as.list.items[2])) {
    const anl_sexpr *vtype = value->as.list.items[1];
    if (anh_sp_atom(type) && vtype->as.atom.len == type->as.atom.len &&
        memcmp(vtype->as.atom.data, type->as.atom.data,
               type->as.atom.len) == 0) {
      lit = value->as.list.items[2];
    }
  }
  if (lit == NULL || !anh_int_literal_atom_ok(lit)) return false;
  const char *text = lit->as.atom.data;
  const size_t len = lit->as.atom.len;
  bool negative = text[0] == '-';
  if (negative && !is_signed) return false;
  uint64_t magnitude = 0;
  for (size_t i = negative ? 1u : 0u; i < len; ++i) {
    magnitude = magnitude * 10u + (uint64_t)(text[i] - '0');
  }
  if (is_signed) {
    uint64_t min_mag = bits == 64u ? ((uint64_t)1u << 63u)
                                   : ((uint64_t)1u << (bits - 1u));
    return negative ? magnitude <= min_mag : magnitude <= min_mag - 1u;
  }
  uint64_t max_mag = bits == 64u ? UINT64_MAX
                                 : (((uint64_t)1u << bits) - 1u);
  return magnitude <= max_mag;
}

static bool anh_valid_assoc_decl(const anl_sexpr *e) {
  if (!anh_form(e, "assoc") || e->as.list.len < 3u ||
      !anh_valid_name_atom(e->as.list.items[2])) {
    return false;
  }
  if (e->as.list.len == 3u && anh_atom_eq(e->as.list.items[1], "type")) {
    return true;
  }
  if (e->as.list.len == 4u && anh_atom_eq(e->as.list.items[1], "type")) {
    return anh_valid_type_params_form(e->as.list.items[3]);
  }
  if (e->as.list.len == 5u && anh_atom_eq(e->as.list.items[1], "const")) {
    return anh_valid_assoc_const_value(e->as.list.items[3],
                                       e->as.list.items[4]);
  }
  return false;
}

static bool anh_valid_assoc_binding(const anl_sexpr *e) {
  if (!anh_form(e, "assoc") || e->as.list.len < 3u ||
      !anh_valid_name_atom(e->as.list.items[2])) {
    return false;
  }
  if (e->as.list.len == 4u && anh_atom_eq(e->as.list.items[1], "type")) {
    return anh_valid_type_expr(e->as.list.items[3], 0);
  }
  if (e->as.list.len == 5u && anh_atom_eq(e->as.list.items[1], "type")) {
    return anh_valid_type_params_form(e->as.list.items[3]) &&
           anh_valid_type_expr(e->as.list.items[4], 0);
  }
  if (e->as.list.len == 4u && anh_atom_eq(e->as.list.items[1], "const")) {
    const anl_sexpr *value = e->as.list.items[3];
    if (anh_sp_atom(value)) return anh_int_literal_atom_ok(value);
    if (anh_form(value, "const") && value->as.list.len == 3u &&
        anh_sp_atom(value->as.list.items[1]) &&
        anh_sp_atom(value->as.list.items[2])) {
      unsigned bits = 0;
      bool is_signed = false;
      return anh_int_scalar_type_info(value->as.list.items[1], &bits,
                                      &is_signed) &&
             anh_int_literal_atom_ok(value->as.list.items[2]);
    }
    return false;
  }
  return false;
}

static bool anh_valid_trait_supertrait(const anl_sexpr *e) {
  if (!anh_form(e, "supertrait") && !anh_form(e, "supertraits")) return false;
  if (e->as.list.len < 2u) return false;
  for (size_t i = 1; i < e->as.list.len; ++i) {
    if (!anh_valid_name_atom(e->as.list.items[i])) return false;
  }
  return true;
}

static bool anh_validate_trait(const anl_sexpr *t) {
  if (!anh_form(t, "trait") || t->as.list.len < 3u ||
      !anh_valid_name_atom(t->as.list.items[1])) return false;
  for (size_t i = 2; i < t->as.list.len; ++i) {
    if (!anh_valid_trait_method(t->as.list.items[i]) &&
        !anh_valid_assoc_decl(t->as.list.items[i]) &&
        !anh_valid_trait_supertrait(t->as.list.items[i])) return false;
  }
  return true;
}

static bool anh_valid_impl_bounds(const anl_sexpr *b) {
  if (!anh_form(b, "bounds") && !anh_form(b, "where")) return false;
  if (b->as.list.len < 2u) return false;
  for (size_t i = 1; i < b->as.list.len; ++i) {
    const anl_sexpr *ob = b->as.list.items[i];
    if (!ob || ob->kind != ANL_SEXPR_LIST || ob->as.list.len != 2u ||
        !anh_valid_name_atom(ob->as.list.items[0]) ||
        !anh_valid_type_expr(ob->as.list.items[1], 0)) {
      return false;
    }
  }
  return true;
}

static bool anh_valid_impl_type_params(const anl_sexpr *tp) {
  if (!anh_form(tp, "type-params") || tp->as.list.len != 2u) return false;
  const anl_sexpr *inner = tp->as.list.items[1];
  if (!inner || inner->kind != ANL_SEXPR_LIST || inner->as.list.len == 0u) {
    return false;
  }
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    if (!anh_valid_ident_atom(inner->as.list.items[i])) return false;
  }
  return true;
}

static bool anh_validate_impl(const anl_sexpr *impl) {
  if (!anh_form(impl, "impl") || impl->as.list.len < 3u) return false;
  const anl_sexpr **items = (const anl_sexpr **)impl->as.list.items;
  const size_t len = impl->as.list.len;
  size_t pos = 1;
  const anl_sexpr *tp = NULL;
  if (pos < len && anh_form(items[pos], "type-params")) {
    tp = items[pos];
    if (!anh_valid_impl_type_params(tp)) return false;
    pos += 1u;
  }
  const anl_sexpr *bounds = NULL;
  if (pos < len && (anh_form(items[pos], "bounds") ||
                    anh_form(items[pos], "where"))) {
    bounds = items[pos];
    if (!anh_valid_impl_bounds(bounds)) return false;
    pos += 1u;
  }
  if (bounds != NULL && tp == NULL) return false;
  if (pos + 2u > len || !anh_valid_name_atom(items[pos]) ||
      !anh_valid_type_expr(items[pos + 1u], 0)) return false;
  for (size_t i = pos + 2u; i < len; ++i) {
    if (!anh_valid_trait_method(items[i]) &&
        !anh_valid_assoc_binding(items[i])) return false;
  }
  return true;
}

static bool anh_emit_trait_method_canonical(anl_buf *o, const anl_sexpr *fn,
                                            bool include_body, bool *ok) {
  *ok = false;
  if (!anh_form(fn, "fn") || fn->as.list.len < 2u ||
      fn->as.list.items[1]->kind != ANL_SEXPR_ATOM) return false;
  const anl_sexpr *regions = NULL, *outlives = NULL, *params = NULL;
  const anl_sexpr *ret = NULL, *eff = NULL, *safety = NULL;
  const anl_sexpr *locals = NULL, *blocks = NULL;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *c = fn->as.list.items[i];
    if (anh_form(c, "regions")) { if (regions) return false; regions = c; }
    else if (anh_form(c, "outlives")) { if (outlives) return false; outlives = c; }
    else if (anh_form(c, "params")) { if (params) return false; params = c; }
    else if (anh_form(c, "ret")) { if (ret) return false; ret = c; }
    else if (anh_form(c, "effects")) { if (eff) return false; eff = c; }
    else if (anh_form(c, "safety")) { if (safety) return false; safety = c; }
    else if (anh_form(c, "locals")) { if (locals) return false; locals = c; }
    else if (anh_form(c, "blocks")) { if (blocks) return false; blocks = c; }
    else return false;
  }
  if (params == NULL || ret == NULL || eff == NULL) return false;
  const anl_sexpr *name = fn->as.list.items[1];
  if (!anh_puts(o, "(fn ") ||
      !anl_buf_append(o, name->as.atom.data, name->as.atom.len)) return false;
  if (regions != NULL && (!anh_puts(o, " ") || !anh_write_expr(o, regions, 0)))
    return false;
  if (outlives != NULL && (!anh_puts(o, " ") || !anh_write_expr(o, outlives, 0)))
    return false;
  if (!anh_puts(o, " ") || !anh_write_expr(o, params, 0)) return false;
  if (!anh_puts(o, " ") || !anh_write_expr(o, ret, 0)) return false;
  if (!anh_puts(o, " ") || !anh_write_expr(o, eff, 0)) return false;
  if (safety != NULL && (!anh_puts(o, " ") || !anh_write_expr(o, safety, 0)))
    return false;
  if (include_body) {
    if (locals != NULL && (!anh_puts(o, " ") || !anh_write_expr(o, locals, 0)))
      return false;
    if (blocks != NULL && (!anh_puts(o, " ") || !anh_write_expr(o, blocks, 0)))
      return false;
  }
  if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
  *ok = true;
  return true;
}

static bool anh_emit_assoc_canonical(anl_buf *o, const anl_sexpr *e,
                                     bool is_impl) {
  if (!anh_form(e, "assoc") || e->as.list.len < 3u ||
      e->as.list.items[2]->kind != ANL_SEXPR_ATOM) return false;
  if (anh_atom_eq(e->as.list.items[1], "type")) {
    if (!anh_puts(o, "(assoc type ") ||
        !anl_buf_append(o, e->as.list.items[2]->as.atom.data,
                        e->as.list.items[2]->as.atom.len)) return false;
    if (!is_impl) {
      if (e->as.list.len == 3u) {
        return anl_buf_append_byte(o, (unsigned char)')');
      }
      if (e->as.list.len != 4u ||
          !anh_valid_type_params_form(e->as.list.items[3])) return false;
      if (!anh_puts(o, " ") ||
          !anh_write_expr(o, e->as.list.items[3], 0)) return false;
      return anl_buf_append_byte(o, (unsigned char)')');
    }
    if (e->as.list.len == 4u) {
      if (!anh_puts(o, " ") ||
          !anh_write_expr(o, e->as.list.items[3], 0)) return false;
      return anl_buf_append_byte(o, (unsigned char)')');
    }
    if (e->as.list.len != 5u ||
        !anh_valid_type_params_form(e->as.list.items[3])) return false;
    if (!anh_puts(o, " ") ||
        !anh_write_expr(o, e->as.list.items[3], 0) ||
        !anh_puts(o, " ") ||
        !anh_write_expr(o, e->as.list.items[4], 0)) return false;
    return anl_buf_append_byte(o, (unsigned char)')');
  }
  if (anh_atom_eq(e->as.list.items[1], "const")) {
    if (e->as.list.len != (is_impl ? 4u : 5u)) return false;
    if (!anh_puts(o, "(assoc const ") ||
        !anl_buf_append(o, e->as.list.items[2]->as.atom.data,
                        e->as.list.items[2]->as.atom.len)) return false;
    if (!is_impl) {
      if (!anh_puts(o, " ") ||
          !anh_write_expr(o, e->as.list.items[3], 0)) {
        return false;
      }
    }
    if (!anh_puts(o, " ") ||
        !anh_write_expr(o, e->as.list.items[is_impl ? 3u : 4u], 0)) {
      return false;
    }
    return anl_buf_append_byte(o, (unsigned char)')');
  }
  return false;
}

static bool anh_emit_trait_decl_canonical(anl_buf *o, const anl_sexpr *t,
                                          bool include_bodies, bool *ok) {
  *ok = false;
  if (!anh_form(t, "trait") || t->as.list.len < 3u ||
      t->as.list.items[1]->kind != ANL_SEXPR_ATOM) return false;
  const anl_sexpr *name = t->as.list.items[1];
  if (!anh_puts(o, "(trait ") ||
      !anl_buf_append(o, name->as.atom.data, name->as.atom.len)) return false;
  for (size_t i = 2; i < t->as.list.len; ++i) {
    if (!anh_puts(o, " ")) return false;
    const anl_sexpr *child = t->as.list.items[i];
    if (anh_form(child, "assoc")) {
      if (!anh_emit_assoc_canonical(o, child, false)) return false;
    } else if (anh_form(child, "supertrait") ||
               anh_form(child, "supertraits")) {
      if (anh_valid_trait_supertrait(child) == false) return false;
      if (!anl_buf_append_byte(o, (unsigned char)'(')) return false;
      if (!anl_buf_append(o, child->as.list.items[0]->as.atom.data,
                          child->as.list.items[0]->as.atom.len)) return false;
      for (size_t j = 1; j < child->as.list.len; ++j) {
        const anl_sexpr *sup = child->as.list.items[j];
        if (!anh_puts(o, " ") ||
            !anl_buf_append(o, sup->as.atom.data, sup->as.atom.len)) {
          return false;
        }
      }
      if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
    } else {
      bool emitted = false;
      if (!anh_emit_trait_method_canonical(o, child, include_bodies,
                                           &emitted) ||
          !emitted) return false;
    }
  }
  if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
  *ok = true;
  return true;
}

static bool anh_emit_impl_decl_canonical(anl_buf *o, const anl_sexpr *impl,
                                         bool *ok) {
  *ok = false;
  if (!anh_form(impl, "impl") || impl->as.list.len < 3u) return false;
  const anl_sexpr **items = (const anl_sexpr **)impl->as.list.items;
  const size_t len = impl->as.list.len;
  size_t pos = 1;
  const anl_sexpr *tp = NULL;
  if (pos < len && anh_form(items[pos], "type-params")) {
    tp = items[pos++];
  }
  const anl_sexpr *bounds = NULL;
  if (pos < len && (anh_form(items[pos], "bounds") ||
                    anh_form(items[pos], "where"))) {
    bounds = items[pos++];
  }
  if (pos + 2u > len) return false;
  if (!anh_puts(o, "(impl")) return false;
  if (tp != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, tp, 0))) return false;
  if (bounds != NULL &&
      (!anh_puts(o, " ") || !anh_write_expr(o, bounds, 0))) return false;
  if (!anh_puts(o, " ") || !anh_write_expr(o, items[pos], 0) ||
      !anh_puts(o, " ") || !anh_write_expr(o, items[pos + 1u], 0)) {
    return false;
  }
  for (size_t i = pos + 2u; i < len; ++i) {
    if (!anh_puts(o, " ")) return false;
    if (anh_form(items[i], "assoc")) {
      if (!anh_emit_assoc_canonical(o, items[i], true)) return false;
      continue;
    }
    bool emitted = false;
    if (!anh_emit_trait_method_canonical(o, items[i], false, &emitted) ||
        !emitted) return false;
  }
  if (!anl_buf_append_byte(o, (unsigned char)')')) return false;
  *ok = true;
  return true;
}

static bool anh_hash_decl_section(const anl_sexpr *section,
                                  const char *decl_form, bool is_trait,
                                  bool include_bodies, char out_hex[65],
                                  bool *out_found) {
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  bool found = false;
  if (section != NULL && section->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < section->as.list.len; ++i) {
      const anl_sexpr *decl = section->as.list.items[i];
      if (!anh_form(decl, decl_form)) continue;
      found = true;
      anl_buf b;
      anl_buf_init(&b);
      bool emitted = false;
      bool ok = is_trait
                    ? anh_emit_trait_decl_canonical(&b, decl, include_bodies,
                                                    &emitted)
                    : anh_emit_impl_decl_canonical(&b, decl, &emitted);
      if (!ok || !emitted) {
        anl_buf_free(&b);
        return false;
      }
      if (b.len > 0u) anl_sha256_update(&ctx, (const uint8_t *)b.data, b.len);
      anl_sha256_update(&ctx, (const uint8_t *)"\n", 1u);
      anl_buf_free(&b);
    }
  }
  anl_sha256_final_hex(&ctx, out_hex);
  if (out_found != NULL) *out_found = found;
  return true;
}

static bool build_trait_fingerprint_from_module(const anl_core_module *m,
                                                build_trait_fingerprint *out) {
  memset(out, 0, sizeof *out);
  if (m == NULL) return true;
  if (m->traits != NULL && m->traits->kind == ANL_SEXPR_LIST) {
    if (!anh_hash_decl_section(m->traits, "trait", true, false,
                               out->traits_contract, &out->has_traits)) {
      return false;
    }
    if (out->has_traits &&
        !anh_hash_decl_section(m->traits, "trait", true, true,
                               out->traits_codegen, NULL)) {
      return false;
    }
  }
  if (m->impls != NULL && m->impls->kind == ANL_SEXPR_LIST) {
    if (!anh_hash_decl_section(m->impls, "impl", false, false,
                               out->impls_contract, &out->has_impls)) {
      return false;
    }
    if (out->has_impls) {
      memcpy(out->impls_codegen, out->impls_contract, 65u);
    }
  }
  return true;
}

static bool build_parse_trait_fingerprint(anl_arena *arena, const char *input,
                                          const char *src, size_t src_len,
                                          anl_diag_list *diags,
                                          build_trait_fingerprint *out) {
  memset(out, 0, sizeof *out);
  anl_buf lowered;
  anl_buf_init(&lowered);
  const char *core = src;
  size_t core_len = src_len;
  bool ok = true;
  if (path_has_suffix(input, ".anl")) {
    if (anl_anl_lower(arena, src, src_len, &lowered, diags) != ANL_OK) {
      ok = false;
    } else {
      core = lowered.data != NULL ? (const char *)lowered.data : "";
      core_len = lowered.len;
    }
  }
  anl_core_module module;
  memset(&module, 0, sizeof module);
  if (ok && anl_core_parse(arena, core, core_len, &module, diags) != ANL_OK) {
    ok = false;
  }
  if (ok && !build_trait_fingerprint_from_module(&module, out)) ok = false;
  anl_buf_free(&lowered);
  return ok;
}

static bool anh_impl_entry_key(anl_buf *key, const anl_sexpr *impl) {
  if (!anh_form(impl, "impl") || impl->as.list.len < 3u) return false;
  const anl_sexpr **items = (const anl_sexpr **)impl->as.list.items;
  const size_t len = impl->as.list.len;
  size_t pos = 1;
  const anl_sexpr *tp = NULL;
  if (pos < len && anh_form(items[pos], "type-params")) tp = items[pos++];
  const anl_sexpr *bounds = NULL;
  if (pos < len && (anh_form(items[pos], "bounds") ||
                    anh_form(items[pos], "where"))) {
    bounds = items[pos++];
  }
  if (pos + 2u > len) return false;
  if (!anh_puts(key, "impl")) return false;
  if (tp != NULL &&
      (!anh_puts(key, " ") || !anh_write_expr(key, tp, 0))) return false;
  if (bounds != NULL &&
      (!anh_puts(key, " ") || !anh_write_expr(key, bounds, 0))) return false;
  return anh_puts(key, " ") && anh_write_expr(key, items[pos], 0) &&
         anh_puts(key, " ") && anh_write_expr(key, items[pos + 1u], 0);
}

static bool anh_emit_const_sexpr_canonical(anl_buf *o, const anl_sexpr *c);

static bool anh_valid_hash_string(const anl_sexpr *s) {
  if (s == NULL || s->kind != ANL_SEXPR_STRING) return false;
  if (s->as.string.len != 64u) return false;
  for (size_t i = 0; i < 64u; ++i) {
    char c = s->as.string.data[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
  }
  return true;
}

static bool anh_valid_section_hash_form(const anl_sexpr *e) {
  if (!anh_form(e, "contract-hash") && !anh_form(e, "codegen-hash"))
    return false;
  return e->as.list.len == 2u && anh_valid_hash_string(e->as.list.items[1]);
}

static bool anh_validate_root(const anl_sexpr *root,
                              const anl_sexpr **out_consts,
                              const anl_sexpr **out_types,
                              const anl_sexpr **out_fns,
                              const anl_sexpr **out_traits,
                              const anl_sexpr **out_impls,
                              const anl_sexpr **out_templates,
                              const anl_sexpr **out_mod) {
  if (!root || root->kind != ANL_SEXPR_LIST ||
      root->as.list.len < 5u || root->as.list.len > 10u)
    return false;
  if (!anh_atom_eq(root->as.list.items[0], "anh") ||
      !anh_atom_eq(root->as.list.items[1], "1")) return false;
  const anl_sexpr *mod = root->as.list.items[2];
  if (!anh_form(mod, "module") || mod->as.list.len != 2 ||
      mod->as.list.items[1]->kind != ANL_SEXPR_ATOM) return false;
  const anl_sexpr *consts = NULL;
  const anl_sexpr *types = NULL;
  const anl_sexpr *fns = NULL;
  const anl_sexpr *traits = NULL;
  const anl_sexpr *impls = NULL;
  const anl_sexpr *templates = NULL;
  const anl_sexpr *trait_objects = NULL;
  for (size_t i = 3; i < root->as.list.len; ++i) {
    const anl_sexpr *section = root->as.list.items[i];
    if (anh_form(section, "trait-objects") && trait_objects == NULL) {
      trait_objects = section;
    } else if (anh_form(section, "consts") && consts == NULL) {
      consts = section;
    } else if (anh_form(section, "types") && types == NULL) {
      types = section;
    } else if (anh_form(section, "functions") && fns == NULL) {
      fns = section;
    } else if (anh_form(section, "traits") && traits == NULL) {
      traits = section;
    } else if (anh_form(section, "impls") && impls == NULL) {
      impls = section;
    } else if (anh_form(section, "templates") && templates == NULL) {
      templates = section;
    } else {
      return false;
    }
  }
  if (types == NULL || fns == NULL) return false;
  if (consts != NULL) {
    if (consts->as.list.len - 1u > 4096u) return false;
    for (size_t i = 1; i < consts->as.list.len; ++i) {
      const anl_sexpr *c = consts->as.list.items[i];
      anl_buf b;
      anl_buf_init(&b);
      bool ok = anh_emit_const_sexpr_canonical(&b, c);
      anl_buf_free(&b);
      if (!ok) return false;
      if (c->as.list.len != 4u) return false;
      const anl_sexpr *nm = c->as.list.items[1];
      for (size_t j = 1; j < i; ++j) {
        const anl_sexpr *prev = consts->as.list.items[j];
        const anl_sexpr *pnm = prev->as.list.items[1];
        if (nm->as.atom.len == pnm->as.atom.len &&
            memcmp(nm->as.atom.data, pnm->as.atom.data, nm->as.atom.len) == 0)
          return false;
      }
    }
  }
  if (traits != NULL) {
    bool seen_contract = false, seen_codegen = false;
    for (size_t i = 1; i < traits->as.list.len; ++i) {
      const anl_sexpr *item = traits->as.list.items[i];
      if (anh_valid_section_hash_form(item)) {
        bool is_contract = anh_form(item, "contract-hash");
        if (is_contract ? seen_contract : seen_codegen) return false;
        if (is_contract) seen_contract = true;
        else seen_codegen = true;
        continue;
      }
      if (!anh_validate_trait(item)) return false;
    }
  }
  if (impls != NULL) {
    bool seen_contract = false, seen_codegen = false;
    for (size_t i = 1; i < impls->as.list.len; ++i) {
      const anl_sexpr *item = impls->as.list.items[i];
      if (anh_valid_section_hash_form(item)) {
        bool is_contract = anh_form(item, "contract-hash");
        if (is_contract ? seen_contract : seen_codegen) return false;
        if (is_contract) seen_contract = true;
        else seen_codegen = true;
        continue;
      }
      if (!anh_validate_impl(item)) return false;
    }
  }
  if (templates != NULL) {
    for (size_t i = 1; i < templates->as.list.len; ++i) {
      const anl_sexpr *e = templates->as.list.items[i];
      if (anh_form(e, "type")) {
        if (!anh_valid_template_type(e)) return false;
      } else if (anh_form(e, "fn")) {
        if (!anh_valid_template_fn(e)) return false;
      } else {
        return false;
      }
    }
  }
  for (size_t i = 1; i < types->as.list.len; ++i) {
    if (!anh_validate_type(types->as.list.items[i])) return false;
  }
  for (size_t i = 1; i < fns->as.list.len; ++i) {
    if (!anh_validate_fn(fns->as.list.items[i])) return false;
  }
  *out_types = types;
  *out_fns = fns;
  if (out_consts != NULL) *out_consts = consts;
  if (out_traits != NULL) *out_traits = traits;
  if (out_impls != NULL) *out_impls = impls;
  if (out_templates != NULL) *out_templates = templates;
  *out_mod = mod->as.list.items[1];
  return true;
}

typedef struct anh_entry {
  const char *name;
  size_t name_len;
  anl_buf text;
} anh_entry;

typedef struct anh_entry_list {
  anh_entry *items;
  size_t len;
  size_t cap;
} anh_entry_list;

static void anh_entries_free(anh_entry_list *l) {
  for (size_t i = 0; i < l->len; ++i) {
    free((char *)l->items[i].name);
    anl_buf_free(&l->items[i].text);
  }
  free(l->items);
  l->items = NULL;
  l->len = 0;
  l->cap = 0;
}

static bool anh_entries_push(anh_entry_list *l, const char *name, size_t n,
                             const anl_buf *text) {
  if (l->len == l->cap) {
    size_t ncap = l->cap ? l->cap * 2u : 8u;
    anh_entry *grown = (anh_entry *)realloc(l->items, ncap * sizeof *grown);
    if (!grown) return false;
    l->items = grown;
    l->cap = ncap;
  }
  char *name_copy = (char *)malloc(n + 1u);
  if (!name_copy) return false;
  if (n > 0u) memcpy(name_copy, name, n);
  name_copy[n] = '\0';
  anh_entry *e = &l->items[l->len];
  e->name = name_copy;
  e->name_len = n;
  anl_buf_init(&e->text);
  if (text->len > 0 && !anl_buf_append(&e->text, text->data, text->len)) {
    anl_buf_free(&e->text);
    free(name_copy);
    return false;
  }
  l->len++;
  return true;
}

static bool anh_entries_equal(const anh_entry_list *a, const anh_entry_list *b) {
  if (a->len != b->len) return false;
  for (size_t i = 0; i < a->len; ++i) {
    const anh_entry *e = &a->items[i];
    const anh_entry *g = NULL;
    for (size_t j = 0; j < b->len; ++j) {
      if (b->items[j].name_len == e->name_len &&
          memcmp(b->items[j].name, e->name, e->name_len) == 0) {
        g = &b->items[j];
        break;
      }
    }
    if (!g || g->text.len != e->text.len) return false;
    if (e->text.len > 0 && memcmp(g->text.data, e->text.data, e->text.len) != 0)
      return false;
  }
  return true;
}

static void anh_report_entries(FILE *out, const char *kind,
                               const anh_entry_list *exp,
                               const anh_entry_list *got, int *diff_count) {
  for (size_t i = 0; i < exp->len; ++i) {
    const anh_entry *e = &exp->items[i];
    const anh_entry *g = NULL;
    for (size_t j = 0; j < got->len; ++j) {
      if (got->items[j].name_len == e->name_len &&
          memcmp(got->items[j].name, e->name, e->name_len) == 0) {
        g = &got->items[j];
        break;
      }
    }
    if (!g) {
      if (*diff_count < 10)
        fprintf(out, "  %s %.*s: missing in interface\n", kind,
                (int)e->name_len, e->name);
      (*diff_count)++;
    } else if (g->text.len != e->text.len ||
               (e->text.len > 0 &&
                memcmp(g->text.data, e->text.data, e->text.len) != 0)) {
      if (*diff_count < 10) {
        const char *es = e->text.data ? (const char *)e->text.data : "";
        const char *gs = g->text.data ? (const char *)g->text.data : "";
        fprintf(out, "  %s %.*s: expected %.*s, got %.*s\n", kind,
                (int)e->name_len, e->name, (int)e->text.len, es,
                (int)g->text.len, gs);
      }
      (*diff_count)++;
    }
  }
  for (size_t j = 0; j < got->len; ++j) {
    const anh_entry *g = &got->items[j];
    bool found = false;
    for (size_t i = 0; i < exp->len; ++i) {
      if (exp->items[i].name_len == g->name_len &&
          memcmp(exp->items[i].name, g->name, g->name_len) == 0) {
        found = true;
        break;
      }
    }
    if (!found) {
      if (*diff_count < 10)
        fprintf(out, "  %s %.*s: unexpected in interface\n", kind,
                (int)g->name_len, g->name);
      (*diff_count)++;
    }
  }
}

static uint64_t anh_const_int_mask(unsigned bits) {
  return bits >= 64u ? UINT64_MAX : (((uint64_t)1u << bits) - 1u);
}

static int64_t anh_const_raw_signed(uint64_t raw, unsigned bits) {
  raw &= anh_const_int_mask(bits);
  if (bits < 64u && (raw & ((uint64_t)1u << (bits - 1u))) != 0u) {
    raw |= ~anh_const_int_mask(bits);
  }
  return (int64_t)raw;
}

static bool anh_const_format_float(double value, char *buf, size_t cap) {
  int n = snprintf(buf, cap, "%.17g", value);
  if (n <= 0 || (size_t)n >= cap) return false;
  bool has_dot_or_exp = false;
  for (size_t i = 0; i < (size_t)n; ++i) {
    if (buf[i] == '.' || buf[i] == 'e' || buf[i] == 'E') {
      has_dot_or_exp = true;
      break;
    }
  }
  if (!has_dot_or_exp) {
    if ((size_t)n + 2u >= cap) return false;
    buf[n++] = '.';
    buf[n++] = '0';
    buf[n] = '\0';
  }
  return true;
}

static bool anh_write_const_string(anl_buf *o, const char *s, size_t n) {
  if (!anl_buf_append_byte(o, (unsigned char)'"')) return false;
  static const char hex[] = "0123456789abcdef";
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c == '"' || c == '\\') {
      if (!anl_buf_append_byte(o, (unsigned char)'\\') ||
          !anl_buf_append_byte(o, c)) return false;
    } else if (c == '\n') {
      if (!anh_puts(o, "\\n")) return false;
    } else if (c == '\r') {
      if (!anh_puts(o, "\\r")) return false;
    } else if (c == '\t') {
      if (!anh_puts(o, "\\t")) return false;
    } else if (c < 0x20u) {
      char esc[6] = {'\\', 'u', '{', hex[(c >> 4) & 15u], hex[c & 15u], '}'};
      if (!anl_buf_append(o, esc, sizeof esc)) return false;
    } else if (!anl_buf_append_byte(o, c)) {
      return false;
    }
  }
  return anl_buf_append_byte(o, (unsigned char)'"');
}

static bool anh_emit_const_parts_canonical(
    anl_buf *o, const char *name, size_t name_len, const char *type,
    size_t type_len, int kind, unsigned bits, bool is_signed, uint64_t raw,
    double f, bool b, const char *data, size_t data_len) {
  if (!anh_puts(o, "(const ") ||
      !anl_buf_append(o, name, name_len) ||
      !anh_puts(o, " ") ||
      !anl_buf_append(o, type, type_len) ||
      !anh_puts(o, " ")) return false;
  if (kind == 0) {
    char lit[64];
    int n = 0;
    if (is_signed) {
      n = snprintf(lit, sizeof lit, "%lld",
                   (long long)anh_const_raw_signed(raw, bits));
    } else {
      n = snprintf(lit, sizeof lit, "%llu",
                   (unsigned long long)(raw & anh_const_int_mask(bits)));
    }
    if (n <= 0 || (size_t)n >= sizeof lit) return false;
    if (!anl_buf_append(o, lit, (size_t)n)) return false;
  } else if (kind == 1) {
    char lit[80];
    if (!anh_const_format_float(f, lit, sizeof lit)) return false;
    if (!anl_buf_append(o, lit, strlen(lit))) return false;
  } else if (kind == 2) {
    if (!anh_puts(o, b ? "true" : "false")) return false;
  } else if (kind == 3) {
    if (!anh_write_const_string(o, data != NULL ? data : "", data_len))
      return false;
  } else {
    return false;
  }
  return anl_buf_append_byte(o, (unsigned char)')');
}

static bool anh_const_type_atom(const anl_sexpr *t, int *kind, unsigned *bits,
                                bool *is_signed) {
  if (t == NULL || t->kind != ANL_SEXPR_ATOM) return false;
  *kind = -1;
  *bits = 0;
  *is_signed = false;
  if (anh_atom_eq(t, "bool")) { *kind = 2; return true; }
  if (anh_atom_eq(t, "string")) { *kind = 3; return true; }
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
    if (anh_atom_eq(t, table[i].name)) {
      *kind = table[i].kind;
      *bits = table[i].bits;
      *is_signed = table[i].is_signed;
      return true;
    }
  }
  return false;
}

static bool anh_const_parse_int_atom(const anl_sexpr *v, unsigned bits,
                                     bool is_signed, uint64_t *out_raw) {
  if (v == NULL || v->kind != ANL_SEXPR_ATOM || v->as.atom.len == 0)
    return false;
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
  const uint64_t mask = anh_const_int_mask(bits);
  if (is_signed) {
    const uint64_t min_mag = bits == 64u ? ((uint64_t)1u << 63u)
                                         : ((uint64_t)1u << (bits - 1u));
    const uint64_t max_mag = min_mag - 1u;
    if (negative) {
      if (magnitude > min_mag) return false;
      *out_raw = (uint64_t)(0u - magnitude) & mask;
    } else {
      if (magnitude > max_mag) return false;
      *out_raw = magnitude & mask;
    }
  } else {
    if (negative || magnitude > mask) return false;
    *out_raw = magnitude;
  }
  return true;
}

static bool anh_const_parse_float_atom(const anl_sexpr *v, unsigned bits,
                                       double *out) {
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
  double value = strtod(buffer, &end);
  if (end == buffer || *end != '\0') return false;
  if (bits == 32u) value = (double)(float)value;
  *out = value;
  return true;
}

static bool anh_emit_const_sexpr_canonical(anl_buf *o, const anl_sexpr *c) {
  if (!anh_form(c, "const") || c->as.list.len != 4u) return false;
  const anl_sexpr *name = c->as.list.items[1];
  const anl_sexpr *type = c->as.list.items[2];
  const anl_sexpr *value = c->as.list.items[3];
  if (!anh_valid_ident_atom(name) || type == NULL ||
      type->kind != ANL_SEXPR_ATOM)
    return false;
  int kind = -1;
  unsigned bits = 0;
  bool is_signed = false;
  if (!anh_const_type_atom(type, &kind, &bits, &is_signed)) return false;
  if (kind == 0) {
    uint64_t raw = 0;
    if (!anh_const_parse_int_atom(value, bits, is_signed, &raw)) return false;
    return anh_emit_const_parts_canonical(
        o, name->as.atom.data, name->as.atom.len, type->as.atom.data,
        type->as.atom.len, kind, bits, is_signed, raw, 0.0, false, NULL, 0);
  }
  if (kind == 1) {
    double f = 0.0;
    if (!anh_const_parse_float_atom(value, bits, &f)) return false;
    return anh_emit_const_parts_canonical(
        o, name->as.atom.data, name->as.atom.len, type->as.atom.data,
        type->as.atom.len, kind, bits, false, 0, f, false, NULL, 0);
  }
  if (kind == 2) {
    if (value == NULL || value->kind != ANL_SEXPR_ATOM ||
        (!anh_atom_eq(value, "true") && !anh_atom_eq(value, "false")))
      return false;
    return anh_emit_const_parts_canonical(
        o, name->as.atom.data, name->as.atom.len, type->as.atom.data,
        type->as.atom.len, kind, 0, false, 0, 0.0,
        anh_atom_eq(value, "true"), NULL, 0);
  }
  if (value == NULL || value->kind != ANL_SEXPR_STRING) return false;
  return anh_emit_const_parts_canonical(
      o, name->as.atom.data, name->as.atom.len, type->as.atom.data,
      type->as.atom.len, kind, 0, false, 0, 0.0, false,
      value->as.string.data, value->as.string.len);
}

static int anh_export_const_cmp(const void *a, const void *b) {
  const anl_export_const *x = (const anl_export_const *)a;
  const anl_export_const *y = (const anl_export_const *)b;
  size_t n = x->name_len < y->name_len ? x->name_len : y->name_len;
  int cmp = n == 0u ? 0 : memcmp(x->name, y->name, n);
  if (cmp != 0) return cmp;
  if (x->name_len < y->name_len) return -1;
  if (x->name_len > y->name_len) return 1;
  return 0;
}

static bool anh_collect_public_root_consts(
    anl_arena *arena, const char *raw_text, size_t raw_len,
    const anl_export_const_list *all, anl_export_const_list *out) {
  out->items = NULL;
  out->count = 0;
  if (all == NULL || all->count == 0) return true;
  anl_sexpr *root = NULL;
  if (anl_sexpr_parse_comments(arena, raw_text, raw_len, &root, NULL) !=
          ANL_OK ||
      root == NULL || root->kind != ANL_SEXPR_LIST)
    return false;
  size_t matches = 0;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (!anh_form(item, "const") || item->as.list.len < 2u ||
        item->as.list.items[1]->kind != ANL_SEXPR_ATOM)
      continue;
    if (item->as.list.len > 2u &&
        anh_form(item->as.list.items[2], "private"))
      continue;
    const anl_sexpr *nm = item->as.list.items[1];
    bool found = false;
    for (size_t j = 0; j < all->count; ++j) {
      if (all->items[j].name_len == nm->as.atom.len &&
          memcmp(all->items[j].name, nm->as.atom.data,
                 nm->as.atom.len) == 0) {
        found = true;
        break;
      }
    }
    if (!found) return false;
    matches++;
  }
  if (matches == 0) return true;
  anl_export_const *items = (anl_export_const *)anl_arena_alloc(
      arena, matches * sizeof(anl_export_const), _Alignof(anl_export_const));
  if (items == NULL) return false;
  size_t k = 0;
  for (size_t i = 2; i < root->as.list.len && k < matches; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (!anh_form(item, "const") || item->as.list.len < 2u ||
        item->as.list.items[1]->kind != ANL_SEXPR_ATOM)
      continue;
    if (item->as.list.len > 2u &&
        anh_form(item->as.list.items[2], "private"))
      continue;
    const anl_sexpr *nm = item->as.list.items[1];
    for (size_t j = 0; j < all->count; ++j) {
      if (all->items[j].name_len == nm->as.atom.len &&
          memcmp(all->items[j].name, nm->as.atom.data,
                 nm->as.atom.len) == 0) {
        items[k++] = all->items[j];
        break;
      }
    }
  }
  out->items = items;
  out->count = k;
  if (k > 1u) {
    qsort(out->items, out->count, sizeof *out->items,
          anh_export_const_cmp);
  }
  return true;
}


/* --- trait object .anh contract (stage 8E) ----------------------------- */

typedef struct anh_to_seen {
  const anl_sexpr *names[64];
  size_t count;
} anh_to_seen;

typedef struct anh_to_collect {
  const anl_sexpr *traits[64];
  size_t trait_count;
  bool present;
} anh_to_collect;

static const anl_sexpr *anh_to_find_trait(const anl_core_module *m,
                                          const anl_sexpr *name) {
  if (m == NULL || m->traits == NULL || m->traits->kind != ANL_SEXPR_LIST ||
      name == NULL || name->kind != ANL_SEXPR_ATOM) {
    return NULL;
  }
  for (size_t i = 1; i < m->traits->as.list.len; ++i) {
    const anl_sexpr *decl = m->traits->as.list.items[i];
    if (!anh_form(decl, "trait") || decl->as.list.len < 2u) continue;
    const anl_sexpr *tn = decl->as.list.items[1];
    if (tn != NULL && tn->kind == ANL_SEXPR_ATOM &&
        tn->as.atom.len == name->as.atom.len &&
        memcmp(tn->as.atom.data, name->as.atom.data, name->as.atom.len) == 0) {
      return decl;
    }
  }
  return NULL;
}

static bool anh_to_atom_in_list(const anl_sexpr **names, size_t count,
                                const anl_sexpr *atom) {
  if (atom == NULL || atom->kind != ANL_SEXPR_ATOM) return false;
  for (size_t i = 0; i < count; ++i) {
    if (names[i]->as.atom.len == atom->as.atom.len &&
        memcmp(names[i]->as.atom.data, atom->as.atom.data,
               atom->as.atom.len) == 0)
      return true;
  }
  return false;
}

static void anh_to_add_trait(const anl_core_module *m, anh_to_collect *c,
                             const anl_sexpr *name) {
  if (name == NULL || name->kind != ANL_SEXPR_ATOM) return;
  if (anh_to_find_trait(m, name) == NULL) return;
  if (anh_to_atom_in_list(c->traits, c->trait_count, name)) return;
  if (c->trait_count >= 64u) return;
  c->traits[c->trait_count++] = name;
}

static void anh_to_add_candidate(const anl_core_module *m, anh_to_collect *c,
                                 const anl_sexpr *name) {
  if (name == NULL) return;
  if (name->kind == ANL_SEXPR_ATOM) {
    anh_to_add_trait(m, c, name);
    return;
  }
  if (name->kind == ANL_SEXPR_LIST && name->as.list.len >= 2u &&
      name->as.list.items[0] != NULL &&
      name->as.list.items[0]->kind == ANL_SEXPR_ATOM) {
    /* Trait object method value type marker `(method (TRAIT TYPE) METHOD ...)`
       or a qualified type application beginning with the trait name. */
    if (anh_atom_eq(name->as.list.items[0], "shared") ||
        anh_atom_eq(name->as.list.items[0], "linear"))
      return;
    anh_to_add_trait(m, c, name->as.list.items[0]);
  }
}

static void anh_to_scan(const anl_core_module *m, const anl_sexpr *e,
                        anh_to_collect *c) {
  if (e == NULL) return;
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0u) return;
  const anl_sexpr *head = e->as.list.items[0];
  if (head != NULL && head->kind == ANL_SEXPR_ATOM) {
    if (anh_atom_eq(head, "dyn") || anh_atom_eq(head, "dyn.make") ||
        anh_atom_eq(head, "dyn.make.concrete")) {
      c->present = true;
      if (e->as.list.len >= 2u)
        anh_to_add_candidate(m, c, e->as.list.items[1]);
    } else if (anh_atom_eq(head, "call.dyn") ||
               anh_atom_eq(head, "call.dyn.concrete")) {
      c->present = true;
      if (e->as.list.len >= 2u)
        anh_to_add_candidate(m, c, e->as.list.items[1]);
    } else if (anh_atom_eq(head, "method")) {
      c->present = true;
      if (e->as.list.len >= 2u)
        anh_to_add_candidate(m, c, e->as.list.items[1]);
    }
  }
  for (size_t i = 0; i < e->as.list.len; ++i)
    anh_to_scan(m, e->as.list.items[i], c);
}

static int anh_to_atom_cmp(const void *a, const void *b) {
  const anl_sexpr *const *x = (const anl_sexpr *const *)a;
  const anl_sexpr *const *y = (const anl_sexpr *const *)b;
  size_t n = (*x)->as.atom.len < (*y)->as.atom.len
                 ? (*x)->as.atom.len : (*y)->as.atom.len;
  int cmp = n == 0u ? 0 : memcmp((*x)->as.atom.data, (*y)->as.atom.data, n);
  if (cmp != 0) return cmp;
  if ((*x)->as.atom.len < (*y)->as.atom.len) return -1;
  if ((*x)->as.atom.len > (*y)->as.atom.len) return 1;
  return 0;
}

static const anl_sexpr *anh_to_fn_field(const anl_sexpr *fn, const char *name) {
  if (fn == NULL || fn->kind != ANL_SEXPR_LIST) return NULL;
  for (size_t i = 2; i < fn->as.list.len; ++i)
    if (anh_form(fn->as.list.items[i], name)) return fn->as.list.items[i];
  return NULL;
}

static bool anh_to_receiver_kind(const anl_sexpr *fn, const char **out) {
  *out = "static";
  const anl_sexpr *params = anh_to_fn_field(fn, "params");
  if (params == NULL || params->kind != ANL_SEXPR_LIST ||
      params->as.list.len < 2u)
    return true;
  const anl_sexpr *param = params->as.list.items[1];
  if (param == NULL || param->kind != ANL_SEXPR_LIST ||
      param->as.list.len != 2u)
    return true;
  const anl_sexpr *pt = param->as.list.items[1];
  if (pt != NULL && pt->kind == ANL_SEXPR_LIST && pt->as.list.len == 3u &&
      pt->as.list.items[0] != NULL &&
      pt->as.list.items[0]->kind == ANL_SEXPR_ATOM &&
      anh_atom_eq(pt->as.list.items[2], "Self")) {
    if (anh_atom_eq(pt->as.list.items[0], "ref")) *out = "shared";
    else if (anh_atom_eq(pt->as.list.items[0], "ref-mut")) *out = "mut";
  }
  return true;
}

static bool anh_to_emit_effects(anl_buf *o, const anl_sexpr *fn) {
  const anl_sexpr *eff = anh_to_fn_field(fn, "effects");
  const anl_sexpr *atoms[64];
  size_t count = 0;
  if (eff != NULL && eff->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < eff->as.list.len && count < 64u; ++i) {
      const anl_sexpr *a = eff->as.list.items[i];
      if (a != NULL && a->kind == ANL_SEXPR_ATOM) atoms[count++] = a;
    }
  }
  if (count > 1u) qsort(atoms, count, sizeof atoms[0], anh_to_atom_cmp);
  if (!anh_puts(o, "(effects")) return false;
  for (size_t i = 0; i < count; ++i) {
    if (!anh_puts(o, " ") ||
        !anl_buf_append(o, atoms[i]->as.atom.data, atoms[i]->as.atom.len))
      return false;
  }
  return anl_buf_append_byte(o, (unsigned char)')');
}

static bool anh_to_slot_emit(const anl_core_module *m,
                             const anl_sexpr *trait_name,
                             const anl_sexpr *trait_decl,
                             const anl_sexpr *method, size_t index,
                             anl_buf *out) {
  (void)m;
  const anl_sexpr *mname = method->as.list.items[1];
  const char *recv = "static";
  anh_to_receiver_kind(method, &recv);
  const anl_sexpr *params = anh_to_fn_field(method, "params");
  const anl_sexpr *ret = anh_to_fn_field(method, "ret");
  const anl_sexpr *safety = anh_to_fn_field(method, "safety");
  const anl_sexpr *effects = anh_to_fn_field(method, "effects");
  anl_buf eff_canon;
  anl_buf_init(&eff_canon);
  if (!anh_to_emit_effects(&eff_canon, method)) {
    anl_buf_free(&eff_canon);
    return false;
  }
  anl_buf sig;
  anl_buf_init(&sig);
  bool ok = anh_puts(&sig, "anlang-trait-vtable-slot-v1\n") &&
            anl_buf_append(&sig, trait_name->as.atom.data,
                           trait_name->as.atom.len) &&
            anh_puts(&sig, ".") &&
            anl_buf_append(&sig, mname->as.atom.data, mname->as.atom.len) &&
            anh_puts(&sig, "|") && anh_puts(&sig, recv) && anh_puts(&sig, "|");
  if (ok && params != NULL && params->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < params->as.list.len && ok; ++i) {
      const anl_sexpr *p = params->as.list.items[i];
      const anl_sexpr *pt = (p != NULL && p->kind == ANL_SEXPR_LIST &&
                             p->as.list.len == 2u)
                                ? p->as.list.items[1] : p;
      ok = anh_puts(&sig, "p:") && anh_write_expr(&sig, pt, 0) &&
           anh_puts(&sig, ";");
    }
  }
  ok = ok && anh_puts(&sig, "|ret:") &&
       anh_write_expr(&sig, ret != NULL && ret->kind == ANL_SEXPR_LIST &&
                              ret->as.list.len == 2u
                              ? ret->as.list.items[1] : ret, 0);
  ok = ok && anh_puts(&sig, "|eff:") &&
       anl_buf_append(&sig, eff_canon.data != NULL
                              ? (const char *)eff_canon.data : "", eff_canon.len);
  ok = ok && anh_puts(&sig, "|safety:") &&
       anh_puts(&sig, (safety != NULL && safety->as.list.len == 2u &&
                       anh_atom_eq(safety->as.list.items[1], "unsafe"))
                          ? "unsafe" : "safe");
  char hex[65];
  if (ok) {
    anl_sha256_ctx ctx;
    anl_sha256_init(&ctx);
    if (sig.len > 0u) anl_sha256_update(&ctx, sig.data, sig.len);
    anl_sha256_final_hex(&ctx, hex);
  }
  anl_buf_free(&sig);
  char idxbuf[32];
  int n = snprintf(idxbuf, sizeof idxbuf, "%zu", index);
  if (!ok || n <= 0 || (size_t)n >= sizeof idxbuf) {
    anl_buf_free(&eff_canon);
    return false;
  }
  bool wrote = anh_puts(out, " ") && anh_puts(out, "(slot ") &&
               anl_buf_append(out, idxbuf, (size_t)n) &&
               anh_puts(out, " ") &&
               anl_buf_append(out, trait_name->as.atom.data,
                              trait_name->as.atom.len) &&
               anh_puts(out, ".") &&
               anl_buf_append(out, mname->as.atom.data, mname->as.atom.len) &&
               anh_puts(out, " ") && anh_puts(out, recv) && anh_puts(out, " ") &&
               anl_buf_append(out, eff_canon.data != NULL
                                      ? (const char *)eff_canon.data : "",
                              eff_canon.len) &&
               anh_puts(out, " ");
  if (wrote && ret != NULL && ret->kind == ANL_SEXPR_LIST &&
      ret->as.list.len == 2u) {
    wrote = anh_write_expr(out, ret->as.list.items[1], 0);
  } else if (wrote) {
    wrote = anh_puts(out, "unit");
  }
  if (wrote) {
    wrote = anh_puts(out, " ") && anl_buf_append(out, hex, 16u) &&
            anl_buf_append_byte(out, (unsigned char)')');
  }
  (void)trait_decl;
  (void)effects;
  anl_buf_free(&eff_canon);
  return wrote;
}

static bool anh_to_emit_vtable(const anl_core_module *m,
                               const anl_sexpr *trait_name,
                               anh_to_seen *seen, anl_buf *out,
                               size_t *slot_count) {
  if (anh_to_atom_in_list(seen->names, seen->count, trait_name)) return true;
  if (seen->count >= 64u) return false;
  seen->names[seen->count++] = trait_name;
  const anl_sexpr *decl = anh_to_find_trait(m, trait_name);
  if (decl == NULL) return false;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *item = decl->as.list.items[i];
    if (!anh_form(item, "supertrait") && !anh_form(item, "supertraits"))
      continue;
    for (size_t j = 1; j < item->as.list.len; ++j) {
      const anl_sexpr *sup = item->as.list.items[j];
      if (sup != NULL && sup->kind == ANL_SEXPR_ATOM &&
          !anh_to_emit_vtable(m, sup, seen, out, slot_count))
        return false;
    }
  }
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *method = decl->as.list.items[i];
    if (!anh_form(method, "fn") || method->as.list.len < 2u ||
        method->as.list.items[1] == NULL ||
        method->as.list.items[1]->kind != ANL_SEXPR_ATOM)
      continue;
    if (!anh_to_slot_emit(m, trait_name, decl, method, *slot_count, out))
      return false;
    *slot_count += 1u;
  }
  return true;
}

static bool anh_emit_trait_objects_section(const anl_core_module *m,
                                           anl_buf *out, bool *present) {
  *present = false;
  if (m == NULL) return true;
  anh_to_collect c;
  memset(&c, 0, sizeof c);
  const anl_sexpr *sections[4] = {m->types, m->functions, m->traits, m->impls};
  for (size_t s = 0; s < 4u; ++s) {
    const anl_sexpr *sec = sections[s];
    if (sec == NULL || sec->kind != ANL_SEXPR_LIST) continue;
    for (size_t i = 1; i < sec->as.list.len; ++i)
      anh_to_scan(m, sec->as.list.items[i], &c);
  }
  if (!c.present) return true;
  if (c.trait_count > 1u)
    qsort(c.traits, c.trait_count, sizeof c.traits[0], anh_to_atom_cmp);
  anl_buf vt;
  anl_buf_init(&vt);
  if (c.trait_count == 0u) {
    if (!anh_puts(&vt, "(vtables)")) {
      anl_buf_free(&vt);
      return false;
    }
  } else {
    if (!anh_puts(&vt, "(vtables")) {
      anl_buf_free(&vt);
      return false;
    }
    for (size_t i = 0; i < c.trait_count; ++i) {
      anl_buf one;
      anl_buf_init(&one);
      if (!anh_puts(&one, "(vtable ") ||
          !anl_buf_append(&one, c.traits[i]->as.atom.data,
                          c.traits[i]->as.atom.len)) {
        anl_buf_free(&one);
        anl_buf_free(&vt);
        return false;
      }
      anh_to_seen seen;
      memset(&seen, 0, sizeof seen);
      size_t slot_count = 0;
      if (!anh_to_emit_vtable(m, c.traits[i], &seen, &one, &slot_count)) {
        anl_buf_free(&one);
        anl_buf_free(&vt);
        return false;
      }
      if (!anl_buf_append_byte(&one, (unsigned char)')') ||
          !anh_puts(&vt, " ") ||
          !anl_buf_append(&vt, one.data != NULL ? (const char *)one.data : "",
                          one.len)) {
        anl_buf_free(&one);
        anl_buf_free(&vt);
        return false;
      }
      anl_buf_free(&one);
    }
    if (!anl_buf_append_byte(&vt, (unsigned char)')')) {
      anl_buf_free(&vt);
      return false;
    }
  }
  char abi[64];
  int n = snprintf(abi, sizeof abi, "(abi-version %u)",
                   (unsigned)ANL_VTABLE_ABI_VERSION);
  if (n <= 0 || (size_t)n >= sizeof abi) {
    anl_buf_free(&vt);
    return false;
  }
  bool ok = anh_puts(out, "  (trait-objects\n    ") &&
            anl_buf_append(out, abi, (size_t)n) &&
            anh_puts(out, "\n    ") &&
            anl_buf_append(out, vt.data != NULL ? (const char *)vt.data : "",
                           vt.len) &&
            anh_puts(out, ")\n");
  anl_buf_free(&vt);
  if (!ok) return false;
  *present = true;
  return true;
}


typedef enum anh_to_status {
  ANH_TO_STATUS_OK = 0,
  ANH_TO_STATUS_VERSION,
  ANH_TO_STATUS_MALFORMED
} anh_to_status;

static bool anh_to_parse_uint_atom(const anl_sexpr *a, unsigned long *out) {
  if (a == NULL || a->kind != ANL_SEXPR_ATOM || a->as.atom.len == 0u ||
      a->as.atom.len > 9u)
    return false;
  if (a->as.atom.len > 1u && a->as.atom.data[0] == '0') return false;
  unsigned long v = 0;
  for (size_t i = 0; i < a->as.atom.len; ++i) {
    unsigned char c = (unsigned char)a->as.atom.data[i];
    if (c < '0' || c > '9') return false;
    v = v * 10u + (unsigned long)(c - '0');
  }
  *out = v;
  return true;
}

static bool anh_to_hex16_atom(const anl_sexpr *a) {
  if (a == NULL || a->kind != ANL_SEXPR_ATOM || a->as.atom.len != 16u)
    return false;
  for (size_t i = 0; i < 16u; ++i) {
    char c = a->as.atom.data[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
  }
  return true;
}

static bool anh_to_atom_ident_slice(const char *s, size_t n) {
  if (s == NULL || n == 0u) return false;
  unsigned char c0 = (unsigned char)s[0];
  if (!((c0 >= 'A' && c0 <= 'Z') || (c0 >= 'a' && c0 <= 'z'))) return false;
  for (size_t i = 1; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
          (c >= '0' && c <= '9') || c == '_'))
      return false;
  }
  return true;
}

static bool anh_to_qualified_ok(const anl_sexpr *a) {
  if (a == NULL || a->kind != ANL_SEXPR_ATOM) return false;
  const char *dot = memchr(a->as.atom.data, '.', a->as.atom.len);
  if (dot == NULL) return false;
  size_t left = (size_t)(dot - a->as.atom.data);
  size_t right = a->as.atom.len - left - 1u;
  if (left == 0u || right == 0u) return false;
  if (memchr(dot + 1, '.', right) != NULL) return false;
  return anh_to_atom_ident_slice(a->as.atom.data, left) &&
         anh_to_atom_ident_slice(dot + 1, right);
}

static anh_to_status anh_validate_trait_objects_section(
    const anl_sexpr *sec, char *err, size_t errcap) {
  if (!anh_form(sec, "trait-objects")) {
    snprintf(err, errcap, "missing trait-objects form");
    return ANH_TO_STATUS_MALFORMED;
  }
  const anl_sexpr *abi = NULL;
  const anl_sexpr *vtables = NULL;
  for (size_t i = 1; i < sec->as.list.len; ++i) {
    const anl_sexpr *child = sec->as.list.items[i];
    if (anh_form(child, "abi-version")) {
      if (abi != NULL) {
        snprintf(err, errcap, "duplicate abi-version field");
        return ANH_TO_STATUS_MALFORMED;
      }
      abi = child;
    } else if (anh_form(child, "vtables")) {
      if (vtables != NULL) {
        snprintf(err, errcap, "duplicate vtables field");
        return ANH_TO_STATUS_MALFORMED;
      }
      vtables = child;
    } else {
      snprintf(err, errcap, "unexpected or extra field in trait-objects");
      return ANH_TO_STATUS_MALFORMED;
    }
  }
  if (abi == NULL) {
    snprintf(err, errcap, "missing abi-version field");
    return ANH_TO_STATUS_MALFORMED;
  }
  if (abi->as.list.len != 2u) {
    snprintf(err, errcap, "malformed abi-version field");
    return ANH_TO_STATUS_MALFORMED;
  }
  unsigned long version = 0;
  if (!anh_to_parse_uint_atom(abi->as.list.items[1], &version) ||
      version == 0u) {
    snprintf(err, errcap, "malformed abi-version value");
    return ANH_TO_STATUS_MALFORMED;
  }
  if (version != (unsigned long)ANL_VTABLE_ABI_VERSION) {
    snprintf(err, errcap,
             "unsupported trait object ABI version %lu (expected %u)",
             version, (unsigned)ANL_VTABLE_ABI_VERSION);
    return ANH_TO_STATUS_VERSION;
  }
  if (vtables == NULL) {
    snprintf(err, errcap, "missing vtables field");
    return ANH_TO_STATUS_MALFORMED;
  }
  const anl_sexpr *names[64];
  size_t name_count = 0;
  for (size_t i = 1; i < vtables->as.list.len; ++i) {
    const anl_sexpr *vt = vtables->as.list.items[i];
    if (!anh_form(vt, "vtable") || vt->as.list.len < 2u ||
        !anh_valid_ident_atom(vt->as.list.items[1])) {
      snprintf(err, errcap, "malformed vtable entry");
      return ANH_TO_STATUS_MALFORMED;
    }
    const anl_sexpr *vn = vt->as.list.items[1];
    for (size_t j = 0; j < name_count; ++j) {
      const anl_sexpr *other = names[j];
      if (other->as.atom.len == vn->as.atom.len &&
          memcmp(other->as.atom.data, vn->as.atom.data,
                 vn->as.atom.len) == 0) {
        snprintf(err, errcap, "duplicate vtable for trait %.*s",
                 (int)vn->as.atom.len, vn->as.atom.data);
        return ANH_TO_STATUS_MALFORMED;
      }
    }
    if (name_count < 64u) names[name_count++] = vn;
    for (size_t j = 2; j < vt->as.list.len; ++j) {
      const anl_sexpr *slot = vt->as.list.items[j];
      if (!anh_form(slot, "slot") || slot->as.list.len != 7u) {
        snprintf(err, errcap, "malformed vtable slot");
        return ANH_TO_STATUS_MALFORMED;
      }
      unsigned long idx = 0;
      if (!anh_to_parse_uint_atom(slot->as.list.items[1], &idx) ||
          idx != (unsigned long)(j - 2u)) {
        snprintf(err, errcap, "malformed vtable slot index");
        return ANH_TO_STATUS_MALFORMED;
      }
      if (!anh_to_qualified_ok(slot->as.list.items[2])) {
        snprintf(err, errcap, "malformed vtable slot method");
        return ANH_TO_STATUS_MALFORMED;
      }
      const anl_sexpr *recv = slot->as.list.items[3];
      if (!anh_atom_eq(recv, "shared") && !anh_atom_eq(recv, "mut") &&
          !anh_atom_eq(recv, "static")) {
        snprintf(err, errcap, "malformed vtable slot receiver");
        return ANH_TO_STATUS_MALFORMED;
      }
      const anl_sexpr *eff = slot->as.list.items[4];
      if (!anh_form(eff, "effects")) {
        snprintf(err, errcap, "malformed vtable slot effects");
        return ANH_TO_STATUS_MALFORMED;
      }
      for (size_t k = 1; k < eff->as.list.len; ++k) {
        if (eff->as.list.items[k] == NULL ||
            eff->as.list.items[k]->kind != ANL_SEXPR_ATOM ||
            eff->as.list.items[k]->as.atom.len == 0u) {
          snprintf(err, errcap, "malformed vtable slot effects");
          return ANH_TO_STATUS_MALFORMED;
        }
      }
      if (!anh_valid_type_expr(slot->as.list.items[5], 0)) {
        snprintf(err, errcap, "malformed vtable slot return type");
        return ANH_TO_STATUS_MALFORMED;
      }
      if (!anh_to_hex16_atom(slot->as.list.items[6])) {
        snprintf(err, errcap, "malformed vtable slot signature digest");
        return ANH_TO_STATUS_MALFORMED;
      }
    }
  }
  return ANH_TO_STATUS_OK;
}

static bool anh_to_canonical_vtable(const anl_sexpr *vt, anl_buf *out) {
  if (!anh_puts(out, "(vtable ") ||
      !anl_buf_append(out, vt->as.list.items[1]->as.atom.data,
                      vt->as.list.items[1]->as.atom.len))
    return false;
  for (size_t j = 2; j < vt->as.list.len; ++j) {
    const anl_sexpr *slot = vt->as.list.items[j];
    const anl_sexpr *eff = slot->as.list.items[4];
    char idxbuf[32];
    int n = snprintf(idxbuf, sizeof idxbuf, "%lu",
                     (unsigned long)(j - 2u));
    if (n <= 0 || (size_t)n >= sizeof idxbuf) return false;
    if (!anh_puts(out, " (slot ") || !anl_buf_append(out, idxbuf, (size_t)n) ||
        !anh_puts(out, " ") ||
        !anl_buf_append(out, slot->as.list.items[2]->as.atom.data,
                        slot->as.list.items[2]->as.atom.len) ||
        !anh_puts(out, " ") || !anh_write_expr(out, slot->as.list.items[3], 0) ||
        !anh_puts(out, " ") || !anh_write_expr(out, eff, 0) ||
        !anh_puts(out, " ") ||
        !anh_write_expr(out, slot->as.list.items[5], 0) ||
        !anh_puts(out, " ") ||
        !anl_buf_append(out, slot->as.list.items[6]->as.atom.data, 16u) ||
        !anl_buf_append_byte(out, (unsigned char)')'))
      return false;
  }
  return anl_buf_append_byte(out, (unsigned char)')');
}

static bool anh_to_canonical_section(const anl_sexpr *sec, anl_buf *out) {
  const anl_sexpr *abi = NULL;
  const anl_sexpr *vtables = NULL;
  for (size_t i = 1; i < sec->as.list.len; ++i) {
    const anl_sexpr *c = sec->as.list.items[i];
    if (anh_form(c, "abi-version")) abi = c;
    else if (anh_form(c, "vtables")) vtables = c;
  }
  if (abi == NULL || vtables == NULL) return false;
  unsigned long version = 0;
  if (!anh_to_parse_uint_atom(abi->as.list.items[1], &version)) return false;
  char vers[32];
  int n = snprintf(vers, sizeof vers, "%lu", version);
  if (n <= 0 || (size_t)n >= sizeof vers) return false;
  if (!anh_puts(out, "  (trait-objects\n    (abi-version ") ||
      !anl_buf_append(out, vers, (size_t)n) ||
      !anh_puts(out, ")\n    (vtables"))
    return false;
  for (size_t i = 1; i < vtables->as.list.len; ++i) {
    if (!anh_puts(out, " ")) return false;
    if (!anh_to_canonical_vtable(vtables->as.list.items[i], out))
      return false;
  }
  return anh_puts(out, "))\n");
}

static const anl_sexpr *anh_to_find_section(const anl_sexpr *root,
                                            size_t *out_count) {
  const anl_sexpr *found = NULL;
  size_t count = 0;
  if (root != NULL && root->kind == ANL_SEXPR_LIST) {
    for (size_t i = 0; i < root->as.list.len; ++i) {
      const anl_sexpr *c = root->as.list.items[i];
      if (anh_form(c, "trait-objects")) {
        if (found == NULL) found = c;
        count++;
      }
    }
  }
  if (out_count != NULL) *out_count = count;
  return found;
}

static const anl_sexpr *anh_to_vtable_by_name(const anl_sexpr *sec,
                                              const anl_sexpr *name) {
  const anl_sexpr *vtables = NULL;
  for (size_t i = 1; i < sec->as.list.len; ++i)
    if (anh_form(sec->as.list.items[i], "vtables"))
      vtables = sec->as.list.items[i];
  if (vtables == NULL) return NULL;
  for (size_t i = 1; i < vtables->as.list.len; ++i) {
    const anl_sexpr *vt = vtables->as.list.items[i];
    if (anh_form(vt, "vtable") && vt->as.list.len >= 2u &&
        vt->as.list.items[1]->kind == ANL_SEXPR_ATOM &&
        vt->as.list.items[1]->as.atom.len == name->as.atom.len &&
        memcmp(vt->as.list.items[1]->as.atom.data, name->as.atom.data,
               name->as.atom.len) == 0)
      return vt;
  }
  return NULL;
}

static bool anh_to_emit_vtable_canon(const anl_sexpr *vt, anl_buf *out) {
  return anh_to_canonical_vtable(vt, out);
}

static void anh_to_report_mismatch(FILE *out, const anl_sexpr *expected_sec,
                                   const anl_sexpr *actual_sec) {
  const anl_sexpr *ev = NULL;
  const anl_sexpr *av = NULL;
  if (expected_sec != NULL) {
    for (size_t i = 1; i < expected_sec->as.list.len; ++i)
      if (anh_form(expected_sec->as.list.items[i], "vtables"))
        ev = expected_sec->as.list.items[i];
  }
  if (actual_sec != NULL) {
    for (size_t i = 1; i < actual_sec->as.list.len; ++i)
      if (anh_form(actual_sec->as.list.items[i], "vtables"))
        av = actual_sec->as.list.items[i];
  }
  if (ev != NULL) {
    for (size_t i = 1; i < ev->as.list.len; ++i) {
      const anl_sexpr *vt = ev->as.list.items[i];
      if (!anh_form(vt, "vtable") || vt->as.list.len < 2u) continue;
      const anl_sexpr *name = vt->as.list.items[1];
      const anl_sexpr *other =
          actual_sec != NULL ? anh_to_vtable_by_name(actual_sec, name) : NULL;
      bool same = false;
      if (other != NULL) {
        anl_buf a, b;
        anl_buf_init(&a);
        anl_buf_init(&b);
        bool ok = anh_to_emit_vtable_canon(vt, &a) &&
                  anh_to_emit_vtable_canon(other, &b);
        same = ok && a.len == b.len &&
               (a.len == 0u || memcmp(a.data, b.data, a.len) == 0);
        anl_buf_free(&a);
        anl_buf_free(&b);
      }
      if (!same) {
        fprintf(out, "  trait object contract mismatch for %.*s\n",
                (int)name->as.atom.len, name->as.atom.data);
        return;
      }
    }
  }
  if (av != NULL) {
    for (size_t i = 1; i < av->as.list.len; ++i) {
      const anl_sexpr *vt = av->as.list.items[i];
      if (!anh_form(vt, "vtable") || vt->as.list.len < 2u) continue;
      const anl_sexpr *name = vt->as.list.items[1];
      if (expected_sec == NULL ||
          anh_to_vtable_by_name(expected_sec, name) == NULL) {
        fprintf(out, "  trait object contract mismatch for %.*s\n",
                (int)name->as.atom.len, name->as.atom.data);
        return;
      }
    }
  }
  fputs("  trait object contract mismatch\n", out);
}

static anl_status anh_generate_ex(const anl_core_module *m,
                                  const anh_private_generics *priv,
                                  const native_source_info *native,
                                  const anl_export_const_list *consts,
                                  anl_buf *out, char contract_hex[65],
                                  char codegen_hex[65]) {
  out->len = 0;
  if (!anh_puts(out, "(anh 1\n") ||
      !anh_puts(out, "  (module ") ||
      !anl_buf_append(out, m->id ? m->id : "", m->id_len) ||
      !anh_puts(out, ")\n")) return ANL_ERR_OOM;
  if (native != NULL && native->dep_count > 0u) {
    if (!anh_puts(out, "  (deps\n")) return ANL_ERR_OOM;
    for (size_t i = 0; i < native->dep_count; ++i) {
      const native_dep_info *dep = &native->deps[i];
      if (!anh_puts(out, "    (dep ") ||
          !anl_buf_append(out, dep->module_id, strlen(dep->module_id)) ||
          !anh_puts(out, " (contract \"") ||
          !anl_buf_append(out, dep->contract_hash,
                          strlen(dep->contract_hash)) ||
          !anh_puts(out, "\") (codegen \"") ||
          !anl_buf_append(out, dep->codegen_hash,
                          strlen(dep->codegen_hash)) ||
          !anh_puts(out, "\"))\n")) {
        return ANL_ERR_OOM;
      }
    }
    if (!anh_puts(out, "  )\n")) return ANL_ERR_OOM;
  }
  if (consts != NULL && consts->count > 0) {
    if (!anh_puts(out, "  (consts\n")) return ANL_ERR_OOM;
    for (size_t i = 0; i < consts->count; ++i) {
      const anl_export_const *c = &consts->items[i];
      anl_buf b;
      anl_buf_init(&b);
      bool ok = anh_emit_const_parts_canonical(
          &b, c->name, c->name_len, c->type, c->type_len, c->kind, c->bits,
          c->is_signed, c->raw, c->f, c->b, c->data, c->len);
      if (!ok) {
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      bool wrote = anh_puts(out, "    ") &&
                   (b.len == 0 || anl_buf_append(out, b.data, b.len)) &&
                   anh_puts(out, i + 1u == consts->count ? ")\n" : "\n");
      anl_buf_free(&b);
      if (!wrote) return ANL_ERR_OOM;
    }
  }
  size_t tcount = 0;
  if (m->types && m->types->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < m->types->as.list.len; ++i) {
      const anl_sexpr *t = m->types->as.list.items[i];
      if (!anh_source_type_ok(t) || anh_type_is_generic(t)) continue;
      if (native != NULL &&
          (anh_priv_has(native->private_types, t->as.list.items[2]) ||
           !native_type_exported_info(native, t->as.list.items[2]))) continue;
      tcount++;
    }
  }
  if (tcount == 0) {
    if (!anh_puts(out, "  (types)\n")) return ANL_ERR_OOM;
  } else {
    if (!anh_puts(out, "  (types\n")) return ANL_ERR_OOM;
    size_t seen = 0;
    for (size_t i = 1; i < m->types->as.list.len; ++i) {
      const anl_sexpr *t = m->types->as.list.items[i];
      if (!anh_source_type_ok(t) || anh_type_is_generic(t)) continue;
      if (native != NULL &&
          (anh_priv_has(native->private_types, t->as.list.items[2]) ||
           !native_type_exported_info(native, t->as.list.items[2]))) continue;
      seen++;
      anl_buf b;
      anl_buf_init(&b);
      if (!anh_emit_type_canonical(&b, t, true)) {
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      bool ok = anh_puts(out, "    ") &&
                (b.len == 0 || anl_buf_append(out, b.data, b.len)) &&
                anh_puts(out, seen == tcount ? ")\n" : "\n");
      anl_buf_free(&b);
      if (!ok) return ANL_ERR_OOM;
    }
  }
  size_t fcount = 0;
  if (m->functions && m->functions->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < m->functions->as.list.len; ++i) {
      const anl_sexpr *fn = m->functions->as.list.items[i];
      if (!anh_source_fn_ok(fn) || anh_fn_is_generic(fn)) continue;
      if (native != NULL &&
          (anh_priv_has(native->private_fns, fn->as.list.items[1]) ||
           anh_atom_eq(fn->as.list.items[1], "main") ||
           !native_fn_exported_info(native, fn->as.list.items[1])))
        continue;
      fcount++;
    }
  }
  if (fcount == 0) {
    if (!anh_puts(out, "  (functions)\n")) return ANL_ERR_OOM;
  } else {
    if (!anh_puts(out, "  (functions\n")) return ANL_ERR_OOM;
    size_t seen = 0;
    for (size_t i = 1; i < m->functions->as.list.len; ++i) {
      const anl_sexpr *fn = m->functions->as.list.items[i];
      if (!anh_source_fn_ok(fn) || anh_fn_is_generic(fn)) continue;
      if (native != NULL &&
          (anh_priv_has(native->private_fns, fn->as.list.items[1]) ||
           anh_atom_eq(fn->as.list.items[1], "main") ||
           !native_fn_exported_info(native, fn->as.list.items[1])))
        continue;
      seen++;
      const anl_sexpr *nm = fn->as.list.items[1];
      anl_buf b;
      anl_buf_init(&b);
      bool emitted = false;
      bool write_ok = anh_emit_fn_canonical(&b, fn, nm->as.atom.data,
                                            nm->as.atom.len, &emitted);
      if (!write_ok || !emitted) {
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      bool wrote = anh_puts(out, "    ") &&
                   (b.len == 0 || anl_buf_append(out, b.data, b.len)) &&
                   anh_puts(out, seen == fcount ? ")\n" : "\n");
      anl_buf_free(&b);
      if (!wrote) return ANL_ERR_OOM;
    }
  }
  if (native == NULL) {
    size_t trcount = 0, impcount = 0;
    if (m->traits && m->traits->kind == ANL_SEXPR_LIST) {
      for (size_t i = 1; i < m->traits->as.list.len; ++i)
        if (anh_form(m->traits->as.list.items[i], "trait")) trcount++;
    }
    if (m->impls && m->impls->kind == ANL_SEXPR_LIST) {
      for (size_t i = 1; i < m->impls->as.list.len; ++i)
        if (anh_form(m->impls->as.list.items[i], "impl")) impcount++;
    }
    build_trait_fingerprint tfp;
    memset(&tfp, 0, sizeof tfp);
    if ((trcount > 0 || impcount > 0) &&
        !build_trait_fingerprint_from_module(m, &tfp)) {
      return ANL_ERR_FORMAT;
    }
    if (trcount > 0) {
      if (!anh_puts(out, "  (traits\n") ||
          !anh_puts(out, "    (contract-hash \"") ||
          !anl_buf_append(out, tfp.traits_contract, 64u) ||
          !anh_puts(out, "\")\n") ||
          !anh_puts(out, "    (codegen-hash \"") ||
          !anl_buf_append(out, tfp.traits_codegen, 64u) ||
          !anh_puts(out, "\")\n")) {
        return ANL_ERR_OOM;
      }
      size_t seen = 0;
      for (size_t i = 1; i < m->traits->as.list.len; ++i) {
        const anl_sexpr *decl = m->traits->as.list.items[i];
        if (!anh_form(decl, "trait")) continue;
        seen++;
        anl_buf b;
        anl_buf_init(&b);
        bool emitted = false;
        if (!anh_emit_trait_decl_canonical(&b, decl, true, &emitted) ||
            !emitted) {
          anl_buf_free(&b);
          return ANL_ERR_FORMAT;
        }
        bool wrote = anh_puts(out, "    ") &&
                     (b.len == 0 || anl_buf_append(out, b.data, b.len)) &&
                     anh_puts(out, seen == trcount ? ")\n" : "\n");
        anl_buf_free(&b);
        if (!wrote) return ANL_ERR_OOM;
      }
    }
    if (impcount > 0) {
      if (!anh_puts(out, "  (impls\n") ||
          !anh_puts(out, "    (contract-hash \"") ||
          !anl_buf_append(out, tfp.impls_contract, 64u) ||
          !anh_puts(out, "\")\n") ||
          !anh_puts(out, "    (codegen-hash \"") ||
          !anl_buf_append(out, tfp.impls_codegen, 64u) ||
          !anh_puts(out, "\")\n")) {
        return ANL_ERR_OOM;
      }
      size_t seen = 0;
      for (size_t i = 1; i < m->impls->as.list.len; ++i) {
        const anl_sexpr *decl = m->impls->as.list.items[i];
        if (!anh_form(decl, "impl")) continue;
        seen++;
        anl_buf b;
        anl_buf_init(&b);
        bool emitted = false;
        if (!anh_emit_impl_decl_canonical(&b, decl, &emitted) || !emitted) {
          anl_buf_free(&b);
          return ANL_ERR_FORMAT;
        }
        bool wrote = anh_puts(out, "    ") &&
                     (b.len == 0 || anl_buf_append(out, b.data, b.len)) &&
                     anh_puts(out, seen == impcount ? ")\n" : "\n");
        anl_buf_free(&b);
        if (!wrote) return ANL_ERR_OOM;
      }
    }
  }
  size_t ttcount = 0, ftcount = 0;
  if (m->types && m->types->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < m->types->as.list.len; ++i) {
      const anl_sexpr *t = m->types->as.list.items[i];
      if (!anh_source_type_ok(t) || !anh_type_is_generic(t)) continue;
      if (anh_priv_has(priv ? priv->types : NULL, t->as.list.items[2]))
        continue;
      ttcount++;
    }
  }
  if (m->functions && m->functions->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < m->functions->as.list.len; ++i) {
      const anl_sexpr *fn = m->functions->as.list.items[i];
      if (!anh_source_fn_ok(fn) || !anh_fn_is_generic(fn)) continue;
      if (anh_priv_has(priv ? priv->fns : NULL, fn->as.list.items[1]))
        continue;
      ftcount++;
    }
  }
  size_t total_templates = ttcount + ftcount;
  if (native == NULL && total_templates > 0) {
    if (!anh_puts(out, "  (templates\n")) return ANL_ERR_OOM;
    size_t seen = 0;
    if (m->types && m->types->kind == ANL_SEXPR_LIST) {
      for (size_t i = 1; i < m->types->as.list.len; ++i) {
        const anl_sexpr *t = m->types->as.list.items[i];
        if (!anh_source_type_ok(t) || !anh_type_is_generic(t)) continue;
        if (anh_priv_has(priv ? priv->types : NULL, t->as.list.items[2]))
          continue;
        seen++;
        anl_buf b;
        anl_buf_init(&b);
        bool emitted = false;
        if (!anh_emit_template_type_canonical(&b, t, &emitted) || !emitted) {
          anl_buf_free(&b);
          return ANL_ERR_FORMAT;
        }
        bool wrote = anh_puts(out, "    ") &&
                     (b.len == 0 || anl_buf_append(out, b.data, b.len)) &&
                     anh_puts(out, seen == total_templates ? ")\n" : "\n");
        anl_buf_free(&b);
        if (!wrote) return ANL_ERR_OOM;
      }
    }
    if (m->functions && m->functions->kind == ANL_SEXPR_LIST) {
      for (size_t i = 1; i < m->functions->as.list.len; ++i) {
        const anl_sexpr *fn = m->functions->as.list.items[i];
        if (!anh_source_fn_ok(fn) || !anh_fn_is_generic(fn)) continue;
        if (anh_priv_has(priv ? priv->fns : NULL, fn->as.list.items[1]))
          continue;
        seen++;
        anl_buf b;
        anl_buf_init(&b);
        bool emitted = false;
        if (!anh_emit_template_fn_canonical(&b, fn, &emitted) || !emitted) {
          anl_buf_free(&b);
          return ANL_ERR_FORMAT;
        }
        bool wrote = anh_puts(out, "    ") &&
                     (b.len == 0 || anl_buf_append(out, b.data, b.len)) &&
                     anh_puts(out, seen == total_templates ? ")\n" : "\n");
        anl_buf_free(&b);
        if (!wrote) return ANL_ERR_OOM;
      }
    }
  }
  if (native == NULL) {
    anl_buf tosec;
    anl_buf_init(&tosec);
    bool to_present = false;
    if (!anh_emit_trait_objects_section(m, &tosec, &to_present)) {
      anl_buf_free(&tosec);
      return ANL_ERR_FORMAT;
    }
    if (to_present && tosec.len > 0u &&
        !anl_buf_append(out, tosec.data, tosec.len)) {
      anl_buf_free(&tosec);
      return ANL_ERR_OOM;
    }
    anl_buf_free(&tosec);
  }
  if (!anh_puts(out, ")\n")) return ANL_ERR_OOM;
  if (native != NULL) {
    anl_sha256_ctx cctx;
    anl_sha256_init(&cctx);
    if (out->len > 0u) anl_sha256_update(&cctx, out->data, out->len);
    char chash[65];
    anl_sha256_final_hex(&cctx, chash);
    anl_sha256_ctx gctx;
    anl_sha256_init(&gctx);
    char ghash[65];
    anl_sha256_final_hex(&gctx, ghash);
    if (contract_hex != NULL) memcpy(contract_hex, chash, 65u);
    if (codegen_hex != NULL) memcpy(codegen_hex, ghash, 65u);
    const char *bd = out->data != NULL ? (const char *)out->data : "";
    size_t blen = out->len;
    size_t p1 = 0;
    while (p1 < blen && bd[p1] != '\n') p1 += 1u;
    size_t p2 = p1 + 1u;
    while (p2 < blen && bd[p2] != '\n') p2 += 1u;
    if (p1 >= blen || p2 >= blen) return ANL_ERR_FORMAT;
    size_t ins = p2 + 1u;
    char abi[512];
    int n = snprintf(
        abi, sizeof abi,
        "  (abi (version %d) (layout-version %d) (target \"%s\") "
        "(compiler-version \"%s\") (contract-hash \"%s\") "
        "(codegen-hash \"%s\"))\n",
        ANL_DUAL_ABI_VERSION, ANL_DUAL_LAYOUT_VERSION, ANL_DUAL_TARGET,
        ANLANG_VERSION_STRING, chash, ghash);
    if (n <= 0 || (size_t)n >= sizeof abi) return ANL_ERR_FORMAT;
    anl_buf next;
    anl_buf_init(&next);
    bool ok = anl_buf_append(&next, bd, ins) &&
              anl_buf_append(&next, abi, (size_t)n) &&
              anl_buf_append(&next, bd + ins, blen - ins);
    if (!ok) {
      anl_buf_free(&next);
      return ANL_ERR_OOM;
    }
    anl_buf_free(out);
    *out = next;
  }
  return ANL_OK;
}

static anl_status anh_generate(const anl_core_module *m,
                               const anh_private_generics *priv,
                               const anl_export_const_list *consts,
                               anl_buf *out) {
  return anh_generate_ex(m, priv, NULL, consts, out, NULL, NULL);
}

static bool anh_type_contains_closure(const anl_sexpr *e) {
  if (!e || e->kind != ANL_SEXPR_LIST || e->as.list.len == 0) return false;
  if (e->as.list.items[0]->kind == ANL_SEXPR_ATOM &&
      (anh_atom_eq(e->as.list.items[0], "closure") ||
       anh_atom_eq(e->as.list.items[0], "capture-env"))) {
    return true;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (anh_type_contains_closure(e->as.list.items[i])) return true;
  }
  return false;
}

static bool anh_check_public_closure_interface(anl_diag_list *diags,
                                               const anl_core_module *m) {
  const anl_sexpr *bad = NULL;
  if (m->types && m->types->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < m->types->as.list.len && bad == NULL; ++i) {
      const anl_sexpr *t = m->types->as.list.items[i];
      if (!anh_form(t, "type")) continue;
      for (size_t j = 3; j < t->as.list.len && bad == NULL; ++j) {
        const anl_sexpr *part = t->as.list.items[j];
        if (anh_form(part, "field") && part->as.list.len == 3u &&
            anh_type_contains_closure(part->as.list.items[2])) {
          bad = part->as.list.items[2];
        } else if (anh_form(part, "variant")) {
          for (size_t k = 2; k < part->as.list.len; ++k) {
            const anl_sexpr *f = part->as.list.items[k];
            if (anh_form(f, "field") && f->as.list.len == 3u &&
                anh_type_contains_closure(f->as.list.items[2])) {
              bad = f->as.list.items[2];
              break;
            }
          }
        }
      }
    }
  }
  if (m->functions && m->functions->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < m->functions->as.list.len && bad == NULL; ++i) {
      const anl_sexpr *fn = m->functions->as.list.items[i];
      if (!anh_source_fn_ok(fn)) continue;
      for (size_t j = 2; j < fn->as.list.len && bad == NULL; ++j) {
        const anl_sexpr *part = fn->as.list.items[j];
        if (anh_form(part, "params")) {
          for (size_t k = 1; k < part->as.list.len; ++k) {
            const anl_sexpr *p = part->as.list.items[k];
            if (p != NULL && p->kind == ANL_SEXPR_LIST &&
                p->as.list.len == 2u &&
                anh_type_contains_closure(p->as.list.items[1])) {
              bad = p->as.list.items[1];
              break;
            }
          }
        } else if (anh_form(part, "ret") && part->as.list.len == 2u &&
                   anh_type_contains_closure(part->as.list.items[1])) {
          bad = part->as.list.items[1];
        }
      }
    }
  }
  if (bad == NULL) return true;
  if (diags != NULL) {
    anl_diag d = {.code = ANL_DIAG_UNSUPPORTED,
                  .rule = "INTERFACE",
                  .node = (size_t)-1,
                  .span = bad->span,
                  .message =
                      "closure types are not allowed in module interfaces in "
                      "this version"};
    if (!anl_diag_list_push(diags, d)) return false;
  }
  return false;
}

static anl_status anh_load_source(const char *path, anl_arena *arena,
                                  anl_diag_list *diags, anl_core_module *module,
                                  const char **diag_text, size_t *diag_len,
                                  anl_buf *raw, anl_buf *lowered,
                                  anh_private_generics *priv,
                                  anl_export_const_list *consts) {
  anl_buf_init(raw);
  anl_buf_init(lowered);
  if (consts != NULL) {
    consts->items = NULL;
    consts->count = 0;
  }
  const char *text = NULL;
  size_t text_len = 0;
  anl_status status = load_core_source_ex(
      path, arena, raw, lowered, diags, &text, &text_len, diag_text, diag_len,
      consts);
  anl_checked_program *program = NULL;
  if (status == ANL_OK)
    status = anl_core_parse(arena, text, text_len, module, diags);
  if (status == ANL_OK)
    status = anl_core_check_program(arena, module, diags, &program);
  if (status == ANL_OK) status = anl_core_validate(program, diags);
  if (status == ANL_OK && !anh_check_public_closure_interface(diags, module))
    status = ANL_ERR_CHECK;
  if (status == ANL_OK && path_has_suffix(path, ".anl") && priv != NULL) {
    priv->diags = diags;
    priv->status = ANL_OK;
    if (!anh_scan_private_file(arena, priv, path, 0)) {
      status = priv->status != ANL_OK ? priv->status : ANL_ERR_OOM;
    }
  }
  return status;
}

static anl_status anh_collect_expected(const anl_core_module *m,
                                       const anh_private_generics *priv,
                                       const anl_export_const_list *consts,
                                       anh_entry_list *cl,
                                       anh_entry_list *tl,
                                       anh_entry_list *fl,
                                       anh_entry_list *ttl,
                                       anh_entry_list *tfl,
                                       anh_entry_list *trl,
                                       anh_entry_list *irl) {
  if (consts != NULL && cl != NULL) {
    for (size_t i = 0; i < consts->count; ++i) {
      const anl_export_const *c = &consts->items[i];
      anl_buf b;
      anl_buf_init(&b);
      bool emitted = anh_emit_const_parts_canonical(
          &b, c->name, c->name_len, c->type, c->type_len, c->kind, c->bits,
          c->is_signed, c->raw, c->f, c->b, c->data, c->len);
      if (!emitted) {
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      bool pushed = anh_entries_push(cl, c->name, c->name_len, &b);
      anl_buf_free(&b);
      if (!pushed) return ANL_ERR_OOM;
    }
  }
  if (m->types && m->types->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < m->types->as.list.len; ++i) {
      const anl_sexpr *t = m->types->as.list.items[i];
      if (!anh_source_type_ok(t)) continue;
      if (anh_type_is_generic(t)) {
        if (anh_priv_has(priv ? priv->types : NULL, t->as.list.items[2]))
          continue;
        anl_buf b;
        anl_buf_init(&b);
        bool emitted = false;
        if (!anh_emit_template_type_canonical(&b, t, &emitted) || !emitted) {
          anl_buf_free(&b);
          return ANL_ERR_FORMAT;
        }
        bool pushed = anh_entries_push(ttl, t->as.list.items[2]->as.atom.data,
                                       t->as.list.items[2]->as.atom.len, &b);
        anl_buf_free(&b);
        if (!pushed) return ANL_ERR_OOM;
        continue;
      }
      anl_buf b;
      anl_buf_init(&b);
      bool ok = anh_emit_type_canonical(&b, t, true);
      if (!ok) {
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      bool pushed = anh_entries_push(tl, t->as.list.items[2]->as.atom.data,
                                     t->as.list.items[2]->as.atom.len, &b);
      anl_buf_free(&b);
      if (!pushed) return ANL_ERR_OOM;
    }
  }
  if (m->functions && m->functions->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < m->functions->as.list.len; ++i) {
      const anl_sexpr *fn = m->functions->as.list.items[i];
      if (!anh_source_fn_ok(fn)) continue;
      const anl_sexpr *nm = fn->as.list.items[1];
      if (anh_fn_is_generic(fn)) {
        if (anh_priv_has(priv ? priv->fns : NULL, nm)) continue;
        anl_buf b;
        anl_buf_init(&b);
        bool emitted = false;
        if (!anh_emit_template_fn_canonical(&b, fn, &emitted) || !emitted) {
          anl_buf_free(&b);
          return ANL_ERR_FORMAT;
        }
        bool pushed = anh_entries_push(tfl, nm->as.atom.data, nm->as.atom.len,
                                       &b);
        anl_buf_free(&b);
        if (!pushed) return ANL_ERR_OOM;
        continue;
      }
      anl_buf b;
      anl_buf_init(&b);
      bool ok = false;
      if (!anh_emit_fn_canonical(&b, fn, nm->as.atom.data, nm->as.atom.len, &ok) ||
          !ok) {
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      bool pushed = anh_entries_push(fl, nm->as.atom.data, nm->as.atom.len, &b);
      anl_buf_free(&b);
      if (!pushed) return ANL_ERR_OOM;
    }
  }
  if (m->traits && m->traits->kind == ANL_SEXPR_LIST && trl != NULL) {
    for (size_t i = 1; i < m->traits->as.list.len; ++i) {
      const anl_sexpr *decl = m->traits->as.list.items[i];
      if (!anh_form(decl, "trait")) continue;
      const anl_sexpr *nm = decl->as.list.items[1];
      anl_buf b;
      anl_buf_init(&b);
      bool emitted = false;
      if (!anh_emit_trait_decl_canonical(&b, decl, true, &emitted) ||
          !emitted) {
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      bool pushed = anh_entries_push(trl, nm->as.atom.data, nm->as.atom.len, &b);
      anl_buf_free(&b);
      if (!pushed) return ANL_ERR_OOM;
    }
  }
  if (m->impls && m->impls->kind == ANL_SEXPR_LIST && irl != NULL) {
    for (size_t i = 1; i < m->impls->as.list.len; ++i) {
      const anl_sexpr *decl = m->impls->as.list.items[i];
      if (!anh_form(decl, "impl")) continue;
      anl_buf b;
      anl_buf_init(&b);
      bool emitted = false;
      if (!anh_emit_impl_decl_canonical(&b, decl, &emitted) || !emitted) {
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      anl_buf key;
      anl_buf_init(&key);
      if (!anh_impl_entry_key(&key, decl)) {
        anl_buf_free(&key);
        anl_buf_free(&b);
        return ANL_ERR_FORMAT;
      }
      bool pushed = anh_entries_push(irl, (const char *)key.data, key.len, &b);
      anl_buf_free(&key);
      anl_buf_free(&b);
      if (!pushed) return ANL_ERR_OOM;
    }
  }
  return ANL_OK;
}

static bool anh_collect_actual(const anl_sexpr *consts,
                               const anl_sexpr *types, const anl_sexpr *fns,
                               const anl_sexpr *templates,
                               const anl_sexpr *traits, const anl_sexpr *impls,
                               anh_entry_list *cl, anh_entry_list *tl,
                               anh_entry_list *fl, anh_entry_list *ttl,
                               anh_entry_list *tfl, anh_entry_list *trl,
                               anh_entry_list *irl) {
  if (consts != NULL && cl != NULL) {
    for (size_t i = 1; i < consts->as.list.len; ++i) {
      const anl_sexpr *c = consts->as.list.items[i];
      const anl_sexpr *nm = c->as.list.items[1];
      anl_buf b;
      anl_buf_init(&b);
      bool ok = anh_emit_const_sexpr_canonical(&b, c);
      if (!ok) {
        anl_buf_free(&b);
        return false;
      }
      bool pushed = anh_entries_push(cl, nm->as.atom.data, nm->as.atom.len, &b);
      anl_buf_free(&b);
      if (!pushed) return false;
    }
  }
  for (size_t i = 1; i < types->as.list.len; ++i) {
    const anl_sexpr *t = types->as.list.items[i];
    const anl_sexpr *nm = t->as.list.items[2];
    anl_buf b;
    anl_buf_init(&b);
    bool ok = anh_emit_type_canonical(&b, t, false);
    if (!ok) {
      anl_buf_free(&b);
      return false;
    }
    bool pushed = anh_entries_push(tl, nm->as.atom.data, nm->as.atom.len, &b);
    anl_buf_free(&b);
    if (!pushed) return false;
  }
  for (size_t i = 1; i < fns->as.list.len; ++i) {
    const anl_sexpr *fn = fns->as.list.items[i];
    const anl_sexpr *nm = fn->as.list.items[1];
    anl_buf b;
    anl_buf_init(&b);
    bool ok = false;
    if (!anh_emit_fn_canonical(&b, fn, nm->as.atom.data, nm->as.atom.len, &ok) ||
        !ok) {
      anl_buf_free(&b);
      return false;
    }
    bool pushed = anh_entries_push(fl, nm->as.atom.data, nm->as.atom.len, &b);
    anl_buf_free(&b);
    if (!pushed) return false;
  }
  if (traits != NULL && trl != NULL) {
    for (size_t i = 1; i < traits->as.list.len; ++i) {
      const anl_sexpr *decl = traits->as.list.items[i];
      if (!anh_form(decl, "trait")) continue;
      const anl_sexpr *nm = decl->as.list.items[1];
      anl_buf b;
      anl_buf_init(&b);
      bool emitted = false;
      if (!anh_emit_trait_decl_canonical(&b, decl, true, &emitted) ||
          !emitted) {
        anl_buf_free(&b);
        return false;
      }
      bool pushed = anh_entries_push(trl, nm->as.atom.data, nm->as.atom.len, &b);
      anl_buf_free(&b);
      if (!pushed) return false;
    }
  }
  if (impls != NULL && irl != NULL) {
    for (size_t i = 1; i < impls->as.list.len; ++i) {
      const anl_sexpr *decl = impls->as.list.items[i];
      if (!anh_form(decl, "impl")) continue;
      anl_buf b;
      anl_buf_init(&b);
      bool emitted = false;
      if (!anh_emit_impl_decl_canonical(&b, decl, &emitted) || !emitted) {
        anl_buf_free(&b);
        return false;
      }
      anl_buf key;
      anl_buf_init(&key);
      if (!anh_impl_entry_key(&key, decl)) {
        anl_buf_free(&key);
        anl_buf_free(&b);
        return false;
      }
      bool pushed = anh_entries_push(irl, (const char *)key.data, key.len, &b);
      anl_buf_free(&key);
      anl_buf_free(&b);
      if (!pushed) return false;
    }
  }
  if (templates == NULL) return true;
  for (size_t i = 1; i < templates->as.list.len; ++i) {
    const anl_sexpr *e = templates->as.list.items[i];
    anl_buf b;
    anl_buf_init(&b);
    bool emitted = false;
    if (anh_form(e, "type")) {
      const anl_sexpr *nm = e->as.list.items[2];
      if (!anh_emit_template_type_canonical(&b, e, &emitted) || !emitted) {
        anl_buf_free(&b);
        return false;
      }
      bool pushed = anh_entries_push(ttl, nm->as.atom.data, nm->as.atom.len, &b);
      anl_buf_free(&b);
      if (!pushed) return false;
    } else if (anh_form(e, "fn")) {
      const anl_sexpr *nm = e->as.list.items[1];
      if (!anh_emit_template_fn_canonical(&b, e, &emitted) || !emitted) {
        anl_buf_free(&b);
        return false;
      }
      bool pushed = anh_entries_push(tfl, nm->as.atom.data, nm->as.atom.len, &b);
      anl_buf_free(&b);
      if (!pushed) return false;
    } else {
      anl_buf_free(&b);
      return false;
    }
  }
  return true;
}

static int anh_file(const char *path, const char *out_path, bool native) {
  if (verify_interfaces_once(path) != 0) return 1;
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_buf raw, lowered;
  anl_buf_init(&raw);
  anl_buf_init(&lowered);
  const char *diag_text = NULL;
  size_t diag_len = 0;
  anl_core_module module;
  anh_private_generics priv;
  memset(&priv, 0, sizeof priv);
  native_source_info ninfo;
  memset(&ninfo, 0, sizeof ninfo);
  char nerr[512];
  nerr[0] = '\0';
  anl_status status = ANL_OK;
  if (native) {
    if (!native_scan_source(&arena, path, &ninfo, nerr, sizeof nerr)) {
      fprintf(stderr, "anlangc: %s\n", nerr);
      anl_arena_destroy(&arena);
      anl_buf_free(&raw);
      anl_buf_free(&lowered);
      anl_diag_list_free(&diags);
      return 1;
    }
    if (!native_source_check_supported(&ninfo, path, nerr, sizeof nerr)) {
      fprintf(stderr, "anlangc: %s\n", nerr);
      anl_arena_destroy(&arena);
      anl_buf_free(&raw);
      anl_buf_free(&lowered);
      anl_diag_list_free(&diags);
      return 1;
    }
  }
  anl_export_const_list consts;
  consts.items = NULL;
  consts.count = 0;
  status = anh_load_source(path, &arena, &diags, &module,
                           &diag_text, &diag_len, &raw, &lowered, &priv,
                           &consts);
  anl_buf out;
  anl_buf_init(&out);
  char contract[65], codegen[65];
  if (status == ANL_OK) {
    status = anh_generate_ex(&module, &priv, native ? &ninfo : NULL, &consts,
                             &out, contract, codegen);
  }
  int rc = 0;
  if (status != ANL_OK) {
    report_diags(stderr, diag_text, diag_len, &diags, "anh failed", status);
    rc = 1;
  } else if (out_path != NULL && strcmp(out_path, "-") != 0) {
    if (!anl_write_file_atomic(out_path,
                               out.data != NULL ? (const void *)out.data
                                                : (const void *)"",
                               out.len)) {
      fprintf(stderr, "anlangc: cannot write '%s'\n", out_path);
      rc = 1;
    }
  } else if (out.len > 0) {
    fwrite(out.data, 1, out.len, stdout);
  }
  anl_buf_free(&out);
  anl_buf_free(&raw);
  anl_buf_free(&lowered);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return rc;
}

static void anh_print_template_params(FILE *out, const anl_sexpr *decl) {
  const anl_sexpr *tp = NULL;
  if (decl && decl->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < decl->as.list.len; ++i)
      if (anh_form(decl->as.list.items[i], "type-params")) {
        tp = decl->as.list.items[i];
        break;
      }
  }
  fputc('<', out);
  if (tp && tp->as.list.len == 2 &&
      tp->as.list.items[1]->kind == ANL_SEXPR_LIST) {
    const anl_sexpr *inner = tp->as.list.items[1];
    for (size_t i = 0; i < inner->as.list.len; ++i) {
      if (i > 0) fputc(',', out);
      const anl_sexpr *a = inner->as.list.items[i];
      if (a && a->kind == ANL_SEXPR_ATOM)
        fwrite(a->as.atom.data, 1, a->as.atom.len, out);
    }
  }
  fputc('>', out);
}

static bool anh_name_in_entries(const anh_entry_list *l, const char *name,
                                size_t name_len) {
  for (size_t i = 0; i < l->len; ++i)
    if (l->items[i].name_len == name_len &&
        memcmp(l->items[i].name, name, name_len) == 0)
      return true;
  return false;
}

static void anh_report_missing_templates(FILE *out, const anl_core_module *m,
                                         const anh_private_generics *priv,
                                         const anh_entry_list *exp_tt,
                                         const anh_entry_list *exp_tf,
                                         const anh_entry_list *act_tt,
                                         const anh_entry_list *act_tf) {
  int printed = 0;
  for (size_t i = 0; i < exp_tt->len && printed < 10; ++i) {
    const anh_entry *e = &exp_tt->items[i];
    if (anh_name_in_entries(act_tt, e->name, e->name_len)) continue;
    const anl_sexpr *decl = NULL;
    if (m->types && m->types->kind == ANL_SEXPR_LIST) {
      for (size_t j = 1; j < m->types->as.list.len; ++j) {
        const anl_sexpr *t = m->types->as.list.items[j];
        if (!anh_source_type_ok(t) || !anh_type_is_generic(t)) continue;
        if (anh_priv_has(priv ? priv->types : NULL, t->as.list.items[2]))
          continue;
        if (t->as.list.items[2]->as.atom.len == e->name_len &&
            memcmp(t->as.list.items[2]->as.atom.data, e->name, e->name_len) == 0) {
          decl = t;
          break;
        }
      }
    }
    if (decl == NULL) continue;
    fprintf(out, "E_TYPE_INVALID [INTERFACE] generic template for %.*s.%.*s",
            (int)m->id_len, m->id ? m->id : "", (int)e->name_len, e->name);
    anh_print_template_params(out, decl);
    fputs(" is missing from interface\n", out);
    printed++;
  }
  for (size_t i = 0; i < exp_tf->len && printed < 10; ++i) {
    const anh_entry *e = &exp_tf->items[i];
    if (anh_name_in_entries(act_tf, e->name, e->name_len)) continue;
    const anl_sexpr *decl = NULL;
    if (m->functions && m->functions->kind == ANL_SEXPR_LIST) {
      for (size_t j = 1; j < m->functions->as.list.len; ++j) {
        const anl_sexpr *fn = m->functions->as.list.items[j];
        if (!anh_source_fn_ok(fn) || !anh_fn_is_generic(fn)) continue;
        if (anh_priv_has(priv ? priv->fns : NULL, fn->as.list.items[1]))
          continue;
        if (fn->as.list.items[1]->as.atom.len == e->name_len &&
            memcmp(fn->as.list.items[1]->as.atom.data, e->name, e->name_len) == 0) {
          decl = fn;
          break;
        }
      }
    }
    if (decl == NULL) continue;
    fprintf(out, "E_TYPE_INVALID [INTERFACE] generic template for %.*s.%.*s",
            (int)m->id_len, m->id ? m->id : "", (int)e->name_len, e->name);
    anh_print_template_params(out, decl);
    fputs(" is missing from interface\n", out);
    printed++;
  }
}

typedef struct anh_section_hash_check {
  bool ok;
  bool expected_present;
  bool actual_present;
  bool has_contract;
  bool has_codegen;
  bool contract_valid;
  bool codegen_valid;
  char exp_contract[65];
  char exp_codegen[65];
  char stored_contract[65];
  char stored_codegen[65];
  char act_contract[65];
  char act_codegen[65];
} anh_section_hash_check;

static bool anh_section_extract_hash(const anl_sexpr *sec, const char *field,
                                     char out[65], bool *present) {
  *present = false;
  out[0] = '\0';
  if (sec == NULL || sec->kind != ANL_SEXPR_LIST) return true;
  for (size_t i = 1; i < sec->as.list.len; ++i) {
    const anl_sexpr *item = sec->as.list.items[i];
    if (!anh_form(item, field)) continue;
    if (*present) return false;
    if (item->as.list.len != 2u ||
        !anh_valid_hash_string(item->as.list.items[1])) {
      return false;
    }
    memcpy(out, item->as.list.items[1]->as.string.data, 64u);
    out[64] = '\0';
    *present = true;
  }
  return true;
}

static bool anh_eval_section_hashes(const anl_sexpr *sec,
                                    const char *decl_form, bool is_trait,
                                    bool include_codegen_bodies,
                                    bool exp_present, const char *exp_c,
                                    const char *exp_g,
                                    anh_section_hash_check *out) {
  memset(out, 0, sizeof *out);
  out->expected_present = exp_present;
  if (exp_present) {
    memcpy(out->exp_contract, exp_c != NULL ? exp_c : "", 64u);
    out->exp_contract[64] = '\0';
    memcpy(out->exp_codegen, exp_g != NULL ? exp_g : "", 64u);
    out->exp_codegen[64] = '\0';
  }
  if (sec == NULL) {
    out->ok = !exp_present;
    return true;
  }
  bool stored_c = false, stored_g = false;
  bool extracted =
      anh_section_extract_hash(sec, "contract-hash", out->stored_contract,
                               &stored_c) &&
      anh_section_extract_hash(sec, "codegen-hash", out->stored_codegen,
                               &stored_g);
  out->has_contract = stored_c;
  out->has_codegen = stored_g;
  bool present = false;
  bool hashed =
      anh_hash_decl_section(sec, decl_form, is_trait, false,
                            out->act_contract, &present) &&
      anh_hash_decl_section(sec, decl_form, is_trait,
                            include_codegen_bodies, out->act_codegen,
                            &present);
  if (!extracted || !hashed) {
    out->ok = false;
    return true;
  }
  out->actual_present = present;
  out->contract_valid =
      stored_c && strcmp(out->stored_contract, out->act_contract) == 0;
  out->codegen_valid =
      stored_g && strcmp(out->stored_codegen, out->act_codegen) == 0;
  out->ok = present == exp_present &&
            (!present ||
             (out->contract_valid && out->codegen_valid &&
              strcmp(out->act_contract, out->exp_contract) == 0 &&
              strcmp(out->act_codegen, out->exp_codegen) == 0));
  return true;
}

static void anh_report_section_hash(FILE *out, const char *label,
                                    const anh_section_hash_check *h,
                                    int *diff_count) {
  if (h->ok) return;
  if (h->expected_present != h->actual_present) {
    if (!h->actual_present) {
      if (*diff_count < 10)
        fprintf(out, "  %s section: missing in interface\n", label);
    } else {
      if (*diff_count < 10)
        fprintf(out, "  %s section: unexpected in interface\n", label);
    }
    (*diff_count)++;
    return;
  }
  if (!h->actual_present) return;
  if (!h->has_contract || !h->contract_valid ||
      strcmp(h->act_contract, h->exp_contract) != 0) {
    if (*diff_count < 10) {
      const char *got = h->has_contract ? h->stored_contract : "(missing)";
      fprintf(out, "  %s contract-hash: expected %s, got %s\n", label,
              h->exp_contract, got);
    }
    (*diff_count)++;
  }
  if (!h->has_codegen || !h->codegen_valid ||
      strcmp(h->act_codegen, h->exp_codegen) != 0) {
    if (*diff_count < 10) {
      const char *got = h->has_codegen ? h->stored_codegen : "(missing)";
      fprintf(out, "  %s codegen-hash: expected %s, got %s\n", label,
              h->exp_codegen, got);
    }
    (*diff_count)++;
  }
}

static int anh_check_impl(const char *iface_path, const char *src_path,
                          bool for_build) {
  int rc = 1;
  anl_buf iface;
  anl_buf_init(&iface);
  anl_arena iarena;
  anl_arena_init(&iarena, 0);
  anl_diag_list idiags;
  anl_diag_list_init(&idiags);
  anl_arena sarena;
  anl_arena_init(&sarena, 0);
  anl_diag_list sdiags;
  anl_diag_list_init(&sdiags);
  anl_buf raw, lowered;
  anl_buf_init(&raw);
  anl_buf_init(&lowered);
  anl_buf expected;
  anl_buf_init(&expected);
  anh_entry_list ec = {0}, ac = {0};
  anh_entry_list et = {0}, ef = {0}, at = {0}, af = {0};
  anh_entry_list ett = {0}, eft = {0}, att = {0}, aft = {0};
  anh_entry_list etr = {0}, eir = {0}, atr = {0}, air = {0};
  anh_private_generics priv;
  memset(&priv, 0, sizeof priv);
  anl_export_const_list consts;
  consts.items = NULL;
  consts.count = 0;

  anl_status st = read_file(iface_path, &iface);
  if (st != ANL_OK) {
    if (for_build)
      fprintf(stderr, "interface check failed: %s: cannot read interface: %s\n",
              iface_path, anl_status_name(st));
    else
      fprintf(stderr, "anh check failed: cannot read interface '%s': %s\n",
              iface_path, anl_status_name(st));
    goto done;
  }
  if (iface.len > ((size_t)8u << 20)) {
    if (for_build)
      fprintf(stderr, "interface check failed: %s: interface file is too large\n",
              iface_path);
    else
      fprintf(stderr, "anh check failed: interface file '%s' is too large\n",
              iface_path);
    goto done;
  }
  const char *itext = iface.data ? (const char *)iface.data : "";
  anl_sexpr *root = NULL;
  st = anl_sexpr_parse_comments(&iarena, itext, iface.len, &root, &idiags);
  if (st != ANL_OK) {
    if (for_build)
      fprintf(stderr, "interface check failed: %s: invalid interface\n",
              iface_path);
    else
      fprintf(stderr, "anh check failed: invalid interface '%s'\n", iface_path);
    report_diags(stderr, itext, iface.len, &idiags, "invalid interface", st);
    goto done;
  }
  const anl_sexpr *mod_node = NULL;
  const anl_sexpr *consts_section = NULL;
  const anl_sexpr *types = NULL;
  const anl_sexpr *fns = NULL;
  const anl_sexpr *traits_section = NULL;
  const anl_sexpr *impls_section = NULL;
  const anl_sexpr *templates = NULL;
  const anl_sexpr *actual_trait_objects = NULL;
  bool native_iface = false;
  if (root != NULL && root->kind == ANL_SEXPR_LIST) {
    for (size_t i = 2; i < root->as.list.len; ++i) {
      if (anh_form(root->as.list.items[i], "abi")) native_iface = true;
    }
    size_t to_count = 0;
    actual_trait_objects = anh_to_find_section(root, &to_count);
    if (to_count > 1u) {
      fprintf(stderr,
              "E_TYPE_INVALID [INTERFACE] malformed trait-objects section: "
              "duplicate trait-objects section\n");
      goto done;
    }
    if (actual_trait_objects != NULL) {
      char toerr[256];
      toerr[0] = '\0';
      anh_to_status tost = anh_validate_trait_objects_section(
          actual_trait_objects, toerr, sizeof toerr);
      if (tost == ANH_TO_STATUS_VERSION) {
        fprintf(stderr, "E_FFI_ABI [FFI] %s\n", toerr);
        goto done;
      } else if (tost != ANH_TO_STATUS_OK) {
        fprintf(stderr,
                "E_TYPE_INVALID [INTERFACE] malformed trait-objects section: "
                "%s\n", toerr);
        goto done;
      }
    }
  }
  if (native_iface) {
    anl_dual_interface actual;
    char nerr[512];
    nerr[0] = '\0';
    st = anl_dual_interface_parse(&iarena, itext, iface.len, &actual, nerr,
                                  sizeof nerr);
    if (st == ANL_OK) {
      st = anl_dual_meta_compatible(&actual.meta, nerr, sizeof nerr);
    }
    if (st != ANL_OK) {
      if (for_build)
        fprintf(stderr, "interface check failed: %s: %s\n", iface_path, nerr);
      else
        fprintf(stderr, "anh check failed: %s: %s\n", iface_path, nerr);
      goto done;
    }
    native_source_info ninfo;
    memset(&ninfo, 0, sizeof ninfo);
    if (!native_scan_source(&sarena, src_path, &ninfo, nerr, sizeof nerr) ||
        !native_source_check_supported(&ninfo, src_path, nerr, sizeof nerr)) {
      if (for_build)
        fprintf(stderr, "interface check failed: %s: %s\n", iface_path, nerr);
      else
        fprintf(stderr, "anh check failed: %s\n", nerr);
      goto done;
    }
    anl_core_module nmod;
    const char *ndiag_text = NULL;
    size_t ndiag_len = 0;
    st = anh_load_source(src_path, &sarena, &sdiags, &nmod, &ndiag_text,
                         &ndiag_len, &raw, &lowered, &priv, &consts);
    if (st == ANL_OK) {
      st = anh_generate_ex(&nmod, &priv, &ninfo, &consts, &expected, NULL,
                           NULL);
    }
    if (st != ANL_OK) {
      if (for_build)
        fprintf(stderr, "interface check failed: %s\n", iface_path);
      report_diags(stderr, ndiag_text, ndiag_len, &sdiags,
                   for_build ? "interface check failed" : "anh check failed",
                   st);
      goto done;
    }
    anl_dual_interface exp_iface;
    nerr[0] = '\0';
    st = anl_dual_interface_parse(
        &sarena, expected.data != NULL ? (const char *)expected.data : "",
        expected.len, &exp_iface, nerr, sizeof nerr);
    if (st != ANL_OK ||
        !anh_collect_actual(exp_iface.consts, exp_iface.types,
                            exp_iface.functions, NULL, NULL, NULL, &ec, &et,
                            &ef, &ett, &eft, NULL, NULL) ||
        !anh_collect_actual(actual.consts, actual.types, actual.functions,
                            NULL, NULL, NULL, &ac, &at, &af, &att, &aft, NULL,
                            NULL)) {
      if (for_build)
        fprintf(stderr, "interface check failed: %s: cannot normalize "
                        "interface\n", iface_path);
      else
        fprintf(stderr, "anh check failed: cannot normalize interface '%s'\n",
                iface_path);
      goto done;
    }
    bool same_module =
        strcmp(actual.module_id, exp_iface.module_id) == 0;
    bool same_meta =
        actual.meta.abi_version == exp_iface.meta.abi_version &&
        actual.meta.layout_version == exp_iface.meta.layout_version &&
        strcmp(actual.meta.target, exp_iface.meta.target) == 0 &&
        strcmp(actual.meta.compiler, exp_iface.meta.compiler) == 0 &&
        strcmp(actual.meta.contract_hash, exp_iface.meta.contract_hash) == 0 &&
        strcmp(actual.meta.codegen_hash, exp_iface.meta.codegen_hash) == 0;
    bool same_entries = anh_entries_equal(&ec, &ac) &&
                        anh_entries_equal(&et, &at) &&
                        anh_entries_equal(&ef, &af);
    if (same_module && same_meta && same_entries) {
      if (!for_build) {
        fputs("anh check ok: ", stdout);
        fputs(actual.module_id, stdout);
        fputc('\n', stdout);
      }
      rc = 0;
    } else {
      if (for_build)
        fprintf(stderr, "interface mismatch: %s\n", iface_path);
      else
        fputs("anh check failed:\n", stderr);
      int diffs = 0;
      if (!same_module) {
        fprintf(stderr, "  module: expected %s, got %s\n",
                exp_iface.module_id, actual.module_id);
        diffs++;
      }
      if (!same_meta) {
        if (actual.meta.abi_version != exp_iface.meta.abi_version) {
          fprintf(stderr, "  abi.version: expected %d, got %d\n",
                  exp_iface.meta.abi_version, actual.meta.abi_version);
          diffs++;
        }
        if (actual.meta.layout_version != exp_iface.meta.layout_version) {
          fprintf(stderr, "  abi.layout-version: expected %d, got %d\n",
                  exp_iface.meta.layout_version,
                  actual.meta.layout_version);
          diffs++;
        }
        if (strcmp(actual.meta.target, exp_iface.meta.target) != 0) {
          fprintf(stderr, "  abi.target: expected %s, got %s\n",
                  exp_iface.meta.target, actual.meta.target);
          diffs++;
        }
        if (strcmp(actual.meta.compiler, exp_iface.meta.compiler) != 0) {
          fprintf(stderr, "  abi.compiler-version: expected %s, got %s\n",
                  exp_iface.meta.compiler, actual.meta.compiler);
          diffs++;
        }
        if (strcmp(actual.meta.contract_hash,
                   exp_iface.meta.contract_hash) != 0) {
          fprintf(stderr, "  abi.contract-hash: expected %s, got %s\n",
                  exp_iface.meta.contract_hash, actual.meta.contract_hash);
          diffs++;
        }
        if (strcmp(actual.meta.codegen_hash,
                   exp_iface.meta.codegen_hash) != 0) {
          fprintf(stderr, "  abi.codegen-hash: expected %s, got %s\n",
                  exp_iface.meta.codegen_hash, actual.meta.codegen_hash);
          diffs++;
        }
      }
      anh_report_entries(stderr, "const", &ec, &ac, &diffs);
      anh_report_entries(stderr, "type", &et, &at, &diffs);
      anh_report_entries(stderr, "function", &ef, &af, &diffs);
      if (diffs == 0) fputs("  interface differs\n", stderr);
    }
    goto done;
  }
  if (!anh_validate_root(root, &consts_section, &types, &fns,
                         &traits_section, &impls_section, &templates,
                         &mod_node)) {
    if (for_build)
      fprintf(stderr, "interface check failed: %s: invalid interface structure\n",
              iface_path);
    else
      fprintf(stderr, "anh check failed: invalid interface structure in '%s'\n",
              iface_path);
    goto done;
  }

  anl_core_module module;
  const char *diag_text = NULL;
  size_t diag_len = 0;
  st = anh_load_source(src_path, &sarena, &sdiags, &module, &diag_text,
                       &diag_len, &raw, &lowered, &priv, &consts);
  if (st == ANL_OK)
    st = anh_generate(&module, &priv, &consts, &expected);
  if (st != ANL_OK) {
    if (for_build) fprintf(stderr, "interface check failed: %s\n", iface_path);
    report_diags(stderr, diag_text, diag_len, &sdiags,
                 for_build ? "interface check failed" : "anh check failed", st);
    goto done;
  }
  if (anh_collect_expected(&module, &priv, &consts, &ec, &et, &ef, &ett,
                           &eft, &etr, &eir) != ANL_OK ||
      !anh_collect_actual(consts_section, types, fns, templates,
                          traits_section, impls_section, &ac, &at, &af, &att,
                          &aft, &atr, &air)) {
    if (for_build)
      fprintf(stderr, "interface check failed: %s: cannot normalize interface\n",
              iface_path);
    else
      fprintf(stderr, "anh check failed: cannot normalize interface '%s'\n",
              iface_path);
    goto done;
  }

  const anl_sexpr *expected_trait_objects = NULL;
  {
    anl_sexpr *eroot = NULL;
    size_t ecnt = 0;
    if (expected.len > 0u &&
        anl_sexpr_parse_comments(&sarena,
                                 (const char *)expected.data, expected.len,
                                 &eroot, NULL) == ANL_OK) {
      expected_trait_objects = anh_to_find_section(eroot, &ecnt);
    }
  }
  bool same_trait_objects = false;
  if (expected_trait_objects == NULL && actual_trait_objects == NULL) {
    same_trait_objects = true;
  } else if (expected_trait_objects != NULL && actual_trait_objects != NULL) {
    anl_buf eto, ato;
    anl_buf_init(&eto);
    anl_buf_init(&ato);
    bool eok = anh_to_canonical_section(expected_trait_objects, &eto);
    bool aok = anh_to_canonical_section(actual_trait_objects, &ato);
    same_trait_objects = eok && aok && eto.len == ato.len &&
                         (eto.len == 0u ||
                          memcmp(eto.data, ato.data, eto.len) == 0);
    anl_buf_free(&eto);
    anl_buf_free(&ato);
  }
  build_trait_fingerprint sfp;
  memset(&sfp, 0, sizeof sfp);
  if (!build_trait_fingerprint_from_module(&module, &sfp)) {
    if (for_build)
      fprintf(stderr, "interface check failed: %s: cannot normalize "
                      "interface\n", iface_path);
    else
      fprintf(stderr, "anh check failed: cannot normalize interface '%s'\n",
              iface_path);
    goto done;
  }
  anh_section_hash_check trait_hashes, impl_hashes;
  anh_eval_section_hashes(traits_section, "trait", true, true,
                          sfp.has_traits, sfp.traits_contract,
                          sfp.traits_codegen, &trait_hashes);
  anh_eval_section_hashes(impls_section, "impl", false, false,
                          sfp.has_impls, sfp.impls_contract,
                          sfp.impls_codegen, &impl_hashes);
  bool same_hashes = trait_hashes.ok && impl_hashes.ok;
  bool same_entries = anh_entries_equal(&ec, &ac) &&
                      anh_entries_equal(&et, &at) &&
                      anh_entries_equal(&ef, &af) &&
                      anh_entries_equal(&ett, &att) &&
                      anh_entries_equal(&eft, &aft) &&
                      anh_entries_equal(&etr, &atr) &&
                      anh_entries_equal(&eir, &air) &&
                      same_trait_objects && same_hashes;
  bool same_module = module.id_len == mod_node->as.atom.len &&
      (module.id_len == 0 ||
       memcmp(module.id, mod_node->as.atom.data, module.id_len) == 0);
  if (same_module && same_entries) {
    if (!for_build) {
      fputs("anh check ok: ", stdout);
      if (module.id_len > 0) fwrite(module.id, 1, module.id_len, stdout);
      fputc('\n', stdout);
    }
    rc = 0;
  } else {
    if (for_build)
      fprintf(stderr, "interface mismatch: %s\n", iface_path);
    else
      fputs("anh check failed:\n", stderr);
    int diffs = 0;
    if (!same_module) {
      const char *exp_id = module.id ? module.id : "";
      const char *got_id = mod_node->as.atom.data ? mod_node->as.atom.data : "";
      fprintf(stderr, "  module: expected %.*s, got %.*s\n",
              (int)module.id_len, exp_id, (int)mod_node->as.atom.len, got_id);
      diffs++;
    }
    anh_report_entries(stderr, "const", &ec, &ac, &diffs);
    anh_report_entries(stderr, "type", &et, &at, &diffs);
    anh_report_entries(stderr, "function", &ef, &af, &diffs);
    anh_report_entries(stderr, "template type", &ett, &att, &diffs);
    anh_report_entries(stderr, "template function", &eft, &aft, &diffs);
    anh_report_entries(stderr, "trait", &etr, &atr, &diffs);
    anh_report_entries(stderr, "impl", &eir, &air, &diffs);
    anh_report_section_hash(stderr, "trait", &trait_hashes, &diffs);
    anh_report_section_hash(stderr, "impl", &impl_hashes, &diffs);
    if (!same_trait_objects)
      anh_to_report_mismatch(stderr, expected_trait_objects,
                             actual_trait_objects);
    anh_report_missing_templates(stderr, &module, &priv, &ett, &eft,
                                 &att, &aft);
    if (diffs == 0) fputs("  interface differs\n", stderr);
  }

done:
  anh_entries_free(&ec);
  anh_entries_free(&ac);
  anh_entries_free(&et);
  anh_entries_free(&ef);
  anh_entries_free(&at);
  anh_entries_free(&af);
  anh_entries_free(&ett);
  anh_entries_free(&eft);
  anh_entries_free(&att);
  anh_entries_free(&aft);
  anh_entries_free(&etr);
  anh_entries_free(&eir);
  anh_entries_free(&atr);
  anh_entries_free(&air);
  anl_buf_free(&expected);
  anl_buf_free(&raw);
  anl_buf_free(&lowered);
  anl_diag_list_free(&sdiags);
  anl_arena_destroy(&sarena);
  anl_diag_list_free(&idiags);
  anl_arena_destroy(&iarena);
  anl_buf_free(&iface);
  return rc;
}

static int anh_check_file(const char *iface_path, const char *src_path) {
  return anh_check_impl(iface_path, src_path, false);
}

/* --- build-time .anh verification for imported modules ------------------ */

typedef struct build_path_list {
  char **items;
  size_t len;
  size_t cap;
} build_path_list;

static bool build_path_list_has(const build_path_list *l, const char *p) {
  for (size_t i = 0; i < l->len; ++i)
    if (strcmp(l->items[i], p) == 0) return true;
  return false;
}

static bool build_path_list_push(build_path_list *l, const char *p) {
  if (l->len == l->cap) {
    size_t ncap = l->cap ? l->cap * 2u : 8u;
    char **grown = (char **)realloc(l->items, ncap * sizeof *grown);
    if (grown == NULL) return false;
    l->items = grown;
    l->cap = ncap;
  }
  size_t n = strlen(p);
  char *copy = (char *)malloc(n + 1u);
  if (copy == NULL) return false;
  memcpy(copy, p, n + 1u);
  l->items[l->len++] = copy;
  return true;
}

static void build_path_list_free(build_path_list *l) {
  for (size_t i = 0; i < l->len; ++i) free(l->items[i]);
  free(l->items);
  l->items = NULL;
  l->len = 0;
  l->cap = 0;
}

static bool build_sexpr_form(const anl_sexpr *e, const char *h) {
  return e != NULL && e->kind == ANL_SEXPR_LIST && e->as.list.len >= 1 &&
         e->as.list.items[0]->kind == ANL_SEXPR_ATOM &&
         e->as.list.items[0]->as.atom.len == strlen(h) &&
         memcmp(e->as.list.items[0]->as.atom.data, h, strlen(h)) == 0;
}

static bool build_interface_path(const char *src, char *out, size_t cap) {
  if (!path_has_suffix(src, ".anl")) return false;
  size_t len = strlen(src);
  if (len + 1u > cap) return false;
  memcpy(out, src, len - 4u);
  memcpy(out + len - 4u, ".anh", 5u);
  return true;
}

static int build_verify_imports_rec(const char *path, int depth,
                                    build_path_list *visited,
                                    build_path_list *checked) {
  if (depth >= 32) return 0;
  anl_buf raw;
  anl_buf_init(&raw);
  if (read_file(path, &raw) != ANL_OK) {
    anl_buf_free(&raw);
    return 0;
  }
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_sexpr *root = NULL;
  const char *text = raw.data != NULL ? (const char *)raw.data : "";
  anl_status st = anl_sexpr_parse_comments(&arena, text, raw.len, &root, &diags);
  int rc = 0;
  if (st != ANL_OK || root == NULL || root->kind != ANL_SEXPR_LIST) goto done;
  for (size_t i = 2; i < root->as.list.len && rc == 0; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (!build_sexpr_form(item, "import") || item->as.list.len < 2 ||
        item->as.list.len > 3)
      continue;
    const anl_sexpr *str = item->as.list.items[1];
    if (str == NULL || str->kind != ANL_SEXPR_STRING) continue;
    size_t line = 1;
    size_t col = 1;
    diag_line_col(text, raw.len, str->span.start, &line, &col);
    char *resolved = NULL;
    size_t diag_before = diags.len;
    anl_status rst = anl_resolve_import_at(
        &arena, &g_cli_import_context, path, str->as.string.data,
        str->as.string.len, line, col, &resolved, &diags);
    if (rst != ANL_OK) {
      if (diags.len > diag_before) {
        diags.items[diag_before].span.start = str->span.start;
        diags.items[diag_before].span.end = str->span.end;
      }
      if (g_cli_import_context.manifest != NULL) {
        g_diag_file = path;
        report_diags(stderr, text, raw.len, &diags,
                     "import resolution failed", rst);
      }
      rc = 1;
      break;
    }
    if (resolved == NULL) {
      rc = 1;
      break;
    }
    char *canon = realpath(resolved, NULL);
    if (canon == NULL) {
      if (g_cli_import_context.manifest != NULL) {
        anl_diag d = {.code = ANL_DIAG_IO, .rule = "IMPORT",
                      .node = (size_t)-1,
                      .span = {str->span.start, str->span.end},
                      .message = "cannot resolve import target"};
        if (anl_diag_list_push(&diags, d)) {
          g_diag_file = path;
          report_diags(stderr, text, raw.len, &diags,
                       "import resolution failed", ANL_ERR_IO);
        }
        rc = 1;
        break;
      }
      continue;
    }
    if (build_path_list_has(visited, canon)) {
      free(canon);
      continue;
    }
    if (!build_path_list_push(visited, canon) ||
        !build_path_list_push(checked, canon)) {
      free(canon);
      rc = 1;
      break;
    }
    if (path_has_suffix(canon, ".anl")) {
      char iface[4096];
      if (build_interface_path(canon, iface, sizeof iface)) {
        struct stat ist;
        if (stat(iface, &ist) == 0) {
          if (anh_check_impl(iface, canon, true) != 0) {
            free(canon);
            rc = 1;
            break;
          }
        }
      }
    }
    rc = build_verify_imports_rec(canon, depth + 1, visited, checked);
    free(canon);
  }
done:
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  anl_buf_free(&raw);
  return rc;
}

static int build_verify_interfaces(const char *input) {
  char *root_canon = realpath(input, NULL);
  const char *root_path = root_canon != NULL ? root_canon : input;
  build_path_list visited = {0}, checked = {0};
  int rc = 0;
  if (!build_path_list_push(&visited, root_path)) {
    rc = 1;
  } else {
    rc = build_verify_imports_rec(root_path, 0, &visited, &checked);
  }
  build_path_list_free(&visited);
  build_path_list_free(&checked);
  free(root_canon);
  return rc;
}

static int verify_interfaces_once(const char *input) {
  if (!path_has_suffix(input, ".anl")) return 0;
  char *canon = realpath(input, NULL);
  const char *key = canon != NULL ? canon : input;
  if (g_verified_interface_key[0] != '\0' &&
      strcmp(g_verified_interface_key, key) == 0) {
    free(canon);
    return 0;
  }
  int rc = build_verify_interfaces(input);
  if (rc == 0 && strlen(key) < sizeof g_verified_interface_key) {
    memcpy(g_verified_interface_key, key, strlen(key) + 1u);
  }
  free(canon);
  return rc;
}

static void build_native_lib_list_free(build_native_lib_list *l) {
  if (l == NULL) return;
  for (size_t i = 0; i < l->len; ++i) {
    free(l->items[i].anh_path);
    free(l->items[i].bin_path);
    free(l->items[i].module_id);
    free(l->items[i].abi_symbol);
  }
  free(l->items);
  l->items = NULL;
  l->len = 0;
  l->cap = 0;
}

static char *native_strdup(const char *s) {
  size_t n = strlen(s);
  char *copy = (char *)malloc(n + 1u);
  if (copy != NULL) memcpy(copy, s, n + 1u);
  return copy;
}

static bool build_native_lib_list_push(build_native_lib_list *l,
                                       const char *anh_path, const char *bin_path,
                                       const char *module_id,
                                       const char *abi_symbol, bool dynamic,
                                       const char anh_sha[65],
                                       const char bin_sha[65]) {
  if (l->len == l->cap) {
    size_t ncap = l->cap == 0u ? 4u : l->cap * 2u;
    build_native_lib *grown =
        (build_native_lib *)realloc(l->items, ncap * sizeof *grown);
    if (grown == NULL) return false;
    l->items = grown;
    l->cap = ncap;
  }
  build_native_lib *slot = &l->items[l->len];
  memset(slot, 0, sizeof *slot);
  slot->anh_path = native_strdup(anh_path);
  slot->bin_path = native_strdup(bin_path);
  slot->module_id = native_strdup(module_id);
  slot->abi_symbol = native_strdup(abi_symbol);
  if (slot->anh_path == NULL || slot->bin_path == NULL ||
      slot->module_id == NULL || slot->abi_symbol == NULL) {
    free(slot->anh_path);
    free(slot->bin_path);
    free(slot->module_id);
    free(slot->abi_symbol);
    return false;
  }
  slot->dynamic = dynamic;
  memcpy(slot->anh_sha, anh_sha, 65u);
  memcpy(slot->bin_sha, bin_sha, 65u);
  l->len += 1u;
  return true;
}

static bool native_sha256_bytes(const unsigned char *data, size_t len,
                                char out[65]) {
  anl_sha256_ctx ctx;
  anl_sha256_init(&ctx);
  if (len > 0u) anl_sha256_update(&ctx, data, len);
  anl_sha256_final_hex(&ctx, out);
  return true;
}

static bool native_regular_readable(const char *path) {
  struct stat st;
  return stat(path, &st) == 0 && S_ISREG(st.st_mode) &&
         access(path, R_OK) == 0;
}

static bool native_join_candidate(char *out, size_t cap, const char *dir,
                                  const char *mid, const char *stem,
                                  const char *ext) {
  size_t dl = strlen(dir), ml = strlen(mid), sl = strlen(stem),
         el = strlen(ext);
  if (dl + ml + sl + el + 1u > cap) return false;
  size_t k = 0;
  memcpy(out + k, dir, dl); k += dl;
  memcpy(out + k, mid, ml); k += ml;
  memcpy(out + k, stem, sl); k += sl;
  memcpy(out + k, ext, el); k += el;
  out[k] = '\0';
  return true;
}

static void native_err_append(char *err, size_t errcap, size_t *pos,
                              const char *s) {
  if (*pos + 1u >= errcap) return;
  size_t n = strlen(s);
  if (n > errcap - 1u - *pos) n = errcap - 1u - *pos;
  memcpy(err + *pos, s, n);
  *pos += n;
  err[*pos] = '\0';
}

static bool native_lib_find_binary(const char *anh_path, char *out,
                                   size_t cap, char *err, size_t errcap) {
  const char *slash = strrchr(anh_path, '/');
  size_t dir_len = slash != NULL ? (size_t)(slash - anh_path) + 1u : 0u;
  const char *base = slash != NULL ? slash + 1 : anh_path;
  size_t base_len = strlen(base);
  size_t stem_len = base_len;
  if (base_len > 4u && strcmp(base + base_len - 4u, ".anh") == 0) {
    stem_len -= 4u;
  }
  char stem[1024];
  char dir[1024];
  if (stem_len >= sizeof stem || dir_len >= sizeof dir) {
    snprintf(err, errcap, "import path is too long");
    return false;
  }
  memcpy(stem, base, stem_len);
  stem[stem_len] = '\0';
  if (dir_len > 0u) memcpy(dir, anh_path, dir_len);
  dir[dir_len] = '\0';
  char cand[2048];
  if (!native_join_candidate(cand, sizeof cand, dir, "", stem, ".anlo") ||
      !native_regular_readable(cand)) {
    if (!native_join_candidate(cand, sizeof cand, dir, "lib", stem, ".anla") ||
        !native_regular_readable(cand)) {
      if (!native_join_candidate(cand, sizeof cand, dir, "lib", stem, ".anlo") ||
          !native_regular_readable(cand)) {
        if (!native_join_candidate(cand, sizeof cand, dir, "lib", stem,
                                   ".anl.so") ||
            !native_regular_readable(cand)) {
          if (!native_join_candidate(cand, sizeof cand, dir, "", stem,
                                     ".anl.so") ||
              !native_regular_readable(cand)) {
            cand[0] = '\0';
          }
        }
      }
    }
  }
  if (cand[0] != '\0') {
    if (strlen(cand) >= cap) {
      snprintf(err, errcap, "library path is too long");
      return false;
    }
    snprintf(out, cap, "%s", cand);
    return true;
  }
  const char *lib_path = getenv("ANLANG_LIB_PATH");
  if (lib_path != NULL && lib_path[0] != '\0') {
    const char *p = lib_path;
    while (*p != '\0') {
      const char *colon = strchr(p, ':');
      size_t seg_len = colon != NULL ? (size_t)(colon - p) : strlen(p);
      if (seg_len > 0u && seg_len + 1u < 1000u) {
        char lc[1024];
        memcpy(lc, p, seg_len);
        lc[seg_len] = '/';
        lc[seg_len + 1u] = '\0';
        char tried[2048];
        const char *mids[5] = {"", "lib", "lib", "lib", ""};
        const char *exts[5] = {".anlo", ".anla", ".anlo", ".anl.so", ".anl.so"};
        for (size_t i = 0; i < 5u; ++i) {
          if (native_join_candidate(tried, sizeof tried, lc, mids[i], stem,
                                   exts[i]) &&
              native_regular_readable(tried)) {
            if (strlen(tried) >= cap) {
              snprintf(err, errcap, "library path is too long");
              return false;
            }
            snprintf(out, cap, "%s", tried);
            return true;
          }
        }
      }
      if (colon == NULL) break;
      p = colon + 1;
    }
  }
  size_t pos = 0;
  native_err_append(err, errcap, &pos, "expected ");
  native_err_append(err, errcap, &pos, dir);
  native_err_append(err, errcap, &pos, stem);
  native_err_append(err, errcap, &pos, ".anlo, ");
  native_err_append(err, errcap, &pos, dir);
  native_err_append(err, errcap, &pos, "lib");
  native_err_append(err, errcap, &pos, stem);
  native_err_append(err, errcap, &pos, ".anla or ");
  native_err_append(err, errcap, &pos, dir);
  native_err_append(err, errcap, &pos, "lib");
  native_err_append(err, errcap, &pos, stem);
  native_err_append(err, errcap, &pos, ".anl.so (or ANLANG_LIB_PATH)");
  return false;
}

static bool native_hex_equal_ci(const char *a, const char *b) {
  if (a == NULL || b == NULL) return false;
  for (size_t i = 0; i < 64u; ++i) {
    char ca = a[i], cb = b[i];
    if (ca == '\0' || cb == '\0') return false;
    if (ca >= 'A' && ca <= 'F') ca = (char)(ca - 'A' + 'a');
    if (cb >= 'A' && cb <= 'F') cb = (char)(cb - 'A' + 'a');
    if (ca != cb) return false;
  }
  return true;
}

static void native_path_dir_of(const char *path, char *out, size_t cap) {
  if (cap == 0u) return;
  const char *slash = strrchr(path, '/');
  if (slash == NULL) {
    out[0] = '\0';
    return;
  }
  size_t n = (size_t)(slash - path) + 1u;
  if (n >= cap) n = cap - 1u;
  memcpy(out, path, n);
  out[n] = '\0';
}

static bool native_dep_stack_has(const native_dep_stack *stack,
                                 const char *module_id) {
  if (stack == NULL || module_id == NULL) return false;
  for (size_t i = 0; i < stack->count; ++i) {
    if (strcmp(stack->ids[i], module_id) == 0) return true;
  }
  return false;
}

static bool native_dep_stack_push(native_dep_stack *stack,
                                  const char *module_id) {
  if (stack == NULL || module_id == NULL) return false;
  if (stack->count >= 65u) return false;
  stack->ids[stack->count++] = module_id;
  return true;
}

static void native_dep_stack_pop(native_dep_stack *stack) {
  if (stack != NULL && stack->count > 0u) stack->count -= 1u;
}

/* Return 1 on match, 0 when the binary is a different module, -1 on hash
   mismatch for the requested module, -2 when the file is unreadable or
   malformed/incompatible. */
static int native_probe_dep_binary(const char *path, const char *module_id,
                                   const char *contract, const char *codegen,
                                   const char *display_module,
                                   char *err, size_t errcap) {
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_dual_meta meta;
  char nerr[512];
  nerr[0] = '\0';
  anl_status st = anl_dual_read_object_meta(&arena, path, &meta, nerr,
                                            sizeof nerr);
  int result = 0;
  if (st != ANL_OK) {
    snprintf(err, errcap,
             "native dependency %.60s binary %.140s check failed: %.140s",
             display_module, path,
             nerr[0] != '\0' ? nerr : anl_status_name(st));
    result = -2;
    goto done;
  }
  if (meta.module_id == NULL || strcmp(meta.module_id, module_id) != 0) {
    result = 0;
    goto done;
  }
  st = anl_dual_meta_compatible(&meta, nerr, sizeof nerr);
  if (st != ANL_OK) {
    snprintf(err, errcap,
             "native dependency %.60s ABI mismatch in %.140s: %.140s",
             display_module, path, nerr);
    result = -2;
    goto done;
  }
  if (!native_hex_equal_ci(meta.contract_hash, contract)) {
    snprintf(err, errcap,
             "native dependency %.60s mismatch: contract hash mismatch in "
             "%.140s (expected %.64s, object %.64s)", display_module, path,
             contract,
             meta.contract_hash != NULL ? meta.contract_hash : "<missing>");
    result = -1;
    goto done;
  }
  if (!native_hex_equal_ci(meta.codegen_hash, codegen)) {
    snprintf(err, errcap,
             "native dependency %.60s mismatch: codegen hash mismatch in "
             "%.140s (expected %.64s, object %.64s)", display_module, path,
             codegen,
             meta.codegen_hash != NULL ? meta.codegen_hash : "<missing>");
    result = -1;
    goto done;
  }
  result = 1;
done:
  anl_arena_destroy(&arena);
  return result;
}

#ifndef _WIN32
static int native_dir_candidates_cmp(const void *a, const void *b) {
  const char *const *x = (const char *const *)a;
  const char *const *y = (const char *const *)b;
  return strcmp(*x, *y);
}
#endif

static int native_scan_one_dir_for_dep(const char *dir, const char *stem,
                                       const char *module_id,
                                       const char *contract,
                                       const char *codegen, char *out,
                                       size_t cap, char *err, size_t errcap) {
  static const char *const mids[5] = {"", "lib", "lib", "lib", ""};
  static const char *const exts[5] = {".anlo", ".anla", ".anlo", ".anl.so",
                                      ".anl.so"};
  char cand[2048];
  int mismatch_err = 0;
  for (size_t i = 0; i < 5u; ++i) {
    if (!native_join_candidate(cand, sizeof cand, dir, mids[i], stem,
                               exts[i])) {
      continue;
    }
    if (!native_regular_readable(cand)) continue;
    char perr[512];
    perr[0] = '\0';
    int pr = native_probe_dep_binary(cand, module_id, contract, codegen,
                                     module_id, perr, sizeof perr);
    if (pr == 1) {
      if (strlen(cand) >= cap) {
        snprintf(err, errcap, "native dependency %s path is too long",
                 module_id);
        return -1;
      }
      snprintf(out, cap, "%s", cand);
      return 1;
    }
    if (pr < 0) {
      snprintf(err, errcap, "%s", perr);
      mismatch_err = 1;
      return -1;
    }
  }
#ifndef _WIN32
  DIR *d = opendir(dir[0] != '\0' ? dir : ".");
  if (d != NULL) {
    char **names = NULL;
    size_t n = 0, capn = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
      const char *nm = de->d_name;
      if (strcmp(nm, ".") == 0 || strcmp(nm, "..") == 0) continue;
      bool is_bin = path_has_suffix(nm, ".anlo") ||
                    path_has_suffix(nm, ".anla") ||
                    path_has_suffix(nm, ".anl.so");
      if (!is_bin) continue;
      if (n == capn) {
        size_t ncap = capn == 0u ? 16u : capn * 2u;
        char **grown = (char **)realloc(names, ncap * sizeof *grown);
        if (grown == NULL) break;
        names = grown;
        capn = ncap;
      }
      size_t nl = strlen(nm);
      names[n] = (char *)malloc(nl + 1u);
      if (names[n] == NULL) break;
      memcpy(names[n], nm, nl + 1u);
      n += 1u;
    }
    closedir(d);
    if (n > 1u) qsort(names, n, sizeof *names, native_dir_candidates_cmp);
    for (size_t i = 0; i < n; ++i) {
      char path[2048];
      if (native_join_candidate(path, sizeof path, dir, "", names[i], "")) {
        char perr[512];
        perr[0] = '\0';
        int pr = native_probe_dep_binary(path, module_id, contract, codegen,
                                         module_id, perr, sizeof perr);
        if (pr == 1) {
          if (strlen(path) >= cap) {
            snprintf(err, errcap, "native dependency %s path is too long",
                     module_id);
            for (size_t k = 0; k < n; ++k) free(names[k]);
            free(names);
            return -1;
          }
          snprintf(out, cap, "%s", path);
          for (size_t k = 0; k < n; ++k) free(names[k]);
          free(names);
          return 1;
        }
        if (pr == -1 && !mismatch_err) {
          snprintf(err, errcap, "%s", perr);
          mismatch_err = 1;
        }
      }
      free(names[i]);
    }
    free(names);
  }
#endif
  if (mismatch_err) return -1;
  return 0;
}

static bool native_locate_dep_binary(const char *start_dir,
                                     const char *module_id,
                                     const char *contract,
                                     const char *codegen, char *out,
                                     size_t cap, char *err, size_t errcap) {
  if (module_id == NULL || contract == NULL || codegen == NULL) {
    snprintf(err, errcap, "invalid native dependency metadata");
    return false;
  }
  const char *dot = strrchr(module_id, '.');
  const char *stem = dot != NULL ? dot + 1 : module_id;
  if (stem[0] == '\0') stem = module_id;
  int saw_mismatch = 0;
  if (start_dir != NULL) {
    char dir[1024];
    size_t dl = strlen(start_dir);
    if (dl >= sizeof dir) dl = sizeof dir - 1u;
    memcpy(dir, start_dir, dl);
    dir[dl] = '\0';
    if (dl > 0u && dir[dl - 1u] != '/') {
      if (dl + 1u < sizeof dir) {
        dir[dl] = '/';
        dir[dl + 1u] = '\0';
      }
    }
    int r = native_scan_one_dir_for_dep(dir, stem, module_id, contract,
                                        codegen, out, cap, err, errcap);
    if (r == 1) return true;
    if (r < 0) {
      return false;
    }
  }
  const char *lib_path = getenv("ANLANG_LIB_PATH");
  if (lib_path != NULL && lib_path[0] != '\0') {
    const char *p = lib_path;
    while (*p != '\0') {
      const char *colon = strchr(p, ':');
      size_t seg_len = colon != NULL ? (size_t)(colon - p) : strlen(p);
      if (seg_len > 0u && seg_len + 1u < 1000u) {
        char lc[1024];
        memcpy(lc, p, seg_len);
        lc[seg_len] = '/';
        lc[seg_len + 1u] = '\0';
        int r = native_scan_one_dir_for_dep(lc, stem, module_id, contract,
                                            codegen, out, cap, err, errcap);
        if (r == 1) return true;
        if (r < 0) return false;
      }
      if (colon == NULL) break;
      p = colon + 1;
    }
  }
  (void)saw_mismatch;
  snprintf(err, errcap,
           "native dependency %.80s not found (contract %.64s; expected "
           "%.60s.anlo, lib%.60s.anla or lib%.60s.anl.so)", module_id,
           contract, stem, stem, stem);
  return false;
}

static bool native_validate_transitive_deps(const anl_dual_meta *meta,
                                            const char *base_dir,
                                            native_dep_stack *stack,
                                            const char *root_module_id,
                                            anl_arena *arena, int depth,
                                            char *err, size_t errcap) {
  if (depth > 32) {
    snprintf(err, errcap, "native dependency nesting is too deep");
    return false;
  }
  for (size_t i = 0; i < meta->dep_count; ++i) {
    const anl_dual_dep *dep = &meta->deps[i];
    if ((root_module_id != NULL &&
         strcmp(root_module_id, dep->module_id) == 0) ||
        native_dep_stack_has(stack, dep->module_id)) {
      snprintf(err, errcap,
               "cyclic native module dependency on %.140s", dep->module_id);
      return false;
    }
    char bin_path[2048];
    char lerr[512];
    lerr[0] = '\0';
    if (!native_locate_dep_binary(base_dir, dep->module_id, dep->contract_hash,
                                  dep->codegen_hash, bin_path,
                                  sizeof bin_path, lerr, sizeof lerr)) {
      snprintf(err, errcap, "%s", lerr);
      return false;
    }
    anl_dual_meta dmeta;
    char merr[512];
    merr[0] = '\0';
    anl_status st = anl_dual_read_object_meta(arena, bin_path, &dmeta, merr,
                                               sizeof merr);
    if (st != ANL_OK) {
      snprintf(err, errcap,
             "native dependency %.60s binary %.140s check failed: %.140s",
             dep->module_id, bin_path, merr);
      return false;
    }
    st = anl_dual_meta_compatible(&dmeta, merr, sizeof merr);
    if (st != ANL_OK) {
      snprintf(err, errcap,
               "native dependency %.60s ABI mismatch in %.140s: %.140s",
               dep->module_id, bin_path, merr);
      return false;
    }
    if (dmeta.module_id == NULL ||
        strcmp(dmeta.module_id, dep->module_id) != 0 ||
        !native_hex_equal_ci(dmeta.contract_hash, dep->contract_hash) ||
        !native_hex_equal_ci(dmeta.codegen_hash, dep->codegen_hash)) {
      snprintf(err, errcap,
               "native dependency %.60s mismatch in %.140s: metadata does "
               "not match declared contract/codegen", dep->module_id,
               bin_path);
      return false;
    }
    if (!native_dep_stack_push(stack, dep->module_id)) {
      snprintf(err, errcap, "native dependency nesting is too deep");
      return false;
    }
    char subdir[1024];
    native_path_dir_of(bin_path, subdir, sizeof subdir);
    bool ok = native_validate_transitive_deps(&dmeta, subdir, stack,
                                              root_module_id, arena,
                                              depth + 1, err, errcap);
    native_dep_stack_pop(stack);
    if (!ok) return false;
  }
  return true;
}

static bool native_scan_import_anh(anl_arena *arena, const char *import_path,
                                   const char *resolved,
                                   native_source_info *info,
                                   native_dep_stack *stack,
                                   const char *root_module_id, char *err,
                                   size_t errcap) {
  (void)import_path;
  anl_buf raw;
  anl_buf_init(&raw);
  if (read_file(resolved, &raw) != ANL_OK) {
    anl_buf_free(&raw);
    snprintf(err, errcap, "cannot read native interface %.140s", resolved);
    return false;
  }
  char *text = (char *)anl_arena_alloc(arena, raw.len + 1u, 1);
  if (text == NULL) {
    anl_buf_free(&raw);
    snprintf(err, errcap, "out of memory");
    return false;
  }
  if (raw.len > 0u) memcpy(text, raw.data, raw.len);
  text[raw.len] = '\0';
  size_t text_len = raw.len;
  anl_buf_free(&raw);
  anl_dual_interface iface;
  char nerr[512];
  nerr[0] = '\0';
  anl_status st = anl_dual_interface_parse(arena, text, text_len, &iface,
                                           nerr, sizeof nerr);
  if (st != ANL_OK) {
    snprintf(err, errcap, "invalid native interface %.140s: %.140s",
             resolved, nerr);
    return false;
  }
  st = anl_dual_meta_compatible(&iface.meta, nerr, sizeof nerr);
  if (st != ANL_OK) {
    snprintf(err, errcap, "native interface ABI mismatch %.140s: %.140s",
             resolved, nerr);
    return false;
  }
  if (iface.meta.export_count == 0u) {
    return true;
  }
  if (root_module_id != NULL &&
      strcmp(root_module_id, iface.module_id) == 0) {
    snprintf(err, errcap, "cyclic native module dependency on %.140s",
             iface.module_id);
    return false;
  }
  if (native_dep_stack_has(stack, iface.module_id)) {
    snprintf(err, errcap, "cyclic native module dependency on %s",
             iface.module_id);
    return false;
  }
  char bin_path[2048];
  if (!native_lib_find_binary(resolved, bin_path, sizeof bin_path, nerr,
                              sizeof nerr)) {
    snprintf(err, errcap, "native library not found for %.140s: %.140s",
             resolved, nerr);
    return false;
  }
  anl_dual_meta binmeta;
  nerr[0] = '\0';
  st = anl_dual_read_object_meta(arena, bin_path, &binmeta, nerr,
                                 sizeof nerr);
  if (st != ANL_OK) {
    snprintf(err, errcap, "native library check failed for %.140s: %.140s",
             bin_path, nerr);
    return false;
  }
  st = anl_dual_meta_compatible(&binmeta, nerr, sizeof nerr);
  if (st != ANL_OK) {
    snprintf(err, errcap, "native library ABI mismatch for %.140s: %.140s",
             bin_path, nerr);
    return false;
  }
  st = anl_dual_meta_match(&iface.meta, &binmeta, nerr, sizeof nerr);
  if (st != ANL_OK) {
    snprintf(err, errcap, "native library mismatch for %.140s: %.140s",
             bin_path, nerr);
    return false;
  }
  if (!native_dep_stack_push(stack, iface.module_id)) {
    snprintf(err, errcap, "native dependency nesting is too deep");
    return false;
  }
  char base_dir[1024];
  native_path_dir_of(bin_path, base_dir, sizeof base_dir);
  bool ok = native_validate_transitive_deps(&binmeta, base_dir, stack,
                                            root_module_id, arena, 0, err,
                                            errcap);
  native_dep_stack_pop(stack);
  if (!ok) return false;
  for (size_t i = 0; i < info->dep_count; ++i) {
    native_dep_info *e = &info->deps[i];
    if (strcmp(e->module_id, iface.module_id) == 0) {
      if (strcmp(e->contract_hash, iface.meta.contract_hash) == 0 &&
          strcmp(e->codegen_hash, iface.meta.codegen_hash) == 0) {
        return true;
      }
      snprintf(err, errcap,
               "conflicting native dependency versions for %.140s",
               iface.module_id);
      return false;
    }
  }
  if (info->dep_count >= 64u) {
    snprintf(err, errcap, "too many native module dependencies");
    return false;
  }
  native_dep_info *slot = &info->deps[info->dep_count];
  memset(slot, 0, sizeof *slot);
  slot->module_id = anl_arena_strndup(arena, iface.module_id,
                                      strlen(iface.module_id));
  slot->contract_hash = anl_arena_strndup(arena, iface.meta.contract_hash,
                                          strlen(iface.meta.contract_hash));
  slot->codegen_hash = anl_arena_strndup(arena, iface.meta.codegen_hash,
                                         strlen(iface.meta.codegen_hash));
  slot->bin_path = anl_arena_strndup(arena, bin_path, strlen(bin_path));
  char *abi = anl_dual_abi_symbol(arena, &binmeta);
  slot->abi_symbol = abi != NULL ? anl_arena_strndup(arena, abi, strlen(abi))
                                 : NULL;
  slot->dynamic = path_has_suffix(bin_path, ".anl.so");
  if (slot->module_id == NULL || slot->contract_hash == NULL ||
      slot->codegen_hash == NULL || slot->bin_path == NULL ||
      slot->abi_symbol == NULL) {
    snprintf(err, errcap, "out of memory");
    return false;
  }
  info->dep_count += 1u;
  return true;
}

static int collect_native_dep_list(anl_arena *arena,
                                   const anl_dual_meta *meta,
                                   const char *base_dir,
                                   native_dep_stack *stack,
                                   build_native_lib_list *libs);

static int collect_native_imports_rec(const char *path, int depth,
                                      anl_arena *arena,
                                      build_path_list *visited,
                                      build_native_lib_list *libs) {
  if (depth >= 32) return 0;
  anl_buf raw;
  anl_buf_init(&raw);
  if (read_file(path, &raw) != ANL_OK) {
    anl_buf_free(&raw);
    return 0;
  }
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_sexpr *root = NULL;
  const char *text = raw.data != NULL ? (const char *)raw.data : "";
  anl_status st = anl_sexpr_parse_comments(arena, text, raw.len, &root, &diags);
  int rc = 0;
  if (st != ANL_OK || root == NULL || root->kind != ANL_SEXPR_LIST) {
    goto done;
  }
  for (size_t i = 2; i < root->as.list.len && rc == 0; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (!build_sexpr_form(item, "import") || item->as.list.len < 2 ||
        item->as.list.len > 3)
      continue;
    const anl_sexpr *str = item->as.list.items[1];
    if (str == NULL || str->kind != ANL_SEXPR_STRING) continue;
    size_t line = 1, col = 1;
    diag_line_col(text, raw.len, str->span.start, &line, &col);
    char *resolved = NULL;
    anl_status rst = anl_resolve_import_at(
        arena, &g_cli_import_context, path, str->as.string.data,
        str->as.string.len, line, col, &resolved, &diags);
    if (rst != ANL_OK || resolved == NULL) continue;
    char *canon = realpath(resolved, NULL);
    if (canon == NULL) continue;
    if (build_path_list_has(visited, canon)) {
      free(canon);
      continue;
    }
    if (!build_path_list_push(visited, canon)) {
      free(canon);
      rc = 1;
      break;
    }
    if (path_has_suffix(canon, ".anl")) {
      rc = collect_native_imports_rec(canon, depth + 1, arena, visited, libs);
      free(canon);
      continue;
    }
    if (!path_has_suffix(canon, ".anh")) {
      free(canon);
      continue;
    }
    anl_buf anh_raw;
    anl_buf_init(&anh_raw);
    if (read_file(canon, &anh_raw) != ANL_OK) {
      fprintf(stderr, "native interface check failed: %s: cannot read\n",
              canon);
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    anl_sexpr *legacy_root = NULL;
    if (anl_sexpr_parse_comments(
            arena,
            anh_raw.data != NULL ? (const char *)anh_raw.data : "",
            anh_raw.len, &legacy_root, NULL) == ANL_OK &&
        legacy_root != NULL && legacy_root->kind == ANL_SEXPR_LIST &&
        legacy_root->as.list.len >= 3u &&
        build_sexpr_form(legacy_root, "anh") &&
        legacy_root->as.list.items[1]->kind == ANL_SEXPR_ATOM &&
        legacy_root->as.list.items[1]->as.atom.len == 1u &&
        legacy_root->as.list.items[1]->as.atom.data[0] == '1') {
      bool has_abi = false;
      for (size_t k = 3u; k < legacy_root->as.list.len; ++k) {
        if (build_sexpr_form(legacy_root->as.list.items[k], "abi")) {
          has_abi = true;
          break;
        }
      }
      if (!has_abi) {
        /* Legacy canonical .anh: interface-only, no native binary. */
        anl_buf_free(&anh_raw);
        free(canon);
        continue;
      }
    }
    anl_dual_interface iface;
    char nerr[512];
    nerr[0] = '\0';
    st = anl_dual_interface_parse(
        arena, anh_raw.data != NULL ? (const char *)anh_raw.data : "",
        anh_raw.len, &iface, nerr, sizeof nerr);
    if (st != ANL_OK) {
      fprintf(stderr, "native interface check failed: %s: %s\n", canon, nerr);
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    st = anl_dual_meta_compatible(&iface.meta, nerr, sizeof nerr);
    if (st != ANL_OK) {
      fprintf(stderr, "native interface ABI mismatch: %s: %s\n", canon, nerr);
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    if (iface.meta.export_count == 0u) {
      /* Interface-only module (types/consts, no callable exports): there is
         no native symbol to link, so no binary is required. */
      anl_buf_free(&anh_raw);
      free(canon);
      continue;
    }
    char anh_sha[65];
    native_sha256_bytes(anh_raw.data, anh_raw.len, anh_sha);
    char bin_path[2048];
    if (!native_lib_find_binary(canon, bin_path, sizeof bin_path, nerr,
                                sizeof nerr)) {
      fprintf(stderr, "native library not found for %s: %s\n", canon, nerr);
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    anl_dual_meta binmeta;
    st = anl_dual_read_object_meta(arena, bin_path, &binmeta, nerr,
                                   sizeof nerr);
    if (st != ANL_OK) {
      fprintf(stderr, "native library check failed: %s: %s\n", bin_path, nerr);
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    st = anl_dual_meta_compatible(&binmeta, nerr, sizeof nerr);
    if (st != ANL_OK) {
      fprintf(stderr, "native library ABI mismatch: %s: %s\n", bin_path, nerr);
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    st = anl_dual_meta_match(&iface.meta, &binmeta, nerr, sizeof nerr);
    if (st != ANL_OK) {
      fprintf(stderr, "native library mismatch: %s: %s\n", bin_path, nerr);
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    anl_buf bin_raw;
    anl_buf_init(&bin_raw);
    char bin_sha[65];
    if (read_file(bin_path, &bin_raw) != ANL_OK) {
      fprintf(stderr, "native library check failed: %s: cannot read\n",
              bin_path);
      anl_buf_free(&bin_raw);
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    native_sha256_bytes(bin_raw.data, bin_raw.len, bin_sha);
    anl_buf_free(&bin_raw);
    char *abi_symbol = anl_dual_abi_symbol(arena, &iface.meta);
    if (abi_symbol == NULL) {
      fprintf(stderr, "anlangc: invalid native interface metadata\n");
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    bool is_dynamic = path_has_suffix(bin_path, ".anl.so");
    bool already = false;
    for (size_t li = 0; li < libs->len; ++li) {
      if (libs->items[li].module_id != NULL &&
          strcmp(libs->items[li].module_id, iface.meta.module_id) == 0) {
        if (strcmp(libs->items[li].abi_symbol, abi_symbol) != 0) {
          fprintf(stderr,
                  "native library mismatch: conflicting libraries for module "
                  "%s\n", iface.meta.module_id);
          anl_buf_free(&anh_raw);
          free(canon);
          rc = 1;
          goto done;
        }
        already = true;
        break;
      }
    }
    if (!already &&
        !build_native_lib_list_push(libs, canon, bin_path,
                                    iface.meta.module_id, abi_symbol,
                                    is_dynamic, anh_sha, bin_sha)) {
      fprintf(stderr, "anlangc: out of memory\n");
      anl_buf_free(&anh_raw);
      free(canon);
      rc = 1;
      break;
    }
    if (iface.meta.dep_count > 0u) {
      native_dep_stack dstack;
      memset(&dstack, 0, sizeof dstack);
      if (!native_dep_stack_push(&dstack, iface.meta.module_id)) {
        rc = 1;
        anl_buf_free(&anh_raw);
        free(canon);
        break;
      }
      char dep_base[1024];
      native_path_dir_of(bin_path, dep_base, sizeof dep_base);
      if (collect_native_dep_list(arena, &iface.meta, dep_base, &dstack,
                                  libs) != 0) {
        rc = 1;
        anl_buf_free(&anh_raw);
        free(canon);
        break;
      }
    }
    anl_buf_free(&anh_raw);
    free(canon);
  }
done:
  anl_diag_list_free(&diags);
  anl_buf_free(&raw);
  return rc;
}

static int collect_native_dep_list(anl_arena *arena,
                                   const anl_dual_meta *meta,
                                   const char *base_dir,
                                   native_dep_stack *stack,
                                   build_native_lib_list *libs) {
  for (size_t i = 0; i < meta->dep_count; ++i) {
    const anl_dual_dep *dep = &meta->deps[i];
    if (native_dep_stack_has(stack, dep->module_id)) {
      fprintf(stderr, "native dependency cycle: %s\n", dep->module_id);
      return 1;
    }
    char bin_path[2048];
    char lerr[512];
    lerr[0] = '\0';
    if (!native_locate_dep_binary(base_dir, dep->module_id, dep->contract_hash,
                                  dep->codegen_hash, bin_path,
                                  sizeof bin_path, lerr, sizeof lerr)) {
      fprintf(stderr, "native dependency check failed: %s\n", lerr);
      return 1;
    }
    anl_dual_meta dmeta;
    char merr[512];
    merr[0] = '\0';
    anl_status st = anl_dual_read_object_meta(arena, bin_path, &dmeta, merr,
                                               sizeof merr);
    if (st != ANL_OK) {
      fprintf(stderr, "native dependency check failed: %s: %s\n", bin_path,
              merr);
      return 1;
    }
    st = anl_dual_meta_compatible(&dmeta, merr, sizeof merr);
    if (st != ANL_OK) {
      fprintf(stderr, "native dependency ABI mismatch: %s: %s\n", bin_path,
              merr);
      return 1;
    }
    if (dmeta.module_id == NULL ||
        strcmp(dmeta.module_id, dep->module_id) != 0 ||
        !native_hex_equal_ci(dmeta.contract_hash, dep->contract_hash) ||
        !native_hex_equal_ci(dmeta.codegen_hash, dep->codegen_hash)) {
      fprintf(stderr, "native dependency mismatch: %s\n", bin_path);
      return 1;
    }
    bool already = false;
    for (size_t li = 0; li < libs->len; ++li) {
      if (libs->items[li].module_id != NULL &&
          strcmp(libs->items[li].module_id, dep->module_id) == 0) {
        already = true;
        break;
      }
    }
    if (already) continue;
    char *abi_symbol = anl_dual_abi_symbol(arena, &dmeta);
    if (abi_symbol == NULL) {
      fprintf(stderr, "anlangc: invalid native dependency metadata\n");
      return 1;
    }
    char canon_key[512];
    int kn = snprintf(canon_key, sizeof canon_key, "native-dep:%s",
                      dep->module_id);
    if (kn <= 0 || (size_t)kn >= sizeof canon_key) {
      fprintf(stderr, "anlangc: native dependency module id is too long\n");
      return 1;
    }
    char dep_key[512];
    snprintf(dep_key, sizeof dep_key, "%s:%s:%s", dep->module_id,
             dep->contract_hash, dep->codegen_hash);
    char dep_sha[65];
    native_sha256_bytes((const unsigned char *)dep_key, strlen(dep_key),
                        dep_sha);
    anl_buf bin_raw;
    anl_buf_init(&bin_raw);
    if (read_file(bin_path, &bin_raw) != ANL_OK) {
      anl_buf_free(&bin_raw);
      fprintf(stderr, "native dependency check failed: cannot read %s\n",
              bin_path);
      return 1;
    }
    char bin_sha[65];
    native_sha256_bytes(bin_raw.data, bin_raw.len, bin_sha);
    anl_buf_free(&bin_raw);
    bool is_dynamic = path_has_suffix(bin_path, ".anl.so");
    if (!build_native_lib_list_push(libs, canon_key, bin_path,
                                    dmeta.module_id, abi_symbol, is_dynamic,
                                    dep_sha, bin_sha)) {
      fprintf(stderr, "anlangc: out of memory\n");
      return 1;
    }
    if (!native_dep_stack_push(stack, dep->module_id)) {
      fprintf(stderr, "native dependency nesting is too deep\n");
      return 1;
    }
    char subdir[1024];
    native_path_dir_of(bin_path, subdir, sizeof subdir);
    int rc = collect_native_dep_list(arena, &dmeta, subdir, stack, libs);
    native_dep_stack_pop(stack);
    if (rc != 0) return rc;
  }
  return 0;
}

static int build_native_lib_cmp(const void *a, const void *b) {
  const build_native_lib *x = (const build_native_lib *)a;
  const build_native_lib *y = (const build_native_lib *)b;
  return strcmp(x->anh_path, y->anh_path);
}

static int build_collect_native_libs(const char *input,
                                     build_native_lib_list *out) {
  if (out == NULL) return 0;
  memset(out, 0, sizeof *out);
  if (!path_has_suffix(input, ".anl")) return 0;
  anl_arena arena;
  anl_arena_init(&arena, 0);
  build_path_list visited = {0};
  char *root_canon = realpath(input, NULL);
  const char *root_path = root_canon != NULL ? root_canon : input;
  int rc = 0;
  if (!build_path_list_push(&visited, root_path)) {
    rc = 1;
  } else {
    rc = collect_native_imports_rec(root_path, 0, &arena, &visited, out);
  }
  build_path_list_free(&visited);
  free(root_canon);
  anl_arena_destroy(&arena);
  if (rc != 0) {
    build_native_lib_list_free(out);
    return rc;
  }
  if (out->len > 1u) {
    qsort(out->items, out->len, sizeof *out->items, build_native_lib_cmp);
  }
  return 0;
}

static bool json_buf_append(anl_buf *out, const char *text, size_t len) {
  return anl_buf_append(out, text, len);
}

static bool json_buf_append_cstr(anl_buf *out, const char *text) {
  return anl_buf_append(out, text, strlen(text));
}

static bool json_buf_append_string(anl_buf *out, const char *text,
                                   size_t len) {
  if (!anl_buf_append_byte(out, (unsigned char)'"')) {
    return false;
  }
  for (size_t i = 0; i < len; ++i) {
    unsigned char c = (unsigned char)text[i];
    char esc[8];
    const char *piece = NULL;
    size_t piece_len = 0;
    switch (c) {
      case '"': piece = "\\\""; piece_len = 2u; break;
      case '\\': piece = "\\\\"; piece_len = 2u; break;
      case '\b': piece = "\\b"; piece_len = 2u; break;
      case '\f': piece = "\\f"; piece_len = 2u; break;
      case '\n': piece = "\\n"; piece_len = 2u; break;
      case '\r': piece = "\\r"; piece_len = 2u; break;
      case '\t': piece = "\\t"; piece_len = 2u; break;
      default:
        if (c < 0x20u) {
          snprintf(esc, sizeof esc, "\\u%04x", (unsigned)c);
          piece = esc;
          piece_len = 6u;
        }
        break;
    }
    bool ok;
    if (piece != NULL) {
      ok = json_buf_append(out, piece, piece_len);
    } else {
      ok = anl_buf_append_byte(out, c);
    }
    if (!ok) {
      return false;
    }
  }
  return anl_buf_append_byte(out, (unsigned char)'"');
}

static int manifest_file(const char *path) {
  anl_buf raw;
  anl_buf_init(&raw);
  anl_status status = read_file(path, &raw);
  if (status != ANL_OK) {
    fprintf(stderr, "anlangc: cannot read '%s': %s\n", path,
            anl_status_name(status));
    anl_buf_free(&raw);
    return 1;
  }
  if (ensure_resolution_map() != 0) {
    anl_buf_free(&raw);
    return 1;
  }
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_buf expanded;
  anl_buf_init(&expanded);
  const char *text = raw.data != NULL ? (const char *)raw.data : "";
  g_diag_file = path;
  status = anl_anl_expand_file_ctx(&arena, &g_cli_import_context, path,
                                   &expanded, &diags);
  int rc = 0;
  if (status != ANL_OK) {
    report_diags(stderr, text, raw.len, &diags, "manifest failed", status);
    rc = 1;
  } else {
    anl_buf out;
    anl_buf_init(&out);
    const anl_manifest *m = g_cli_import_context.manifest;
    bool ok = json_buf_append_cstr(&out, "{\"manifest\":");
    if (ok) {
      if (m != NULL && m->manifest_path != NULL) {
        ok = json_buf_append_string(&out, m->manifest_path,
                                    strlen(m->manifest_path));
      } else {
        ok = json_buf_append_cstr(&out, "null");
      }
    }
    if (ok) ok = json_buf_append_cstr(&out, ",\"root\":");
    if (ok) {
      if (m != NULL && m->root_dir != NULL) {
        ok = json_buf_append_string(&out, m->root_dir, strlen(m->root_dir));
      } else {
        ok = json_buf_append_cstr(&out, "null");
      }
    }
    if (ok) ok = json_buf_append_cstr(&out, ",\"package\":");
    if (ok) {
      if (m != NULL && m->name != NULL) {
        ok = json_buf_append_string(&out, m->name, strlen(m->name));
      } else {
        ok = json_buf_append_cstr(&out, "null");
      }
    }
    if (ok) ok = json_buf_append_cstr(&out, ",\"version\":");
    if (ok) {
      if (m != NULL && m->version != NULL) {
        ok = json_buf_append_string(&out, m->version, strlen(m->version));
      } else {
        ok = json_buf_append_cstr(&out, "null");
      }
    }
    if (ok) ok = json_buf_append_cstr(&out, ",\"includes\":[");
    if (ok && m != NULL) {
      for (size_t i = 0; i < m->include_count && ok; ++i) {
        if (i > 0u) ok = anl_buf_append_byte(&out, (unsigned char)',');
        if (ok) {
          ok = json_buf_append_string(&out, m->includes[i],
                                      strlen(m->includes[i]));
        }
      }
    }
    if (ok) ok = json_buf_append_cstr(&out, "],\"dependencies\":[");
    if (ok && m != NULL) {
      for (size_t i = 0; i < m->dep_count && ok; ++i) {
        if (i > 0u) ok = anl_buf_append_byte(&out, (unsigned char)',');
        if (ok) ok = json_buf_append_cstr(&out, "{\"name\":");
        if (ok) {
          ok = json_buf_append_string(&out, m->deps[i].name,
                                      strlen(m->deps[i].name));
        }
        if (ok) ok = json_buf_append_cstr(&out, ",\"path\":");
        if (ok) {
          ok = json_buf_append_string(&out, m->deps[i].canonical_dir,
                                      strlen(m->deps[i].canonical_dir));
        }
        if (ok) ok = anl_buf_append_byte(&out, (unsigned char)'}');
      }
    }
    if (ok) ok = json_buf_append_cstr(&out, "],\"imports\":[");
    const struct anl_resolution_map *map = g_cli_import_context.resolutions;
    if (ok) {
      size_t count = anl_resolution_map_count(map);
      bool first = true;
      for (size_t i = 0; i < count && ok; ++i) {
        const anl_resolved_import *e = anl_resolution_map_at(map, i);
        if (e == NULL || e->status != ANL_OK || e->resolved_path == NULL ||
            e->from_path == NULL) {
          continue;
        }
        if (!first) ok = anl_buf_append_byte(&out, (unsigned char)',');
        if (!ok) break;
        first = false;
        ok = json_buf_append_cstr(&out, "{\"from\":");
        if (ok) {
          ok = json_buf_append_string(&out, e->from_path,
                                      strlen(e->from_path));
        }
        if (ok) ok = json_buf_append_cstr(&out, ",\"spec\":");
        if (ok) {
          ok = json_buf_append_string(&out,
                                      e->spec != NULL ? e->spec : "",
                                      e->spec != NULL ? e->spec_len : 0u);
        }
        if (ok) ok = json_buf_append_cstr(&out, ",\"resolved\":");
        if (ok) {
          ok = json_buf_append_string(&out, e->resolved_path,
                                      strlen(e->resolved_path));
        }
        if (ok) ok = anl_buf_append_byte(&out, (unsigned char)'}');
      }
    }
    if (ok) ok = json_buf_append_cstr(&out, "]}\n");
    if (!ok) {
      fprintf(stderr, "anlangc: out of memory\n");
      rc = 1;
    } else {
      fwrite(out.data, 1, out.len, stdout);
    }
    anl_buf_free(&out);
  }
  anl_buf_free(&expanded);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  anl_buf_free(&raw);
  return rc;
}

static int deps_file(const char *path) {
  anl_buf raw; anl_buf_init(&raw);
  anl_status status = read_file(path, &raw);
  anl_arena arena; anl_arena_init(&arena, 0);
  anl_diag_list diags; anl_diag_list_init(&diags);
  anl_sexpr *root = NULL;
  const char *text = raw.data != NULL ? (const char *)raw.data : "";
  if (status == ANL_OK)
    status = anl_sexpr_parse_comments(&arena, text, raw.len, &root, &diags);
  if (status != ANL_OK) {
    report_diags(stderr, text, raw.len, &diags, "deps failed", status);
    anl_arena_destroy(&arena); anl_buf_free(&raw); return 1;
  }
  const char *mod = "";
  size_t mod_len = 0;
  anl_buf out; anl_buf_init(&out);
  anl_buf_append(&out, "{\"module\":\"", 11);
  if (root && root->kind == ANL_SEXPR_LIST) {
    for (size_t i = 2; i < root->as.list.len; ++i) {
      anl_sexpr *it = root->as.list.items[i];
      if (it && it->kind == ANL_SEXPR_LIST && it->as.list.len == 2 &&
          it->as.list.items[0]->kind == ANL_SEXPR_ATOM &&
          it->as.list.items[0]->as.atom.len == 6 &&
          memcmp(it->as.list.items[0]->as.atom.data, "module", 6) == 0 &&
          it->as.list.items[1]->kind == ANL_SEXPR_ATOM) {
        mod = it->as.list.items[1]->as.atom.data;
        mod_len = it->as.list.items[1]->as.atom.len;
      }
    }
  }
  anl_buf_append(&out, mod, mod_len);
  anl_buf_append(&out, "\",\"imports\":[", 13);
  bool first = true;
  if (root && root->kind == ANL_SEXPR_LIST) {
    for (size_t i = 2; i < root->as.list.len; ++i) {
      anl_sexpr *it = root->as.list.items[i];
      if (!it || it->kind != ANL_SEXPR_LIST || it->as.list.len < 2) continue;
      anl_sexpr *h = it->as.list.items[0];
      if (!h || h->kind != ANL_SEXPR_ATOM || h->as.atom.len != 6 ||
          memcmp(h->as.atom.data, "import", 6) != 0) continue;
      anl_sexpr *p = it->as.list.items[1];
      if (!p || p->kind != ANL_SEXPR_STRING) continue;
      if (!first) anl_buf_append_byte(&out, ',');
      first = false;
      anl_buf_append_byte(&out, '"');
      for (size_t k = 0; k < p->as.string.len; ++k) {
        char c = p->as.string.data[k];
        if (c == '"' || c == '\\') anl_buf_append_byte(&out, '\\');
        anl_buf_append_byte(&out, (unsigned char)c);
      }
      anl_buf_append_byte(&out, '"');
    }
  }
  anl_buf_append(&out, "]}\n", 3);
  fwrite(out.data, 1, out.len, stdout);
  anl_buf_free(&out);
  anl_arena_destroy(&arena);
  anl_diag_list_free(&diags);
  anl_buf_free(&raw);
  return 0;
}

static void split_debug_path(const char *path, char *dir, size_t dir_size,
                             char *name, size_t name_size) {
  char resolved[4096];
  const char *src = path;
  if (realpath(path, resolved) != NULL) src = resolved;
  const char *slash = strrchr(src, '/');
  if (slash != NULL) {
    size_t dl = (size_t)(slash - src);
    if (dl == 0) dl = 1;
    if (dl >= dir_size) dl = dir_size - 1u;
    memcpy(dir, src, dl);
    dir[dl] = '\0';
    snprintf(name, name_size, "%s", slash + 1);
  } else {
    snprintf(dir, dir_size, ".");
    snprintf(name, name_size, "%s", src);
  }
}

static int emit_llvm_file_ex(const char *path, const char *out_path,
                             bool debug, const char *cpu,
                             const anl_llvm_native_config *native) {
  if (verify_interfaces_once(path) != 0) return 1;
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diagnostics;
  anl_diag_list_init(&diagnostics);
  anl_buf raw;
  anl_buf lowered;
  const char *text = NULL;
  const char *diag_text = NULL;
  size_t text_len = 0;
  size_t diag_len = 0;
  anl_status status = load_core_source(path, &arena, &raw, &lowered,
                                      &diagnostics, &text, &text_len,
                                      &diag_text, &diag_len);
  anl_core_module module;
  anl_checked_program *program = NULL;
  if (status == ANL_OK)
    status = anl_core_parse(&arena, text, text_len, &module, &diagnostics);
  if (status == ANL_OK)
    status = anl_core_check_program(&arena, &module, &diagnostics, &program);
  if (status == ANL_OK)
    status = anl_core_validate(program, &diagnostics);
  anl_buf ll;
  anl_buf_init(&ll);
  const anl_core_module *effective =
      program != NULL ? anl_checked_program_module(program) : NULL;
  if (effective == NULL) effective = &module;
  char dbg_dir[4096];
  char dbg_name[4096];
  anl_llvm_debug dbg;
  memset(&dbg, 0, sizeof(dbg));
  size_t dbg_inst_count = 0u;
  const anl_checked_instance *dbg_insts =
      program != NULL ? anl_checked_program_instances(program, &dbg_inst_count)
                      : NULL;
  if (status == ANL_OK && debug) {
    split_debug_path(path, dbg_dir, sizeof(dbg_dir), dbg_name, sizeof(dbg_name));
    dbg.filename = dbg_name;
    dbg.directory = dbg_dir;
    dbg.src_text = g_map_src != NULL ? g_map_src : text;
    dbg.src_len = g_map_src != NULL ? g_map_src_len : text_len;
    dbg.core_text = text;
    dbg.core_len = text_len;
    dbg.map_entries = g_map.entries;
    dbg.map_count = g_map.count;
    dbg.origins = g_exp_origins;
    dbg.origin_count = g_exp_origin_count;
    dbg.instances = dbg_insts;
    dbg.instance_count = dbg_inst_count;
    status = anl_llvm_emit_target(&arena, effective, &dbg, cpu, native,
                                  g_target, &ll, &diagnostics);
  } else if (status == ANL_OK) {
    status = anl_llvm_emit_target(&arena, effective, NULL, cpu, native,
                                  g_target, &ll, &diagnostics);
  }
  int exit_code = 0;
  if (status != ANL_OK) {
    report_diags(stderr, diag_text, diag_len, &diagnostics, "llvm failed",
                 status);
    exit_code = 1;
  } else if (out_path != NULL) {
    FILE *f = fopen(out_path, "wb");
    if (!f) { fprintf(stderr, "anlangc: cannot write '%s'\n", out_path); exit_code = 1; }
    else {
      fwrite(ll.data, 1, ll.len, f);
      fclose(f);
    }
  } else if (ll.len > 0) {
    fwrite(ll.data, 1, ll.len, stdout);
  }
  anl_buf_free(&ll);
  anl_diag_list_free(&diagnostics);
  anl_buf_free(&raw);
  anl_buf_free(&lowered);
  anl_arena_destroy(&arena);
  return exit_code;
}

static int emit_llvm_file(const char *path, const char *out_path, bool debug,
                          const char *cpu) {
  return emit_llvm_file_ex(path, out_path, debug, cpu, NULL);
}

static int lower_file(const char *path) {
  if (verify_interfaces_once(path) != 0) return 1;
  anl_buf source;
  anl_buf_init(&source);
  anl_status status = read_file(path, &source);
  if (status != ANL_OK) {
    fprintf(stderr, "anlangc: cannot read '%s': %s\n", path,
            anl_status_name(status));
    anl_buf_free(&source);
    return 1;
  }
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diagnostics;
  anl_diag_list_init(&diagnostics);
  anl_buf core;
  anl_buf_init(&core);
  const char *text = source.data != NULL ? (const char *)source.data : "";
  anl_buf expanded;
  anl_buf_init(&expanded);
  status = anl_anl_expand_file_ctx(&arena, &g_cli_import_context, path,
                                   &expanded, &diagnostics);
  if (status == ANL_OK)
    status = anl_anl_lower(&arena,
                          expanded.data != NULL ? (const char *)expanded.data : "",
                          expanded.len, &core, &diagnostics);
  anl_buf_free(&expanded);
  int exit_code = 0;
  if (status != ANL_OK) {
    report_diags(stderr, text, source.len, &diagnostics, "lower failed",
                 status);
    exit_code = 1;
  } else if (core.len > 0) {
    fwrite(core.data, 1, core.len, stdout);
  }
  anl_buf_free(&core);
  anl_diag_list_free(&diagnostics);
  anl_arena_destroy(&arena);
  anl_buf_free(&source);
  return exit_code;
}

static int run_file(const char *path, const char *entry,
                    const anl_eval_arg *args, size_t arg_count,
                    int prog_argc, const char *const *prog_argv) {
  if (verify_interfaces_once(path) != 0) return 1;
  anl_arena compile_arena;
  anl_arena_init(&compile_arena, 0);
  anl_diag_list diagnostics;
  anl_diag_list_init(&diagnostics);
  anl_buf raw;
  anl_buf lowered;
  const char *text = NULL;
  const char *diag_text = NULL;
  size_t text_len = 0;
  size_t diag_len = 0;
  anl_status status = load_core_source(path, &compile_arena, &raw, &lowered,
                                      &diagnostics, &text, &text_len,
                                      &diag_text, &diag_len);
  anl_core_module module;
  anl_checked_program *program = NULL;
  if (status == ANL_OK) {
    status = anl_core_parse(&compile_arena, text, text_len, &module,
                           &diagnostics);
  }
  if (status == ANL_OK) {
    status = anl_core_check_program(&compile_arena, &module, &diagnostics,
                                   &program);
  }
  if (status == ANL_OK) {
    status = anl_core_validate(program, &diagnostics);
  }
  bool native_imports = false;
  if (status == ANL_OK && module.imports != NULL &&
      module.imports->kind == ANL_SEXPR_LIST &&
      module.imports->as.list.len > 1u) {
    native_imports = true;
  }
  anl_arena runtime_arena;
  anl_arena_init(&runtime_arena, 0);
  anl_eval_value *value = NULL;
  if (status == ANL_OK && !native_imports) {
    anl_eval_set_command_args(prog_argc, prog_argv);
    status = anl_core_eval_args(program, entry, strlen(entry), args, arg_count,
                               &runtime_arena, &value, &diagnostics);
  }
  int exit_code = 0;
  if (native_imports) {
    fprintf(stderr, "run failed: imported native functions require the LLVM "
                    "backend (use build or native-run)\n");
    exit_code = 1;
  } else if (status != ANL_OK) {
    const char *trap = anl_eval_last_trap_message();
    if (trap != NULL) {
      fprintf(stderr, "%s\n", trap);
      exit_code = anl_eval_last_trap_exit_code();
    } else {
      report_diags(stderr, diag_text, diag_len, &diagnostics, "run failed",
                   status);
      exit_code = 1;
    }
  } else if (anl_eval_value_is_unit(value)) {
    puts("unit");
  } else {
    bool b = false;
    int64_t sv = 0;
    uint64_t u64v = 0;
    double f64v = 0.0;
    if (anl_eval_value_as_bool(value, &b)) {
      puts(b ? "true" : "false");
    } else if (anl_eval_value_as_i64(value, &sv)) {
      printf("%lld\n", (long long)sv);
    } else if (anl_eval_value_as_u64(value, &u64v)) {
      printf("%llu\n", (unsigned long long)u64v);
    } else if (anl_eval_value_as_f64(value, &f64v)) {
      printf("%g\n", f64v);
    } else {
      puts("<value>");
    }
  }
  anl_arena_destroy(&runtime_arena);
  anl_diag_list_free(&diagnostics);
  anl_buf_free(&raw);
  anl_buf_free(&lowered);
  anl_arena_destroy(&compile_arena);
  return exit_code;
}

static bool append_ir_meta_constant(anl_buf *ll, const anl_buf *meta,
                                     const char *const *guard_syms,
                                     size_t guard_count) {
  size_t total = meta->len + 1u;
  char head[256];
  int hn = snprintf(head, sizeof head,
                    "\n@anl_module_meta = private unnamed_addr constant "
                    "[%zu x i8] c\"",
                    total);
  if (hn <= 0 || (size_t)hn >= sizeof head) return false;
  if (!anl_buf_append(ll, head, (size_t)hn)) return false;
  static const char hex[] = "0123456789abcdef";
  for (size_t i = 0; i < meta->len; ++i) {
    unsigned char c = meta->data[i];
    if (c == '"' || c == '\\') {
      char esc[3] = {'\\', hex[(c >> 4) & 15u], hex[c & 15u]};
      if (!anl_buf_append(ll, esc, 3u)) return false;
    } else if (c >= 32u && c < 127u) {
      if (!anl_buf_append_byte(ll, c)) return false;
    } else {
      char esc[3] = {'\\', hex[(c >> 4) & 15u], hex[c & 15u]};
      if (!anl_buf_append(ll, esc, 3u)) return false;
    }
  }
  if (!anl_buf_append(ll, "\\00\", section \".anlmeta\", align 1\n",
                      strlen("\\00\", section \".anlmeta\", align 1\n"))) {
    return false;
  }
  for (size_t i = 0; i < guard_count; ++i) {
    const char *sym = guard_syms != NULL ? guard_syms[i] : NULL;
    if (sym == NULL) return false;
    if (!anl_buf_append(ll, "@", 1u) ||
        !anl_buf_append(ll, sym, strlen(sym)) ||
        !anl_buf_append(ll, " = external global i8\n",
                        strlen(" = external global i8\n"))) {
      return false;
    }
    char line[512];
    int ln = snprintf(line, sizeof line,
                      "@__anl_abi_dep_ref_%zu = private global ptr @%s\n",
                      i, sym);
    if (ln <= 0 || (size_t)ln >= sizeof line ||
        !anl_buf_append(ll, line, (size_t)ln)) {
      return false;
    }
  }
  char used_head[160];
  int un = snprintf(used_head, sizeof used_head,
                    "@llvm.compiler.used = appending global [%zu x ptr] "
                    "[ptr @anl_module_meta",
                    guard_count + 1u);
  if (un <= 0 || (size_t)un >= sizeof used_head ||
      !anl_buf_append(ll, used_head, (size_t)un)) {
    return false;
  }
  for (size_t i = 0; i < guard_count; ++i) {
    char ref[96];
    int rn = snprintf(ref, sizeof ref, ", ptr @__anl_abi_dep_ref_%zu", i);
    if (rn <= 0 || (size_t)rn >= sizeof ref ||
        !anl_buf_append(ll, ref, (size_t)rn)) {
      return false;
    }
  }
  return anl_buf_append(ll, "], section \"llvm.metadata\"\n",
                        strlen("], section \"llvm.metadata\"\n"));
}
static int anl_library_emit(const char *input, const char *out_path,
                            const char *final_output, const char *anh_path,
                            bool debug, const char *cpu, bool shared) {
  const char *diag_label = shared ? "anl-shared failed" : "anlo failed";
  if (shared && g_target != ANL_LLVM_TARGET_LINUX) {
    fprintf(stderr,
            "anlangc: native ABI shared libraries require the Linux ELF target\n");
    return 1;
  }
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  native_source_info ninfo;
  char nerr[512];
  nerr[0] = '\0';
  if (!native_scan_source(&arena, input, &ninfo, nerr, sizeof nerr) ||
      !native_source_check_supported(&ninfo, input, nerr, sizeof nerr)) {
    fprintf(stderr, "anlangc: %s\n", nerr);
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    return 1;
  }
  anl_buf raw, lowered;
  anl_buf_init(&raw);
  anl_buf_init(&lowered);
  const char *text = NULL, *diag_text = NULL;
  size_t text_len = 0, diag_len = 0;
  anl_export_const_list consts;
  consts.items = NULL;
  consts.count = 0;
  anl_status status = load_core_source_ex(
      input, &arena, &raw, &lowered, &diags, &text, &text_len, &diag_text,
      &diag_len, &consts);
  anl_core_module module;
  anl_checked_program *program = NULL;
  if (status == ANL_OK)
    status = anl_core_parse(&arena, text, text_len, &module, &diags);
  if (status == ANL_OK)
    status = anl_core_check_program(&arena, &module, &diags, &program);
  if (status == ANL_OK) status = anl_core_validate(program, &diags);
  anl_buf anh_out;
  anl_buf_init(&anh_out);
  char contract[65], codegen[65];
  if (status == ANL_OK) {
    status = anh_generate_ex(&module, NULL, &ninfo, &consts, &anh_out,
                             contract, codegen);
  }
  if (status != ANL_OK) {
    report_diags(stderr, diag_text, diag_len, &diags, diag_label, status);
    anl_buf_free(&anh_out);
    anl_buf_free(&raw);
    anl_buf_free(&lowered);
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    return 1;
  }
  anl_dual_meta meta;
  memset(&meta, 0, sizeof meta);
  meta.module_id = anl_arena_strndup(&arena, module.id != NULL ? module.id : "",
                                     module.id != NULL ? module.id_len : 0u);
  if (meta.module_id == NULL) {
    fprintf(stderr, "anlangc: out of memory\n");
    anl_buf_free(&anh_out);
    anl_buf_free(&raw);
    anl_buf_free(&lowered);
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    return 1;
  }
  meta.abi_version = ANL_DUAL_ABI_VERSION;
  meta.layout_version = ANL_DUAL_LAYOUT_VERSION;
  meta.target = ANL_DUAL_TARGET;
  meta.compiler = ANLANG_VERSION_STRING;
  meta.contract_hash = contract;
  meta.codegen_hash = codegen;
  meta.exports = ninfo.exports;
  meta.export_count = ninfo.export_count;
  anl_dual_dep meta_deps[64];
  if (ninfo.dep_count > 64u) {
    fprintf(stderr, "anlangc: too many native module dependencies\n");
    anl_buf_free(&anh_out);
    anl_buf_free(&raw);
    anl_buf_free(&lowered);
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    return 1;
  }
  for (size_t i = 0; i < ninfo.dep_count; ++i) {
    meta_deps[i].module_id = ninfo.deps[i].module_id;
    meta_deps[i].contract_hash = ninfo.deps[i].contract_hash;
    meta_deps[i].codegen_hash = ninfo.deps[i].codegen_hash;
  }
  meta.deps = ninfo.dep_count > 0u ? meta_deps : NULL;
  meta.dep_count = ninfo.dep_count;

  const anl_core_module *effective =
      program != NULL ? anl_checked_program_module(program) : NULL;
  if (effective == NULL) effective = &module;
  anl_llvm_native_config ncfg;
  memset(&ncfg, 0, sizeof ncfg);
  ncfg.module_id = module.id;
  ncfg.module_id_len = module.id_len;
  ncfg.exports = ninfo.exports;
  ncfg.export_count = ninfo.export_count;
  ncfg.shared_runtime = true;
  char *abi_symbol = anl_dual_abi_symbol(&arena, &meta);
  if (abi_symbol == NULL) {
    fprintf(stderr, "anlangc: cannot derive native ABI guard symbol\n");
    anl_buf_free(&anh_out);
    anl_buf_free(&raw);
    anl_buf_free(&lowered);
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    return 1;
  }
  const char *abi_symbols[1] = {abi_symbol};
  ncfg.abi_symbols = abi_symbols;
  ncfg.abi_symbol_count = 1u;
  ncfg.abi_define = true;
  const char *abi_imports[64];
  size_t abi_import_count = 0u;
  for (size_t i = 0; i < ninfo.dep_count; ++i) {
    const char *sym = ninfo.deps[i].abi_symbol;
    if (sym == NULL || strcmp(sym, abi_symbol) == 0) continue;
    bool dup = false;
    for (size_t j = 0; j < abi_import_count; ++j) {
      if (strcmp(abi_imports[j], sym) == 0) {
        dup = true;
        break;
      }
    }
    if (!dup) abi_imports[abi_import_count++] = sym;
  }
  ncfg.abi_import_symbols = abi_import_count > 0u ? abi_imports : NULL;
  ncfg.abi_import_symbol_count = abi_import_count;
  anl_llvm_debug dbg;
  memset(&dbg, 0, sizeof dbg);
  char dbg_dir[4096], dbg_name[4096];
  size_t dbg_inst_count = 0u;
  const anl_checked_instance *dbg_insts =
      program != NULL ? anl_checked_program_instances(program, &dbg_inst_count)
                      : NULL;
  if (debug) {
    split_debug_path(input, dbg_dir, sizeof dbg_dir, dbg_name, sizeof dbg_name);
    dbg.filename = dbg_name;
    dbg.directory = dbg_dir;
    dbg.src_text = g_map_src != NULL ? g_map_src : text;
    dbg.src_len = g_map_src != NULL ? g_map_src_len : text_len;
    dbg.core_text = text;
    dbg.core_len = text_len;
    dbg.map_entries = g_map.entries;
    dbg.map_count = g_map.count;
    dbg.origins = g_exp_origins;
    dbg.origin_count = g_exp_origin_count;
    dbg.instances = dbg_insts;
    dbg.instance_count = dbg_inst_count;
  }
  anl_buf ll;
  anl_buf_init(&ll);
  status = anl_llvm_emit_target(&arena, effective, debug ? &dbg : NULL,
                                cpu, &ncfg, g_target, &ll, &diags);
  if (status != ANL_OK) {
    report_diags(stderr, diag_text, diag_len, &diags, diag_label, status);
    anl_buf_free(&ll);
    anl_buf_free(&anh_out);
    anl_buf_free(&raw);
    anl_buf_free(&lowered);
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    return 1;
  }
  anl_buf meta_text;
  anl_buf_init(&meta_text);
  if (!debug && status == ANL_OK) {
    anl_buf with_src;
    anl_buf_init(&with_src);
    bool ok = anl_buf_append(&with_src, "source_filename = \"",
                             strlen("source_filename = \"")) &&
              anl_buf_append(&with_src, module.id != NULL ? module.id : "",
                             module.id != NULL ? module.id_len : 0u) &&
              anl_buf_append(&with_src, "\"\n", 2u) &&
              (ll.len == 0u || anl_buf_append(&with_src, ll.data, ll.len));
    if (!ok) {
      anl_buf_free(&with_src);
      fprintf(stderr, "anlangc: out of memory\n");
      anl_buf_free(&meta_text);
      anl_buf_free(&ll);
      anl_buf_free(&anh_out);
      anl_buf_free(&raw);
      anl_buf_free(&lowered);
      anl_diag_list_free(&diags);
      anl_arena_destroy(&arena);
      return 1;
    }
    anl_buf_free(&ll);
    ll = with_src;
  }
  status = anl_dual_meta_format(&arena, &meta, &meta_text);
  if (status != ANL_OK ||
      !append_ir_meta_constant(&ll, &meta_text,
                               ncfg.abi_import_symbols,
                               ncfg.abi_import_symbol_count)) {
    fprintf(stderr, "anlangc: cannot embed native module metadata\n");
    anl_buf_free(&meta_text);
    anl_buf_free(&ll);
    anl_buf_free(&anh_out);
    anl_buf_free(&raw);
    anl_buf_free(&lowered);
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    return 1;
  }
  anl_buf_free(&meta_text);
  char ir_dir[1024];
  char tmpl[1200];
  if (!anl_temp_dir_create(ir_dir, sizeof ir_dir, "anlo")) {
    fprintf(stderr, "anlangc: cannot create temporary IR directory: %s\n",
            strerror(errno));
    anl_buf_free(&ll);
    anl_buf_free(&anh_out);
    anl_buf_free(&raw);
    anl_buf_free(&lowered);
    anl_diag_list_free(&diags);
    anl_arena_destroy(&arena);
    return 1;
  }
  snprintf(tmpl, sizeof tmpl, "%s/module.ll", ir_dir);
  FILE *irf = fopen(tmpl, "wb");
  bool ir_ok = irf != NULL;
  if (irf != NULL) {
    if (ll.len > 0u && fwrite(ll.data, 1, ll.len, irf) != ll.len) ir_ok = false;
    if (fclose(irf) != 0) ir_ok = false;
  }
  int rc = 1;
  if (!ir_ok) {
    fprintf(stderr, "anlangc: cannot write temporary IR file\n");
  } else {
    char *argv[192];
    int ai = 0;
    char march[64];
    char soname_arg[1200];
    char dep_rpath[64][1050];
    size_t dep_rpath_count = 0u;
    argv[ai++] = (char *)clang_command();
    argv[ai++] = debug ? "-O0" : "-O2";
    if (debug) argv[ai++] = "-g";
    if (shared) {
      const char *named = final_output != NULL ? final_output : out_path;
      const char *base = strrchr(named, '/');
      base = base != NULL ? base + 1 : named;
      int sn = snprintf(soname_arg, sizeof soname_arg, "-Wl,-soname,%s", base);
      if (sn <= 0 || (size_t)sn >= sizeof soname_arg) {
        fprintf(stderr, "anlangc: output file name is too long\n");
        unlink(tmpl);
        rmdir(ir_dir);
        anl_buf_free(&ll);
        anl_buf_free(&anh_out);
        anl_buf_free(&raw);
        anl_buf_free(&lowered);
        anl_diag_list_free(&diags);
        anl_arena_destroy(&arena);
        return 1;
      }
      argv[ai++] = "-shared";
    }
    argv[ai++] = "-fPIC";
    append_clang_target(argv, &ai);
    if (cpu != NULL && strcmp(cpu, "baseline") != 0) {
      snprintf(march, sizeof march, "-march=%s", cpu);
      argv[ai++] = march;
    }
    if (shared) {
      char rt_so[2048];
      char rt_dir[2048];
      char rt_l[2100];
      char rt_rpath_link[2100];
      if (!runtime_shared_path(rt_so, sizeof rt_so) ||
          !runtime_shared_dir(rt_dir, sizeof rt_dir)) {
        fprintf(stderr,
                "anlangc: libanlangrt.so.1 not found (build it with make "
                "runtime-shared or set ANLANG_RUNTIME_SHARED)\n");
        unlink(tmpl);
        rmdir(ir_dir);
        anl_buf_free(&ll);
        anl_buf_free(&anh_out);
        anl_buf_free(&raw);
        anl_buf_free(&lowered);
        anl_diag_list_free(&diags);
        anl_arena_destroy(&arena);
        return 1;
      }
      snprintf(rt_l, sizeof rt_l, "-L%s", rt_dir);
      snprintf(rt_rpath_link, sizeof rt_rpath_link, "-Wl,-rpath-link,%s",
               rt_dir);
      argv[ai++] = soname_arg;
      argv[ai++] = "-Wl,-rpath,$ORIGIN";
      argv[ai++] = rt_l;
      argv[ai++] = rt_rpath_link;
      argv[ai++] = "-Wl,--no-as-needed";
      argv[ai++] = "-l:libanlangrt.so.1";
      argv[ai++] = "-Wl,--as-needed";
      argv[ai++] = "-x";
      argv[ai++] = "ir";
      argv[ai++] = tmpl;
      bool have_dyn_dep = false;
      for (size_t i = 0; i < ninfo.dep_count; ++i) {
        if (ninfo.deps[i].dynamic) have_dyn_dep = true;
      }
      if (have_dyn_dep) {
        argv[ai++] = "-x";
        argv[ai++] = "none";
      }
      for (size_t i = 0; i < ninfo.dep_count && ai < 170; ++i) {
        if (!ninfo.deps[i].dynamic) continue;
        argv[ai++] = ninfo.deps[i].bin_path;
        char ddir[1024];
        native_path_dir_of(ninfo.deps[i].bin_path, ddir, sizeof ddir);
        if (ddir[0] != '\0' && dep_rpath_count < 64u) {
          int rn = snprintf(dep_rpath[dep_rpath_count],
                            sizeof dep_rpath[dep_rpath_count],
                            "-Wl,-rpath-link,%s", ddir);
          if (rn > 0 &&
              (size_t)rn < sizeof dep_rpath[dep_rpath_count]) {
            argv[ai++] = dep_rpath[dep_rpath_count++];
          }
        }
      }
      argv[ai++] = "-lm";
      argv[ai++] = "-ldl";
      argv[ai++] = "-lpthread";
      argv[ai++] = "-lz";
    } else {
      argv[ai++] = "-c";
      argv[ai++] = "-x";
      argv[ai++] = "ir";
      argv[ai++] = tmpl;
    }
    argv[ai++] = "-o";
    argv[ai++] = (char *)out_path;
    argv[ai] = NULL;
    rc = run_process(argv);
  }
  unlink(tmpl);
  rmdir(ir_dir);
  if (rc == 0 && !g_dry_run && anh_path != NULL &&
      strcmp(anh_path, "-") != 0) {
    FILE *f = fopen(anh_path, "wb");
    if (f == NULL) {
      fprintf(stderr, "anlangc: cannot write '%s'\n", anh_path);
      rc = 1;
    } else {
      if (anh_out.len > 0u &&
          fwrite(anh_out.data, 1, anh_out.len, f) != anh_out.len)
        rc = 1;
      if (fclose(f) != 0) rc = 1;
      if (rc != 0) fprintf(stderr, "anlangc: cannot write '%s'\n", anh_path);
    }
  } else if (rc == 0 && !g_dry_run && anh_path != NULL &&
             strcmp(anh_path, "-") == 0 && anh_out.len > 0u) {
    fwrite(anh_out.data, 1, anh_out.len, stdout);
  }
  anl_buf_free(&ll);
  anl_buf_free(&anh_out);
  anl_buf_free(&raw);
  anl_buf_free(&lowered);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  return rc;
}

static int anla_exit_code(anl_status st) {
  switch (st) {
    case ANL_OK:
      return 0;
    case ANL_ERR_INVALID_ARGUMENT:
      return 2;
    case ANL_ERR_IO:
      return 4;
    case ANL_ERR_OOM:
    case ANL_ERR_INTERNAL:
      return 1;
    default:
      return 3;
  }
}

static void anla_report_error(const char *what, anl_status st, const char *err) {
  const char *msg = err != NULL && err[0] != '\0' ? err : anl_status_name(st);
  fprintf(stderr, "anlangc: anla %s failed: %s\n", what, msg);
}

static bool anla_emit_json(const char *command, const char *archive_path,
                           const char *output_dir, const anl_anla_info *info,
                           anl_buf *out) {
  char num[64];
  bool ok = json_buf_append_cstr(out, "{\"command\":") &&
            json_buf_append_string(out, command, strlen(command)) &&
            json_buf_append_cstr(out, ",\"archive\":") &&
            json_buf_append_string(out, archive_path, strlen(archive_path));
  if (ok && output_dir != NULL) {
    ok = json_buf_append_cstr(out, ",\"output\":") &&
         json_buf_append_string(out, output_dir, strlen(output_dir));
  }
  if (ok) {
    int n = snprintf(num, sizeof num, "%d", info->format_version);
    ok = n > 0 && json_buf_append_cstr(out, ",\"format\":") &&
         json_buf_append(out, num, (size_t)n);
  }
  if (ok) {
    ok = json_buf_append_cstr(out, ",\"module\":") &&
         json_buf_append_string(out, info->module_id,
                                strlen(info->module_id));
  }
  if (ok) {
    int n = snprintf(num, sizeof num, "%d", info->abi_version);
    ok = n > 0 && json_buf_append_cstr(out, ",\"abi\":") &&
         json_buf_append(out, num, (size_t)n);
  }
  if (ok) {
    int n = snprintf(num, sizeof num, "%d", info->layout_version);
    ok = n > 0 && json_buf_append_cstr(out, ",\"layout\":") &&
         json_buf_append(out, num, (size_t)n);
  }
  if (ok) {
    ok = json_buf_append_cstr(out, ",\"target\":") &&
         json_buf_append_string(out, info->target, strlen(info->target)) &&
         json_buf_append_cstr(out, ",\"compiler\":") &&
         json_buf_append_string(out, info->compiler,
                                strlen(info->compiler)) &&
         json_buf_append_cstr(out, ",\"contract\":") &&
         json_buf_append_string(out, info->contract_hash,
                                strlen(info->contract_hash)) &&
         json_buf_append_cstr(out, ",\"codegen\":") &&
         json_buf_append_string(out, info->codegen_hash,
                                strlen(info->codegen_hash)) &&
         json_buf_append_cstr(out, ",\"archive_sha256\":") &&
         json_buf_append_string(out, info->archive_sha256,
                                strlen(info->archive_sha256)) &&
         json_buf_append_cstr(out, ",\"entries\":[");
  }
  for (size_t i = 0; ok && i < info->member_count; ++i) {
    const anl_anla_member *m = &info->members[i];
    if (i > 0u) ok = anl_buf_append_byte(out, (unsigned char)',');
    if (!ok) break;
    ok = json_buf_append_cstr(out, "{\"name\":") &&
         json_buf_append_string(out, m->name, strlen(m->name));
    if (ok) {
      int n = snprintf(num, sizeof num, "%zu", m->size);
      ok = n > 0 && json_buf_append_cstr(out, ",\"size\":") &&
           anl_buf_append(out, num, (size_t)n);
    }
    if (ok) {
      ok = json_buf_append_cstr(out, ",\"sha256\":") &&
           json_buf_append_string(out, m->sha256, strlen(m->sha256));
    }
    if (ok) ok = anl_buf_append_byte(out, (unsigned char)'}');
  }
  if (ok) ok = json_buf_append_cstr(out, "]}\n");
  return ok;
}

static void anla_print_text(const anl_anla_info *info, const char *archive_path) {
  printf("archive=%s\n", archive_path);
  printf("format=%d\n", info->format_version);
  printf("module=%s\n", info->module_id);
  printf("abi=%d\n", info->abi_version);
  printf("layout=%d\n", info->layout_version);
  printf("target=%s\n", info->target);
  printf("compiler=%s\n", info->compiler);
  printf("contract=%s\n", info->contract_hash);
  printf("codegen=%s\n", info->codegen_hash);
  printf("archive-sha256=%s\n", info->archive_sha256);
  for (size_t i = 0; i < info->member_count; ++i) {
    const anl_anla_member *m = &info->members[i];
    printf("entry %s size=%zu sha256=%s\n", m->name, m->size, m->sha256);
  }
}

static int anla_emit_result(const char *command, const char *archive_path,
                            const char *output_dir, const anl_anla_info *info,
                            bool json, bool print_info) {
  if (json) {
    anl_buf out;
    anl_buf_init(&out);
    bool ok = anla_emit_json(command, archive_path, output_dir, info, &out);
    if (ok && out.len > 0u &&
        fwrite(out.data, 1u, out.len, stdout) != out.len) {
      ok = false;
    }
    anl_buf_free(&out);
    if (!ok) {
      fprintf(stderr, "anlangc: failed to write JSON output\n");
      return 1;
    }
    return 0;
  }
  if (strcmp(command, "create") == 0) {
    printf("anla create ok: %s\n", archive_path);
  } else if (strcmp(command, "extract") == 0) {
    printf("anla extract ok: %s\n", output_dir != NULL ? output_dir : ".");
  }
  if (print_info) anla_print_text(info, archive_path);
  return 0;
}

static int anla_command(int argc, char **argv) {
  if (argc < 3) {
    fprintf(stderr,
            "anlangc: usage: anla create <in.anlo> --anh <in.anh> [-o out.anla] "
            "[--json] | anla list <archive.anla> [--json] | anla extract "
            "<archive.anla> [-o dir] [--json]\n");
    return 2;
  }
  const char *sub = argv[2];
  bool json = g_json_diags;
  anl_arena arena;
  anl_arena_init(&arena, 0);
  char err[1024];
  err[0] = '\0';
  int rc = 2;
  if (strcmp(sub, "create") == 0) {
    const char *in = NULL;
    const char *anh = NULL;
    const char *out = NULL;
    for (int i = 3; i < argc; ++i) {
      if (strcmp(argv[i], "-o") == 0) {
        if (i + 1 >= argc) {
          fprintf(stderr, "anlangc: anla create -o requires a path\n");
          goto done;
        }
        out = argv[++i];
      } else if (strcmp(argv[i], "--anh") == 0) {
        if (i + 1 >= argc) {
          fprintf(stderr, "anlangc: anla create --anh requires a path\n");
          goto done;
        }
        anh = argv[++i];
      } else if (strcmp(argv[i], "--json") == 0) {
        json = true;
      } else if (argv[i][0] == '-') {
        fprintf(stderr, "anlangc: unknown anla create option: %s\n", argv[i]);
        goto done;
      } else if (in == NULL) {
        in = argv[i];
      } else {
        fprintf(stderr, "anlangc: unexpected anla create argument: %s\n",
                argv[i]);
        goto done;
      }
    }
    if (in == NULL) {
      fprintf(stderr, "anlangc: anla create requires input .anlo file\n");
      goto done;
    }
    if (anh == NULL) {
      fprintf(stderr, "anlangc: anla create requires --anh <in.anh>\n");
      goto done;
    }
    char def_out[4096];
    if (out == NULL) {
      const char *base = strrchr(in, '/');
      base = base != NULL ? base + 1 : in;
      size_t stem_len = strlen(base);
      if (stem_len > 5u && strcmp(base + stem_len - 5u, ".anlo") == 0)
        stem_len -= 5u;
      if (3u + stem_len + 5u >= sizeof def_out) {
        fprintf(stderr, "anlangc: input file name too long\n");
        goto done;
      }
      memcpy(def_out, "lib", 3u);
      memcpy(def_out + 3u, base, stem_len);
      memcpy(def_out + 3u + stem_len, ".anla", 6u);
      out = def_out;
    }
    anl_anla_info info;
    anl_status st = anl_anla_create_file(&arena, in, anh, out, &info, err,
                                         sizeof err);
    if (st != ANL_OK) {
      anla_report_error("create", st, err);
      rc = anla_exit_code(st);
      goto done;
    }
    rc = anla_emit_result("create", out, NULL, &info, json, true);
    goto done;
  }
  if (strcmp(sub, "list") == 0) {
    const char *archive = NULL;
    for (int i = 3; i < argc; ++i) {
      if (strcmp(argv[i], "--json") == 0) {
        json = true;
      } else if (argv[i][0] == '-') {
        fprintf(stderr, "anlangc: unknown anla list option: %s\n", argv[i]);
        goto done;
      } else if (archive == NULL) {
        archive = argv[i];
      } else {
        fprintf(stderr, "anlangc: unexpected anla list argument: %s\n",
                argv[i]);
        goto done;
      }
    }
    if (archive == NULL) {
      fprintf(stderr, "anlangc: anla list requires an archive path\n");
      goto done;
    }
    anl_buf raw;
    anl_anla_info info;
    anl_status st = anl_anla_read_file(&arena, archive, &raw, &info, err,
                                       sizeof err);
    if (st != ANL_OK) {
      anla_report_error("list", st, err);
      rc = anla_exit_code(st);
      goto done;
    }
    rc = anla_emit_result("list", archive, NULL, &info, json, true);
    anl_buf_free(&raw);
    goto done;
  }
  if (strcmp(sub, "extract") == 0) {
    const char *archive = NULL;
    const char *out_dir = ".";
    for (int i = 3; i < argc; ++i) {
      if (strcmp(argv[i], "-o") == 0 || strcmp(argv[i], "--output") == 0) {
        if (i + 1 >= argc) {
          fprintf(stderr, "anlangc: anla extract -o requires a directory\n");
          goto done;
        }
        out_dir = argv[++i];
      } else if (strcmp(argv[i], "--json") == 0) {
        json = true;
      } else if (argv[i][0] == '-') {
        fprintf(stderr, "anlangc: unknown anla extract option: %s\n",
                argv[i]);
        goto done;
      } else if (archive == NULL) {
        archive = argv[i];
      } else {
        fprintf(stderr, "anlangc: unexpected anla extract argument: %s\n",
                argv[i]);
        goto done;
      }
    }
    if (archive == NULL) {
      fprintf(stderr, "anlangc: anla extract requires an archive path\n");
      goto done;
    }
    anl_anla_info info;
    anl_status st = anl_anla_extract_file(&arena, archive, out_dir, &info, err,
                                          sizeof err);
    if (st != ANL_OK) {
      anla_report_error("extract", st, err);
      rc = anla_exit_code(st);
      goto done;
    }
    rc = anla_emit_result("extract", archive, out_dir, &info, json, true);
    goto done;
  }
  fprintf(stderr, "anlangc: unknown anla subcommand: %s\n", sub);
done:
  anl_arena_destroy(&arena);
  return rc;
}

static int bindgen_command(int argc, char **argv) {
  const char *input = NULL;
  const char *out_path = NULL;
  const char *id = NULL;
  const char *target = NULL;
  const char *c_abi = NULL;
  const char *runtime_name = NULL;
  const char *link_name = NULL;
  size_t include_dir_count = 0;
  for (int i = 2; i < argc; ++i) {
    const char *arg = argv[i];
    if (strncmp(arg, "--id=", 5) == 0) {
      id = arg + 5;
    } else if (strncmp(arg, "--target=", 9) == 0) {
      target = arg + 9;
    } else if (strncmp(arg, "--c-abi=", 8) == 0) {
      c_abi = arg + 8;
    } else if (strncmp(arg, "--runtime-name=", 15) == 0) {
      runtime_name = arg + 15;
    } else if (strncmp(arg, "--link-name=", 12) == 0) {
      link_name = arg + 12;
    } else if (strncmp(arg, "--include-dir=", 14) == 0) {
      if (arg[14] == '\0') {
        fputs("anlangc: bindgen --include-dir requires a non-empty value\n",
              stderr);
        return 2;
      }
      include_dir_count += 1u;
    } else if (strncmp(arg, "-I", 2) == 0 && arg[2] != '\0') {
      include_dir_count += 1u;
    } else if (strcmp(arg, "-o") == 0 || strcmp(arg, "--id") == 0 ||
        strcmp(arg, "--target") == 0 || strcmp(arg, "--c-abi") == 0 ||
        strcmp(arg, "--runtime-name") == 0 || strcmp(arg, "--link-name") == 0 ||
        strcmp(arg, "--include-dir") == 0 || strcmp(arg, "-I") == 0) {
      if (i + 1 >= argc) {
        fprintf(stderr, "anlangc: bindgen %s requires a value\n", arg);
        return 2;
      }
      const char *value = argv[++i];
      if (strcmp(arg, "-o") == 0) {
        out_path = value;
      } else if (strcmp(arg, "--id") == 0) {
        id = value;
      } else if (strcmp(arg, "--target") == 0) {
        target = value;
      } else if (strcmp(arg, "--c-abi") == 0) {
        c_abi = value;
      } else if (strcmp(arg, "--runtime-name") == 0) {
        runtime_name = value;
      } else if (strcmp(arg, "--include-dir") == 0 ||
                 strcmp(arg, "-I") == 0) {
        if (value[0] == '\0') {
          fprintf(stderr,
                  "anlangc: bindgen %s requires a non-empty value\n", arg);
          return 2;
        }
        include_dir_count += 1u;
      } else {
        link_name = value;
      }
    } else if (arg[0] == '-') {
      fprintf(stderr, "anlangc: unknown bindgen option: %s\n", arg);
      return 2;
    } else if (input == NULL) {
      input = arg;
    } else {
      fprintf(stderr, "anlangc: unexpected bindgen argument: %s\n", arg);
      return 2;
    }
  }
  if (input == NULL) {
    fputs("anlangc: bindgen requires a C header input\n", stderr);
    return 2;
  }
  if (id == NULL || target == NULL || c_abi == NULL ||
      runtime_name == NULL) {
    fputs("anlangc: bindgen requires --id, --target, --c-abi and "
          "--runtime-name\n",
          stderr);
    return 2;
  }
  anl_buf source;
  anl_buf_init(&source);
  anl_status status = read_file(input, &source);
  if (status != ANL_OK) {
    fprintf(stderr, "anlangc: cannot read input: %s\n",
            anl_status_name(status));
    anl_buf_free(&source);
    return 1;
  }
  const char **include_dirs = NULL;
  if (include_dir_count > 0u) {
    include_dirs =
        (const char **)malloc(include_dir_count * sizeof *include_dirs);
    if (include_dirs == NULL) {
      fputs("anlangc: out of memory\n", stderr);
      anl_buf_free(&source);
      return 1;
    }
    size_t idx = 0;
    for (int i = 2; i < argc; ++i) {
      const char *arg = argv[i];
      if (strcmp(arg, "--include-dir") == 0 || strcmp(arg, "-I") == 0) {
        include_dirs[idx++] = argv[++i];
      } else if (strcmp(arg, "-o") == 0 || strcmp(arg, "--id") == 0 ||
                 strcmp(arg, "--target") == 0 ||
                 strcmp(arg, "--c-abi") == 0 ||
                 strcmp(arg, "--runtime-name") == 0 ||
                 strcmp(arg, "--link-name") == 0) {
        i += 1;
      } else if (strncmp(arg, "--include-dir=", 14) == 0) {
        include_dirs[idx++] = arg + 14;
      } else if (strncmp(arg, "-I", 2) == 0 && arg[2] != '\0') {
        include_dirs[idx++] = arg + 2;
      }
    }
  }
  anl_arena arena;
  anl_arena_init(&arena, 0);
  anl_diag_list diags;
  anl_diag_list_init(&diags);
  anl_buf out;
  anl_buf_init(&out);
  anl_bindgen_options options;
  memset(&options, 0, sizeof options);
  options.id = id;
  options.target = target;
  options.c_abi = c_abi;
  options.runtime_name = runtime_name;
  options.link_name = link_name;
  options.source_path = input;
  options.include_dirs = include_dirs;
  options.include_dir_count = include_dir_count;
  const char *source_text =
      source.data != NULL ? (const char *)source.data : "";
  g_diag_file = input;
  status = anl_bindgen_header(&arena, source_text, source.len, &options, &out,
                              &diags);
  int rc = 0;
  if (status != ANL_OK) {
    report_diags(stderr, source_text, source.len, &diags, "bindgen failed",
                 status);
    rc = 1;
  } else if (out_path != NULL && strcmp(out_path, "-") != 0) {
    if (!anl_write_file_atomic(
            out_path,
            out.data != NULL ? (const void *)out.data : (const void *)"",
            out.len)) {
      fprintf(stderr, "anlangc: cannot write '%s'\n", out_path);
      rc = 1;
    }
  } else if (out.len > 0) {
    fwrite(out.data, 1, out.len, stdout);
  }
  anl_buf_free(&out);
  anl_diag_list_free(&diags);
  anl_arena_destroy(&arena);
  anl_buf_free(&source);
  free(include_dirs);
  return rc;
}

static int anlo_file(const char *input, const char *out_path,
                     const char *anh_path, bool debug, const char *cpu) {
  return anl_library_emit(input, out_path, NULL, anh_path, debug, cpu, false);
}

static bool default_anl_shared_anh(const char *out_path, char *buf,
                                   size_t cap) {
  if (out_path == NULL || buf == NULL || cap == 0u) return false;
  const char *slash = strrchr(out_path, '/');
  size_t dir_len = slash != NULL ? (size_t)(slash - out_path) + 1u : 0u;
  const char *base = slash != NULL ? slash + 1 : out_path;
  size_t blen = strlen(base);
  if (blen > 7u && strcmp(base + blen - 7u, ".anl.so") == 0) {
    blen -= 7u;
  } else if (blen > 3u && strcmp(base + blen - 3u, ".so") == 0) {
    blen -= 3u;
  }
  const char *stem = base;
  if (blen > 3u && memcmp(stem, "lib", 3u) == 0) {
    stem += 3;
    blen -= 3u;
  }
  if (blen == 0u || dir_len + blen + 5u > cap) return false;
  memcpy(buf, out_path, dir_len);
  memcpy(buf + dir_len, stem, blen);
  memcpy(buf + dir_len + blen, ".anh", 5u);
  return true;
}

int main(int argc, char **argv);

static bool valid_cpu_profile(const char *cpu) {
  return strcmp(cpu, "baseline") == 0 || strcmp(cpu, "x86-64-v2") == 0 ||
         strcmp(cpu, "x86-64-v3") == 0 || strcmp(cpu, "native") == 0;
}

static bool command_accepts_manifest(const char *cmd) {
  static const char *const commands[] = {
      "parse",   "check",      "run",       "lower",      "summary",
      "anhi",    "anh",        "anlo",      "build",      "native-run",
      "run-native", "emit-llvm", "ffi-check", "ffi-run", "ffi-emit-llvm",
      "deps",    "manifest",   "verify-repro-manifest",
  };
  if (cmd == NULL) {
    return false;
  }
  for (size_t i = 0; i < sizeof(commands) / sizeof(commands[0]); ++i) {
    if (strcmp(cmd, commands[i]) == 0) {
      return true;
    }
  }
  return false;
}

int main(int argc, char **argv) {
  int out_argc = 1;
  bool opts_done = false;
  const bool bindgen_cmd_line =
      argc >= 2 && strcmp(argv[1], "bindgen") == 0;
  const char *manifest_override = NULL;
  g_target = anl_llvm_host_target();
  g_dry_run = false;
  const char *env_target = getenv("ANLANG_TARGET");
  if (env_target != NULL && env_target[0] != '\0' &&
      !parse_target_name(env_target, &g_target)) {
    fprintf(stderr,
            "anlangc: invalid ANLANG_TARGET value '%s' (expected "
            "host|linux|windows|x86_64-pc-linux-gnu|x86_64-pc-windows-gnu)\n",
            env_target);
    return 2;
  }
  for (int i = 1; i < argc; ++i) {
    if (strcmp(argv[i], "--") == 0) {
      opts_done = true;
      argv[out_argc++] = argv[i];
      continue;
    }
    if (!opts_done && strcmp(argv[i], "--manifest") == 0) {
      if (manifest_override != NULL) {
        fprintf(stderr, "anlangc: --manifest specified more than once\n");
        return 2;
      }
      if (i + 1 >= argc || argv[i + 1][0] == '\0') {
        fprintf(stderr, "anlangc: --manifest requires a non-empty path\n");
        return 2;
      }
      manifest_override = argv[++i];
      continue;
    }
    if (!opts_done && strncmp(argv[i], "--manifest=", 11) == 0) {
      if (manifest_override != NULL) {
        fprintf(stderr, "anlangc: --manifest specified more than once\n");
        return 2;
      }
      const char *value = argv[i] + 11;
      if (value[0] == '\0') {
        fprintf(stderr, "anlangc: --manifest requires a non-empty path\n");
        return 2;
      }
      manifest_override = value;
      continue;
    }
    if (!opts_done && strcmp(argv[i], "--module-graph-json") == 0) {
      if (g_module_graph_json_path != NULL) {
        fprintf(stderr, "anlangc: --module-graph-json specified more than once\n");
        return 2;
      }
      if (i + 1 >= argc || argv[i + 1][0] == '\0') {
        fprintf(stderr, "anlangc: --module-graph-json requires a non-empty path\n");
        return 2;
      }
      g_module_graph_json_path = argv[++i];
      continue;
    }
    if (!opts_done && strncmp(argv[i], "--module-graph-json=", 20) == 0) {
      if (g_module_graph_json_path != NULL) {
        fprintf(stderr, "anlangc: --module-graph-json specified more than once\n");
        return 2;
      }
      const char *value = argv[i] + 20;
      if (value[0] == '\0') {
        fprintf(stderr, "anlangc: --module-graph-json requires a non-empty path\n");
        return 2;
      }
      g_module_graph_json_path = value;
      continue;
    }
    if (!opts_done && strcmp(argv[i], "--module-graph-log") == 0) {
      g_module_graph_log = true;
      continue;
    }
    if (!opts_done && strcmp(argv[i], "--cpu") == 0) {
      if (i + 1 >= argc) {
        fprintf(stderr, "anlangc: --cpu requires a value\n");
        return 2;
      }
      const char *cpu = argv[++i];
      if (!valid_cpu_profile(cpu)) {
        fprintf(stderr,
                "anlangc: invalid --cpu value '%s' (expected baseline|x86-64-v2|x86-64-v3|native)\n",
                cpu);
        return 2;
      }
      g_cpu = cpu;
      continue;
    }
    if (!opts_done && strncmp(argv[i], "--cpu=", 6) == 0) {
      const char *cpu = argv[i] + 6;
      if (!valid_cpu_profile(cpu)) {
        fprintf(stderr,
                "anlangc: invalid --cpu value '%s' (expected baseline|x86-64-v2|x86-64-v3|native)\n",
                cpu);
        return 2;
      }
      g_cpu = cpu;
      continue;
    }
    if (!opts_done && strcmp(argv[i], "--target") == 0) {
      if (bindgen_cmd_line) {
        argv[out_argc++] = argv[i];
        continue;
      }
      if (i + 1 >= argc) {
        fprintf(stderr, "anlangc: --target requires a value\n");
        return 2;
      }
      const char *value = argv[++i];
      if (!parse_target_name(value, &g_target)) {
        fprintf(stderr,
                "anlangc: invalid --target value '%s' (expected "
                "host|linux|windows|x86_64-pc-linux-gnu|x86_64-pc-windows-gnu)\n",
                value);
        return 2;
      }
      continue;
    }
    if (!opts_done && strncmp(argv[i], "--target=", 9) == 0) {
      if (bindgen_cmd_line) {
        argv[out_argc++] = argv[i];
        continue;
      }
      const char *value = argv[i] + 9;
      if (!parse_target_name(value, &g_target)) {
        fprintf(stderr,
                "anlangc: invalid --target value '%s' (expected "
                "host|linux|windows|x86_64-pc-linux-gnu|x86_64-pc-windows-gnu)\n",
                value);
        return 2;
      }
      continue;
    }
    if (!opts_done && strcmp(argv[i], "--dry-run") == 0) {
      g_dry_run = true;
      continue;
    }
    if (strcmp(argv[i], "--json") == 0) { g_json_diags = true; continue; }
    argv[out_argc++] = argv[i];
  }
  argc = out_argc;
  if (argc == 2 && (strcmp(argv[1], "--version") == 0 ||
                    strcmp(argv[1], "-V") == 0)) {
    if (manifest_override != NULL) {
      fprintf(stderr, "anlangc: --manifest is not supported with --version\n");
      return 2;
    }
    if (g_module_graph_json_path != NULL || g_module_graph_log) {
      fprintf(stderr, "anlangc: module graph options are not supported with --version\n");
      return 2;
    }
    printf("anlangc %s\n", ANLANG_VERSION_STRING);
    return 0;
  }
  if (argc == 2 && (strcmp(argv[1], "--help") == 0 ||
                    strcmp(argv[1], "-h") == 0)) {
    if (manifest_override != NULL) {
      fprintf(stderr, "anlangc: --manifest is not supported with --help\n");
      return 2;
    }
    if (g_module_graph_json_path != NULL || g_module_graph_log) {
      fprintf(stderr, "anlangc: module graph options are not supported with --help\n");
      return 2;
    }
    print_usage(stdout);
    return 0;
  }
  if (manifest_override != NULL &&
      (argc < 2 || !command_accepts_manifest(argv[1]))) {
    fprintf(stderr, "anlangc: --manifest is not supported with this command\n");
    return 2;
  }
  if ((g_module_graph_json_path != NULL || g_module_graph_log) &&
      (argc < 2 || strcmp(argv[1], "build") != 0)) {
    fprintf(stderr, "anlangc: module graph options are only supported with build\n");
    return 2;
  }
  if (ensure_entry_manifest(cli_entry_path(argc, argv), manifest_override) !=
      0) {
    return 1;
  }
  if (argc == 3 && strcmp(argv[1], "parse") == 0) {
    return parse_file(argv[2], false);
  }
  if (argc == 3 && strcmp(argv[1], "check") == 0) {
    return parse_file(argv[2], true);
  }
  if (argc == 3 && strcmp(argv[1], "lower") == 0) {
    return lower_file(argv[2]);
  }
  if ((argc == 3 || argc == 4) && strcmp(argv[1], "emit-llvm") == 0) {
    return emit_llvm_file(argv[2], argc == 4 ? argv[3] : NULL, false, g_cpu);
  }
  if (argc >= 3 && strcmp(argv[1], "build") == 0) {
    const char *in = NULL, *out = NULL, *anh_out = NULL;
    const char *repro_manifest = NULL;
    bool debug = false, force = false, shared = false, static_lib = false;
    bool anl_shared = false;
    for (int i = 2; i < argc; ++i) {
      if (strcmp(argv[i], "-o") == 0) {
        if (i + 1 >= argc) { fprintf(stderr, "anlangc: -o requires output path\n"); return 2; }
        out = argv[++i];
      } else if (strcmp(argv[i], "--repro-manifest") == 0) {
        if (repro_manifest != NULL) {
          fprintf(stderr,
                  "anlangc: --repro-manifest specified more than once\n");
          return 2;
        }
        if (i + 1 >= argc || argv[i + 1][0] == '\0') {
          fprintf(stderr,
                  "anlangc: --repro-manifest requires a non-empty path\n");
          return 2;
        }
        repro_manifest = argv[++i];
      } else if (strncmp(argv[i], "--repro-manifest=", 17) == 0) {
        if (repro_manifest != NULL) {
          fprintf(stderr,
                  "anlangc: --repro-manifest specified more than once\n");
          return 2;
        }
        const char *value = argv[i] + 17;
        if (value[0] == '\0') {
          fprintf(stderr,
                  "anlangc: --repro-manifest requires a non-empty path\n");
          return 2;
        }
        repro_manifest = value;
      } else if (strcmp(argv[i], "--anh") == 0) {
        if (i + 1 >= argc) {
          fprintf(stderr, "anlangc: --anh requires output path\n");
          return 2;
        }
        anh_out = argv[++i];
      } else if (strcmp(argv[i], "--shared") == 0) {
        shared = true;
      } else if (strcmp(argv[i], "--static") == 0) {
        static_lib = true;
      } else if (strcmp(argv[i], "--anl-shared") == 0) {
        anl_shared = true;
      } else if (strcmp(argv[i], "--debug") == 0 || strcmp(argv[i], "-O0") == 0 || strcmp(argv[i], "-g") == 0) {
        debug = true;
      } else if (strcmp(argv[i], "--release") == 0 || strcmp(argv[i], "-O2") == 0) {
        debug = false;
      } else if (strcmp(argv[i], "--force") == 0) {
        force = true;
      } else if (!in) {
        in = argv[i];
      } else {
        fprintf(stderr, "anlangc: unexpected build argument: %s\n", argv[i]); return 2;
      }
    }
    if (shared && static_lib) {
      fprintf(stderr, "anlangc: --shared and --static cannot be used together\n");
      return 2;
    }
    if (anl_shared && (shared || static_lib)) {
      fprintf(stderr,
              "anlangc: --anl-shared cannot be combined with --shared or "
              "--static\n");
      return 2;
    }
    if (anh_out != NULL && !anl_shared) {
      fprintf(stderr, "anlangc: --anh requires --anl-shared\n");
      return 2;
    }
    if (!in) { fprintf(stderr, "anlangc: build requires input file\n"); return 2; }
    if (repro_manifest != NULL && g_dry_run) {
      fprintf(stderr,
              "anlangc: --repro-manifest is not supported with --dry-run\n");
      return 2;
    }
#ifdef _WIN32
    if (g_target == ANL_LLVM_TARGET_LINUX) {
      fprintf(stderr,
              "anlangc: Linux-target native builds are not supported on "
              "Windows hosts\n");
      return 2;
    }
#endif
    if (anl_shared && g_target != ANL_LLVM_TARGET_LINUX) {
      fprintf(stderr,
              "anlangc: --anl-shared requires the Linux ELF target "
              "(x86_64-pc-linux-gnu)\n");
      return 2;
    }
    build_kind kind = shared ? BUILD_KIND_SHARED
                    : static_lib ? BUILD_KIND_STATIC
                    : anl_shared ? BUILD_KIND_ANL_SHARED
                    : BUILD_KIND_EXE;
    char shared_out[4096];
    if (out == NULL) {
      if (kind != BUILD_KIND_EXE) {
        const char *base = strrchr(in, '/');
        base = base != NULL ? base + 1 : in;
        size_t stem_len = strlen(base);
        if (stem_len > 4u && strcmp(base + stem_len - 4u, ".anl") == 0)
          stem_len -= 4u;
        const char *ext = kind == BUILD_KIND_SHARED
                              ? (g_target == ANL_LLVM_TARGET_WINDOWS_GNU
                                     ? ".dll"
                                     : ".so")
                              : (kind == BUILD_KIND_STATIC ? ".anla"
                                                           : ".anl.so");
        const size_t ext_len = strlen(ext);
        if (3u + stem_len + ext_len >= sizeof shared_out) {
          fprintf(stderr, "anlangc: input file name too long\n");
          return 2;
        }
        memcpy(shared_out, "lib", 3u);
        memcpy(shared_out + 3u, base, stem_len);
        memcpy(shared_out + 3u + stem_len, ext, ext_len + 1u);
        out = shared_out;
      } else {
        out = g_target == ANL_LLVM_TARGET_WINDOWS_GNU ? "a.exe" : "a.out";
      }
    }
    char def_anh[4096];
    if (kind == BUILD_KIND_ANL_SHARED && anh_out == NULL) {
      if (!default_anl_shared_anh(out, def_anh, sizeof def_anh)) {
        fprintf(stderr, "anlangc: output file name is too long\n");
        return 2;
      }
      anh_out = def_anh;
    }
    int build_rc = build_native_file_cached(in, out, debug, force, g_cpu, kind,
                                            anh_out);
    if (build_rc != 0) return build_rc;
    if (repro_manifest != NULL) {
      return write_repro_manifest(in, out, debug, g_cpu, kind,
                                  repro_manifest);
    }
    return 0;
  }
  if (argc >= 2 && strcmp(argv[1], "verify-repro-manifest") == 0) {
    const char *manifest_path = NULL, *artifact = NULL, *source = NULL;
    for (int i = 2; i < argc; ++i) {
      const char *value = NULL;
      const char *opt = NULL;
      if (strcmp(argv[i], "--artifact") == 0 ||
          strcmp(argv[i], "--source") == 0) {
        if (i + 1 >= argc || argv[i + 1][0] == '\0') {
          fprintf(stderr, "anlangc: %s requires a non-empty path\n", argv[i]);
          return 2;
        }
        opt = argv[i];
        value = argv[++i];
      } else if (strncmp(argv[i], "--artifact=", 11) == 0 ||
                 strncmp(argv[i], "--source=", 9) == 0) {
        opt = strncmp(argv[i], "--artifact=", 11) == 0 ? "--artifact"
                                                       : "--source";
        value = argv[i] + strlen(opt) + 1u;
        if (value[0] == '\0') {
          fprintf(stderr, "anlangc: %s requires a non-empty path\n", opt);
          return 2;
        }
      } else if (argv[i][0] == '-') {
        fprintf(stderr, "anlangc: unknown verify-repro-manifest option: %s\n",
                argv[i]);
        return 2;
      } else if (manifest_path == NULL) {
        manifest_path = argv[i];
        continue;
      } else {
        fprintf(stderr, "anlangc: unexpected verify-repro-manifest argument: "
                        "%s\n", argv[i]);
        return 2;
      }
      if (strcmp(opt, "--artifact") == 0) {
        if (artifact != NULL) {
          fprintf(stderr, "anlangc: --artifact specified more than once\n");
          return 2;
        }
        artifact = value;
      } else {
        if (source != NULL) {
          fprintf(stderr, "anlangc: --source specified more than once\n");
          return 2;
        }
        source = value;
      }
    }
    if (manifest_path == NULL) {
      fprintf(stderr,
              "anlangc: verify-repro-manifest requires a manifest file\n");
      return 2;
    }
    return verify_repro_manifest_file(manifest_path, artifact, source);
  }
  if (argc >= 3 && (strcmp(argv[1], "native-run") == 0 ||
                    strcmp(argv[1], "run-native") == 0)) {
    return native_run_file(argv[2], argc - 3, &argv[3], g_cpu);
  }
  if ((argc == 5 || argc == 6) && strcmp(argv[1], "ffi-emit-llvm") == 0) {
    return ffi_emit_llvm_files(argv[2], argv[3], argv[4],
                               argc == 6 ? argv[5] : NULL);
  }
  if (argc == 4 && strcmp(argv[1], "fmt") == 0 && strcmp(argv[2], "-w") == 0) {
    return fmt_file(argv[3], argv[3]);
  }
  if ((argc == 3 || argc == 4) && strcmp(argv[1], "fmt") == 0) {
    return fmt_file(argv[2], argc == 4 ? argv[3] : NULL);
  }
  if ((argc == 3 || argc == 4) && strcmp(argv[1], "summary") == 0) {
    return summary_file(argv[2], argc == 4 ? argv[3] : NULL);
  }
  if (argc == 3 && strcmp(argv[1], "deps") == 0) {
    return deps_file(argv[2]);
  }
  if (argc == 3 && strcmp(argv[1], "manifest") == 0) {
    return manifest_file(argv[2]);
  }
  if ((argc == 3 || argc == 4) && strcmp(argv[1], "anhi") == 0) {
    return anhi_file(argv[2], argc == 4 ? argv[3] : NULL);
  }
  if (argc == 5 && strcmp(argv[1], "anhi") == 0 && strcmp(argv[3], "-o") == 0) {
    return anhi_file(argv[2], argv[4]);
  }
  if (argc >= 2 && strcmp(argv[1], "anla") == 0) {
    return anla_command(argc, argv);
  }
  if (argc >= 3 && strcmp(argv[1], "bindgen") == 0) {
    return bindgen_command(argc, argv);
  }
  if (argc == 5 && strcmp(argv[1], "anh") == 0 && strcmp(argv[2], "--check") == 0) {
    return anh_check_file(argv[3], argv[4]);
  }
  if (argc >= 4 && strcmp(argv[1], "anh") == 0 &&
      strcmp(argv[2], "--native") == 0) {
    const char *in = NULL, *out = NULL;
    if (argc == 4) {
      in = argv[3];
    } else if (argc == 5 && strcmp(argv[4], "-o") == 0) {
      in = argv[3];
    } else if (argc == 5) {
      in = argv[3];
      out = argv[4];
    } else if (argc == 6 && strcmp(argv[4], "-o") == 0) {
      in = argv[3];
      out = argv[5];
    } else {
      return 2;
    }
    return anh_file(in, out, true);
  }
  if ((argc == 3 || argc == 4) && strcmp(argv[1], "anh") == 0) {
    return anh_file(argv[2], argc == 4 ? argv[3] : NULL, false);
  }
  if (argc == 5 && strcmp(argv[1], "anh") == 0 && strcmp(argv[3], "-o") == 0) {
    return anh_file(argv[2], argv[4], false);
  }
  if (argc >= 3 && strcmp(argv[1], "anlo") == 0) {
    const char *in = NULL, *out = NULL, *anh_out = NULL;
    bool debug = false;
    for (int i = 2; i < argc; ++i) {
      if (strcmp(argv[i], "-o") == 0) {
        if (i + 1 >= argc) {
          fprintf(stderr, "anlangc: -o requires output path\n");
          return 2;
        }
        out = argv[++i];
      } else if (strcmp(argv[i], "--anh") == 0) {
        if (i + 1 >= argc) {
          fprintf(stderr, "anlangc: --anh requires output path\n");
          return 2;
        }
        anh_out = argv[++i];
      } else if (strcmp(argv[i], "--debug") == 0 ||
                 strcmp(argv[i], "-O0") == 0 || strcmp(argv[i], "-g") == 0) {
        debug = true;
      } else if (strcmp(argv[i], "--release") == 0 ||
                 strcmp(argv[i], "-O2") == 0) {
        debug = false;
      } else if (!in) {
        in = argv[i];
      } else {
        fprintf(stderr, "anlangc: unexpected anlo argument: %s\n", argv[i]);
        return 2;
      }
    }
    if (!in) {
      fprintf(stderr, "anlangc: anlo requires input file\n");
      return 2;
    }
    char def_out[4096];
    if (out == NULL) {
      const char *base = strrchr(in, '/');
      base = base != NULL ? base + 1 : in;
      size_t stem_len = strlen(base);
      if (stem_len > 4u && strcmp(base + stem_len - 4u, ".anl") == 0)
        stem_len -= 4u;
      if (stem_len + 7u >= sizeof def_out) {
        fprintf(stderr, "anlangc: input file name too long\n");
        return 2;
      }
      memcpy(def_out, base, stem_len);
      memcpy(def_out + stem_len, ".anlo", 6u);
      out = def_out;
    }
    char def_anh[4096];
    if (anh_out == NULL) {
      size_t olen = strlen(out);
      if (olen > 5u && strcmp(out + olen - 5u, ".anlo") == 0) {
        if (olen - 5u + 5u >= sizeof def_anh) {
          fprintf(stderr, "anlangc: output file name too long\n");
          return 2;
        }
        memcpy(def_anh, out, olen - 5u);
        memcpy(def_anh + olen - 5u, ".anh", 5u);
      } else {
        if (olen + 5u >= sizeof def_anh) {
          fprintf(stderr, "anlangc: output file name too long\n");
          return 2;
        }
        memcpy(def_anh, out, olen);
        memcpy(def_anh + olen, ".anh", 5u);
      }
      anh_out = def_anh;
    }
    return anlo_file(in, out, anh_out, debug, g_cpu);
  }
  if (argc == 3 && strcmp(argv[1], "run") == 0) {
    return run_file(argv[2], "main", NULL, 0, 0, NULL);
  }
  if (argc >= 4 && strcmp(argv[1], "run") == 0 && strcmp(argv[3], "--") == 0) {
    return run_file(argv[2], "main", NULL, 0, argc - 4,
                    (const char *const *)&argv[4]);
  }
  if (argc >= 4 && strcmp(argv[1], "run") == 0) {
    const size_t arg_count = (size_t)(argc - 4);
    if (arg_count > 16u) {
      fputs("anlangc: too many run arguments\n", stderr);
      return 2;
    }
    anl_eval_arg parsed[16];
    for (size_t i = 0; i < arg_count; ++i) {
      if (!parse_cli_arg(argv[4 + i], &parsed[i])) {
        fprintf(stderr, "anlangc: invalid argument '%s'\n", argv[4 + i]);
        return 2;
      }
    }
    return run_file(argv[2], argv[3], parsed, arg_count, 0, NULL);
  }
  if (argc == 5 && strcmp(argv[1], "ffi-check") == 0) {
    return ffi_check_files(argv[2], argv[3], argv[4], NULL, false);
  }
  if (argc == 6 && strcmp(argv[1], "ffi-check") == 0) {
    return ffi_check_files(argv[2], argv[3], argv[4], argv[5], false);
  }
  if (argc == 5 && strcmp(argv[1], "ffi-run") == 0) {
    return ffi_check_files(argv[2], argv[3], argv[4], NULL, true);
  }
  if (argc == 6 && strcmp(argv[1], "ffi-run") == 0) {
    return ffi_check_files(argv[2], argv[3], argv[4], argv[5], true);
  }
  print_usage(stderr);
  return 2;
}
