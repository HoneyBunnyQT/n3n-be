/**
 * Copyright (C) Honey Bunny QT
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * SHA-256, HMAC-SHA-256 and PBKDF2-HMAC-SHA-256, see sha256.h.  Written
 * from the standards, in plain C.
 */

#include <string.h>     // for memcpy, memset

#include "sha256.h"

static const uint32_t K[64] = {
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


// one block into the state
static void compress (uint32_t h[8], const uint8_t block[N3N_SHA256_BLOCK]) {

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
        uint32_t t1 = hh + s1 + ch + K[i] + w[i];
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
        compress(s->h, s->buf);
    }
    while(len >= N3N_SHA256_BLOCK) {
        compress(s->h, p);
        p += N3N_SHA256_BLOCK;
        len -= N3N_SHA256_BLOCK;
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
        compress(s->h, s->buf);
        have = 0;
    }
    memset(s->buf + have, 0, N3N_SHA256_BLOCK - 8 - have);
    store32_be(s->buf + N3N_SHA256_BLOCK - 8, (uint32_t)(bits >> 32));
    store32_be(s->buf + N3N_SHA256_BLOCK - 4, (uint32_t)bits);
    compress(s->h, s->buf);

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


void n3n_pbkdf2_sha256 (uint8_t *out, size_t out_len, const void *password, size_t password_len,
                        const void *salt, size_t salt_len, uint32_t rounds) {

    struct hmac_key k;
    uint8_t u[N3N_SHA256_SIZE], t[N3N_SHA256_SIZE], index[4];

    // the key's two blocks once, not in every round
    hmac_key(&k, password, password_len);

    for(uint32_t block = 1; out_len; block++) {
        size_t take = out_len < N3N_SHA256_SIZE ? out_len : N3N_SHA256_SIZE;

        store32_be(index, block);
        hmac_with(&k, u, salt, salt_len, index, sizeof(index));
        memcpy(t, u, sizeof(t));
        for(uint32_t r = 1; r < rounds; r++) {
            hmac_with(&k, u, u, sizeof(u), NULL, 0);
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
}
