/*
 * (C) 2007-22 - ntop.org and contributors
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, see <http://www.gnu.org/licenses/>
 *
 */


#ifndef AUTH_H
#define AUTH_H


#include <stddef.h>  // for size_t
#include <stdint.h>  // for uint8_t, uint32_t

#include "n2n.h"     // for n2n_private_public_key_t, n2n_community_t, N2N_A...
#include "n2n_typedefs.h"


int bin_to_ascii (char *out, uint8_t *in, size_t in_len);

int ascii_to_bin (uint8_t *out, char *in);

int generate_private_key (n2n_private_public_key_t key, char *in);

int generate_public_key (n2n_private_public_key_t pub, n2n_private_public_key_t prv);

int generate_shared_secret (n2n_private_public_key_t shared, n2n_private_public_key_t prv, n2n_private_public_key_t pub);

int bind_private_key_to_username (n2n_private_public_key_t prv, char *username);

/* Keys derived slowly, for community.key_derivation and
 * auth.password_derivation = pbkdf2: PBKDF2-HMAC-SHA256 with
 * N3N_KDF_ROUNDS rounds, where the quick way is one hash (Pearson).  A key
 * or password that people can remember can be guessed - against a packet
 * recorded, or a user's public key - and each guess then costs these
 * rounds, not a microsecond.  The salt is what the secret is for (a label)
 * and whose it is: the community's name, the user's.  All who share the
 * secret have to derive it the same way: the edges of a community; an
 * edge and the keygen that made its user's public key. */
#define N3N_KDF_PEARSON     0       /* as n2n and n3n always did */
#define N3N_KDF_PBKDF2      1
#define N3N_KDF_ROUNDS      600000
#define N3N_KDF_KEY_HEX     65      /* 32 bytes in hex, and the 0 */

/* what takes the place of community.key for the ciphers: 64 hex digits */
void n3n_kdf_community_key (char out[N3N_KDF_KEY_HEX], const char *key, const char *community);

// the key the ciphers hash: that one where it was made, by
// edge_conf_prepare(), else community.key as it is
static inline const char *n3n_cipher_key (const n2n_edge_conf_t *conf) {
    return conf->cipher_key[0] ? conf->cipher_key : conf->community.encrypt_key;
}

/* a user's private key, in place of generate_private_key() and
 * bind_private_key_to_username() */
void n3n_kdf_user_key (n2n_private_public_key_t prv, const char *username, const char *password);

int calculate_dynamic_key (uint8_t out_key[N2N_AUTH_CHALLENGE_SIZE],
                           uint32_t key_time, n2n_community_t comm, n2n_community_t fed);


#endif
