/**
 * Copyright (C) Honey Bunny QT
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * SHA-256 (FIPS 180-4), HMAC with it (RFC 2104) and PBKDF2 with that
 * (RFC 8018): for deriving a key from a password slowly, see auth.h.
 * Not on the path of any packet.
 */

#ifndef N3N_SHA256_H
#define N3N_SHA256_H

#include <stddef.h>  // for size_t
#include <stdint.h>  // for uint8_t, uint32_t, uint64_t

#define N3N_SHA256_SIZE     32
#define N3N_SHA256_BLOCK    64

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
