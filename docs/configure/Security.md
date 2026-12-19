<!--
SPDX-License-Identifier: GPL-3.0-only
SPDX-FileCopyrightText: Copyright 2020 n2n contributors
SPDX-FileCopyrightText: Copyright Hamish Coleman
SPDX-FileCopyrightText: Copyright Honey Bunny QT
-->

# Security

What protects a network of n3n-be, layer by layer, and what to set for
each.

| what | protects | set |
|------|----------|-----|
| [payload encryption](#payload-encryption) | the traffic between the edges, also from the supernode | `community.key` (and `community.cipher`) |
| [header encryption](#header-encryption) | the community's name and the edges' addresses on the wire; who may register | `community.header_encryption = true` |
| [users and passwords](#users-and-passwords) | each edge's own access, revocable | `user` at the supernode, `auth.password` at the edge |
| [the supernode's communities](#the-supernodes-communities) | which communities the supernode serves at all | `[community NAME]` sections at the supernode |
| [the management interface](#the-management-interface) | control of the running daemon | `management.password` |

What all of it rests on - which algorithm, which secret - and what would
follow if one of them fell, is in
[What it rests on](#what-it-rests-on) below.

To report a vulnerability in n3n-be, see the [Security Policy](../SECURITY.md).

## Payload encryption

With a key (`community.key`), the edges encrypt what they send each
other, and the supernode cannot read what it relays.  It still sees which
edge talks to which, and how much.  Without a key the traffic goes
unencrypted.

The cipher is `community.cipher`: AES by default, or ChaCha20, Speck or
Twofish.  ChaCha20 and Speck are the fastest on most machines, and the
ones that [users and passwords](Authentication.md) need.
`n3n-be-edge help transform` lists the ciphers of a build and the
implementation each uses (OpenSSL, AES-NI, AVX2, NEON, plain C...),
which depends on the CPU; `n3n-be-edge test benchmark` measures them.  See
[Cryptography](../internals/Crypto.md) for a comparison.

## Header encryption

Without it, each packet carries in plain text the community's name, the
edges' MAC addresses, and more.  Whoever sees the traffic learns the name,
and with it can register at the supernode as a member of the community -
without the key they cannot read the traffic, but they are in.

With `community.header_encryption = true` on all the edges of a
community, the headers are encrypted, and the community's name works as
a shared password.  It works for communities with fixed names only, not
for those a supernode allows by a pattern (see
[Communities](Communities.md#header-encryption)).

## Users and passwords

With [user/password authentication](Authentication.md), each edge has a
password of its own, and the supernode lets in only the users it knows.
A user can be locked out by deleting their line, without changing
anything at the other edges.

## What it rests on

| what | rests on | so |
|------|----------|----|
| the traffic (payload) | the community's key alone, and a symmetric cipher (AES, ChaCha20, Speck, Twofish) | as strong as the key is hard to guess |
| the headers | the community's name, with users and passwords a key the supernode hands out | the name is a password too, where header encryption is on |
| who may register (users and passwords) | each user's password, and an elliptic curve (Curve25519) | as strong as the passwords, and as the curve |

**The key and the passwords are what counts.**  Each is turned into a key
by one quick hash, without salt or many rounds.  So whoever recorded a
single packet can try keys against it at leisure, millions a second, and
whoever holds a supernode's list of users can do the same with their
public keys - and whoever holds an edge's configuration with the
federation's public key, with the federation's name.  A password someone
could guess is found; one made at random is not:

```
$ head -c 33 /dev/urandom | base64
```

makes one of 44 characters for `community.key`, for a user, or as the
name of a federation.  With AES the key's length also picks the cipher's:
128 bits below 23 characters, 192 from 23, 256 from 33; ChaCha20, Speck
and Twofish always take 256.

**Where a key or password has to be one that people remember**, it can
at least be made expensive to guess:

```ini
[community]
key_derivation = pbkdf2

[auth]
password_derivation = pbkdf2
```

Then the cipher's key, and a user's, are made slowly - 600000 rounds of
PBKDF2-HMAC-SHA256, salted with the community's name, the user's - and
each guess costs what the edge's start now takes longer: a tenth to a
quarter of a second on a PC or a phone (the less where the CPU has
instructions for SHA-256, which the edge then uses), more on a small
router (some seconds, by its CPU; once, at the start).  A good password behind it, a guesser gets nowhere; a bad
one is found a million times slower than before, which is still found.

- `community.key_derivation` has to be the same on all edges of the
  community, as its key and cipher: one without it sees nothing of the
  others' traffic, nor they of its.  The supernode has no part in it.
  The edges of n3n and n2n do not have it.  The cipher's key is 256 bits
  then, with AES too.
- `auth.password_derivation` goes with the user's public key in the
  supernode's list, made the same way: `n3n-be-edge tools keygen USER
  PASSWORD pbkdf2`.  User by user, as each is moved; a supernode of any
  version takes such keys.  See [users and
  passwords](Authentication.md#a-password-made-hard-to-guess).

The name of a federation has no such setting: it is made once, for the
supernodes - at random.  Both settings are options of the configuration
as any other: the Android app and the Windows service take them from
there, without a switch of their own.

**No forward secrecy.**  The key of a community stays the same until it
is changed everywhere.  Who gets hold of it can read what was recorded
before, and v3 has nothing to change it by itself.  (The next protocol
makes fresh keys for every session, see [the peer
protocol](../develop/PeerProtocol.md).)

**If elliptic curves were broken** - by a quantum computer, or by a
shortcut in the mathematics, as was reported in December 2026 without
details so far: the traffic is not touched.  No curve is in its way: its
key is the one shared beforehand, so a recording of today cannot be read
later for a broken curve.  What the curve protects is who may register
with users and passwords: someone with a user's public key - from the
supernode's list - could work out the private one and register as that
user.  They would be in the community as with header encryption alone,
and still not read its traffic without the key.  A community without
users and passwords uses no curve at all.

**Quantum computers and the ciphers.**  The known attack on symmetric
ciphers (Grover's) halves the bits a key is worth, at a cost in machines
nobody can name yet: 256 bits stay far out of reach, which is one more
reason for a key of 33 characters or more with AES, or for ChaCha20.

## The supernode's communities

A supernode serves any community, until it is given some: then it serves
those only, see [Communities](Communities.md).  A supernode of your own
for your own communities keeps others from using it.

## The management interface

Each daemon has a management interface (see the
[Management API](../internals/ManagementAPI.md)), which `n3n-be-ctl` uses:

- It listens on a Unix socket that only the user the daemon runs as and
  root can use (`management.unix_sock_perms`), and on a TCP port only if
  `management.port` is given - on localhost.
- The methods that change something, such as `stop` or `reload`, need its
  password, `management.password`, which is `n3n` by default.  While it
  is, the daemons say so in their log, and the management page warns.
  Set one of your own, above all before opening a TCP port.
- The names of the communities with header encryption - the keys of
  their headers - are only shown with the password.

## Privileges

The daemons drop their privileges once the device and the sockets are
set up: to the user `n3n-be` (or `nobody`) by default, see `daemon.userid`
and `daemon.groupid`, with that group only - none of root's.  The
configuration file has to be readable for that user, or a reload finds
none.  On Linux the edge keeps none of root's rights.  One started with
`tuntap.route_all` has a helper for what needs one of them,
`CAP_NET_ADMIN` - the routes, the firewall mark of its sockets,
`resolvectl` -, a process of its own, started by the edge, which alone
keeps it, as the same user, reads no packets and does only that, for the
edge's own device and routing table (see
[Routing](../advanced/Routing.md#all-internet-traffic-through-the-office)).
On Linux all traffic can go through an exit while the edge runs only if
it started with the option.  An edge that loses its
device cannot open it again without that right: it stops with exit code
75, for its service manager to start it anew (the systemd units do).

On Linux, the daemons then also lock themselves to the files they still
need (`daemon.sandbox`, on by default; Linux 5.13 and newer, Landlock):
they read the system's files (`/etc`, `/usr`, the libraries, `/proc`),
their configuration and the community file, open `/dev/net/tun`, and the
edge may run programs of the system's (`resolvectl`, for `tuntap.dns`).
They can create, write, rename or remove files nowhere (but take away
their management socket at the end), nor read the home directories,
`/tmp`, `/var`, `/srv` or `/mnt` - also what the user they run as could
read there; and, where the kernel can (6.12), they send no signals to
processes outside and reach no abstract Unix sockets outside.  The
network is not restricted.  It works under any service manager and from
a shell, wherever the kernel has Landlock; an older kernel gives what it
has, and none is no error.  The log says what it got, and so does
`get_info` (`"sandbox": "landlock ABI 6"`, `"not in this kernel"`,
`"off"`).  A configuration elsewhere than in `/etc`, and the community
file, are found by their directories, which are readable then - also
when an editor saves them anew.

The packages' systemd units take away the rest - files, devices, system
calls, kernel settings -, see [Running as a Service](Systemd.md#the-sandbox).

On Windows, where the edge runs as an administrator or as LocalSystem
(the service), it removes the privileges of its token once its adapter
is up, for good: debugging other processes, reading and writing files
past their permissions (backup, restore), taking ownership, acting as
part of the system, impersonating, and the rest.  It keeps only the one
every user has (to pass through directories), and, with a Wintun
adapter, loading drivers, to make the adapter anew and remove it at the
end; the supernode keeps only the first.  The log says how many it
dropped.  It is still SYSTEM or an administrator by its groups, with what
the permissions of files and keys give those: this takes away the
shortcuts, not all of it.
