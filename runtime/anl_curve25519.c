#include "anl_curve25519.h"

#include <stdint.h>
#include <string.h>

#include "mbedtls/sha512.h"

/* Field elements are 5 little-endian limbs of 51 bits (radix 2^51), value
   sum(limb[i] * 2^(51*i)) mod p with p = 2^255 - 19.  Operations use
   fixed-loop carry propagation and constant-time conditional swaps, so the
   scalar multiplication path has no secret-dependent branches. */

typedef uint64_t fe[5];
#define FE_MASK ((UINT64_C(1) << 51) - 1)

static const unsigned char ED_D_BYTES[32] = {
  0xa3, 0x78, 0x59, 0x13, 0xca, 0x4d, 0xeb, 0x75,
  0xab, 0xd8, 0x41, 0x41, 0x4d, 0x0a, 0x70, 0x00,
  0x98, 0xe8, 0x79, 0x77, 0x79, 0x40, 0xc7, 0x8c,
  0x73, 0xfe, 0x6f, 0x2b, 0xee, 0x6c, 0x03, 0x52
};

static const unsigned char ED_SQRTM1_BYTES[32] = {
  0xb0, 0xa0, 0x0e, 0x4a, 0x27, 0x1b, 0xee, 0xc4,
  0x78, 0xe4, 0x2f, 0xad, 0x06, 0x18, 0x43, 0x2f,
  0xa7, 0xd7, 0xfb, 0x3d, 0x99, 0x00, 0x4d, 0x2b,
  0x0b, 0xdf, 0xc1, 0x4f, 0x80, 0x24, 0x83, 0x2b
};

static const unsigned char ED_BASE_BYTES[32] = {
  0x58, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66,
  0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66,
  0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66,
  0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66
};

static const unsigned char ED_P_BYTES[32] = {
  0xed, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f
};

/* p - 2, (p + 3) / 8 little-endian for generic fixed-exponent powers. */
static const unsigned char EXP_INV[32] = {
  0xeb, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f
};
static const unsigned char EXP_SQRT[32] = {
  0xfe, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
  0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x0f
};

static void anl_cv_zero(void *p, size_t n) {
  volatile unsigned char *v = (volatile unsigned char *)p;
  while (n > 0) {
    *v++ = 0;
    --n;
  }
}

static void fe_carry(fe h) {
  for (int pass = 0; pass < 2; ++pass) {
    uint64_t c = 0;
    for (int i = 0; i < 5; ++i) {
      uint64_t t = h[i] + c;
      h[i] = t & FE_MASK;
      c = t >> 51;
    }
    h[0] += c * 19u;
  }
}

static void fe_0(fe h) { memset(h, 0, sizeof(fe)); }
static void fe_1(fe h) { fe_0(h); h[0] = 1; }
static void fe_copy(fe h, const fe f) { memcpy(h, f, sizeof(fe)); }

static void fe_frombytes(fe h, const unsigned char s[32]) {
  uint64_t u0 = (uint64_t)s[0] | ((uint64_t)s[1] << 8) |
                ((uint64_t)s[2] << 16) | ((uint64_t)s[3] << 24) |
                ((uint64_t)s[4] << 32) | ((uint64_t)s[5] << 40) |
                ((uint64_t)s[6] << 48) | ((uint64_t)s[7] << 56);
  uint64_t u1 = (uint64_t)s[8] | ((uint64_t)s[9] << 8) |
                ((uint64_t)s[10] << 16) | ((uint64_t)s[11] << 24) |
                ((uint64_t)s[12] << 32) | ((uint64_t)s[13] << 40) |
                ((uint64_t)s[14] << 48) | ((uint64_t)s[15] << 56);
  uint64_t u2 = (uint64_t)s[16] | ((uint64_t)s[17] << 8) |
                ((uint64_t)s[18] << 16) | ((uint64_t)s[19] << 24) |
                ((uint64_t)s[20] << 32) | ((uint64_t)s[21] << 40) |
                ((uint64_t)s[22] << 48) | ((uint64_t)s[23] << 56);
  uint64_t u3 = (uint64_t)s[24] | ((uint64_t)s[25] << 8) |
                ((uint64_t)s[26] << 16) | ((uint64_t)s[27] << 24) |
                ((uint64_t)s[28] << 32) | ((uint64_t)s[29] << 40) |
                ((uint64_t)s[30] << 48) | ((uint64_t)s[31] << 56);
  h[0] = u0 & FE_MASK;
  h[1] = ((u0 >> 51) | (u1 << 13)) & FE_MASK;
  h[2] = ((u1 >> 38) | (u2 << 26)) & FE_MASK;
  h[3] = ((u2 >> 25) | (u3 << 39)) & FE_MASK;
  h[4] = (u3 >> 12) & FE_MASK;
}

static void fe_reduce_full(uint64_t h[5]) {
  for (;;) {
    uint64_t c = 0;
    for (int i = 0; i < 5; ++i) {
      uint64_t t = h[i] + c;
      h[i] = t & FE_MASK;
      c = t >> 51;
    }
    h[0] += c * 19u;
    if (h[0] <= FE_MASK && h[1] <= FE_MASK && h[2] <= FE_MASK &&
        h[3] <= FE_MASK && h[4] <= FE_MASK) {
      return;
    }
  }
}

static void fe_tobytes(unsigned char out[32], const fe f) {
  uint64_t h[5];
  memcpy(h, f, sizeof(h));
  fe_reduce_full(h);
  /* q = 1 iff h >= p (h + 19 overflows bit 255). */
  uint64_t q = (h[0] + 19u) >> 51;
  q = (h[1] + q) >> 51;
  q = (h[2] + q) >> 51;
  q = (h[3] + q) >> 51;
  q = (h[4] + q) >> 51;
  h[0] += 19u * q;
  uint64_t c = 0;
  for (int i = 0; i < 5; ++i) {
    uint64_t t = h[i] + c;
    h[i] = t & FE_MASK;
    c = t >> 51;
  }
  (void)c; /* drop 2^255 when q == 1 */
  __uint128_t lo = (__uint128_t)h[0] | ((__uint128_t)h[1] << 51) |
                   ((__uint128_t)h[2] << 102);
  uint64_t lo0 = (uint64_t)lo;
  uint64_t lo1 = (uint64_t)(lo >> 64);
  for (int i = 0; i < 8; ++i) {
    out[i] = (unsigned char)(lo0 >> (8 * i));
    out[8 + i] = (unsigned char)(lo1 >> (8 * i));
  }
  __uint128_t hi = ((__uint128_t)h[2] >> 26) |
                   ((__uint128_t)h[3] << 25) |
                   ((__uint128_t)h[4] << 76);
  uint64_t hi0 = (uint64_t)hi;
  uint64_t hi1 = (uint64_t)(hi >> 64);
  for (int i = 0; i < 8; ++i) {
    out[16 + i] = (unsigned char)(hi0 >> (8 * i));
    out[24 + i] = (unsigned char)(hi1 >> (8 * i));
  }
}

static void fe_add(fe h, const fe f, const fe g) {
  for (int i = 0; i < 5; ++i) h[i] = f[i] + g[i];
  fe_carry(h);
}

static void fe_sub(fe h, const fe f, const fe g) {
  const uint64_t twop0 = 2u * ((UINT64_C(1) << 51) - 19u);
  const uint64_t twop1 = 2u * ((UINT64_C(1) << 51) - 1u);
  h[0] = f[0] + twop0 - g[0];
  h[1] = f[1] + twop1 - g[1];
  h[2] = f[2] + twop1 - g[2];
  h[3] = f[3] + twop1 - g[3];
  h[4] = f[4] + twop1 - g[4];
  fe_carry(h);
}

static void fe_mul(fe h, const fe f, const fe g) {
  uint64_t f0 = f[0], f1 = f[1], f2 = f[2], f3 = f[3], f4 = f[4];
  uint64_t g0 = g[0], g1 = g[1], g2 = g[2], g3 = g[3], g4 = g[4];
  __uint128_t t0 = (__uint128_t)f0 * g0 +
                   19u * ((__uint128_t)f1 * g4 + (__uint128_t)f2 * g3 +
                          (__uint128_t)f3 * g2 + (__uint128_t)f4 * g1);
  __uint128_t t1 = (__uint128_t)f0 * g1 + (__uint128_t)f1 * g0 +
                   19u * ((__uint128_t)f2 * g4 + (__uint128_t)f3 * g3 +
                          (__uint128_t)f4 * g2);
  __uint128_t t2 = (__uint128_t)f0 * g2 + (__uint128_t)f1 * g1 +
                   (__uint128_t)f2 * g0 +
                   19u * ((__uint128_t)f3 * g4 + (__uint128_t)f4 * g3);
  __uint128_t t3 = (__uint128_t)f0 * g3 + (__uint128_t)f1 * g2 +
                   (__uint128_t)f2 * g1 + (__uint128_t)f3 * g0 +
                   19u * (__uint128_t)f4 * g4;
  __uint128_t t4 = (__uint128_t)f0 * g4 + (__uint128_t)f1 * g3 +
                   (__uint128_t)f2 * g2 + (__uint128_t)f3 * g1 +
                   (__uint128_t)f4 * g0;
  uint64_t r[5];
  __uint128_t c = t0 >> 51;
  r[0] = (uint64_t)t0 & FE_MASK;
  t1 += c; c = t1 >> 51; r[1] = (uint64_t)t1 & FE_MASK;
  t2 += c; c = t2 >> 51; r[2] = (uint64_t)t2 & FE_MASK;
  t3 += c; c = t3 >> 51; r[3] = (uint64_t)t3 & FE_MASK;
  t4 += c; c = t4 >> 51; r[4] = (uint64_t)t4 & FE_MASK;
  r[0] += (uint64_t)c * 19u;
  for (int i = 0; i < 5; ++i) h[i] = r[i];
  fe_carry(h);
}

static void fe_sq(fe h, const fe f) { fe_mul(h, f, f); }

static void fe_mul_small(fe h, const fe f, uint64_t s) {
  __uint128_t t0 = (__uint128_t)f[0] * s;
  __uint128_t t1 = (__uint128_t)f[1] * s;
  __uint128_t t2 = (__uint128_t)f[2] * s;
  __uint128_t t3 = (__uint128_t)f[3] * s;
  __uint128_t t4 = (__uint128_t)f[4] * s;
  uint64_t r[5];
  __uint128_t c = t0 >> 51;
  r[0] = (uint64_t)t0 & FE_MASK;
  t1 += c; c = t1 >> 51; r[1] = (uint64_t)t1 & FE_MASK;
  t2 += c; c = t2 >> 51; r[2] = (uint64_t)t2 & FE_MASK;
  t3 += c; c = t3 >> 51; r[3] = (uint64_t)t3 & FE_MASK;
  t4 += c; c = t4 >> 51; r[4] = (uint64_t)t4 & FE_MASK;
  r[0] += (uint64_t)c * 19u;
  for (int i = 0; i < 5; ++i) h[i] = r[i];
  fe_carry(h);
}

static void fe_pow(fe out, const fe a, const unsigned char exp_le[32]) {
  fe r, base, tmp;
  fe_1(r);
  fe_copy(base, a);
  for (int i = 255; i >= 0; --i) {
    fe_sq(r, r);
    if (((exp_le[i >> 3] >> (i & 7)) & 1u) != 0) {
      fe_mul(tmp, r, base);
      fe_copy(r, tmp);
    }
  }
  fe_copy(out, r);
}

static void fe_inv(fe out, const fe a) { fe_pow(out, a, EXP_INV); }

static int fe_iszero(const fe f) {
  unsigned char b[32];
  fe_tobytes(b, f);
  unsigned char acc = 0;
  for (int i = 0; i < 32; ++i) acc |= b[i];
  return acc == 0;
}

static int fe_equal(const fe a, const fe b) {
  fe t;
  fe_sub(t, a, b);
  return fe_iszero(t);
}

static int fe_isnegative(const fe f) {
  unsigned char b[32];
  fe_tobytes(b, f);
  return (int)(b[0] & 1u);
}

static void fe_neg(fe h, const fe f) {
  fe z;
  fe_0(z);
  fe_sub(h, z, f);
}

static void fe_cswap(fe f, fe g, unsigned b) {
  uint64_t mask = 0u - (uint64_t)(b & 1u);
  for (int i = 0; i < 5; ++i) {
    uint64_t x = (f[i] ^ g[i]) & mask;
    f[i] ^= x;
    g[i] ^= x;
  }
}

/* ------------------------------------------------------------------ */
/* Ed25519 group arithmetic (extended twisted Edwards coordinates).    */
/* ------------------------------------------------------------------ */

typedef struct {
  fe X, Y, Z, T;
} anl_ge;

static void ge_identity(anl_ge *p) {
  fe_0(p->X);
  fe_1(p->Y);
  fe_1(p->Z);
  fe_0(p->T);
}

static void ge_add(anl_ge *r, const anl_ge *p, const anl_ge *q, const fe d) {
  fe yx1, yx2, a, b, c, dv, e, f, g, h, t;
  fe_sub(yx1, p->Y, p->X);
  fe_sub(yx2, q->Y, q->X);
  fe_mul(a, yx1, yx2);
  fe_add(yx1, p->Y, p->X);
  fe_add(yx2, q->Y, q->X);
  fe_mul(b, yx1, yx2);
  fe_mul(t, p->T, q->T);
  fe_mul_small(t, t, 2u);
  fe_mul(c, t, d);
  fe_mul(t, p->Z, q->Z);
  fe_add(dv, t, t);
  fe_sub(e, b, a);
  fe_sub(f, dv, c);
  fe_add(g, dv, c);
  fe_add(h, b, a);
  fe tmp;
  fe_mul(tmp, e, f);
  fe_copy(r->X, tmp);
  fe_mul(tmp, g, h);
  fe_copy(r->Y, tmp);
  fe_mul(tmp, e, h);
  fe_copy(r->T, tmp);
  fe_mul(tmp, f, g);
  fe_copy(r->Z, tmp);
}

static int ge_frombytes(anl_ge *p, const unsigned char s[32], const fe d) {
  unsigned char yb[32];
  memcpy(yb, s, 32);
  unsigned sign = (unsigned)(yb[31] >> 7);
  yb[31] &= 0x7fu;
  int cmp = 0;
  for (int i = 31; i >= 0; --i) {
    if (yb[i] < ED_P_BYTES[i]) { cmp = -1; break; }
    if (yb[i] > ED_P_BYTES[i]) { cmp = 1; break; }
  }
  if (cmp >= 0) return 0; /* y must be canonical (< p) */
  fe y, one, y2, u, v, t, vinv, r, x, x2;
  fe_1(one);
  fe_frombytes(y, yb);
  fe_sq(y2, y);
  fe_sub(u, y2, one);
  fe_mul(t, y2, d);
  fe_add(v, t, one);
  fe_inv(vinv, v);
  fe_mul(r, u, vinv);
  fe_pow(x, r, EXP_SQRT);
  fe_sq(x2, x);
  if (!fe_equal(x2, r)) {
    fe sqrtm1;
    fe_frombytes(sqrtm1, ED_SQRTM1_BYTES);
    fe_mul(x, x, sqrtm1);
    fe_sq(x2, x);
    if (!fe_equal(x2, r)) return 0;
  }
  if ((unsigned)fe_isnegative(x) != sign) fe_neg(x, x);
  if ((unsigned)fe_isnegative(x) != sign) return 0;
  fe_copy(p->X, x);
  fe_copy(p->Y, y);
  fe_1(p->Z);
  fe_mul(p->T, x, y);
  return 1;
}

static void ge_tobytes(unsigned char out[32], const anl_ge *p) {
  fe zinv, x, y;
  fe_inv(zinv, p->Z);
  fe_mul(x, p->X, zinv);
  fe_mul(y, p->Y, zinv);
  fe_tobytes(out, y);
  out[31] |= (unsigned char)(fe_isnegative(x) << 7);
}

static void ge_select(anl_ge *r, const anl_ge *a, const anl_ge *b, unsigned bit) {
  uint64_t mask = 0u - (uint64_t)(bit & 1u);
  for (int i = 0; i < 5; ++i) {
    r->X[i] = (a->X[i] & ~mask) | (b->X[i] & mask);
    r->Y[i] = (a->Y[i] & ~mask) | (b->Y[i] & mask);
    r->Z[i] = (a->Z[i] & ~mask) | (b->Z[i] & mask);
    r->T[i] = (a->T[i] & ~mask) | (b->T[i] & mask);
  }
}

static void ge_scalarmult(anl_ge *r, const unsigned char scalar[32],
                          const anl_ge *p, const fe d) {
  anl_ge acc, dbl, add;
  ge_identity(&acc);
  for (int i = 255; i >= 0; --i) {
    ge_add(&dbl, &acc, &acc, d);
    ge_add(&add, &dbl, p, d);
    unsigned bit = (unsigned)((scalar[i >> 3] >> (i & 7)) & 1u);
    ge_select(&acc, &dbl, &add, bit);
  }
  *r = acc;
}

static void ed_get_d(fe d) { fe_frombytes(d, ED_D_BYTES); }

static int ed_basepoint(anl_ge *b, const fe d) {
  return ge_frombytes(b, ED_BASE_BYTES, d);
}

/* ------------------------------------------------------------------ */
/* Scalar arithmetic modulo L.                                         */
/* ------------------------------------------------------------------ */

typedef struct { uint64_t l[4]; } anl_sc;

static const anl_sc SC_L = {{
  0x5812631a5cf5d3edULL, 0x14def9dea2f79cd6ULL,
  0x0000000000000000ULL, 0x1000000000000000ULL
}};

static void sc_load_le(uint64_t out[4], const unsigned char in[32]) {
  for (int i = 0; i < 4; ++i) {
    out[i] = (uint64_t)in[i * 8] | ((uint64_t)in[i * 8 + 1] << 8) |
             ((uint64_t)in[i * 8 + 2] << 16) | ((uint64_t)in[i * 8 + 3] << 24) |
             ((uint64_t)in[i * 8 + 4] << 32) | ((uint64_t)in[i * 8 + 5] << 40) |
             ((uint64_t)in[i * 8 + 6] << 48) | ((uint64_t)in[i * 8 + 7] << 56);
  }
}

static void sc_store_le(unsigned char out[32], const uint64_t in[4]) {
  for (int i = 0; i < 4; ++i) {
    uint64_t v = in[i];
    for (int j = 0; j < 8; ++j) out[i * 8 + j] = (unsigned char)(v >> (8 * j));
  }
}

static void sc_reduce64(const unsigned char in[64], unsigned char out[32]) {
  uint64_t a[4] = {0, 0, 0, 0};
  for (int i = 511; i >= 0; --i) {
    uint64_t bit = (uint64_t)((in[i >> 3] >> (i & 7)) & 1u);
    uint64_t c = bit;
    for (int j = 0; j < 4; ++j) {
      uint64_t nc = a[j] >> 63;
      a[j] = (a[j] << 1) | c;
      c = nc;
    }
    uint64_t s[4];
    uint64_t borrow = 0;
    for (int j = 0; j < 4; ++j) {
      uint64_t tmp = a[j] - SC_L.l[j];
      uint64_t b1 = a[j] < SC_L.l[j];
      uint64_t res = tmp - borrow;
      uint64_t b2 = tmp < borrow;
      s[j] = res;
      borrow = b1 | b2;
    }
    uint64_t keep = 0u - (borrow ^ 1u);
    for (int j = 0; j < 4; ++j) {
      a[j] = (s[j] & keep) | (a[j] & ~keep);
    }
  }
  sc_store_le(out, a);
}

static int sc_is_canonical(const unsigned char in[32]) {
  uint64_t a[4];
  sc_load_le(a, in);
  uint64_t borrow = 0;
  for (int j = 0; j < 4; ++j) {
    uint64_t tmp = a[j] - SC_L.l[j];
    uint64_t b1 = a[j] < SC_L.l[j];
    uint64_t res = tmp - borrow;
    uint64_t b2 = tmp < borrow;
    (void)res;
    borrow = b1 | b2;
  }
  return borrow != 0; /* borrow means a < L */
}

static void sc_muladd(unsigned char out[32], const unsigned char k[32],
                      const unsigned char a[32], const unsigned char r[32]) {
  uint64_t kk[4], aa[4], rr[4];
  sc_load_le(kk, k);
  sc_load_le(aa, a);
  sc_load_le(rr, r);
  uint64_t prod[8] = {0, 0, 0, 0, 0, 0, 0, 0};
  for (int i = 0; i < 4; ++i) {
    __uint128_t carry = 0;
    for (int j = 0; j < 4; ++j) {
      __uint128_t cur = (__uint128_t)kk[i] * aa[j] + prod[i + j] + carry;
      prod[i + j] = (uint64_t)cur;
      carry = cur >> 64;
    }
    for (int idx = i + 4; idx < 8; ++idx) {
      __uint128_t cur = (__uint128_t)prod[idx] + carry;
      prod[idx] = (uint64_t)cur;
      carry = cur >> 64;
    }
  }
  uint64_t carry = 0;
  for (int j = 0; j < 4; ++j) {
    __uint128_t cur = (__uint128_t)prod[j] + rr[j] + carry;
    prod[j] = (uint64_t)cur;
    carry = (uint64_t)(cur >> 64);
  }
  for (int j = 4; j < 8; ++j) {
    __uint128_t cur = (__uint128_t)prod[j] + carry;
    prod[j] = (uint64_t)cur;
    carry = (uint64_t)(cur >> 64);
  }
  unsigned char in[64];
  for (int i = 0; i < 8; ++i) {
    uint64_t v = prod[i];
    for (int j = 0; j < 8; ++j) in[i * 8 + j] = (unsigned char)(v >> (8 * j));
  }
  sc_reduce64(in, out);
  anl_cv_zero(in, sizeof(in));
  anl_cv_zero(prod, sizeof(prod));
}

/* ------------------------------------------------------------------ */
/* Ed25519 public API.                                                 */
/* ------------------------------------------------------------------ */

int anl_curve25519_ed25519_public(const unsigned char seed[32], unsigned char pk[32]) {
  if (!seed || !pk) return 0;
  unsigned char h[64];
  if (mbedtls_sha512_ret(seed, 32, h, 0) != 0) return 0;
  unsigned char a[32];
  memcpy(a, h, 32);
  a[0] &= 248u;
  a[31] &= 127u;
  a[31] |= 64u;
  fe d;
  ed_get_d(d);
  anl_ge b, A;
  int ok = ed_basepoint(&b, d);
  if (ok) {
    ge_scalarmult(&A, a, &b, d);
    ge_tobytes(pk, &A);
  }
  anl_cv_zero(h, sizeof(h));
  anl_cv_zero(a, sizeof(a));
  return ok;
}

int anl_curve25519_ed25519_sign(const unsigned char seed[32], const unsigned char pk[32],
                                const unsigned char *msg, int64_t msglen,
                                unsigned char sig[64]) {
  if (!seed || !pk || !sig || msglen < 0 || (msglen > 0 && !msg)) return 0;
  unsigned char h[64];
  if (mbedtls_sha512_ret(seed, 32, h, 0) != 0) return 0;
  unsigned char a[32];
  memcpy(a, h, 32);
  a[0] &= 248u;
  a[31] &= 127u;
  a[31] |= 64u;

  mbedtls_sha512_context ctx;
  unsigned char digest[64];
  mbedtls_sha512_init(&ctx);
  mbedtls_sha512_starts(&ctx, 0);
  mbedtls_sha512_update(&ctx, h + 32, 32);
  if (msglen > 0) mbedtls_sha512_update(&ctx, msg, (size_t)msglen);
  mbedtls_sha512_finish(&ctx, digest);
  mbedtls_sha512_free(&ctx);
  unsigned char r[32];
  sc_reduce64(digest, r);
  fe d;
  ed_get_d(d);
  anl_ge b, R;
  int ok = ed_basepoint(&b, d);
  if (!ok) {
    anl_cv_zero(h, sizeof(h));
    anl_cv_zero(a, sizeof(a));
    anl_cv_zero(r, sizeof(r));
    return 0;
  }
  ge_scalarmult(&R, r, &b, d);
  ge_tobytes(sig, &R);

  mbedtls_sha512_init(&ctx);
  mbedtls_sha512_starts(&ctx, 0);
  mbedtls_sha512_update(&ctx, sig, 32);
  mbedtls_sha512_update(&ctx, pk, 32);
  if (msglen > 0) mbedtls_sha512_update(&ctx, msg, (size_t)msglen);
  mbedtls_sha512_finish(&ctx, digest);
  mbedtls_sha512_free(&ctx);
  unsigned char k[32];
  sc_reduce64(digest, k);
  sc_muladd(sig + 32, k, a, r);
  anl_cv_zero(k, sizeof(k));
  anl_cv_zero(h, sizeof(h));
  anl_cv_zero(a, sizeof(a));
  anl_cv_zero(r, sizeof(r));
  anl_cv_zero(digest, sizeof(digest));
  return ok;
}

int anl_curve25519_ed25519_verify(const unsigned char pk[32],
                                  const unsigned char *msg, int64_t msglen,
                                  const unsigned char sig[64]) {
  if (!pk || !sig || msglen < 0 || (msglen > 0 && !msg)) return 0;
  if (!sc_is_canonical(sig + 32)) return 0;
  fe d;
  ed_get_d(d);
  anl_ge A, R, B, SB, kA, sum;
  if (!ge_frombytes(&A, pk, d)) return 0;
  if (!ed_basepoint(&B, d)) return 0;
  if (!ge_frombytes(&R, sig, d)) return 0;

  mbedtls_sha512_context ctx;
  unsigned char digest[64];
  mbedtls_sha512_init(&ctx);
  mbedtls_sha512_starts(&ctx, 0);
  mbedtls_sha512_update(&ctx, sig, 32);
  mbedtls_sha512_update(&ctx, pk, 32);
  if (msglen > 0) mbedtls_sha512_update(&ctx, msg, (size_t)msglen);
  mbedtls_sha512_finish(&ctx, digest);
  mbedtls_sha512_free(&ctx);
  unsigned char k[32];
  sc_reduce64(digest, k);

  ge_scalarmult(&SB, sig + 32, &B, d);
  ge_scalarmult(&kA, k, &A, d);
  ge_add(&sum, &R, &kA, d);
  fe lhs, rhs;
  int ok = 1;
  fe_mul(lhs, SB.X, sum.Z);
  fe_mul(rhs, sum.X, SB.Z);
  if (!fe_equal(lhs, rhs)) ok = 0;
  if (ok) {
    fe_mul(lhs, SB.Y, sum.Z);
    fe_mul(rhs, sum.Y, SB.Z);
    if (!fe_equal(lhs, rhs)) ok = 0;
  }
  anl_cv_zero(k, sizeof(k));
  return ok;
}

/* ------------------------------------------------------------------ */
/* X25519 public API (RFC 7748 Montgomery ladder).                     */
/* ------------------------------------------------------------------ */

int anl_curve25519_x25519(const unsigned char scalar[32], const unsigned char u[32],
                          unsigned char out[32]) {
  if (!scalar || !u || !out) return 0;
  unsigned char k[32];
  memcpy(k, scalar, 32);
  k[0] &= 248u;
  k[31] &= 127u;
  k[31] |= 64u;
  fe x1, x2, z2, x3, z3;
  fe_frombytes(x1, u);
  fe_1(x2);
  fe_0(z2);
  fe_copy(x3, x1);
  fe_1(z3);
  unsigned swap = 0;
  for (int t = 254; t >= 0; --t) {
    unsigned kt = (unsigned)((k[t >> 3] >> (t & 7)) & 1u);
    swap ^= kt;
    fe_cswap(x2, x3, swap);
    fe_cswap(z2, z3, swap);
    swap = kt;
    fe a, aa, b, bb, e, c, dd, da, cb, t0, t1, t2;
    fe_add(a, x2, z2);
    fe_sq(aa, a);
    fe_sub(b, x2, z2);
    fe_sq(bb, b);
    fe_sub(e, aa, bb);
    fe_add(c, x3, z3);
    fe_sub(dd, x3, z3);
    fe_mul(da, dd, a);
    fe_mul(cb, c, b);
    fe_add(t0, da, cb);
    fe_sq(t0, t0);
    fe_sub(t1, da, cb);
    fe_sq(t1, t1);
    fe_mul(t1, t1, x1);
    fe_mul(t2, aa, bb);
    fe_mul_small(da, e, 121665u);
    fe_add(da, aa, da);
    fe_mul(da, e, da);
    fe_copy(x2, t2);
    fe_copy(z2, da);
    fe_copy(x3, t0);
    fe_copy(z3, t1);
  }
  fe_cswap(x2, x3, swap);
  fe_cswap(z2, z3, swap);
  fe zinv, res;
  fe_inv(zinv, z2);
  fe_mul(res, x2, zinv);
  fe_tobytes(out, res);
  anl_cv_zero(k, sizeof(k));
  return 1;
}

int anl_curve25519_x25519_public(const unsigned char scalar[32], unsigned char pub[32]) {
  static const unsigned char basepoint[32] = {
    9, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0
  };
  return anl_curve25519_x25519(scalar, basepoint, pub);
}
