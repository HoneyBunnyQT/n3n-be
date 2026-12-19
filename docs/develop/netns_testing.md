<!--
SPDX-License-Identifier: AGPL-3.0-only
SPDX-FileCopyrightText: Copyright Honey Bunny QT
-->

# Testing edges and supernodes behind NATs

`tests/netns/` builds a small internet out of Linux network namespaces and
runs the real `apps/n3n-be-edge` and `apps/n3n-be-supernode` in it: two federated
supernodes, and two sites, each an edge behind one or more NAT routers.
It sends counted frames through the VPN and checks what arrived, the
edges' p2p and supernode counters, the supernodes' forwarding counters,
the NAT class each edge sees (see [NAT Traversal](../advanced/NatTraversal.md))
and whether the edges reached each other directly or stayed relayed, as
they should for their NATs.

![Two federated supernodes and two sites, each an edge behind a NAT router, on one "internet"](../images/netns-lab.svg)

## Running

CI runs all the scenarios on every push (`netns.yml`; the runners' kernel
has IPv6), but those tagged `limits`, the interop ones with the other
versions built (`interop.yml`), and the cross ones with the builds for
other CPUs (`netns.yml`, job `cross`); `sanitizers.yml` runs them with the
sanitizers built in.  There a failed scenario runs once more
(`--retry 1`): one that passes then is FLAKY, see below.  A run with a
failed or flaky scenario uploads the logs of the scenarios.

It needs root (namespaces, TAP devices, nftables), iproute2, nft and
`/dev/net/tun`, and Python 3 without further modules; the scenarios with
IPv6 inside the tunnel also ping (iputils-ping).

```
make test                       # includes the quick scenarios
make test.netns.full            # all of them
sudo tests/netns/run.py --list
sudo tests/netns/run.py easy-hard hard-hard
sudo tests/netns/run.py @quick -j 2
sudo tests/netns/run.py easy-hard -v 3 --punch-ports 16 --register-interval 20
sudo tests/netns/run.py --wrap 'valgrind --error-exitcode=99' easy-easy
sudo tests/netns/run.py --cleanup   # namespaces left by a killed run
sudo tests/netns/run.py --retry 1   # a failed scenario once more
sudo tests/netns/run.py --no-sandbox --keep-root   # for coverage (*.gcda)
sudo tests/netns/bench.py           # how fast, see testing.md
```

`make test` runs it through sudo unless make runs as root already, and
prints `SKIP` instead if something it needs is missing.  Several scenarios
run at once (`-j`, 4 by default): the quick ones take about half a minute,
all of them a few minutes (the outage ones run 90 seconds without
supernodes).  The scenarios tagged `limits` show what n3n cannot do (yet):
they fail, and a run without names leaves them out (`run.py @limits` runs
them).  So it does with those tagged `slow`, which take many minutes - the
long-term counts of loss need their samples (`run.py @slow`).

The daemons run in their own sandbox (`daemon.sandbox`, Landlock), as
they would anywhere, so that the scenarios show what it lets through.
Left out: by `--no-sandbox` (the coverage run, whose daemons write their
counts into the tree at their end), and for the edges with the fake
`resolvectl` in `/tmp` (`route-all-switch`, `route-all-reload`), which
the sandbox would not run.

Each scenario ends with one of:

- `PASS`: as expected
- `PASS+`: expected relayed, but the edges reached each other directly
  after all, and the rest of the checks passed as for direct: n3n did
  better than it has to.  Allowed where it can happen by luck: edges
  behind hard NATs on both sides (a socket of the pool towards a peer
  whose NAT class is not known yet may meet the port the peer's NAT
  opened, see [NAT Traversal](../advanced/NatTraversal.md)), and
  `no-punch`
- `FLAKY`: failed, then passed when run again (`--retry`); the run passes,
  but the scenario is listed with what failed the first time, whose logs
  stay next to the others (`out/NAME.try1`)
- `FAIL`

In GitHub Actions (`GITHUB_ACTIONS`), each `PASS+`, `FLAKY` and `FAIL`
becomes an annotation on the page of the run, and the job's summary
(`GITHUB_STEP_SUMMARY`) gets a table of them: the flaky ones stay visible
from run to run, without turning the run red.

### Other versions (interop)

The scenarios tagged `interop` run edges and supernodes of this tree
together with those of another version of n3n: `Site(version=NAME)` for an
edge, `Scenario(sn_versions={"sn1": NAME})` for supernodes.
`tests/netns/versions.sh` builds such a version into
`tests/netns/versions/NAME`:

```
tests/netns/versions.sh build n3n-3.4.6 3.4.6     # the last release
sudo tests/netns/run.py @interop
```

Against upstream's current development instead of its last release, the
environment variable `N3N_INTEROP_VERSION` names the version the
scenarios take for "old" (CI does it once a week, `upstream.yml`):

```
tests/netns/versions.sh build n3n-upstream main
sudo N3N_INTEROP_VERSION=n3n-upstream tests/netns/run.py 'interop-[!n]*'
```

A run without names includes the interop scenarios of the versions that are
built.  An older version gets only the options it knows (from its `help
config`; the run names those it left out), its NAT class is not checked,
and with older supernodes neither is the edges'.  3.4.6 sends to IPv4
peers as IPv4-mapped IPv6 addresses, so it needs a kernel with IPv6 (UML
here, or the CI runners: `interop.yml`).  n2n (below) needs no IPv6.

| scenario | sites | expected |
|----------|-------|----------|
| interop-old-edge | a 3.4.6 (easy-kept) / b (easy-changed), supernodes of this tree | direct |
| interop-old-sn | edges of this tree, both supernodes 3.4.6 | direct |
| interop-old-sn-hard | as interop-old-sn, b behind hard-range | direct, this tree's port guessing |
| interop-fed | sn1 3.4.6, sn2 this tree; a 3.4.6 knows only sn1, b only sn2 | direct, across the mixed federation |
| interop-relayed | hard-range / hard-range, a and sn1 3.4.6 | relayed |
| interop-header-enc | encrypted headers, a 3.4.6, b easy-changed | direct |
| interop-userpw | user/password, a and the supernodes 3.4.6 | direct |
| interop-userpw-pbkdf2 | user/password with the users' keys and the cipher's made slowly (`pbkdf2`), the supernodes 3.4.6, which know nothing of it | direct |
| interop-beside | a 3.4.6 (easy-kept) / b an edge of its own on sn2's host (`Site(beside=)`), at both supernodes by their addresses | direct |
| interop-beside-fed | as interop-beside, a knows only sn1 | direct, through the federation |
| interop-beside-header | as interop-beside-fed, encrypted headers | direct |
| interop-beside-userpw | as interop-beside-fed, user/password | direct |

#### n2n 3.x

The scenarios tagged `n2n` (and `interop`) run n2n 3.1.1 along with this
tree.  `versions.sh` builds it from n2n's repository:

```
tests/netns/versions.sh build n2n-3.1.1 3.1.1 https://github.com/ntop/n2n
sudo tests/netns/run.py @n2n
```

n2n takes command line options: the harness gives it the same settings as
those, and names the ones n2n has none for (the `n3ntestN-NAME.conf` in
the scenario's log directory then holds its command line).  It talks to
n2n's own management interface, the JSON rows over UDP on the loopback of
the daemon's namespace (`n3ntest/n2nmgmt.py`); n2n reports no NAT class
and knows no TCP.  n2n has no IPv6, so these scenarios need none either,
and are all IPv4.  n2n 3.1.1 sets up the federation's header key before
it reads its options: with `-F` alone its supernode would keep the key of
the default name, and no other supernode would understand it.  The harness
gives the name in `N2N_FEDERATION` instead, which gets into the key.

| scenario | sites | expected |
|----------|-------|----------|
| interop-n2n-edge | a n2n (easy-kept) / b (easy-changed), supernodes of this tree | direct |
| interop-n2n-sn | edges of this tree, both supernodes n2n | direct |
| interop-n2n-fed | sn1 n2n, sn2 this tree; a n2n knows only sn1, b only sn2 | direct, across the mixed federation |
| interop-n2n-relayed | hard-range / hard-range, a and sn1 n2n | relayed |
| interop-n2n-header-enc | encrypted headers, a n2n, b easy-changed | direct |

### Mutated PDUs (spray)

The scenarios tagged `spray` take fuzzing to running daemons: after the
warm-up, `tests/fuzz/fuzz-spray` (built by `make fuzz`) sends mutated
PDUs of the community for 20 seconds, a thousand a second, at both
supernodes, over UDP and TCP, and at the edge without NAT.  It starts
from the PDUs `fuzz-seeds` makes, puts the community and the daemons'
MACs into them, changes a few bytes, a length, the message type, and
with encrypted headers encrypts the header with the community's keys,
so that what it changed reaches the handlers behind the decryption, with
all their state.  The daemons have to stay up, and the edges to get
their frames through after a few rounds of registration (what a member
of a v3 community can mix up, it can).

```
make fuzz
sudo tests/netns/run.py @spray
sudo tests/netns/run.py --spray-seconds 300 spray      # longer
sudo tests/netns/run.py --spray-seed 1234 spray        # the same PDUs again
```

The seed of each run is in its log, its `result.json`, and with a
failure in the summary, as the command that repeats it.  A nightly
workflow in a private repository (so a crash is not public before its
fix) runs them for a few minutes each with fresh seeds, once with the
sanitizers and once a plain build under gdb; what failed is uploaded as
`spray-asan` or `spray-plain`, logs, seeds and backtraces.  Under the
sanitizers (`sanitizers.yml`) a finding comes with its stack in the
daemon's log; for one in a plain build, `--wrap "gdb -q -batch -ex run
-ex bt --args"` puts the backtrace there.

| scenario | sites | expected |
|----------|-------|----------|
| spray | easy-kept / public | direct |
| spray-header-enc | as spray, encrypted headers | direct |
| spray-userpw | as spray, user/password (the sprayer has no user) | direct |

Found with them: a supernode that refused a REGISTER_SUPER encoded the
NAK with an auth token of whatever length and bytes were on the stack,
out of the buffer (a crash at once; also in upstream n3n since 3.4.6);
and `bitlen2mask()` shifted by a negative count for a prefix length above
32 from the wire.

### Other CPUs (cross)

The scenarios tagged `cross` run an edge, and in some a supernode, of this
tree built for another CPU, under qemu-user, next to the host's build:
what goes over the wire has to come out the same whatever the byte order
and whichever version of a cipher a build has.  `versions.sh cross` builds
the tree as it is (with the changes not committed) into
`tests/netns/versions/NAME`; the scenarios run its `n3n-be-edge` and
`n3n-be-supernode`, small scripts that start the binary under qemu.  Unlike
the interop ones, these are checked as this tree: NAT class, descriptions,
and no IPv6 needed.

```
sudo apt install qemu-user gcc-s390x-linux-gnu libc6-dev-s390x-cross \
    gcc-mips-linux-gnu libc6-dev-mips-cross \
    gcc-aarch64-linux-gnu libc6-dev-arm64-cross
tests/netns/versions.sh cross s390x s390x      # big endian, 64 bit
tests/netns/versions.sh cross mips mips        # big endian, 32 bit
tests/netns/versions.sh cross arm64 arm64 "-march=armv8-a+crypto -DSPECK_ARM_NEON"
sudo tests/netns/run.py @cross                 # or @cross-s390x, ...
```

For each of them (`ARCH` in the names):

| scenario | on ARCH | expected |
|----------|---------|----------|
| cross-ARCH-aes, -chacha20, -speck, -twofish, -null | edge a, with that cipher (lzo with ChaCha20 and Twofish), frames of 1000 bytes | direct |
| cross-ARCH-relayed | edge a and sn1, b knows only sn2 | relayed, across the federation |
| cross-ARCH-header-enc | edge a and sn1, encrypted headers | direct |
| cross-ARCH-userpw | edge a and sn1, user/password, each edge at a supernode of its own | direct |
| cross-ARCH-tcp | edge a, over TCP | relayed |
| cross-ARCH-tun | edge a, with a TUN device | direct |
| cross-ARCH-sn-tap | sn2, with a TAP device (`supernode.tap`) | relayed |

Found with them: federated supernodes of different byte order made other
dynamic keys of a user/password community from the same key time, so edges
at the one did not understand the others' (`calculate_dynamic_key()`).
CI runs them in `netns.yml`, job `cross`.

### IPv6, in a kernel of its own

The scenarios tagged `ipv6` (`dual-stack`, `hard-hard-v6`,
`hard-hard-v6-blocked`, `v6-v4only`) need a kernel with IPv6, which
many containers lack; without it, the scenario fails at once ("this kernel
has no IPv6").  `tests/netns/uml.sh` runs the scenarios in User-Mode
Linux instead: a Linux kernel built as a program, which boots from the
host's file system and runs the harness inside, with its own namespaces,
links and nftables - no root on the host's network needed, and nothing of
the host's network touched.

```
apt install linux-source flex bison bc        # or any kernel source tree
tar xjf /usr/src/linux-source-*.tar.bz2 -C ~
tests/netns/uml.sh kernel ~/linux-source-*    # configure and build, once
tests/netns/uml.sh run @ipv6                  # run.py's arguments
tests/netns/uml.sh run @quick
tests/netns/uml.sh exec make test.integration # any command, e.g. upstream's
                                              # tests, which need IPv6 too
```

On a host whose CPU has AMX (Intel Sapphire Rapids and later), the UML
kernel of Ubuntu 24.04's `linux-source` (6.8) panics as it starts
("ptrace set fp regs failed, errno = 14": the host's FPU state is larger
than it knows); one built from Linux 6.17 runs (`git clone --depth 1
--branch v6.17 https://github.com/torvalds/linux`).

The UML kernel runs on one CPU and slower than the host, so `uml.sh`
passes `-j 1` and `--register-interval 10` unless given: with 5 seconds,
the peers' idle timeout (half of it) can pass while the senders of the
next flow start, and their first frames then go through the supernode.
The kernel is at `tests/netns/uml-linux`, or where `UML_KERNEL` says.
Even so, `fed-split` sometimes sends a few frames too many through the
supernodes there (base and changed builds alike, 0 to 28 of 1000).

Logs, the config files, the nftables rulesets with their drop counters,
the daemons' management output at the end (`state.json`) and the results
of each scenario (`result.json`) are kept in `tests/netns/out/<scenario>/`,
and all results in `tests/netns/out/results.json`.

## The kinds of NAT

All routers drop what comes in from outside unless it belongs to a
connection made from inside, as home routers and carrier NATs do.

| kind | maps | the edge should see |
|------|------|---------------------|
| (none) | the edge is on the internet itself | easy (port kept) |
| easy-kept | the inside port, for every destination (masquerade) | easy (port kept) |
| easy-changed | one other public port for every destination | easy (port changed) |
| hard-range | a random port per destination from 20224-20479, towards each supernode from a slice of it of its own | hard (ports ...) |
| hard-wide | a random port per destination from 1024-65535 | hard (ports ...) |
| several | one public address towards sn1, one towards sn2, a third towards peers | several addresses |

A site can have several routers in a row, outermost first, like a home
router behind a carrier NAT.  The block of hard-range ends at a multiple of
1024, so the range an edge tells its peers covers all of it.

An edge sees how its NAT maps from the ports its supernodes see (two
here).  Drawn from the whole block of 256 ports, those two would be the
same one time in 256, and the edge would rightly see an easy NAT - with
a few dozen hard-range edges in a full run, a failed run every tenth time
or so.  So towards sn1 the hard-range router takes a port from the lower
half of the block, towards sn2 from the upper half; the peers still get
ports from all of it.

## The scenarios

| scenario | NAT a / b | expected |
|----------|-----------|----------|
| easy-easy | easy-kept / easy-kept | direct; what the edges count as lost long term (`loss_counts`, src/loss_count.h) near nothing, no way taken for lossy |
| easy-changed | easy-kept / easy-changed | direct |
| public-easy | none / easy-changed | direct |
| fed-split | easy-kept / easy-changed, each edge knowing only one supernode | direct; lost long term near nothing |
| easy-hard | easy-kept / hard-range | direct, after guessing |
| hard-easy | hard-range / easy-changed | direct, after guessing; lost long term near nothing, the guesses not counted |
| easy-hard-a2b, -b2a | as easy-hard, traffic one way only | direct; lost long term near nothing |
| easy-hard-pool | as easy-hard, a guessing 16 ports a round | direct, as one of b's 32 sockets is met; lost long term near nothing, the guesses and the sockets' REGISTERs not counted |
| cgnat-hard-ttl | as easy-hard-pool, b behind easy-kept and hard-range, punch_ttl=3 | direct; lost long term near nothing |
| hard-hard | hard-range / hard-range | relayed; lost long term near nothing, the punching that fails not counted |
| easy-wide | easy-kept / hard-wide | relayed |
| no-punch | as easy-hard, with punch_ports=0 | relayed - or direct by luck, which passes too (`direct_ok`): the hard side's own REGISTERs may hit the port the easy NAT keeps for it |
| several | several / easy-kept | relayed |
| failover-relayed | hard-range / hard-range, a's supernode killed | relayed, through the other one |
| failover-direct | easy-kept / easy-changed, a's supernode killed | direct |
| failover-userpw | as failover-relayed, with user/password authentication | relayed, through the other one |
| failover-userpw-direct | as failover-direct, with user/password authentication | direct |
| failover-header-enc | as failover-relayed, with encrypted headers | relayed, through the other one |
| failover-tcp | easy-kept with connect_tcp / easy-changed, a's supernode killed | relayed, a over TCP to the other one |
| cgnat-both | easy-changed+easy-kept on both sides | direct |
| same-lan | both sites 192.168.1.0/24, the edges at the same address | direct |
| roam | easy-kept / easy-kept, register_interval 20; b moves to another network (its link down, another link and NAT up) while frames flow both ways | direct again; the longest gap each way at most 5s |
| netwatch-other | easy-kept / easy-kept; after the warm-up another TAP device with an address comes up beside a and goes again (`other_dev`) | direct; a does not take it for a change of its network (no "the network changed" in its log) |
| roam-nowatch | as roam, with connection.watch_network = false: for comparison | direct again, after up to half the peers' timeout (gap at most 60s) |
| dual-stack | both edges public, with IPv4 and IPv6; a knows the supernode by IPv6, b by IPv4, and they find each other by multicast over both: each may hear the other from either family (needs IPv6, see `uml.sh`) | direct, the peers kept at one address |
| hard-hard-v6 | hard-range / hard-range, but each site with routed IPv6 behind its router's firewall, 20 ms slower than IPv4; the edges know the supernode by both, select by round trip (needs IPv6) | direct, over IPv6: registered over IPv4, each edge also tells the supernode its IPv6 address |
| v6-v4only | easy-kept / easy-kept, a with IPv6 too (registered over it), b with IPv4 only (needs IPv6) | direct, over IPv4: the supernode tells b a's IPv4 address |
| fed-peers46 | as fed-split, with IPv6: the supernodes know each other by both addresses (`Scenario(sn_peer_family=46)`) (needs IPv6) | direct; a supernode once took itself for a member of its federation there |
| fed-peers46-blocked | as fed-peers46, IPv6 blocked at the supernodes: their IPv6 entries for each other are dead (needs IPv6) | direct |
| fed-peers46-relayed | as fed-peers46-blocked, hard-range / hard-range (needs IPv6) | relayed, across the federation |
| hard-hard-v6-blocked | as hard-hard-v6, the supernodes' firewalls let nothing in over IPv6 (needs IPv6) | relayed, as hard-hard |
| tcp-tcp | easy-kept / easy-changed, both edges with connect_tcp | relayed, over TCP both ways |
| tcp-udp | as tcp-tcp, only a with connect_tcp | relayed, between TCP and UDP |
| hard-hard-threads | as hard-hard, the supernodes with daemon.threads=3 | relayed |
| easy-hard-threads | as easy-hard, edges and supernodes with daemon.threads=3 | direct |
| header-enc | easy-kept / hard-range, encrypted headers | direct |
| userpw | as header-enc, with user/password authentication (ChaCha20); the supernodes start 1.1 s apart, with different key times | direct |
| userpw-pbkdf2 | as userpw, the users' keys made slowly of their passwords (`auth.password_derivation = pbkdf2`, the supernodes' list by `tools keygen USER PASSWORD pbkdf2`) and the cipher's key of the community's (`community.key_derivation = pbkdf2`) | direct |
| key-pbkdf2 | easy-kept / easy-changed, `community.key_derivation = pbkdf2`, no users | direct |
| userpw-relayed | hard-range / hard-range, user/password, each edge at its own supernode | relayed, across the federation |
| userpw-conf | as userpw-relayed, the community and users in `[community NAME]` sections | relayed, across the federation |
| userpw-cli | easy-kept / easy-changed, user/password; the community's sections on the command line (`-O "community nettest.cli.user=..."`, `-O community.nettest.cli.key=...`), only the edges' supernodes in the file; then a reload of a, which drops one of them | direct; the reload applies the supernode and the filter rule, nothing set by `-O` changes |
| userpw-spoof | easy-kept / easy-changed, user/password; then an edge of user b (b's password) comes up with a's MAC (`spoof`) | direct; the other edge refused, the supernodes keep a at its address, and b does not take the other edge's device beside it for a change of its network |
| userpw-lockout | user/password, a at sn1, b at sn2; then user b's line out of sn1's community file only, sn1 reloads; then back at both (`lockout`) | b refused all over the federation, a stays; b cut off from a (no pings), a with the new header keys, b without; then b back in, and a and b heard directly again before the frames are counted |
| sn-tap | hard-range / the TAP device of sn2 (`supernode.tap`), the edge at sn2 | relayed |
| sn-tap-fed | easy-kept at sn1 / the TAP device of sn2 | relayed, across the federation |
| sn-tap-userpw | as sn-tap-fed, with user/password authentication | relayed, across the federation |
| sn-tap-failover | easy-kept at sn1 (`supernode_selection=mac`) / the TAP device of sn2, sn1 killed | relayed, a moves to sn2 |
| tcp-fallback | easy-kept without UDP (`block_udp`) / public | relayed, a over TCP by `tcp_fallback` |
| tcp-fallback-back | as tcp-fallback, then UDP let through again (`unblock_udp`) | direct, a back on UDP |
| lossy-direct | easy NATs, direct; then the direct path loses 30% each way, the supernode's clean (`lossy`) | through the supernode within 60s, direct again within 60s of the loss stopping - after two clean rounds of probes in a row, as a's way to b is lossy within the hour (a's log says so); meanwhile a counted about half its round trips to b lost (1 - 0.7²), none to the supernodes; the way to b taken for lossy (with fewer than 30 round trips, at least not clean), none of the supernodes' - kept up until a has 30 round trips to b, enough to tell; a's page says so (`Line`, b by its address), and a's event `way` told it within 35s |
| lossy-direct-threads | as lossy-direct, the edges with packet threads | the same |
| lossy-direct-fec | as lossy-direct, with `community.fec` auto and `p2p_max_loss` 20 given | through the supernode within 10s (4.5 to 6.5 s seen; some 20 s by the probes alone), by the loss of the frames themselves that the peers tell; direct again by the probes |
| fec-lossy | easy NATs, direct, `community.fec` auto, `connection.udp_gso` false (the loss per datagram); then the direct path loses 10% each way, and the edges stay on it, `p2p_max_loss` being auto, 0 with FEC (`fec_loss`) | of 400 pings, at most a third as many lost as without (some 19%), and frames undone at both edges; of 2000 frames of 1200 bytes one way, 99% arrive (without, 90%) |
| fec-oneway | as fec-lossy; a stream of 3000 frames one way on the clean line, then, the line losing 10% each way and 12s of nothing, 6000 frames of 1200 bytes from a to b only (500 a second), nothing coming back | 97% at least arrive (without the reports of their own some 90%, as before them: nothing told, no repairs); b sent 1 to 3 reports of its own then (again where one got lost), none on the clean line |
| peer-refresh | easy-kept / easy-changed, direct, `community.fec` auto (no probes of `p2p_max_loss`), `register_interval` 20; frames from a to b for 15s, both ways for 15s, then nothing for 30s | a's frames all go directly; a REGISTER to b every 7s where only a sends (before: one frame through the supernode every 10s, while the REGISTER was out), none while b's frames come, none while nothing goes |
| peer-refresh-probes | as peer-refresh, without FEC (`p2p_max_loss` 20) | the same: no probes on the clean line, which wait for a REGISTER lost (before, some 30 in 15s of frames) |
| fec-lossy-threads | as fec-lossy, the edges with packet threads, `p2p_max_loss` 0 given | the same |
| load-direct-userpw | easy NATs, direct, user/password, packet threads; a TCP stream from a to b as fast as it goes for 15s (`load`) | direct throughout: the REGISTERs overtaken by PACKETs not taken for replays (lost 60-70% so before), both edges registered |
| load-relayed-userpw | as load-direct-userpw, hard NATs, relayed | relayed throughout, both edges registered |
| tcp-fallback-userpw | as tcp-fallback-back, with user/password authentication | direct, a back on UDP |
| tcp-port | as tcp-fallback-back, the supernodes with UDP on 7654 and TCP on 4443 only (`sn_tcp_port`) | direct, after a over TCP to 4443 |
| tcp-only | easy-kept with its supernodes as `tcp://` only (`tcp_only`) / public | relayed, a over TCP from the start |
| tcp-learned | easy-kept knowing sn2 only, preferring the learned sn1 (`supernode_selection = mac`), which takes UDP only (`sn_udp_only`) / public; then UDP stops getting through at a (`udp_lost`) | direct, then relayed: a over TCP at sn2, sn1 never tried over TCP |
| tcp-learned-refused | as tcp-learned with four supernodes (`sn_count`), a knowing sn3 only, sn2 and sn4 UDP only; over TCP at sn3, which then gets killed | a goes round the learned ones, marks those that refuse it UDP only, once each and no other (`marked`), and ends at sn1 over TCP |
| sn-tcp-burst | hard-range / hard-range, 300 TCP connections to a's supernode at once, held while the frames go (`tcp_burst`) | relayed; the supernode takes all of them (its own sockets, not what waits in the kernel's queue) |
| sn-tcp-1100 | as sn-tcp-burst with 1100 connections, the supernodes started with a soft limit of 1024 open files (`sn_nofile`), as under systemd | relayed; all taken: epoll, and the limit raised to the hard one |
| sn-ratelimit | hard-range / hard-range, the supernodes with `supernode.rate_limit = 20`; a host on the "internet" (the bridge's namespace, an address of its own) floods a's supernode at 2000/s with pings and registrations of new communities from the warm-up's end until the frames are through (`flood`) | relayed; the flooder answered no more than the burst (80) and 20 a second, the rest dropped by the limit (`n3n_ratelimit_*` in the metrics) |
| sn-ratelimit-threads | as sn-ratelimit, the supernodes with packet threads (`daemon.threads = 3`), which look up the sources out of tokens without a lock | the same |
| metrics-remote | public / easy-kept, the supernodes and edge a with `management.metrics_bind` and a password of their own (`metrics_remote`), scraped from the "internet" | direct; a scrape without the password or with a wrong one gets 401, the API at that port 404, with the password the metrics in Prometheus' format |
| sn-flood | as sn-ratelimit without the limit | relayed; more than half of the flood answered - what the limit is measured against, and that the flood is real |
| tun-tap | easy-kept with `tuntap.type=tun` / easy-changed with a TAP device | direct, the TUN edge building the frames |
| tun-tun | hard-range / hard-range, both with `tuntap.type=tun` | relayed |
| ipv6-tap | easy-kept / easy-changed, both `tuntap.address6 = auto` (IPv6 inside the tunnel), ping each way | direct; the kernels' neighbour discovery passes without `filter.allow_multicast` |
| ipv6-tun-tap | easy-kept with `tuntap.type=tun`, `address6 = auto`, `prefix6 = fd00:77::/64` / easy-changed, TAP, `address6 = fd00:77::b0b/64`, ping each way | direct; the TUN edge asks for the TAP edge's MAC (a neighbour solicitation) and answers the kernel's |
| ipv6-tun-tun | hard-range / hard-range, both TUN, `address6 = auto`, ping each way | relayed; each finds the other's MAC from the IPv4 address in its IPv6 one |
| multicast | easy-kept / easy-changed, both `filter.allow_multicast = true`, `address6 = auto`; each way: UDP to SSDP's group (239.255.255.250 and ff05::c, port 1900), to the subnet's broadcast address, and raw frames to the multicast MACs of IPv4, IPv6, NetBEUI (03:00:00:00:00:01) and PROFINET's DCP (01:0e:cf:00:00:00), to the broadcast MAC and to the IEEE link-local 01:80:c2:00:00:0e (LLDP's) | all arrive but the link-local frames, which the sending edge drops and counts in `multicast_drop` |
| multicast-half | as multicast, IPv4 only, only a allowing multicast | b drops the multicast both ways, also the frames to the MACs of NetBEUI and DCP - a's on the way in, its own on the way out - and counts it in `multicast_drop`; broadcast arrives, link-local frames do not |
| multicast-tun | as multicast, IPv4 only, a with a TUN device | the TUN edge builds the frames to the group's MAC and to the broadcast MAC, and takes them in; all arrive |
| reload | easy-kept / easy-changed; a's configuration loses the supernode a is at and gets another description and a filter rule, then SIGHUP | a applies all three while it runs, and nothing else changes, moves to the other supernode, and b sees its new description at once; direct |
| sn-tap-reload | easy-kept / the TAP device of sn2; sn2's configuration gets another description and a filter rule for its edge, then SIGHUP (`reload` naming the site) | relayed; sn2's edge takes both, a sees its new description at once |
| sn-pong-lost | easy-kept / easy-changed; once a's supernode is measured by a regular round of PINGs, its PONGs to a are lost for 75s (a firewall rule on the packet type), its registrations not | a stays at that supernode: one PONG lost had it register at the other one at the next sort |
| sn-names | easy-kept / easy-changed; a is given its supernodes by name, sn1 its federation peer sn2 too, none of which their hosts resolve at first (`/etc/netns/<ns>/hosts`, a DNS server that refuses) | a keeps running (it crashed at its first registration, with no supernode), registers within seconds once sn1's name resolves; once sn2's does too, a has one entry for it, the one given (not only the one the federation told of), and sn1 knows as many supernodes as sn2 |
| sn-lossy | easy-kept / easy-changed, registering every 40s; once a's supernode is measured, its PONGs to a are lost, its registrations not - about half of a's round trips to it (slow, some 11 minutes) | a's way to it lossy within the hour (30 round trips), the other supernode measurably better (the top of its range below the bottom of the first one's, some 17 pings answered): a goes there ("... that one first" in its log) after some 10 minutes, and stays two sorts and more |
| sn-outage | easy-kept / easy-changed; both supernodes killed while frames flow both ways, for 90s (longer than the registrations live) | direct throughout, the longest gap each way at most 3s |
| sn-outage-idle | as sn-outage, the frames stopping for 40s 10s into it | direct again at once (gap at most 3s): the edges keep their idle peers while no supernode answers |
| sn-outage-quiet | as sn-outage, the frames stopping 10s into it and a and b cut off from each other; 25s later frames again, still cut off, for 16s | each sends to the other's last address meanwhile, unanswered, and takes it for no lossy line (no "lost on the direct path" in their logs); direct again once no longer cut off (gap at most 25s) |
| sn-outage-roam | as sn-outage, easy-kept / easy-kept, b moving to another network 10s into it (limits) | fails: with no supernode to tell a b's new address, a's NAT keeps b out |
| sn-outage-restart | as sn-outage, easy-kept / easy-kept, b's edge restarting 10s into it | direct again once b's device is up, the longest gap each way at most 20s |
| sn-outage-restart-userpw | as sn-outage-restart, with user/password authentication (limits) | fails: b waits for a supernode to vouch for it |
| mtu-1280 | easy-kept / easy-kept with a 1280 byte link, frames of 1200 bytes | direct, the packets fragmented |
| mtu-1280-nofrag | as mtu-1280, b's router dropping fragments (limits) | fails one way: b's large packets do not get out |
| mtu-1280-df | as mtu-1280, with connection.pmtu_discovery (limits) | fails: the large packets are refused ("Message too long") instead of fragmented |

An edge connected over TCP does not learn how its NAT maps it, so the NAT
class of tcp-tcp and tcp-udp is not checked for those edges (`expect_nat` of
a `Site`).  A `Site(block_udp=True)` drops the UDP its edge sends out of
`eth0` (but DNS), as some airport networks do: the scenario then checks that
the edge is on TCP (`transport` of `get_info`), and with `unblock_udp` of
the `Scenario` lets UDP through again and waits for the edge to go back.
`direct_ok` of a `Scenario` that expects relayed lets it go direct by luck
all the same: the reason is logged, and the rest of the checks go for
direct then.
`reload` of a `Scenario` names the site whose edge gets a changed
configuration file and SIGHUP after the warm-up (the check `reload:`); a
site that is a supernode's TAP device has that supernode's file changed
and the supernode get SIGHUP.
`Site(link_mtu=1280)` gives the site's lan link (the edge's `eth0` and its
router's side) that MTU, and `drop_fragments` has its router drop IPv4
fragments before reassembly, as some firewalls do; `size` of a `Scenario`
sets the size of its frames.  `outage` of a `Scenario` kills all
supernodes after the warm-up, `outage_then` names what happens 10 seconds
into it (`("roam", site)`, `("restart", site)`, `("idle", seconds)`).
`sn_tcp_port` of a `Scenario` has the supernodes take TCP on that port only
(`bind = udp://... tcp://...`) and gives the edges `tcp://` entries for it;
`sn_udp_only` names supernodes that take UDP only, no TCP at all, and
`sn_count` gives more supernodes than the two (sn3, ...).  `udp_lost` of a
`Scenario`, `(site, first, then)`, blocks UDP at that site after the
warm-up, once its edge is at the supernode `first` (`None`: at any it
learned), and checks that the edge goes on over TCP at `then` (`udp
lost:`), marking no supernode as reached over UDP only on the way; the
frames are relayed from then on.  `marked` lists the supernodes that edge
may mark so by the end, each at most once, and no other (the check
`marked`, from the log line "UDP only from now on") - whether it comes to
one depends on the order it tries the learned ones in;
`Site(tcp_only=True)` gives that edge only `tcp://` entries.  `sn_conf` of a `Scenario` sets options of the supernodes.
`auth` of a `Scenario` turns on header encryption (`"header"`), or that
and user/password authentication (`"userpw"`): the supernodes then get a
community file, with a user for each edge whose public key comes from
`n3n-be-edge tools keygen`, as docs/configure/Authentication.md describes.
A `Site(on_supernode="sn2")` is the TAP device of that supernode, which then
runs with `supernode.tap` and the site's settings of the community, the
tuntap device and auth: it has no edge daemon of its own, so the checks that
need one take what the other side counted.
With `community_conf=True` the supernodes have them in a `[community
nettest]` section with `user` options instead, and the edges their
community in such a section too.

To keep runs short, the edges use `connection.register_interval=5` and
`connection.punch_ports=128` (instead of 20 and 16), so guessing through
1024 ports takes at most 8 rounds, 40 seconds.  `--register-interval` and
`--punch-ports` set others.  New scenarios go into
`tests/netns/n3ntest/scenarios.py`.

## What a run checks

1. the edges register, and each sees its NAT as the class above
2. a trickle of frames each way (10 per second) until the edges list each
   other as `p2p` in `get_edges` (within `--connect-timeout`, 90 seconds)
   - or, for the relayed ones, that they do not for 4 rounds of
   registration; where luck may bring them together anyway (see
   `PASS+` above), the rest of the checks then go for direct
   - `description:` direct, each edge lists the other with its
   description (from the other's REGISTER, an edge of this tree only)
3. a counted burst, 500 frames each way at 200 per second (`--frames`,
   `--rate`, `--size`), then:
   - `frames:` all arrived, give or take `--loss` (1 percent)
   - `counters:` direct, the sender counted them as p2p tx and the
     receiver as p2p rx, and next to none went through the supernodes;
     relayed, the other way round
   - `relay:supernodes:` the supernodes' `sn_fwd` counted next to none
     of them (direct), or all of them (relayed)
   - `path:after:` the edges are still on the path they should be
   - `description after:` the edges still list each other with their
     descriptions: also after an edge lost its peer and found it again
     (idle, moved, restarted), when only the ACK to its REGISTER may
     come back, which tells nothing of who the peer is; relayed too,
     from the REGISTERs through the supernodes - also of the supernode's
     own edge (`sn-tap...`), which has no p2p
   - `roam:` (roam) whether the edges are direct again after the move,
     and each way the longest time without a frame of the flow that ran
     across it
   - `outage:` (sn-outage...) each way the longest time without a frame of
     the flow that ran while the supernodes were gone; with a pause in it
     (sn-outage-idle), of the flow after the pause, counting from its first
     frame sent
   - `moves:` (dual-stack) with a trickle of frames each way for 4 more
     rounds of registration, how often each edge moved its peer to
     another address ("peer ... changed" in its log): at most once
4. no daemon died along the way, and all of them exit cleanly on SIGTERM

The peers' MAC addresses are set as permanent neighbours and the TAP
devices have no IPv6, so no ARP or neighbour discovery frames get counted
along with the test frames.
