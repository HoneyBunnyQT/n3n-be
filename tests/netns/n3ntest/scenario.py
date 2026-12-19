#
# Copyright (C) Honey Bunny QT
# SPDX-License-Identifier: AGPL-3.0-only
#
"""One test scenario: the network, the n3n daemons, the traffic, the checks

The network of a scenario:

                         "internet" 203.0.113.0/24 (a bridge)
       +-----------+-----------+----------+-----------+
      sn1         sn2       router a    router b    (an edge without NAT
   .1:7654      .2:7654       .11         .12        sits here, at .101+)
      federated supernodes      |           |
                             [more NAT   [more NAT
                              layers]     layers]
                                |           |
                             edge a      edge b
                         10.99.0.1/24  10.99.0.2/24  (the VPN)

A run of a scenario:

 1. build the namespaces, links and NAT rulesets
 2. start the supernodes, then the edges, and wait until they registered
 3. wait until each edge sorted its NAT into the expected class
 4. send a trickle of frames (the warm-up flow) until the edges reach each
    other directly - or, where they should not, watch that they stay
    relayed for a while
 5. send a counted burst of frames (the measured flow) and compare what
    arrived, and the edges' and supernodes' counters, with the path
    expected
 6. stop everything; a daemon that died or did not stop cleanly fails it
"""

import json
import os
import random
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from . import nat, promtext
from .lab import Lab, LabError, describe_exit, run, wait_for
from .node import (Edge, Events, MgmtError, N2nEdge, N2nSupernode, Supernode,
                   cli_options, stats_delta, write_conf)

INET_NET = "203.0.113.{}"
INET_PREFIX = 24
# with Scenario(ipv6=True), the "internet" has IPv6 too (RFC 3849)
INET6_NET = "2001:db8::{}"
INET6_PREFIX = 64
# the IPv6 network of each site behind a router, routed, not translated
SITE6_NET = "2001:db8:{}::{}"
OVERLAY_NET = "10.99.0.{}"
OVERLAY_PREFIX = 24
# beyond the community, for tuntap.gateway (TEST-NET-1, RFC 5737)
GATEWAY_NET = "192.0.2.0/24"
GATEWAY_TARGET = "192.0.2.1"
EDGE_PORT = 50001
SN_PORT = 7654
TRAFFIC_PORT = 9000
COMMUNITY = "nettest"
KEY = "nettest-secret"
FEDERATION = "nettestfed"
PASSWORD = "nettest-password"

FLOW_WARM = 1
FLOW_MEAS = 2
FLOW_HOLD = 3
FLOW_ROAM = 4       # across a move or an outage
FLOW_IDLE = 5       # after a pause in an outage
FLOW_FEC = 6        # big frames over a lossy way, see fec_phase()
FLOW_LOAD = 7       # a TCP stream as fast as it goes, see load_phase()
# seconds of frames after the move, see Scenario.roam
ROAM_WATCH = 30
# and after the supernodes are gone, see Scenario.outage: longer than
# REGISTRATION_TIMEOUT (60s) and a purge round (30s)
OUTAGE_WATCH = 90
# Why edges behind hard NATs on both sides may go direct after all: an edge
# that knows its NAT is hard, while the peer's REGISTERs do not tell the
# peer's class yet (or never do, from an older version), opens a pool of
# sockets towards it (connection.punch_sockets), each with a random public
# port, and now and then one of them meets the port the peer's NAT opened.
LUCKY_HARD_HARD = "hard NATs on both sides, but a socket of the pool " \
    "towards a peer whose class is not known yet may meet its port"
# what drops IPv4 fragments, before the defragmentation of conntrack
NOFRAG = """table ip nofrag {
    chain pre {
        type filter hook prerouting priority -450; policy accept;
        ip frag-off & 0x3fff != 0 counter drop
    }
}
"""

TRAFFIC_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "traffic.py")
MCAST_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "mcast.py")
# SSDP's (DLNA, UPnP) group and port, for IPv4 and site-local IPv6
MCAST_GROUP4 = "239.255.255.250"
MCAST_GROUP6 = "ff05::c"
MCAST_PORT = 1900
BCAST_PORT = 1901


# A supernode's firewall that lets nothing in over IPv6 but neighbour
# discovery
SN_BLOCK6 = """table ip6 block6 {
    chain input {
        type filter hook input priority 0; policy accept;
        icmpv6 type { nd-neighbor-solicit, nd-neighbor-advert } accept
        iifname "eth0" drop
    }
}
"""

# What an airport's network lets out: no UDP but DNS (the overlay, on
# n3n0, is not the airport's)
# The direct path to a peer at {peer} losing {pct} percent each way
LOSSY = """table inet lossy {{
    chain output {{
        type filter hook output priority 0; policy accept;
        ip daddr {peer} numgen random mod 100 < {pct} drop
    }}
    chain input {{
        type filter hook input priority 0; policy accept;
        ip saddr {peer} numgen random mod 100 < {pct} drop
    }}
}}
"""

# the answers to a's pings from a supernode lost - its PEER_INFOs, by the
# packet type in the low 5 bits of the flags, after version and ttl -,
# its REGISTER_SUPER_ACKs not, see pong_lost_phase() and sn_lossy_phase()
SN_PONGS_LOST = """table inet {table} {{
    chain input {{
        type filter hook input priority 0; policy accept;
        ip saddr {sn} udp sport {port} @th,88,8 & 0x1f == 10 drop
    }}
}}
"""

# a's REGISTERs to b counted - packet type 1 in the low 5 bits of the
# flags, after version and ttl -, see peer_refresh_phase()
REGISTERS_COUNTED = """table inet refresh {{
    chain output {{
        type filter hook output priority 0; policy accept;
        ip daddr {peer} udp dport {port} @th,88,8 & 0x1f == 1 counter
    }}
}}
"""

# a's way to b cut, both ways, see outage_phase()
QUIET = """table inet quiet {{
    chain output {{
        type filter hook output priority 0; policy accept;
        ip daddr {peer} drop
    }}
    chain input {{
        type filter hook input priority 0; policy accept;
        ip saddr {peer} drop
    }}
}}
"""

AIRPORT = """table inet airport {
    chain output {
        type filter hook output priority 0; policy accept;
        oifname != "eth0" accept
        udp dport 53 accept
        meta l4proto udp drop
    }
}
"""

# The exit edge's host as one sets it up (see Scenario(exit="nat")): what
# comes from the tunnel goes out masqueraded
EXIT_NAT = """table ip exit {
    chain postrouting {
        type nat hook postrouting priority srcnat; policy accept;
        iifname "n3n0" oifname "eth0" masquerade
    }
}
"""


class Site:
    """An edge, and the NAT routers in front of it, outermost first.  Or,
    with on_supernode, the TAP device of that supernode (supernode.tap):
    no edge daemon, no NAT.  With block_udp, the edge cannot send UDP, as
    on some airport networks (see connection.tcp_fallback)."""

    def __init__(self, nat=(), lan=None, supernodes=("sn1", "sn2"),
                 conf=None, expect_nat=None, on_supernode=None,
                 block_udp=False, tcp_only=False, sn_family=4, no_ipv6=False,
                 link_mtu=None, drop_fragments=False, version=None,
                 beside=None):
        self.on_supernode = on_supernode
        # an edge of its own on that supernode's host: its namespace and
        # address, no NAT - it reaches that supernode on its own address
        self.beside = beside
        # another version of n3n for this edge, as tests/netns/versions.sh
        # built it (interop): its NAT class is not checked, older ones do
        # not tell it.  Or this tree for another CPU, under qemu-user
        # (versions.sh cross): checked as this tree
        self.version = version
        # the MTU of the link between the edge and its (innermost) router,
        # as of a PPPoE or mobile link: larger packets get fragmented, or,
        # with DF, dropped with an ICMP "fragmentation needed"
        self.link_mtu = link_mtu
        # the router drops IPv4 fragments, as some firewalls do: a path
        # that takes no packet larger than its MTU at all
        self.drop_fragments = drop_fragments
        # with Scenario(ipv6=True): this site has IPv4 only all the same
        self.no_ipv6 = no_ipv6
        # the address family the edge knows its supernodes by: 4, 6, or
        # 46 for both, each supernode twice (6 and 46 need
        # Scenario(ipv6=True))
        self.sn_family = sn_family
        self.block_udp = block_udp
        # the edge gets its supernodes as tcp://, at their TCP port
        self.tcp_only = tcp_only
        self.nat = list(nat)
        self.lan = lan                  # subnet of the innermost LAN
        self.supernodes = list(supernodes)
        self.conf = conf or {}          # {section: {option: value}}
        # the NAT class the edge should see, as a regular expression; by
        # default the one its NAT routers give, see nat.expected_class()
        self.expect_nat = expect_nat


class Scenario:
    def __init__(self, name, desc, a, b, expect, traffic="both",
                 tags=(), conf=None, connect_timeout=None, failover=None,
                 sn_conf=None, auth=None, community_conf=False,
                 community_cli=False,
                 unblock_udp=False, sn_tcp_port=None, gateway=None,
                 route_all=False,
                 ipv6=False, max_moves=None, delay6=None, sn_block6=False,
                 roam=None, roam_max_gap=None, roam_direct=True,
                 size=None, outage=False, outage_then=None,
                 outage_max_gap=None, reload=None, sn_versions=None,
                 direct_ok=None, sn_peer_family=4, sn_start_gap=0,
                 tcp_burst=0, spray=0, sn_nofile=None, sn_udp_only=(),
                 udp_lost=None, sn_count=2, marked=(), inner6=False,
                 multicast=False, lossy=0, spoof=False, lockout=False,
                 fec_loss=0, load=0, exit=None, flood=0,
                 metrics_remote=False, loss_counts=False, other_dev=None,
                 pong_lost=False, sn_lossy=False, fec_oneway=0,
                 peer_refresh=False, sn_names=False, lossy_within=None,
                 kdf=False):
        self.name = name
        self.desc = desc
        self.sites = {"a": a, "b": b}
        self.expect = expect            # "direct" or "relayed"
        self.traffic = traffic          # "both", "a2b" or "b2a"
        self.tags = set(tags)
        self.conf = conf or {}          # for all edges
        self.sn_conf = sn_conf or {}    # for all supernodes
        # None, "header" (header encryption: the supernodes know the
        # community from a community file) or "userpw" (also user/password
        # authentication: the file lists a user for each edge)
        self.auth = auth
        # With auth: the supernodes have the community, and its users, in
        # a [community NAME] section of their configuration instead of the
        # file, and the edges have theirs in such a section too
        self.community_conf = community_conf or community_cli
        # the community's sections on the command line, as -O, an instance
        # name with a dot (see cli_options())
        self.community_cli = community_cli
        self.connect_timeout = connect_timeout
        # After the warm-up, kill (SIGKILL) the supernode this site's edge
        # is registered at, and measure once the edges moved to the other
        self.failover = failover
        # Once the edges of block_udp sites are on TCP, let UDP through
        # again and wait for them to go back to it
        self.unblock_udp = unblock_udp
        # After the warm-up, with frames going both ways, the direct path
        # between the edges loses this many percent of the packets each way
        # (at site a): the edges are to send through the supernode, and
        # once the loss stops, directly again (connection.p2p_max_loss)
        self.lossy = lossy
        # After the warm-up, the answers to a's pings from the supernode it
        # is registered at are lost for a while, its registrations not: a
        # stays there, see pong_lost_phase()
        self.pong_lost = pong_lost
        # After the warm-up, the answers to a's pings from the supernode it
        # is registered at are lost, the other one's not: once the
        # long-term counts take that way for lossy and the other one for
        # measurably better, a goes there, see sn_lossy_phase() (minutes:
        # tag it slow)
        self.sn_lossy = sn_lossy
        # After the warm-up, the direct path between the edges loses this
        # many percent each way (at site a), and the edges stay on it: of
        # pings over it, with community.fec in conf, those lost alone are
        # undone by the copy in the next PACKET, see fec_phase()
        self.fec_loss = fec_loss
        # After the warm-up, the direct path between the edges loses this
        # many percent each way, nothing goes for a while, then frames
        # from a to b only: b has nothing to send a report of a's loss
        # with, and is to send one of its own, see fec_oneway_phase()
        self.fec_oneway = fec_oneway
        # After the warm-up, frames from a to b, then both ways, then none:
        # the frames are to go directly all the while, not through the
        # supernode as b counts for idle at a now and then, and no REGISTERs
        # to b while nothing goes - see peer_refresh_phase()
        self.peer_refresh = peer_refresh
        # a is given its supernodes by name, which its host cannot resolve
        # at first: a starts all the same, and registers once the name of
        # sn1 resolves; the one of sn2 resolves later still, and a is to
        # take it up - see sn_names_start(), sn_names_phase()
        self.sn_names = sn_names
        # with lossy: through the supernode within so many seconds of the
        # loss starting, None for no limit - see lossy_phase()
        self.lossy_within = lossy_within
        # the edges make the cipher's key of the community's slowly
        # (community.key_derivation = pbkdf2), and with users and passwords
        # their own of the password (auth.password_derivation), the users'
        # public keys made the same way - which the supernodes need not
        # know of
        self.kdf = kdf
        # After the warm-up, a TCP stream from a to b through the tunnel, as
        # fast as it goes, for this many seconds: the edges are to keep the
        # path they are on - not take a busy direct path for a lossy one
        # (the probes of connection.p2p_max_loss), and keep registered
        self.load = load
        # After the warm-up, another edge of a user of the community (b's,
        # with b's password) comes up with a's MAC: the supernodes are to
        # refuse it, and to keep a where it is (auth="userpw")
        self.spoof = spoof
        # After the warm-up, user b's line goes from sn1's community file
        # (each supernode has its own copy), and sn1 reloads: b is to be
        # refused all over the federation, also at sn2, where it is
        # registered; then the line comes back, and b is to get in again
        self.lockout = lockout
        # The supernodes take UDP on SN_PORT and TCP on this port
        # (connection.bind udp:// and tcp://), and the edges know it
        # (community.supernode tcp://)
        self.sn_tcp_port = sn_tcp_port
        # The site whose edge is the other one's tuntap.gateway: it holds
        # GATEWAY_TARGET, outside the community, which the other pings
        self.gateway = gateway
        # The other edge routes all of its host's traffic through the
        # gateway's (tuntap.route_all): its own traffic is to stay outside,
        # the rest to go through the tunnel, see check_route_all().  With
        # "switch", it starts without tuntap.gateway and is switched to it
        # and back while it runs, see check_route_all_switch(); with
        # "reload" also by a reload of its configuration file
        self.route_all = route_all
        # Whether the gateway's edge is an exit to the internet, as it
        # announces (src/exit_probe.h), see check_exit(): "nat" - its host
        # forwards what comes from the tunnel and masquerades it, which the
        # probe finds; "none" - it does not, which the probe finds too;
        # "yes" - tuntap.exit = yes, without forwarding
        self.exit = exit
        # The "internet", the supernodes and the edges on it without NAT
        # have IPv6 next to IPv4 (dual stack)
        self.ipv6 = ipv6
        # IPv6 inside the tunnel: tuntap.address6 = auto on the edges (a
        # site's conf may give another), a ping each way, see check_inner6()
        self.inner6 = inner6
        # Multicast and broadcast each way, against each edge's
        # filter.allow_multicast, see check_multicast()
        self.multicast = multicast
        # At most this many times an edge may move its peer to another
        # address ("peer ... changed" in its log) once they are direct
        self.max_moves = max_moves
        # Milliseconds more for IPv6 than IPv4 on the way out of each site
        # (its router's wan): IPv4 has the shorter round trip
        self.delay6 = delay6
        # The supernodes' firewalls drop what comes to them over IPv6
        self.sn_block6 = sn_block6
        # The site whose edge moves to another network while frames flow
        # both ways, as a laptop from one WiFi to another: its eth0 goes
        # down, eth1 up, behind a router of its own (a NAT of the kind of
        # the site's first one).  Then the longest time without a frame,
        # each way, should be at most roam_max_gap seconds.
        self.roam = roam
        self.roam_max_gap = roam_max_gap
        # whether the edges have to be direct again within ROAM_WATCH
        self.roam_direct = roam_direct
        # The size of the test frames' UDP payload, instead of --size
        self.size = size
        # After the warm-up, all supernodes are killed while frames flow
        # both ways for OUTAGE_WATCH seconds; outage_then is what happens
        # 10s into it: ("roam", site) moves the edge to its other network
        # (roam must name it too), ("restart", site) restarts the edge,
        # ("idle", seconds) stops the frames for that long, then sends
        # again: the longest gap then counts from the first one sent again.
        # The longest gap each way should be at most outage_max_gap seconds
        # (None: reported only).
        self.outage = outage
        self.outage_then = outage_then
        self.outage_max_gap = outage_max_gap
        # After the warm-up, the configuration of this site's edge loses
        # the supernode it is registered at and gets another description,
        # and the edge gets SIGHUP: it should apply both while it runs,
        # and move to the other supernode
        self.reload = reload
        # {supernode: version}: those supernodes another version of n3n,
        # as tests/netns/versions.sh built it (interop); the edges' NAT
        # class is not checked then, older supernodes do not tell it.  Or
        # this tree for another CPU (cross), checked as this tree
        self.sn_versions = sn_versions or {}
        # expected relayed, but direct by luck is fine too (why, as a
        # string): the rest of the checks then go for direct, and the
        # scenario passes with a plus (PASS+).  By default so for edges
        # behind hard NATs on both sides, see LUCKY_HARD_HARD; False for
        # none at all.
        if direct_ok is None and expect == "relayed" and \
                all(nat.is_hard(s.nat) for s in self.sites.values()):
            direct_ok = LUCKY_HARD_HARD
        self.direct_ok = direct_ok or None
        # how the supernodes know each other (supernode.peer): 4, 6, or
        # 46 for both addresses of each (6 and 46 need ipv6)
        self.sn_peer_family = sn_peer_family
        # seconds between the starts of the supernodes: each takes the
        # second it started in as its key time (user/password), so they
        # start out with different ones and have to agree on the newer
        self.sn_start_gap = sn_start_gap
        # this many TCP connections to the supernode a is registered at,
        # opened at once after the warm-up and held while the frames go:
        # it is to stay up and pass them
        self.tcp_burst = tcp_burst
        # the soft limit of open files the supernodes start with, as under
        # systemd (1024): with epoll, they are to raise it themselves
        self.sn_nofile = sn_nofile
        # After the warm-up, tests/fuzz/fuzz-spray sends mutated PDUs for
        # this many seconds at the supernodes, over UDP and TCP, and at
        # the edges without NAT: the daemons are to stay up, and the
        # frames to go through after it
        self.spray = spray
        # A host on the internet floods the supernode a is at, from the
        # warm-up's end until the measured flow is through, at this many
        # PDUs a second: pings and registrations of new communities, which
        # cost the supernode work and are answered (with sn_conf's
        # supernode.rate_limit, only as far as that lets it)
        self.flood = flood
        # The daemons with management.metrics_bind (sn_conf, a site's conf)
        # are scraped from the "internet" as a Prometheus elsewhere would:
        # only with the management password, only /metrics
        self.metrics_remote = metrics_remote
        # On a clean line, what the edges count as lost long term
        # (src/loss_count.h) - to the peers on the warm direct path, to the
        # supernodes - stays near nothing
        self.loss_counts = loss_counts
        # After the warm-up, another TAP device (as another edge's or VPN's)
        # comes up with an address in this site's edge's namespace, and goes
        # again: no change of the edge's network, which it is not to take
        # for one (src/netwatch.c)
        self.other_dev = other_dev
        # These supernodes take UDP only (connection.bind udp://), no TCP
        self.sn_udp_only = set(sn_udp_only)
        # (site, first, then): after the warm-up, once the site's edge is
        # at the supernode first (None: at any it learned, not one of its
        # own), UDP stops getting through on its network (as with
        # Site(block_udp)); the edge is to go on over TCP, at the supernode
        # then, without marking any as reached over UDP only on the way.
        # The frames are relayed from then on: expect is for the warm-up.
        self.udp_lost = udp_lost
        # the supernodes the edge of udp_lost's site may mark as reached
        # over UDP only by the end (learned ones without TCP at their UDP
        # port), each at most once; it marks none other.  Whether it comes
        # to one depends on the order it tries the learned ones in.
        self.marked = list(marked)
        # how many supernodes: sn1, sn2, ...
        self.sn_count = sn_count

    def directions(self):
        return {
            "both": [("a", "b"), ("b", "a")],
            "a2b": [("a", "b")],
            "b2a": [("b", "a")],
        }[self.traffic]

    def nat_summary(self):
        def site(s):
            return "+".join(s.nat) if s.nat else "public"
        return "{} / {}".format(site(self.sites["a"]), site(self.sites["b"]))


# Other versions of n3n, see tests/netns/versions.sh
VERSIONS = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "versions")


def sn_name(sn):
    """The name a supernode is given by, see Scenario.sn_names"""
    return "{}.n3ntest.test".format(sn)


def version_built(version):
    return any(os.path.exists(os.path.join(VERSIONS, version, b))
               for b in ("n3n-be-edge", "n3n-edge")) or is_n2n(version)


def is_n2n(version):
    """Whether the version is one of n2n, which versions.sh built"""
    return bool(version) and os.path.exists(
        os.path.join(VERSIONS, version, "edge"))


def is_cross(version):
    """Whether the version is this tree for another CPU, under qemu-user
    (versions.sh cross)"""
    return bool(version) and os.path.exists(
        os.path.join(VERSIONS, version, "ARCH"))


def is_other(version):
    """Whether the version is another one than this tree's: an older n3n
    or n2n (interop), not this tree for another CPU"""
    return bool(version) and not is_cross(version)


class Settings:
    """What the command line sets for all scenarios"""

    def binary(self, role, version=None):
        """The binary of a role, "edge" or "supernode": this tree's
        (n3n-be-edge), or another version's by its own name - n3n-be-edge
        (n3n-be from 2026-10-25 on), n3n-edge (n3n, n3n-be before) or n2n's
        edge"""
        if not version:
            return os.path.join(self.topdir, "apps", "n3n-be-" + role)
        if not version_built(version):
            raise LabError("version {} is not built: tests/netns/versions.sh "
                           "build {} REF".format(version, version))
        if is_n2n(version):
            return os.path.join(self.versions, version, role)
        be = os.path.join(self.versions, version, "n3n-be-" + role)
        if os.path.exists(be):
            return be
        return os.path.join(self.versions, version, "n3n-" + role)

    def __init__(self, topdir, workdir, register_interval=5, punch_ports=128,
                 frames=500, rate=200, size=64, loss=0.01, verbose=2,
                 connect_timeout=90, relay_observe=None, wrap=(),
                 spray_seconds=None, spray_seed=None):
        self.topdir = topdir
        self.workdir = workdir
        self.edge_bin = os.path.join(topdir, "apps", "n3n-be-edge")
        self.sn_bin = os.path.join(topdir, "apps", "n3n-be-supernode")
        self.versions = VERSIONS
        self.register_interval = register_interval
        self.punch_ports = punch_ports
        self.frames = frames
        self.rate = rate
        self.size = size
        self.loss = loss
        self.verbose = verbose
        self.connect_timeout = connect_timeout
        # How long relayed edges are watched for going direct: some rounds
        # of registration, by default
        self.relay_observe = relay_observe or 4 * register_interval + 2
        self.wrap = list(wrap)
        # the scenarios tagged spray: how long instead of their own time,
        # and the seed of fuzz-spray instead of a random one (to repeat a
        # run)
        self.spray_seconds = spray_seconds
        self.spray_seed = spray_seed


class Check:
    def __init__(self, name, ok, detail):
        self.name = name
        self.ok = ok
        self.detail = detail

    def as_dict(self):
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


class Run:
    def __init__(self, scenario, settings, prefix, log=None):
        self.sc = scenario
        # what the checks go for: the scenario's, or direct after all, see
        # Scenario.direct_ok
        self.expect = scenario.expect
        self.st = settings
        self.prefix = prefix
        self.workdir = os.path.join(settings.workdir, scenario.name)
        self.lab = Lab(prefix, self.workdir)
        self.log_fn = log or (lambda msg: None)
        self.supernodes = {}
        self.edges = {}
        self.receivers = {}
        self.routers = {}
        self.checks = []
        self.killed = set()
        self.reported_dead = set()
        self.result = {
            "scenario": scenario.name,
            "desc": scenario.desc,
            "nat": scenario.nat_summary(),
            "expect": scenario.expect,
            "traffic": scenario.traffic,
        }
        self.t0 = time.monotonic()
        self.flood = None               # sc.flood under way, see flood_start()

    def log(self, msg):
        self.log_fn("[{} {:5.1f}s] {}".format(
            self.sc.name, time.monotonic() - self.t0, msg))

    def check(self, name, ok, detail):
        self.checks.append(Check(name, bool(ok), detail))
        self.log("{} {}: {}".format("ok  " if ok else "FAIL", name, detail))
        return ok

    # 1. The network

    def build(self):
        lab = self.lab
        if (self.sc.ipv6 or self.sc.inner6) \
                and not os.path.exists("/proc/sys/net/ipv6"):
            raise LabError("this kernel has no IPv6 (see tests/netns/uml.sh)")
        # n2n has no IPv6 at all
        versioned = [v for v in list(self.sc.sn_versions.values()) +
                     [s.version for s in self.sc.sites.values()]
                     if is_other(v) and not is_n2n(v)]
        if versioned and not os.path.exists("/proc/sys/net/ipv6"):
            # 3.4.6 sends to IPv4 peers as IPv4-mapped IPv6 addresses
            raise LabError("this kernel has no IPv6, which older versions "
                           "need (see tests/netns/uml.sh)")
        inet = lab.netns("inet")
        lab.bridge(inet, "br0")
        lab.addr(inet, "br0", "{}/{}".format(INET_NET.format(254),
                                             INET_PREFIX))
        if self.sc.ipv6:
            lab.addr(inet, "br0", "{}/{}".format(INET6_NET.format("fe"),
                                                 INET6_PREFIX))
            # the "internet" routes each site's IPv6 network to its router
            lab.sysctl(inet, "net.ipv6.conf.all.forwarding", 1)
        self.inet = inet

        for i in range(1, self.sc.sn_count + 1):
            name = "sn{}".format(i)
            ns = lab.netns(name)
            lab.veth(inet, "x-" + name, ns, "eth0")
            lab.enslave(inet, "x-" + name, "br0")
            ip = INET_NET.format(i)
            lab.addr(ns, "eth0", "{}/{}".format(ip, INET_PREFIX))
            self.supernodes[name] = {"ns": ns, "ip": ip}
            if self.sc.ipv6:
                ip6 = INET6_NET.format(i)
                lab.addr(ns, "eth0", "{}/{}".format(ip6, INET6_PREFIX),
                         nodad=True)
                self.supernodes[name]["ip6"] = ip6
                self._route6(ns, "default", INET6_NET.format("fe"))
                if self.sc.sn_block6:
                    lab.nft(ns, SN_BLOCK6, name + "-block6")

        for i, (sname, site) in enumerate(sorted(self.sc.sites.items())):
            self._build_site(i, sname, site)
            if self.sc.roam == sname:
                self._build_roam(i, sname, site)

    def _build_site(self, i, sname, site):
        lab = self.lab
        if site.on_supernode:
            sn = self.supernodes[site.on_supernode]
            lab.sysctl(sn["ns"], "net.ipv6.conf.default.disable_ipv6", 1,
                       optional=True)
            self.edges[sname] = {
                "ns": sn["ns"],
                "ip": sn["ip"],
                "index": i,
                "overlay": OVERLAY_NET.format(i + 1),
                "mac": "02:00:00:99:00:{:02x}".format(i + 1),
                "on_supernode": site.on_supernode,
            }
            return
        if site.beside:
            sn = self.supernodes[site.beside]
            self.edges[sname] = {
                "ns": sn["ns"],
                "ip": sn["ip"],
                "index": i,
                "overlay": OVERLAY_NET.format(i + 1),
                "mac": "02:00:00:99:00:{:02x}".format(i + 1),
                "expect_nat": ".*",
            }
            return
        up_ns, up_if = self.inet, "x-" + sname
        up_bridge = True
        up_net = None
        layers = site.nat
        ctx = {sn: v["ip"] for sn, v in self.supernodes.items()}

        for depth, kind_name in enumerate(layers):
            kind = nat.KINDS[kind_name]
            ns = lab.netns("{}-r{}".format(sname, depth))
            lab.sysctl(ns, "net.ipv4.ip_forward", 1)
            lab.veth(up_ns, up_if, ns, "wan")
            if up_bridge:
                lab.enslave(up_ns, up_if, "br0")
                # .11, .12, ... and further addresses at +20, +40
                wan = [INET_NET.format(11 + i + 20 * k)
                       for k in range(kind.wan_addrs)]
                for w in wan:
                    lab.addr(ns, "wan", "{}/{}".format(w, INET_PREFIX))
            else:
                if kind.wan_addrs > 1:
                    raise LabError("{} only works as the outermost NAT"
                                   .format(kind_name))
                lab.addr(up_ns, up_if, "{}/24".format(up_net.format(1)))
                wan = [up_net.format(2)]
                lab.addr(ns, "wan", "{}/24".format(wan[0]))
                lab.route(ns, "default", up_net.format(1))
            if self.sc.ipv6 and not site.no_ipv6:
                # IPv6 is routed, not translated: the site's own /64
                # behind the router's stateful firewall (nat.ruleset)
                if not up_bridge:
                    raise LabError("ipv6 takes one NAT layer at most")
                wan6 = INET6_NET.format(11 + i)
                lab.addr(ns, "wan", "{}/{}".format(wan6, INET6_PREFIX),
                         nodad=True)
                lab.sysctl(ns, "net.ipv6.conf.all.forwarding", 1)
                self._route6(ns, "default", INET6_NET.format("fe"))
                self._route6(self.inet, SITE6_NET.format(i + 1, "") +
                             "/64", wan6)
                if self.sc.delay6:
                    self._delay6(ns, "wan", self.sc.delay6)
            lab.nft(ns, nat.ruleset(kind, wan, ctx),
                    "{}-r{}".format(sname, depth))
            self.routers["{}-r{}".format(sname, depth)] = ns

            last = depth == len(layers) - 1
            if last and site.lan:
                base = site.lan.split("/")[0].rsplit(".", 1)[0]
            else:
                base = "10.{}.{}".format(i + 1, depth)
            up_net = base + ".{}"
            up_ns, up_if, up_bridge = ns, "lan", False

        ns = lab.netns(sname)
        lab.veth(up_ns, up_if, ns, "eth0")
        if up_bridge:
            lab.enslave(up_ns, up_if, "br0")
            ip = INET_NET.format(101 + i)
            lab.addr(ns, "eth0", "{}/{}".format(ip, INET_PREFIX))
            if self.sc.ipv6 and not site.no_ipv6:
                lab.addr(ns, "eth0", "{}/{}".format(
                    INET6_NET.format(101 + i), INET6_PREFIX), nodad=True)
                # as a LAN with a default route has: the edges find each
                # other by IPv4 multicast too (local_discovery), not only
                # by IPv6
                run(["ip", "-n", ns, "route", "add", "224.0.0.0/4",
                     "dev", "eth0"])
                self._route6(ns, "default", INET6_NET.format("fe"))
        else:
            lab.addr(up_ns, up_if, "{}/24".format(up_net.format(1)))
            ip = up_net.format(2)
            lab.addr(ns, "eth0", "{}/24".format(ip))
            lab.route(ns, "default", up_net.format(1))
            if site.link_mtu:
                for n, dev in ((up_ns, up_if), (ns, "eth0")):
                    run(["ip", "-n", n, "link", "set", dev, "mtu",
                         str(site.link_mtu)])
            if site.drop_fragments:
                lab.nft(up_ns, NOFRAG, sname + "-nofrag")
            if self.sc.ipv6 and not site.no_ipv6:
                lab.addr(up_ns, up_if, "{}/64".format(
                    SITE6_NET.format(i + 1, "1")), nodad=True)
                lab.addr(ns, "eth0", "{}/64".format(
                    SITE6_NET.format(i + 1, "2")), nodad=True)
                self._route6(ns, "default", SITE6_NET.format(i + 1, "1"))
        # The TAP device comes up without IPv6, so no neighbour discovery
        # or MLD frames get counted alongside the test frames - but where
        # the test is IPv6 inside the tunnel
        if not self.sc.inner6:
            lab.sysctl(ns, "net.ipv6.conf.default.disable_ipv6", 1,
                       optional=True)
        if site.block_udp:
            lab.nft(ns, AIRPORT, sname + "-airport")
        if self.sc.exit == "nat" and self.sc.gateway == sname:
            lab.sysctl(ns, "net.ipv4.ip_forward", 1)
            lab.nft(ns, EXIT_NAT, sname + "-exit")

        self.edges[sname] = {
            "ns": ns,
            "ip": ip,
            "index": i,
            "overlay": OVERLAY_NET.format(i + 1),
            "mac": "02:00:00:99:00:{:02x}".format(i + 1),
            "expect_nat": (site.expect_nat if site.expect_nat is not None
                           else ".*" if is_other(site.version) or any(
                               is_other(v)
                               for v in self.sc.sn_versions.values())
                           else nat.expected_class(layers)),
        }

    def _build_roam(self, i, sname, site):
        """The other network the edge of the site moves to, see roam"""
        lab = self.lab
        if len(site.nat) != 1:
            raise LabError("roam takes a site behind one NAT")
        kind = nat.KINDS[site.nat[0]]
        ns = lab.netns("{}-alt".format(sname))
        lab.sysctl(ns, "net.ipv4.ip_forward", 1)
        lab.veth(self.inet, "x-{}-alt".format(sname), ns, "wan")
        lab.enslave(self.inet, "x-{}-alt".format(sname), "br0")
        wan = [INET_NET.format(41 + i + 20 * k) for k in range(kind.wan_addrs)]
        for w in wan:
            lab.addr(ns, "wan", "{}/{}".format(w, INET_PREFIX))
        ctx = {sn: v["ip"] for sn, v in self.supernodes.items()}
        lab.nft(ns, nat.ruleset(kind, wan, ctx), sname + "-alt")
        self.routers[sname + "-alt"] = ns
        net = "10.{}.9.{{}}".format(i + 1)
        e = self.edges[sname]
        lab.veth(ns, "lan", e["ns"], "eth1")
        lab.addr(ns, "lan", net.format(1) + "/24")
        lab.addr(e["ns"], "eth1", net.format(2) + "/24")
        run(["ip", "-n", e["ns"], "link", "set", "eth1", "down"])
        e["roam_gw"] = net.format(1)

    def roam_switch(self, sname):
        """The edge's network goes, another one comes"""
        e = self.edges[sname]
        run(["ip", "-n", e["ns"], "link", "set", "eth0", "down"])
        run(["ip", "-n", e["ns"], "link", "set", "eth1", "up"])
        run(["ip", "-n", e["ns"], "route", "replace", "default",
             "via", e["roam_gw"]])

    def span_flows(self, flow=FLOW_ROAM):
        """A flow each way, across what comes, see check_span()"""
        self.span_flow = flow
        self.span = {(s, d): self.sender(s, d, flow, 0, 20)
                     for s, d in self.sc.directions()}
        time.sleep(4)

    def span_end(self):
        for p in self.span.values():
            p.stop()

    def roam_phase(self):
        """Frames both ways while an edge moves to another network: how
        long each way goes without, and whether the edges are direct again
        after"""
        self.span_flows()
        self.log("moving the edge of {} to another network".format(
            self.sc.roam))
        self.roam_switch(self.sc.roam)
        # long enough for a round of registration (20s by default) and
        # more: what goes missing shows as the longest gap
        time.sleep(ROAM_WATCH)
        self.span_end()
        direct = all(m == "p2p" for m in self.modes().values())
        self.check("roam:path", direct or not self.sc.roam_direct,
                   "{} {}s after the move".format(
                       self._modes_str(self.modes()), ROAM_WATCH))
        if not direct and self.expect == "direct":
            # not yet (roam-nowatch: only with the next rounds of
            # registration, later under load): the burst measures the way
            # the edges settle on, so it waits for them as the warm-up does,
            # with frames (what makes an edge look for its peer)
            t = time.monotonic()
            hold = [self.sender(s, d, FLOW_HOLD, 0, 10)
                    for s, d in self.sc.directions()]
            again = wait_for(
                lambda: all(m == "p2p" for m in self.modes().values()),
                self.sc.connect_timeout or self.st.connect_timeout,
                interval=0.5)
            for p in hold:
                p.stop()
            self.log("direct again {}{:.1f}s later".format(
                "" if again else "not even ", time.monotonic() - t))
            time.sleep(1)

    def restart_edge(self, sname):
        """Stop an edge and start it again, with its log in a file of its
        own"""
        d = self.edges[sname]["daemon"]
        d.proc.stop()
        d.name += "-again"
        d.start()
        d.wait_mgmt()
        # its TAP device is a new one: the neighbours again (with the
        # supernodes gone, ARP, a broadcast, would not get through).  An
        # edge opens it after its PINGs to the supernodes, 3 rounds of 3s
        # when none answers.
        ns = self.edges[sname]["ns"]
        t = time.monotonic()
        up = wait_for(lambda: "n3n0" in run(["ip", "-n", ns, "link", "show"],
                                            check=False), 30)
        self.log("edge {} restarted, its TAP {} after {:.1f}s".format(
            sname, "up" if up else "still missing", time.monotonic() - t))
        self.set_neighbours(sname)

    def outage_phase(self):
        """Frames both ways while all supernodes are gone"""
        self.span_flows()
        self.log("killing all supernodes")
        for name, sn in self.supernodes.items():
            sn["daemon"].proc.stop(sig=signal.SIGKILL)
            self.killed.add(name)
        then = self.sc.outage_then
        if then and then[0] == "quiet":
            self.outage_quiet(then[1])
        elif then and then[0] == "idle":
            time.sleep(10)
            self.span_end()
            self.log("no frames for {}s".format(then[1]))
            time.sleep(then[1])
            self.log("frames again, the supernodes still gone")
            self.span_flows(FLOW_IDLE)
            time.sleep(OUTAGE_WATCH - 10 - then[1])
        elif then:
            time.sleep(10)
            what, sname = then
            self.log("{} of {}, the supernodes still gone".format(what, sname))
            if what == "roam":
                self.roam_switch(sname)
            elif what == "restart":
                self.restart_edge(sname)
            time.sleep(OUTAGE_WATCH - 10)
        else:
            time.sleep(OUTAGE_WATCH)
        self.span_end()
        self.log("after {}s without supernodes: {}".format(
            OUTAGE_WATCH, self._modes_str(self.modes())))

    # outage_quiet(): how long frames go to a peer gone quiet
    QUIET_FRAMES = 16

    def outage_quiet(self, idle):
        """10s into the outage, the frames stop and a and b are cut off from
        each other; idle seconds later - the supernodes long not answering,
        each quiet at the other - frames again, still cut off: the edges,
        with no supernode to look the other up, keep it, and send to its
        last address, asking it there, unanswered.  That is
        no round of probes (connection.p2p_max_loss): quiet, the other is
        no lossy line, and once the way is open again, they go direct to
        each other, also once the supernodes are back"""
        _, row = self.edges["a"]["daemon"].peer(self.edges["b"]["mac"])
        peer = (row or {}).get("sockaddr", "").rsplit(":", 1)[0]
        logs = {name: self.edges[name]["daemon"].proc.log_path
                for name in ("a", "b")}
        log_from = {name: os.path.getsize(path)
                    for name, path in logs.items()}
        time.sleep(10)
        self.span_end()
        if not peer or ":" in peer:
            self.check("quiet", False, "no IPv4 address of b at a "
                       "({!r})".format(peer))
            time.sleep(OUTAGE_WATCH - 10)
            return
        self.lab.nft(self.edges["a"]["ns"], QUIET.format(peer=peer), "quiet")
        self.log("a and b cut off, no frames for {}s".format(idle))
        time.sleep(idle)
        self.log("frames again, a and b still cut off")
        self.span_flows(FLOW_IDLE)
        time.sleep(self.QUIET_FRAMES)
        run(["nft", "delete", "table", "inet", "quiet"],
            ns=self.edges["a"]["ns"])
        self.log("a and b no longer cut off")
        time.sleep(OUTAGE_WATCH - 10 - idle - self.QUIET_FRAMES)
        lossy = []
        for name, path in sorted(logs.items()):
            with open(path, errors="replace") as f:
                f.seek(log_from[name])
                lossy += ["{}: {}".format(name, line.strip()) for line in f
                          if "lost on the direct path" in line]
        self.result["quiet"] = {"lossy": lossy}
        self.check("quiet: no lossy path", not lossy,
                   lossy[-1] if lossy else "neither took the other, quiet, "
                   "for a lossy line")

    def check_span(self, received, tag, max_gap):
        """The longest time without a frame each way, across a move or an
        outage; max_gap None: reported only"""
        gaps = {}
        for (src, dst) in self.sc.directions():
            f = received.get(dst, {}).get(str(self.span_flow), {})
            sent = self._read_json(self.span[(src, dst)].out.name)
            # between two frames, from the first one sent to the first
            # one in, or from the last one to the end of the flow, when
            # none came any more
            s_first, s_last = sent.get("first", 0), sent.get("last", 0)
            gap = max(f.get("gap_max_ms", 0) / 1000.0,
                      f.get("first", s_last) - s_first,
                      s_last - f.get("last", s_first))
            gaps["{}->{}".format(src, dst)] = round(gap, 1)
            ok = bool(f) and (max_gap is None or gap <= max_gap)
            self.check("{}:{}->{}".format(tag, src, dst), ok,
                       "{} of {} frames, longest gap {:.1f}s{}".format(
                           f.get("unique", 0), sent.get("sent", 0), gap,
                           "" if ok else " (more than {}s)".format(max_gap)))
        self.result[tag + "_gaps"] = gaps

    def _delay6(self, ns, dev, ms):
        """Delay the IPv6 packets leaving through dev by ms milliseconds"""
        tc = ["ip", "netns", "exec", ns, "tc"]
        run(tc + ["qdisc", "add", "dev", dev, "root", "handle", "1:",
                  "prio"])
        run(tc + ["qdisc", "add", "dev", dev, "parent", "1:3", "handle",
                  "30:", "netem", "delay", "{}ms".format(ms)])
        run(tc + ["filter", "add", "dev", dev, "parent", "1:0", "protocol",
                  "ipv6", "prio", "1", "u32", "match", "u32", "0", "0",
                  "flowid", "1:3"])

    def _route6(self, ns, dst, via):
        run(["ip", "-6", "-n", ns, "route", "add", dst, "via", via])

    # 2. The daemons

    def _session(self, name):
        return "{}{}".format(self.prefix, name)

    def _keygen(self, *args):
        """What "n3n-be-edge tools keygen" says, without the line's prefix"""
        argv = [self.st.edge_bin, "tools", "keygen"] + list(args)
        out = subprocess.run(argv, capture_output=True, text=True).stdout
        out = out.strip()
        return out.split()[-1].split("=")[-1]

    def _users(self):
        """The (name, public key) of the user of each edge"""
        if self.sc.auth != "userpw":
            return []
        slow = ["pbkdf2"] if self.sc.kdf else []
        return [(sname, self._keygen(sname, PASSWORD, *slow))
                for sname in sorted(self.sc.sites)]

    def _community_file(self):
        """The community file of the supernodes, None if they need none"""
        if not self.sc.auth or self.sc.community_conf:
            return None
        lines = [COMMUNITY]
        lines += ["* {} {}".format(*user) for user in self._users()]
        path = os.path.join(self.workdir, "community.list")
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
        return path

    def start_supernodes(self):
        names = sorted(self.supernodes)
        community_file = self._community_file()
        users = self._users()
        for i, name in enumerate(names, start=1):
            sn = self.supernodes[name]
            peers = []
            if self.sc.sn_names and name == "sn1":
                self._hosts(name, [])
            for o in names:
                if o == name:
                    continue
                if self.sc.sn_names and name == "sn1":
                    peers.append(("peer", "{}:{}".format(sn_name(o),
                                                         SN_PORT)))
                    continue
                if "4" in str(self.sc.sn_peer_family):
                    peers.append(("peer", "{}:{}".format(
                        self.supernodes[o]["ip"], SN_PORT)))
                if "6" in str(self.sc.sn_peer_family):
                    peers.append(("peer", "[{}]:{}".format(
                        self.supernodes[o]["ip6"], SN_PORT)))
            sections = {
                "connection": [("bind", "udp://[::]:{}".format(SN_PORT)
                                if name in self.sc.sn_udp_only else
                                "[::]:{}".format(SN_PORT)
                                if not self.sc.sn_tcp_port else
                                "udp://[::]:{} tcp://[::]:{}".format(
                                    SN_PORT, self.sc.sn_tcp_port))],
                "supernode": [("federation", FEDERATION),
                              ("macaddr", "02:00:00:5e:00:{:02x}".format(i))]
                + peers,
                "daemon": [("background", False)],
                "logging": [("verbose", self.st.verbose)],
            }
            if community_file:
                if self.sc.lockout:
                    # a copy of its own, see lockout
                    own = "{}-{}".format(community_file, name)
                    shutil.copyfile(community_file, own)
                    sn["community_file"] = own
                sections["supernode"].append(
                    ("community_file", sn.get("community_file",
                                              community_file)))
            if self.sc.auth and self.sc.community_conf:
                sections[self._community_section()] = [
                    ("header_encryption", True)
                ] + [("user", "{} {}".format(*user)) for user in users]
                if self.sc.community_cli:
                    sections[self._community_section()].append(
                        ("name", COMMUNITY))
            for sname, e in self.edges.items():
                if e.get("on_supernode") == name:
                    self._tap_sections(sections, sname, e)
            for section, options in self.sc.sn_conf.items():
                sections.setdefault(section, [])
                sections[section] = [
                    (o, v) for o, v in sections[section] if o not in options
                ] + list(options.items())
            version = self.sc.sn_versions.get(name)
            cli = cli_options(sections) if self.sc.community_cli else []
            d = (N2nSupernode if is_n2n(version) else Supernode)(
                self.lab, name, sn["ns"], self._session(name),
                self.st.binary("supernode", version),
                sections, wrap=self._sn_wrap(), cli=cli)
            d.start()
            self._log_left_out(name, d)
            sn["daemon"] = d
            if self.sc.sn_start_gap and i < len(names):
                time.sleep(self.sc.sn_start_gap)
        for name in names:
            d = self.supernodes[name]["daemon"]
            if not d.wait_mgmt():
                raise LabError("supernode {} did not start: {}".format(
                    name, describe_exit(d.proc.popen.poll()) +
                    "\n" + d.proc.log_tail()))

    def _tap_sections(self, sections, sname, e):
        """The settings of a supernode's own edge, see Site.on_supernode"""
        edge = dict(self._edge_sections(sname, self.sc.sites[sname], e))
        sections["supernode"].append(("tap", True))
        community = [k for k in edge if k.startswith("community")][0]
        sections[community] = sections.get(community, []) + [
            (o, v) for o, v in edge[community] if o != "supernode"]
        sections["tuntap"] = edge["tuntap"]
        sections["connection"] += [
            (o, v) for o, v in edge["connection"]
            if o in ("description", "register_interval")]
        if "auth" in edge:
            # the supernode knows the public key of its federation
            sections["auth"] = [(o, v) for o, v in edge["auth"]
                                if o != "pubkey"]

    def _community_section(self):
        """The section of the community, with community_conf"""
        if self.sc.community_cli:
            # its name in a name option
            return "community " + COMMUNITY + ".cli"
        return "community " + COMMUNITY

    def _edge_sections(self, sname, site, e):
        conf = {
            "community": {
                "name": COMMUNITY,
                "key": KEY,
            },
            "connection": {
                "bind": "[::]:{}".format(EDGE_PORT),
                "description": sname,
                "register_interval": self.st.register_interval,
                "punch_ports": self.st.punch_ports,
            },
            "daemon": {"background": False},
            "logging": {"verbose": self.st.verbose},
            "tuntap": {
                "name": "n3n0",
                "address_mode": "static",
                "address": "{}/{}".format(e["overlay"], OVERLAY_PREFIX),
                "macaddr": e["mac"],
            },
        }
        if self.sc.auth:
            conf["community"]["header_encryption"] = True
        if self.sc.auth == "userpw":
            # it takes ChaCha20 or Speck; the description is the user name
            conf["community"]["cipher"] = "ChaCha20"
            conf["auth"] = {
                "password": PASSWORD,
                "pubkey": self._keygen(FEDERATION),
            }
        if self.sc.kdf:
            conf["community"]["key_derivation"] = "pbkdf2"
            if "auth" in conf:
                conf["auth"]["password_derivation"] = "pbkdf2"
        for overrides in (self.sc.conf, site.conf):
            for section, options in overrides.items():
                conf.setdefault(section, {}).update(options)
        if self.sc.inner6:
            conf["tuntap"].setdefault("address6", "auto")
        if self.sc.gateway == sname:
            conf.setdefault("filter", {})["allow_routing"] = True
            if self.sc.exit == "yes":
                conf["tuntap"]["exit"] = "yes"
        elif self.sc.route_all in ("switch", "reload"):
            conf["tuntap"]["route_all"] = True
        elif self.sc.gateway:
            conf["tuntap"]["gateway"] = self.edges[self.sc.gateway]["overlay"]
            if self.sc.route_all:
                conf["tuntap"]["route_all"] = True
        community = "community"
        if self.sc.community_conf:
            # the edge's only community, from a named section
            community = self._community_section()
            if not self.sc.community_cli:
                conf["community"].pop("name")
            conf[community] = conf.pop("community")
        sections = {s: list(o.items()) for s, o in conf.items()}
        tcp_port = self.sc.sn_tcp_port or SN_PORT
        for sn in site.supernodes:
            if self.sc.sn_names and sname == "a":
                sections[community].append(
                    ("supernode", "{}:{}".format(sn_name(sn), SN_PORT)))
                continue
            ips = {4: [self.supernodes[sn]["ip"]],
                   6: ["[{}]".format(self.supernodes[sn].get("ip6"))],
                   46: [self.supernodes[sn]["ip"],
                        "[{}]".format(self.supernodes[sn].get("ip6"))],
                   }[site.sn_family]
            for ip in ips:
                if not site.tcp_only:
                    sections[community].append(
                        ("supernode", "{}:{}".format(ip, SN_PORT)))
                if site.tcp_only or self.sc.sn_tcp_port:
                    sections[community].append(
                        ("supernode", "tcp://{}:{}".format(ip, tcp_port)))
        return sections

    def start_edges(self):
        self.t_edges = time.monotonic()
        if self.sc.sn_names:
            self._hosts("a", [])
        for sname, site in sorted(self.sc.sites.items()):
            e = self.edges[sname]
            if site.on_supernode:
                e["registered_at"] = "{}:{}".format(e["ip"], SN_PORT)
                continue
            sections = self._edge_sections(sname, site, e)
            cli = cli_options(sections, dotted=True) \
                if self.sc.community_cli else []
            wrap = list(self.st.wrap)
            fake_resolvectl = self.sc.route_all in ("switch", "reload") and \
                sname != self.sc.gateway
            if fake_resolvectl:
                wrap = self._fake_resolvectl() + wrap
            d = (N2nEdge if is_n2n(site.version) else Edge)(
                self.lab, "edge-" + sname, e["ns"], self._session(sname),
                self.st.binary("edge", site.version), sections,
                wrap=wrap, overlay_ip=e["overlay"], mac=e["mac"],
                cli=cli)
            if fake_resolvectl:
                # the fake in /tmp, which writes its log there: neither of
                # which the edge's sandbox lets it do (only programs of the
                # system's, as the real resolvectl is, see src/sandbox.c)
                d.no_sandbox = True
            d.start()
            self._log_left_out("edge " + sname, d)
            e["daemon"] = d
        for sname, e in sorted(self.edges.items()):
            if "daemon" not in e:
                continue
            d = e["daemon"]
            if not d.wait_mgmt():
                raise LabError("edge {} did not start: {}\n{}".format(
                    sname, describe_exit(d.proc.popen.poll()),
                    d.proc.log_tail()))
        for sname, e in sorted(self.edges.items()):
            if "daemon" not in e:
                continue
            d = e["daemon"]
            # without UDP, over TCP once the edge fell back to it
            tcp = self.sc.sites[sname].block_udp or \
                self.sc.sites[sname].tcp_only

            def ready():
                if not d.proc.alive():
                    return True
                if tcp and (d.mgmt.try_call("get_info") or {}) \
                        .get("transport") != "tcp":
                    return False
                return d.registered()
            extra = 0
            if self.sc.sn_names and sname == "a":
                extra = self.sn_names_start(d)
            if not wait_for(ready, 20 + (20 if tcp else 0) + extra) \
                    or not d.proc.alive():
                raise LabError("edge {} did not register at a supernode\n{}"
                               .format(sname, d.proc.log_tail()))
            e["registered_at"] = d.current_supernode()
        self.result["registered_at"] = {
            s: e["registered_at"] for s, e in self.edges.items()}
        self.log("edges registered: " + ", ".join(
            "{} at {}".format(s, e["registered_at"])
            for s, e in sorted(self.edges.items())))

        for sname in self.edges:
            self.set_neighbours(sname)

    def set_neighbours(self, sname):
        """The peers' MACs are known up front: no ARP frames in the counts.
        A TUN device has no neighbours: there the edge finds the MACs."""
        e = self.edges[sname]
        if self.sc.sites[sname].conf.get("tuntap", {}).get("type") == "tun":
            return
        for oname, o in self.edges.items():
            if oname != sname:
                run(["ip", "-n", e["ns"], "neigh", "replace",
                     o["overlay"], "lladdr", o["mac"], "dev", "n3n0",
                     "nud", "permanent"])

    def daemons(self):
        """The daemons started, less the ones killed on purpose"""
        out = [(n, s["daemon"]) for n, s in sorted(self.supernodes.items())
               if "daemon" in s]
        out += [("edge-" + n, e["daemon"])
                for n, e in sorted(self.edges.items()) if "daemon" in e]
        return [(n, d) for n, d in out if n not in self.killed]

    def check_alive(self, phase):
        dead = [(n, d) for n, d in self.daemons() if not d.proc.alive()]
        for n, d in dead:
            if n in self.reported_dead:
                continue
            self.reported_dead.add(n)
            self.check("alive:" + n, False, "died during {}: {}\n{}".format(
                phase, describe_exit(d.proc.popen.poll()), d.proc.log_tail()))
        return not dead

    # 3. NAT classes

    def wait_nat_classes(self, timeout):
        edges = {s: e for s, e in self.edges.items() if "daemon" in e}

        def settled():
            for e in edges.values():
                info = e["daemon"].mgmt.try_call("get_info") or {}
                e["nat4"] = info.get("nat4", "?")
            return all(re.match(e["expect_nat"], e["nat4"])
                       for e in edges.values())
        t = time.monotonic()
        wait_for(settled, timeout, interval=0.5)
        took = round(time.monotonic() - t, 1)
        for sname, e in sorted(edges.items()):
            ok = re.match(e["expect_nat"], e["nat4"])
            detail = "nat4 {!r}".format(e["nat4"])
            site = self.sc.sites[sname]
            if site.nat == ["hard-range"] and site.expect_nat is None and ok \
                    and e["expect_nat"] != ".*":
                ok = nat.hard_range_ok(e["nat4"])
                detail += ", NAT block {}-{}".format(nat.HARD_RANGE_LO,
                                                     nat.HARD_RANGE_HI)
            if not ok:
                detail += ", expected /{}/".format(e["expect_nat"])
            else:
                detail += " after {}s".format(took)
            self.check("nat:" + sname, ok, detail)
        self.result["nat4"] = {s: e["nat4"] for s, e in edges.items()}

    # 4. Traffic

    def start_receivers(self):
        for sname, e in self.edges.items():
            self.receivers[sname] = self.lab.spawn(
                "recv-" + sname, e["ns"],
                [sys.executable, TRAFFIC_PY, "recv", "--bind",
                 "{}:{}".format(e["overlay"], TRAFFIC_PORT)],
                stdout_path=os.path.join(self.workdir,
                                         "recv-{}.json".format(sname)))

    def sender(self, src, dst, flow, count, rate):
        s, d = self.edges[src], self.edges[dst]
        name = "send-{}{}-{}".format(src, dst, flow)
        return self.lab.spawn(
            name, s["ns"],
            [sys.executable, TRAFFIC_PY, "send",
             "--src", s["overlay"],
             "--to", "{}:{}".format(d["overlay"], TRAFFIC_PORT),
             "--flow", str(flow), "--count", str(count),
             "--rate", str(rate), "--size",
             str(self.sc.size or self.st.size)],
            stdout_path=os.path.join(self.workdir, name + ".json"))

    def modes(self):
        """{(src, dst): mode} of each sending edge's entry for its peer"""
        out = {}
        for src, dst in self.sc.directions():
            if "daemon" not in self.edges[src]:
                # a supernode's own edge always goes through it
                out[(src, dst)] = "pSp"
                continue
            mode, _ = self.edges[src]["daemon"].peer(self.edges[dst]["mac"])
            out[(src, dst)] = mode
        return out

    def check_descriptions(self, name="description"):
        """A peer shows with its description - direct, whichever of the
        two REGISTERs got through first, and keeps it when it moves;
        relayed, from its REGISTER through the supernode, which also an edge
        without p2p sends, as a supernode's own (supernode.tap)"""
        pairs = [(s, d) for s, d in self.sc.directions()
                 if "daemon" in self.edges[s]
                 and not is_other(self.sc.sites[s].version)]
        if not pairs:
            return

        def descs():
            out = {}
            for s, d in pairs:
                mode, row = self.edges[s]["daemon"].peer(self.edges[d]["mac"])
                if mode in ("p2p", "pSp"):
                    out[(s, d)] = row.get("desc", "")
            return out
        wait_for(lambda: all(descs().values()), 5, interval=0.5)
        got = descs()
        if not got:
            return
        empty = ["{}->{}".format(s, d) for (s, d), v in got.items() if not v]
        self.check(name, not empty,
                   "peers show their descriptions" if not empty else
                   "no description for " + ", ".join(empty))

    def check_announcements(self, name="announced"):
        """What an edge of this tree announces to its peers of this tree
        (src/announce.h): that it reads FEC, and its name where it has one
        (connection.name) - which the 16 bytes of the description its
        REGISTERs bring, again and again, do not replace"""
        def ours(site):
            return not is_other(site.version) and not site.on_supernode
        pairs = [(s, d) for s, d in self.sc.directions()
                 if "daemon" in self.edges[s] and "daemon" in self.edges[d]
                 and ours(self.sc.sites[s]) and ours(self.sc.sites[d])]
        if not pairs:
            return

        def wanted(d):
            return (self.sc.sites[d].conf.get("connection", {}).get("name")
                    or self.sc.conf.get("connection", {}).get("name"))

        def fine(row, d):
            return (row.get("announced") == 1 and row.get("reads_fec") == 1
                    and (not wanted(d) or row.get("name") == wanted(d)))

        def rows():
            out = {}
            for s, d in pairs:
                _, row = self.edges[s]["daemon"].peer(self.edges[d]["mac"])
                out[(s, d)] = row or {}
            return out
        wait_for(lambda: all(fine(r, d) for (_, d), r in rows().items()),
                 10, interval=0.5)
        bad = ["{}->{}: announced {}, reads_fec {}, name {!r}".format(
                   s, d, r.get("announced"), r.get("reads_fec"),
                   r.get("name"))
               for (s, d), r in rows().items() if not fine(r, d)]
        names = [wanted(d) for _, d in pairs if wanted(d)]
        self.check(name, not bad,
                   "the peers announced themselves, FEC read{}".format(
                       ", names " + ", ".join(repr(n) for n in names)
                       if names else "")
                   if not bad else "; ".join(bad))

    def warm_up(self):
        warm = [self.sender(s, d, FLOW_WARM, 0, 10)
                for s, d in self.sc.directions()]
        t = time.monotonic()
        if self.expect == "direct":
            timeout = self.sc.connect_timeout or self.st.connect_timeout
            reached = wait_for(
                lambda: all(m == "p2p" for m in self.modes().values())
                or not self.check_alive_quiet(),
                timeout, interval=0.5)
            # counted from the start of the edges, as edges that can reach
            # each other easily often do so before the first frame
            took = round(time.monotonic() - self.t_edges, 1)
            modes = self.modes()
            ok = reached and all(m == "p2p" for m in modes.values())
            self.result["time_to_direct"] = took if ok else None
            self.check("path", ok,
                       "direct {}s after the edges started".format(took)
                       if ok else
                       "still {} {}s after the edges started".format(
                           self._modes_str(modes), took))
            if ok:
                self.check_descriptions()
                self.check_announcements()
            # Let a few frames go the new way before measuring
            time.sleep(1)
        else:
            went_direct = None
            end = t + self.st.relay_observe
            while time.monotonic() < end:
                modes = self.modes()
                if any(m == "p2p" for m in modes.values()):
                    went_direct = round(time.monotonic() - t, 1)
                    break
                if not self.check_alive_quiet():
                    break
                time.sleep(0.5)
            if went_direct is not None and self.sc.direct_ok:
                # lucky: from here on, the checks are those of direct,
                # and a pass is a PASS+
                self.expect = "direct"
                self.result["lucky"] = {"after": went_direct,
                                        "why": self.sc.direct_ok}
                self.check("path", True,
                           "went direct after {}s, which may happen: {}"
                           .format(went_direct, self.sc.direct_ok))
                time.sleep(1)
            else:
                self.check("path", went_direct is None,
                           "relayed for {}s".format(self.st.relay_observe)
                           if went_direct is None else
                           "went direct after {}s".format(went_direct))
        for p in warm:
            p.stop()

    def transports(self):
        """{site: transport} of the edges"""
        return {s: (e["daemon"].mgmt.try_call("get_info") or {})
                .get("transport") for s, e in self.edges.items()
                if "daemon" in e}

    def check_transport(self):
        """The edges of block_udp and tcp_only sites on TCP, the others on
        UDP, and with unblock_udp the block_udp ones back on UDP once it
        gets through"""
        tcp = [s for s, site in self.sc.sites.items()
               if site.block_udp or site.tcp_only]
        blocked = [s for s, site in self.sc.sites.items() if site.block_udp]
        if not tcp:
            return
        now = self.transports()
        self.result["transport"] = now
        ok = all(now.get(s) == ("tcp" if s in tcp else "udp") for s in now)
        self.check("transport", ok, ", ".join(
            "{} {}".format(s, now.get(s)) for s in sorted(now)))
        if not ok or not self.sc.unblock_udp or not blocked:
            return
        for s in blocked:
            run(["nft", "delete", "table", "inet", "airport"],
                ns=self.edges[s]["ns"])
        t = time.monotonic()

        def back():
            if not self.check_alive_quiet():
                return "dead"
            now = self.transports()
            return "ok" if all(now.get(s) == "udp" for s in blocked) \
                else None
        # a probe every three register intervals
        ok = wait_for(back, 10 + 4 * self.st.register_interval,
                      interval=0.5) == "ok"
        took = round(time.monotonic() - t, 1)
        now = self.transports()
        self.result["transport_back"] = {"seconds": took, "transport": now}
        self.check("transport:back", ok, "{} after {}s".format(", ".join(
            "{} {}".format(s, now.get(s)) for s in sorted(now)), took))

    def check_alive_quiet(self):
        return all(d.proc.alive() for _, d in self.daemons())

    def _log_left_out(self, who, d):
        if d.left_out:
            self.log("{}: its version does not know {}".format(
                who, ", ".join(sorted(set(d.left_out)))))

    def _sn_wrap(self):
        if not self.sc.sn_nofile:
            return self.st.wrap
        hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        hard = "unlimited" if hard == resource.RLIM_INFINITY else hard
        return ["prlimit", "--nofile={}:{}".format(self.sc.sn_nofile, hard),
                "--"] + self.st.wrap

    @staticmethod
    def _sockets(pid):
        """How many sockets the process has open"""
        n = 0
        try:
            for fd in os.listdir("/proc/{}/fd".format(pid)):
                try:
                    if os.readlink("/proc/{}/fd/{}".format(
                            pid, fd)).startswith("socket:"):
                        n += 1
                except OSError:
                    pass
        except OSError:
            pass
        return n

    def tcp_burst_phase(self):
        """Open sc.tcp_burst TCP connections to the supernode of edge a,
        from the namespace of another one, and keep them open"""
        at = self.edges["a"]["daemon"].current_supernode() or ""
        target = [n for n, sn in self.supernodes.items()
                  if at.startswith(sn["ip"] + ":")]
        others = [n for n in sorted(self.supernodes) if n not in target]
        if not target or not others:
            raise LabError("tcp burst: no supernode of a ({}) or no other "
                           "one to connect from".format(at))
        ip = self.supernodes[target[0]]["ip"]
        pid = self.supernodes[target[0]]["daemon"].proc.popen.pid
        before = self._sockets(pid)
        ready = os.path.join(self.workdir, "tcp-burst.ready")
        progress = os.path.join(self.workdir, "tcp-burst.progress")
        # the connections non-blocking, 50 every quarter second (200/s),
        # waited for together, and how many are through, as they come.
        # One after the other, with a supernode slowed down by the
        # sanitizers, they took longer than its idle timeout (60s), which
        # then closed the first ones while the last were still coming; all
        # at once, they overran its accept queue, and those the kernel left
        # half open came in only with its retries, seconds apart.
        script = (
            "import selectors, socket, sys, time, resource\n"
            "n = int(sys.argv[1])\n"
            "resource.setrlimit(resource.RLIMIT_NOFILE, (n + 64, n + 64))\n"
            "sel = selectors.DefaultSelector()\n"
            "socks = []\n"
            "\n"
            "def through(timeout):\n"
            "    for key, _ in sel.select(timeout=timeout):\n"
            "        s = key.fileobj\n"
            "        sel.unregister(s)\n"
            "        if s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):\n"
            "            s.close()\n"
            "        else:\n"
            "            socks.append(s)\n"
            "    open(sys.argv[5], 'w').write(str(len(socks)))\n"
            "\n"
            "start = time.monotonic()\n"
            "for i in range(n):\n"
            "    s = socket.socket()\n"
            "    s.setblocking(False)\n"
            "    s.connect_ex((sys.argv[2], int(sys.argv[3])))\n"
            "    sel.register(s, selectors.EVENT_WRITE)\n"
            "    if i % 50 == 49:\n"
            "        nxt = start + (i // 50 + 1) * 0.25\n"
            "        while time.monotonic() < nxt:\n"
            "            through(max(nxt - time.monotonic(), 0))\n"
            "end = time.monotonic() + 60\n"
            "while sel.get_map() and time.monotonic() < end:\n"
            "    through(1)\n"
            "open(sys.argv[4], 'w').write(str(len(socks)))\n"
            "time.sleep(3600)\n")
        self.lab.spawn("tcp-burst", self.supernodes[others[0]]["ns"],
                       [sys.executable, "-c", script, str(self.sc.tcp_burst),
                        ip, str(SN_PORT), ready, progress])
        # done, or no further for 30s (at most 2 minutes in all)
        seen = {"at": None, "since": time.monotonic()}

        def burst_done():
            if os.path.exists(ready):
                return "done"
            try:
                with open(progress) as f:
                    at = f.read().strip()
            except OSError:
                at = None
            if at != seen["at"]:
                seen["at"], seen["since"] = at, time.monotonic()
            elif time.monotonic() - seen["since"] > 30:
                return "stuck"
            return None
        if wait_for(burst_done, 120, interval=0.5) != "done":
            raise LabError("tcp burst: the connections did not get through "
                           "(no further than {} of {})".format(
                               seen["at"] or 0, self.sc.tcp_burst))
        time.sleep(0.5)
        with open(ready) as f:
            opened = f.read().strip()
        self.log("tcp burst: {} of {} connections to {} open".format(
            opened, self.sc.tcp_burst, target[0]))
        opened = int(opened or 0)
        # what the supernode took (accept()), not what waits in the
        # kernel's queue: its own sockets - as long as it takes more, as
        # under the sanitizers it is slow at it (no more for 15s: that is
        # what it took)
        took = {"n": -1, "since": time.monotonic()}

        def taken():
            n = max(self._sockets(pid) - before, 0)
            if n >= opened:
                return "all"
            if n != took["n"]:
                took["n"], took["since"] = n, time.monotonic()
            elif time.monotonic() - took["since"] > 15:
                return "stuck"
            return None
        wait_for(taken, 300, interval=0.5)
        accepted = max(self._sockets(pid) - before, 0)
        self.result["tcp_burst"] = {"supernode": target[0],
                                    "opened": opened, "accepted": accepted}
        self.check("tcp burst", opened == self.sc.tcp_burst
                   and accepted >= opened,
                   "{} of {} connections opened, {} taken by {}".format(
                       opened, self.sc.tcp_burst, accepted, target[0]))
        # let the supernode go through them before the frames
        time.sleep(2)

    def spray_phase(self):
        """Mutated PDUs at the daemons (tests/fuzz/fuzz-spray), from the
        namespace of the last supernode, with the community, its header
        keys and the daemons' MACs to put in; then a few rounds of
        registration for what they mixed up, which v3 cannot keep a
        member of the community from doing, to settle"""
        fuzz = os.path.join(self.st.topdir, "tests", "fuzz")
        spray = os.path.join(fuzz, "fuzz-spray")
        if not os.access(spray, os.X_OK):
            raise LabError("{} is not built: make fuzz".format(spray))
        seeds = os.path.join(self.workdir, "seeds")
        subprocess.run([os.path.join(fuzz, "fuzz-seeds"), seeds],
                       check=True, stdout=subprocess.DEVNULL)
        rate = 1000
        seconds = self.st.spray_seconds or self.sc.spray
        seed = self.st.spray_seed
        if seed is None:
            seed = random.randrange(1 << 32)
        argv = [spray, "-c", COMMUNITY, "-t", str(seconds),
                "-r", str(rate), "-s", str(seed)]
        if self.sc.auth:
            argv.append("-e")
        for e in self.edges.values():
            argv += ["-m", e["mac"]]
        for i in range(1, len(self.supernodes) + 1):
            argv += ["-m", "02:00:00:5e:00:{:02x}".format(i)]
        argv.append(seeds)
        for name, sn in sorted(self.supernodes.items()):
            argv += ["udp:{}:{}".format(sn["ip"], SN_PORT),
                     "tcp:{}:{}".format(sn["ip"],
                                        self.sc.sn_tcp_port or SN_PORT)]
        for sname, site in sorted(self.sc.sites.items()):
            if not site.nat and not site.on_supernode:
                argv.append("udp:{}:{}".format(self.edges[sname]["ip"],
                                               EDGE_PORT))
        out = os.path.join(self.workdir, "spray.out")
        self.log("spray: {}s at {}/s, seed {} (run.py --spray-seed {} {})"
                 .format(seconds, rate, seed, seed, self.sc.name))
        p = self.lab.spawn("spray", self.supernodes[max(self.supernodes)]
                           ["ns"], argv, stdout_path=out)
        if not wait_for(lambda: not p.alive(), seconds + 30):
            p.stop()
        with open(out) as f:
            lines = f.read().split()
        sent = int(lines[-3]) if len(lines) >= 3 else 0
        self.result["spray"] = {"seed": seed, "sent": sent,
                                "seconds": seconds}
        self.check("spray", sent >= seconds * rate // 2,
                   "{} mutated PDUs sent".format(sent))
        if self.check_alive("spray"):
            time.sleep(2 * self.st.register_interval + 2)

    def check_metrics(self):
        """The metrics of this tree's daemons (/metrics.txt) in
        Prometheus' text format, strictly (promtext.py)"""
        daemons = [(name, sn["daemon"]) for name, sn in
                   sorted(self.supernodes.items())
                   if "daemon" in sn and name not in self.killed
                   and not is_other(self.sc.sn_versions.get(name))]
        daemons += [(name, e["daemon"]) for name, e in
                    sorted(self.edges.items())
                    if "daemon" in e and not e.get("on_supernode")
                    and not is_other(self.sc.sites[name].version)]
        bad = []
        families = 0
        for name, d in daemons:
            try:
                _, body = d.mgmt.http("GET", "/metrics.txt")
            except OSError as e:
                bad.append("{}: {}".format(name, e))
                continue
            problems, fams = promtext.check(
                body.decode("utf8", errors="replace"))
            families += len(fams)
            bad += ["{}: {}".format(name, p) for p in problems[:3]]
        if daemons:
            self.check("metrics", not bad,
                       "; ".join(bad) or "{} families of {} daemons in "
                       "Prometheus' format".format(families, len(daemons)))

    # a scrape from another namespace: the status without a password, with
    # a wrong one, with the right one (and its body), and of the API
    SCRAPE_SCRIPT = (
        "import base64, json, sys, urllib.error, urllib.request\n"
        "url, password = sys.argv[1], sys.argv[2]\n"
        "opener = urllib.request.build_opener(\n"
        "    urllib.request.ProxyHandler({}))\n"
        "def get(path, auth, data=None):\n"
        "    r = urllib.request.Request(url + path, data=data)\n"
        "    if auth is not None:\n"
        "        r.add_header('Authorization', 'Basic ' + "
        "base64.b64encode(('prometheus:' + auth).encode()).decode())\n"
        "    try:\n"
        "        with opener.open(r, timeout=5) as f:\n"
        "            return f.status, f.read().decode('utf8', 'replace')\n"
        "    except urllib.error.HTTPError as e:\n"
        "        return e.code, ''\n"
        "    except OSError as e:\n"
        "        return 0, str(e)\n"
        "out = {'none': get('/metrics', None)[0],\n"
        "       'wrong': get('/metrics', 'wrong')[0],\n"
        "       'api': get('/v1', password, b'{}')[0]}\n"
        "out['right'], out['body'] = get('/metrics', password)\n"
        "print(json.dumps(out))\n")

    def check_metrics_remote(self):
        """sc.metrics_remote: the daemons with management.metrics_bind,
        scraped from the lab's internet"""
        def remote(conf):
            m = conf.get("management", {})
            if "metrics_bind" not in m:
                return None
            return int(str(m["metrics_bind"]).rsplit(":", 1)[1]), \
                m.get("password", "n3n")
        targets = []
        if remote(self.sc.sn_conf):
            port, password = remote(self.sc.sn_conf)
            targets += [(name, sn["ip"], port, password)
                        for name, sn in sorted(self.supernodes.items())
                        if name not in self.killed]
        for name, site in sorted(self.sc.sites.items()):
            if remote(site.conf) and not site.nat:
                port, password = remote(site.conf)
                targets.append((name, self.edges[name]["ip"], port, password))
        for name, ip, port, password in targets:
            p = subprocess.run(
                ["ip", "netns", "exec", self.inet, sys.executable, "-c",
                 self.SCRAPE_SCRIPT, "http://{}:{}".format(ip, port),
                 password], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                universal_newlines=True, timeout=60)
            try:
                got = json.loads(p.stdout)
            except ValueError:
                self.check("metrics remote: " + name, False,
                           "no answer: {}".format(p.stderr.strip()[-200:]))
                continue
            problems, families = promtext.check(got["body"])
            ok = (got["none"] == 401 and got["wrong"] == 401
                  and got["api"] == 404 and got["right"] == 200
                  and not problems and "n3n_build_info" in families)
            self.check("metrics remote: " + name, ok,
                       "{}:{} without the password {}, with a wrong one {}, "
                       "the API {}, with it {}: {} families{}".format(
                           ip, port, got["none"], got["wrong"], got["api"],
                           got["right"], len(families),
                           ", " + problems[0] if problems else ""))

    def _net_changes(self, site):
        """How often an edge took its network for changed, by its log"""
        try:
            with open(self.edges[site]["daemon"].proc.log_path,
                      errors="replace") as f:
                return sum("the network changed" in line for line in f)
        except OSError:
            return 0

    def other_dev_phase(self):
        """sc.other_dev: another TAP device comes and goes beside the edge"""
        site = self.sc.other_dev
        ns = self.edges[site]["ns"]
        before = self._net_changes(site)
        run(["ip", "-n", ns, "tuntap", "add", "dev", "other0", "mode", "tap"])
        run(["ip", "-n", ns, "addr", "add", "10.250.0.1/24", "dev", "other0"])
        run(["ip", "-n", ns, "link", "set", "other0", "up"])
        time.sleep(2)
        run(["ip", "-n", ns, "link", "del", "other0"])
        time.sleep(2)
        after = self._net_changes(site)
        self.check("other device", after == before,
                   "edge {} took its network for changed {} times while "
                   "another device came and went".format(
                       site, after - before))

    def _loss_counts(self, site):
        """What an edge counted (loss_count.h): {("peer", mac): (sent,
        answered), ("sn", addr, "reg"|"ping"): (sent, answered)}"""
        d = self.edges[site]["daemon"]
        out = {}
        for row in d.mgmt.try_call("get_edges") or []:
            if row.get("mode") in ("p2p", "pSp") and "reg_sent" in row:
                out[("peer", row.get("macaddr"))] = (row["reg_sent"],
                                                     row["reg_answered"])
        for row in d.mgmt.try_call("get_supernodes") or []:
            for kind in ("reg", "ping"):
                if kind + "_sent" in row:
                    out[("sn", row.get("sockaddr"), kind)] = (
                        row[kind + "_sent"], row[kind + "_answered"])
        return out

    def _ways(self, site):
        """What an edge makes of its counts (the "way" of loss_count.h's
        evaluation): {("peer", mac) | ("sn", addr): way}"""
        d = self.edges[site]["daemon"]
        out = {}
        for row in d.mgmt.try_call("get_edges") or []:
            if "way" in row:
                out[("peer", row.get("macaddr"))] = row["way"]
        for row in d.mgmt.try_call("get_supernodes") or []:
            if "way" in row:
                out[("sn", row.get("sockaddr"))] = row["way"]
        return out

    def check_loss_counts(self):
        """sc.loss_counts: on the lab's clean lines, what the edges count as
        lost long term stays near nothing - at most one sample in ten, or
        one where there are few"""
        bad, seen = [], 0
        for site in sorted(self.edges):
            e = self.edges[site]
            if "daemon" not in e or e.get("on_supernode") \
                    or is_other(self.sc.sites[site].version):
                continue
            for key, (sent, answered) in sorted(self._loss_counts(site)
                                                .items()):
                seen += sent
                lost = sent - answered
                if lost > max(1, sent // 10):
                    bad.append("{} {}: {} of {} lost".format(
                        site, "/".join(str(k) for k in key), lost, sent))
            # nor do they ever call a way lossy
            for key, way in sorted(self._ways(site).items()):
                if way.get("class") == "lossy":
                    bad.append("{} {}: lossy ({} of {})".format(
                        site, "/".join(str(k) for k in key),
                        way.get("lost"), way.get("samples")))
        self.result["loss_counts"] = {"samples": seen, "bad": bad}
        self.check("loss counts", not bad and seen > 0,
                   "; ".join(bad) or "{} samples, as good as none lost"
                   .format(seen))

    def _metrics(self, name):
        """The metrics of a supernode, as {name: value}, without labels"""
        try:
            _, body = self.supernodes[name]["daemon"].mgmt.http(
                "GET", "/metrics.txt")
        except OSError:
            return {}
        out = {}
        for line in body.decode("utf8", errors="replace").splitlines():
            m = re.match(r"^(\w+)(\{[^}]*\})? (\d+)$", line)
            if m:
                out[m.group(1)] = int(m.group(3))
        return out

    # the flooder: pings and REGISTER_SUPERs of new communities, in turns,
    # at a rate, until a file is there; then what it sent and what came
    # back, and over how many seconds
    FLOOD_SCRIPT = (
        "import os, random, socket, struct, sys, time\n"
        "host, port, rate, stop, out = sys.argv[1], int(sys.argv[2]), "
        "int(sys.argv[3]), sys.argv[4], sys.argv[5]\n"
        "def common(pc, comm):\n"
        "    return struct.pack('>BBH', 3, 2, pc) + comm.ljust(20, b'\\0')\n"
        "def ping():\n"
        "    return common(11, b'flood') + os.urandom(6) + bytes(6) "
        "+ bytes(2)\n"
        "def reg():\n"
        "    comm = b'fl%08x' % random.getrandbits(32)\n"
        "    return (common(5, comm) + struct.pack('>I', 1) + b'\\x02' "
        "+ os.urandom(5) + bytes(5) + bytes(16) + bytes(4) + bytes(4))\n"
        "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
        "s.setblocking(False)\n"
        "sent = got = 0\n"
        "start = time.monotonic()\n"
        "while not os.path.exists(stop) and time.monotonic() - start < 300:\n"
        "    due = int((time.monotonic() - start) * rate)\n"
        "    while sent < due:\n"
        "        try:\n"
        "            s.sendto(reg() if sent % 2 else ping(), (host, port))\n"
        "        except BlockingIOError:\n"
        "            break\n"
        "        sent += 1\n"
        "    try:\n"
        "        while True:\n"
        "            s.recv(4000)\n"
        "            got += 1\n"
        "    except BlockingIOError:\n"
        "        pass\n"
        "    time.sleep(0.002)\n"
        "end = time.monotonic() + 1\n"
        "while time.monotonic() < end:\n"
        "    try:\n"
        "        s.recv(4000)\n"
        "        got += 1\n"
        "    except BlockingIOError:\n"
        "        time.sleep(0.01)\n"
        "open(out, 'w').write('%d %d %.1f' % (sent, got, "
        "end - 1 - start))\n")

    def flood_start(self):
        """sc.flood: the flooder at the supernode a is at, from the
        "internet" namespace, an address of its own"""
        at = self.edges["a"]["daemon"].current_supernode() or ""
        target = [n for n, sn in self.supernodes.items()
                  if at.startswith(sn["ip"] + ":")]
        if not target:
            raise LabError("flood: edge a is at no known supernode "
                           "({!r})".format(at))
        name = target[0]
        before = self._metrics(name)
        uptime = time.monotonic() - self.t0
        self.log("flood: {} tokens taken at {} in the {:.0f} s before it "
                 "(the edges'; federated supernodes take none)".format(
                     before.get("n3n_ratelimit_taken", 0), name, uptime))
        self.flood = {"target": name, "before": before,
                      "stop": os.path.join(self.workdir, "flood.stop"),
                      "out": os.path.join(self.workdir, "flood.out")}
        self.flood["proc"] = self.lab.spawn(
            "flood", self.inet,
            [sys.executable, "-c", self.FLOOD_SCRIPT,
             self.supernodes[name]["ip"], str(SN_PORT), str(self.sc.flood),
             self.flood["stop"], self.flood["out"]])
        # under way before the frames
        time.sleep(2)

    def flood_check(self):
        """What the flooder got: with a rate limit, its burst and the rate
        at most; the rest dropped by the limit; the supernode up"""
        f = self.flood
        with open(f["stop"], "w"):
            pass
        if not wait_for(lambda: not f["proc"].alive(), 30):
            f["proc"].stop()
        try:
            with open(f["out"]) as fh:
                sent, got, seconds = fh.read().split()
            sent, got, seconds = int(sent), int(got), float(seconds)
        except (OSError, ValueError):
            return self.check("flood", False, "the flooder told nothing")
        after = self._metrics(f["target"])

        def delta(key):
            return after.get(key, 0) - f["before"].get(key, 0)
        dropped = delta("n3n_ratelimit_limited") + \
            delta("n3n_ratelimit_blocked")
        self.result["flood"] = {"supernode": f["target"], "sent": sent,
                                "answered": got, "seconds": seconds,
                                "dropped": dropped}
        if not self.check_alive("flood"):
            return
        rate = int(self.sc.sn_conf.get("supernode", {}).get("rate_limit", 0))
        if not rate:
            return self.check("flood", got > sent // 2,
                              "{} of {} answered in {:.0f} s, without a "
                              "limit".format(got, sent, seconds))
        burst = int(self.sc.sn_conf["supernode"].get("rate_burst", 0)) or \
            4 * rate
        most = burst + rate * (seconds + 1)
        self.check("flood: limited", got <= most,
                   "{} of {} answered in {:.0f} s, at most {:.0f} allowed "
                   "(burst {}, {} a second)".format(
                       got, sent, seconds, most, burst, rate))
        self.check("flood: dropped", dropped >= (sent - most) // 2,
                   "{} dropped by the limit at {}".format(dropped,
                                                          f["target"]))

    # a filter rule the reload adds: it drops ICMP only, so the frames
    # measured (UDP) pass
    RELOAD_RULE = "0.0.0.0/0:[0,65535],0.0.0.0/0:[0,65535],ICMP-"

    def _reload_log(self, d):
        """The lines of a daemon's log about a reload"""
        try:
            with open(d.proc.log_path, errors="replace") as f:
                log = f.read()
        except OSError:
            log = ""
        return [line.split("] ", 1)[-1] for line in log.splitlines()
                if "reload" in line or "ADD network traffic filter" in line]

    def reload_phase(self):
        """Change an edge's configuration file, SIGHUP it: it drops the
        supernode it is at, and moves to the other one"""
        site = self.sc.reload
        if self.edges[site].get("on_supernode"):
            return self.reload_tap_phase(site)
        d = self.edges[site]["daemon"]
        at = d.current_supernode() or ""
        victim = None
        for name, sn in self.supernodes.items():
            if at.startswith(sn["ip"] + ":"):
                victim = name
        if not victim:
            return self.check("reload", False,
                              "edge {} is at no known supernode ({!r})"
                              .format(site, at))
        ip = self.supernodes[victim]["ip"] + ":"
        # with user/password authentication the description is the user
        # name, which needs a restart
        new_desc = self.sc.auth != "userpw"
        for section, options in d.sections.items():
            d.sections[section] = [
                (o, v) for o, v in options
                if not (o == "supernode" and v.split("//")[-1].startswith(ip))
                and not (new_desc and o == "description")]
        if new_desc:
            d.sections.setdefault("connection", []).append(
                ("description", site + "-reloaded"))
        d.sections.setdefault("filter", []).append(("rule", self.RELOAD_RULE))
        write_conf(d.conf, d.sections)
        self.log("{}: without {} in its configuration, SIGHUP".format(
            site, victim))
        d.proc.send_signal(signal.SIGHUP)
        t = time.monotonic()

        def moved():
            if not self.check_alive_quiet():
                return "dead"
            now = d.current_supernode() or ip
            if now.startswith(ip) or not d.registered():
                return None
            return "ok"
        ok = wait_for(moved, 30 + 2 * self.st.register_interval,
                      interval=0.5) == "ok"
        took = round(time.monotonic() - t, 1)
        lines = self._reload_log(d)
        applied = any("applied:" in line
                      and "community.supernode" in line
                      and ("connection.description" in line or not new_desc)
                      and "filter.rule" in line
                      for line in lines)
        rule = any(self.RELOAD_RULE in line for line in lines)
        # and nothing else changed: what the command line set (-O) is
        # set again
        restart = [line for line in lines if "needs a restart" in line]
        self.check("reload", ok and applied and rule and not restart,
                   "{} at {} after {}s, {}".format(
                       site, d.current_supernode(), took,
                       "the options applied, the rule in the filter"
                       if applied and rule and not restart
                       else "its log of the reload: {}".format(
                           " | ".join(lines[-4:]) or "none")))
        # the peers hear of the new description at once
        desc = site + ("-reloaded" if new_desc else "")
        others = [e for s, e in self.edges.items()
                  if "daemon" in e and s != site]

        def told():
            return all((e["daemon"].peer(self.edges[site]["mac"])[1] or {})
                       .get("desc") == desc for e in others) or None
        self.check("reload: the peers told", bool(wait_for(told, 10)),
                   ", ".join("{} sees {}".format(s, (e["daemon"].peer(
                       self.edges[site]["mac"])[1] or {}).get("desc"))
                       for s, e in self.edges.items()
                       if "daemon" in e and s != site))
        # A round of registrations for the peers to find each other again
        time.sleep(self.st.register_interval + 1)

    def reload_tap_phase(self, site):
        """Change the configuration of the supernode whose edge the site
        is (supernode.tap): its edge's description and a filter rule, then
        SIGHUP the supernode: its edge takes both, and the other edges see
        it under its new description"""
        sn = self.edges[site]["on_supernode"]
        d = self.supernodes[sn]["daemon"]
        desc = site + "-reloaded"
        d.sections["connection"] = [
            (o, v) for o, v in d.sections.get("connection", [])
            if o != "description"] + [("description", desc)]
        d.sections.setdefault("filter", []).append(("rule", self.RELOAD_RULE))
        write_conf(d.conf, d.sections)
        self.log("{}: its edge with description {} and a rule, SIGHUP".format(
            sn, desc))
        d.proc.send_signal(signal.SIGHUP)
        t = time.monotonic()
        others = [(s, e) for s, e in self.edges.items()
                  if "daemon" in e and s != site]

        def seen():
            if not self.check_alive_quiet():
                return "dead"
            return "ok" if all(
                (e["daemon"].peer(self.edges[site]["mac"])[1] or {})
                .get("desc") == desc for _, e in others) else None
        ok = wait_for(seen, 30 + 3 * self.st.register_interval,
                      interval=0.5) == "ok"
        took = round(time.monotonic() - t, 1)
        lines = self._reload_log(d)
        applied = any("applied:" in line
                      and "connection.description" in line
                      and "filter.rule" in line for line in lines)
        rule = any(self.RELOAD_RULE in line for line in lines)
        self.check("reload", ok and applied and rule,
                   "{} seen as {} after {}s, {}".format(
                       site, ", ".join(
                           "{} by {}".format((e["daemon"].peer(
                               self.edges[site]["mac"])[1] or {})
                               .get("desc"), s)
                           for s, e in others), took,
                       "both options applied, the rule in the filter"
                       if applied and rule
                       else "the log of {}'s reload: {}".format(
                           sn, " | ".join(lines[-4:]) or "none")))

    def udp_lost_phase(self):
        """UDP stops getting through at a site, see udp_lost: wait for its
        edge to be at the supernode first, block UDP, and wait for the edge
        to be registered over TCP at the supernode then"""
        site, first, then = self.sc.udp_lost
        d = self.edges[site]["daemon"]
        own = self.sc.sites[site].supernodes
        at_first = [self.supernodes[n]["ip"] + ":"
                    for n in ([first] if first else self.supernodes)
                    if first or n not in own]
        at_then = self.supernodes[then]["ip"] + ":"
        interval = self.st.register_interval

        def at(*prefixes):
            return (d.current_supernode() or "").startswith(prefixes)
        if not wait_for(lambda: at(*at_first) or None, 30 + 4 * interval,
                        interval=0.5):
            return self.check("udp lost", False, "edge {} never at {} ({})"
                              .format(site, first or "a learned supernode",
                                      d.current_supernode()))
        self.lab.nft(self.edges[site]["ns"], AIRPORT, site + "-airport")
        t = time.monotonic()

        def moved():
            if not self.check_alive_quiet():
                return "dead"
            return "ok" if (self.transports().get(site) == "tcp"
                            and at(at_then) and d.registered()) else None
        ok = wait_for(moved, 60 + 6 * interval, interval=0.5) == "ok"
        took = round(time.monotonic() - t, 1)
        now = d.current_supernode()
        with open(d.proc.log_path, errors="replace") as f:
            refused = [line.strip() for line in f
                       if "UDP only from now on" in line]
        self.result["udp_lost"] = {"seconds": took, "supernode": now,
                                   "transport": self.transports().get(site),
                                   "marked": refused}
        self.check("udp lost", ok, "edge {} over {} at {} after {}s".format(
            site, self.transports().get(site), now, took))
        self.check("udp lost: none marked", not refused,
                   refused[-1] if refused else "none")
        if ok:
            self.expect = "relayed"
        # A round of registrations for the peers to find each other again
        time.sleep(interval + 1)

    def lossy_phase(self):
        """The direct path between a and b loses sc.lossy percent each way,
        while frames go: the edges are to send through the supernode, and
        once the loss stops, directly again"""
        _, row = self.edges["a"]["daemon"].peer(self.edges["b"]["mac"])
        peer = (row or {}).get("sockaddr", "").rsplit(":", 1)[0]
        if not peer or ":" in peer:
            return self.check("lossy", False, "no IPv4 address of b at a "
                              "({!r})".format(peer))
        trickle = [self.sender(s, d, FLOW_HOLD, 0, 20)
                   for s, d in self.sc.directions()]
        counts, ways, page = None, {}, b""
        a_log = self.edges["a"]["daemon"].proc.log_path
        log_from = os.path.getsize(a_log)
        # what a says of its ways as they change (the event "way")
        try:
            events = Events(self.edges["a"]["daemon"].mgmt, "way")
        except OSError as e:
            events = None
            self.check("lossy: event", False, "no subscription: {}".format(e))
        try:
            before = self._loss_counts("a")
            self.lab.nft(self.edges["a"]["ns"],
                         LOSSY.format(peer=peer, pct=self.sc.lossy), "lossy")
            for want, tag in (("pSp", "lossy"), ("p2p", "lossy: back")):
                t = time.monotonic()

                def switched():
                    if not self.check_alive_quiet():
                        return "dead"
                    return "ok" if all(m == want for m in
                                       self.modes().values()) else None
                # rounds of 20 probes, two a second
                ok = wait_for(switched, 60, interval=0.5) == "ok"
                took = round(time.monotonic() - t, 1)
                now = self._modes_str(self.modes())
                self.result[tag] = {"seconds": took, "modes": now}
                within = self.sc.lossy_within if want == "pSp" else None
                self.check(tag, ok and (within is None or took <= within),
                           "{} after {}s{}".format(
                               now, took, "" if within is None else
                               " (within {}s wanted)".format(within)))
                if not ok or want == "p2p":
                    break
                # the loss on until a has round trips enough to tell (30,
                # loss_count.h) - the probes go on through the supernode
                mac = self.edges["b"]["mac"]
                wait_for(lambda: self._ways("a").get(("peer", mac), {})
                         .get("samples", 0) >= 30 or None, 20, interval=0.5)
                counts = self._loss_counts("a")
                ways = self._ways("a")
                try:
                    _, page = self.edges["a"]["daemon"].mgmt.http("GET", "/")
                except OSError:
                    page = b""
                run(["nft", "delete", "table", "inet", "lossy"],
                    ns=self.edges["a"]["ns"])
        finally:
            for p in trickle:
                p.stop()
        if counts is not None:
            self.check_lossy_counts(before, counts, ways)
            self.check_lossy_shown(ways, page, events)
            self.check_lossy_back(ways, a_log, log_from)
        if events:
            events.close()

    def _measured_supernode(self, a):
        """The supernode edge a is registered at, once a regular round of
        PINGs measured it (its "selection" in get_supernodes): before,
        after the start, it is ranked by a placeholder only, and any other
        one that answers goes before it; "" for none within 70s"""
        def measured():
            for row in a.mgmt.try_call("get_supernodes") or []:
                if row.get("current") and row.get("selection"):
                    return row.get("sockaddr")
            return None
        return wait_for(measured, 70, interval=1) or ""

    # pong_lost_phase(): how long the PONGs are lost - over two sorts of
    # the supernodes (SWEEP_TIME, 30s)
    PONG_LOST_FOR = 75

    def pong_lost_phase(self):
        """The answers to a's pings from its supernode are lost for a
        while, its registrations get through: no reason to leave it - a
        PONG lost on the way had the edge register elsewhere at the next
        sort of the supernodes, as any other one that answered went first"""
        a = self.edges["a"]["daemon"]
        cur = self._measured_supernode(a)
        ip = cur.rsplit(":", 1)[0]
        if not ip or ":" in ip:
            return self.check("pong lost", False, "no IPv4 supernode of a "
                              "measured ({!r})".format(cur))
        self.lab.nft(self.edges["a"]["ns"],
                     SN_PONGS_LOST.format(table="pong", sn=ip,
                                          port=cur.rsplit(":", 1)[1]),
                     "pong")
        seen = set()
        try:
            until = time.monotonic() + self.PONG_LOST_FOR
            while time.monotonic() < until:
                seen.add(a.current_supernode())
                time.sleep(1)
        finally:
            run(["nft", "delete", "table", "inet", "pong"],
                ns=self.edges["a"]["ns"])
        seen.discard(None)
        self.result["pong_lost"] = {"at": cur, "seen": sorted(seen)}
        detail = "at {} too".format(", ".join(sorted(seen - {cur})))
        if seen == {cur}:
            detail = "at {} for {}s, its PONGs lost".format(
                cur, self.PONG_LOST_FOR)
        self.check("pong lost: stays", seen == {cur}, detail)
    # sn_lossy_phase(): how long a may take to pass its supernode over -
    # 30 round trips to it to tell (a registration every 40s, a ping every
    # 30 to 40s; with the registrations getting through, about half of
    # them lost), and pings enough to the other one to tell it better
    # (n3n_loss_better(), some 10 to 16 pings) -, some 12 to 15 minutes;
    # and how long a is to stay at the other one then: two sorts of the
    # supernodes (SWEEP_TIME)
    SN_LOSSY_WAIT = 1200
    SN_LOSSY_STAY = 65

    def sn_lossy_phase(self):
        """The answers to a's pings from its supernode are lost, its
        registrations get through - so that the edge's own failover, after
        three registrations unanswered, does not move it first: a lossy
        line would set that off long before 30 round trips tell (loss_count.h).
        About half of the round trips lost: a passes that supernode over
        for the other one, measurably better, and stays there"""
        a = self.edges["a"]["daemon"]
        cur = self._measured_supernode(a)
        ip = cur.rsplit(":", 1)[0]
        if not ip or ":" in ip:
            return self.check("sn lossy", False, "no IPv4 supernode of a "
                              "measured ({!r})".format(cur))
        with open(a.proc.log_path, errors="replace") as f:
            f.seek(0, 2)
            log_from = f.tell()
        self.lab.nft(self.edges["a"]["ns"],
                     SN_PONGS_LOST.format(table="lossy", sn=ip,
                                          port=cur.rsplit(":", 1)[1]),
                     "lossy")
        said = []

        def passed():
            if not self.check_alive_quiet():
                return "dead"
            with open(a.proc.log_path, errors="replace") as f:
                f.seek(log_from)
                said[:] = [line.strip() for line in f
                           if "that one first" in line]
            return "ok" if said else None
        t = time.monotonic()
        try:
            ok = wait_for(passed, self.SN_LOSSY_WAIT, interval=2) == "ok"
            took = round(time.monotonic() - t)
            moved = a.current_supernode()
            if ok:
                time.sleep(self.SN_LOSSY_STAY)
            now = a.current_supernode()
        finally:
            run(["nft", "delete", "table", "inet", "lossy"],
                ns=self.edges["a"]["ns"])
        self.result["sn_lossy"] = {"from": cur, "seconds": took,
                                   "moved": moved, "now": now,
                                   "said": said[:1]}
        detail = "not within {}s".format(self.SN_LOSSY_WAIT)
        if said:
            detail = "after {}s: {}".format(took, said[0].split("] ", 1)[-1])
        self.check("sn lossy: passed over", ok, detail)
        self.check("sn lossy: stays", bool(ok and now and now != cur),
                   "at {} {}s later (from {})".format(
                       now, self.SN_LOSSY_STAY, cur))

    def check_lossy_back(self, ways, log, log_from):
        """Where a took its way to b for lossy within the hour, b's frames
        went the direct way again only after two rounds of probes in a row
        that lost little, not one (probe_round_end())"""
        way = ways.get(("peer", self.edges["b"]["mac"]), {})
        if way.get("class") != "lossy":
            return
        mac = self.edges["b"]["mac"].lower()
        with open(log, errors="replace") as f:
            f.seek(log_from)
            lines = [line.strip() for line in f if mac in line.lower()]
        more = [line for line in lines if "one round more" in line]
        back = [line for line in lines if "direct again" in line]
        ok = bool(more) and bool(back) and "second round in a row" in back[0]
        self.result["lossy_back_log"] = more[:1] + back[:1]
        self.check("lossy: back after two rounds", ok,
                   back[0].split("] ", 1)[-1] if back else
                   "no \"direct again\" in a's log")

    def check_lossy_shown(self, ways, page, events):
        """Where a took its way to b for lossy: the page says so on a line
        of its own, and the event "way" told it, at the next evaluation
        (every 30s, N3N_LOSS_TICK_S)"""
        way = ways.get(("peer", self.edges["b"]["mac"]), {})
        if way.get("class") != "lossy":
            return
        text = page.decode("utf8", errors="replace")
        with open(os.path.join(self.workdir, "page-a-lossy.html"), "w") as f:
            f.write(text)
        # b by its address in the community
        want = "the way to the peer {} loses".format(
            self.edges["b"]["overlay"])
        self.check("lossy: page", want in text,
                   "a line says so" if want in text else
                   "no line \"{}\"".format(want))
        if not events:
            return
        mac = self.edges["b"]["mac"].lower()
        got = events.wait(lambda r: r.get("event") == "way" and
                          r.get("kind") == "peer" and
                          r.get("macaddr", "").lower() == mac and
                          r.get("to") == "lossy", 35)
        self.result["lossy_event"] = got
        said = "none for b within 35s"
        if got:
            said = "{} -> lossy, {} of {}".format(
                got.get("from"), got.get("lost"), got.get("samples"))
        self.check("lossy: event", got is not None, said)

    def check_lossy_counts(self, before, after, ways):
        """What a counted while its direct path to b lost sc.lossy percent
        each way: the round trips to b about 1 - (1 - p)^2 lost (wide
        bounds: a few dozen samples), none to the supernodes, whose way
        stayed clean"""
        def delta(key):
            s0, a0 = before.get(key, (0, 0))
            s1, a1 = after.get(key, (0, 0))
            return s1 - s0, a1 - a0
        sent, answered = delta(("peer", self.edges["b"]["mac"]))
        p = self.sc.lossy / 100.0
        want = 1 - (1 - p) ** 2
        got = (sent - answered) / sent if sent else 0
        self.result["lossy_counts"] = {"sent": sent, "answered": answered}
        self.check("lossy: counted", sent >= 10 and
                   want / 2 <= got <= min(1.0, want * 1.6),
                   "{} of {} round trips to b lost ({:.0%}, about {:.0%} "
                   "expected)".format(sent - answered, sent, got, want))
        sn_lost = []
        for key in after:
            if key[0] == "sn":
                s, a = delta(key)
                if s - a > 1:
                    sn_lost.append("{}: {} of {}".format(key[1:], s - a, s))
        self.check("lossy: supernodes clean", not sn_lost,
                   "; ".join(sn_lost) or "nothing lost to the supernodes")
        # and what the edge makes of it: the way to b lossy - with fewer
        # samples than it takes to tell, at least not clean - the ways to
        # the supernodes not
        way = ways.get(("peer", self.edges["b"]["mac"]), {})
        self.result["lossy_way"] = way
        want = ("lossy",) if way.get("samples", 0) >= 30 else \
            ("lossy", "unknown", "unclear")
        self.check("lossy: way", way.get("class") in want,
                   "{} ({} of {} lost, {:.0%} to {:.0%})".format(
                       way.get("class"), way.get("lost"), way.get("samples"),
                       way.get("lower", 0), way.get("upper", 1)))
        sn_lossy = [str(k[1]) for k, w in ways.items()
                    if k[0] == "sn" and w.get("class") == "lossy"]
        self.check("lossy: supernode ways", not sn_lossy,
                   ", ".join(sn_lossy) + " lossy" if sn_lossy else
                   "none lossy")

    def _fec_stats(self, name):
        """An edge's FEC counters: copies and repairs sent, frames undone,
        PACKETs found lost, reports of the loss on their own sent"""
        rows = self.edges[name]["daemon"].mgmt.try_call("get_packetstats")
        out = {"sent": 0, "undone": 0, "lost": 0, "reports": 0}
        for row in rows or []:
            if row.get("type") == "fec":
                out["sent"] = row.get("tx_pkt", 0)
                out["undone"] = row.get("rx_pkt", 0)
            elif row.get("type") == "fec_lost":
                out["lost"] = row.get("rx_pkt", 0)
            elif row.get("type") == "fec_report":
                out["reports"] = row.get("tx_pkt", 0)
        return out

    def _bulk(self, src, dst, count, rate, size):
        """count UDP frames of size bytes from src to dst, rate a second, to
        a receiver of their own: how many came"""
        s, d = self.edges[src], self.edges[dst]
        port = TRAFFIC_PORT + FLOW_FEC
        name = "fec-{}{}".format(src, dst)
        recv = self.lab.spawn(
            "recv-" + name, d["ns"],
            [sys.executable, TRAFFIC_PY, "recv", "--bind",
             "{}:{}".format(d["overlay"], port)],
            stdout_path=os.path.join(self.workdir,
                                     "recv-{}.json".format(name)))
        time.sleep(0.5)
        send = self.lab.spawn(
            "send-" + name, s["ns"],
            [sys.executable, TRAFFIC_PY, "send", "--src", s["overlay"],
             "--to", "{}:{}".format(d["overlay"], port),
             "--flow", str(FLOW_FEC), "--count", str(count),
             "--rate", str(rate), "--size", str(size)],
            stdout_path=os.path.join(self.workdir,
                                     "send-{}.json".format(name)))
        wait_for(lambda: not send.alive(), 10 + 2 * count / rate)
        send.stop()
        time.sleep(1.0)     # the last ones, and the last group's repairs
        recv.stop()
        flows = self._read_json(recv.out.name).get("flows", {})
        return flows.get(str(FLOW_FEC), {}).get("unique", 0)

    def load_phase(self):
        """A TCP stream from a to b through the tunnel for sc.load seconds,
        as fast as it goes: each edge's path to the other, looked at every
        second, is to stay what it is - direct with what a REGISTER to the
        peer, answered, finds lost on the way (p2p_max_loss) - and both edges
        are to stay registered"""
        a, b = self.edges["a"], self.edges["b"]
        port = TRAFFIC_PORT + FLOW_LOAD
        out = os.path.join(self.workdir, "load-sink.txt")
        sink = self.lab.spawn("load-sink", b["ns"], [
            sys.executable, "-c",
            "import signal, socket, sys\n"
            "n = 0\n"
            "def done(*_):\n"
            "    open(sys.argv[3], 'w').write(str(n))\n"
            "    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, done)\n"
            "s = socket.create_server((sys.argv[1], int(sys.argv[2])))\n"
            "c, _ = s.accept()\n"
            "while True:\n"
            "    d = c.recv(1 << 16)\n"
            "    if not d:\n"
            "        done()\n"
            "    n += len(d)\n",
            b["overlay"], str(port), out])
        time.sleep(0.5)
        send = self.lab.spawn("load-send", a["ns"], [
            sys.executable, "-c",
            "import socket, sys, time\n"
            "s = socket.create_connection((sys.argv[1], int(sys.argv[2])),\n"
            "                             10)\n"
            "buf = bytes(1 << 16)\n"
            "end = time.monotonic() + float(sys.argv[3])\n"
            "while time.monotonic() < end:\n"
            "    s.sendall(buf)\n"
            "s.close()\n",
            b["overlay"], str(port), str(self.sc.load)])
        want = "p2p" if self.sc.expect == "direct" else "pSp"
        seen = {}
        losses = {}
        end = time.monotonic() + self.sc.load
        while time.monotonic() < end and send.alive():
            for pair, mode in self.modes().items():
                seen.setdefault(pair, set()).add(mode)
            for src, dst in self.sc.directions():
                _, row = self.edges[src]["daemon"].peer(self.edges[dst]["mac"])
                if row and "loss" in row:
                    losses[src] = max(losses.get(src, 0), row["loss"])
            time.sleep(1)
        wait_for(lambda: not send.alive(), 15)
        send.stop()
        time.sleep(0.5)
        sink.stop()
        try:
            with open(out) as f:
                got = int(f.read() or 0)
        except (OSError, ValueError):
            got = 0
        mbit = 8 * got / self.sc.load / 1e6
        self.result["load"] = {"mbit": round(mbit), "loss": losses, "modes": {
            "{}{}".format(*p): sorted(m) for p, m in seen.items()}}
        self.check("load: stream", got > 0,
                   "{:.0f} Mbit/s from a to b".format(mbit))
        modes = {"{}{}".format(*p): sorted(m) for p, m in seen.items()}
        self.check("load: path",
                   seen and all(m == {want} for m in seen.values()),
                   "{} throughout, probes lost at most {} %: {}".format(
                       want, max(losses.values(), default=0), modes))
        self.check("load: registered", all(
            self.edges[n]["daemon"].current_supernode() for n in ("a", "b")
            if "daemon" in self.edges[n]), "both edges at a supernode")

    def fec_phase(self):
        """The direct path between a and b loses sc.fec_loss percent each
        way, and the edges stay on it, with community.fec auto: pings from
        a to b - small frames, a group each - are to be lost only where a
        frame and its repair are; then big frames from a to b, many a
        group, only where more are lost of a group than it has repairs"""
        _, row = self.edges["a"]["daemon"].peer(self.edges["b"]["mac"])
        peer = (row or {}).get("sockaddr", "").rsplit(":", 1)[0]
        if not peer or ":" in peer:
            return self.check("fec", False, "no IPv4 address of b at a "
                              "({!r})".format(peer))
        count = 400
        bulk = 2000
        self.lab.nft(self.edges["a"]["ns"],
                     LOSSY.format(peer=peer, pct=self.sc.fec_loss), "lossy")
        try:
            # for the edges to see the loss and tell each other
            self._ping("a", "b", count=40, interval=0.05)
            before = {n: self._fec_stats(n) for n in ("a", "b")}
            got = self._ping("a", "b", count=count, interval=0.02)
            after = {n: self._fec_stats(n) for n in ("a", "b")}
            # what each tells of the other in get_edges, "fec"
            _, arow = self.edges["a"]["daemon"].peer(self.edges["b"]["mac"])
            told = (arow or {}).get("fec", {})
            arrived = self._bulk("a", "b", bulk, 1000, 1200)
            last = {n: self._fec_stats(n) for n in ("a", "b")}
        finally:
            run(["nft", "delete", "table", "inet", "lossy"],
                ns=self.edges["a"]["ns"])
        stats = {n: {k: after[n][k] - before[n][k] for k in after[n]}
                 for n in after}
        bstats = {n: {k: last[n][k] - after[n][k] for k in last[n]}
                  for n in last}
        # without: (1 - loss)^2 of the pings answered, about 81% at 10%;
        # with, a request or answer is lost only with its repair, some 2%
        # (1-5% seen): a third of what is lost without, at most
        alone = (1 - self.sc.fec_loss / 100) ** 2
        want = 1 - (1 - alone) / 3
        self.result["fec"] = {"answered": got, "of": count,
                              "without": round(100 * alone), "edges": stats,
                              "bulk": {"arrived": arrived, "of": bulk,
                                       "edges": bstats}}
        self.check("fec", got >= want * count and stats["a"]["undone"]
                   and stats["b"]["undone"],
                   "{} of {} pings answered (without FEC some {}%), "
                   "undone a {undone_a}/lost {lost_a}, b {undone_b}/{lost_b}"
                   .format(got, count, round(100 * alone),
                           undone_a=stats["a"]["undone"],
                           lost_a=stats["a"]["lost"],
                           undone_b=stats["b"]["undone"],
                           lost_b=stats["b"]["lost"]))
        # a's view of b: the loss b tells it of, and the loss a sees of
        # b's PACKETs, both about sc.fec_loss
        lo, hi = self.sc.fec_loss / 3, self.sc.fec_loss * 3
        self.result["fec"]["told"] = told
        self.check("fec: get_edges", lo <= told.get("loss", -1) <= hi
                   and lo <= told.get("rx_loss", -1) <= hi,
                   "a tells of b: loss {} % (bursts {}, residual {} per "
                   "mille, m {} of k {}), from b {} %".format(
                       told.get("loss"), told.get("burst"),
                       told.get("residual"), told.get("m"), told.get("k"),
                       told.get("rx_loss")))
        # one way: of 1200 byte frames, without FEC 90% at 10%; with, the
        # groups' repairs leave some 0.1%
        self.check("fec: bulk", arrived >= 0.99 * bulk
                   and bstats["b"]["undone"],
                   "{} of {} frames of 1200 bytes arrived (without FEC some "
                   "{}%), b undid {} of {} lost, a sent {} repairs".format(
                       arrived, bulk, 100 - self.sc.fec_loss,
                       bstats["b"]["undone"], bstats["b"]["lost"],
                       bstats["a"]["sent"]))

    # fec_oneway_phase(): how long nothing goes first - longer than what a
    # peer told counts for, and the way back's loss (FEC_REPORT_AGE_US,
    # FEC_RX_IDLE_US: 10s) -, and the frames from a to b then
    FEC_ONEWAY_QUIET = 12
    FEC_ONEWAY_FRAMES = 6000
    FEC_ONEWAY_RATE = 500

    def fec_oneway_phase(self):
        """The direct path between a and b loses sc.fec_oneway percent each
        way; after a while of nothing, frames from a to b only, 12s of
        them: b has no PACKETs to a that its report of a's loss could ride
        on, and a nothing of b's to measure the way back by.  With
        community.fec auto, a is to send repairs all the same, once b told
        it of the loss on a report of its own - a few of them, and none
        on the clean line before"""
        _, row = self.edges["a"]["daemon"].peer(self.edges["b"]["mac"])
        peer = (row or {}).get("sockaddr", "").rsplit(":", 1)[0]
        if not peer or ":" in peer:
            return self.check("fec oneway", False, "no IPv4 address of b "
                              "at a ({!r})".format(peer))
        # the clean line first: no report
        clean = self._fec_stats("b")
        self._bulk("a", "b", self.FEC_ONEWAY_FRAMES // 2,
                   self.FEC_ONEWAY_RATE, 1200)
        clean_reports = self._fec_stats("b")["reports"] - clean["reports"]
        self.lab.nft(self.edges["a"]["ns"],
                     LOSSY.format(peer=peer, pct=self.sc.fec_oneway), "lossy")
        try:
            time.sleep(self.FEC_ONEWAY_QUIET)
            before = {n: self._fec_stats(n) for n in ("a", "b")}
            arrived = self._bulk("a", "b", self.FEC_ONEWAY_FRAMES,
                                 self.FEC_ONEWAY_RATE, 1200)
            after = {n: self._fec_stats(n) for n in ("a", "b")}
        finally:
            run(["nft", "delete", "table", "inet", "lossy"],
                ns=self.edges["a"]["ns"])
        stats = {n: {k: after[n][k] - before[n][k] for k in after[n]}
                 for n in after}
        bulk = self.FEC_ONEWAY_FRAMES
        self.result["fec_oneway"] = {"arrived": arrived, "of": bulk,
                                     "edges": stats,
                                     "clean_reports": clean_reports}
        # b's reports of its own: one as the loss became significant, a
        # second or two in - again 1s and 2s after where a does not repair,
        # it got lost - and one every 25s: a few, not one a second
        self.check("fec oneway: reports", clean_reports == 0
                   and 1 <= stats["b"]["reports"] <= 3,
                   "b sent {} on the line losing {}% (12s), {} on the clean "
                   "line before".format(stats["b"]["reports"],
                                        self.sc.fec_oneway, clean_reports))
        # without repairs, 90% at 10%; with them from b's first report on,
        # a second or two in, some 98% and more
        self.check("fec oneway", arrived >= 0.97 * bulk and stats["a"]["sent"],
                   "{} of {} frames of 1200 bytes arrived, a to b only "
                   "(without FEC some {}%), a sent {} repairs, b undid {} of "
                   "{} lost".format(arrived, bulk, 100 - self.sc.fec_oneway,
                                    stats["a"]["sent"], stats["b"]["undone"],
                                    stats["b"]["lost"]))

    # peer_refresh_phase(): seconds of frames one way, both ways, and none
    REFRESH_SECS = 15
    REFRESH_QUIET = 30
    REFRESH_RATE = 100

    def _refresh_counts(self):
        """a's PACKETs through the supernode, and its REGISTERs to b"""
        stats = self.edges["a"]["daemon"].stats()
        out = run(["nft", "list", "table", "inet", "refresh"],
                  ns=self.edges["a"]["ns"], check=False)
        m = re.search(r"counter packets (\d+)", out or "")
        # broadcasts (ARP) go through the supernode anyway
        return (stats.get("super", {}).get("tx_pkt", 0)
                - stats.get("super_broadcast", {}).get("tx_pkt", 0),
                int(m.group(1)) if m else -1)

    def _refresh_stream(self, directions):
        senders = [self.sender(s, d, FLOW_HOLD,
                               self.REFRESH_SECS * self.REFRESH_RATE,
                               self.REFRESH_RATE) for s, d in directions]
        try:
            wait_for(lambda: not any(p.alive() for p in senders) or None,
                     self.REFRESH_SECS + 10, interval=0.5)
        finally:
            for p in senders:
                p.stop()
        time.sleep(1)

    def peer_refresh_phase(self):
        """Where frames go one way, nothing but REGISTERs and their ACKs
        tells a that b is still there (the probes of p2p_max_loss, off with
        community.fec, and else only once a REGISTER got lost):
        frames from a to b for 15s, then both ways, then 30s of nothing.
        a is not to take b for idle meanwhile and send through the
        supernode - asking it in time, and taking its frames for word - and
        not to ask b anything while nothing goes"""
        _, row = self.edges["a"]["daemon"].peer(self.edges["b"]["mac"])
        sock = (row or {}).get("sockaddr", "")
        ip, _, port = sock.rpartition(":")
        if not ip or ":" in ip:
            return self.check("refresh", False, "no IPv4 address of b at a "
                              "({!r})".format(sock))
        self.lab.nft(self.edges["a"]["ns"],
                     REGISTERS_COUNTED.format(peer=ip, port=port), "refresh")
        c0 = self._refresh_counts()
        self._refresh_stream([("a", "b")])
        c1 = self._refresh_counts()
        self._refresh_stream([("a", "b"), ("b", "a")])
        c2 = self._refresh_counts()
        time.sleep(self.REFRESH_QUIET)
        c3 = self._refresh_counts()
        run(["nft", "delete", "table", "inet", "refresh"],
            ns=self.edges["a"]["ns"])
        one = (c1[0] - c0[0], c1[1] - c0[1])
        both = (c2[0] - c1[0], c2[1] - c1[1])
        idle = c3[1] - c2[1]
        self.result["refresh"] = {"one_way": one, "both_ways": both,
                                  "idle_registers": idle}
        secs = self.REFRESH_SECS
        # one way: asked in time - a REGISTER each quarter of b's timeout
        # (register_interval), none through the supernode
        interval = self.sc.conf.get("connection", {}).get(
            "register_interval", self.st.register_interval)
        reg_max = secs // max(1, interval // 4) + 2
        self.check("refresh: one way", one[0] == 0 and 0 < one[1] <= reg_max,
                   "{} frames of a through the supernode, {} REGISTERs to b "
                   "in {}s of frames to it".format(one[0], one[1], secs))
        # both ways: b's frames tell a it is there, nothing to ask
        self.check("refresh: both ways", both[0] == 0 and both[1] <= 1,
                   "{} frames of a through the supernode, {} REGISTERs to b "
                   "in {}s of frames both ways".format(both[0], both[1],
                                                       secs))
        self.check("refresh: idle", idle == 0,
                   "{} REGISTERs to b in {}s of nothing".format(
                       idle, self.REFRESH_QUIET))

    # sn_names_start(), sn_names_phase(): how long a is to start without
    # its supernodes' names, and to wait for one to be resolved
    SN_NAMES_NONE = 8
    SN_NAMES_WAIT = 90

    def _netns_etc(self, name):
        """/etc of the namespace of edge or supernode name"""
        node = self.edges.get(name) or self.supernodes[name]
        return os.path.join("/etc/netns", node["ns"])

    def _hosts(self, name, sns):
        """What the edge or supernode name resolves (ip netns exec puts
        these files over /etc's): the names of the supernodes sns, and no
        DNS server - one that does not answer at once, so that a name not
        listed fails straight away"""
        etc = self._netns_etc(name)
        os.makedirs(etc, exist_ok=True)
        lines = ["127.0.0.1 localhost"] + [
            "{} {}".format(self.supernodes[sn]["ip"], sn_name(sn))
            for sn in sns]
        with open(os.path.join(etc, "hosts"), "w") as f:
            f.write("\n".join(lines) + "\n")
        with open(os.path.join(etc, "resolv.conf"), "w") as f:
            f.write("nameserver 127.0.0.1\noptions timeout:1 attempts:1\n")

    def _sn_rows(self, d, sn):
        """The edge's entries for supernode sn, by its address"""
        at = "{}:{}".format(self.supernodes[sn]["ip"], SN_PORT)
        return [row for row in (d.mgmt.try_call("get_supernodes") or [])
                if row.get("sockaddr") == at]

    def sn_names_start(self, d):
        """a, given its supernodes by names it cannot resolve: it is to
        keep running (it crashed at its first registration, with no
        supernode to register with); once sn1's name resolves, it is to
        register there.  Returns how much longer to wait for that"""
        time.sleep(self.SN_NAMES_NONE)
        alive = d.proc.alive()
        self.check("sn names: none resolved", alive and not d.registered(),
                   "a {} {}s without its supernodes' names".format(
                       "alive" if alive else "died ({})".format(
                           describe_exit(d.proc.popen.poll())),
                       self.SN_NAMES_NONE))
        if not alive:
            return 0
        self._hosts("a", ["sn1"])
        t = time.monotonic()
        ok = wait_for(lambda: d.registered() or None, self.SN_NAMES_WAIT,
                      interval=0.5)
        took = time.monotonic() - t
        self.result["sn_names"] = {"registered_after": round(took, 1)}
        self.check("sn names: one resolved", bool(ok),
                   "a registered {:.1f}s after sn1's name resolves".format(
                       took) if ok else "a not registered {}s after sn1's "
                   "name resolves".format(self.SN_NAMES_WAIT))
        return 0

    def sn_names_phase(self):
        """sn2's name resolves too, later: a is to take it up - it never
        tried a name again that did not resolve at its start.  The
        federation told a of sn2 meanwhile (an entry it may purge): one
        entry for it then, the one given by name, which a keeps"""
        d = self.edges["a"]["daemon"]

        def given():
            rows = self._sn_rows(d, "sn2")
            return len(rows) == 1 and rows[0].get("purgeable") == 0 or None

        def federation(sn):
            return self._metrics(sn).get(
                "n3n_supernode_federation_supernodes")
        before = self._sn_rows(d, "sn2")
        # sn1, given sn2 by name, knows it from sn2's registrations
        # meanwhile; one entry more, its own unresolved, than sn2 knows
        fed = (federation("sn1"), federation("sn2"))
        self._hosts("sn1", ["sn2"])
        self._hosts("a", ["sn1", "sn2"])
        t = time.monotonic()
        ok = wait_for(given, self.SN_NAMES_WAIT, interval=1)
        took = time.monotonic() - t
        self.result["sn_names"]["sn2_after"] = round(took, 1)
        self.result["sn_names"]["sn2_before"] = before
        ok_fed = wait_for(lambda: federation("sn1") == federation("sn2")
                          or None, self.SN_NAMES_WAIT, interval=1)
        self.result["sn_names"]["federation"] = {
            "before": fed, "after": (federation("sn1"), federation("sn2"))}
        self.check("sn names: federation",
                   bool(ok_fed) and fed[0] == fed[1] + 1,
                   "sn1, given sn2 by a name it could not resolve, knew {} "
                   "supernodes to sn2's {}, then {} to {}".format(
                       fed[0], fed[1], federation("sn1"), federation("sn2")))
        self.check("sn names: the other resolved", bool(ok),
                   "a has sn2 as given, one entry, {:.1f}s after its name "
                   "resolves".format(took) if ok else
                   "a's entries for sn2 {}s after its name resolves: {}"
                   .format(self.SN_NAMES_WAIT, self._sn_rows(d, "sn2")))

    def _sn_entries(self, mac):
        """{supernode: the address its entry for the MAC has}"""
        out = {}
        for name, sn in sorted(self.supernodes.items()):
            for row in sn["daemon"].mgmt.try_call("get_edges") or []:
                if row.get("macaddr", "").lower() == mac.lower():
                    out[name] = row.get("sockaddr")
        return out

    def _ping(self, src, dst, count=3, interval=0.3):
        """Pings over the tunnel from src to dst's overlay address: how
        many were answered"""
        p = subprocess.run(["ip", "netns", "exec", self.edges[src]["ns"],
                            "ping", "-c", str(count), "-i", str(interval),
                            "-W", "1", self.edges[dst]["overlay"]],
                           capture_output=True, text=True,
                           timeout=30 + count * interval)
        for line in p.stdout.splitlines():
            if " received" in line:
                return int(line.split(",")[1].split()[0])
        return 0

    def _user_b(self, names, back):
        """User b's line out of (or back into) the community files of
        those supernodes, each reloading then"""
        for name in names:
            sn = self.supernodes[name]
            path = sn["community_file"]
            if "community_lines" not in sn:
                with open(path) as f:
                    sn["community_lines"] = f.read().splitlines(True)
            lines = sn["community_lines"]
            with open(path, "w") as f:
                f.writelines(line for line in lines
                             if back or not line.startswith("* b "))
            self.log("{}: user b {} its community file, SIGHUP".format(
                name, "back in" if back else "out of"))
            sn["daemon"].proc.send_signal(signal.SIGHUP)

    def lockout_phase(self):
        """sc.lockout: user b deleted at those supernodes - refused, and
        cut off - then back at all"""
        b = self.edges["b"]
        interval = self.st.register_interval
        logs = {n: self.edges[n]["daemon"].proc.log_path for n in ("a", "b")}
        since = {n: os.path.getsize(p) for n, p in logs.items()}
        self._user_b(self.sc.lockout, back=False)
        t = time.monotonic()

        def out():
            if not self.check_alive_quiet():
                return "dead"
            with open(b["daemon"].proc.log_path, errors="replace") as f:
                refused = any("authentication error" in line for line in f)
            return "ok" if refused and not self._sn_entries(b["mac"]) \
                else None
        ok = wait_for(out, 30 + 6 * interval, interval=0.5) == "ok"
        took = round(time.monotonic() - t, 1)
        entries = self._sn_entries(b["mac"])
        self.result["lockout"] = {"seconds": took, "entries": entries}
        self.check("lockout", ok, "b refused, at no supernode, after {}s"
                   .format(took) if ok else
                   "b at {} after {}s, refused: not in its log".format(
                       entries, took))
        a_at = self._sn_entries(self.edges["a"]["mac"])
        self.check("lockout: a stays", bool(a_at), "a at {}".format(a_at))
        # The reload changed the header keys.  The supernodes that still
        # have the user hold their answer to b's registration - with the
        # new keys - until the federation had the time to refuse it, and
        # drop it when the refusal comes: b gets the keys from none, and is
        # cut off, once a has the new ones from its next registration
        t = time.monotonic()
        got = None

        def cut_off():
            nonlocal got
            got = self._ping("a", "b")
            return got == 0 or None
        wait_for(cut_off, 10 + 3 * interval, interval=0.5)
        self.check("lockout: cut off", got == 0,
                   "out at {}: {} of 3 pings from a to b answered, {}s "
                   "after".format(", ".join(self.sc.lockout), got,
                                  round(time.monotonic() - t, 1)))
        # the reload's new header keys: a has them, b got none
        new_keys = {}
        for n, path in logs.items():
            with open(path, errors="replace") as f:
                f.seek(since[n])
                new_keys[n] = sum("header keys from the supernode" in line
                                  for line in f)
        self.result["lockout"]["new_keys"] = new_keys
        self.check("lockout: no keys", new_keys["a"] and not new_keys["b"],
                   "new header keys since the reload: a {a}, b {b}".format(
                       **new_keys))
        back_at = int(time.time())
        self._user_b(sorted(self.supernodes), back=True)
        t = time.monotonic()
        ok = wait_for(lambda: bool(self._sn_entries(b["mac"])) or None,
                      30 + 6 * interval, interval=0.5)
        took = round(time.monotonic() - t, 1)
        where = self._sn_entries(b["mac"])
        self.check("lockout: back in", bool(ok),
                   "b at {} after {}s".format(where, took))
        # The peers find each other again: each has heard the other
        # directly since b is back, before the frames are counted.  Their
        # entries say p2p also while the frames go through the supernode
        # - a peer not heard for half its timeout - last_p2p (wall clock,
        # as time.time()) tells.  And the REGISTERs that went unanswered
        # while b was cut off count as lost probes of the direct path,
        # which may be taken for lossy (pSp) until a round of probes
        # without loss - probes that go while frames do, so pings go both
        # ways meanwhile
        a = self.edges["a"]

        def heard(edge, peer):
            mode, row = edge["daemon"].peer(peer["mac"])
            return mode == "p2p" and row.get("last_p2p", 0) >= back_at

        def direct():
            self._ping("a", "b", count=2, interval=0.2)
            self._ping("b", "a", count=2, interval=0.2)
            return (heard(a, b) and heard(b, a)) or None
        t = time.monotonic()
        ok = wait_for(direct, 30 + 6 * interval, interval=0.5)

        def seen(edge, peer):
            mode, row = edge["daemon"].peer(peer["mac"])
            if not row:
                return "none"
            return "{} at {}, last_p2p {}s after b was back, loss {}%".format(
                mode, row.get("sockaddr"),
                row.get("last_p2p", 0) - back_at, row.get("loss"))
        self.check("lockout: direct again", bool(ok),
                   "a and b heard each other directly {}s after b was back"
                   .format(round(time.monotonic() - t, 1)) if ok else
                   "not heard directly since b is back - a's b: {}; "
                   "b's a: {}".format(seen(a, b), seen(b, a)))

    def spoof_phase(self):
        """sc.spoof: an edge of user b, in b's namespace, with a's MAC"""
        a, b = self.edges["a"], self.edges["b"]
        before = self._sn_entries(a["mac"])
        sections = self._edge_sections("b", self.sc.sites["b"], b)
        mine = {"tuntap": {"name": "n3n9", "macaddr": a["mac"],
                           "address": "10.99.0.99/{}".format(OVERLAY_PREFIX)},
                "connection": {"bind": "[::]:{}".format(EDGE_PORT + 9)}}
        for section, options in mine.items():
            sections[section] = [(o, v) for o, v in sections[section]
                                 if o not in options] + list(options.items())
        d = Edge(self.lab, "edge-spoof", b["ns"], self._session("spoof"),
                 self.st.binary("edge", None), sections,
                 wrap=self.st.wrap, overlay_ip="10.99.0.99", mac=a["mac"])
        changes = self._net_changes("b")
        d.start()
        try:
            # a few rounds of registrations
            time.sleep(3 * self.st.register_interval)
            after = self._sn_entries(a["mac"])
            with open(d.proc.log_path, errors="replace") as f:
                refused = any("authentication error" in line for line in f)
        finally:
            d.proc.stop()
        # its device, beside b's, is no change of b's network
        time.sleep(1)
        changes = self._net_changes("b") - changes
        self.check("spoof: b's network", changes == 0,
                   "b took its network for changed {} times while the "
                   "spoofing edge's device came and went".format(changes))
        self.result["spoof"] = {"before": before, "after": after,
                                "refused": refused}
        self.check("spoof: refused", refused,
                   "the edge of user b with a's MAC was {}refused".format(
                       "" if refused else "not "))
        self.check("spoof: a stays", after == before,
                   "the supernodes' entries for a's MAC: {} -> {}".format(
                       before, after))

    def check_marked(self):
        """The learned supernodes the edge of udp_lost's site marked as
        reached over UDP only: some of marked, once each"""
        site = self.sc.udp_lost[0]
        with open(self.edges[site]["daemon"].proc.log_path,
                  errors="replace") as f:
            lines = [line for line in f if "UDP only from now on" in line]
        got = []
        for name, sn in sorted(self.supernodes.items()):
            n = sum("[{}:".format(sn["ip"]) in line for line in lines)
            got += [name] * n
        self.result["marked"] = got
        ok = len(got) == len(set(got)) and set(got) <= set(self.sc.marked)
        self.check("marked", ok,
                   "edge {} marked {} as UDP only".format(
                       site, ", ".join(got) or "none"))

    def failover(self):
        """Kill the supernode an edge is at, wait for the edges to move"""
        site = self.sc.failover
        at = self.edges[site]["daemon"].current_supernode() or ""
        victim = None
        for name, sn in self.supernodes.items():
            if at.startswith(sn["ip"] + ":"):
                victim = name
        if not victim:
            return self.check("failover", False,
                              "edge {} is at no known supernode ({!r})"
                              .format(site, at))
        hosted = [s for s, e in self.edges.items()
                  if e.get("on_supernode") == victim]
        if hosted:
            return self.check("failover", False,
                              "edge {} is at {}, which is the edge {} itself"
                              .format(site, victim, hosted[0]))
        self.supernodes[victim]["daemon"].proc.stop(sig=signal.SIGKILL)
        self.killed.add(victim)
        ip = self.supernodes[victim]["ip"] + ":"
        t = time.monotonic()

        def moved():
            if not self.check_alive_quiet():
                return "dead"
            for e in self.edges.values():
                if "daemon" not in e:
                    continue
                now = e["daemon"].current_supernode() or ip
                if now.startswith(ip) or not e["daemon"].registered():
                    return None
            return "ok"
        ok = wait_for(moved, 60 + 4 * self.st.register_interval,
                      interval=0.5) == "ok"
        took = round(time.monotonic() - t, 1)
        where = {s: (e["daemon"].current_supernode() if "daemon" in e
                     else e["registered_at"])
                 for s, e in self.edges.items()}
        self.result["failover"] = {"killed": victim, "seconds": took,
                                   "registered_at": where}
        self.check("failover", ok, "killed {}, edges at {} after {}s".format(
            victim, ", ".join("{} {}".format(s, w)
                              for s, w in sorted(where.items())), took))
        # A round of registrations for the peers to find each other again
        time.sleep(self.st.register_interval + 1)

    @staticmethod
    def _modes_str(modes):
        return ", ".join("{}->{} {}".format(s, d, m or "unknown")
                         for (s, d), m in sorted(modes.items()))

    # 5. The measured burst

    def snapshot(self):
        snap = {}
        for name, d in self.daemons():
            try:
                snap[name] = d.stats()
            except MgmtError as e:
                snap[name] = {"error": str(e)}
        return snap

    def measure(self):
        n = self.st.frames
        # a trickle of frames while the counters are read, which can take
        # seconds (n2n's, under UML): without it an edge may take its peer
        # for idle, and send the first frames of the burst through the
        # supernode while it finds it again
        hold = [self.sender(s, d, FLOW_HOLD, 0, 10)
                for s, d in self.sc.directions()]
        before = self.snapshot()
        for p in hold:
            p.stop()
        senders = {(s, d): self.sender(s, d, FLOW_MEAS, n, self.st.rate)
                   for s, d in self.sc.directions()}
        limit = 10 + 2 * n / self.st.rate
        for p in senders.values():
            wait_for(lambda: not p.alive(), limit)
            p.stop()
        time.sleep(1.0)   # the last frames on their way
        after = self.snapshot()
        modes = self.modes()
        self.result["modes_after"] = {"{}->{}".format(s, d): m
                                      for (s, d), m in modes.items()}

        deltas = {}
        for name in after:
            if "error" in after[name] or "error" in before.get(name, {}):
                continue
            deltas[name] = stats_delta(before[name], after[name])
        self.result["counters"] = {
            name: {t: v for t, v in delta.items()
                   if t in ("transop", "p2p", "super", "sn_fwd",
                            "sn_broadcast") and any(v.values())}
            for name, delta in deltas.items()}

        sent = {}
        for key, p in senders.items():
            sent[key] = self._read_json(p.out.name).get("sent", 0)
        return n, sent, deltas, modes

    def _read_json(self, path):
        try:
            with open(path) as f:
                return json.loads(f.read().strip() or "{}")
        except (OSError, ValueError):
            return {}

    def stop_receivers(self):
        got = {}
        for sname, p in self.receivers.items():
            p.stop()
            got[sname] = self._read_json(p.out.name).get("flows", {})
        return got

    def evaluate(self, n, sent, deltas, modes, received):
        slack = max(5, int(0.02 * n))
        need = int(n * (1 - self.st.loss))
        sn_fwd = sum(deltas.get(sn, {}).get("sn_fwd", {}).get("tx_pkt", 0)
                     for sn in self.supernodes)
        frames = {}
        for (src, dst) in self.sc.directions():
            tag = "{}->{}".format(src, dst)
            meas = received.get(dst, {}).get(str(FLOW_MEAS), {})
            warm = received.get(dst, {}).get(str(FLOW_WARM), {})
            got = meas.get("unique", 0)
            frames[tag] = {
                "sent": sent.get((src, dst), 0),
                "received": got,
                "dup": meas.get("dup", 0),
                "reordered": meas.get("reordered", 0),
                "lat_avg_ms": meas.get("lat_avg_ms"),
                "lat_max_ms": meas.get("lat_max_ms"),
                "warmup_received": warm.get("unique", 0),
                "warmup_gaps": warm.get("gaps", 0),
            }
            self.check("frames:" + tag, got >= need and
                       sent.get((src, dst), 0) == n,
                       "{}/{} arrived ({} dup, {} reordered)".format(
                           got, n, meas.get("dup", 0),
                           meas.get("reordered", 0)))

            tx = deltas.get("edge-" + src, {})
            rx = deltas.get("edge-" + dst, {})
            tx_p2p = tx.get("p2p", {}).get("tx_pkt", 0)
            tx_sup = tx.get("super", {}).get("tx_pkt", 0)
            rx_p2p = rx.get("p2p", {}).get("rx_pkt", 0)
            rx_sup = rx.get("super", {}).get("rx_pkt", 0)
            # a supernode's own edge has no counters of its own: take what
            # the other side counted
            if "daemon" not in self.edges[src]:
                tx_p2p, tx_sup = rx_p2p, rx_sup
            if "daemon" not in self.edges[dst]:
                rx_p2p, rx_sup = tx_p2p, tx_sup
            counts = "{} tx p2p/super {}/{}, {} rx p2p/super {}/{}".format(
                src, tx_p2p, tx_sup, dst, rx_p2p, rx_sup)
            if self.expect == "direct":
                ok = (tx_p2p >= n - slack and tx_sup <= slack and
                      rx_p2p >= got - slack and rx_sup <= slack)
            else:
                ok = (tx_sup >= n - slack and tx_p2p <= slack and
                      rx_sup >= got - slack and rx_p2p <= slack)
            self.check("counters:" + tag, ok, counts)
        self.result["frames"] = frames

        total = n * len(self.sc.directions())
        if self.expect == "direct":
            # and an announcement each way for each edge, which asks a peer
            # that is new to it again (after a failover, say) through the
            # supernode, see src/announce.h
            ok = sn_fwd <= slack + 2 * len(self.edges)
        else:
            ok = sn_fwd >= total - slack
        self.check("relay:supernodes", ok,
                   "sn_fwd {} for {} frames sent".format(sn_fwd, total))

        want = "p2p" if self.expect == "direct" else "pSp"
        stayed = all((m == "p2p") == (want == "p2p") for m in modes.values())
        self.check("path:after", stayed, self._modes_str(modes))

    def check_gateway(self):
        """An address beyond the community, through the gateway edge"""
        gw = self.sc.gateway
        src = [s for s in self.edges if s != gw][0]
        gw_ns, src_ns = self.edges[gw]["ns"], self.edges[src]["ns"]
        # on lo, which a new namespace has down
        run(["ip", "-n", gw_ns, "link", "set", "lo", "up"])
        run(["ip", "-n", gw_ns, "addr", "add", GATEWAY_TARGET + "/32",
             "dev", "lo"])
        if not self.sc.route_all:
            # with tuntap.route_all, the edge's routes take it there
            run(["ip", "-n", src_ns, "route", "add", GATEWAY_NET,
                 "dev", "n3n0"])
        recv = self.lab.spawn(
            "recv-gateway", gw_ns,
            [sys.executable, TRAFFIC_PY, "recv", "--bind",
             "{}:{}".format(GATEWAY_TARGET, TRAFFIC_PORT)],
            stdout_path=os.path.join(self.workdir, "recv-gateway.json"))
        time.sleep(0.5)
        # the first ones may go while the edge asks for the gateway's MAC
        subprocess.run(["ip", "netns", "exec", src_ns, sys.executable,
                        TRAFFIC_PY, "send",
                        "--src", self.edges[src]["overlay"],
                        "--to", "{}:{}".format(GATEWAY_TARGET, TRAFFIC_PORT),
                        "--flow", "9", "--count", "20", "--rate", "20"],
                       capture_output=True, timeout=30)
        time.sleep(0.5)
        recv.stop()
        flows = self._read_json(recv.out.name).get("flows", {})
        got = flows.get("9", {}).get("unique", 0)
        self.check("gateway", got >= 15,
                   "{} of 20 datagrams to {} through {}".format(
                       got, GATEWAY_TARGET, gw))

    def check_exit(self):
        """What the other edge sees of the gateway's as an exit (its
        announcement, src/exit_probe.h): one its probe went through, one set
        by tuntap.exit = yes, or none"""
        gw = self.sc.gateway
        src = [s for s in self.edges if s != gw][0]
        want = {"nat": 0x81, "yes": 0x41, "none": 0}[self.sc.exit]

        def seen():
            _, row = self.edges[src]["daemon"].peer(self.edges[gw]["mac"])
            return (row or {}).get("exit")
        if want:
            wait_for(lambda: (seen() or 0) & want == want, 25, interval=0.5)
        else:
            # the first probe and its time to answer, then a while more
            time.sleep(14)
        got = seen()
        ok = (got is not None) and ((got & want) == want if want
                                    else got == 0)
        what = {"nat": "a probe through its host came back",
                "yes": "tuntap.exit = yes",
                "none": "no exit: its host does not forward"}[self.sc.exit]
        self.check("exit", ok, "{} sees {} as exit {} - {}".format(
            src, gw, "none" if got is None else hex(got), what))
        if not want:
            return

        # and the other edge's own check through it (probe_exits, as the
        # tray app's menu or the page asks for it): through an exit whose
        # host forwards, it comes back; through one that only says it is -
        # set, without forwarding - it does not
        mgmt = self.edges[src]["daemon"].mgmt
        expect = "ok" if self.sc.exit == "nat" else "failed"

        def check():
            _, row = self.edges[src]["daemon"].peer(self.edges[gw]["mac"])
            return (row or {}).get("exit_check")
        started = mgmt.try_call("probe_exits")
        wait_for(lambda: check() == expect, 10, interval=0.5)
        got = check()
        self.check("exit check", got == expect,
                   "{}'s check through {}: {} ({})".format(
                       src, gw, got, started))

    def _fake_resolvectl(self):
        """A resolvectl first in the edge's PATH, which writes down what it
        is asked, and whether it has CAP_NET_ADMIN (bit 12 of CapEff): what
        systemd-resolved asks of who sets a link's DNS server.  In a
        directory of its own in /tmp, which the edge reaches after it
        dropped its privileges - in CI, the workdir is below the runner's
        home, which it cannot enter."""
        bindir = tempfile.mkdtemp(prefix="n3ntest-fakebin-")
        os.chmod(bindir, 0o755)
        self.fakebin = bindir
        self.resolvectl_log = os.path.join(bindir, "resolvectl.log")
        script = os.path.join(bindir, "resolvectl")
        with open(script, "w") as f:
            f.write("#!/bin/sh\n"
                    "eff=$(sed -n 's/^CapEff:[[:space:]]*//p' "
                    "/proc/$$/status)\n"
                    "echo \"$* cap=$(( (0x$eff >> 12) & 1 ))\" >> {}\n"
                    .format(self.resolvectl_log))
        os.chmod(script, 0o755)
        # for the edge, which has dropped its privileges by then
        open(self.resolvectl_log, "w").close()
        os.chmod(self.resolvectl_log, 0o666)
        path = os.environ.get("PATH", "")
        return ["env", "PATH={}:{}".format(bindir, path)]

    def _resolvectl_calls(self):
        try:
            with open(self.resolvectl_log) as f:
                return [line.strip() for line in f]
        except OSError:
            return []

    def _route_all_state(self, ns, sn_ip):
        """Whether the edge's rules are there, and where the host's
        traffic to a supernode goes"""
        rules = run(["ip", "-4", "rule"], ns=ns)
        host = run(["ip", "route", "get", sn_ip], ns=ns)
        return "0x6e33" in rules, "dev n3n0" in host

    def check_route_all_switch(self):
        """tuntap.route_all without tuntap.gateway at the start: through the
        exit peer once set_gateway names it, directly again with "", (with
        "reload") the same by a reload of the configuration file, and
        through it from the page's button; an edge that did not start
        with tuntap.route_all refuses it (Linux, no mark on its sockets)"""
        gw = self.sc.gateway
        src = [s for s in self.edges if s != gw][0]
        ns = self.edges[src]["ns"]
        mgmt = self.edges[src]["daemon"].mgmt
        exit_ip = self.edges[gw]["overlay"]
        sn_ip = self.supernodes[sorted(self.supernodes)[0]]["ip"]

        info = mgmt.call("get_info")
        state = self._route_all_state(ns, sn_ip)
        self.check("switch:waiting",
                   info.get("route_all") == 0 and state == (False, False),
                   "get_info route_all {}, gateway {!r}; rules {}, host "
                   "into n3n0 {}".format(info.get("route_all"),
                                         info.get("gateway"), *state))

        on = mgmt.call("set_gateway", [exit_ip], password="n3n")
        state = self._route_all_state(ns, sn_ip)
        self.check("switch:on", on.get("route_all") == 1
                   and on.get("gateway") == exit_ip and state == (True, True),
                   "set_gateway {}: {}; rules {}, host into n3n0 {}".format(
                       exit_ip, on, *state))

        # with a DNS server: by resolvectl, which needs CAP_NET_ADMIN, that
        # the edge, its privileges dropped, hands on as an ambient one
        dns = mgmt.call("set_gateway", [exit_ip, "192.0.2.53"],
                        password="n3n")
        calls = self._resolvectl_calls()
        self.check("switch:dns", dns.get("dns") == "192.0.2.53"
                   and "dns n3n0 192.0.2.53 cap=1" in calls
                   and "domain n3n0 ~. cap=1" in calls,
                   "set_gateway with a DNS server: {}; resolvectl: {}".format(
                       dns, calls))

        off = mgmt.call("set_gateway", [""], password="n3n")
        calls = self._resolvectl_calls()
        self.check("switch:dns back", calls[-1:] == ["revert n3n0 cap=1"],
                   "off, resolvectl: {}".format(calls[-1:]))
        state = self._route_all_state(ns, sn_ip)
        self.check("switch:off", off.get("route_all") == 0
                   and state == (False, False),
                   "set_gateway \"\": {}; rules {}, host into n3n0 {}".format(
                       off, *state))

        try:
            mgmt.call("set_gateway", ["10.98.0.1"], password="n3n")
            refused = "taken"
        except MgmtError as e:
            refused = str(e)
        self.check("switch:outside", "subnet" in refused,
                   "an exit peer outside the subnet: {}".format(refused))

        # the configuration file names the exit peer, a reload applies it;
        # then without it again - where the edge can read the file again
        d = self.edges[src]["daemon"]
        for with_it in ((True, False) if self.sc.route_all == "reload"
                        else ()):
            d.sections["tuntap"] = [(o, v) for o, v in d.sections["tuntap"]
                                    if o != "gateway"]
            if with_it:
                d.sections["tuntap"].append(("gateway", exit_ip))
            write_conf(d.conf, d.sections)
            res = mgmt.call("reload", password="n3n")
            state = self._route_all_state(ns, sn_ip)
            self.check("switch:reload " + ("on" if with_it else "off"),
                       "tuntap.gateway" in res.get("applied", [])
                       and state == (with_it, with_it),
                       "reload: {}; rules {}, host into n3n0 {}".format(
                           res, *state))

        # the page's button at the peer, as it is on the page
        _, page = mgmt.http("GET", "/")
        button = re.search(rb"name=exit value=([0-9.]+)", page)
        value = button.group(1).decode() if button else ""
        status, _ = mgmt.http("POST", "/page", "exit=" + value,
                              password="n3n")
        _, page = mgmt.http("GET", "/")
        state = self._route_all_state(ns, sn_ip)
        self.check("switch:page", value == exit_ip and status == 303
                   and state == (True, True)
                   and b"the exit peer <span class=mono>" +
                   exit_ip.encode() in page
                   and b'<span class="b info">exit</span>' in page,
                   "the button for {!r}: HTTP {}; rules {}, host into n3n0 "
                   "{}".format(value, status, *state))

        other = self.edges[gw]["daemon"].mgmt
        try:
            other.call("set_gateway", [self.edges[src]["overlay"]],
                       password="n3n")
            refused = "taken"
        except MgmtError as e:
            refused = str(e)
        self.check("switch:not armed", "started with" in refused,
                   "on {}, started without tuntap.route_all: {}".format(
                       gw, refused))

    def check_route_all(self):
        """tuntap.route_all: the host's traffic into the tunnel, the edge's
        own (with its firewall mark) outside, and all of it taken back
        when the edge stops"""
        src = [s for s in self.edges if s != self.sc.gateway][0]
        ns = self.edges[src]["ns"]
        sn_ip = self.supernodes[sorted(self.supernodes)[0]]["ip"]
        rules = run(["ip", "-4", "rule"], ns=ns)
        want = ("not from all fwmark 0x6e33 lookup 28211",
                "from all lookup main suppress_prefixlength 0")
        self.check("route-all:rules", all(w in rules for w in want),
                   " / ".join(line.strip() for line in rules.splitlines()
                              if "0x6e33" in line or "suppress" in line))
        host = run(["ip", "route", "get", sn_ip], ns=ns)
        own = run(["ip", "route", "get", sn_ip, "mark", "0x6e33"], ns=ns)
        self.check("route-all:host", "dev n3n0" in host,
                   "to {}: {}".format(sn_ip, host.strip()))
        self.check("route-all:edge", "dev n3n0" not in own,
                   "to {} with the mark: {}".format(sn_ip, own.strip()))
        self.killed.add("edge-" + src)
        code = self.edges[src]["daemon"].proc.stop()
        left = run(["ip", "-4", "rule"], ns=ns) + \
            run(["ip", "-6", "rule"], ns=ns, check=False)
        self.check("route-all:taken back",
                   code in (0, -15) and "0x6e33" not in left
                   and "suppress" not in left,
                   "on SIGTERM: {}, rules left: {}".format(
                       describe_exit(code),
                       [line.strip() for line in left.splitlines()
                        if "0x6e33" in line or "suppress" in line]))

    def _address6(self, sname):
        """An edge's IPv6 address, as its log says it"""
        try:
            with open(self.edges[sname]["daemon"].proc.log_path,
                      errors="replace") as f:
                for line in f:
                    if "IPv6 address of the device: " in line:
                        return line.split(": ")[-1].strip().split("/")[0]
        except OSError:
            pass
        return None

    def check_inner6(self):
        """A ping over IPv6 inside the tunnel, each way: neighbour discovery
        - the kernel's on a TAP device, the edge's on a TUN device"""
        for src, dst in (("a", "b"), ("b", "a")):
            addr = self._address6(dst)
            if not addr:
                self.check("ipv6:{}->{}".format(src, dst), False,
                           "no IPv6 address in the log of " + dst)
                continue
            if not shutil.which("ping"):
                self.check("ipv6:{}->{}".format(src, dst), False,
                           "no ping command (iputils-ping) to try it with")
                continue
            # the first may go while the MAC is asked for
            p = subprocess.run(["ip", "netns", "exec", self.edges[src]["ns"],
                                "ping", "-6", "-c", "5", "-i", "0.3",
                                "-W", "2", addr],
                               capture_output=True, text=True, timeout=30)
            got = 0
            for line in p.stdout.splitlines():
                if " received" in line:
                    got = int(line.split(",")[1].split()[0])
            self.check("ipv6:{}->{}".format(src, dst), got >= 3,
                       "{} of 5 pings to {} answered".format(got, addr))

    def _site_option(self, sname, section, option, default=None):
        """An option of an edge's configuration, as the scenario gives it"""
        value = default
        for conf in (self.sc.conf, self.sc.sites[sname].conf):
            value = (conf or {}).get(section, {}).get(option, value)
        return value

    def _mcast_case(self, src, dst, kind, send, listen):
        """What of 10 marked datagrams or frames from src got to dst"""
        s_ns, d_ns = self.edges[src]["ns"], self.edges[dst]["ns"]
        name = "mcast-{}{}-{}".format(src, dst, kind)
        recv = self.lab.spawn(
            name, d_ns, [sys.executable, MCAST_PY, "listen"] + listen,
            stdout_path=os.path.join(self.workdir, name + ".json"))
        time.sleep(0.5)
        subprocess.run(["ip", "netns", "exec", s_ns, sys.executable,
                        MCAST_PY, "send"] + send,
                       capture_output=True, timeout=30)
        time.sleep(0.5)
        recv.stop()
        return self._read_json(recv.out.name)

    def check_multicast(self):
        """Multicast and broadcast inside the tunnel, each way: IPv4 to
        SSDP's group (and IPv6, with inner6) only where both edges allow
        multicast (filter.allow_multicast) - else the one that does not
        counts the drop - broadcast always; and between TAP edges, frames
        to multicast MACs as the multicast packets: those of IPv4 and IPv6,
        and of protocols without IP (NetBEUI's NetBIOS, PROFINET's DCP);
        frames to the broadcast MAC always; and to an IEEE link-local one
        (LLDP's 01:80:c2:00:00:0e) never, the sending edge dropping and
        counting them, whatever the option"""
        for src, dst in (("a", "b"), ("b", "a")):
            allow = {s: self._site_option(s, "filter", "allow_multicast",
                                          False) for s in (src, dst)}
            tap = all(self._site_option(s, "tuntap", "type", "tap") == "tap"
                      for s in (src, dst))
            ok = allow[src] and allow[dst]
            way = "{}->{}".format(src, dst)
            before = {s: self.edges[s]["daemon"].stats() for s in (src, dst)}

            cases = [("ip4", ["ip4", "--to", MCAST_GROUP4,
                              "--port", str(MCAST_PORT)],
                      ["ip4", "--group", MCAST_GROUP4,
                       "--port", str(MCAST_PORT)], ok),
                     ("bcast", ["ip4", "--port", str(BCAST_PORT)],
                      ["ip4", "--port", str(BCAST_PORT)], True)]
            if self.sc.inner6:
                cases.append(("ip6", ["ip6", "--to", MCAST_GROUP6,
                                      "--port", str(MCAST_PORT)],
                              ["ip6", "--group", MCAST_GROUP6,
                               "--port", str(MCAST_PORT)], ok))
            for kind, send, listen, expect in cases:
                got = self._mcast_case(src, dst, kind, send,
                                       listen).get("rx", 0)
                self.check("mcast:{}:{}".format(way, kind),
                           (got >= 8) if expect else (got == 0),
                           "{} of 10 {} ({})".format(
                               got, kind, "expected" if expect
                               else "dropped as expected" if got == 0
                               else "should have been dropped"))

            if tap:
                macs = (("01:00:5e:7f:ff:fa", ok), ("33:33:00:00:00:0c", ok),
                        ("03:00:00:00:00:01", ok), ("01:0e:cf:00:00:00", ok),
                        ("ff:ff:ff:ff:ff:ff", True),
                        ("01:80:c2:00:00:0e", False))
                for mac, expect in macs:
                    # no colons in file names: the logs are uploaded
                    got = self._mcast_case(src, dst,
                                           "l2-" + mac.replace(":", ""),
                                           ["l2", "--to", mac],
                                           ["l2"]).get(mac, 0)
                    self.check("mcast:{}:l2 {}".format(way, mac),
                               (got >= 8) if expect else (got == 0),
                               "{} of 10 frames to {}".format(got, mac))

            if tap:
                # the link-local frames: dropped by the sender itself, not
                # left to the supernodes
                after = self.edges[src]["daemon"].stats()
                n = stats_delta(before[src], after).get(
                    "multicast_drop", {}).get("tx_pkt", 0)
                self.check("mcast:{}:link-local".format(way), n >= 10,
                           "{} multicast_drop tx_pkt on {}".format(n, src))

            if not ok:
                # the edge that does not allow it counts what it dropped:
                # the sender on the way out, else the receiver on the way in
                after = {s: self.edges[s]["daemon"].stats()
                         for s in (src, dst)}
                if not allow[src]:
                    who, field = src, "tx_pkt"
                else:
                    who, field = dst, "rx_pkt"
                n = stats_delta(before[who], after[who]).get(
                    "multicast_drop", {}).get(field, 0)
                self.check("mcast:{}:counted".format(way), n > 0,
                           "{} multicast_drop {} on {}".format(n, field, who))

    # 6. All of it

    def execute(self):
        try:
            self.log("building {} ({})".format(self.sc.nat_summary(),
                                               self.sc.desc))
            self.build()
            self.start_supernodes()
            self.start_edges()
            self.check_transport()
            self.start_receivers()
            self.wait_nat_classes(timeout=45)
            if self.check_alive("nat classification"):
                self.warm_up()
            if self.sc.outage and self.check_alive("warm-up"):
                self.outage_phase()
            elif self.sc.roam and self.check_alive("warm-up"):
                self.roam_phase()
            if self.sc.udp_lost and self.check_alive("warm-up"):
                self.udp_lost_phase()
            if self.sc.lossy and self.check_alive("warm-up"):
                self.lossy_phase()
            if self.sc.pong_lost and self.check_alive("warm-up"):
                self.pong_lost_phase()
            if self.sc.sn_lossy and self.check_alive("warm-up"):
                self.sn_lossy_phase()
            if self.sc.fec_loss and self.check_alive("warm-up"):
                self.fec_phase()
            if self.sc.fec_oneway and self.check_alive("warm-up"):
                self.fec_oneway_phase()
            if self.sc.sn_names and self.check_alive("warm-up"):
                self.sn_names_phase()
            if self.sc.peer_refresh and self.check_alive("warm-up"):
                self.peer_refresh_phase()
            if self.sc.load and self.check_alive("warm-up"):
                self.load_phase()
            if self.sc.spoof and self.check_alive("warm-up"):
                self.spoof_phase()
            if self.sc.lockout and self.check_alive("warm-up"):
                self.lockout_phase()
            if self.sc.failover and self.check_alive("warm-up"):
                self.failover()
            if self.sc.udp_lost and self.check_alive("warm-up"):
                self.check_marked()
            if self.sc.reload and self.check_alive("warm-up"):
                self.reload_phase()
            if self.sc.tcp_burst and self.check_alive("warm-up"):
                self.tcp_burst_phase()
            if self.sc.spray and self.check_alive("warm-up"):
                self.spray_phase()
            if self.sc.other_dev and self.check_alive("warm-up"):
                self.other_dev_phase()
            if self.sc.flood and self.check_alive("warm-up"):
                self.flood_start()
            if self.check_alive("warm-up"):
                n, sent, deltas, modes = self.measure()
                received = self.stop_receivers()
                self.evaluate(n, sent, deltas, modes, received)
                if self.sc.outage:
                    self.check_span(received, "outage",
                                    self.sc.outage_max_gap)
                elif self.sc.roam:
                    self.check_span(received, "roam", self.sc.roam_max_gap)
                if self.check_alive("measurement"):
                    self.check_descriptions("description after")
                    self.check_announcements("announced after")
                    self.check_metrics()
                    if self.sc.metrics_remote:
                        self.check_metrics_remote()
                    if self.sc.loss_counts:
                        self.check_loss_counts()
            if self.sc.flood and self.flood:
                self.flood_check()
            if self.sc.route_all in ("switch", "reload") and \
                    self.check_alive("measurement"):
                self.check_route_all_switch()
            if self.sc.gateway and self.check_alive("measurement"):
                self.check_gateway()
            if self.sc.exit and self.check_alive("measurement"):
                self.check_exit()
            if self.sc.route_all and self.check_alive("gateway"):
                self.check_route_all()
            if self.sc.inner6 and self.check_alive("measurement"):
                self.check_inner6()
            if self.sc.multicast and self.check_alive("measurement"):
                self.check_multicast()
            if self.sc.max_moves is not None:
                self.check_moves()
            self._dump_state()
        except LabError as e:
            self.check("setup", False, str(e))
        except Exception as e:   # keep the lab from leaking
            self.check("harness", False, "{}: {}".format(type(e).__name__, e))
            raise
        finally:
            self._teardown()
        self.result["checks"] = [c.as_dict() for c in self.checks]
        self.result["ok"] = all(c.ok for c in self.checks) and \
            bool(self.checks)
        self.result["seconds"] = round(time.monotonic() - self.t0, 1)
        self.result["workdir"] = self.workdir
        with open(os.path.join(self.workdir, "result.json"), "w") as f:
            json.dump(self.result, f, indent=2, sort_keys=True)
        return self.result

    def check_moves(self):
        """How often each edge moved its peer to another address: with
        more than one way to it, it should keep one while that one works
        (see check_known_peer_sock_change())"""
        # a few more rounds of registration, which bring the other ways
        # to each peer up again, with a trickle of frames both ways as
        # between edges in use
        hold = 4 * self.st.register_interval
        self.log("watching the peers' addresses for {}s".format(hold))
        trickle = [self.sender(s, d, FLOW_HOLD, 0, 10)
                   for s, d in self.sc.directions()]
        time.sleep(hold)
        for p in trickle:
            p.stop()
        for sname, e in sorted(self.edges.items()):
            if "daemon" not in e:
                continue
            with open(e["daemon"].proc.log_path, errors="replace") as f:
                moves = [line.strip() for line in f
                         if re.search(r"peer \S+ changed \[", line)]
            detail = "{} moves of its peer".format(len(moves))
            if moves:
                detail += ", the last: " + moves[-1].split("peer ", 1)[-1]
            self.check("moves:" + sname, len(moves) <= self.sc.max_moves,
                       detail)

    def _dump_state(self):
        state = {}
        for name, d in self.daemons():
            state[name] = {m: d.mgmt.try_call(m) for m in
                           ("get_info", "get_edges", "get_supernodes",
                            "get_packetstats")}
        with open(os.path.join(self.workdir, "state.json"), "w") as f:
            json.dump(state, f, indent=2)
        with open(os.path.join(self.workdir, "nft-counters.txt"), "w") as f:
            for name, ns in sorted(self.routers.items()):
                f.write("### {}\n{}\n".format(name, self.lab.nft_dump(ns)))

    def _teardown(self):
        # Stop the daemons through SIGTERM first, so a crash on the way
        # out shows up
        self.check_alive("the end of the run")
        daemons = self.daemons()
        if self.sc.sn_names:
            for name in ("a", "sn1"):
                shutil.rmtree(self._netns_etc(name), ignore_errors=True)
        for p in self.receivers.values():
            p.stop()
        exits = {}
        for name, d in reversed(daemons):
            if d.proc.stopped:
                continue
            was_alive = d.proc.alive()
            code = d.proc.stop()
            if was_alive:
                exits[name] = code
        for name, code in sorted(exits.items()):
            clean = code == 0 or code == -15
            if not clean:
                self.check("exit:" + name, False,
                           "on SIGTERM: {}".format(describe_exit(code)))
        self.lab.teardown()
        if getattr(self, "fakebin", None):
            if os.path.exists(self.resolvectl_log):
                shutil.copy(self.resolvectl_log, self.workdir)
            shutil.rmtree(self.fakebin, ignore_errors=True)
