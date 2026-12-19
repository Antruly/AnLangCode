#include "anlangc/checked.h"

#include <stdint.h>

bool anl_size_add(size_t a, size_t b, size_t *out) {
  if (out == NULL) {
    return false;
  }
  if (a > SIZE_MAX - b) {
    return false;
  }
  *out = a + b;
  return true;
}

bool anl_size_mul(size_t a, size_t b, size_t *out) {
  if (out == NULL) {
    return false;
  }
  if (a != 0 && b > SIZE_MAX / a) {
    return false;
  }
  *out = a * b;
  return true;
}

bool anl_is_power_of_two(size_t value) {
  return value != 0 && (value & (value - 1)) == 0;
}

bool anl_size_align_up(size_t value, size_t alignment, size_t *out) {
  if (out == NULL || !anl_is_power_of_two(alignment)) {
    return false;
  }
  size_t sum = 0;
  if (!anl_size_add(value, alignment - 1, &sum)) {
    return false;
  }
  *out = sum & ~(alignment - 1);
  return true;
}
