/**
 * Copyright (C) Honey Bunny QT
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * SHA-256, HMAC-SHA-256 and PBKDF2-HMAC-SHA-256, see sha256.h.  Written
 * from the standards, in plain C.
 */

#include <n3n/benchmark.h>  // for n3n_benchmark_register
#include <n3n/pktbuf.h> // for n3n_pktbuf_getbufptr
#include <stdbool.h>    // for bool
#include <string.h>     // for memcpy, memset

#include "sha256.h"

#if defined (SHA256_X86)
#include <cpuid.h>      // for __get_cpuid_count
#endif
#if defined (__aarch64__) && (defined (__linux__) || defined (__ANDROID__))
#include <sys/auxv.h>   // for getauxval, AT_HWCAP
#ifndef HWCAP_SHA2
#define HWCAP_SHA2      (1 << 6)
#endif
#elif defined (__aarch64__) && defined (__FreeBSD__)
#include <sys/auxv.h>   // for elf_aux_info, AT_HWCAP
#include <machine/elf.h> // for HWCAP_SHA2
#elif defined (__aarch64__) && defined (_WIN32)
#include <windows.h>    // for IsProcessorFeaturePresent
#endif

const uint32_t n3n_sha256_k[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
};

#define ROR(x, n)   (((x) >> (n)) | ((x) << (32 - (n))))

static inline uint32_t load32_be (const uint8_t *p) {

    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

static inline void store32_be (uint8_t *p, uint32_t v) {

    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
}


// plain C: one block into the state
static void compress_block (uint32_t h[8], const uint8_t block[N3N_SHA256_BLOCK]) {

    uint32_t w[64];
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];

    for(int i = 0; i < 16; i++) {
        w[i] = load32_be(block + 4 * i);
    }
    for(int i = 16; i < 64; i++) {
        uint32_t s0 = ROR(w[i - 15], 7) ^ ROR(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = ROR(w[i - 2], 17) ^ ROR(w[i - 2], 19) ^ (w[i - 2] >> 10);

        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    for(int i = 0; i < 64; i++) {
        uint32_t s1 = ROR(e, 6) ^ ROR(e, 11) ^ ROR(e, 25);
        uint32_t ch = (e & f) ^ (~e & g);
        uint32_t t1 = hh + s1 + ch + n3n_sha256_k[i] + w[i];
        uint32_t s0 = ROR(a, 2) ^ ROR(a, 13) ^ ROR(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t t2 = s0 + maj;

        hh = g;
        g = f;
        f = e;
        e = d + t1;
        d = c;
        c = b;
        b = a;
        a = t1 + t2;
    }
    h[0] += a;
    h[1] += b;
    h[2] += c;
    h[3] += d;
    h[4] += e;
    h[5] += f;
    h[6] += g;
    h[7] += hh;
}

static void compress_plainc (uint32_t h[8], const uint8_t *blocks, size_t count) {

    for(; count; count--, blocks += N3N_SHA256_BLOCK) {
        compress_block(h, blocks);
    }
}

static const struct n3n_sha256_impl impl_plainc = {
    .name = "plain C",
    .compress = compress_plainc,
};

#if defined (SHA256_X86)
extern const struct n3n_sha256_impl n3n_sha256_impl_shani;

static bool has_shani (void) {

#if defined (__GNUC__) || defined (__clang__)
    unsigned int eax, ebx, ecx, edx;

    // not every compiler asked of knows "sha" for __builtin_cpu_supports:
    // leaf 7, EBX bit 29
    return __builtin_cpu_supports("sse4.1") && __builtin_cpu_supports("ssse3")
           && __get_cpuid_count(7, 0, &eax, &ebx, &ecx, &edx) && (ebx & (1u << 29));
#else
    return false;
#endif
}
#endif

#if defined (SHA256_ARMCE)
extern const struct n3n_sha256_impl n3n_sha256_impl_armce;

static bool has_armce (void) {

#if defined (__ARM_FEATURE_SHA2) || defined (__ARM_FEATURE_CRYPTO)
    // the build's baseline has them, so every CPU it runs on does
    return true;
#elif defined (__linux__) || defined (__ANDROID__)
    return (getauxval(AT_HWCAP) & HWCAP_SHA2) != 0;
#elif defined (__FreeBSD__)
    unsigned long hwcap = 0;

    return !elf_aux_info(AT_HWCAP, &hwcap, sizeof(hwcap)) && (hwcap & HWCAP_SHA2);
#elif defined (__APPLE__)
    return true;
#elif defined (_WIN32)
    return IsProcessorFeaturePresent(PF_ARM_V8_CRYPTO_INSTRUCTIONS_AVAILABLE) != 0;
#else
    return false;
#endif
}
#endif

// Slowest first, and whether this CPU can run it (NULL: any)
static const struct {
    const struct n3n_sha256_impl *impl;
    bool (*usable)(void);
} variants[] = {
    { &impl_plainc, NULL },
#if defined (SHA256_X86)
    { &n3n_sha256_impl_shani, has_shani },
#endif
#if defined (SHA256_ARMCE)
    { &n3n_sha256_impl_armce, has_armce },
#endif
};

#define VARIANTS ((int)(sizeof(variants) / sizeof(variants[0])))

static bool usable (int i) {

    return !variants[i].usable || variants[i].usable();
}

int n3n_sha256_impls (const struct n3n_sha256_impl **list, int max) {

    int n = 0;

    for(int i = 0; i < VARIANTS; i++) {
        if(usable(i)) {
            if(n < max) {
                list[n] = variants[i].impl;
            }
            n++;
        }
    }
    return n;
}

// the one in use, found at the first hash: every thread that finds it
// finds the same
static const struct n3n_sha256_impl *in_use;

const struct n3n_sha256_impl *n3n_sha256_impl_chosen (void) {

    const struct n3n_sha256_impl *impl = __atomic_load_n(&in_use, __ATOMIC_RELAXED);

    if(!impl) {
        impl = &impl_plainc;
        for(int i = VARIANTS - 1; i > 0; i--) {
            if(usable(i)) {
                impl = variants[i].impl;
                break;
            }
        }
        __atomic_store_n(&in_use, impl, __ATOMIC_RELAXED);
    }
    return impl;
}

void n3n_sha256_impl_use (const struct n3n_sha256_impl *impl) {

    __atomic_store_n(&in_use, impl, __ATOMIC_RELAXED);
}

static inline void compress (uint32_t h[8], const uint8_t *blocks, size_t count) {

    n3n_sha256_impl_chosen()->compress(h, blocks, count);
}


void n3n_sha256_init (struct n3n_sha256 *s) {

    static const uint32_t iv[8] = {
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19
    };

    memcpy(s->h, iv, sizeof(iv));
    s->len = 0;
}


void n3n_sha256_update (struct n3n_sha256 *s, const void *data, size_t len) {

    const uint8_t *p = data;
    size_t have = (size_t)(s->len % N3N_SHA256_BLOCK);

    s->len += len;
    if(have) {
        size_t take = N3N_SHA256_BLOCK - have;

        if(take > len) {
            take = len;
        }
        memcpy(s->buf + have, p, take);
        p += take;
        len -= take;
        if(have + take < N3N_SHA256_BLOCK) {
            return;
        }
        compress(s->h, s->buf, 1);
    }
    if(len >= N3N_SHA256_BLOCK) {
        size_t count = len / N3N_SHA256_BLOCK;

        compress(s->h, p, count);
        p += count * N3N_SHA256_BLOCK;
        len -= count * N3N_SHA256_BLOCK;
    }
    if(len) {
        memcpy(s->buf, p, len);
    }
}


void n3n_sha256_final (struct n3n_sha256 *s, uint8_t out[N3N_SHA256_SIZE]) {

    size_t have = (size_t)(s->len % N3N_SHA256_BLOCK);
    uint64_t bits = s->len * 8;

    // a one bit, zeros up to 8 bytes before a block's end, the length
    s->buf[have++] = 0x80;
    if(have > N3N_SHA256_BLOCK - 8) {
        memset(s->buf + have, 0, N3N_SHA256_BLOCK - have);
        compress(s->h, s->buf, 1);
        have = 0;
    }
    memset(s->buf + have, 0, N3N_SHA256_BLOCK - 8 - have);
    store32_be(s->buf + N3N_SHA256_BLOCK - 8, (uint32_t)(bits >> 32));
    store32_be(s->buf + N3N_SHA256_BLOCK - 4, (uint32_t)bits);
    compress(s->h, s->buf, 1);

    for(int i = 0; i < 8; i++) {
        store32_be(out + 4 * i, s->h[i]);
    }
    memset(s, 0, sizeof(*s));
}


void n3n_sha256 (uint8_t out[N3N_SHA256_SIZE], const void *data, size_t len) {

    struct n3n_sha256 s;

    n3n_sha256_init(&s);
    n3n_sha256_update(&s, data, len);
    n3n_sha256_final(&s, out);
}


// HMAC's two states after the key's block: the inner one, to take the
// message, and the outer one, to take the inner hash
struct hmac_key {
    struct n3n_sha256 inner;
    struct n3n_sha256 outer;
};

static void hmac_key (struct hmac_key *k, const void *key, size_t key_len) {

    uint8_t block[N3N_SHA256_BLOCK] = {0};
    uint8_t pad[N3N_SHA256_BLOCK];

    // a key longer than a block is hashed first
    if(key_len > N3N_SHA256_BLOCK) {
        n3n_sha256(block, key, key_len);
    } else {
        memcpy(block, key, key_len);
    }
    for(int i = 0; i < N3N_SHA256_BLOCK; i++) {
        pad[i] = block[i] ^ 0x36;
    }
    n3n_sha256_init(&k->inner);
    n3n_sha256_update(&k->inner, pad, sizeof(pad));
    for(int i = 0; i < N3N_SHA256_BLOCK; i++) {
        pad[i] = block[i] ^ 0x5c;
    }
    n3n_sha256_init(&k->outer);
    n3n_sha256_update(&k->outer, pad, sizeof(pad));
    memset(block, 0, sizeof(block));
    memset(pad, 0, sizeof(pad));
}

static void hmac_with (const struct hmac_key *k, uint8_t out[N3N_SHA256_SIZE], const void *data, size_t len,
                       const void *more, size_t more_len) {

    struct n3n_sha256 s = k->inner;

    n3n_sha256_update(&s, data, len);
    if(more_len) {
        n3n_sha256_update(&s, more, more_len);
    }
    n3n_sha256_final(&s, out);
    s = k->outer;
    n3n_sha256_update(&s, out, N3N_SHA256_SIZE);
    n3n_sha256_final(&s, out);
}


void n3n_hmac_sha256 (uint8_t out[N3N_SHA256_SIZE], const void *key, size_t key_len,
                      const void *data, size_t len) {

    struct hmac_key k;

    hmac_key(&k, key, key_len);
    hmac_with(&k, out, data, len, NULL, 0);
    memset(&k, 0, sizeof(k));
}


// A hash of 32 bytes after a key's block is one more block: those bytes,
// the one bit, zeros, and the length of both in bits
static void pad_32 (uint8_t block[N3N_SHA256_BLOCK]) {

    memset(block + N3N_SHA256_SIZE, 0, N3N_SHA256_BLOCK - N3N_SHA256_SIZE);
    block[N3N_SHA256_SIZE] = 0x80;
    store32_be(block + N3N_SHA256_BLOCK - 4, (N3N_SHA256_BLOCK + N3N_SHA256_SIZE) * 8);
}


void n3n_pbkdf2_sha256 (uint8_t *out, size_t out_len, const void *password, size_t password_len,
                        const void *salt, size_t salt_len, uint32_t rounds) {

    const struct n3n_sha256_impl *impl = n3n_sha256_impl_chosen();
    struct hmac_key k;
    uint8_t u[N3N_SHA256_SIZE], t[N3N_SHA256_SIZE], index[4];
    uint8_t inner[N3N_SHA256_BLOCK], outer[N3N_SHA256_BLOCK];
    uint32_t h[8];

    // the key's two blocks once, not in every round
    hmac_key(&k, password, password_len);
    pad_32(inner);
    pad_32(outer);

    for(uint32_t block = 1; out_len; block++) {
        size_t take = out_len < N3N_SHA256_SIZE ? out_len : N3N_SHA256_SIZE;

        store32_be(index, block);
        hmac_with(&k, u, salt, salt_len, index, sizeof(index));
        memcpy(t, u, sizeof(t));
        // the rounds: HMAC of the 32 bytes before, which is two
        // compressions - one after the inner state of the key, one after
        // the outer
        for(uint32_t r = 1; r < rounds; r++) {
            memcpy(inner, u, sizeof(u));
            memcpy(h, k.inner.h, sizeof(h));
            impl->compress(h, inner, 1);
            for(int i = 0; i < 8; i++) {
                store32_be(outer + 4 * i, h[i]);
            }
            memcpy(h, k.outer.h, sizeof(h));
            impl->compress(h, outer, 1);
            for(int i = 0; i < 8; i++) {
                store32_be(u + 4 * i, h[i]);
            }
            for(int i = 0; i < N3N_SHA256_SIZE; i++) {
                t[i] ^= u[i];
            }
        }
        memcpy(out, t, take);
        out += take;
        out_len -= take;
    }
    memset(&k, 0, sizeof(k));
    memset(u, 0, sizeof(u));
    memset(t, 0, sizeof(t));
    memset(inner, 0, sizeof(inner));
    memset(outer, 0, sizeof(outer));
    memset(h, 0, sizeof(h));
}


// The benchmark: the hash of 512 bytes - eight blocks, and one of padding.
// One of the variant in use, and one of each variant this CPU has
// (bench_impl[]), slowest first.  What a key made slowly costs is some
// 1.2 million of these blocks (N3N_KDF_ROUNDS, two a round).
#define BENCH_VARIANTS  4

struct bench_ctx {
    const struct n3n_sha256_impl *impl;
    uint8_t out[N3N_SHA256_SIZE];
};

static const struct n3n_sha256_impl *bench_impl[BENCH_VARIANTS];

static void *bench_setup_impl (void *const _ctx, const struct n3n_sha256_impl *impl) {

    struct bench_ctx *ctx = (struct bench_ctx *)_ctx;

    ctx->impl = impl ? impl : n3n_sha256_impl_chosen();
    return ctx;
}

static void *bench_setup (void *const ctx) {
    return bench_setup_impl(ctx, NULL);
}

#define BENCH_SETUP(i) \
    static void *bench_setup_ ## i(void *const ctx) { \
        return bench_setup_impl(ctx, bench_impl[i]); \
    }
BENCH_SETUP(0)
BENCH_SETUP(1)
BENCH_SETUP(2)
BENCH_SETUP(3)

// as n3n_sha256() does it, with the context's variant: the whole blocks,
// then the rest and the padding
static const ssize_t bench_run (void *const _ctx, const struct n3n_pktbuf *inbuf, ssize_t *const bytes_in) {

    struct bench_ctx *ctx = (struct bench_ctx *)_ctx;
    const uint8_t *data = n3n_pktbuf_getbufptr(*inbuf);
    const size_t len = (size_t)n3n_pktbuf_getbufsize(*inbuf);
    const size_t whole = len / N3N_SHA256_BLOCK, rest = len % N3N_SHA256_BLOCK;
    uint8_t last[2 * N3N_SHA256_BLOCK] = {0};
    size_t pad = (rest + 9 > N3N_SHA256_BLOCK) ? 2 : 1;
    struct n3n_sha256 s;

    n3n_sha256_init(&s);
    ctx->impl->compress(s.h, data, whole);
    memcpy(last, data + whole * N3N_SHA256_BLOCK, rest);
    last[rest] = 0x80;
    store32_be(last + pad * N3N_SHA256_BLOCK - 8, (uint32_t)(((uint64_t)len * 8) >> 32));
    store32_be(last + pad * N3N_SHA256_BLOCK - 4, (uint32_t)(len * 8));
    ctx->impl->compress(s.h, last, pad);
    for(int i = 0; i < 8; i++) {
        store32_be(ctx->out + 4 * i, s.h[i]);
    }
    *bytes_in = (ssize_t)len;
    return N3N_SHA256_SIZE;
}

static const void *const bench_get_output (void *const _ctx) {

    struct bench_ctx *ctx = (struct bench_ctx *)_ctx;

    return ctx->out;
}

#define BENCH_ITEM(setup_fn) { \
        .name = "sha256", \
        .ctx_size = sizeof(struct bench_ctx), \
        .setup = setup_fn, \
        .run = bench_run, \
        .get_output = bench_get_output, \
        .data_in = test_data_32x16, \
        .data_out = test_data_sha256, \
}

static struct bench_item bench = BENCH_ITEM(bench_setup);
static struct bench_item bench_variant[BENCH_VARIANTS] = {
    BENCH_ITEM(bench_setup_0), BENCH_ITEM(bench_setup_1), BENCH_ITEM(bench_setup_2), BENCH_ITEM(bench_setup_3),
};

void n3n_initfuncs_sha256 (void) {

    int n = n3n_sha256_impls(bench_impl, BENCH_VARIANTS);

    if(n > BENCH_VARIANTS) {
        n = BENCH_VARIANTS;
    }
    // the list shows the last registered first: so the one in use, then
    // each variant from the slowest
    for(int i = n - 1; i >= 0; i--) {
        bench_variant[i].variant = bench_impl[i]->name;
        n3n_benchmark_register(&bench_variant[i]);
    }
    n3n_benchmark_register(&bench);
}
