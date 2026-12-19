#ifndef ANLANG_CHECKED_H
#define ANLANG_CHECKED_H

#include <stdbool.h>
#include <stddef.h>

/* All arithmetic helpers return false on overflow or invalid input. */
bool anl_size_add(size_t a, size_t b, size_t *out);
bool anl_size_mul(size_t a, size_t b, size_t *out);
bool anl_is_power_of_two(size_t value);
bool anl_size_align_up(size_t value, size_t alignment, size_t *out);

#endif
