/**
 * Copyright (C) Honey Bunny QT
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * SHA-256 (FIPS 180-4), HMAC with it (RFC 2104) and PBKDF2 with that
 * (RFC 8018): for deriving a key from a password slowly, see auth.h.
 * Not on the path of any packet.
 *
 * Every variant the build can have is built - plain C; the SHA extensions
 * on x86 (SHA-NI); those of ARMv8 on little endian ARM (on 32 bit ARM only
 * where the build's baseline has them) - each with the extension it needs
 * for its own function only, and the fastest one the CPU at hand has is
 * taken (sha256.c), as the ciphers do it.  They all give the same bytes.
 */

#ifndef N3N_SHA256_H
#define N3N_SHA256_H

#include <stddef.h>  // for size_t
#include <stdint.h>  // for uint8_t, uint32_t, uint64_t

#define N3N_SHA256_SIZE     32
#define N3N_SHA256_BLOCK    64

#if defined (__x86_64__) || defined (__i386__)
#define SHA256_X86          1
#endif

#if defined (__aarch64__) && !defined (__ARM_BIG_ENDIAN)
#define SHA256_ARMCE        1
#elif defined (__arm__) && (defined (__ARM_FEATURE_SHA2) || defined (__ARM_FEATURE_CRYPTO)) \
    && !defined (__ARM_BIG_ENDIAN)
#define SHA256_ARMCE        1
#endif

// A variant: its name ("plain C", "SHA-NI", "ARMv8"), and blocks of 64
// bytes taken into the state h, one after the other
struct n3n_sha256_impl {
    const char *name;
    void (*compress)(uint32_t h[8], const uint8_t *blocks, size_t count);
};

// the round constants, for the variants
extern const uint32_t n3n_sha256_k[64];

// The variants this CPU can run, slowest first: up to max of them into
// list, returns how many there are
int n3n_sha256_impls (const struct n3n_sha256_impl **list, int max);

// The one in use: the fastest this CPU has, unless another was asked for
const struct n3n_sha256_impl *n3n_sha256_impl_chosen (void);

// Take this one from now on, NULL for the fastest again: for the tests
// and the benchmark, before any thread hashes
void n3n_sha256_impl_use (const struct n3n_sha256_impl *impl);

struct n3n_sha256 {
    uint32_t h[8];
    uint64_t len;                       // bytes taken so far
    uint8_t buf[N3N_SHA256_BLOCK];      // those of a block not yet full
};

void n3n_sha256_init (struct n3n_sha256 *s);
void n3n_sha256_update (struct n3n_sha256 *s, const void *data, size_t len);
void n3n_sha256_final (struct n3n_sha256 *s, uint8_t out[N3N_SHA256_SIZE]);

void n3n_sha256 (uint8_t out[N3N_SHA256_SIZE], const void *data, size_t len);

void n3n_hmac_sha256 (uint8_t out[N3N_SHA256_SIZE], const void *key, size_t key_len,
                      const void *data, size_t len);

// out_len bytes of key from a password and a salt, each round two
// compressions of SHA-256
void n3n_pbkdf2_sha256 (uint8_t *out, size_t out_len, const void *password, size_t password_len,
                        const void *salt, size_t salt_len, uint32_t rounds);

#endif
