<!--
SPDX-License-Identifier: GPL-3.0-only
SPDX-FileCopyrightText: Copyright 2022 n2n contributors
SPDX-FileCopyrightText: Copyright Hamish Coleman
SPDX-FileCopyrightText: Copyright Honey Bunny QT
-->

# n3n-be (Bunny Edition)

[![Quick Tests](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/quick.yml/badge.svg)](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/quick.yml)
[![netns](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/netns.yml/badge.svg)](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/netns.yml)
[![Sanitizers](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/sanitizers.yml/badge.svg)](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/sanitizers.yml)
[![Interop](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/interop.yml/badge.svg)](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/interop.yml)
[![Fuzz](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/fuzz.yml/badge.svg)](https://github.com/HoneyBunnyQT/n3n-be/actions/workflows/fuzz.yml)
[![Version](https://img.shields.io/github/v/tag/HoneyBunnyQT/n3n-be?label=version&color=c2185b)](https://github.com/HoneyBunnyQT/n3n-be/tags)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE.md)

**An independent project derived from n3n, compatible with n3n v3
networks.**

A lightweight peer-to-peer VPN: computers anywhere become one virtual
Ethernet network, a _community_.  They reach each other directly wherever
their NATs let them, and through a supernode where they do not.

![Two edges behind NATs reach each other directly, or relayed through a supernode](images/overview.svg)

- An **edge** runs on each computer of the network.  It gives the
  computer a virtual network device (TAP, or TUN) with an address in the
  community, and encrypts what it sends with the community's key.
- A **supernode** is where the edges register and find each other, and
  it relays what cannot go directly - without the key, which it never
  needs.  One supernode serves many communities, several supernodes can
  form a federation, and a supernode can be an edge as well.

Both are one program, `n3n-be`, installed also as `n3n-be-edge` and
`n3n-be-supernode`, for Linux, Windows, macOS, the BSDs, OpenWrt and
Android.  Its names are its own, so that it installs next to n3n.

## Getting started

- [Installing](quick_start/Install.md): the packages and downloads
- [Your First Network](quick_start/Config.md): a supernode and two edges,
  in a few minutes
- [Windows](quick_start/Windows.md), [GNOME and
  NetworkManager](quick_start/GNOME.md) (experimental): the edge on the
  desktop

## What n3n-be adds

n3n-be grew out of [n3n](https://github.com/n42n/n3n), which grew out of
[n2n](https://github.com/ntop/n2n).  It speaks their protocol: its edges
and supernodes work together with those of n3n and of n2n 3.x, and a test
checks that against upstream n3n every week.  On top of it:

- **More NATs get through:** each edge finds out what kind of NAT it is
  behind, and guesses the ports of a peer behind a hard (symmetric) NAT,
  with a pool of sockets for the peer to meet
- **Networks change:** IPv6 next to IPv4, roaming from one network to
  another without losing the peers, TCP when UDP is blocked and back
- **Faster:** packet threads, and datagrams sent and received several at
  a time - up to a third more throughput for small packets
- **Easier to run:** reload on SIGHUP, systemd notify and watchdog, a
  management page, communities in the configuration file
- **More places:** TUN mode for macOS and Android, an
  [Android app](https://github.com/HoneyBunnyQT/n3n-be/tree/main/android),
  a tray app and installer for Windows, a VPN of NetworkManager for
  [GNOME](quick_start/GNOME.md) (experimental),
  multicast for protocols without IP (PROFINET, NetBEUI)

Every change is tested hard: each push runs dozens of NAT scenarios in
network namespaces and interop tests with releases of n3n and n2n; every
night the same under the sanitizers, the fuzzers, and the builds and
tests on Windows, macOS and the BSDs (see [Testing](develop/testing.md)).

## Documentation

- [What It Is Good For](UseCases.md): what people do with it - their
  computers wherever they are, home from outside, media servers, games,
  machines at other sites
- [Configuration](configure/index.md): edges, supernodes, communities,
  security, and [every option](configure/Options.md)
- [Advanced Topics](advanced/index.md): NAT traversal, routing, bridging,
  traffic filters, threads
- [Tools](Tools.md), [Scripts](Scripts.md) and the [FAQ](FAQ.md)
- [Internals](internals/index.md): the management API, the cryptography,
  the protocol
- [Development](develop/index.md): building, testing, the
  [Roadmap](develop/Roadmap.md), [Contributing](Contributing.md)
- [Security Policy](SECURITY.md): how to report a vulnerability

The man pages `n3n(8)`, `n3n-be-edge(8)`, `n3n-be-supernode(8)` and `n3n(7)`
come with the program.  The documentation is also a website, built with
[MkDocs](https://www.mkdocs.org/): `pip install mkdocs`, then `make docs`
(into `site/`) or `make docs_serve` to read it at http://127.0.0.1:8000.

## Building

```sh
./autogen.sh && ./configure && make
make test
```

See [Building from Source](build/index.md) for the options and other
systems.

## Licence

Free software, for anyone to use, commercial use included: n3n-be's own
work is under the AGPL-3.0, what came from n3n and n2n keeps its GPL.
Changes to it stay open, also when they only run as a service.  See
[Licence](LICENSE.md).
