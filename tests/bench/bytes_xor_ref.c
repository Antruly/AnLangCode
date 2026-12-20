/* C reference microbenchmark for bytes.xor_pattern (4-byte pattern).
 * Build: clang -O3 -march=native tests/bench/bytes_xor_ref.c -o /tmp/bytes_xor_ref
 * Prints total ns, ns/iter and GB/s for the 4-byte pattern XOR loop using a
 * u32-chunk loop (auto-vectorized by clang) and the literal byte loop. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static uint64_t now_ns(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

__attribute__((noinline))
static void xor4_u32(uint8_t *restrict b, size_t n, uint32_t k32) {
  for (size_t i = 0; i + 4 <= n; i += 4) {
    uint32_t v;
    memcpy(&v, b + i, 4);
    v ^= k32;
    memcpy(b + i, &v, 4);
  }
}

__attribute__((noinline))
static void xor4_byte(uint8_t *restrict b, size_t n, const uint8_t *restrict k) {
  for (size_t i = 0; i < n; i++) b[i] ^= k[i & 3];
}

int main(void) {
  static const uint8_t k[4] = {'W', 'X', 'Y', 'Z'};
  uint32_t k32;
  memcpy(&k32, k, 4);
  const size_t sizes[3] = {1024, 65536, 1048576};
  const uint64_t iters[3] = {2000000, 50000, 2000};
  const char *labels[3] = {"1k", "64k", "1m"};
  for (int s = 0; s < 3; s++) {
    size_t n = sizes[s];
    uint8_t *b = malloc(n);
    if (!b) return 1;
    memset(b, 0x5a, n);
    for (int mode = 0; mode < 2; mode++) {
      uint64_t t0 = now_ns();
      for (uint64_t i = 0; i < iters[s]; i++) {
        if (mode == 0) xor4_u32(b, n, k32);
        else xor4_byte(b, n, k);
      }
      uint64_t t1 = now_ns();
      uint64_t dt = t1 - t0;
      uint64_t ns = dt / iters[s];
      double gbps = ns ? (double)n / (double)ns : 0.0;
      printf("%s %s %llu %llu %.2f %u\n", mode == 0 ? "c-u32" : "c-byte",
             labels[s], (unsigned long long)dt, (unsigned long long)ns,
             gbps, (unsigned)b[0]);
    }
    free(b);
  }
  return 0;
}
