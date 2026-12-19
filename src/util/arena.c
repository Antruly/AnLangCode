#include "anlangc/arena.h"
#include "anlangc/checked.h"

#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#define ANL_ARENA_DEFAULT_BLOCK_SIZE ((size_t)4096)

struct anl_arena_block {
  anl_arena_block *next;
  size_t capacity;
  size_t used;
  max_align_t data[];
};

static anl_arena_block *anl_arena_block_new(size_t capacity) {
  const size_t header_size = offsetof(anl_arena_block, data);
  size_t total = 0;
  if (!anl_size_add(header_size, capacity, &total)) {
    return NULL;
  }
  anl_arena_block *block = (anl_arena_block *)malloc(total);
  if (block == NULL) {
    return NULL;
  }
  block->next = NULL;
  block->capacity = capacity;
  block->used = 0;
  return block;
}

void anl_arena_init(anl_arena *arena, size_t block_size) {
  if (arena == NULL) {
    return;
  }
  arena->head = NULL;
  arena->block_size = block_size == 0 ? ANL_ARENA_DEFAULT_BLOCK_SIZE : block_size;
}

void anl_arena_destroy(anl_arena *arena) {
  if (arena == NULL) {
    return;
  }
  anl_arena_block *block = arena->head;
  while (block != NULL) {
    anl_arena_block *next = block->next;
    free(block);
    block = next;
  }
  arena->head = NULL;
}

void *anl_arena_alloc(anl_arena *arena, size_t size, size_t alignment) {
  if (arena == NULL || !anl_is_power_of_two(alignment) ||
      alignment > _Alignof(max_align_t)) {
    return NULL;
  }
  if (size == 0) {
    size = 1;
  }

  for (anl_arena_block *block = arena->head; block != NULL; block = block->next) {
    size_t aligned = 0;
    size_t end = 0;
    if (!anl_size_align_up(block->used, alignment, &aligned) ||
        !anl_size_add(aligned, size, &end)) {
      continue;
    }
    if (end <= block->capacity) {
      block->used = end;
      unsigned char *base = (unsigned char *)block->data;
      return base + aligned;
    }
  }

  size_t capacity = size > arena->block_size ? size : arena->block_size;
  anl_arena_block *block = anl_arena_block_new(capacity);
  if (block == NULL) {
    return NULL;
  }
  block->next = arena->head;
  arena->head = block;
  block->used = size;
  return (void *)block->data;
}

char *anl_arena_strndup(anl_arena *arena, const char *text, size_t length) {
  if (arena == NULL || text == NULL) {
    return NULL;
  }
  size_t bytes = 0;
  if (!anl_size_add(length, 1, &bytes)) {
    return NULL;
  }
  char *copy = (char *)anl_arena_alloc(arena, bytes, 1);
  if (copy == NULL) {
    return NULL;
  }
  if (length > 0) {
    memcpy(copy, text, length);
  }
  copy[length] = '\0';
  return copy;
}
