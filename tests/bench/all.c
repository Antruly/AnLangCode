#include <stdio.h>
#include <stdint.h>
#include <string.h>

static uint64_t fib(uint32_t n) {
  return n < 2 ? n : fib(n - 1) + fib(n - 2);
}
static uint32_t gcd_u32(uint32_t a, uint32_t b) {
  while (b != 0) { uint32_t r = a % b; a = b; b = r; }
  return a;
}
static uint64_t array_sum(const uint32_t *s, uint64_t n) {
  uint64_t total = 0;
  for (uint64_t i = 0; i < n; ++i) total += s[i];
  return total;
}
static uint64_t index_of(const char *s, const char *needle) {
  const char *p = strstr(s, needle);
  return p ? (uint64_t)(p - s) : UINT64_MAX;
}
static uint64_t str_once(void) {
  const char *s = "alpha,beta,gamma";
  const char *parts[4]; size_t lens[4]; int n = 0; const char *p = s;
  for (const char *q = s;; ++q) {
    if (*q == ',' || *q == 0) {
      parts[n] = p; lens[n] = (size_t)(q - p); n++;
      if (*q == 0) break;
      p = q + 1;
    }
  }
  char joined[64]; size_t j = 0;
  for (int i = 0; i < n; ++i) {
    if (i) joined[j++] = '-';
    memcpy(joined + j, parts[i], lens[i]); j += lens[i];
  }
  char replaced[64]; size_t r = 0;
  for (size_t i = 0; i < j; ++i) replaced[r++] = joined[i] == '-' ? ':' : joined[i];
  return (uint64_t)r;
}
static uint64_t arr_once(void) {
  uint32_t src[4] = {1,2,3,4}, dst[4] = {0,0,0,0};
  uint64_t total = 0;
  for (int i = 0; i < 4; ++i) { dst[i] = src[i]; total += dst[i]; }
  for (int i = 0; i < 4; ++i) { dst[i] = 5; total += dst[i]; }
  return total;
}
int main(void) {
  uint64_t s1 = 0;
  for (uint64_t i = 0; i < 20000000ULL; ++i) s1 += i;
  printf("%llu\n", (unsigned long long)s1);
  uint32_t arr[8] = {1,2,3,4,5,6,7,8};
  uint64_t s2 = 0;
  for (uint64_t i = 0; i < 200000ULL; ++i) s2 += array_sum(arr, 8);
  printf("%llu\n", (unsigned long long)s2);
  const char *text = "the quick brown fox jumps over the lazy dog";
  uint64_t s3 = 0;
  for (uint64_t i = 0; i < 200000ULL; ++i) s3 += index_of(text, "lazy");
  printf("%llu\n", (unsigned long long)s3);
  uint32_t s4 = 0;
  for (uint32_t i = 0; i < 300000U; ++i) s4 += gcd_u32(143U + i, 750U);
  printf("%u\n", s4);
  printf("%llu\n", (unsigned long long)fib(28));
    uint64_t s5 = 0;
  for (uint64_t i = 0; i < 10000ULL; ++i) s5 += str_once();
  printf("%llu\n", (unsigned long long)s5);
  uint64_t s6 = 0;
  for (uint64_t i = 0; i < 10000ULL; ++i) s6 += arr_once();
  printf("%llu\n", (unsigned long long)s6);
  return 0;
}
