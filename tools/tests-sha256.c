/*
 * Copyright (C) Honey Bunny QT
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * SHA-256, HMAC-SHA-256 and PBKDF2-HMAC-SHA-256 (src/crypto/sha256.h)
 * against the vectors of their standards - FIPS 180-4's examples, RFC
 * 4231, RFC 7914 section 11 - and the hash taken in pieces; then the keys
 * n3n-be derives slowly (src/auth.c): of a community's key, of a user's
 * password.  All of it with the fastest variant this CPU has (plain C,
 * SHA-NI, ARMv8); then every variant it has against plain C, on messages
 * of every length up to four blocks and a PBKDF2.
 */

#include <stdio.h>      // for printf
#include <string.h>     // for strlen, memset

#include "auth.h"       // for n3n_kdf_community_key, n3n_kdf_user_key
#include "../src/crypto/sha256.h"

static void hex (const char *what, const uint8_t *p, size_t len) {

    printf("%-28s ", what);
    for(size_t i = 0; i < len; i++) {
        printf("%02x", p[i]);
    }
    printf("\n");
}

int main (void) {

    uint8_t out[64];
    uint8_t key[131];
    struct n3n_sha256 s;
    const char *two = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    const char *text = "The quick brown fox jumps over the lazy dog, again and again and again, "
                       "until a block and a half are full of it.";
    char cipher_key[N3N_KDF_KEY_HEX];
    n2n_private_public_key_t prv;

    n3n_sha256(out, "", 0);
    hex("sha256 \"\"", out, 32);
    n3n_sha256(out, "abc", 3);
    hex("sha256 abc", out, 32);
    n3n_sha256(out, two, strlen(two));
    hex("sha256 56 bytes", out, 32);

    // a million a, in pieces of 7, 64 and 100
    n3n_sha256_init(&s);
    memset(key, 'a', sizeof(key));
    for(size_t done = 0, n = 0; done < 1000000; n++) {
        size_t take = (n % 3 == 0) ? 7 : (n % 3 == 1) ? 64 : 100;

        if(take > 1000000 - done) {
            take = 1000000 - done;
        }
        n3n_sha256_update(&s, key, take);
        done += take;
    }
    n3n_sha256_final(&s, out);
    hex("sha256 a million a", out, 32);

    // byte by byte as in one go
    n3n_sha256_init(&s);
    for(size_t i = 0; i < strlen(text); i++) {
        n3n_sha256_update(&s, text + i, 1);
    }
    n3n_sha256_final(&s, out);
    hex("sha256 byte by byte", out, 32);
    n3n_sha256(out, text, strlen(text));
    hex("sha256 in one go", out, 32);

    // RFC 4231, test cases 1, 2 and 6 (a key longer than a block)
    memset(key, 0x0b, 20);
    n3n_hmac_sha256(out, key, 20, "Hi There", 8);
    hex("hmac rfc4231 1", out, 32);
    n3n_hmac_sha256(out, "Jefe", 4, "what do ya want for nothing?", 28);
    hex("hmac rfc4231 2", out, 32);
    memset(key, 0xaa, 131);
    n3n_hmac_sha256(out, key, 131, "Test Using Larger Than Block-Size Key - Hash Key First", 54);
    hex("hmac rfc4231 6", out, 32);

    // RFC 7914, section 11
    n3n_pbkdf2_sha256(out, 64, "passwd", 6, "salt", 4, 1);
    hex("pbkdf2 passwd salt 1", out, 64);
    n3n_pbkdf2_sha256(out, 64, "Password", 8, "NaCl", 4, 80000);
    hex("pbkdf2 Password NaCl 80000", out, 64);
    n3n_pbkdf2_sha256(out, 20, "password", 8, "salt", 4, 2);
    hex("pbkdf2 password salt 2", out, 20);

    // n3n-be's own: the same key in another community is another key, as
    // is a user's password under another name
    n3n_kdf_community_key(cipher_key, "mysecret", "mynetwork");
    printf("%-28s %s\n", "community key", cipher_key);
    n3n_kdf_community_key(cipher_key, "mysecret", "othernetwork");
    printf("%-28s %s\n", "the same, other community", cipher_key);
    n3n_kdf_user_key(prv, "honeybunny", "cutie");
    hex("user key", prv, sizeof(prv));
    n3n_kdf_user_key(prv, "evilrabbit", "cutie");
    hex("the same, other user", prv, sizeof(prv));

    // every variant this CPU has gives what plain C gives (the first of
    // the list): not by name, which differs from CPU to CPU
    const struct n3n_sha256_impl *impls[8];
    int n = n3n_sha256_impls(impls, 8);
    uint8_t msg[4 * N3N_SHA256_BLOCK + 1];
    uint8_t want[4 * N3N_SHA256_BLOCK + 2][N3N_SHA256_SIZE], want_kdf[40], got[40];
    int bad = 0;

    for(size_t i = 0; i < sizeof(msg); i++) {
        msg[i] = (uint8_t)(i * 131 + 7);
    }
    for(int v = 0; v < n && v < 8; v++) {
        n3n_sha256_impl_use(impls[v]);
        for(size_t len = 0; len <= sizeof(msg); len++) {
            n3n_sha256(v ? got : want[len], msg, len);
            bad += v && memcmp(got, want[len], N3N_SHA256_SIZE);
        }
        n3n_pbkdf2_sha256(v ? got : want_kdf, 40, "password", 8, msg, 70, 1000);
        bad += v && memcmp(got, want_kdf, 40);
    }
    n3n_sha256_impl_use(NULL);
    printf("%-28s %s\n", "every variant as plain C", (n >= 1 && !bad) ? "ok" : "FAIL");

    return bad != 0;
}
