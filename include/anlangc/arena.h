#ifndef ANLANG_ARENA_H
#define ANLANG_ARENA_H

#include <stddef.h>

typedef struct uv_arena_block uv_arena_block;

typedef struct uv_arena {
  uv_arena_block *head;
  size_t block_size;
} uv_arena;

/*
 * The arena owns all blocks until uv_arena_destroy. Allocations have a lifetime
 * equal to the arena; individual allocations are never freed.
 *
 * block_size is the default block capacity; zero selects the built-in default.
 * A request larger than block_size gets a dedicated block.
 */
void uv_arena_init(uv_arena *arena, size_t block_size);
void uv_arena_destroy(uv_arena *arena);

/*
 * alignment must be a power of two and no greater than alignof(max_align_t).
 * Returns NULL when arguments are invalid or allocation fails.
 * A zero size is treated as one byte.
 */
void *uv_arena_alloc(uv_arena *arena, size_t size, size_t alignment);
char *uv_arena_strndup(uv_arena *arena, const char *text, size_t length);

#endif
