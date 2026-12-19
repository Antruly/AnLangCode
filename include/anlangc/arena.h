#ifndef ANLANG_ARENA_H
#define ANLANG_ARENA_H

#include <stddef.h>

typedef struct anl_arena_block anl_arena_block;

typedef struct anl_arena {
  anl_arena_block *head;
  size_t block_size;
} anl_arena;

/*
 * The arena owns all blocks until anl_arena_destroy. Allocations have a lifetime
 * equal to the arena; individual allocations are never freed.
 *
 * block_size is the default block capacity; zero selects the built-in default.
 * A request larger than block_size gets a dedicated block.
 */
void anl_arena_init(anl_arena *arena, size_t block_size);
void anl_arena_destroy(anl_arena *arena);

/*
 * alignment must be a power of two and no greater than alignof(max_align_t).
 * Returns NULL when arguments are invalid or allocation fails.
 * A zero size is treated as one byte.
 */
void *anl_arena_alloc(anl_arena *arena, size_t size, size_t alignment);
char *anl_arena_strndup(anl_arena *arena, const char *text, size_t length);

#endif
