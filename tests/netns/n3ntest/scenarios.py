#
# Copyright (C) Honey Bunny QT
# SPDX-License-Identifier: AGPL-3.0-only
#
"""The scenarios, and the path each one should end up on

The expectations follow docs/advanced/NatTraversal.md.  Scenarios tagged
"quick" make up the set "make test" runs.
"""

import os

from .scenario import Scenario, Site, version_built

# The release of upstream n3n the interop scenarios run against, see
# tests/netns/versions.sh: "tests/netns/versions.sh build n3n-3.4.6 3.4.6";
# N3N_INTEROP_VERSION names another one built there, as upstream.yml does
# for upstream's current main
OLD = os.environ.get("N3N_INTEROP_VERSION") or "n3n-3.4.6"
# The release of n2n they run against: IPv4 only, so a few basic ones
# "tests/netns/versions.sh build n2n-3.1.1 3.1.1 https://github.com/ntop/n2n"
N2N = "n2n-3.1.1"
# This tree for other CPUs, under qemu-user, which the cross scenarios run
# next to the host's build: big endian, 64 and 32 bit (the latter strict
# about alignment), and ARM with its own versions of the ciphers (AES with
# the ARMv8 instructions, ChaCha20 and Speck with NEON):
#   tests/netns/versions.sh cross s390x s390x
#   tests/netns/versions.sh cross mips mips
#   tests/netns/versions.sh cross arm64 arm64 \
#       "-march=armv8-a+crypto -DSPECK_ARM_NEON"
CROSS = ("s390x", "mips", "arm64")

SCENARIOS = [
    Scenario(
        "easy-easy",
        "both behind a port keeping NAT",
        Site(["easy-kept"]), Site(["easy-kept"]),
        "direct", tags=["quick"], loss_counts=True),
    Scenario(
        "easy-changed",
        "port keeping NAT and a carrier NAT with one public port",
        Site(["easy-kept"]), Site(["easy-changed"]),
        "direct"),
    Scenario(
        "public-easy",
        "an edge without NAT and one behind a carrier NAT",
        Site([]), Site(["easy-changed"]),
        "direct"),
    Scenario(
        "fed-split",
        "each edge knows only its own supernode of the federation",
        Site(["easy-kept"], supernodes=["sn1"]),
        Site(["easy-changed"], supernodes=["sn2"]),
        "direct", tags=["quick"], loss_counts=True),
    Scenario(
        "easy-hard",
        "easy NAT guesses the port of a peer behind a hard NAT",
        Site(["easy-kept"]), Site(["hard-range"]),
        "direct", tags=["quick"]),
    Scenario(
        "hard-easy",
        "hard NAT on the first edge, the second one guesses",
        Site(["hard-range"]), Site(["easy-changed"]),
        "direct", loss_counts=True),
    Scenario(
        "easy-hard-a2b",
        "easy and hard NAT, only the easy side sends",
        Site(["easy-kept"]), Site(["hard-range"]),
        "direct", traffic="a2b", loss_counts=True),
    Scenario(
        "easy-hard-b2a",
        "easy and hard NAT, only the hard side sends",
        Site(["easy-kept"]), Site(["hard-range"]),
        "direct", traffic="b2a", loss_counts=True),
    Scenario(
        "easy-hard-pool",
        "16 guesses a round meet one of the ports of the hard side's sockets",
        Site(["easy-kept"], conf={"connection": {"punch_ports": 16}}),
        Site(["hard-range"]),
        "direct", loss_counts=True),
    Scenario(
        "cgnat-hard-ttl",
        "the hard side behind a home router and a carrier NAT, its extra "
        "REGISTERs with a TTL to get through both",
        Site(["easy-kept"], conf={"connection": {"punch_ports": 16}}),
        Site(["hard-range", "easy-kept"],
             conf={"connection": {"punch_ttl": 3}}),
        "direct", loss_counts=True),
    Scenario(
        "hard-hard",
        "hard NAT on both sides stays relayed",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", tags=["quick"], loss_counts=True),
    Scenario(
        "easy-wide",
        "a NAT with random ports from the whole range stays relayed",
        Site(["easy-kept"]), Site(["hard-wide"]),
        "relayed",
        direct_ok="a REGISTER from the wide NAT's side may meet the port "
        "the easy NAT keeps by chance, as with two hard NATs (seen once "
        "in 18 s, under ASan)"),
    Scenario(
        "no-punch",
        "easy and hard NAT with port guessing turned off stays relayed",
        Site(["easy-kept"], conf={"connection": {"punch_ports": 0}}),
        Site(["hard-range"]),
        "relayed",
        direct_ok="the hard side's own REGISTERs may hit the port the "
        "easy NAT keeps for it"),
    Scenario(
        "several",
        "three uplinks, neither supernode sees the address peers see",
        Site(["several"]), Site(["easy-kept"]),
        "relayed"),
    Scenario(
        "failover-relayed",
        "relayed edges, the supernode of one gets killed",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", failover="a"),
    Scenario(
        "failover-direct",
        "direct edges, the supernode of one gets killed",
        Site(["easy-kept"]), Site(["easy-changed"]),
        "direct", failover="a", tags=["quick"]),
    Scenario(
        "failover-userpw",
        "as failover-relayed, with user/password authentication: the "
        "edges authenticate again at the other supernode",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", failover="a", auth="userpw"),
    Scenario(
        "failover-userpw-direct",
        "as failover-direct, with user/password authentication",
        Site(["easy-kept"]), Site(["easy-changed"]),
        "direct", failover="a", auth="userpw"),
    Scenario(
        "failover-header-enc",
        "as failover-relayed, with encrypted headers",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", failover="a", auth="header"),
    Scenario(
        "failover-tcp",
        "an edge over TCP, its supernode gets killed: it connects to the "
        "other one",
        Site(["easy-kept"], conf={"connection": {"connect_tcp": True}},
             expect_nat=".*"),
        Site(["easy-changed"]),
        "relayed", failover="a"),
    Scenario(
        "cgnat-both",
        "home router behind a carrier NAT on both sides",
        Site(["easy-changed", "easy-kept"]),
        Site(["easy-changed", "easy-kept"]),
        "direct"),
    Scenario(
        "dual-stack",
        "both edges public with IPv4 and IPv6, a registers at the "
        "supernode over IPv6, b over IPv4: each learns the other at "
        "another family than it hears it from, and has to keep one",
        Site([], supernodes=["sn1"], sn_family=6, expect_nat="unknown"),
        Site([], supernodes=["sn1"], sn_family=4),
        "direct", ipv6=True, max_moves=1, tags=["ipv6"]),
    Scenario(
        "hard-hard-v6",
        "as hard-hard over IPv4, but each site has routed IPv6 behind its "
        "router's firewall, slower than IPv4 by 20 ms, and both edges know "
        "the supernode by IPv4 and IPv6 and pick by round trip: they "
        "should register over IPv6 all the same, and reach each other "
        "directly over it",
        Site(["hard-range"], supernodes=["sn1"], sn_family=46,
             expect_nat=".*"),
        Site(["hard-range"], supernodes=["sn1"], sn_family=46,
             expect_nat=".*"),
        "direct", ipv6=True, max_moves=1, delay6=20, tags=["ipv6"],
        conf={"connection": {"supernode_selection": "rtt"}}),
    Scenario(
        "fed-peers46",
        "as fed-split, with IPv6 too: the supernodes know each other by "
        "both addresses (supernode.peer twice).  A supernode once took "
        "itself for a member of its federation, at the address the other "
        "told it, and lost its edges' frames.  The NAT class may stay "
        "unknown: an edge may learn the other supernode by IPv6 only",
        Site(["easy-kept"], supernodes=["sn1"], expect_nat=".*"),
        Site(["easy-changed"], supernodes=["sn2"], expect_nat=".*"),
        "direct", ipv6=True, sn_peer_family=46, tags=["ipv6"]),
    Scenario(
        "fed-peers46-blocked",
        "as fed-peers46, the supernodes' firewalls let nothing in over "
        "IPv6: their IPv6 entries for each other are dead",
        Site(["easy-kept"], supernodes=["sn1"], expect_nat=".*"),
        Site(["easy-changed"], supernodes=["sn2"], expect_nat=".*"),
        "direct", ipv6=True, sn_peer_family=46, sn_block6=True,
        tags=["ipv6"]),
    Scenario(
        "fed-peers46-relayed",
        "as fed-peers46-blocked, hard-range / hard-range: the frames go "
        "across the federation",
        Site(["hard-range"], supernodes=["sn1"], expect_nat=".*"),
        Site(["hard-range"], supernodes=["sn2"], expect_nat=".*"),
        "relayed", ipv6=True, sn_peer_family=46, sn_block6=True,
        tags=["ipv6"]),
    Scenario(
        "hard-hard-v6-blocked",
        "as hard-hard-v6, but the supernodes' firewalls let nothing in over "
        "IPv6: the edges stay with IPv4, relayed as in hard-hard",
        Site(["hard-range"], supernodes=["sn1"], sn_family=46,
             expect_nat=".*"),
        Site(["hard-range"], supernodes=["sn1"], sn_family=46,
             expect_nat=".*"),
        "relayed", ipv6=True, delay6=20, sn_block6=True, tags=["ipv6"],
        conf={"connection": {"supernode_selection": "rtt"}}),
    Scenario(
        "v6-v4only",
        "a has IPv4 and IPv6 and registers over IPv6, b has IPv4 only, both "
        "behind port keeping NATs: the supernode has a's IPv4 address too "
        "and tells b that one, so they reach each other directly over IPv4",
        Site(["easy-kept"], supernodes=["sn1"], sn_family=46,
             expect_nat=".*"),
        Site(["easy-kept"], supernodes=["sn1"], sn_family=4, no_ipv6=True,
             expect_nat=".*"),
        "direct", ipv6=True, tags=["ipv6"]),
    Scenario(
        "roam",
        "b moves to another network (another NAT, its link and address "
        "gone) while frames flow both ways: the edge notices, registers "
        "again at once, and the edges are direct again within seconds",
        Site(["easy-kept"]),
        Site(["easy-kept"]),
        "direct", roam="b", roam_max_gap=5.0,
        # n3n's default: the edges' next round of registration is up to
        # 20s away, not the harness's 5s
        conf={"connection": {"register_interval": 40}}),
    Scenario(
        "netwatch-other",
        "easy NATs, direct; another TAP device with an address comes up "
        "beside a and goes again (another edge, a VPN): no change of a's "
        "network, which it does not take for one",
        Site(["easy-kept"]), Site(["easy-kept"]),
        "direct", other_dev="a"),
    Scenario(
        "roam-nowatch",
        "as roam, with connection.watch_network = false: the edges find "
        "each other again only with the next rounds of registration",
        Site(["easy-kept"]),
        Site(["easy-kept"]),
        "direct", roam="b", roam_max_gap=60.0, roam_direct=False,
        conf={"connection": {"register_interval": 20,
                             "watch_network": False}}),
    Scenario(
        "reload",
        "easy-kept / easy-changed; a's configuration loses the supernode a "
        "is at and gets another description and a filter rule, then a "
        "gets SIGHUP: it applies all three while it runs, moves to the "
        "other supernode, b sees the new description at once, and the "
        "edges stay direct",
        # a reload reads the file as the user the edge dropped to: in CI
        # the checkout, under the runner's home, is not readable for it
        Site(["easy-kept"], conf={"daemon": {"userid": 0, "groupid": 0}}),
        Site(["easy-changed"]),
        "direct", reload="a"),
    Scenario(
        "reload-threads",
        "as reload, the edges with packet threads: the new filter rule "
        "takes over while they run",
        Site(["easy-kept"], conf={"daemon": {"userid": 0, "groupid": 0}}),
        Site(["easy-changed"]),
        "direct", reload="a", conf={"daemon": {"threads": 3}}),
    Scenario(
        "sn-tap-reload",
        "easy-kept / the TAP device of sn2 (supernode.tap); sn2's "
        "configuration gets another description and a filter rule for its "
        "edge, then sn2 gets SIGHUP: its edge takes both, and a sees it "
        "under its new description",
        Site(["easy-kept"]),
        Site(on_supernode="sn2"),
        "relayed", reload="b",
        # as for reload: the supernode reads the file again as root
        sn_conf={"daemon": {"userid": 0, "groupid": 0}}),
    Scenario(
        "sn-outage",
        "both supernodes die while the edges are direct: the edges go on "
        "talking directly, for longer than their registrations live",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", outage=True, outage_max_gap=3.0),
    Scenario(
        "sn-outage-idle",
        "as sn-outage, and 10s into it the frames stop for 40s: the edges "
        "find each other again without a supernode",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", outage=True, outage_then=("idle", 40), outage_max_gap=3.0),
    Scenario(
        "sn-outage-quiet",
        "as sn-outage, and 10s into it the frames stop and a and b are cut "
        "off from each other; 25s later frames again, still cut off, for "
        "16s: each sends to the other's last address meanwhile, unanswered "
        "- which is no lossy line (connection.p2p_max_loss): direct again "
        "once they are no longer cut off",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", outage=True, outage_then=("quiet", 25),
        outage_max_gap=25.0),
    Scenario(
        "sn-outage-roam",
        "as sn-outage, and 10s into it b moves to another network: with no "
        "supernode to tell a b's new address, a's NAT keeps b out",
        Site(["easy-kept"]),
        Site(["easy-kept"]),
        "direct", outage=True, outage_then=("roam", "b"), roam="b",
        tags=["limits"]),
    Scenario(
        "sn-outage-restart",
        "as sn-outage, and 10s into it b's edge restarts: it knows of no "
        "peer, and no supernode answers - a, which still knows b, gets it "
        "back (the gap counts the restart, ~10s without supernodes)",
        Site(["easy-kept"]),
        Site(["easy-kept"]),
        "direct", outage=True, outage_then=("restart", "b"),
        outage_max_gap=20.0),
    Scenario(
        "sn-outage-restart-userpw",
        "as sn-outage-restart, with user/password authentication: b waits "
        "for a supernode to vouch for it, and stays apart",
        Site(["easy-kept"]),
        Site(["easy-kept"]),
        "direct", outage=True, outage_then=("restart", "b"),
        auth="userpw", tags=["limits"]),
    Scenario(
        "mtu-1280",
        "b's link takes 1280 bytes (as PPPoE or a mobile network may), the "
        "frames are 1200: the packets between the edges get fragmented, "
        "and arrive",
        Site(["easy-kept"]),
        Site(["easy-kept"], link_mtu=1280),
        "direct", size=1200),
    Scenario(
        "mtu-1280-nofrag",
        "as mtu-1280, and b's router drops fragments, as some firewalls do: "
        "large frames do not get through",
        Site(["easy-kept"]),
        Site(["easy-kept"], link_mtu=1280, drop_fragments=True),
        "direct", size=1200, tags=["limits"]),
    Scenario(
        "mtu-1280-df",
        "as mtu-1280, with connection.pmtu_discovery: the edges send with "
        "DF, and what is too large gets dropped instead of fragmented",
        Site(["easy-kept"]),
        Site(["easy-kept"], link_mtu=1280),
        "direct", size=1200, tags=["limits"],
        conf={"connection": {"pmtu_discovery": True}}),
    Scenario(
        "interop-old-edge",
        "a is an edge of the last release (3.4.6), b and the supernodes are "
        "this tree: the edges go direct",
        Site(["easy-kept"], version=OLD),
        Site(["easy-changed"]),
        "direct", tags=["interop"]),
    Scenario(
        "announce-names",
        "edges with names longer than the 16 bytes of a description "
        "(connection.name), UTF-8: each announces its own (announce.h), the "
        "other shows it - and still does after the REGISTERs that bring the "
        "description, again and again",
        Site(["easy-kept"],
             conf={"connection": {"name": "Wohnzimmer – der große Rechner "
                                          "im Erdgeschoss"}}),
        Site(["easy-changed"],
             conf={"connection": {"name": "b, with a name longer than "
                                          "sixteen bytes"}}),
        "direct", tags=["quick"]),
    Scenario(
        "interop-fec",
        "a is an edge of the last release, which reads no FEC, b of this "
        "tree with community.fec always: as a never announced that it reads "
        "it (announce.h), b sends it plain PACKETs, and the frames arrive",
        Site(["easy-kept"], version=OLD),
        Site(["easy-changed"], conf={"community": {"fec": "always"}}),
        "direct", tags=["interop"]),
    Scenario(
        "interop-old-sn",
        "the supernodes are of the last release, the edges of this tree",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", sn_versions={"sn1": OLD, "sn2": OLD}, tags=["interop"]),
    Scenario(
        "interop-old-sn-hard",
        "as interop-old-sn, b behind a hard NAT: this tree's port guessing "
        "with supernodes of the last release",
        Site(["easy-kept"]),
        Site(["hard-range"]),
        "direct", sn_versions={"sn1": OLD, "sn2": OLD}, tags=["interop"]),
    Scenario(
        "interop-fed",
        "a federation of a supernode of the last release (sn1) and one of "
        "this tree (sn2), each edge knowing only one; a of the last release "
        "too",
        Site(["easy-kept"], supernodes=["sn1"], version=OLD),
        Site(["easy-changed"], supernodes=["sn2"]),
        "direct", sn_versions={"sn1": OLD}, tags=["interop"]),
    Scenario(
        "interop-relayed",
        "hard-range / hard-range, a of the last release, the supernodes "
        "one of each: the frames go through the supernodes",
        Site(["hard-range"], version=OLD),
        Site(["hard-range"]),
        "relayed", sn_versions={"sn1": OLD}, tags=["interop"]),
    Scenario(
        "interop-header-enc",
        "encrypted headers, a of the last release (which does not guess "
        "ports, so b's NAT is an easy one)",
        Site(["easy-kept"], version=OLD), Site(["easy-changed"]),
        "direct", auth="header", tags=["interop"]),
    Scenario(
        "interop-userpw",
        "user/password authentication, a and the supernodes of the last "
        "release",
        Site(["easy-kept"], version=OLD), Site(["easy-changed"]),
        "direct", auth="userpw", sn_versions={"sn1": OLD, "sn2": OLD},
        tags=["interop"]),
    Scenario(
        "interop-userpw-pbkdf2",
        "user/password authentication with the users' keys and the "
        "cipher's made slowly (auth.password_derivation, "
        "community.key_derivation = pbkdf2), the supernodes of the last "
        "release: they need not know of it",
        Site(["easy-kept"]), Site(["easy-changed"]),
        "direct", auth="userpw", kdf=True,
        sn_versions={"sn1": OLD, "sn2": OLD}, tags=["interop"]),
    Scenario(
        "interop-beside",
        "a of the last release, b of this tree on sn2's host, an edge of "
        "its own there, with both supernodes at their addresses",
        Site(["easy-kept"], version=OLD),
        Site(beside="sn2"),
        "direct", tags=["interop"]),
    Scenario(
        "interop-beside-fed",
        "as interop-beside, a knowing sn1 only: what it and b know of "
        "each other comes through the federation",
        Site(["easy-kept"], supernodes=["sn1"], version=OLD),
        Site(beside="sn2"),
        "direct", tags=["interop"]),
    Scenario(
        "interop-beside-header",
        "as interop-beside-fed, with encrypted headers",
        Site(["easy-kept"], supernodes=["sn1"], version=OLD),
        Site(beside="sn2"),
        "direct", auth="header", tags=["interop"]),
    Scenario(
        "interop-beside-userpw",
        "as interop-beside-fed, with user/password authentication",
        Site(["easy-kept"], supernodes=["sn1"], version=OLD),
        Site(beside="sn2"),
        "direct", auth="userpw", tags=["interop"]),
    Scenario(
        "interop-n2n-edge",
        "a is an edge of n2n 3.1.1, b and the supernodes are this tree: the "
        "edges go direct",
        Site(["easy-kept"], version=N2N),
        Site(["easy-changed"]),
        "direct", tags=["interop", "n2n"]),
    Scenario(
        "interop-n2n-sn",
        "the supernodes are of n2n 3.1.1, the edges of this tree",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", sn_versions={"sn1": N2N, "sn2": N2N},
        tags=["interop", "n2n"]),
    Scenario(
        "interop-n2n-fed",
        "a federation of a supernode of n2n 3.1.1 (sn1) and one of this "
        "tree (sn2), each edge knowing only one; a of n2n too",
        Site(["easy-kept"], supernodes=["sn1"], version=N2N),
        Site(["easy-changed"], supernodes=["sn2"]),
        "direct", sn_versions={"sn1": N2N}, tags=["interop", "n2n"]),
    Scenario(
        "interop-n2n-relayed",
        "hard-range / hard-range, a of n2n 3.1.1, the supernodes one of "
        "each: the frames go through the supernodes",
        Site(["hard-range"], version=N2N),
        Site(["hard-range"]),
        "relayed", sn_versions={"sn1": N2N}, tags=["interop", "n2n"]),
    Scenario(
        "interop-n2n-header-enc",
        "encrypted headers, a of n2n 3.1.1",
        Site(["easy-kept"], version=N2N), Site(["easy-changed"]),
        "direct", auth="header", tags=["interop", "n2n"]),
    Scenario(
        "same-lan",
        "both sites use 192.168.1.0/24, the edges at the same address",
        Site(["easy-kept"], lan="192.168.1.0/24"),
        Site(["easy-changed"], lan="192.168.1.0/24"),
        "direct"),
    Scenario(
        "tcp-tcp",
        "both edges reach the supernode over TCP only, which relays",
        Site(["easy-kept"], conf={"connection": {"connect_tcp": True}},
             expect_nat=".*"),
        Site(["easy-changed"], conf={"connection": {"connect_tcp": True}},
             expect_nat=".*"),
        "relayed", tags=["quick"]),
    Scenario(
        "tcp-udp",
        "one edge over TCP, the other over UDP, relayed between the two",
        Site(["easy-kept"], conf={"connection": {"connect_tcp": True}},
             expect_nat=".*"),
        Site(["easy-changed"]),
        "relayed"),
    Scenario(
        "hard-hard-threads",
        "relayed by supernodes that handle PACKETs on several threads",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", sn_conf={"daemon": {"threads": 3}}),
    Scenario(
        "easy-hard-threads",
        "as easy-hard, edges and supernodes with packet threads, so the "
        "edges' control messages go through the queue to the main thread",
        Site(["easy-kept"]), Site(["hard-range"]),
        "direct", conf={"daemon": {"threads": 3}},
        sn_conf={"daemon": {"threads": 3}}),
    Scenario(
        "header-enc",
        "encrypted headers, the supernodes know the community from a file",
        Site(["easy-kept"]), Site(["hard-range"]),
        "direct", auth="header", tags=["quick"]),
    Scenario(
        "userpw",
        "encrypted headers and user/password authentication; the "
        "supernodes start a second apart, with different key times",
        Site(["easy-kept"]), Site(["hard-range"]),
        "direct", auth="userpw", sn_start_gap=1.1, tags=["quick"]),
    Scenario(
        "userpw-pbkdf2",
        "as userpw, the users' keys made slowly of their passwords "
        "(auth.password_derivation = pbkdf2, the public keys at the "
        "supernodes by \"tools keygen USER PASSWORD pbkdf2\") and the "
        "cipher's key of the community's (community.key_derivation)",
        Site(["easy-kept"]), Site(["hard-range"]),
        "direct", auth="userpw", kdf=True),
    Scenario(
        "key-pbkdf2",
        "edges behind easy NATs, direct, the cipher's key made slowly of "
        "the community's key (community.key_derivation = pbkdf2), no users",
        Site(["easy-kept"]), Site(["easy-changed"]),
        "direct", kdf=True),
    Scenario(
        "userpw-relayed",
        "user/password authentication, relayed by the federation",
        Site(["hard-range"], supernodes=["sn1"]),
        Site(["hard-range"], supernodes=["sn2"]),
        "relayed", auth="userpw"),
    Scenario(
        "userpw-conf",
        "user/password authentication, the community and its users in "
        "configuration sections instead of a file",
        Site(["hard-range"], supernodes=["sn1"]),
        Site(["hard-range"], supernodes=["sn2"]),
        "relayed", auth="userpw", community_conf=True, tags=["quick"]),
    Scenario(
        "userpw-cli",
        "as userpw-conf, the community's sections on the command line "
        "(-O \"community nettest.cli.user=...\" for the supernodes, -O "
        "community.nettest.cli.key=... for the edges) but for the "
        "supernodes the edges are given; then a reload of a: what the "
        "command line set stays",
        Site(["easy-kept"], conf={"daemon": {"userid": 0, "groupid": 0}}),
        Site(["easy-changed"]),
        "direct", auth="userpw", community_cli=True, reload="a",
        tags=["quick"]),
    Scenario(
        "sn-tcp-burst",
        "as hard-hard, and 300 TCP connections to the supernode of a "
        "at once, held while the frames go: it stays up and relays",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", tcp_burst=300),
    Scenario(
        "sn-tcp-1100",
        "as sn-tcp-burst with 1100 connections, beyond the 1024 of "
        "select(), and the supernodes started with a soft limit of 1024 "
        "open files (systemd's): epoll, and the limit raised to the hard "
        "one",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", tcp_burst=1100, sn_nofile=1024),
    Scenario(
        "sn-ratelimit",
        "as hard-hard, the supernodes with supernode.rate_limit = 20, and "
        "a host on the internet flooding the supernode of a with pings "
        "and registrations of new communities (2000/s) while the frames "
        "go: it gets its burst and the rate, the edges stay relayed",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", sn_conf={"supernode": {"rate_limit": 20}}, flood=2000),
    Scenario(
        "sn-ratelimit-threads",
        "as sn-ratelimit, the supernodes with packet threads, which look "
        "up the sources out of tokens without a lock",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", sn_conf={"supernode": {"rate_limit": 20},
                            "daemon": {"threads": 3}}, flood=2000),
    Scenario(
        "sn-flood",
        "as sn-ratelimit without the limit: the flood is answered, the "
        "edges stay relayed all the same (what the limit is measured "
        "against)",
        Site(["hard-range"]), Site(["hard-range"]),
        "relayed", flood=2000),
    Scenario(
        "metrics-remote",
        "the supernodes and a public edge with management.metrics_bind, "
        "scraped from the internet as by a Prometheus elsewhere: only with "
        "the management password, and only the metrics",
        Site([], conf={"management": {"metrics_bind": "[::]:9645",
                                      "password": "scrape-me"}}),
        Site(["easy-kept"]),
        "direct", metrics_remote=True,
        sn_conf={"management": {"metrics_bind": "[::]:9645",
                                "password": "scrape-me"}}),
    Scenario(
        "spray",
        "mutated PDUs of the community at the supernodes, over UDP and "
        "TCP, and at b (no NAT) for 20s (fuzz-spray): all stay up, the "
        "edges direct after it",
        Site(["easy-kept"]), Site([]),
        "direct", spray=20, tags=["spray"]),
    Scenario(
        "spray-header-enc",
        "as spray, with encrypted headers: the sprayer has the "
        "community's keys and encrypts what it changed",
        Site(["easy-kept"]), Site([]),
        "direct", auth="header", spray=20, tags=["spray"]),
    Scenario(
        "spray-userpw",
        "as spray-header-enc, with user/password authentication (the "
        "sprayer has no user)",
        Site(["easy-kept"]), Site([]),
        "direct", auth="userpw", sn_start_gap=1.1, spray=20,
        tags=["spray"]),
    Scenario(
        "sn-tap",
        "an edge behind a NAT and the TAP device of its supernode "
        "(supernode.tap)",
        Site(["hard-range"], supernodes=["sn2"]),
        Site(on_supernode="sn2"),
        "relayed", tags=["quick"]),
    Scenario(
        "sn-tap-fed",
        "as sn-tap, the edge at the other supernode of the federation",
        Site(["easy-kept"], supernodes=["sn1"]),
        Site(on_supernode="sn2"),
        "relayed"),
    Scenario(
        "userpw-lockout",
        "user/password, a at sn1, b at sn2; then user b's line goes from "
        "sn1's community file only, and sn1 reloads: b is refused all over "
        "the federation (sn2 passes sn1's refusal of b's forwarded "
        "registration on, instead of its answer, which it held back), and "
        "cut off from a - it never gets the new header keys; then the line "
        "comes back, and b gets in",
        Site(["easy-kept"], supernodes=["sn1"]),
        Site(["easy-changed"], supernodes=["sn2"]),
        "direct", auth="userpw", lockout=("sn1",),
        # the supernodes keep root: on SIGHUP they read their files again,
        # which the user they drop to cannot reach under every workdir
        # (CI's is in /home/runner)
        sn_conf={"daemon": {"userid": 0, "groupid": 0}}),
    Scenario(
        "userpw-spoof",
        "user/password; then an edge of user b, with b's password, comes up "
        "with a's MAC: refused, and the supernodes keep a where it is - "
        "a user is not to take over another's MAC",
        Site(["easy-kept"]), Site(["easy-changed"]),
        "direct", auth="userpw", spoof=True),
    Scenario(
        "sn-tap-userpw",
        "as sn-tap-fed, with user/password authentication",
        Site(["easy-kept"], supernodes=["sn1"]),
        Site(on_supernode="sn2"),
        "relayed", auth="userpw"),
    Scenario(
        "sn-tap-failover",
        "as sn-tap-fed, the edge's supernode gets killed: it moves to the "
        "supernode that is the other edge",
        Site(["easy-kept"], supernodes=["sn1", "sn2"],
             conf={"connection": {"supernode_selection": "mac"}}),
        Site(on_supernode="sn2"),
        "relayed", failover="a"),
    Scenario(
        "tcp-fallback",
        "an edge on a network without UDP reaches its supernode over TCP",
        Site(["easy-kept"], block_udp=True, expect_nat="unknown"),
        Site([]),
        "relayed", tags=["quick"]),
    Scenario(
        "tcp-fallback-back",
        "as tcp-fallback, then UDP gets through again: back to UDP, and "
        "direct",
        Site(["easy-kept"], block_udp=True),
        Site([]),
        "direct", unblock_udp=True),
    Scenario(
        "tcp-fallback-back-threads",
        "as tcp-fallback-back, the edges with packet threads: they stop "
        "while on TCP, and start again back on UDP",
        Site(["easy-kept"], block_udp=True),
        Site([]),
        "direct", unblock_udp=True, conf={"daemon": {"threads": 3}}),
    Scenario(
        "lossy-direct",
        "edges behind easy NATs, direct; then their direct path loses 30% "
        "each way while the supernode's stays clean, as when one of two "
        "peering legs drops: through the supernode, and direct again once "
        "the loss stops (connection.p2p_max_loss)",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", lossy=30),
    Scenario(
        "sn-pong-lost",
        "edges behind easy NATs, direct; then the answers to a's pings from "
        "its supernode are lost for 75s, its registrations not: a stays "
        "there - one PONG lost had it register at the other supernode at "
        "the next sort",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", pong_lost=True),
    Scenario(
        "sn-names",
        "edges behind easy NATs; a is given its supernodes by name, which "
        "its host cannot resolve at first: it keeps running (it crashed at "
        "its first registration), registers once sn1's name resolves, and "
        "takes up sn2 once its name resolves later still (a name that did "
        "not resolve at the start was never tried again)",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", sn_names=True),
    Scenario(
        "sn-lossy",
        "edges behind easy NATs, direct, registering every 40s; then the "
        "answers to a's pings from its supernode are lost, its "
        "registrations not: once a's long-term counts take that way for "
        "lossy, and the other supernode for measurably better, a goes "
        "there and stays (some 15 minutes)",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", sn_lossy=True, tags=["slow"],
        conf={"connection": {"register_interval": 40}}),
    Scenario(
        "lossy-direct-threads",
        "as lossy-direct, the edges with packet threads, which ask the main "
        "thread for the probes",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", lossy=30, conf={"daemon": {"threads": 3}}),
    Scenario(
        "lossy-direct-fec",
        "as lossy-direct, with community.fec auto and p2p_max_loss 20 "
        "given: the loss of the frames themselves, which the peers' "
        "reports tell, takes them through the supernode within seconds - "
        "no probes needed for it; back with the probes, as without FEC",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", lossy=30, lossy_within=10,
        conf={"community": {"fec": "auto"},
              "connection": {"p2p_max_loss": 20}}),
    Scenario(
        "fec-lossy",
        "edges behind easy NATs, direct, with community.fec auto; then their "
        "direct path loses 10% each way, and they stay on it "
        "(p2p_max_loss auto, 0 with FEC): of pings over it, only those lost "
        "with their repair are to stay lost - some 2% instead of 19%; of a "
        "stream of big frames, at most 1% instead of 10%",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", fec_loss=10,
        # the loss is per datagram, as on a line: UDP GSO would have the
        # firewall drop a batch of them as one
        conf={"community": {"fec": "auto"},
              "connection": {"udp_gso": False}}),
    Scenario(
        "fec-oneway",
        "as fec-lossy, but after a while of nothing, frames go from a to b "
        "only: b, with nothing to send a, tells a of the loss on a report "
        "of its own, and a sends repairs - at most 3% lost instead of 10%",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", fec_oneway=10,
        conf={"community": {"fec": "auto"},
              "connection": {"udp_gso": False}}),
    Scenario(
        "peer-refresh",
        "edges behind easy NATs, direct, with community.fec auto (no probes "
        "of p2p_max_loss): frames from a to b for 15s, both ways for 15s, "
        "then none for 30s - a's frames go directly all the while, it asks "
        "b in time where only it sends, nothing where b's frames tell it "
        "that b is there, and nothing at all while nothing goes",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", peer_refresh=True,
        # n3n's default: a quarter of the 5s of the harness is no time
        # to ask in, the frames would go through the supernode after 2s
        conf={"community": {"fec": "auto"},
              "connection": {"register_interval": 20}}),
    Scenario(
        "peer-refresh-probes",
        "as peer-refresh, without FEC: p2p_max_loss is 20, its probes of "
        "the direct path wait for a REGISTER lost, which on the clean line "
        "none is - as many REGISTERs as with FEC (before, some 30 probes "
        "in 15s of frames)",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", peer_refresh=True,
        conf={"connection": {"register_interval": 20}}),
    Scenario(
        "fec-lossy-threads",
        "as fec-lossy, the edges with packet threads, which share what FEC "
        "keeps of each peer, and p2p_max_loss 0 given",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", fec_loss=10,
        conf={"community": {"fec": "auto"},
              "connection": {"p2p_max_loss": 0, "udp_gso": False},
              "daemon": {"threads": 3}}),
    Scenario(
        "load-direct-userpw",
        "edges behind easy NATs, direct, with user/password authentication "
        "and packet threads; a TCP stream from a to b as fast as it goes: "
        "the edges keep the direct path - their REGISTERs, overtaken by "
        "PACKETs stamped after them, are not taken for replays, and the "
        "busy path for a lossy one (connection.p2p_max_loss)",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", auth="userpw", load=15, conf={"daemon": {"threads": 3}}),
    Scenario(
        "load-relayed-userpw",
        "as load-direct-userpw, the edges behind hard NATs, relayed: they "
        "stay registered at their supernodes under the stream",
        Site(["hard-range"]),
        Site(["hard-range"]),
        "relayed", auth="userpw", load=15, conf={"daemon": {"threads": 3}}),
    Scenario(
        "tcp-fallback-userpw",
        "as tcp-fallback-back, with user/password authentication",
        Site(["easy-kept"], block_udp=True),
        Site([]),
        "direct", unblock_udp=True, auth="userpw"),
    Scenario(
        "tcp-port",
        "as tcp-fallback-back, the supernodes with UDP on 7654 and TCP on "
        "4443 only, the edges told so by tcp:// entries",
        Site(["easy-kept"], block_udp=True),
        Site([]),
        "direct", unblock_udp=True, sn_tcp_port=4443, tags=["quick"]),
    Scenario(
        "tcp-learned",
        "an edge knows sn2 only, learns sn1 from the federation, which takes "
        "UDP only, and prefers it (supernode_selection mac); then UDP stops "
        "getting through: over TCP it goes to sn2, not to sn1's UDP port",
        Site(["easy-kept"], supernodes=["sn2"],
             conf={"connection": {"supernode_selection": "mac"}}),
        Site([]),
        "direct", sn_udp_only=["sn1"], udp_lost=("a", "sn1", "sn2")),
    Scenario(
        "tcp-learned-refused",
        "as tcp-learned with four supernodes, the edge knowing sn3 only, "
        "sn2 and sn4 taking UDP only: over TCP it goes to sn3; sn3 gets "
        "killed, the edge goes round the learned ones, marking those that "
        "refuse it UDP only, and ends at sn1, the one with TCP",
        Site(["easy-kept"], supernodes=["sn3"],
             conf={"connection": {"supernode_selection": "mac"}}),
        Site([], supernodes=["sn1", "sn2"]),
        "direct", sn_count=4, sn_udp_only=["sn2", "sn4"],
        udp_lost=("a", None, "sn3"), failover="a", marked=["sn2", "sn4"]),
    Scenario(
        "tcp-only",
        "an edge given its supernodes as tcp:// only: over TCP from the "
        "start",
        Site(["easy-kept"], tcp_only=True, expect_nat="unknown"),
        Site([]),
        "relayed", sn_tcp_port=4443),
    Scenario(
        "tun-tap",
        "an edge with a TUN device (tuntap.type=tun) and one with a TAP "
        "device: the TUN edge builds the frames, both ways",
        Site(["easy-kept"], conf={"tuntap": {"type": "tun"}}),
        Site(["easy-changed"]),
        "direct", tags=["quick"]),
    Scenario(
        "tun-gateway",
        "a TUN edge with the TAP edge as its tuntap.gateway: an address "
        "outside the community, through the gateway edge",
        Site(["easy-kept"], conf={"tuntap": {"type": "tun"}}),
        Site(["easy-changed"]),
        "direct", gateway="b", tags=["quick"]),
    Scenario(
        "route-all",
        "a TAP edge with tuntap.route_all through the other one: its host's "
        "traffic through the tunnel, the edge's own outside, both edges "
        "direct as without",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", gateway="b", route_all=True, tags=["quick"]),
    Scenario(
        "route-all-switch",
        "tuntap.route_all without tuntap.gateway at the start: through the "
        "other edge once the management API or the page names it, and "
        "back, while the edges stay direct",
        Site(["easy-kept"]),
        Site(["easy-changed"]),
        "direct", gateway="b", route_all="switch", tags=["quick"]),
    Scenario(
        "route-all-reload",
        "tuntap.route_all without tuntap.gateway at the start, then the "
        "other edge as tuntap.gateway in the configuration file and a "
        "reload, and without it again",
        # a reload reads the file as the user the edge dropped to: in CI
        # the checkout, under the runner's home, is not readable for it
        Site(["easy-kept"], conf={"daemon": {"userid": 0, "groupid": 0}}),
        Site(["easy-changed"]),
        "direct", gateway="b", route_all="reload"),
    Scenario(
        "route-all-tun",
        "tuntap.route_all with a TUN edge, relayed: the same",
        Site(["hard-range"], conf={"tuntap": {"type": "tun"}}),
        Site(["hard-range"]),
        "relayed", gateway="b", route_all=True),
    Scenario(
        "exit-probe",
        "b is a's gateway, and its host forwards what comes from the tunnel "
        "and masquerades it: its probe through the host to the supernode "
        "and back comes back, and it announces itself as an exit "
        "(src/exit_probe.h), as a sees.  b's router keeps ports: one that "
        "maps all of b's UDP to one port (easy-changed) has no other for "
        "the probe's way to the supernode, the edge's own has it",
        Site(["easy-kept"]),
        Site(["easy-kept"]),
        "direct", gateway="b", exit="nat", tags=["quick"]),
    Scenario(
        "exit-probe-none",
        "as exit-probe, b's host without forwarding: its probe gets no "
        "answer, and it announces no exit",
        Site(["easy-kept"]),
        Site(["easy-kept"]),
        "direct", gateway="b", exit="none"),
    Scenario(
        "exit-set",
        "as exit-probe-none, with tuntap.exit = yes: announced as an exit "
        "all the same, as set",
        Site(["easy-kept"]),
        Site(["easy-kept"]),
        "direct", gateway="b", exit="yes"),
    Scenario(
        "tun-tun",
        "two edges with TUN devices, relayed: each finds the other's MAC "
        "from what it announces",
        Site(["hard-range"], conf={"tuntap": {"type": "tun"}}),
        Site(["hard-range"], conf={"tuntap": {"type": "tun"}}),
        "relayed"),
    Scenario(
        "ipv6-tap",
        "IPv6 inside the tunnel, two TAP edges with tuntap.address6 = "
        "auto: the kernels' neighbour discovery passes without "
        "filter.allow_multicast, a ping each way",
        Site(["easy-kept"]), Site(["easy-changed"]),
        "direct", inner6=True, tags=["quick", "ipv6"]),
    Scenario(
        "ipv6-tun-tap",
        "IPv6 inside the tunnel, a TUN edge (auto, prefix6 given) and a "
        "TAP edge with an address of its own in that prefix: the TUN edge "
        "asks for its MAC with a neighbour solicitation and answers the "
        "kernel's, a ping each way",
        Site(["easy-kept"], conf={"tuntap": {
            "type": "tun", "prefix6": "fd00:77::/64"}}),
        Site(["easy-changed"], conf={"tuntap": {
            "address6": "fd00:77::b0b/64"}}),
        "direct", inner6=True, tags=["quick", "ipv6"]),
    Scenario(
        "multicast",
        "both edges allow multicast (filter.allow_multicast): SSDP's group "
        "over IPv4 and IPv6, broadcast, and frames to multicast MACs - of "
        "IPv4, IPv6, NetBEUI and PROFINET's DCP - each way, but those to "
        "LLDP's, which the sender drops",
        Site(["easy-kept"]), Site(["easy-changed"]),
        "direct", conf={"filter": {"allow_multicast": True}}, inner6=True,
        multicast=True, tags=["ipv6"]),
    Scenario(
        "multicast-half",
        "only a allows multicast: b drops a's on the way in and its own on "
        "the way out, and counts them; broadcast passes, each way",
        Site(["easy-kept"], conf={"filter": {"allow_multicast": True}}),
        Site(["easy-changed"]),
        "direct", multicast=True, tags=["quick"]),
    Scenario(
        "multicast-tun",
        "a TUN edge and a TAP edge, both allowing multicast: the TUN edge "
        "builds the frames to SSDP's group and to the subnet's broadcast "
        "address, and takes them in, each way",
        Site(["easy-kept"], conf={"tuntap": {"type": "tun"}}),
        Site(["easy-changed"]),
        "direct", conf={"filter": {"allow_multicast": True}},
        multicast=True),
    Scenario(
        "ipv6-tun-tun",
        "IPv6 inside the tunnel, two TUN edges, relayed: each finds the "
        "other's MAC from the IPv4 address in its IPv6 one, a ping each "
        "way",
        Site(["hard-range"], conf={"tuntap": {"type": "tun"}}),
        Site(["hard-range"], conf={"tuntap": {"type": "tun"}}),
        "relayed", inner6=True, tags=["ipv6"]),
]


def _cross(arch):
    """An edge, and with some one supernode of the federation, of this
    tree built for arch, the rest the host's: what goes over the wire
    has to be the same, whatever the byte order and the versions of the
    ciphers"""
    tags = ["cross", "cross-" + arch]

    def cipher(name, compression="none"):
        return {"community": {"cipher": name, "compression": compression}}

    out = []
    for name, compression in (("AES", "none"), ("ChaCha20", "lzo"),
                              ("Speck", "none"), ("Twofish", "lzo"),
                              ("null", "none")):
        out.append(Scenario(
            "cross-{}-{}".format(arch, name.lower()),
            "a is this tree on {}, the rest on the host: {}{}, "
            "direct".format(arch, name, ", " + compression
                            if compression != "none" else ""),
            Site(["easy-kept"], version=arch), Site(["easy-changed"]),
            # frames of several cipher blocks, as the vector versions
            # take them, and a rest
            "direct", conf=cipher(name, compression), size=1000,
            tags=tags))
    out += [
        Scenario(
            "cross-{}-relayed".format(arch),
            "a and sn1 on {}: relayed between the byte orders, across the "
            "federation (b knows only sn2)".format(arch),
            Site(["hard-range"], supernodes=["sn1"], version=arch),
            Site(["hard-range"], supernodes=["sn2"]),
            "relayed", conf=cipher("AES"), sn_versions={"sn1": arch},
            tags=tags),
        Scenario(
            "cross-{}-header-enc".format(arch),
            "encrypted headers, a and sn1 on {}".format(arch),
            Site(["easy-kept"], version=arch), Site(["hard-range"]),
            "direct", auth="header", conf=cipher("Speck"),
            sn_versions={"sn1": arch}, tags=tags),
        Scenario(
            "cross-{}-userpw".format(arch),
            "user/password authentication, a and sn1 on {}, each edge at "
            "a supernode of its own".format(arch),
            Site(["easy-kept"], supernodes=["sn1"], version=arch),
            Site(["easy-changed"], supernodes=["sn2"]),
            "direct", auth="userpw", sn_start_gap=1.1,
            sn_versions={"sn1": arch}, tags=tags),
        Scenario(
            "cross-{}-tcp".format(arch),
            "a on {}, over TCP to its supernode".format(arch),
            Site(["easy-kept"], tcp_only=True, expect_nat="unknown",
                 version=arch),
            Site([]),
            "relayed", sn_tcp_port=4443, conf=cipher("ChaCha20"),
            sn_versions={"sn1": arch}, tags=tags),
        Scenario(
            "cross-{}-tun".format(arch),
            "a on {} with a TUN device, b with a TAP device: ARP and the "
            "Ethernet header from the TUN edge".format(arch),
            Site(["easy-kept"], conf={"tuntap": {"type": "tun"}},
                 version=arch),
            Site(["easy-changed"]),
            "direct", conf=cipher("AES"), tags=tags),
        Scenario(
            "cross-{}-sn-tap".format(arch),
            "sn2 on {} with a TAP device (supernode.tap), and an edge of "
            "the host's".format(arch),
            Site(["hard-range"], supernodes=["sn2"]),
            Site(on_supernode="sn2"),
            "relayed", sn_versions={"sn2": arch}, tags=tags),
    ]
    return out


for _arch in CROSS:
    SCENARIOS += _cross(_arch)

BY_NAME = {s.name: s for s in SCENARIOS}


def _versions_built(sc):
    versions = [site.version for site in sc.sites.values() if site.version]
    return all(version_built(v)
               for v in versions + list(sc.sn_versions.values()))


def select(patterns):
    """Scenarios by name, fnmatch pattern or @tag; for none all but those
    tagged limits, which show what n3n cannot do (yet), and fail, those
    tagged slow, which take minutes, and the
    interop and cross ones of versions not built (tests/netns/versions.sh)"""
    import fnmatch
    if not patterns:
        return [s for s in SCENARIOS if not s.tags & {"limits", "slow"}
                and (not s.tags & {"interop", "cross"} or _versions_built(s))]
    out = []
    for pat in patterns:
        if pat.startswith("@"):
            found = [s for s in SCENARIOS if pat[1:] in s.tags]
        else:
            found = [s for s in SCENARIOS if fnmatch.fnmatch(s.name, pat)]
        if not found:
            raise KeyError(pat)
        out += [s for s in found if s not in out]
    return out
