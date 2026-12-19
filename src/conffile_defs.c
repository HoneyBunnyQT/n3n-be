/*
 * Copyright (C) 2023-25 Hamish Coleman
 * SPDX-License-Identifier: GPL-3.0-only
 *
 * Internal monolithic configuration definitions
 */

#include <n2n_typedefs.h>       // for n2n_edge_conf_t
#include <n3n/conffile.h>
#include <n3n/resolve.h>        // for RESOLVE_LIST_SUPERNODE, RESOLVE_LIST...
#include <stddef.h>
#include <stdlib.h>             // for calloc, free
#include <string.h>             // for strlen, strcpy

#include "auth.h"               // for N3N_KDF_PEARSON, N3N_KDF_PBKDF2
#include "exit_probe.h"         // for N3N_EXIT_AUTO, ...
#include "fec.h"                // for N3N_FEC_MODE_NONE, ...
#include "role_client.h"        // for P2P_MAX_LOSS_AUTO
#include "n2n_define.h"


static struct n3n_conf_str2id_data kdf_data[] = {
    {
        .id = N3N_KDF_PEARSON,
        .name = "pearson",
    },
    {
        .id = N3N_KDF_PBKDF2,
        .name = "pbkdf2",
    },
    {},
};

static struct n3n_conf_option section_auth[] = {
    {
        .name = "password",
        .type = n3n_conf_password,
        .offset = offsetof(n2n_edge_conf_t, auth_password),
        .desc = "Password for user-password edge authentication",
        .help = "If the environment contains N3N_PASSWORD then that is used "
                "as the default for this setting."
    },
    {
        .name = "password_derivation",
        .type = n3n_conf_str2id,
        .str2id_data = kdf_data,
        .offset = offsetof(n2n_edge_conf_t, password_derivation),
        .desc = "How the user's key is made of the password",
        .help = "pearson, the default, as n2n and n3n always did: one quick "
                "hash, so whoever has the supernode's list of users can try "
                "millions of passwords a second against a public key.  "
                "pbkdf2 makes the key slowly (PBKDF2-HMAC-SHA256, 600000 "
                "rounds, salted with the user's name): each guess costs as "
                "much as the edge's start does, a fraction of a second on a "
                "PC, some seconds on a small router.  The user's public key "
                "at the supernode has to be made the same way (tools keygen "
                "USER PASSWORD pbkdf2); the supernode itself need not know, "
                "one of any version does.  See "
                "docs/configure/Authentication.md",
    },
    {
        .name = "pubkey",
        .type = n3n_conf_publickey,
        .offset = offsetof(n2n_edge_conf_t, federation_public_key),
        .desc = "federation public key",
        .help = "Used with user-password authentication.",
    },
    // TODO: the connection.description is repurposed as a username for auth
    {.name = NULL},
};

static struct n3n_conf_str2id_data exit_data[] = {
    {
        .id = N3N_EXIT_AUTO,
        .name = "auto",
    },
    {
        .id = N3N_EXIT_YES,
        .name = "yes",
    },
    {
        .id = N3N_EXIT_NO,
        .name = "no",
    },
    {},
};

static struct n3n_conf_str2id_data p2p_max_loss_data[] = {
    {
        .id = P2P_MAX_LOSS_AUTO,
        .name = "auto",
    },
    {},
};

static struct n3n_conf_str2id_data fec_mode_data[] = {
    {
        .id = N3N_FEC_MODE_NONE,
        .name = "none",
    },
    {
        .id = N3N_FEC_MODE_AUTO,
        .name = "auto",
    },
    {
        .id = N3N_FEC_MODE_ALWAYS,
        .name = "always",
    },
    {},
};

static struct n3n_conf_option section_community[] = {
    {
        .name = "cipher",
        .type = n3n_conf_transform,
        .offset = offsetof(struct n3n_conf_community, cipher),
        .desc = "The name of the cipher to use",
        .help = "Choose from any of the registered ciphers for payload "
                "encryption (requires a key). "
                "(eg: Twofish, AES, ChaCha20, Speck; n3n-be-edge help "
                "transform lists those built in).  The fastest variant "
                "this CPU has is taken; one of them can be asked for "
                "after a slash, e.g. AES/AES-NI or Speck/plain C (the "
                "names as n3n-be-edge help transform has them, in any "
                "case, the blanks and dashes left out as you like).",
    },
    {
        .name = "compression",
        .type = n3n_conf_compression,
        .offset = offsetof(struct n3n_conf_community, compression),
        .desc = "Compress outgoing data packets",
        .help = "none, lzo, or zstd (only in a build with zstd; "
                "n3n-be-edge help transform lists those built in).",
    },
    {
        .name = "fec",
        .type = n3n_conf_str2id,
        .str2id_data = fec_mode_data,
        .offset = offsetof(struct n3n_conf_community, fec),
        .desc = "Forward error correction: frames lost undone",
        .help = "none, auto or always.  With auto, the frames to a peer "
                "go in groups - of up to 32, or 10 ms - and after each group "
                "as many repairs as the loss on the way to that peer asks "
                "for, more where it comes in bursts (a Reed-Solomon code), "
                "fewer where they would fill the line, riding along in the next "
                "PACKETs where they fit, else in PACKETs of their own: any "
                "of the group's frames lost, up to as many as there are "
                "repairs, are undone by the receiving edge.  always sends "
                "a repair per group at least, whatever the loss.  The "
                "edges count the PACKETs from each other for that, and "
                "tell; every edge of the community needs to know it "
                "(n3n-be of 2026-10 on): one that does not drops such "
                "PACKETs.  See docs/advanced/FEC.md",
    },
    {
        .name = "header_encryption",
        .type = n3n_conf_headerenc,
        .offset = offsetof(struct n3n_conf_community, header_encryption),
        .desc = "Enable header encryption",
        .help = "All edges within the same community must set this the "
                "same, and the supernode needs to have the community "
                "defined.  Hides the community name and adds replay "
                "protection.",
    },
    {
        .name = "key",
        .type = n3n_conf_strdup,
        .offset = offsetof(struct n3n_conf_community, encrypt_key),
        .desc = "The encryption key (ASCII)",
        .help = "All edges within the same community must use the same key. "
                "If no key is specified then the edge uses cleartext mode "
                "(no encryption).",
    },
    {
        .name = "key_derivation",
        .type = n3n_conf_str2id,
        .str2id_data = kdf_data,
        .offset = offsetof(struct n3n_conf_community, key_derivation),
        .desc = "How the cipher's key is made of community.key",
        .help = "pearson, the default, as n2n and n3n always did: one quick "
                "hash, so whoever recorded a packet can try millions of keys "
                "a second against it.  pbkdf2 makes the cipher's key slowly "
                "(PBKDF2-HMAC-SHA256, 600000 rounds, salted with the "
                "community's name; 256 bits for every cipher): each guess "
                "costs as much as the edge's start does, a fraction of a "
                "second on a PC, some seconds on a small router.  All edges "
                "of a community must set this the same, as its key and "
                "cipher - also those of n3n and n2n, which have no pbkdf2; "
                "the supernode need not know.  A key made at random and long "
                "needs none of it.  See docs/configure/Security.md",
    },
    {
        .name = "name",
        .type = n3n_conf_strncpy,
        .length = N2N_COMMUNITY_SIZE,
        .offset = offsetof(struct n3n_conf_community, community_name),
        .desc = "The name of the community to join",
        .help = "All edges within the same community appear on the same LAN "
                "(layer 2 network segment).  A name has up to 19 "
                "characters, a longer one is cut.  The characters "
                ". * + ? [ ] \\ cannot be used: they would make a regular "
                "expression for a supernode.",
    },
    {
        .name = "network",
        .type = n3n_conf_ip_subnet,
        .offset = offsetof(struct n3n_conf_community, network),
        .desc = "The address range of this community",
        .help = "Only on a supernode, in a [community NAME] section: the "
                "range (eg: 10.1.2.0/24) its auto ip address service hands "
                "out addresses from.  Without it the supernode chooses one "
                "within supernode.auto_ip_min and auto_ip_max.",
    },
    {
        .name = "supernode",
        .type = n3n_conf_hostname_str,
        .offset = RESOLVE_LIST_SUPERNODE,
        .desc = "Add a supernode",
        .help = "Multiple supernodes can be specified, each one as a "
                "host:port string, which will be resolved if needed. "
                "If no port is provided, a default of 7654 will be used.  "
                "The supernodes of all community sections form one list.  "
                "With udp:// or tcp:// in front, a supernode is used over "
                "that transport only; given both ways with the same host "
                "(eg: sn.example.org:7654 and tcp://sn.example.org:443), it "
                "is one supernode, reached over TCP at the tcp:// address "
                "(see connection.tcp_fallback).  With tcp:// on every one, "
                "the edge uses TCP only, as with connect_tcp.  A name that "
                "does not resolve - no DNS yet at boot - is tried again, "
                "every 30 seconds while it fails, and its supernode used "
                "once it does; the edge starts all the same, and waits for "
                "one, if none resolves.",
    },
    {
        .name = "user",
        .type = n3n_conf_strlist,
        .offset = offsetof(struct n3n_conf_community, users),
        .desc = "Allow a user, by name and public key",
        .help = "Only on a supernode, in a [community NAME] section: "
                "\"NAME PUBLICKEY\" as the \"tools keygen\" command prints it, "
                "without its leading '*'.  May be given more than once.  A "
                "community with users needs user/password authentication and "
                "header encryption of all its edges.",
    },
    {.name = NULL},
};

static struct n3n_conf_option section_connection[] = {
    {
        .name = "advertise_addr",
        .type = n3n_conf_n2n_sock_addr,
        .offset = offsetof(n2n_edge_conf_t, client.preferred_sock),
        .desc = "Set local address to advertise",
        .help = "Defaulting to auto, edges on the same network find each "
                "other by multicast (see local_discovery) and no address is "
                "advertised.  If multicast does not work there (e.g: it is "
                "disabled on the router), a local IPv4 or IPv6 address "
                "(e.g: 192.168.1.5 or [fd00::5]) can be given here; the "
                "supernode then tells it to other edges, which try to reach "
                "this edge there.  'detect' advertises the address this edge "
                "sends from towards the supernode.  This can assist with "
                "forming a peer-to-peer connection with hosts on the same "
                "internal network.  It does not help with NAT piercing.",
    },
    {
        .name = "allow_p2p",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, client.allow_p2p),
        .desc = "Control use of peer-to-peer packets",
        .help = "Defaulting to true, this setting can be used to enable or "
                "disable the use of peer-to-peer connections.  This might "
                "be used if the network is known to be hostile to p2p.  See "
                "also the connect_tcp setting as they are used together.  "
                "Without p2p the edge still tells its peers who it is "
                "(description, address), through the supernode.",
    },
    {
        .name = "bind",
        .type = n3n_conf_sockaddr,
        .offset = offsetof(n2n_edge_conf_t, bind_address),
        .desc = "bind to local addresses and/or ports",
        .help = "One or more [address]:[port], separated by spaces, to bind. "
                "This can be useful to allow home router's port forwarding to "
                "point to a known port, or when coupled with a local ip "
                "address can help with restriction to a certain LAN or WiFi "
                "interface.  By default, the daemon binds to any interface. "
                "The supernode answers edges on each of the addresses alike, "
                "each one a UDP and a TCP socket of its own: an edge gets "
                "its answers from the socket it came in on. [::], which a "
                "port alone stands for, and the supernode's default "
                "[::]:7654, are for IPv4 too, on a socket of its own at "
                "0.0.0.0 on the same port, unless an IPv4 address with that "
                "port is given. A second port lets edges see whether their "
                "NAT maps each destination to a port of its own. The edge "
                "opens its UDP sockets the same way, by default [::]:0 - a "
                "socket for IPv6 and one for IPv4, on ports the system "
                "picks - and sends from the first socket of the "
                "destination's family. Over TCP (connect_tcp) it binds its "
                "one connection to the first address of the supernode's "
                "family. An address with udp:// or tcp:// in front (eg: "
                "udp://[::]:7654 tcp://[::]:443) is for that transport "
                "only; the supernode needs one for UDP.",
    },
    {
        .name = "connect_tcp",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, client.connect_tcp),
        .desc = "Control use of TCP connections to supernode",
        .help = "Defaulting to false, this is used to enable the use of a "
                "TCP connection to the supernode.  If set, the allow_p2p "
                "setting should usually also be set to false.",
    },
    {
        .name = "tcp_fallback",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, client.tcp_fallback),
        .desc = "Fall back to TCP when UDP does not get through",
        .help = "Defaulting to true: when no supernode answers over UDP, "
                "for a round over all of them (at least two rounds), the "
                "edge connects to them over TCP instead, as connect_tcp "
                "does.  While on TCP, it sends a UDP ping to its supernode "
                "every three register_intervals, and goes back to UDP as "
                "soon as one is answered.  Peer-to-peer connections need "
                "UDP, so over TCP everything goes through the supernode; "
                "while a peer is heard directly over UDP, the edge stays "
                "on it, as the supernodes are rather down than blocked.  "
                "Over TCP the configured supernodes come first: one learned "
                "from the federation, which tells its UDP address only, is "
                "tried at that port, and reached over UDP only once it "
                "refuses or does not answer there while others do.  "
                "With packet threads (daemon.threads), PACKETs are "
                "handled on the main thread alone while on TCP.",
    },
    {
        .name = "description",
        .type = n3n_conf_strncpy,
        .length = N2N_DESC_SIZE,
        .offset = offsetof(n2n_edge_conf_t, dev_desc),
        .desc = "annotate the edge's description",
        .help = "Used either for easier identification of nodes in the "
                "management API or as the username when user-password edge "
                "authentication is used.  It goes with the registrations, "
                "up to 15 bytes; connection.name is a longer one.",
    },
    {
        .name = "name",
        .type = n3n_conf_strncpy,
        .length = N3N_NAME_SIZE,
        .offset = offsetof(n2n_edge_conf_t, name),
        .desc = "the edge's name for its peers, up to 64 bytes",
        .help = "Announced to the peers of a version that reads "
                "announcements (n3n-be after 3.4.8), which show it in place "
                "of the description - which is still what the others see, "
                "and stays the username of user/password authentication "
                "(and what the supernode derives an address from).",
    },
    {
        .name = "local_discovery",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, client.local_discovery),
        .desc = "Look for peers on the local network",
        .help = "Defaulting to true, the edge sends its registration to a "
                "multicast group and listens there, so that edges on the "
                "same network find each other without the supernode.  "
                "Setting this to false stops both.  Useful when the "
                "multicast would reach peers through a path that is not "
                "wanted, for example through another VPN whose interface "
                "carries multicast.",
    },
    {
        .name = "watch_network",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, client.watch_network),
        .desc = "Register again at once when the network changes",
        .help = "Defaulting to true, the edge notices when the host's way "
                "out changes - the default route, or an address or the link "
                "of an interface a default route goes out of - or the host "
                "wakes up from sleep, and then registers again at once, "
                "with the supernode and with its peers, instead of at the "
                "next round of registration.  Other interfaces coming and "
                "going (another edge's or VPN's device, a container's "
                "bridge) do not count.  Linux only, where it watches "
                "netlink; an app embedding the edge can tell it with "
                "n3n_edge_network_changed().",
    },
    {
        .name = "p2p_max_loss",
        .type = n3n_conf_uint32,
        .str2id_data = p2p_max_loss_data,
        .offset = offsetof(n2n_edge_conf_t, client.p2p_max_loss),
        .desc = "Percent lost on a direct path that sends through the supernode",
        .help = "Once a REGISTER to a peer went unanswered, the edge sends it "
                "one a second while frames go to it directly, and counts the "
                "answers.  Where this "
                "many percent of 20 or more go unanswered, the peer's frames "
                "go through the supernode - as long as one answers - and back "
                "the direct way once a round loses at most a quarter as many "
                "(two rounds in a row where the edge's long-term counts take "
                "the path for lossy within the hour); the edge goes on asking "
                "meanwhile, and stops once a round on the direct path loses "
                "that quarter at most.  Only while the peer was heard "
                "from directly within half its timeout: what a peer gone "
                "quiet leaves unanswered says nothing of the path.  With "
                "community.fec, where the peer tells how many of the frames "
                "to it it lost, that counts too: as many twice in a row "
                "take them through the supernode at once.  0 keeps a "
                "direct path however "
                "bad it gets.  auto, the default, is 20 - or 0 with "
                "community.fec, which then repairs what the direct path "
                "loses.  See docs/advanced/NatTraversal.md",
    },
    {
        .name = "pmtu_discovery",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, pmtu_discovery),
        .desc = "Control use of PMTU discovery for network packets",
        .help = "This can reduce fragmentation but causes connections to "
                "stall if not properly supported by the network. "
                "(Ignored on operating systems where this socket option is "
                "not supported)",
    },
    {
        .name = "udp_gso",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, udp_gso),
        .desc = "Send runs of datagrams with UDP GSO",
        .help = "Defaulting to true: on Linux, the datagrams that go to one "
                "address one after the other, of one size, are handed to "
                "the kernel as one (UDP GSO), which cuts them apart again "
                "only on their way out - the route, the firewall and the "
                "queues are passed once for them all, and a run the "
                "firewall drops is lost as one.  false sends them one "
                "by one: for a network card whose offloading fails, or for "
                "a firewall that is to see each datagram (as the netns "
                "tests that lose datagrams on purpose).",
    },
    {
        .name = "punch_ports",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, client.punch_ports),
        .desc = "Ports to try per round towards a peer behind a hard NAT",
        .help = "A peer behind a NAT that maps a new public port for "
                "every destination cannot be reached on the port the "
                "supernode sees.  If it tells that its NAT is such, and "
                "the range of its ports is small enough, the edge sends a "
                "REGISTER to this many more ports of the range in each "
                "round of registrations, until one gets through.  0 turns "
                "this off.  See docs/advanced/NatTraversal.md",
    },
    {
        .name = "punch_sockets",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, client.punch_sockets),
        .desc = "Sockets to open towards a peer that guesses our port",
        .help = "Behind a NAT that maps a new public port for every "
                "destination, the edge opens this many more sockets "
                "towards a peer that guesses its port, and sends a "
                "REGISTER from each every round: each gets a public port "
                "of its own, and the peer has to meet just one of them.  "
                "At most 64 sockets are open for all peers together.  0 "
                "turns this off.  See docs/advanced/NatTraversal.md",
    },
    {
        .name = "punch_ttl",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, client.punch_ttl),
        .desc = "The TTL of the REGISTERs from those sockets",
        .help = "They are only there to make the NAT open a port, so they "
                "need not reach the peer.  With a TTL just big enough to "
                "get through our own NATs - the number of NATs plus one, "
                "but take the carrier's into account - the peer's network "
                "never sees them.  Too small, and the NAT never opens the "
                "port at all.  0, the default, leaves the system's TTL.  "
                "See docs/advanced/NatTraversal.md",
    },
    {
        .name = "register_interval",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, client.register_interval),
        .desc = "Supernode registration interval",
        .help = "The interval in seconds between consecutive "
                "REGISTER_SUPER packets to the supernode, and of the rounds "
                "of REGISTERs to the peers that are not reached directly "
                "yet.  They also keep the mappings of the NATs on the way "
                "open.",
    },
    {
        .name = "register_pkt_ttl",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, client.register_ttl),
        .desc = "The TTL for the hole punching packet.",
        .help = "A value of zero will avoid forcing any TTL - this is the "
                "default.  This is an advanced setting to make sure that the "
                "registration packet is dropped immediately when it goes out "
                "of the local nat so that it will not trigger some firewall "
                "behavior on target peer.  Actually, the registration packet "
                "is only expected to make local nat UDP hole and is not "
                "expected to reach the target peer, see "
                "https://tools.ietf.org/html/rfc5389.  To achieve this, it "
                "should be set as nat level + 1. For example, if we have 2 "
                "layer nat in local, we should set it to 3.  In modern "
                "networks, you may not be aware of all the nat levels, so "
                "this value should be set with caution.",
    },
    {
        .name = "supernode_selection",
        .type = n3n_conf_sn_selection,
        .offset = offsetof(n2n_edge_conf_t, client.sn_selection_strategy),
        .desc = "How to select a supernode",
        .help = "There are multiple strategies available for how to select "
                "the current supernode. Default is to select the supernode "
                "with lowest reported load ('load').  Also "
                "available are 'rtt' to select the lowest measured round trip "
                "time and 'mac' to select the lowest MAC address.  Any "
                "of them counts IPv4 half again as much as IPv6, and puts "
                "one whose way is lossy within the hour behind another "
                "one measurably better, see Federation.md",
    },
    {
        .name = "tos",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, tos),
        .desc = "TOS for packets.",
        .help = "Sets the Type of Service used for outgoing VPN packets. "
                "e.g. 0x48 for SSH like priority.",
    },
    {.name = NULL},
};

static struct n3n_conf_option section_daemon[] = {
    {
        .name = "threads",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, threads),
        .desc = "Threads handling packets",
        .help = "Defaulting to 0, which picks half the physical cores, "
                "rounded up: more threads let an edge encrypt and decrypt, "
                "and a supernode relay, packets on several cores at once.  "
                "1 keeps them on the main thread.  "
                "Received traffic from one peer stays on one thread, and "
                "so does each flow read from the tap device.  Needs Linux "
                "and, for an edge, UDP to the supernode; otherwise one "
                "thread is used.",
    },
    {
        .name = "userid",
        .type = n3n_conf_userid,
        .offset = offsetof(n2n_edge_conf_t, userid),
        .desc = "The user id",
        .help = "numeric user ID to use when privileges are dropped "
                "(ignored on windows)",
    },
    {
        .name = "groupid",
        .type = n3n_conf_groupid,
        .offset = offsetof(n2n_edge_conf_t, groupid),
        .desc = "The group id",
        .help = "numeric group ID to use when privileges are dropped "
                "(ignored on windows)",
    },
    {
        .name = "background",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, background),
        .desc = "Daemonize the process",
        .help = "Runs the daemon in the background (ignored on windows)",
    },
    {
        .name = "sandbox",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, sandbox),
        .desc = "Lock itself to the files it needs",
        .help = "Once it has started, the daemon can open only what it still "
                "needs (Linux 5.13 and newer, Landlock): read the system's "
                "files, its configuration and community file, and the tun "
                "device; for an edge also run programs (resolvectl).  It can "
                "write and create files nowhere, nor read home directories, "
                "/tmp or /var.  get_info says what it got.  Changes at a "
                "restart.  false leaves it out (ignored on windows)",
    },
    {.name = NULL},
};

static struct n3n_conf_option section_filter[] = {
    {
        .name = "allow_multicast",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, tap.allow_multicast),
        .desc = "Optionally enable multicast traffic",
        .help = "Frames to multicast MACs: those of IPv4 (01:00:5e:...) "
                "and IPv6 (33:33:...), which service discovery uses (SSDP, "
                "mDNS), and IPv6 neighbour discovery among other things, "
                "and those of protocols without IP, such as NetBEUI's "
                "NetBIOS or PROFINET's DCP.  If not allowed, then these "
                "are discarded, both those going out and those coming in, "
                "and counted (multicast_drop) - but for neighbour "
                "solicitations once the edge has an IPv6 address of its "
                "own (tuntap.address6), which pass as ARP does.  Broadcast "
                "always passes.  The IEEE 802.1 link-local addresses "
                "(01:80:c2:00:00:00 to 0f: spanning tree, LACP, 802.1X, "
                "LLDP, pause frames) never do: no bridge forwards them, "
                "and neither does n3n.",
    },
    {
        .name = "allow_routing",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, tap.allow_routing),
        .desc = "enable IP packet forwarding/routing",
        .help = "Without this option, IP packets arriving over n3n are "
                "dropped if they are not for the IP address of the edge "
                "interface.  This setting is also used to enable bridging.",
    },
    {
        .name = "rule",
        .type = n3n_conf_filter_rule,
        .offset = offsetof(n2n_edge_conf_t, tap.network_traffic_filter_rules),
        .desc = "Add a new traffic filter rule",
        .help = "Each rule config option adds a new rule. "
                "rule_str format: `src_ip/len:[b_port,e_port],dst_ip/len:[s_port,e_port],TCP+/-,UDP+/-,ICMP+/-` "
                "See the docs/advanced/TrafficRestrictions.md for more details",
    },
    {.name = NULL},
};

static struct n3n_conf_option section_logging[] = {
    {
        .name = "verbose",
        .type = n3n_conf_verbose,
        .offset = -1,
        .desc = "Set the logging verbosity",
        .help = "This is a number between 0 and 4, defaulting to 2 for "
                "normal amounts of logging. (4 is most logging, 0 is least)"
    },
    {.name = NULL},
};

static struct n3n_conf_option section_management[] = {
    {
        .name = "enable_debug_pages",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, enable_debug_pages),
        .desc = "Allow access to debugging management pages",
        .help = "Some of the management interface provided information that "
                "is only intended for use during debugging.  To reduce the "
                "information exposed normally, these pages are not enabled "
                "by default.",
    },
    {
        .name = "metrics_bind",
        .type = n3n_conf_sockaddr,
        .offset = offsetof(n2n_edge_conf_t, metrics_bind),
        .desc = "Serve the metrics for Prometheus on these addresses",
        .help = "One or more [address]:port, separated by spaces, to listen "
                "on with TCP for scrapes of the metrics (/metrics, nothing "
                "else of the management interface), e.g. 10.0.0.1:9645 for "
                "the address the Prometheus server reaches - on Linux also "
                "the device's own, which it may get only later.  A scrape needs "
                "management.password, as HTTP basic authentication with any "
                "user name; the daemon does not start with the default "
                "password.  Off by default: the management port and socket "
                "serve the metrics on this host only.",
    },
    {
        .name = "password",
        .type = n3n_conf_strdup,
        .offset = offsetof(n2n_edge_conf_t, mgmt_password),
        .desc = "The password to authenticate management access",
        .help = "Some API access methods or actions require a password to "
                "succeed (See API docs for details).  The default password "
                "is 'n3n'.",
    },
    {
        .name = "port",
        .type = n3n_conf_uint32,    // NOTE: ports are actually uint16
        .offset = offsetof(n2n_edge_conf_t, mgmt_port),
        .desc = "The management TCP port",
        .help = "Also listen for the management API on this TCP port of "
                "localhost, besides the Unix domain socket.  On Windows, "
                "where there are no Unix domain sockets, the only way.",

    },
    {
        .name = "unix_sock_perms",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, mgmt_sock_perms),
        .desc = "Unix management socket permissions",
        .help = "Sets the permissions for the management interface socket.",
    },
    {.name = NULL},
};

static struct n3n_conf_option section_supernode[] = {
    {
        .name = "auto_ip_max",
        .type = n3n_conf_ip_subnet,
        .offset = offsetof(n2n_edge_conf_t, relay.sn_max_auto_ip_net),
        .desc = "End of the auto ip subnet range",
        .help = "Used when the supernode is issuing IPv4 address (see the "
                "auto_ip_min option for details).",
    },
    {
        .name = "auto_ip_min",
        .type = n3n_conf_ip_subnet,
        .offset = offsetof(n2n_edge_conf_t, relay.sn_min_auto_ip_net),
        .desc = "Start of the auto ip subnet range",
        .help = "When the supernode is issuing IPv4 addresses to the edges "
                "(with the edge tuntap.address_mode option) this configures "
                "the start of the range that the supernode will use. The "
                "supernode will pseudo-randomly choose a subnet from within "
                "this range for each community. See also the auto_ip_max "
                "option.",
    },
    {
        .name = "community_file",
        .type = n3n_conf_strdup,
        .offset = offsetof(n2n_edge_conf_t, relay.community_file),
        .desc = "Community list filename",
        .help = "Optionally, the supernode can be configured with a list of "
                "allowed communities, defined ip address ranges for each one "
                "and User/Password based authentication details. "
                "See the documentation for the file format description.  "
                "The communities of [community NAME] sections and "
                "community_regex are allowed as well; a section wins over "
                "the same community in the file, which only gives the "
                "network or users the section leaves out.  Only the file is read "
                "again on a reload.  A file that cannot be read - by the "
                "user the supernode runs as - stops it from starting.",
    },
    {
        .name = "community_regex",
        .type = n3n_conf_strlist,
        .offset = offsetof(n2n_edge_conf_t, relay.community_regex),
        .desc = "Allow the communities matching a regular expression",
        .help = "May be given more than once.  A community whose whole name "
                "matches one of them is allowed, as with a regular expression "
                "in the community file.",
    },
    {
        .name = "federation",
        .type = n3n_conf_strncpy,
        .length = sizeof(n2n_community_t)-1,    // Leave room for prefix
        .offset = offsetof(n2n_edge_conf_t, relay.sn_federation),
        .desc = "name of the supernode's federation",
        .help = "This is a shared key amongst all the supernodes belonging to "
                "the same federated group.  It defaults to 'Federation', but "
                "that should only be used for testing.  The environment "
                "variable N3N_FEDERATION can also be used to set this.",

    },
    {
        .name = "macaddr",
        .type = n3n_conf_macaddr,
        .offset = offsetof(n2n_edge_conf_t, relay.sn_mac_addr),
        .desc = "fixed MAC address for the supernode",
        .help = "This is used as an identifier for the supernode in protocol "
                "packets.  If not configured, a random value will be selected.",
    },
    {
        .name = "peer",
        .type = n3n_conf_hostname_str,
        .offset = RESOLVE_LIST_PEER,
        .desc = "Add a federated supernode",
        .help = "Multiple federated supernodes can be specified, each one as "
                "a host:port string, which will be resolved if needed - "
                "again later, where the name does not resolve yet.",
    },
    {
        .name = "rate_burst",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, relay.rate_burst),
        .desc = "Tokens a source may save up for rate_limit",
        .help = "How many of the messages rate_limit counts a source may "
                "send at once after a quiet while.  0, the default, is four "
                "seconds of rate_limit.",
    },
    {
        .name = "rate_limit",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, relay.rate_limit),
        .desc = "Messages per second a source address may send that cost work",
        .help = "0, the default, is no limit.  Counted per source address - "
                "an IPv4 address, or the /64 of an IPv6 one, whatever the "
                "port - and the same for every source: registrations "
                "(REGISTER_SUPER, UNREGISTER_SUPER), queries and pings "
                "(QUERY_PEER), new TCP connections, exit probes, and what "
                "is dropped as undecryptable or malformed.  What edges send "
                "to each other through the supernode is not counted, nor "
                "what federated supernodes send.  A source over its limit "
                "is not served at all until it has a token again.  Edges "
                "behind one NAT share their address's limit.  See "
                "configure/Supernode.md for values.",
    },
    {
        .name = "spoofing_protection",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, relay.spoofing_protection),
        .desc = "Configure spoofing protection",
        .help = "MAC and IP address spoofing protection for all "
                "non-username-password-authenticating communities. "
                "Defaults to enabled.",
    },
    {
        .name = "tap",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, relay.tap),
        .desc = "Also be an edge, with a TAP device",
        .help = "The supernode joins community.name with a TAP device of "
                "its own, set up by the [tuntap] options, as an edge would.  "
                "It reaches the other edges of the community through itself, "
                "without sockets of its own.  Needs the privileges to open "
                "the TAP device at start.  Its packets are handled on the "
                "main thread, not on the supernode's packet threads, so it "
                "suits the supernode's own light membership rather than a "
                "heavily used edge; one code path for both roles is planned "
                "for v4.",
    },
    {
        .name = "version",
        .type = n3n_conf_strncpy,
        .length = sizeof(n2n_version_t),
        .offset = offsetof(n2n_edge_conf_t, relay.version),
        .desc = "Version text",
        .help = "Modify the supernode version string which is distributed to "
                "edges and shown in the management port output "
                "(max 19 letters, defaults to be- and the build version).",

    },
    {.name = NULL},
};

static struct n3n_conf_str2id_data tuntap_type_data[] = {
    {
        .id = N3N_TUNTAP_TAP,
        .name = "tap",
    },
    {
        .id = N3N_TUNTAP_TUN,
        .name = "tun",
    },
    {},
};

static struct n3n_conf_str2id_data test_output_format_data[] = {
    {
        .id = 0,
        .name = "pretty",
    },
    {
        .id = 1,
        .name = "raw",
    },
    {},
};

static struct n3n_conf_option section_test[] = {
    {
        .name = "benchmark_seconds",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, test_benchmark_seconds),
        .desc = "Duration of each benchmark test",
        .help = "This allows the amount of time spent on running the built-in "
                "benchmark tests to be adjusted.  Larger numbers will "
                "produce more accurate results, but will obviously take more "
                "time to complete. (Integer numbers of seconds only). "
                "A value of zero causes one loop to run",
    },
    {
        .name = "benchmark_threads",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, test_benchmark_threads),
        .desc = "Threads running each benchmark test at once",
        .help = "Defaulting to 1.  With more, every benchmark test runs in "
                "that many threads at the same time, each with its own "
                "context, and the result is their total: how well that work "
                "spreads over several cores.  The cycle counts are only "
                "shown with one thread.",
    },
    {
        .name = "output_format",
        .type = n3n_conf_str2id,
        .str2id_data = test_output_format_data,
        .offset = offsetof(n2n_edge_conf_t, test_output_format),
        .desc = "What format to show results of tests in",
        .help = "The built-in tests can output their results in a number of "
                "different formats.  The default is to output a 'pretty' "
                "result - this is intended to be simplified and easily "
                "readable.  The alternative is 'raw', which outputs the "
                "unprocessed data, suitable for additional reporting or "
                "debugging.",
        // FIXME - the integer number should be a string lookup
    },
    {.name = NULL},
};

static struct n3n_conf_option section_tuntap[] = {
    {
        .name = "address",
        .type = n3n_conf_ip_subnet,
        .offset = offsetof(n2n_edge_conf_t, tap.tuntap_v4),
        .desc = "Set the tuntap IP address",
        .help = "By default, the supernode will assign an address. The "
                "address defined here may be ignored depending on the value "
                "of the address_mode setting. "
                "The address can also contain an optional trailing '/' and "
                "subnet size.",
    },
    {
        .name = "address6",
        .type = n3n_conf_strdup,
        .offset = offsetof(n2n_edge_conf_t, tap.address6),
        .desc = "An IPv6 address for the device: auto, or an address",
        .help = "Not set by default: no IPv6 address of the edge's own.  "
                "'auto' makes one from tuntap.prefix6 and, as the lower "
                "part, the edge's IPv4 address (fd...::10.77.0.5) or, "
                "without one, its MAC address (as the kernel makes the "
                "link-local address) - unique in the community as these "
                "are, with nothing on the wire for it.  Or an address with "
                "its prefix length, e.g. fd00:77::5/64.  See "
                "docs/develop/IPv6.md.",
    },
    {
        .name = "prefix6",
        .type = n3n_conf_strdup,
        .offset = offsetof(n2n_edge_conf_t, tap.prefix6),
        .desc = "The IPv6 network for tuntap.address6 = auto",
        .help = "By default fd, then 40 bits of a hash of the community's "
                "name, and subnet 0, as a /64 - the same for all the edges "
                "of the community.  A prefix of 64 bits or less, e.g. "
                "fd12:3456:789a:1::/64.",
    },
    {
        .name = "type",
        .type = n3n_conf_str2id,
        .str2id_data = tuntap_type_data,
        .offset = offsetof(n2n_edge_conf_t, tap.type),
        .desc = "The kind of device: tap or tun",
        .help = "Defaulting to tap, a TAP device that carries Ethernet "
                "frames.  A TUN device carries IP packets: the edge then "
                "adds and removes the Ethernet header itself, answers ARP "
                "for its address and finds the MAC address of the others "
                "from what they announce or by ARP, so on the wire nothing "
                "changes and TUN and TAP edges share a community.  For "
                "systems that offer only TUN devices: Android, and macOS, "
                "where it is the system's own utun device (a TAP device "
                "needs a third-party driver there).  On Windows (64 bit) a "
                "Wintun adapter of the edge's own, with wintun.dll from "
                "wintun.net next to the program instead of a TAP driver to "
                "install.  IPv6 with tuntap.address6 (not yet on Windows), "
                "the edge then doing neighbour discovery as it does ARP.  "
                "No bridging, no dhcp address_mode, one thread.  Linux, "
                "macOS and Windows.",
    },
    {
        .name = "gateway",
        .type = n3n_conf_ip_subnet,
        .offset = offsetof(n2n_edge_conf_t, tap.gateway),
        .desc = "The peer that takes packets for other networks",
        .help = "The address in the community of a peer that routes on "
                "what is for other networks - an exit node.  That peer "
                "needs filter.allow_routing = true, IP forwarding and, for "
                "the internet, NAT.  With tuntap.type = tun, packets for "
                "addresses outside the community's subnet go to it, "
                "otherwise they are dropped; with tuntap.route_all, all of "
                "the host's traffic goes through it.  A TAP device without "
                "tuntap.route_all leaves this to the routes of the system "
                "(see docs/advanced/Routing.md).",
    },
    {
        .name = "exit",
        .type = n3n_conf_str2id,
        .str2id_data = exit_data,
        .offset = offsetof(n2n_edge_conf_t, tap.exit),
        .desc = "Whether to announce the edge as an exit to the internet",
        .help = "What the edge tells its peers (of versions that read "
                "announcements), which show it in their lists of the peers "
                "to route all traffic through.  auto: if a probe through "
                "the host comes back - a datagram as from a peer, to the "
                "supernode and back, which takes filter.allow_routing, IP "
                "forwarding and NAT (or a route back) as a peer's packets "
                "would, and a supernode of this version, which answers "
                "it; tried at the start, every 30 minutes, and when the "
                "network changes.  yes: announced as an exit without a "
                "probe (with filter.allow_routing).  no: never.",
    },
    {
        .name = "route_all",
        .type = n3n_conf_bool,
        .offset = offsetof(n2n_edge_conf_t, tap.route_all),
        .desc = "Route all of the host's traffic through tuntap.gateway",
        .help = "As the Android app's \"Route all traffic through a "
                "peer\": the edge routes everything into its device, to "
                "the exit peer tuntap.gateway, sets tuntap.dns if given, "
                "and keeps its own traffic - to the supernodes and to the "
                "peers it reaches directly - out of the tunnel; at its end "
                "it takes all that back.  Linux (a policy rule and a "
                "routing table 0x6e33, the edge's sockets with that "
                "firewall mark) and 64-bit Windows (routes 0.0.0.0/1 and "
                "128.0.0.0/1, the edge's sockets bound to the interface of "
                "the default route).  IPv6 goes into the device too, so "
                "that it does not go around the exit peer; it gets through "
                "only with tuntap.type = tun and tuntap.address6, to an "
                "exit peer that routes IPv6.  Needs tuntap.address_mode "
                "static or auto.  Without tuntap.gateway, the edge waits for "
                "an exit peer: chosen while it runs on its management page "
                "or with set_gateway, which on Windows any edge takes, on "
                "Linux only one started with tuntap.route_all = true.  See "
                "docs/advanced/Routing.md.",
    },
    {
        .name = "dns",
        .type = n3n_conf_ip_subnet,
        .offset = offsetof(n2n_edge_conf_t, tap.dns),
        .desc = "With tuntap.route_all: the DNS server to use",
        .help = "An IPv4 address, reached through the exit peer - e.g. "
                "1.1.1.1, or the exit peer's own address if it runs one.  "
                "Set on the device for as long as the edge runs: on "
                "Windows by netsh, on Linux by resolvectl "
                "(systemd-resolved), for all names.  Unset, the DNS "
                "servers stay as they are - and may be reached around "
                "the tunnel.",
    },
    {
        .name = "address_mode",
        .type = n3n_conf_ip_mode,
        .offset = offsetof(n2n_edge_conf_t, tap.tuntap_ip_mode),
        .desc = "Define how the tuntap address is set",
        .help = "By default, the 'auto' mode allows the supernode to issue "
                "an IP address.  Other options are: 'static' - where the "
                "address is statically configured; 'dhcp' - where no "
                "address is set by the edge and an external process is "
                "expected to set it.",
    },
    {
        .name = "macaddr",
        .type = n3n_conf_strncpy,
        .length = N2N_MACNAMSIZ,
        .offset = offsetof(n2n_edge_conf_t, tap.device_mac),
        .desc = "Set the TAP interface MAC address",
        .help = "By default a random MAC address is used.",
    },
    {
        .name = "metric",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, tap.metric),
        .desc = "Set the TAP interface metric",
        .help = "(Windows only) Defaults to 0 (auto), e.g. set to 1 for "
                "better multiplayer game detection.",
    },
    {
        .name = "fd",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, tap.fd),
        .desc = "Use a device opened already",
        .help = "The file descriptor of a TUN or TAP device that the program "
                "starting the edge has opened and set up - address, MTU, "
                "routes - such as the one Android's VpnService gives an "
                "app.  The edge then neither opens nor configures a device, "
                "and takes tuntap.type, tuntap.address and tuntap.macaddr "
                "only for itself.  Linux, Android and macOS.",
    },
    {
        .name = "mtu",
        .type = n3n_conf_uint32,
        .offset = offsetof(n2n_edge_conf_t, tap.mtu),
        .desc = "Set the TAP interface MTU",
        .help = "The default is chosen to work in most cases.",
    },
    {
        .name = "name",
        .type = n3n_conf_strncpy,
        .length = N2N_IFNAMSIZ,
        .offset = offsetof(n2n_edge_conf_t, tap.tuntap_dev_name),
        .desc = "TAP device name",
        .help = "On Linux, this creates a new TAP device with this name. And "
                "defaults to the sessionname. "
                "On Windows, this selects an already installed TAP adaptor "
                "that matches this name; with tuntap.type = tun it names "
                "the edge's Wintun adapter, n3n-be-<sessionname> by "
                "default.  On macOS with tuntap.type = tun, "
                "utunN asks for that utun device, any other name for the "
                "next free one.  On other operating systems, it is "
                "ignored.",
    },
    {.name = NULL},
};

// The options of [community] are those of conf.community, of
// [community NAME] those of the named entry, which is made at its first use
static void *community_instance (void *conf, const char *name) {
    n2n_edge_conf_t *c = conf;
    struct n3n_conf_community *comm;

    if(!name) {
        return &c->community;
    }
    if(strlen(name) >= sizeof(comm->instance)) {
        return NULL;
    }
    HASH_FIND_STR(c->communities, name, comm);
    if(comm) {
        return comm;
    }

    comm = calloc(1, sizeof(*comm));
    if(!comm) {
        return NULL;
    }
    strcpy(comm->instance, name);
    // the community has the name of the section unless it says otherwise
    strcpy((char *)comm->community_name, name);
    // the defaults of conf.community, see edge_init_conf_defaults()
    comm->transop_id = N2N_TRANSFORM_ID_NULL;
    comm->header_encryption = HEADER_ENCRYPTION_NONE;
    comm->compression = N2N_COMPRESSION_ID_NONE;
    HASH_ADD_STR(c->communities, instance, comm);
    return comm;
}

static void *community_instance_nth (void *conf, int n, const char **name) {
    n2n_edge_conf_t *c = conf;
    struct n3n_conf_community *comm, *tmp;

    HASH_ITER(hh, c->communities, comm, tmp) {
        if(n-- == 0) {
            *name = comm->instance;
            return comm;
        }
    }
    return NULL;
}

void n3n_config_free_communities (n2n_edge_conf_t *conf) {
    struct n3n_conf_community *comm, *tmp;

    n3n_conf_strlist_free(&conf->community.users);

    HASH_ITER(hh, conf->communities, comm, tmp) {
        HASH_DEL(conf->communities, comm);
        free(comm->encrypt_key);
        n3n_conf_strlist_free(&comm->users);
        free(comm);
    }
}

void n3n_initfuncs_conffile_defs () {
    // Note that by registering these in reverse sort order, the generated
    // dump output is in sorted order
    n3n_config_register_section(
        "tuntap",
        "Settings specific to the local tuntap device",
        section_tuntap
    );
    n3n_config_register_section(
        "test",
        "Settings related running built-in tests and benchmarks",
        section_test
    );
    n3n_config_register_section(
        "supernode",
        "Supernode specific settings",
        section_supernode
    );
    n3n_config_register_section(
        "management",
        "Management interface controls",
        section_management
    );
    n3n_config_register_section(
        "logging",
        "Log message controls",
        section_logging
    );
    n3n_config_register_section(
        "filter",
        "VPN internal traffic filtering",
        section_filter
    );
    n3n_config_register_section(
        "daemon",
        "Settings for running the service",
        section_daemon
    );
    n3n_config_register_section(
        "connection",
        "VPN overlay traffic options",
        section_connection
    );
    n3n_config_register_section_instanced(
        "community",
        "Settings that affect connecting to the network.  A supernode "
        "also knows each community of a [community NAME] section.",
        section_community,
        community_instance,
        community_instance_nth
    );
    n3n_config_register_section(
        "auth",
        "When auth is used, details on client authentication",
        section_auth
    );
}
