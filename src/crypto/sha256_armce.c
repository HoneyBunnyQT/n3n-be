/**
 * Copyright (C) Honey Bunny QT
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * SHA-256 with the SHA-2 instructions of ARMv8's Cryptography Extension,
 * see sha256.h: the state as two vectors, ABCD and EFGH, which SHA256H
 * and SHA256H2 take four rounds further, and the message's words four at
 * a time, by SHA256SU0 and SHA256SU1.
 */

#include "sha256.h"
#include "crypto_impl.h"  // for CRYPTO_TARGET_BEGIN

#if defined (SHA256_ARMCE)

#include <arm_neon.h>   // for vsha256hq_u32, vsha256h2q_u32, vsha256su0q_u32, ...

// on aarch64 built for every CPU, and taken where it has the instructions
// (sha256.c); on 32 bit ARM only where the build's baseline has them
#if defined (__aarch64__) && !defined (__ARM_FEATURE_SHA2) && !defined (__ARM_FEATURE_CRYPTO)
#define ARMCE_TARGET 1
#if defined (__clang__)
CRYPTO_TARGET_BEGIN("sha2")
#else
CRYPTO_TARGET_BEGIN("+crypto")
#endif
#endif

static void compress_armce (uint32_t h[8], const uint8_t *blocks, size_t count) {

    uint32x4_t state0 = vld1q_u32(&h[0]);       // ABCD
    uint32x4_t state1 = vld1q_u32(&h[4]);       // EFGH

    for(; count; count--, blocks += N3N_SHA256_BLOCK) {
        const uint32x4_t abcd = state0, efgh = state1;
        uint32x4_t m[4];

        // four rounds at a time; m[] holds the last sixteen words
        for(int i = 0; i < 16; i++) {
            uint32x4_t wk, before;

            if(i < 4) {
                // big endian words of the message into the host's
                m[i] = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(blocks + 16 * i)));
            } else {
                m[i & 3] = vsha256su1q_u32(vsha256su0q_u32(m[i & 3], m[(i + 1) & 3]),
                                           m[(i + 2) & 3], m[(i + 3) & 3]);
            }
            wk = vaddq_u32(m[i & 3], vld1q_u32(&n3n_sha256_k[4 * i]));
            before = state0;
            state0 = vsha256hq_u32(state0, state1, wk);
            state1 = vsha256h2q_u32(state1, before, wk);
        }
        state0 = vaddq_u32(state0, abcd);
        state1 = vaddq_u32(state1, efgh);
    }
    vst1q_u32(&h[0], state0);
    vst1q_u32(&h[4], state1);
}

#if defined (ARMCE_TARGET)
CRYPTO_TARGET_END
#endif

const struct n3n_sha256_impl n3n_sha256_impl_armce = {
    .name = "ARMv8",
    .compress = compress_armce,
};

#endif
