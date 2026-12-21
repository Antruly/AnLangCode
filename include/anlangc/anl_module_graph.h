#ifndef ANLANG_ANL_MODULE_GRAPH_H
#define ANLANG_ANL_MODULE_GRAPH_H

#include "anlangc/buf.h"
#include "anlangc/sexpr.h"
#include "anlangc/status.h"

#include <stdbool.h>
#include <stddef.h>

typedef struct anl_module_graph_session anl_module_graph_session;

typedef struct anl_module_graph_origin {
  size_t out_start;
  size_t out_end;
  size_t line;
  size_t col;
  char *file;
} anl_module_graph_origin;

typedef struct anl_module_graph_query {
  const char *module_id;
  const char *module_path;
  const char *source_hash;
  const char *interface_hash;
  const char *imports_desc;
  size_t imports_desc_len;
  const char *const *dep_ids;
  const char *const *dep_keys;
  size_t dep_count;
  bool is_root;
  char key[65];
} anl_module_graph_query;

/* Create/destroy a persistent module-graph session for one build output.
   The session caches per-module compiled fragments under the module-graph
   cache directory (ANLANG_MODULE_GRAPH_DIR, XDG_CACHE_HOME, HOME or TMPDIR)
   and loads the previous dependency graph manifest when present. */
anl_module_graph_session *anl_module_graph_session_new(
    const char *entry_path, const char *output_path);
void anl_module_graph_session_free(anl_module_graph_session *session);

/* Active session consulted by the import expander. NULL disables caching. */
void anl_module_graph_set_active(anl_module_graph_session *session);
anl_module_graph_session *anl_module_graph_active(void);

/* Compute deterministic source and stable public-interface hashes from a
   parsed (anl 1 ...) module AST. */
void anl_module_graph_compute_hashes(const anl_sexpr *root,
                                     const char *module_id,
                                     size_t module_id_len,
                                     char source_hash[65],
                                     char interface_hash[65]);

/* Look up a module artifact. On a hit, fragment_out receives the cached
   compiled declaration fragment and origins_out/origin_count_out receive
   caller-owned origin records (free with anl_module_graph_origins_free).
   query->key is filled with the computed content/dependency key. */
bool anl_module_graph_begin_module(
    anl_module_graph_session *session, anl_module_graph_query *query,
    anl_buf *fragment_out, anl_module_graph_origin **origins_out,
    size_t *origin_count_out, bool *hit_out);

/* Persist the freshly compiled module fragment artifact. */
bool anl_module_graph_end_module(
    anl_module_graph_session *session, const anl_module_graph_query *query,
    const char *fragment, size_t fragment_len,
    const anl_module_graph_origin *origins, size_t origin_count);

void anl_module_graph_origins_free(anl_module_graph_origin *origins,
                                   size_t count);

/* Persist the deterministic dependency-graph manifest for the build. */
bool anl_module_graph_commit(anl_module_graph_session *session);

/* Emit the rebuild decision report. json_path may be NULL ("-" writes JSON to
   stdout); log_lines prints human-readable lines to stderr. */
int anl_module_graph_write_report(anl_module_graph_session *session,
                                  const char *json_path, bool log_lines);

#endif
