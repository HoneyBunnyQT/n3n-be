/**
 * Copyright (C) Honey Bunny QT
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * SHA-256 with the SHA extensions of x86 (SHA-NI), see sha256.h: the
 * state as two vectors, ABEF and CDGH, which SHA256RNDS2 takes two rounds
 * further, and the message's words four at a time, by SHA256MSG1 and
 * SHA256MSG2 - as Intel's description of the instructions has it.
 */

#include "sha256.h"
#include "crypto_impl.h"  // for CRYPTO_TARGET_BEGIN

#if defined (SHA256_X86)

#include <immintrin.h>  // for _mm_sha256rnds2_epu32, ...

CRYPTO_TARGET_BEGIN("sha,sse4.1,ssse3")

static void compress_shani (uint32_t h[8], const uint8_t *blocks, size_t count) {

    // big endian words of the message into the host's
    const __m128i swap = _mm_set_epi64x(0x0c0d0e0f08090a0bLL, 0x0405060700010203LL);
    __m128i state0 = _mm_loadu_si128((const __m128i *)&h[0]);   // DCBA
    __m128i state1 = _mm_loadu_si128((const __m128i *)&h[4]);   // HGFE
    __m128i tmp;

    tmp = _mm_shuffle_epi32(state0, 0xb1);              // CDAB
    state1 = _mm_shuffle_epi32(state1, 0x1b);           // EFGH
    state0 = _mm_alignr_epi8(tmp, state1, 8);           // ABEF
    state1 = _mm_blend_epi16(state1, tmp, 0xf0);        // CDGH

    for(; count; count--, blocks += N3N_SHA256_BLOCK) {
        const __m128i abef = state0, cdgh = state1;
        __m128i m[4], msg;

        // four rounds at a time; m[] holds the last sixteen words
        for(int i = 0; i < 16; i++) {
            if(i < 4) {
                m[i] = _mm_shuffle_epi8(_mm_loadu_si128((const __m128i *)(blocks + 16 * i)), swap);
            } else {
                // w[t] = s1(w[t-2]) + w[t-7] + s0(w[t-15]) + w[t-16]
                tmp = _mm_sha256msg1_epu32(m[i & 3], m[(i + 1) & 3]);
                tmp = _mm_add_epi32(tmp, _mm_alignr_epi8(m[(i + 3) & 3], m[(i + 2) & 3], 4));
                m[i & 3] = _mm_sha256msg2_epu32(tmp, m[(i + 3) & 3]);
            }
            msg = _mm_add_epi32(m[i & 3], _mm_loadu_si128((const __m128i *)&n3n_sha256_k[4 * i]));
            state1 = _mm_sha256rnds2_epu32(state1, state0, msg);
            msg = _mm_shuffle_epi32(msg, 0x0e);
            state0 = _mm_sha256rnds2_epu32(state0, state1, msg);
        }
        state0 = _mm_add_epi32(state0, abef);
        state1 = _mm_add_epi32(state1, cdgh);
    }

    tmp = _mm_shuffle_epi32(state0, 0x1b);              // FEBA
    state1 = _mm_shuffle_epi32(state1, 0xb1);           // DCHG
    state0 = _mm_blend_epi16(tmp, state1, 0xf0);        // DCBA
    state1 = _mm_alignr_epi8(state1, tmp, 8);           // HGFE
    _mm_storeu_si128((__m128i *)&h[0], state0);
    _mm_storeu_si128((__m128i *)&h[4], state1);
}

CRYPTO_TARGET_END

const struct n3n_sha256_impl n3n_sha256_impl_shani = {
    .name = "SHA-NI",
    .compress = compress_shani,
};

#endif
