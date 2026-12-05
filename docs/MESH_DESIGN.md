# Mesh Design

Status: the design is complete; this document describes it as it stands.
The implementation is in progress: the link layer (frame format, security,
duty cycle, queues, medium access) and upward routing with repair and
class 1 are implemented and tested on the host and on two boards; downward
routing, class 2, supervision queries and key change are not implemented
yet. Parts of the routing and timing rules are checked with TLA+ models
(`spec/README.md`). Points that still need a measurement or a decision are
listed in §18.

The document has two parts. **Part I** describes the mesh as an
application-agnostic component, which may become a project of its own; its
code is the isolated package `mesh/` of the SILy repository, with no
dependency on SILy (a host test enforces the import rule), so that it can be
extracted later while sharing one repository and one test harness meanwhile.
**Part II** is the SILy profile: traffic model, airtime budget and periods
for SILy's use. Part I must not depend on Part II.

All figures come from `tools/mesh_budget.py` (CPython 3, no dependency):
change its parameters and re-run instead of editing tables by hand.

Vocabulary:

- **Node**: any board of the network. **Root**: the node towards which
  routes converge (the SILy Gateway); one per network.
- **Graph**: the physical topology; a **link** joins two nodes within radio
  range of each other, with a measured quality (margin, delivery ratio).
- **DODAG** (Destination-Oriented Directed Acyclic Graph, RPL, RFC 6550): the
  routing structure built on the graph. Every link used for routing is
  oriented towards the root, there is no cycle, and a node may have
  **several parents** (unlike a tree, where each node has exactly one).
- **Rank**: a node's distance to the root, computed from link qualities; it
  strictly increases away from the root, which forbids loops.
- **Parent set**: the neighbours of lower rank a node can forward to;
  **preferred parent**: the one it uses while it works.
- **Upward**: towards the root; **downward**: from the root; **P2P**: from
  node to node.
- **Storing / non-storing**: whether downward routes are stored in every
  node or known only by the root (§10).
- **ETX** (expected transmission count): average number of transmissions
  needed to get a frame across a link, 1 / delivery ratio; 1 is a perfect
  link. The routing metric (§9).
- **DODAG version**: generation number issued by the root; a new version
  rebuilds the ranks (**global repair**) and carries new network-wide mesh
  parameters (§9).
- **Advertisement**: a frame sent only to announce its sender's DODAG version
  and rank; every other frame announces them too, in its header (§11).
- **Trickle** (RFC 6206): the timer deciding when a node sends an
  advertisement. It runs in intervals I; in each one the node sends at a
  random time in [I/2, I), unless suppressed (k), then I doubles, up to
  **Imax** (here the presence period, beyond which presence frames advertise
  anyway: no advertisement at all in steady state). An event (new version,
  rank increase, poisoning, solicitation, rank error) resets I to **Imin**.
- **Imin**: Trickle's shortest interval, hence the delay within which
  neighbours react to an event; 32 slots (§8): 1.6 s at SF7, 5.3 s at SF9,
  42 s at SF12. A new version crosses 8 hops in 8 × Imin. Smaller is faster
  but squeezes every neighbour's reaction into Imin / 2 and raises
  collisions.
- **k** (Trickle redundancy constant): a node skips its advertisement in an
  interval if it has already heard k frames of its own version from
  neighbours: about k advertisements per neighbourhood and interval, whatever
  the number of neighbours. k = 2, so that one lost frame does not deprive a
  neighbourhood (RPL's default, 10, suits cheap 802.15.4 frames).
- **MaxRankIncrease**: how far a node may worsen its rank within one DODAG
  version: never above L + 56, L being the best rank it advertised in that
  version (56 = 7 perfect hops). Beyond, it detaches (rank 255) and rejoins
  instead of following ever worse routes; this stops "count to infinity",
  where two nodes with stale views pick each other as parent and raise their
  ranks in turn. A new version resets L (§9).
- **Flow**: the messages of one (origin, destination, port); classes 1 and 2
  number them with a 16-bit sequence (§11).
- **Passive acknowledgement**: a sender learns that the next hop received a
  message by overhearing it forward that message; no frame is spent (§9, §12).
- **NACK** (negative acknowledgement): a class 2 receiver's request for the
  sequences missing from a flow (§12).
- **Cumulative point** C: every sequence of a flow up to C has been received
  (or declared gone); a cumulative acknowledgement lets the sender free them
  (§12).
- **Tail**: [oldest unacknowledged, last] sequence of an idle class 2 flow,
  announced by the sender so that the receiver detects a lost last message
  (§12).

# Part I — Generic mesh

## 1. Scope and layering

The mesh carries opaque application messages between boards sharing one LoRa
channel. Any node can take the root role; exactly one root per network (no
root redundancy).

**Graph and DODAG.** The network is a **graph**: a board usually hears
several neighbours. Routing overlays a **DODAG** on it, not a tree: each node
keeps a **parent set**, forwards upward through its **preferred parent**, and
switches at once to the next parent when delivery to the preferred one fails
(class 1 retries exhausted). The rank rule makes any parent ranked below
the node's lowest rank since it attached loop-free, so this **local
repair** needs no exchange. The root knows the
**whole graph** (topology reports give every link with its quality; presence
reports give each node's parent set) and computes downward and P2P routes on
it (§10). Full link-state routing at every node (OLSR-like) is rejected: every
node would have to flood its links to the whole network, too costly in
airtime.

Layers, bottom-up:

- **Radio** — SX1262 driver behind a small interface (send, receive, carrier
  sense, link measurements), so that a scripted medium can replace it (MP23,
  MP24). A **neighbour filter** (debug configuration: frames from link
  sources outside a list are ignored) builds multi-hop topologies with real
  boards on one bench.
- **Platform** — clock, persistent storage (NVS on the ESP32), memory kept
  across resets (RTC on the ESP32), random source: injected into the mesh, so
  that it runs on the MicroPython unix port (MP23).
- **Link** — frame header, hop-by-hop protection (§14), carrier sense and
  backoff (§8), duty-cycle accounting by priority (§6), fair queueing (§7),
  neighbour table and link estimation, hop-by-hop reliability (class 1),
  aggregation of queued messages per next hop into one frame.
- **Routing** — DODAG towards the root with parent sets and local repair,
  downward and peer-to-peer routes (§10), broadcast, repair, presence and
  topology reports to the root, diagnostics.
- **Transport services** — service classes 0/1/2 (MP4), end-to-end
  reliability (class 2), multiplexing by port.
- **Applications** (outside the mesh) — SILy: punches, application status,
  mode commands, each on its own port.

The SILy-Arduino version had the same separation: LoRaMesher (routing,
addresses, HELLO) below, `LoraMgr` adding a one-byte packet type and
dispatching to callbacks, the heartbeat being an application reading the
routing table. Routing information and liveness belong to the mesh;
application state (mode, last punch sequence) never appears in mesh headers.

**Test levels** (MP23), to extend if they prove insufficient: (1) host unit
tests of the pure logic (frame coding, CCM vectors, route computation,
parent and rank, Trickle, class 2 receiver, replay table, duty-cycle
accounting) with injected clock and storage; (2) host multi-node scenarios
on a scripted medium (relay reboot with a queued message, replay after a
power loss, replacement board at a used address, loop during repair,
flooding node, partition and return);
(3) real boards, multi-hop on one bench through the neighbour filter, for
every radio measurement. There is no radio propagation model: real boards
give the radio behaviour, the host covers scale, reproducible fault
scenarios and regression.

## 2. Properties

Properties sought from the mesh. Each one is tracked until it is assured by a documented mechanism and verified by a
test or a measurement. **Status**: *sought* (required, mechanism not yet
designed), *designed* (mechanism in this document), *verified* (test or
measurement recorded).

| Id | Property | Status | Mechanism / verification |
|---|---|---|---|
| **Services** ||||
| MP1 | Any-to-any unicast: node → root with **implicit root address**, root → node, node ↔ node (**P2P**, explicit addresses); network-wide broadcast | designed | §9 (upward, broadcast), §10 (downward/P2P, route computation), §11 (addressing modes) |
| MP2 | Application-agnostic: opaque payloads multiplexed by an 8-bit port; the mesh never interprets payloads; applications act on the mesh only through documented parameters | designed | layering (§1); relays never read application payloads (§11) |
| MP3 | Transparent to applications: they address nodes (or the root implicitly), never routes; topology changes appear only as delay or explicit failure | designed | §12: applications address nodes or the root; topology changes show as delay or explicit failure |
| MP4 | Service classes chosen per message: **class 0** datagram (at most once, optional replace-by-newer); **class 1** hop-by-hop reliable (passive ack by overhearing the next hop, piggybacked ack on the last hop, 3 attempts, held during route repair); **class 2** end-to-end reliable (exactly once, unordered; NACK on sequence gaps, tail announcement, lazy cumulative ack, sender buffer) — SILy's punch recovery made generic | designed | §12: class 0 (replace by newer), class 1 (passive and explicit acknowledgements, 3 attempts, holding), class 2 (class 1 per hop + NACK, tail, lazy cumulative acknowledgement, send window) |
| MP5 | **No silent loss**: in classes 1 and 2 a message is delivered, or its sender gets an explicit failure (no route, queue or buffer full, duty-cycle budget, timeout) | designed | §12: failures at submission and from the network (errors are class 1); class 2 kept until acknowledged, *gone* declared at sender reboot; exceptions: duplicates possible across a receiver reboot; in class 1, a copy received by its destination more than the duplicate window after the last copy received is delivered again (acknowledgements lost on the last hop, or a copy taken again under custody; class 2 and the application filter it); in class 1, a message lost by a relay that reboots after acknowledging it (class 2 recovers it), and a message failed by a relay without route whose origin is not its neighbour, stays unheard by that relay during its error's holding, or does not answer its direct error (the error stays with the relay, which knows no downward route; class 2 recovers it) |
| MP6 | Explicit limits: maximum payload announced (≈ 200 B), no fragmentation in v1 | designed | §11: 200 B announced |
| MP7 | Priorities chosen by the application, mapped to duty-cycle allowances; fairness between forwarded and local traffic | designed | §6: priority implicit in the port (application ports 16–127 high, 128–255 low), allowances per priority; §7: round robin by origin within a priority, per-origin queue quota with back-pressure |
| MP8 | Compact headers: fields implicit when deducible from context (root address upward, root origin downward), SCHC-style | designed | §11: implicit root, first-hop compression, implicit last length, bundles |
| **Robustness** ||||
| MP9 | Duty-cycle compliance guaranteed whatever the applications do; mesh control traffic bounded, its budget known per SF | designed | §6; budget §16 (SILy) |
| MP10 | Self-forming, self-healing: no configuration beyond network key and radio parameters; repair within a bounded time stated per SF | designed | §9: local repair by parent set, detach and rejoin, global repair by DODAG version; repair times per SF (§9 table); a dead uplink still heard is left with or without traffic: class 1 transmissions and presence reports probe the parent's link, the root acknowledging its children's presence in its beacons (§9 link estimation, presence probe). TLA+ `DODAG`: every node attached again (MP10Live) after a dead uplink, with or without traffic, ≤ 1 loss (`DODAG_diamond_probe_cutup*`); without the presence probe an idle node stays attached over it (`DODAG_diamond_reach_cutup_idle`) |
| MP11 | Loop freedom, or loops detected and broken immediately (rank / feasibility condition, data-path validation, hop limit); *immediately* = negligible against the system's time step, the presence period | designed | §9: RPL rank rule, rank following within L + 56, poisoning before rejoin, Babel's feasibility condition with a root sequence (L kept across a detach), data-path validation with duplicate cache; no hop limit needed. No loop in the cases checked (TLA+ `DODAG`, `Seq = "babel"`: line, star, star2 and diamond graphs, a dead relay, up to 1–3 losses in any pattern, one root sequence increment, fixed link costs; a diamond run with 2 losses stopped incomplete), the argument holding whatever was lost; without the root sequence, none with at most one consecutive loss per link, and beyond, a loop ended by a parent switch or at the L + 56 bound: about 1 s with traffic, at most about 7 Imin idle (0.4–0.7 presence period at SF7–12), without loss of class 1/2 messages (custody): negligible against the presence period, hence accepted |
| MP12 | Stability: hysteresis, no route flapping; link quality (margin, delivery ratio) preferred over hop count; asymmetric links detected | designed | §9: ETX over 16-frame windows, margin eligibility with 3/6 dB hysteresis, ETX ≤ 4 eligibility (waived, for reachability alone, only on the link to the root and the last candidate's), parent switch threshold, rank hysteresis; asymmetric links flagged by the root |
| MP13 | Bounded resources: sized tables (default 64 nodes, depth 8), bounded queues and buffers, documented degradation beyond | designed | §12 (resource table and degradation), §9 (neighbour table), §10 (graph, depth) |
| MP14 | Reboot tolerance: a rebooted node or root rejoins without operator action; no persistent state required except security counters and the duty-cycle window (§6) | designed | §9: a node solicits at boot and rejoins; the root sends nothing until it hears a frame, then issues the version after that frame's, and after a newer one heard within 4 presence periods (no persistent routing state): its subtree adopts it, attached or detached (host simulator: root restarted on a line within and beyond its children's silence limit, every node attached, grounded and delivering class 1 again within 2 and 6 presence periods); a board replacing another at its address (a replacement root) is accepted by neighbours that heard the previous one, without power-cycling them, after a counter-behind notice and a counter jump (§14; host scenario: one of each); persistent state limited to the frame counter and class 2 sequences in NVS (the counter also written at a jump), replay table and duty-cycle window in RTC memory (§6, §14) |
| MP15 | Partition tolerance: an isolated node stays audible, is reported as soon as a neighbour hears it and rejoins automatically; class 1 holds messages during repair; no long-term store-and-forward (application journals do that) | designed | §9: a node without route solicits once per presence period and appears in its neighbours' topology reports; §12: class 1 and 2 held 2 presence periods from the loss of route or grounding, not renewed at a hand-over |
| MP16 | Coexistence: several networks on one channel (network identity / key); foreign LoRa traffic filtered (private sync word) | designed | §14: private sync word filters LoRaWAN; other networks fail authentication, counted and reported; two networks in range tolerated, not supported (shared capacity) |
| MP17 | Security: only authenticated nodes inject traffic or routing information; replay protection; limits of a network-wide shared key documented | designed | §14: AES-128-CCM on every frame (4-byte tag), nonce from address and lifelong frame counter, replay table, counter-behind notice resynchronising a board that takes a used address (TLA+ `CounterNotice`: no storm without a live twin, counters grounded in genuine history, nonce repeats limited to the stated residuals), PBKDF2 key derivation, staged key switch, next key wrapped under the current key for distribution by the application; threat model and limits of the shared key |
| MP27 | Regulatory compliance by construction: channels, bandwidth, power, duty cycle, maximum transmission time and mandatory listen-before-talk come from a **regional profile** (data, not code) selected by configuration; radio settings outside the profile are refused; the mesh enforces the profile's access rules whatever the applications do | designed | §4: profile table, configuration validated against it, custom profile flagged as the operator's responsibility; §6 duty cycle, §8 listen-before-talk where mandatory, §9 profile identifier checked between nodes |
| **Supervision** ||||
| MP18 | Local observability on every node: neighbours (margin, delivery ratio, age), routes, parent, queues, duty-cycle use, counters (TX, RX, drops by cause, authentication failures, backoffs), route-change log with causes | designed | §13: neighbours, routing state, queues, duty cycle, counters by cause, route-change log |
| MP19 | Remote supervision: presence and topology reports to the root (a mesh function; they feed the application's mesh map); remote query of a node's mesh state | designed | §13: presence and topology reports, root alarms (subtree silent), management query (port 8) |
| MP20 | Diagnostics: ping (round trip, hop count), traceroute (path with per-link quality) | designed | §13: echo (port 6) with hop counts, traceroute (port 7) with per-link margin and cost |
| MP21 | Explainable behaviour: documented parameters derived from SF, adjustable at run time (e.g. longer periods in SILy *retrieval*); the reason for a parent choice can be shown | designed | §9: Imin, timeouts derived from SF, parameters disseminated with the DODAG version; §13: reason for the preferred parent, route-change causes |
| MP22 | Misconfiguration detection: wrong key seen by neighbours as "unknown sender, authentication failed"; duplicate address and duplicate root detected and reported. A wrong SF cannot be detected over radio (check by WiFi or display) | designed | §13: authentication failures per sender, address conflict flag, own-address evidence (another board alive at the address), second root, foreign profile, unknown version; counter-behind notices and jumps counted (§14); wrong SF undetectable (§5) |
| **Engineering** ||||
| MP23 | Host-testable: protocol logic runs on the MicroPython unix port; multi-node scenarios on a scripted medium (loss, asymmetry, partition, reboot); no radio propagation model (radio behaviour is measured on real boards) | designed | §1: radio and platform interfaces, neighbour filter for multi-hop on real boards, test levels; §10: route computation a pure function of the root's graph; §14: host scenarios of a replay after a power loss and of the counter-behind notice (a replacement board, two boards behind at each other, a live twin, a replayed notice, a forged notice beyond the ceiling) |
| MP24 | Radio isolated behind a small interface (host tests, portability to other boards) | designed | §1: send, receive, carrier sense, link measurements |
| MP25 | Versioned protocol: version field; other versions rejected cleanly and reported | designed | §11: 2-bit protocol version with an escape value to an extended version byte; other versions rejected and counted |
| MP26 | Reusable: no dependency on SILy; candidate for a separate project | designed | §1 layering; Part I independent of Part II, SILy appears in Part I as examples only |

Non-goals (v1): radio sleep scheduling or duty-cycled listening (nodes always
receive: the SX1262 draws about 5 mA in continuous reception, little next to
the awake ESP32); several roots; fragmentation; time synchronisation (SILy:
punch times come from the SportIdent stations).

## 3. State of the art and borrowings

No standard fits as is (survey of October 2026):

- **No LoRa mesh standard exists.** No IETF RFC or active draft on LoRa mesh
  routing; LoRaMesher was presented at IETF 122 (GAIA, March 2025) as a talk,
  not a draft; the only IETF LoRa draft (header compression, 2016) has expired
  and notes that LoRaWAN has no routing nor multi-hop. LoRaWAN is a star; its
  Relay extension adds a single hop.
- **IPv6 low-power stacks** (RPL + 6LoWPAN, Thread, Wi-SUN) target 802.15.4
  at 250 kb/s: headers and control messages too verbose for a 10 % duty cycle
  at a few kb/s, no MicroPython implementation. Pymesh (used by SIPy) was
  OpenThread over LoRa: it worked at SF7 but was a heavy black box, abandoned
  with Pycom.
- **Community LoRa meshes** target human messaging, not collection towards a
  sink, and are complete C++ firmwares, not embeddable libraries:
  **Meshtastic** (managed flooding with hop limit; since 2.6, direct messages
  follow a next hop learned from a first flood, falling back to flooding);
  **MeshCore** (dedicated repeaters, path discovery by flooding then source
  routing); **Reticulum** (strong cryptography, heavy announces, CPython).
- **LoRaMesher** (SILy-Arduino) is a minimal distance vector: hop-count
  metric, full routing table in every HELLO — too costly in airtime and too
  poor in link quality for the properties above.

The mesh is therefore designed for SILy, as **a simplified RPL for LoRa at
10 % duty cycle**: proven mechanisms are reused, ICMPv6/IPv6 encodings are
replaced by a compact binary format with implicit fields. Each mechanism of
this document cites its source and what was changed.

| Need | Source | What is borrowed |
|---|---|---|
| Topology, upward/downward routes, P2P | **RPL** (RFC 6550) | DODAG rooted at the root, parent set with preferred parent; rank rule against loops; local repair by switching parent, global repair by version number; storing vs non-storing modes (§10) |
| Parent choice | **MRHOF** (RFC 6719), **CTP** (TinyOS) | ETX metric with hysteresis; CTP data-path validation (a packet going up towards a higher cost reveals a loop, detected without extra traffic) |
| Loop freedom during repair | **Babel** (RFC 8966), **RPL** floating DODAG | Feasibility condition with a root-issued sequence number, on top of the RPL rank rule: a neighbour is a candidate with a newer sequence, or the same sequence and a rank below the node's lowest one; a node whose sequence stops advancing is ungrounded (RPL's floating DODAG) and holds its traffic (§9, §12) |
| Link estimation, asymmetric links | **CTP** (4-bit link estimator), **Thread** (link quality in/out exchanged between neighbours) | Combine beacon reception and class 1 acknowledgements: ETX measured at no airtime cost |
| Control traffic cost | **Trickle** (RFC 6206) | Route advertisements fast after a change, increasingly spaced when stable, suppressed when neighbours already said the same; presence stays periodic for supervision |
| State dissemination | **Trickle** / Drip (TinyOS) | Versioned value disseminated to every node, including late or rebooted ones |
| Flooding when needed | **Meshtastic** | Rebroadcast delay from SNR (farthest node first, others suppress); its hop limit is replaced by duplicate detection (§9) |
| Compact headers | **6LoWPAN / SCHC** (RFC 8724) | Implicit fields deduced from context (root address upward) |
| Service classes | **CoAP** (CON/NON, RFC 7252), **MQTT-SN** QoS 0/1/2, **NORM** (RFC 5740), **SCHC** ACK-on-Error | At most once / at least once / exactly once semantics; NACK-based reliability with tail announcement (class 2) |
| Security (§14) | **IEEE 802.15.4 / Thread**, **LoRaWAN** | CCM with a nonce from (address, frame counter) and a 4-byte MIC; persistent frame counters; Thread's key switch on the first frame received under the next key |
| Supervision | **RPL non-storing**, **Thread Network Diagnostics** | Root rebuilds the whole graph and DODAG; diagnostic queries as TLVs; ping, traceroute |

The root-issued sequence was first considered and rejected: Babel keeps one
sequence per destination and starving nodes request a newer one, traffic that
RPL's rank rule avoids. Neither applies with a single destination: the root
issues the sequence on its beacon (§9), one byte in the DODAG information
and in each node's own presence, and no request is ever sent. It was adopted
once the host simulator showed the limit of the rank rule alone: the poison
protects a node against its descendants only, and L restarts at each
rejoin, so the Nodes of a dead relay rejoined through siblings still
advertising a finite rank, cut off from the root; ranks counted up one hop
per generation and the rootless DODAG, with messages circulating in it,
persisted for minutes (30-node star).

Sources: [LoRaMesher at IETF 122 GAIA](https://datatracker.ietf.org/meeting/122/materials/slides-122-gaia-loramesher-for-lora-mesh-networks-00),
[draft-vilajosana-lpwan-lora-hc-00](https://datatracker.ietf.org/doc/html/draft-vilajosana-lpwan-lora-hc-00),
[LoRaMesher](https://github.com/LoRaMesher/LoRaMesher),
[MeshCore](https://en.wikipedia.org/wiki/MeshCore),
[Meshtastic vs MeshCore (2026)](https://adrelien.com/meshtastic-vs-meshcore-i-run-both-heres-the-honest-truth-2026/);
RFC 6550, 6206, 6719, 6997, 7252, 8724, 8966, 5740. Meshtastic 2.6 and
MeshCore details come from secondary sources, to be checked against the
projects' documentation before relying on them.

## 4. Regulatory frame

Source: ARCEP draft decision on short-range devices (public consultation of
11 September 2026), consistent with EU decision 2019/1345 / ERC Rec 70-03.
The decision in force (ARCEP 2014-1263 as amended) is to be checked before
release (§18).

| Band (MHz) | Power | Access | Use |
|---|---|---|---|
| 869.4–869.65 | 500 mW ERP | duty cycle ≤ 10 % (or LBT + AFA) | **v1 channel: 869.525 MHz, BW 125 kHz** (one channel fits) |
| 865.6–865.8, 866.2–866.4, 866.8–867.0, 867.4–867.6 | 500 mW ERP, data networks only, ≤ 200 kHz | adaptive power control required (or LBT + mitigation); duty cycle ≤ 10 % for network access points, **≤ 2.5 % otherwise** | not used in v1 |
| rest of 865–868, 868.0–868.6 | 25 mW ERP | 1 % (or LBT + AFA) | not used |

- Duty cycle is measured over a one-hour observation period (ETSI EN 300 220).
- The four 86x.x channels are limited to 2.5 % for nodes, so v1 runs the whole network on 869.525 MHz at
  10 %; the firmware allows itself 90 % of it: **324 s of transmission per
  hour per board**.
- LBT + AFA (polite spectrum access instead of duty cycle) is not claimed:
  AFA needs several channels and the conformance requirements of EN 300 220
  are out of reach. Listen-before-talk is still used, for collision avoidance
  only (§8).
- LoRa parameters: BW 125 kHz, CR 4/5, explicit header, CRC on, **preamble 8
  symbols** (the micropython-lib driver defaults to 12; set `preamble_len`
  explicitly). The time-on-air formula of `tools/mesh_budget.py` (Semtech
  SX1261/2 datasheet) gives 57 / 371 / 1319 ms for 20 B at SF7 / 10 / 12.

### Regional profiles (MP27)

The firmware complies **by construction** only for what it controls, and
only if the radio configuration cannot leave the profile:

- **Enforced by the mesh**: duty cycle (§6), and in other profiles maximum
  transmission time and mandatory listen-before-talk.
- **Enforced by configuration validation**: the profile fixes
  frequency, bandwidth and coding rate and bounds the TX power; the operator
  chooses the profile, the SF, the TX power and the antenna gain, and settings
  outside the profile are refused. ERP depends on the antenna: the profile
  limit is checked against TX power + antenna gain (configuration parameter)
  − 2.15 dB. In the EU g3 sub-band, 22 dBm (SX1262 maximum) stays under
  500 mW ERP up to about 7 dBi of antenna gain.
- **Custom profile**: frequency, bandwidth (7.8–125 kHz),
  coding rate (4/5–4/8), TX power (−9 to 22 dBm, SX1262 limits) and duty
  cycle entered by the operator, for use outside the supported regions; the
  spreading factor stays 7–12 under every profile. Compliance is then the **operator's responsibility**:
  the local UI flags it, and the profile identifier 0xFF in the DODAG
  information message (§9) lets the root show it on the map and in its alarms
  (§13). The mesh still enforces the duty cycle entered (§6). Timers derived
  from the slot (§8) follow the actual time on air, but the periods of §16
  and §17 assume 125 kHz and CR 4/5: under a custom profile the operator sets
  the presence and topology periods (computed with `mesh_budget.py`).
- **Out of the firmware's reach**: conformity of the hardware itself
  (RED / EN 300 220 emissions: LilyGo's CE marking), and the decision in force
  (ARCEP 2014-1263 as amended, not yet read, §18).

A profile is a table: channel(s) with frequency, maximum bandwidth, maximum
power (ERP or EIRP), and access rules (duty cycle and its window, maximum
transmission time, LBT threshold and sensing time, minimum pause, hopping
requirement). The mesh reads it in three places: duty-cycle accounting (§6),
carrier sense (§8; mandatory LBT turns it from collision avoidance into a
regulatory check with the profile's threshold and sensing time), and frame
construction (the maximum transmission time caps the aggregated frame size
per SF, hence the maximum payload of MP6). The airtime budget (§16) is
recomputed per profile; it is already bounded by channel load rather than by
the duty cycle, so periods change little where no duty cycle applies, and a
self-imposed allowance is kept anyway for fairness.

v1 ships the **EU 869.525 MHz** profile (identifier 1) and the custom
profile (identifier 0xFF); identifier 0 is unused. Other regions
differ in ways that matter to the design (to verify from the texts before any
implementation):

| Region | Main constraints | Impact |
|---|---|---|
| UK | Same sub-band and 10 % rule (Ofcom IR 2030) | profile data only |
| USA (FCC §15.247, 902–928 MHz) | no duty cycle; with < 250 kHz channels, frequency hopping over ≥ 50 channels with ≤ 0.4 s average occupancy per 20 s; digital modulation (DTS) needs ≥ 500 kHz bandwidth | a single 125 kHz channel is not allowed: either LoRa 500 kHz on one channel (≈ 6 dB less sensitivity than 125 kHz) or synchronised hopping, which the v1 single-channel mesh does not support |
| Japan (ARIB STD-T108, 920 MHz) | carrier sense mandatory for most station classes, limits on transmission time and pauses | LBT becomes regulatory (§8 thresholds from the profile), frame duration capped |
| Australia / NZ (915–928 MHz) | class licence, power limits, no duty cycle | profile data, possibly 500 kHz or hopping as for the USA (to check) |

Multi-channel operation (hopping, or the four EU 86x.x data channels with
adaptive power control) is a separate evolution: it needs every node to agree
on a channel schedule, which touches the whole mesh.

Sources: [47 CFR §15.247](https://www.law.cornell.edu/cfr/text/47/15.247),
[RAK certification guide](https://docs.rakwireless.com/product-categories/software-apis-and-libraries/rui3/certification-guide),
[ARIB STD-T108 overview](https://www.arib.or.jp/english/std_tr/telecommunications/desc/std-t108.html).

## 5. Spreading factor

**v1: one fixed SF for the whole network, set by configuration** (same
value on every board, e.g. through a JSON configuration import). No SF
change at run time. Rationale: stabilise everything else first; changing
SF on the fly adds transient states (timed switch, boards missing it, search
for the network) before losses and margin stability are even measured, and
gains capacity, not reliability.

- **Margin display (v1).** The receiver of a frame estimates the link SNR
  (packet SNR when below +5 dB, otherwise RSSI minus the measured noise
  floor, since the SX1262 SNR saturates) and reports it in its topology
  report. The root shows, per link, the margin `SNR − limit(SF)` with
  demodulation limits −7.5, −10, −12.5, −15, −17.5, −20 dB for SF7–12
  (Semtech datasheet), and the **lowest SF for which every node keeps a route
  whose links all have a margin ≥ M** (default 10 dB: forest, bodies, rain,
  antenna orientation), together with the airtime budget at that SF (§16 for
  SILy). The operator uses it to choose the SF during deployment; nothing is
  automatic.
- **Lost node (v1)**: route repair at the same SF only. A node without a
  route keeps listening and reports itself as soon as a neighbour hears it;
  the root alerts the operator.
- **Why the lowest SF matters**: SF7 has ~20× the capacity of SF12 (§16).
  The goal remains an adaptive SF chosen by the mesh during deployment,
  deferred until losses and margins are measured on the bench and in the
  field.

### Adaptive SF (deferred, not in v1)

Recorded so the v1 design does not preclude it:

- One SF for the whole network: the SX1262 receives one SF at a time, so a
  board cannot change SF alone; all boards follow a timed, disseminated
  command "SF *s* from *t* + Δ" (relays correct Δ by their forwarding delay).
- A board that hears no valid frame for some presence periods stays at the
  last known SF and makes periodic excursions to the higher SFs; it thus
  finds the network after a switch it missed (self-healing).
- A silent node may be lost (fading) or dead; a step-up helps only in the
  first case. Hint: weak margin before vanishing → fading likely; abrupt
  silence with a comfortable margin → failure likely.
- Policy while the network is in use is open; stability comes first.
- Per-link SF (each node listening on its own SF) would avoid slowing the
  whole network, at the cost of scheduling and of overhearing-based routing.

## 6. Duty-cycle accounting

- **Sliding window**: 60 full bins of 60 s plus the current bin, holding the
  airtime sent (ms); a charge counts for at least one hour (with 60 bins
  including the current one, it would count only 59–60 minutes).
  Before each transmission, `sum(bins) + toa(frame) ≤ allowance(priority)`;
  the frame is charged at TX start, so a reset during transmission still
  counts it.
- **Time on air**: computed with the formula of §4 before sending; after TX
  done, the measured duration (TX start to TX-done IRQ) is accounted if longer.
- **Priorities and allowances** (fraction of the budget; 324 s in the EU
  profile):
  1. repair and reliability: acknowledgements (port 3), errors (port 4),
     class 2 control (port 10), counter-behind notices (port 11, §14),
     poisoning, solicitations and advertisements
     after a Trickle reset (port 9); high-priority application messages
     (ports 16–127; SILy: punches, mode commands): 100 %;
  2. presence reports (port 1), periodic advertisements and the root beacon
     (port 9): 80 %;
  3. topology reports (port 2), node information (port 5), diagnostics
     (ports 6–8), low-priority application messages (ports 128–255): 60 %.
  A refused priority-2/3 report is dropped (the next period replaces it); a
  refused class 1/2 message stays queued and is aggregated when budget frees
  up, or fails explicitly on timeout (MP5).
- **Priority implicit in the port**: a relay deduces the
  priority of a forwarded message from its port, so the format carries no
  priority field (MP8); an application chooses its priority by choosing its
  port (MP7). Port 9 is link-local, never forwarded: its sender knows whether
  it advertises after an event (priority 1) or periodically (priority 2).
- **Mixed frames**: a message joins an aggregated frame (§7) only if the
  frame, with it, stays within the allowance of the message's own priority;
  low-priority messages cannot ride on high-priority frames beyond their
  allowance.
- **Reboot**: the window is kept in RTC memory (survives soft resets and the
  watchdog, not power loss). After a power loss the board starts with an
  empty window; residual risk accepted (rare, at most one hour slightly
  above budget).
- **Root**: same accounting.
- **From the profile**: the duty-cycle limit and its window come from the
  regional profile (§4): 10 % over one hour in the EU profile (2.5 % would
  apply to the 86x.x data channels); a custom profile carries the operator's
  value. The mesh allows itself 90 % of the limit.

## 7. Queues and scheduling

Fairness between forwarded and local traffic (MP7) rests on round robin
between origins and a per-origin queue quota: a node flooding the network
gets its share, not its relays' capacity.

- One transmit queue per board. Order: **priority** (from the port, §6)
  first; within a priority, **round robin by origin**, the node's own messages
  counting as one origin whatever their port; age within an origin. When a
  frame or the duty-cycle allowance cannot take every queued message, a relay
  thus shares its capacity equally between its own traffic and each origin of
  its subtree, whatever their volume.
- **Per-origin quota**: when the queue holds more than half its size (32 of
  64 messages, §12), a message from an origin that already holds 16 is
  refused: a forwarded class 1/2 message is not acknowledged (its sender keeps
  it and retries; the back-pressure reaches the origin, whose class 2 window
  fills and refuses submissions, MP5); a forwarded class 0 message is
  dropped; a local submission is refused. A node flooding the network gets
  its share, not its relays' capacity. Refusals are counted per origin (§13).
  Outside the quota, the node's own control messages, which are no
  origin's traffic: its acknowledgements (port 3), its DODAG information
  (port 9) and its own presence (first hop), and an error that takes the
  entry of the message it reports (§12 queues and resources).
- **Strict priority between levels**: under sustained priority-1 load,
  priority-3 messages wait. Periodic reports replace older ones in the queue
  (class 0, replace by newer, §12; a presence held for a bundle excepted,
  below), so waiting costs no memory.
- A board transmits at most one frame at a time and returns to receive
  immediately (half duplex).
- Periodic timers (presence, topology, root beacon) are jittered by ±10 % so
  that boards switched on together do not stay synchronised.
- A relay waits a random delay in [0, ToA(presence frame)] before forwarding,
  to desynchronise relays that heard the same frame.
- **Bundling of reports** (§16): a relay defers the presence, topology and
  node information reports of its children (received on their first hop)
  until its own next presence, which carries them in one bundle per
  period; they also ride, as passengers, in any frame it sends to its
  parent before (class 1 traffic). A deferred message never starts a frame
  nor displaces a due one. Not deferred: the reports of a child whose last
  presence came more than 1.5 periods ago (new to the relay: the presence
  it sends at once after choosing it reaches the root as before, §9 repair
  times, finding 2; or back after losses), and those already bundled by a
  relay below (one deferral per report, whatever the depth). **Only
  while the queue is lightly loaded**: at most half its size, every
  message counted, deferred, due or waiting for an acknowledgement (the
  level beyond which the origin quota applies: a message outside the
  reserve is refused or evicted only beyond it, §12). A report that
  would take the queue beyond is not deferred, and every deferred one is
  then due at once: under load the relay's frames to its parent are full
  anyway and carry the reports as they come (opportunistic aggregation,
  below), and deferred reports would hold entries the load needs. The
  rule only advances a report, so that the deadline of a child's
  presence acknowledgement (§9) holds. An earlier rule counted the
  deferred reports only (due at once beyond half the queue): under and
  after an overload of the hidden-root star they kept part of the
  relay's queue, which stayed fuller and drained later, and one host
  scenario no longer recovered in time. A lower level, a quarter, splits
  the bundle of an idle relay of 29 children (their reports of one
  period outnumber a quarter of the queue): 102 s/h on air at SF8
  instead of 95 s/h, beyond the 96 s/h of the budget (§16). **A held
  presence is not replaced**: a child's next presence may come while the
  relay still holds the previous one (0.9 period apart by the jitter,
  held up to 1.1 period); each carries its own flags (first report,
  queue overflow, errors, duty cycle high, which the child clears once
  its presence is on air) and application extension, so the newer one is
  queued beside it, deferred as long (the earlier time of the two), and
  both leave in the same bundle, oldest first. Held: deferred, or due and
  waiting for the frame that carries it (the relay's presence waiting for
  the channel), while fewer than two presences of that child are queued
  (beyond, under congestion, the newest due one is replaced as before).
  A relay above keeps both too: a presence does not replace one of the
  same origin that came in the same frame. Replace by newer stays for
  the other cases (topology and node information, a presence that was
  never deferred, the node's own reports). Before this rule the older
  presence was replaced, lost without a count (about 2 % of the relayed
  periods of a child in the host scenarios). Cost: a
  child's report reaches the root up to 1.1 period later (the relay's
  longest presence interval) and is lost with its relay if the relay dies
  meanwhile. After a relay failure the root then hears nothing from a
  child for at most 3.7 periods (no false alarm at 4.5, as before
  bundling) while the relay's last frame is its presence (its bundle);
  when the relay sent another frame after it (an advertisement, an
  acknowledgement to a child), which keeps the children's silence clock
  fresh, up to 4.8 periods: a false alarm at 4.5 periods is possible in
  the worst phase (TLA+ `KMiss`, `Bundle`, `Other`). Ending every
  deferral at such a frame restores 3.7 periods in the model, but its
  extra frame slowed a global repair wave in a host scenario: not adopted.
- **Opportunistic aggregation**: when a board gets the channel, it packs the
  queued messages bound to the next hop of the head of the queue into one
  frame, in queue order, up to 255 B (or the profile's maximum transmission
  time, §4) and within the allowances (§6). No
  added latency at low load; throughput scales under bursts. Messages are
  opaque to relays (mesh message header only), so relays unpack and repack
  frames, hence **hop-by-hop protection**. With a single network key shared by
  every board (§14), end-to-end encryption would add no confidentiality
  towards relays.

## 8. Medium access

- **Carrier sense** before each transmission, the channel being busy if
  either:
  - the radio is receiving a frame: PreambleDetected or HeaderValid IRQ seen
    without RxDone/timeout yet (these IRQs must be added to the driver's IRQ
    mask, as CAD_DONE was in the platform spike). This also covers frames below the
    noise floor that RSSI cannot see;
  - instantaneous RSSI (GetRssiInst) is above the noise floor + 10 dB. Noise
    floor measured at boot and refreshed when idle (platform spike: −112 dBm median;
    bench: −104 and −112 dBm on two boards, `docs/measurements.md`).
- CAD is not used (platform spike: preamble only, poor detection).
- **Backoff**: when busy, wait a random number of slots in [1, CW], slot =
  ToA of a presence frame at the current SF; CW starts at 4, doubles up to 32;
  after 6 attempts a priority-2/3 report is dropped, a class 1/2 message (and
  a priority-1 class 0 message) is retried later: a new procedure after one
  more backoff of up to 32 slots. The slot is the time on air of a 17 B frame
  (the SILy presence size before the root sequence), fixed whatever the
  presence extension and the sequence byte. While the root's immediate
  reply is pending, one slot instead for the length of a maximum frame,
  not counted as an attempt (reply window, below).
- **Hidden terminals** remain (nodes that hear the relay but not each other).
  Accepted: class 1/2 recover losses, presence losses are absorbed by the
  silence threshold (`K_MISS`); measured loss rates decide whether more is
  needed (§18). Two hidden senders whose frames collided at their common
  next hop time out together: a class 1 retry waits a random delay after
  its timeout (§12), so that their retries do not collide again; its range
  doubles while the sender's frames keep timing out.
- **Reply window**: a frame to the root that the root answers (a class
  1/2 message, or the sender's own presence: the presence probe, §9) is
  followed by a window kept clear for the reply: the time on air of an
  acknowledgement frame of 8 entries + 2 slots (the root's turnaround 1,
  margin 1), 197 ms at SF7, 361 ms at SF8, 639 ms at SF9 (section D of
  `mesh_budget.py`). The sender does not access the medium before the
  window ends; nor does a node that overhears such a frame from its
  preferred parent (necessarily a root child); it then draws a backoff of
  [0, CW] slots, so that the nodes deferring together do not start
  together. Why: the children of a relay that do not hear the root
  (hidden root) sent while the root answered their relay, and the root's
  frames collided at the relay; once no class 1 traffic kept its link
  answered, an idle relay lost its root after 4 failed probes (host
  simulator, the star with the root hidden, idle: at 30 nodes root frames
  lost at the relay 21–35 % and a detach about once per hour, at 64 nodes
  5 to 15 detaches per hour). With the window, same seeds: no detach in 9
  hours at 30 nodes; at 64 nodes, no detach of the relay in 15 runs (26
  before). The deferral removes the collisions, not the immediate answer
  alone (below): the root repeating its acknowledgement in its later
  frames, or answering the presence at once behind a window kept after
  the presence only (the class 1 acknowledgements and the beacons left
  unprotected), only moved the failures between seeds.
  - **After a direct error**: a frame to one neighbour (not a broadcast)
    carrying a link-local class 1/2 message (a direct error, §12) is
    followed by the same window at its sender; the nodes overhearing it
    do not defer. Why: the addressee acknowledges such a message at once
    (§12), and a sender with more errors queued started its next frame
    at the same instant: the acknowledgement was lost to the sender
    (half-duplex), and the next frame collided with it at its own
    destination when that one heard the first addressee, so every error
    was retried, its retry range doubling. In the host simulator (the
    overloaded 64-node star with the root hidden, a seed where the relay,
    cut off from the root, failed 62 held messages at once, and leaves
    acting as parents 136 more), the errors took 6.1 transmissions each,
    kept the channel at the relay 101–117 % busy for 150 s, and the relay
    was without route for 232 s after the overload; with the window, same
    seed: 1.7 transmissions per error, the channel at the relay at most
    95 % busy while errors were sent, the relay without route for 40 s,
    152 messages of 213 delivered instead of 63. Not after an upward
    frame to a parent other than the root: that parent acknowledges
    passively, by its forward, not at once. Cost: the sender's next frame
    waits up to the window and a backoff (Delay, below).
  - **The root's immediate reply**: the root answers at once a relaying
    root child (one that forwarded an upward message for another node
    within the silence limit: its children may not hear the root) for its
    presence probe and its retransmissions (a class 1/2 message already
    in the duplicate cache: the child missed the acknowledgement). First
    copies, and the frames of the other root children, are acknowledged
    as before, batched or lazy (§12); answering every frame of a relaying
    child at once removed the idle relay's detaches too, at a higher
    acknowledgement airtime (§16). The reply takes the batch and lazy
    entries waiting, up to 8 entries, and is packed first, in frames of at
    most 47 B (an acknowledgement frame of 8 entries; the profile's frame
    limit if lower, §4) until the one carrying it goes on air (a frame
    already sensing when the reply is queued goes first). A priority-1
    message that fits that frame may still go before it (a Trickle
    advertisement after a reset): the reply then leaves in the next short
    frame. A backoff in progress when the reply is queued ends at once (a
    one-shot skip), and the access procedure starts over (attempts, CW). A
    busy sense while the reply is pending is followed by one slot, neither
    counted towards the 6 attempts nor doubling CW, up to the time on air
    of a maximum frame of the profile and one slot after the reply's first
    busy sense (400 + 52 ms at SF7 with 255 B frames): the frame heard
    then has ended, and the reply goes within one slot of its end, its
    passengers kept (6 one-slot senses counted as attempts spanned 5
    slots, less than one long frame, so one long reception made the root
    give up). Past that, the rule above from CW 4 and the first attempt: a
    channel busy for good still ends in a give-up. The root never senses
    again in the step that found the channel busy: on the board the answer
    to a sense is posted during the step that asked, and the runner steps
    it before yielding, so the root would spin for as long as the channel
    reads busy.
  - **Delay**: a window delays the next frame of a deferring node, its
    presence included, by at most the window and a backoff of CW slots (4
    unless the same access procedure already met a busy channel): 0.41 s
    at SF7, 0.73 s at SF8, 1.3 s at SF9, 10.2 s at SF12 (section D of
    `mesh_budget.py`). That is below T/20 at every SF (1.5 s at SF7–8, 3 s
    at SF9, 30 s at SF12), the variation of the presence frames' on-air
    delay up to which the root alarm at 4.5 periods tolerates three lost
    presences (§16, finding 2), and far below the T/4 and T/5 of the
    silence limit (§9 link estimation). One window fits; windows back to
    back (the parent sending to the root again before its child gets the
    channel, under load) add up, and remain to be measured on the bench
    (§18). The window also delays the other frames of a deferring node: a
    forward, or an answer to a solicitation (§9 Trickle, answer window).
    Cost: the sender's next frame waits too, and the root's immediate
    replies come on top of its batches (§16).

## 9. Routing and repair

Upward routing is a simplified RPL (RFC 6550): DODAG
rooted at the root, rank rule against loops, local repair by parent set,
global repair by DODAG version. The metric follows MRHOF (RFC 6719), loop
detection on the data path follows CTP, control timers follow Trickle
(RFC 6206). Choices: RPL rank rule, with the other candidates tested
against the node's lowest rank L, and Babel's feasibility condition on a
root sequence (one destination, the root, which issues the sequence on its
beacon: no sequence request), L kept across a detach; ETX metric with the margin
as an eligibility filter (link quality rather than hop count, MP12); global
repair on demand only (each one resets Trickle in every neighbourhood,
finding 4 below); parent declared lost when silent (2.5 presence periods:
silence limit, below), which costs no airtime.
Figures come from section E of `mesh_budget.py`.

### Link estimation

Every node keeps a **neighbour table** (64 entries at most, MP13; when full,
the stalest entry that is not a parent is evicted; an entry not heard for 4
presence periods is removed): address, DODAG version and rank from its last
frame, last frame counter, reception window, margin, time last heard,
acknowledgement window and the time of its newest failure.

- **Inbound delivery ratio** `d_in`: frames received / frames sent by the
  neighbour, from the gaps of its frame counter (§11) over its last 16 counter
  values. Every frame counts, whatever its link destination: the channel is
  shared. A gap above 16 (long silence, reboot) restarts the window. No
  airtime.
- **Acknowledgement window** `p_ack` = acknowledged / samples over the last
  16 samples, **one sample per frame** sent to the neighbour (next hop, low
  16 bits of the frame counter), whatever the number of messages it carries:
  a success at the first acknowledgement of one of its class 1/2 messages
  (an explicit entry acknowledges them all, §12; a **passive
  acknowledgement**, the node overhearing the parent forward one of them
  within its forwarding delay, §7, proves the frame was received), a
  failure when they all time out (§12). Towards the root, the failure is
  decided one root timeout after the timeout, and an acknowledgement of the
  frame arriving before (late, §12) makes it a success instead; **one failed
  sample per batching delay**: a timeout gives no failed sample if its
  frame ended within one batching delay (§16) of the frame of the last
  failed sample towards the root. The root acknowledges in batches, so one
  lost batch frame leaves several frames of a relay unacknowledged at once:
  it is one loss event, and one failed sample per frame would make
  congestion at the root read as a bad link (rank jump of the relay, TLA+
  `AckWindow_rootbatch_P4`). Successes are still sampled per frame; the
  attempts of one message are more than a root timeout apart, longer than
  the batching delay, so each failed attempt is still one sample. Cost:
  separate frame losses within one batching delay count once, so a lossy
  link to the root reads slightly better. **Presence reports** are included,
  matched by origin: a presence sent to a preferred parent other than the
  root, in a frame without class 1/2 message, is one sample, a success when
  the node overhears the parent forward a presence of its origin, a failure
  1.1 period plus the class 1 timeout towards a relay after the end of its
  frame (the parent forwards it with its own next presence, §7 bundling;
  a forward later than that, behind priority-1 traffic or the parent's own
  allowance, counts as a failure); no retry. Two presences may await their
  acknowledgement at once (the parent forwarding the older one after the
  newer went on air): the forward of a presence of the node's origin
  acknowledges both, whether the parent forwards both in one bundle (it
  keeps a presence it holds, §7) or the newer one only (class 0 replace
  by newer), so that an older one lost and a newer one received both read
  as successes. Before bundling, the deadline was the class 1 timeout
  alone; a parent slowed by its own traffic beyond it (2.3–3.7 s at SF8)
  made an idle node leave it and detach after 4 such presences and a
  silence limit. **Presence probe**: when the parent is the root,
  which forwards nothing, the root acknowledges the frame carrying the
  node's own presence (first hop, no class 1/2 message) with a **lazy**
  entry (§12, §16): no batching delay of its own, it goes with the root's
  next acknowledgement frame or, at the latest, in its next beacon's frame
  (every half period). A **relaying** root child's (one that forwarded an
  upward message for another node within the silence limit) is answered
  at once instead, in the reply window its children keep clear (§8): they
  may not hear the root, and the beacon carrying the entry collided at the
  relay with their frames, detaching an idle relay. The presence is
  one sample of the link's reachability (below), a success at that
  entry, a failure 0.55 period
  (the longest gap between beacons) plus a root timeout after the end of
  its frame, subject to the rule of one failed sample per batching delay;
  it is no sample of the acknowledgement window: the root's link cost,
  hence the rank of a root child and of its subtree, still moves with
  class 1 traffic only (a lost presence or beacon moved the ranks of root
  children in the host scenarios, with Trickle resets down their
  subtrees). Without it an idle root child (no
  class 1 traffic, the normal case of an orienteering control) whose
  uplink died while it still hears the root had no sample of the link and
  stayed attached over it for ever (TLA+ `DODAG_diamond_reach_cutup_idle`,
  MP10). Cost: no frame of the node; the root's entries ride in its
  beacons, 4 bytes per root child and presence period, a relaying root
  child's in a reply frame per period (§16). A relay whose queue is full
  of forwarded traffic still queues its presence (a reserved entry, §12
  queues and resources: admission, not a turn; under due priority-1
  traffic it leaves as a passenger of a frame to the parent).
- **Failure ageing**: once the newest failure of a window is a silence limit
  old (2.5 presence periods), the failures leave the window and its
  successes are kept. A link that failed during a cut and is heard again
  thus reads good again within 2.5 periods of its last failure, without
  any frame sent to it (TLA+ `LinkCut`, P3: the bound is exact, idle or
  busy, presence samples or not).
- **ETX** (expected transmissions, MRHOF): `1 / p_ack` once the link has **4
  samples** (overhearing the forward tests both directions); `1 / d_in²`
  before (symmetry assumed until the link is used). **Latch**: once an entry
  has held 4 samples, `p_ack` is used whenever its window is not empty
  (after an ageing too), so that the estimate does not jump between `d_in`
  and `p_ack`; a new entry clears it. With these rules (TLA+ `AckWindow`)
  one lost acknowledgement never moves the advertised rank of a relay on a
  perfect link (4 is the smallest count that ensures it, 3 keeps it below
  rank + 8), and a bad link becomes ineligible after 4 consecutive failures
  on a fresh window, 13 whatever its history (13 lost presences, i.e. 13
  periods, when presence is the only traffic). The link to the root, and
  the preferred parent's while it is the node's last candidate, are judged
  by their reachability instead (below).
- **Silence limit**: a neighbour not heard for **2.5 presence periods** is
  silent (strict: heard less than 2.5 periods ago, it is not). Every node
  sends at least one frame per period jittered by ±10 % (§7: presence), so
  one lost frame is tolerated while the on-air delay of the sender's
  periodic frames (queue, carrier sense, duty cycle) varies by up to T/4,
  and two lost frames are detected while it varies by less than T/5 (TLA+
  `Silence`, both bounds tight); between the two, two losses may go
  undetected until the next frame. The root sends its beacon every half
  period: three lost beacons are tolerated (§9, Trickle and control
  traffic).
- **Margin**: SNR margin above the demodulation limit of the SF (§5),
  averaged over the last 8 frames. A link is **eligible** as a parent link if
  its margin is ≥ 3 dB and its ETX ≤ 4, except that the link to the root
  and the preferred parent's while it is the node's **last candidate** are
  judged by reachability instead of ETX (below); once
  below 3 dB, it becomes eligible again at 6 dB (hysteresis, MP12). Among
  equal path costs, the larger margin wins.
- **Reachability** (RPL neighbour unreachability detection style): a link
  judged by it is ineligible while **unreachable**: the node's last **4**
  failed samples
  towards the neighbour are consecutive (the samples of the acknowledgement
  window; towards the root one per batching delay: one lost batch counts
  once) **and** no acknowledgement of the neighbour came for one silence
  limit, measured from the last one (an explicit entry of the neighbour
  for the node, whatever the frame; a late one of the root, §12; a passive
  one, the node overhearing the neighbour forward its message, with or
  without a sample), or from the entry's creation. Any acknowledgement of
  the neighbour ends the run and makes the link reachable again; beacons
  and other frames do not. The probes are the node's own class 1
  transmissions towards the neighbour (fresh attempts while it is kept,
  §12) and its presence reports to its preferred parent, the root
  included (presence probe, above): no extra frame of the node, so that
  an idle node leaves a dead uplink too, after 4 failed presences (one
  per period: 4 to 5.5 periods, §9 repair table).
  Reachability is read at each selection (the root's beacons give one
  every half period, a relay's presence one every period). Failure ageing
  ends the run with the failures it removes (the link then gets 4 more
  before it is left), the time of the last acknowledgement stays: a node
  that stops sending to the neighbour (it left it) sees it eligible again
  a silence limit after its last failure, as with ETX. Taking a relay, or
  the root, as the preferred parent restarts its reachability, as at the
  entry's creation (below).
  - **The root and the last candidate**: the link to the root, and the
    preferred parent's while no other neighbour is a candidate (drops
    included; the other candidates do not depend on the preferred parent,
    so they are found first, with the ordinary rule), are not tested
    against ETX ≤ 4: reachability alone. Under hidden terminals the root's
    batches collide at a root child: its ETX to the root climbs
    above 4 while the root still answers now and then, and ETX alone
    would remove the root, the root child's only candidate under L,
    detaching its subtree. The same holds for a relay that is a hop-2
    node's only candidate (the 30-node star: the Nodes behind the
    one relay drop it after collisions at it and detach). A dead uplink
    to such a parent, still heard, is left about one silence limit after
    its last acknowledgement (§9 repair times), at any ETX. The ETX used
    for the **link cost** of such a link **is capped at 4** (cost 32): a
    reachable parent at ETX above 8 would otherwise cost more than L + 56
    and leave the candidates through the bound. Decided at each
    selection, never remembered: once the node has switched away from it,
    the old parent needs ETX ≤ 4 again (TLA+ `DODAG`, `Elig = "reach"`;
    relays: `Exhaust = "keepboth"`, `Elig = "reachall"`).
  - **Why only the last candidate** (MP12): waiving ETX ≤ 4 on every link,
    with every cost capped at 32, would make a link of ETX 10 cost as one
    of ETX 4 and stay a candidate; it would lose preference only to a
    candidate cheaper by the switch threshold (12), so a preferred parent
    at ETX 10 would be kept over an alternative one hop deeper at ETX 2
    (gain 8), and a fresh selection could pick it. While the node has
    another candidate, the ETX rule moves it there instead; it costs a
    detach only when there is none, which is where reachability replaces
    it.
  - **Restart at a parent change**: a relay taken as the preferred parent
    (by ETX ≤ 4, or as the first one), and the root taken again, get 4
    failed samples and a silence limit of probes before they are judged
    unreachable, their run and the time of their last acknowledgement
    restarted. Otherwise a link back after a cut, or a last candidate left
    unreachable while its ETX was still ≤ 4 (a dead uplink is left before
    its ETX passes 4), would be taken at the rejoin and left at the next
    selection, before its first probe (the presence sent at once after the
    change) is acknowledged; and the root, taken again once the failures
    that made it unreachable aged out, would be left after its next 4
    failed samples, its last acknowledgement older than a silence limit:
    under hidden terminals (the overloaded 30-node star, after the burst),
    a root child rejoining while the root's acknowledgements still
    collide at it left the root again within about 40 s, before any
    acknowledgement could come through, its subtree's held messages and
    errors expiring meanwhile. Over a dead uplink the node still leaves
    and takes the relay, or the root, again, once per silence limit and
    rejoin, until the relay's ETX passes 4 or the parent is no longer
    heard; before, a drop after 3 attempts did so at every message.
- **Asymmetric links** (MP12): locally, a parent heard well (high `d_in`) but
  forwarding poorly (low `p_ack`) loses preference through its ETX (as the
  node's last candidate it is kept while reachable: no better link is
  there); at the root, both directions of a link come from the two ends' topology reports
  (each reports its inbound ratio), and links whose ratios differ by more than
  30 points are flagged on the map.

### Rank, parent set and preferred parent

- **Rank** (1 byte): 0 = root, 255 = infinite (no route, or poisoned). One
  hop of ETX 1 costs 8 (RPL MinHopRankIncrease); **link cost** = round(8 ×
  ETX), from 8 to 32 (on a link judged by reachability alone, the root's
  or the last candidate's, the ETX capped at 4, above). **Path cost** through a neighbour m = rank(m) + link
  cost(m); above 254, m is not usable. The depth limit (8, MP13) is enforced
  by the root (§10); with ETX ≤ 3.9 per hop, 8 hops fit in the rank byte.
- **Candidates**: neighbours with the same DODAG version that are
  **feasible**: a **root sequence newer** than the node's (any rank), or
  the same sequence and a rank **strictly lower than L**, the lowest rank
  the node has advertised with that sequence (never above its current
  rank; kept by a node without route), never an older sequence (root
  sequence and grounding, below); not floating; heard within the silence
  limit (2.5 presence periods, strict), through an eligible link. The **preferred parent** stays a candidate at any finite
  rank (**rank following**, the RPL rule): when its rank rises to the
  node's or above (it fell back on a worse parent), the node keeps it and
  follows the increase, within the L + 56 bound (below), instead of
  detaching with its subtree while its parent stays attached.
- **Parent set**: the 3 candidates of lowest path cost. **Preferred parent**:
  the first one. The node switches preferred parent only when another
  candidate's path cost is lower by at least **12** (1.5 hops, the MRHOF
  switch threshold scaled to this unit), or when the preferred parent leaves
  the set (MP12).
- **Advertised rank** = path cost through the preferred parent. It is
  updated when it differs from the advertised value by 4 or more (half a hop)
  or when the preferred parent changes, so that ETX noise does not ripple
  down the DODAG. A followed increase is at least one link cost (8): it is
  always advertised, resets Trickle, and leaves L unchanged.
- After a change of preferred parent, the node sends its presence report at
  once: the root learns the new path (§10) and the path is tested.
- Precise rules: candidates other than the preferred parent
  (followed at any rank) are compared with **L**, not with the current
  rank (loop freedom below);
  "heard within the silence limit" is strict (age < 2.5 periods); a preferred
  parent outside the 3 lowest costs has left the set; the L + 56 bound
  excludes candidates (the node detaches only when none is left); L
  follows the advertised rank's decreases, and the members other than the
  preferred parent not below L leave the set, so that it never holds a
  member the next selection would refuse; a parent
  dropped after failed attempts stays out until a new frame of it is heard
  (the root, and the preferred parent while it is the last candidate, are
  not dropped while they are candidates apart from drops, §12);
  equal cost and margin go to the lower address.

### Loop freedom (MP11)

- **Rank rule** (RPL): every parent has a strictly lower rank, so ranks
  strictly decrease along any upward path and no loop exists while the views
  are consistent.
- **Bounded rank increase**: within one DODAG version a node never advertises
  a rank above `L + 56`, L being the lowest rank it advertised since it
  attached or adopted that version (56 = 7 hops, the MaxRankIncrease of
  Contiki-NG's RPL). The node follows its preferred parent's rank increase
  within `L + 56`; beyond, the preferred parent is no longer usable and the
  node switches or detaches.
- **Local repair below L**: a move to another parent only uses neighbours
  whose advertised rank is strictly lower than L, not than the node's
  current rank. Every rank the node has advertised since it attached is at
  least L, and a descendant's rank is above every rank of its parent it
  used (one link cost, at least 8, more than the rank hysteresis), so a
  neighbour below L cannot be a descendant, whatever the descendants have
  heard or not yet sent: this **local repair** needs no exchange. A rank
  increase not yet advertised, or not yet heard by the descendants, cannot
  close a cycle. Tested against the current rank instead, a neighbour
  between L and the new rank may be a child still heard at its rank from
  before the increase: taking it closes a cycle with no frame lost (two
  siblings whose link costs rise, each still hearing the other at its old
  rank, take each other; TLA+ `DODAG_chain_current_loop`). The rank last on
  air fails the same way: the children's ranks reach the node later than
  its rank reaches them. This is the feasibility condition of DUAL (EIGRP),
  L playing the feasible distance and the detach, hold and rejoin its
  active state, and of Babel with the root sequence (below). Cost: fewer local repairs and more detaches, since a node
  whose rank has risen above L moves only to a neighbour below L, otherwise
  it follows its preferred parent up to the bound or detaches and rejoins
  (L restarting with a newer root sequence only, below); the first local
  repair after a parent loss is unchanged
  when the node was at its lowest rank (L is then its current rank). The
  argument assumes no node holds a view of an ancestor older than that
  ancestor's last attach, which the detach below ensures with at most one
  consecutive loss per link; L kept across the detach, with the root
  sequence, removes that assumption (below).
- **Detach (poisoning)**: when no candidate remains, the node advertises rank
  255 at once (Trickle reset, after a random delay of at most 4 slots, as its
  solicitations: siblings detaching together otherwise collide and may
  loop), keeps listening and waits **2 Imin**, so that
  its descendants hear the poison and switch parent or detach in turn. It
  then sends a solicitation **without selecting** and stays detached until
  the solicitation is on air (queue, duty cycle); it rejoins only through
  neighbours heard **after the solicitation** and feasible: a newer root
  sequence, or the same sequence and a rank below L, which the detach
  keeps (below).
  The solicitation opens an **answer window** of Imin + 8 slots (Trickle
  below) during which the node selects nothing; at its close it takes the
  **best** candidate heard after the solicitation (lowest path cost, the
  switch threshold playing no part), or with none the first candidate
  heard afterwards. Taking the first candidate heard (an earlier rule)
  could keep a worse path for good, a better
  candidate heard later gaining less than the switch threshold (TLA+
  `DODAG_rejoin_current_best`; `Rejoin = "window"` checks RejoinBest). A
  node adopting another version in its window also waits for the close
  (selecting at the adoption violates RejoinBest). The solicitation (rank
  255) is a second poison: a descendant that lost the poison hears it and
  detaches instead of answering. Without the root sequence (L restarting
  at the rejoin), no loop forms with at most one consecutive loss per link
  (TLA+ `DODAG`, `spec/README.md`: line and subtree graphs), and two
  consecutive losses on one link (poison and solicitation) may let the node
  rejoin through a descendant (`DODAG_line_reachall_consec2`); with it, a
  descendant is never feasible, whatever was lost (checked with up to
  1–3 losses in any pattern, `DODAG_*_babel_*`).
  A loop formed otherwise is **not broken at once by the
  rank rule**: each member follows its preferred parent's increase (rank
  following). It ends when a member switches to a candidate better by the
  switch threshold, or when the ranks have climbed past `L + 56` and a
  member detaches (the RPL count to the bound, TLA+
  `DODAG_line_follow_witness_bound`): 7 increases of one hop, each
  advertised at once with traffic (data-path validation below), about one
  Imin each when idle (Trickle reset on the increase), so about 7 Imin.
- **Data-path validation** (CTP, RPL §11.2): every frame carries its sender's
  rank. A relay receiving an upward message from a sender of the same version
  whose rank is **not higher** than its own detects an inconsistency: it
  resets its Trickle timer and advertises at once, at most once per Imin
  (otherwise its neighbours' frames could suppress the advertisement, and its
  rank would not reach the sender within Imin), counts a
  rank error (presence flag, §11; MP18), drops a class 0 message, and forwards
  a class 1 or 2 message. A class 1 or 2 message that comes back (in the
  duplicate cache, or its origin is the node) has looped: it is dropped and
  counted as a loop only while the node still holds a copy, otherwise taken
  again (custody, §12), so that a loop never loses it.
- No hop limit is needed: upward loops end by the checks above (a switch, or
  the `L + 56` bound within about 7 Imin); until then a looped class 1 or 2
  message may travel around the loop more than once (custody: a copy that
  comes back after its holder handed it over is taken again), never lost;
  downward routes are finite source routes (§10), broadcasts are
  deduplicated.
- Across versions, ranks are not compared: an upward message from another
  version is forwarded; an older sender triggers a Trickle reset, a newer one
  makes the relay **behind** (DODAG version below): it keeps its preferred
  parent once that parent has moved to the newer version, at its own rank,
  and solicits until it adopts the version. A **detached** node adopts
  another version only from a DODAG information heard **after its
  solicitation**, the rule of the rejoin: during the hold a descendant that
  lost the poison may still advertise, in an older version too, and adopting
  it at once would attach the node through its own child, a loop without
  any loss (TLA+ `DODAG_diamond_versions_adopt`; a new version ends neither
  the hold nor that rule).

### Root sequence and grounding

- **Root sequence** (8 bits, serial arithmetic): the root increments it at
  each beacon (every half presence period) and carries it in its DODAG
  information (port 9); every node carries the sequence it holds in its
  DODAG information and in its own presence (+1 B each, §11), the frames
  a child hears from its parent every period. Other frames (data,
  acknowledgements, solicitations) carry none. A node reads the sequence
  of **every frame heard** that carries one, **overheard ones included**
  (addressed to another node), and keeps each neighbour's last one, the
  preferred parent's included: the parent's presence goes to the
  grandparent, a neighbour's to its own parent, and Trickle is silent in
  steady state, so a node reading only the frames addressed to it would
  never see the sequence beyond hop 1 and would float after G (below).
  A node holds the sequence of its preferred parent: when a frame of the
  parent carries a newer one, without the floating flag, the node takes
  it and **restarts L** at its current rank. A floating neighbour's
  sequence grounds no one (floating flag, below).
- **Feasibility** (Babel, RFC 8966): a neighbour other than the preferred
  parent is a candidate when its last sequence heard is newer than the
  node's, at any rank (path cost within 254: the newer sequence restarts
  L), or the same and its rank below L; never older. The preferred parent
  is followed as before (its sequence is never older than the node's).
  **L and the sequence are kept across a detach**: a node without route
  rejoins only through feasible neighbours, and only a newer sequence
  restarts L. A descendant holds a sequence no newer than the node's
  (taken from it) and, with the same sequence, a rank above every rank
  the node advertised with it: it is never feasible, whatever was lost or
  delayed, so no loop forms, poison or not (TLA+ `DODAG`, `Seq =
  "babel"`: up to 1–3 losses in any pattern, one root sequence increment,
  fixed link costs).
- **Moves into a cut-off part**: without the sequence, a Node of a dead
  relay detached at its silence limit and rejoined through a sibling
  still advertising a finite rank, itself cut off from the root; L
  restarting at each rejoin, ranks counted up one hop per generation and
  the rootless DODAG persisted (host simulator, 30-node star;
  `DODAG_star_reachall_stalerejoin`). With it, what remains:
  - a sibling cut off with the node at the same depth holds the same
    sequence or an older one and no rank below the node's L: it is not
    feasible (`DODAG_star_babel_safety`, `NoStaleRejoin`);
  - a cut-off neighbour **at the same sequence and below L** stays
    feasible: a Node at depth 3 cut off with its parent hears a depth-2
    Node cut off with them (a sibling of its parent, under the same dead
    relay); it switches to it when its parent detaches, or rejoins
    through it after its own detach. A dead parent is feasible by
    sequence and rank too: only the rejoin rule (neighbours heard after
    the solicitation) excludes it. Within one sequence a node moves only
    to a neighbour below its L, which never rises: no count-up; the
    structure dissolves as its nodes float (G and the floating flag,
    below: a floating neighbour is not a candidate);
  - a cut-off neighbour **with a newer sequence** (it heard the relay
    once more before its death) stays feasible at any rank: the node
    takes that sequence, however many increments ahead, so this happens
    at most once per distinct sequence of the cut-off part newer than its
    own, without count-up, each such attachment ended as that part floats
    or detaches at a silence limit.

  A relay hearing the root does not join a cut-off Node: its parent is
  chosen by path cost among the feasible candidates, and a cut-off Node
  holds the sequence it had at the cut, older than that of a relay that
  has heard a beacon since; it is feasible only to a relay that lost the
  beacons whose sequence it holds, until the relay's next beacon. A
  relay whose uplink died stays detached rather than joining a cut-off
  Node with no newer sequence (`DODAG_star2_*`).
- **Grounding**: a node is **ungrounded** while it is detached, and while
  attached once its sequence has not advanced for **G = 2.5 + h presence
  periods**, h = min(8, ⌈rank / 8⌉) (at least its hop count, a hop costing
  at least 8; capped at the depth limit, MP13): 3.5 periods at a child of
  the root. With a path to the root the sequence advances at least once
  per 0.55 period at a child of the root (beacons), once per 1.1 period at
  hop 2 (each presence of its parent carries a newer one), and the gap
  grows by at most one presence period per further hop (a parent's
  advance can fall just after its presence): 1.1 (h − 1) periods without
  loss. G leaves 2.9 periods at hop 1 (three lost beacons and the on-air
  delay variation, as the silence limit) and about 2 periods, two lost
  presences, at hop 8. An ungrounded node keeps its routing state (RPL's
  floating DODAG) but **holds its upward messages** (§12); it is grounded
  again when its preferred parent's frame carries a newer sequence. A node
  never grounded since boot is also grounded by a preferred parent that is
  not floating and holds the sequence the node took from a DODAG
  information since boot, less than G ago: it has no older sequence of
  its own to mistake for a fresh one, and waiting for its parent's next
  advance would form the DODAG one presence period per hop.
  Grounding tells that the root's sequence still comes down, not that the
  way up works: over a dead uplink the node still hears its parent and
  stays grounded, its messages keep probing the link and its
  reachability leaves the parent (a node floating there would hold them,
  stop probing, and never leave it). A false float (more losses on a path
  to the root) delays messages until the next advance; it fails them only
  if the hold ends first.
- **Floating flag** (frame header bit 0, §11): set in every frame of an
  ungrounded node. A neighbour heard with it is not a candidate (except
  the preferred parent, followed) and its sequence grounds no one; a node
  whose preferred parent's frame carries it is ungrounded at once, so a
  subtree floats with its top instead of waiting for G at each hop.
- **Solicitation before G runs out**: in steady state (Trickle at Imax)
  the only frame of a parent carrying its sequence is its own presence,
  once per period. Hidden terminals make its losses correlated: the parent
  sends its presence right after forwarding the child's frame, when the
  child's own children, hidden from the parent, send to the child; a few
  lost in a row exhaust G, the node floats falsely, its subtree follows
  through the floating flag and is grounded again one presence period per
  hop, its upward messages held meanwhile (up to about a minute in the
  host simulator on grids with lossy links). So **one presence period
  before G runs out**, an attached grounded node that has not taken a
  newer sequence sends **one solicitation**, once per advance of its
  sequence; its neighbours reset their Trickle timers and answer within
  Imin, and the parent's DODAG information carries its sequence. The
  solicitation shares the limit of one per Imin with those of a node
  behind a newer version. Left open: the solicitation or its answers lost
  too (the same collisions); the node then floats when G runs out, as
  before. A node the sequence no longer reaches while its parent is still
  heard (the root dead, or a link above lost downwards) spends one
  solicitation before floating, at most one per G; its descendants usually
  float through the flag before their own time. The solicitation and the
  advertisements it triggers are rare (lost presences only): no budget
  figure of §16 counts them.
- **Wrap-around, boot, versions**: sequences less than 128 apart are
  compared; a node whose sequence has not advanced for 50 presence periods
  forgets it and L (the root's beacons, every half period ±10 %, are at
  least 0.45 period apart: at most 111 increments meanwhile, below the
  128 of serial arithmetic), and takes the next sequence heard
  from a neighbour that is not floating, at any rank (every entry of that
  time has long expired). The root at boot takes the sequence after the
  newest heard before its first DODAG information (presences carry it),
  any value if none. Adopting a new DODAG version
  restarts L and takes the sequence of the information adopted:
  sequences are compared within a version. A root restarted in the
  version its network holds would therefore strand its subtree: the
  nodes hold the sequence of its previous run, newer than the one it
  starts from unless one of their presences was heard in time, and its
  frames are not feasible to them (they float after G, then fail their
  class 1 messages) until they forget it, up to 50 presence periods. So
  the root issues a new version at boot (DODAG version and global
  repair, below).
- **Repair times**: a local repair is unchanged when the node was at its
  lowest rank, and gains candidates: a neighbour grounded elsewhere
  becomes feasible at any rank once its sequence is newer than the
  node's, within about one presence period of the parent's loss, so a
  node whose rank had risen above L switches instead of detaching. A
  rejoin takes the best feasible candidate of the answer window (Imin + 8
  slots after the solicitation, as before, when one answers); a grounded
  neighbour at the node's sequence and not below L becomes feasible with
  its next frame carrying a newer sequence (its presence, overheard, or
  its answer to the next solicitation), and the node rejoins through it
  then: up to about one presence period (1.1 with jitter) after the
  window. After a rejoin through a parent holding the node's sequence
  (below L), the node stays ungrounded until the parent's next frame with
  a newer sequence, again up to about one presence period: its routing is
  repaired at once, its held messages leave then. Either way held
  messages leave at most about one presence period after the "detach +
  rejoin" time of the repair table (below).

### DODAG version and global repair

- The **DODAG version** (4 bits, frame header §11) is issued by the root
  only. An attached node adopts a newer version when it receives the DODAG
  information message (port 9, below) of that version from a neighbour of
  finite rank, **if it then has a candidate parent of that version**: the
  sender or another neighbour heard in it, at the information's root
  sequence or a newer one (any rank, path cost within 254), heard within
  the silence limit, through an eligible link, not floating unless it is
  the node's preferred parent. It then takes parents of the new version
  only (never of an older one), restarts L and resets its Trickle timer.
  Without such a candidate, adopting would detach it at once: the sender's
  link below the margin or the sender floating, while its own parent,
  adopting at the same moment, has sent nothing in the new version yet
  (nodes that hear the root over weak links, behind a relay). It does not
  adopt and is behind (below). The preferred parent's own DODAG
  information is adopted all the same: a parent that is no candidate in
  the new version (its link kept above ETX 4 as the last candidate, which
  a fresh selection does not do) would otherwise keep the node behind for
  as long as it answers; the node selects afresh, as the repair intends.
  Upward traffic keeps flowing during the change.
- **Lagging behind a version** (no detach for lagging: one lost
  advertisement must not detach a subtree): a
  node that hears a frame of a newer version from a neighbour of finite rank
  without its DODAG information (a lost advertisement), or with a DODAG
  information it does not adopt (above), is behind. It keeps
  selecting in its own version and keeps its **preferred parent once that
  parent has moved to the newer version** (finite rank, heard within the
  silence limit, not dropped after failed attempts), at the node's own rank
  (ranks of different versions are not compared); it forwards through it in
  the old version and solicits with backoff (Trickle below) until it adopts
  the version; after a DODAG information not adopted, the first
  solicitation waits Imin, within which the parents adopting the version
  advertise it (the nodes that heard that information together do not all
  solicit at once). Its other candidates keep its own version. If the preferred
  parent is lost meanwhile, the node falls back on a candidate of its own
  version or detaches; after its solicitation it adopts the version it then
  hears (TLA+ `DODAG`, `Behind = "keep"`, `Adopt = "fresh"`: no loop with at
  most one consecutive loss per link; one lost advertisement no longer
  detaches a subtree, `DODAG_line_versions_lag`).
- The version also numbers the **network-wide mesh parameters** carried by
  the DODAG information message: a parameter change (e.g. the periods of an
  operating mode, §17) is a new version. Configuration and routing
  generation are thus checked in every frame header at no cost.
- The root issues a new version (**global repair**) only on demand: at
  **boot**; when its **network is ahead** of it; on **operator command**;
  on a **parameter change**; on **inconsistency** (rank-error flags in 3
  consecutive presence reports of one node, or a node still unreachable
  after rerouting, §10). At most one version every **4 presence periods**
  for the last three.
- **At boot** the root sends nothing (no beacon, no advertisement) until
  it hears a frame, of any port and rank, then issues the version after
  that frame's (no persistent state); alone, it has no one to talk to.
  The version comes from the frame header, a solicitation's included: a
  detached node carries the version it holds, a fresh node 0 (it has
  adopted nothing). Its subtree takes the new version whatever the
  restart lasted: nodes still attached (a restart within their silence
  limit) adopt it as newer, without detaching; detached ones (beyond it)
  adopt it as another version after their solicitation, the first of
  which ends the root's silence. Listening longer before the first
  advertisement would bring an attached subtree nearer its silence limit.
  Left open: the root off beyond the silence limit during a global
  repair, back hearing first a laggard's older version while the rest
  of its network, detached, holds the next one: it issues that one, and
  nothing shows the network ahead (solicitations carry no sequence), so
  the rest stays without route until it forgets the sequence.
- **Network ahead**: during the 4 presence periods after its first
  version, a frame of finite rank of a newer version, or of the root's
  own version with a newer root sequence without the floating flag
  (impossible in steady state, only the root issuing either: a part of
  the network still holds the version or sequence of the root's previous
  run, e.g. a laggard's older version heard first at boot; a floating
  node's sequence, 128 increments behind, would look newer), makes the
  root issue the version after that frame's. The previous run's network
  shows within a period or two; later, only a second root would (a
  misconfiguration, §13: MP22), and two roots following each other would issue
  versions without end. Not followed: frames of rank 255 (a fresh node's
  0 would otherwise make a root at versions 9 to 15 issue again), and versions 8 apart (two parts
  of the network, each newer than the other in turn, would be chased for
  ever; that part detaches from its top, whose parent is no longer of its
  version, and adopts the root's version after its solicitation).
- **Serial arithmetic on 4 bits** compares versions less than 8 apart. That
  suffices: a node keeps a finite rank only while it hears a parent, so a node
  cut off from the root detaches within 2.5 presence periods; frames of rank 255
  do not propagate their version, and a detached node adopts any other version
  it hears after its solicitation. Connected nodes follow a new version within
  8 Imin (table below) when no round of the exchange fails, a few Imin more
  per failed round (a frame lost, or the answers suppressed: global repair
  wave, below), far less than 4 presence
  periods. A node behind solicits at least once per presence period
  and adopts at the first answer heard: lagging by two versions would take
  every answer lost for 4 presence periods while its parent stays heard,
  falling 8 versions behind (incomparable) 28 periods.

### Trickle and control traffic

- Every frame advertises its sender's version and rank (§11), so the content
  of an RPL DIO travels for free. Trickle only decides when a node sends a
  frame **for advertisement alone**: a frame to every neighbour (0xFFFF)
  holding one DODAG information message (24 B).
- **Imin = 32 slots** (§8): 1.6 s at SF7, 5.3 s at SF9, 42 s at SF12. **Imax
  = the presence period**: above it the periodic presence frame advertises
  anyway, so in steady state Trickle sends **nothing**. Redundancy **k = 2**:
  in each interval the node sends at a random time in the second half, unless
  it already sent a frame (any frame advertises) or heard 2 frames of its own
  version.
- **Reset to Imin** on: adoption of a new version; a frame of an older
  version from a neighbour of finite rank; a solicitation; an increase of the
  node's own rank, or its poisoning; a rank error; the first parent acquired
  after boot or detach.
- **Solicitation**: a DODAG information message with an empty payload, sent
  to every neighbour by a node without route: at boot after a random delay in
  [0, Imin], at the end of the detach hold, then once per presence period
  while it has no route; also by an attached node, once one presence period
  before G runs out (root sequence and grounding, above). The neighbours
  reset their Trickle timers and answer within Imin. Each solicitation of
  a node without route opens an **answer window** of
  **Imin + 8 slots** from the time it goes on air, during which the node
  selects no parent: an answer leaves in [Imin/2, Imin) after the
  solicitation is received (at most 1 slot on air), then waits at most one
  busy carrier sense (a backoff of at most CW_MIN = 4 slots, §8) and takes
  at most 1.25 slots on air (24 B): 1 + 4 + 2 slots, plus 1 for the
  scheduling step (the solicitation's own random delay of at most 4 slots
  comes before it goes on air). At the close the node takes the best
  candidate heard after the solicitation that ended its hold, or with none
  the first candidate heard afterwards. A neighbour deferring for a reply
  window (§8) may answer after the close: the node decides without that
  answer, or takes it as the first candidate heard afterwards. A
  solicitation during the hold opens no window, one during an open window
  (another version heard) does not extend it. At boot the first DODAG
  information is still adopted at
  once (parameters); the parent waits for the close of the window if one
  is open (a DODAG information heard before the boot solicitation goes out
  is adopted with its parent at once). An isolated node thus stays audible: any neighbour that hears
  it lists it in its topology report (MP15).
- A node **behind a newer version** solicits **with backoff** until it
  adopts it: at once (at most once per Imin; after Imin when it received
  the version's DODAG information without adopting it, DODAG version
  above), then after Imin, the gap
  doubling up to the presence period (10 to 19 Imin at SF7–12): at most 5
  solicitations in the first presence period, then one per period, the rate
  of a node without route. Each one, like any frame of the node (older
  version), resets the Trickle timers of its newer neighbours, which answer
  within Imin. A detach ends them (the hold's solicitation follows).
- The **root beacon** (§16) is the root's advertisement, priority 2, on its
  own timer: every **half presence period** jittered by ±10 % (§7),
  re-armed from each firing. It is not a Trickle advertisement: Trickle
  resets on the root (solicitation, older version, new version) send their
  priority-1 advertisements and neither postpone nor suppress it, so that
  the root's frames are at most 0.55 T apart while no beacon is lost. A
  child of the root, whose silence limit stays 2.5 T, then tolerates
  **three consecutive lost beacons** while the beacon's on-air delay varies
  by up to T/4 (4 × 0.55 T + T/4 < 2.5 T; TLA+ `Silence`, `Silence_half_*`);
  four may go undetected until the next beacon, five are detected while the
  delay varies by up to T/5. With one beacon per period, two lost beacons
  left a gap of up to 3.3 T and detached the root's child with its subtree.
  The half period keeps the detection bounds unchanged (the parent silence
  limit 2.5 T and the root alarm at 4.5 T, `K_MISS` = 4); a silence limit of
  its own for a child of the root would raise false root alarms, and a
  beacon every 2/3 period tolerates two lost beacons only (`spec/README.md`).
  A new version re-arms it on the new period.
- **DODAG information** (port 9, link-local): flags 1 B (bit 0 topology
  report on change, as in *deployment*; others reserved), presence period
  2 B (s), topology period 2 B (s), Imin 1 B (slots), maximum rank increase
  1 B, regional profile identifier 1 B (§4; 0xFF custom), root sequence 1 B
  (the sender's, above); 9 B. Its version is
  the frame header's. A node that receives another regional profile
  identifier does not adopt it and reports a misconfiguration (MP22).
- Precise rules: at Imax nodes send no advertisement (presence
  frames advertise), nor does the root's Trickle timer (its beacon has its
  own timer, above); after a reset caused by a
  solicitation, an older neighbour or a new version, only port 9 messages
  count for suppression (a header alone cannot transfer a version); the
  poison is sent once (a lost one is covered by the solicitation that ends
  the hold, above); a node selects no parent before its first DODAG
  information; a detached node ignores solicitations and older
  versions; versions 8 apart are incomparable (counted, ignored); presence
  period and Imin of 0 are malformed. Trickle advertisements have priority 1
  (each follows a reset), the root beacon priority 2; an advertisement merged
  with a queued root beacon keeps priority 1.

### Repair times per SF (MP10)

| SF | Imin | switch with traffic, parent relay | switch with traffic, parent root | left with traffic, last candidate relay | switch, idle | left idle, dead uplink to the root | detach + rejoin | global repair wave (8 hops) | Trickle frames per neighbourhood per reset | node cost at the maximum global repair rate (s/h) |
|---|---|---|---|---|---|---|---|---|---|---|
| 7 | 1.6 | 12.0 | 92 | 108 | 75 | 167 | 7.0 | 13 | 12 | 11 |
| 8 | 3.0 | 21.6 | 92 | 108 | 75 | 169 | 12.6 | 24 | 10 | 17 |
| 9 | 5.3 | 38.4 | 183 | 216 | 150 | 337 | 22.4 | 42 | 10 | 15 |
| 10 | 10.6 | 76.1 | 366 | 432 | 300 | 674 | 44.8 | 84 | 10 | 14 |
| 11 | 21.1 | 153.5 | 915 | 1080 | 750 | 1680 | 89.7 | 169 | 10 | 12 |
| 12 | 42.2 | 304.0 | 1830 | 2160 | 1500 | 3356 | 179.4 | 338 | 10 | 11 |

(Times in seconds, from section E of `mesh_budget.py`; the "with
traffic" columns are upper bounds, retry delays at their maximum from the
first timeout after an acknowledgement; "switch, idle" is the silence
limit, 2.5 presence periods; "detach + rejoin" assumes a feasible
neighbour answers the solicitation, held messages leaving up to about
one presence period later, see below; "global repair wave" assumes no
frame of the exchange lost on any hop, see below.)

- **Switch with traffic, parent relay**: a relay preferred parent, when
  the node has another candidate, is dropped
  after 3 class 1 attempts without acknowledgement (§12), the last two
  after retry delays of up to 64 then 128 slots (3.3 then 6.7 s at SF7,
  10.6 then 21.1 s at SF9; up to 256 slots each when other frames of the
  node time out meanwhile, §12). Timeout through a relay: time on air of a 255-byte frame + 6 slots
  (forwarding delay 1, backoff 4, margin 1): 0.7 s at SF7, 2.2 s at SF9.
- **Switch with traffic, parent root**: the root is not dropped after
  failed attempts while it is heard and its link eligible (§12): it is
  left once its link is unreachable (§9 link estimation: 4 consecutive
  failed samples and one silence limit without acknowledgement of the
  root), or at the silence limit if it is not heard at all ("switch,
  idle"), whichever comes first. From the last acknowledgement: the
  decision of the 4th failed sample (the attempts of one message go a root
  timeout and a retry delay apart, with one more root timeout after each
  round of 3, late acknowledgement, §12, and a failure is decided one root
  timeout after its timeout: 6 root timeouts and 3 retry delays at most,
  64, 128 then 256 slots, 37 s at SF7, 67 s at SF8) or the silence limit,
  whichever comes last: the silence limit at every SF; then the next
  selection, at the latest the root's next beacon (0.55 period): 3.05
  presence periods, above "switch, idle", which counts no selection
  delay. Root timeout: its acknowledgement batching delay (§16) + one
  acknowledgement frame + 6 slots: 2.2 s at SF7, 7.5 s at SF9. Slower than
  a drop after 3 attempts would be (4 root timeouts: 9 s at SF7, 30 s at
  SF9), but a root child does not detach, its subtree following, after
  frames lost to collisions at the root, nor after its ETX to the root
  climbs above 4 while the root's batches collide at it but the root still
  answers within the silence limit (hidden terminals), the root being
  its only candidate under L (TLA+ `DODAG`, Exhaust = "keeproot", Elig =
  "reach"). Before reachability (ETX ≤ 4), 13 failed samples from a full
  window: 331 s at SF8.
- **Left with traffic, last candidate relay**: a relay preferred parent
  that is the node's last candidate is kept the same way (§12): left once
  its link is unreachable, or at the silence limit if it is not heard at
  all. From its last acknowledgement: the decision of the 4th failed
  sample (at its timeout: 3 attempts, then a fresh one after the keep, 4
  relay timeouts and 3 retry delays, 64, 128 then 256 slots, 26 s at SF7,
  47 s at SF8) or the silence limit, whichever comes last: the silence
  limit at every SF; then the next selection, at the latest the relay's
  next presence (1.1 period): 3.6 presence periods, then the detach and
  rejoin (no other candidate). Before (a drop after 3 attempts, as
  "switch with traffic, parent relay"), the node detached after mere
  collisions at the relay (hidden terminals: the 30-node star)
  (TLA+ `DODAG`, Exhaust = "keepboth", Elig = "reachall"). A node with
  presence reports only probes the relay once per period: 4 failed
  presences, the last one decided 1.1 period and a relay timeout after its
  frame (§7 bundling), and a silence limit, 5.5 periods and a relay
  timeout at most, then the selection.
- **Switch, idle**: no frame from the preferred parent for 2.5 presence
  periods, the silence limit (a parent sends at least its own presence
  report each period, the root its beacon each half period).
- **Left idle, dead uplink to the root**: a root child without class 1
  traffic whose frames no longer reach the root, which it still hears:
  its presences are the probes (presence probe, §9 link estimation). From
  the death of the link: the 4th presence after it (at most 4.4 periods,
  one per period jittered), its failure decided 0.55 period and a root
  timeout after its frame (the silence limit since the last
  acknowledgement has passed by then), then the next selection at the
  root's next beacon (0.55 period): 5.5 periods and a root timeout at
  most, about 4 periods typically, then the detach and rejoin (or a
  switch to another candidate). Longer than the root's silent-node
  threshold (4.5 periods, §16): in the worst phase the root reports the
  node silent shortly before it reappears through its new parent; the
  node is indeed unheard by the root meanwhile. Before the presence
  probe, the node was never left (no sample of the link). A presence sent
  at once after a failed sample would bring it to about 4 periods, at
  the cost of one more presence per failure (on a live link too); not
  adopted, the probe costs no frame of the node.
- **Detach + rejoin**, after the detection above: poison within Imin, hold
  2 Imin, then the answer window of the solicitation, Imin + 8 slots, when
  a feasible neighbour answers it (the table). Otherwise the node rejoins
  at the first feasible frame heard afterwards: a neighbour at the node's
  root sequence and not below L becomes feasible with its next newer
  sequence, up to about one presence period later (1.1 with jitter). A
  rejoin through a parent at the node's sequence leaves it ungrounded
  until that parent's next newer sequence, up to about one presence
  period: routing is repaired within the table's time, held messages
  (§12) leave at most about one presence period after it (root sequence
  and grounding, above).
- **Global repair wave**: one Imin per hop over 8 hops when no frame of a
  hop's exchange is lost (the table). A rank change reaches the children
  within one Imin. Losses are not rare, and the protocol causes most of
  them (seed runs of the host scenarios): a parent sends its presence at once after
  adopting (its preferred parent is selected again), so its child is
  behind before the parent's advertisement arrives and solicits; the
  solicitation also resets the child's own children, still in the old
  version, whose answers fall in the window of the parent's advertisement
  ([Imin/2, Imin) of both resets) and collide with it at the child (parent
  and grandchild are hidden terminals): about 2 × ToA(24 B) / (Imin/2) ≈ 15 %
  per hop whose node has children, at every SF (Imin is in slots). The
  child, behind, solicits with backoff. A round of the exchange (the
  parent's advertisement after adopting, then each solicitation of the
  child and its answers) **fails** when a frame of it is lost (the
  parent's advertisement or an answer at the child, the child's
  solicitation at the parent), or when every newer neighbour that would
  advertise or answer suppressed it (Trickle: each heard 2 advertisements
  of the new version from neighbours hidden from the child; a solicitation
  arriving while its first decision is pending restarts nothing). Each
  failed round costs at most the next backoff gap (Imin, then doubling),
  so that a hop with f failed rounds takes at most **(2^(f+1) − 1) Imin**
  and the channel access (Imin and the access when none fails), without
  detach. Suppression can fail several rounds in a row with no frame
  lost: the bound counts failed rounds, not lost frames. Measured on the SF7 line root — A — B — C
  — D (host scenario, 400 seeds): advertisement lost at the child in 14.5 %
  of the hops whose node has a child (B, C), 0.5 % of the others; per hop
  median 0.8 Imin, 1.5 to 5.8 Imin after such a loss; wave of 4 hops median
  3.3 Imin, 90th percentile 4.6 Imin, maximum 8.7 Imin, above 4 Imin in 24 %
  of the waves. Over 8 hops (6 relays with children) about 60 % of the
  waves would meet at least one such loss: the table's 8 Imin is a typical
  figure, not a bound. The children's answers are of no use to the node
  behind (its own version): a solicitation of finite rank (only a node
  behind sends one) answered by newer neighbours only would remove this
  collision. Measured at 30 nodes (SF8, the large-network topologies of
  the host simulator, 40 to 200 seeds each, with traffic): the collision
  costs 0.5 % (`course`) to 4.5 % (`grid`) of the hops; per hop median
  0.7–0.9 Imin; wave median 2.4 Imin on `course` (depth 3), 7.6 Imin on
  `grid` (depth 9), at most 30 Imin (89 s) outside the overloaded star,
  below 4 presence periods. With newer neighbours only answering, the
  collision disappears but the 90th percentile of the wave gains 0.1 to
  1.9 Imin and the median nothing: not adopted, the collision is
  accepted. Slow hops come mostly from Trickle suppression (rounds failed
  with no frame lost: a parent that heard 2 advertisements of the new
  version from its own neighbours sends none, while the node behind is
  hidden from them) and, in these measurements, from detaches at
  adoption, which the adoption condition (DODAG version above) has since
  removed: a node that would have detached now waits behind for its
  parent's advertisement. Re-measured with that condition (100 seeds
  each): wave median 4.0 Imin on `geometric`, 7.7 on `grid`, 90th
  percentile 6.4 and 9.7, maximum 15.1 and 12.4 Imin (17.5 before on
  `grid`). The advertisement after adopting a version,
  never suppressed, was tried and not adopted: on `geometric` it brought
  the wave's 90th percentile from 5.7 to 4.7 Imin and its maximum from
  15.1 to 7.7 Imin (50 seeds), nothing on `grid`; but every node adopting
  from one advertisement then sends one within Imin / 2 (29 in the 30-node
  star, twice what the channel carries then), the wave gained nothing in
  the stars, and in the hidden-root star (48 runs) the relay lost its
  root link after the overload in 3 runs, never without the change (the
  root's beacons and acknowledgements colliding at the relay with the
  leaves' frames), cause not traced.

Findings:

1. **With traffic, local repair takes seconds** through a relay at SF7–9
   (at most 12–38 s, retry delays included). The node switches to the next
   parent of its set without any exchange. Next to the root, the root is
   kept while heard and eligible: a failed link to it is left within 92 s
   at SF7–8, 183 s at SF9, about one silence limit after the root's last
   acknowledgement (unreachability, or the silence limit if the root is
   not heard). A relay that is the node's last candidate is kept the same
   way: left within 108 s at SF7–8, 216 s at SF9, then the detach.
2. **Idle, local repair is bounded by the silence limit**, 2.5 presence
   periods (75 s at SF7–8, 150 s at SF9), and costs no airtime, when the
   parent falls silent; a dead uplink to a parent still heard is left
   after 4 failed presence samples (5.5 periods at most from the root,
   167 s at SF7, 337 s at SF9; 5.5 periods, a relay timeout and a
   selection from a relay),
   the root's acknowledgements of its children's presence riding in its
   beacons. The children
   of a failed relay re-attach and send their presence before the root
   declares them silent, so that the root reports the relay alone (§16):
   the root hears nothing from a child for at most 1.1 + 2.5 periods plus the
   report delay after its parent change (TLA+ `KMiss`: no false alarm from a
   root threshold of 3.7 periods with a report within 1/20 period), against
   a root threshold of 4.5 periods (`K_MISS` = 4, §16): the
   presence after the change has less than 0.9 period to reach the root.
   Without frame loss only: in the worst phase, losing that presence too
   still raises a short false alarm.
3. **Every repair is shorter than the silence detection** (§16) at every SF,
   but an idle dead uplink (4 failed presences: up to 5.5 periods from
   the root); at SF7–9 the others fit the detection targets (135 s at
   SF7–8, 270 s at SF9, §15).
4. **Control traffic stays bounded**: about 10 advertisements per
   neighbourhood per reset, about 15 % of the channel during the first Imin /
   2 only; at one global repair every 4 presence periods (the maximum rate), at
   most 17 s/h per node, 5 % of its budget (priority 2, §6).

### Broadcast

- Modes 4 and 5 (§11) are flooded: every node relays each new broadcast
  once. Duplicates are recognised by (origin, port, sequence), the root's
  broadcasts by (port, sequence); entries are kept for at least one presence
  period.
- The relay delay depends on the SNR of the received copy: the weaker the
  signal, the shorter the delay, within [0, 8 slots], so the farthest nodes
  relay first (Meshtastic); a node cancels its relay when it has heard 2
  relays of the same broadcast meanwhile (k = 2, as Trickle).
- Cost: at most one frame per node per broadcast. Broadcasts are rare (SILy:
  mode changes) and class 0; applications confirm delivery themselves (§12).

## 10. Downward and P2P routing: storing vs non-storing

Upward routing is the same in both modes: each node forwards towards its
preferred parent in the DODAG, falling back on the other parents of its set
(§1). The modes (RPL "mode of operation") differ in how a message travels
**down**: root → node,
and the second half of a node → node (P2P) message.

- **Storing** (RPL MOP 2): every node keeps a table "destination in my
  subtree → child". Instead of RPL's DAO messages, the table can be learned at
  no airtime cost by noting the origin of the upward messages a node forwards
  (every node sends a presence report at least once per presence period). A
  P2P message goes up until a node has the destination in its subtree, then
  down.
- **Non-storing** (RPL MOP 1): only the root knows the routes, from the
  parent set carried in each presence report (the DAO equivalent) and the
  links of the topology reports: it routes on the graph, not only on the
  DODAG. Root → node messages
  carry a **source route**; a P2P message goes up to the root, which re-emits
  it with a source route.
- **Both**: direct delivery when the destination is a neighbour; class 1
  hop-by-hop delivery; an error goes back towards the root (and the sender)
  when a hop of a source route fails; the error of an upward message stays
  with the relay that failed it, told directly to a neighbour origin (§12).

| Criterion | Storing | Non-storing |
|---|---|---|
| Control airtime | none, if tables are learned from forwarded upward messages (an RPL-style DAO would add traffic) | none: the presence report carries the parent set, needed for the map anyway |
| Downward header | destination only | + source route: 1 B + 2 B per intermediate hop (depth 3: +5 B, depth 8: +15 B). Class 2 NACK at depth 3: 72 → 82 ms at SF7, 1.81 → 1.97 s at SF12. 30 lazy cumulative acks per round: 330 → 450 B |
| P2P path | up to the common ancestor, then down: short within a branch | always through the root: depth(A) + depth(B) hops, crossing twice the area around the root, which bounds the network capacity (§16) |
| Memory | each node: a table of its subtree (≤ 64 entries, a few KB in MicroPython; negligible on a 2 MB heap) | root only (graph of ≤ 64 nodes) |
| Consistency during repair | distributed: after a parent change, the common ancestor of the old and new paths updates on the first upward message through the new path; stale entries on the old branch expire; downward messages sent meanwhile are lost (class 1/2 retries) | single source of truth: the root updates on one report; a source route through a stale but still audible link keeps working; a dead hop returns an error and the root reroutes on another path of the graph |
| Supervision, explainability | the root learns the graph from presence and topology reports anyway, but the path actually used depends on distributed tables that can transiently differ from the root's view | the root knows and chooses every downward path: traceroute and "why this path" are direct (MP20, MP21) |
| Root outage | P2P inside a subtree keeps working while routes hold | no downward traffic and no P2P at all |
| Testability | consistency needs multi-node simulation | route computation is a pure function of the root's graph (unit tests); forwarding is stateless |
| Implementation | per-node tables with expiry, up/down decision at every hop | source-route header (built at the root, consumed hop by hop), graph at the root |
| Evolution | — | **optimised P2P**: the root knows every reported link (the graph, not only the DODAG) and can return an optimised source route A → B that A caches and uses directly (cf. P2P-RPL RFC 6997, Meshtastic/MeshCore path learning) |

Impacts:

- **SILy**: downward traffic is small (class 2 NACKs and lazy cumulative acks,
  supervision queries; mode changes are broadcast); P2P has no v1 use beyond
  diagnostics. The source-route overhead is marginal; the root detour does not
  matter.
- **Generic mesh**: P2P-heavy uses (e.g. sensor → actuator in the same area)
  would pay the root detour in non-storing mode until optimised P2P exists,
  and lose P2P entirely during a root outage.
- **Robustness**: non-storing has one place where routes are decided, so
  fewer distributed transient states to get wrong; storing survives a root
  outage better, which matters little to SILy (no root, no punches to MeOS).

**Decision: non-storing in v1** (single source of truth,
supervision and explainability, testability), with direct delivery to
neighbours; **optimised P2P is a planned evolution**. The message format keeps
the routing header optional (flag), so that optimised P2P routes or a storing
mode can be added later without a format change. Revisit if P2P traffic
becomes significant.

### Route computation at the root

- **Graph**: nodes from presence and node-information reports; directed
  links with their inbound delivery ratio and margin from topology reports
  (each node reports the links towards itself); preferred-parent edges from
  presence reports.
- **Default route** to a node: the reverse of its chain of preferred
  parents. Upward traffic is using it, so it is validated.
- **Alternative route**, when a link of the default route is marked failed:
  lowest cost path on the graph, link cost 8 × ETX as in §9 (ETX from both
  directions when both ends report the link, symmetric otherwise), eligible
  links only (margin, §9), at most 8 hops (7 intermediate hops in the routing
  header, MP13).
- **Failure**: a relay that cannot forward a source-routed message sends an
  **error** (port 4, §11) to the root. The root marks the link failed until a
  later report shows it again, then computes an alternative route and sends
  class 1 and 2 messages again (§12). A
  destination absent from the graph, beyond 8 hops or without any route is an
  explicit failure to the application (MP5); if it persists after rerouting,
  the root issues a global repair (§9).
- Route computation is a pure function of the root's graph: unit tests on
  the host (MP23).

## 11. Addressing and frame format

Security fields are specified in §14. Integers are little-endian (as the SIPy punch and MeOS records); sequence numbers and the
DODAG version use serial-number arithmetic (RFC 1982).

### Addresses

- 16-bit addresses. **0x0000 is the root**, whichever board holds the role;
  **0xFFFF** means all neighbours (link destination) or all nodes
  (broadcast). A node's address is the low 16 bits of its MAC (0x0000 and
  0xFFFF remapped), as LoRaMesher did in SILy-Arduino, overridable by
  configuration.
- The root's address and configured addresses belong to roles, not to
  boards: 0x0000 goes to whichever board holds the root's role, and a
  configured address (SILy: set by role in each board's configuration)
  goes to the board that takes the role. A replacement board thus takes
  an address another board used, with its own frame counter; the
  counter-behind notice brings it above the previous holder's counters at
  its neighbours (§14).
- Collisions: about 0.7 % probability for 30 boards. The root detects them
  from the node-information message (full MAC) and reports them, as well as a
  second root (frames from 0x0000 that are not its own) (MP22). Uniqueness
  also matters to security: the AEAD nonce is built from the sender address
  and frame counter (§14).

### Frame

One LoRa packet, at most 255 B: **cleartext header** (authenticated as
associated data, §14), **encrypted payload** made of messages, **tag**.
Overhead: 9 B header + 4 B tag = **13 B**.

| Bytes | Field | Notes |
|---|---|---|
| 0 | versions | bits 7–6 protocol version (0 reserved, never valid; 1 this version; 2 next incompatible version; 3 escape: an extended version byte follows byte 0, for later versions, since four values could prove limiting and the escape costs nothing until needed; values not supported are rejected and counted, MP25); bit 5 key epoch (alternates at each key change, lets old and new keys coexist during the change, §14); bits 4–1 DODAG version (root-issued, incremented on global repair and parameter change, §9; serial arithmetic on 4 bits); bit 0 floating: the sender is ungrounded (§9, root sequence and grounding) |
| 1–2 | link destination | next hop, or 0xFFFF (every neighbour) |
| 3–4 | link source | sender |
| 5–7 | frame counter | 24 bits, strictly increasing per sender for the board's whole life, never reset, even across key changes (it may jump forward on a counter-behind notice, §14): persisted in NVS by blocks of 256 (§14); 2^24 frames last about 20 years of SILy use. Part of the AEAD nonce and replay check (§14); gaps give neighbours the delivery ratio (link estimation); identifies the frame for class 1 acknowledgements |
| 8 | rank | sender's rank (§9: 8 per hop of ETX 1); 0 = root, 255 = no route or poisoned |
| 9… | messages | encrypted |
| last 4 | tag | AES-128-CCM, 32 bits (MIC-32 as LoRaWAN and IEEE 802.15.4; forging requires online attempts at radio speed, about 2^31 frames on average, years of continuous emission, and shows in authentication-failure counters, MP22; §14) |

Every frame thus advertises its sender's routing state (DODAG version, rank,
floating flag):
the content of an RPL DIO travels in every frame for free; Trickle (§9) only
governs frames sent for advertisement alone. Frames are rebuilt at each hop:
a relay decrypts, keeps or forwards each message, and repacks the messages
bound to the same next hop (§7).

Rejected for the counter: transmitting 16 bits and reconstructing the high
part (LoRaWAN FCnt) — a neighbour hearing a node for the first time, or after
a long gap, cannot know the high part, which needs a resynchronisation
mechanism.

### Message

| Field | Size | Presence |
|---|---|---|
| control | 1 B | always: bits 7–5 addressing mode; bits 4–3 class; bit 2 routing header present; bit 1 bundle (count follows); bit 0 **last** (length omitted: the message extends to the tag) |
| port | 1 B | always: 0–15 mesh, 16–127 applications at high priority, 128–255 applications at low priority (priority, §6) |
| length | 1 B | unless *last* without bundle: payload length of one element |
| count | 1 B | bundle only: number of elements |
| then, per element: | | |
| addresses | 0, 2 or 4 B | by addressing mode; P2P: origin, then destination |
| sequence | 2 B | classes 1 and 2, and broadcasts |
| routing header | 1 + 2n B | flag set: count n, then the remaining intermediate hops of a source route; each hop checks that the first entry is its own, removes it and sends to the next one (to the destination when n = 0) |
| payload | length | opaque to the mesh for application ports |

Addressing modes:

| Mode | Addresses | Use |
|---|---|---|
| 0 link-local | none | concerns the link destination(s) only: acknowledgements, routing information |
| 1 upward | origin | to the root, implicit (MP8) |
| 2 downward | destination | from the root, implicit; source-routed (§10) |
| 3 P2P | origin, destination | up to the root, then source-routed down (§10); direct to a neighbour |
| 4 broadcast | origin | from a node to every node |
| 5 root broadcast | none | from the root to every node |
| 6 upward, first hop | none | to the root, origin = link source (the node's own message on its first hop); the first relay rewrites it in mode 1 |
| 7 | | reserved |

- **Bundle**: consecutive messages with the same control, port and length
  share one header (count > 1). It is how a relay forwards 30 presence reports
  or 17 punches from different origins in one frame at little cost
  (SCHC-like); single messages do without the count byte.
- **First-hop compression** (mode 6, *last* bit): the most frequent frames on
  the channel are each node's own single message to its parent (29 of 30
  presence frames per period); they carry neither origin nor length, and the
  presence report no parent (§ mesh ports). The relay restores the fields when
  it forwards, since it knows them (the origin is the link source, the parent
  is itself). A node's own presence always goes in mode 6, carrying its root
  sequence (§9), even in a frame with a bundle of forwarded reports: control,
  port, length and 3 B, as many bytes as its record in the bundle would take.
- **Decoding rules**: a bundle carries a count of at least 2; a
  bundle with *last* must end exactly at the tag; the final message need not
  carry *last* if it ends at the tag; a routing header is valid in modes 2
  and 3 only, with n ≤ 7 (§10, MP13); the escape version (3) is rejected
  until an extended version is defined; any malformed frame is dropped and
  counted, never partially processed.
- **Sequence**: 16 bits per flow (origin, destination, port): the class 2
  sequence number (the application no longer numbers its messages, the
  mesh does), the identity used by class 1 passive acknowledgement, and the
  duplicate filter of broadcasts. 8 bits were rejected: they need a window of
  at most 127 outstanding messages, fragile during partitions.
- **Class** 3 is reserved. Relays read control, length, addresses, sequence
  and routing header, never an application payload (MP2).
- **Maximum application payload**: 255 − 13 (frame) − 23 (P2P message, last,
  class 2, routing header of 7 hops) = 219 B; **200 B announced** (MP6).

### Mesh ports

| Port | Message | Mode, class | Payload |
|---|---|---|---|
| 1 | presence | upward (mode 6 on the first hop, 1 when forwarded), 0 | preferred parent 2 B (mode 1 only; in mode 6 it is the link destination); root sequence 1 B (mode 6 only: the sequence the sender holds, §9; dropped when forwarded); flags 1 B (bit 0 first report since boot, bit 1 queue overflow since last report, bit 2 duty-cycle use above 80 % since last report (seen at every transmission, kept until a presence goes on air: presence itself is refused above 80 %), bit 3 class 2 tails follow, bit 4 rank errors since last report (§9), bit 5 address conflict, bit 6 authentication failures since last report (§13), bit 7 next key loaded (§14)); if bit 3: tail count 1 B, then per idle flow not yet acknowledged: port 1 B, oldest unacknowledged sequence 2 B, last sequence 2 B (§12); application extension: the remaining bytes, opaque (length set by configuration; SILy: 1 B, bits 5–0 battery voltage, 3.00–4.26 V in 20 mV steps, bits 7–6 operating mode in §17's order) |
| 2 | topology | upward (6 / 1), 0 | count 1 B; per neighbour: address 2 B, margin 1 B (signed dB, saturated, §5), quality 1 B (bit 7 parent-set member, bits 6–0 delivery ratio 0–100 %); parent set first, then best other links; 6 entries by default |
| 3 | acknowledgement | link-local, 0 | per acknowledged frame: link source 2 B, frame counter low 16 bits 2 B |
| 4 | error | upward (6 / 1) for a failure on a source route (§10), or link-local (0) to its origin when a neighbour (§12), 1 | reason 1 B (1 next hop unreachable, 2 next hop not a neighbour, 3 no route, 4 queue full, 5 duty-cycle budget, 6 route beyond 8 hops); next hop 2 B; failed message: origin 2 B, destination 2 B, port 1 B, sequence 2 B (§10, §12; the root forwards it to the origin) |
| 5 | node information | upward (6 / 1), 0 | full MAC 6 B, protocol version 1 B, firmware version 2 B, name (remaining bytes, UTF-8, ≤ 16 B) |
| 6 | echo | any, 0 | kind 1 B (0 request, 1 response); identifier 2 B; hop count out 1 B; hop count back 1 B; padding (optional) (§13) |
| 7 | traceroute | any, 0 | kind 1 B (0 request, 1 response, bit 7 truncated); identifier 2 B; then per hop, out and back: address 2 B, margin of the received frame 1 B (signed dB), link cost 1 B (8 × ETX); 16 entries at most (§13) |
| 8 | management query / response | any, 1 | query: request identifier 1 B, object 1 B (0 counters, 1 neighbours, 2 routing state and parent set, 3 queues and duty cycle, 4 route-change log, 5 node information), offset 1 B; response: request identifier 1 B, object 1 B, offset 1 B, flags 1 B (bit 0 more follows), TLV entries ≤ 200 B (§13) |
| 9 | DODAG information | link-local, 0 | empty: solicitation; otherwise flags 1 B, presence period 2 B, topology period 2 B, Imin 1 B, maximum rank increase 1 B, regional profile identifier 1 B, root sequence 1 B (§9) |
| 10 | class 2 control | reverse direction of the flow, 0 | kind 1 B, flow port 1 B, then: kind 0 acknowledgement / NACK (receiver → sender): cumulative point 2 B, then missing ranges (first 2 B, count 1 B), none for a pure acknowledgement; kind 1 tail (sender → receiver other than the root): oldest unacknowledged 2 B, last 2 B; kind 2 gone (sender → receiver): first 2 B, count 1 B (§12) |
| 11 | counter-behind notice | link-local, 0 | baseline X 3 B: the highest counter the sender accepted from the link destination's address; echo E 3 B: the lowest counter it rejected as a replay from that address since its last notice to it (§14). A longer payload is reserved for an extended counter (§18): a receiver reads the first 6 B |
| 0, 12–15 | reserved | | |

The presence report carries only the preferred parent: the root routes
downward along preferred parents and takes alternatives from the parent-set
bits of the topology reports (§10). The application extension of presence
lets an application piggyback a few opaque bytes on the periodic report
instead of sending its own periodic message (SILy: battery and operating
mode); the mesh neither reads nor interprets them. Node information (port 5)
goes with the first topology report and then with every 8th.

### Sizes (SILy cases)

| Frame | Bytes |
|---|---|
| presence of a node to its parent (mode 6, last) | 13 + 2 + 3 = 18 |
| 30 presence reports of a relay (its own in mode 6, 29 bundled) | 13 + 6 + 4 + 29 × 6 = 197 |
| topology of a node, 6 neighbours (mode 6, last) | 13 + 2 + 25 = 40 |
| punch of a node, class 2 (mode 6, last; 10-byte SIPy punch) | 13 + 2 + 2 + 10 = 27 |
| 17 punches bundled by a relay | 13 + 4 + 17 × 14 = 255 |
| root acknowledgement, one entry | 13 + 2 + 4 = 19 |
| class 2 NACK, downward, depth 3 (last) | 13 + 2 + 2 + 5 + payload |

### Example: presence of node 0x3F2A to its parent 0x1B07 (18 B)

| Bytes | Value | Field |
|---|---|---|
| 0 | 0x40 + 2 × DODAG version | versions: protocol 1, key epoch 0, DODAG version in bits 4–1, not floating |
| 1–2 | 07 1B | link destination = parent |
| 3–4 | 2A 3F | link source = origin |
| 5–7 | … | frame counter |
| 8 | … | rank |
| 9 | 0xC1 | control: mode 6, class 0, last |
| 10 | 0x01 | port: presence |
| 11 | … | root sequence |
| 12 | 0x00 | presence flags |
| 13 | … | SILy extension (bits 5–0 battery, bits 7–6 mode) |
| 14–17 | … | tag |

### Compaction

Against the first draft of this section (header 11 B, tag 8 B): DODAG version
and protocol version packed into one byte, security level replaced by a
key-epoch bit (A1); 24-bit counter (A2); implicit length of the last message
(A3); first-hop compression (A4); 4-byte tag (A5, confirmed in
§14). A presence frame shrinks from 28 to 17 B (18 B with the root sequence
since), a single-punch frame from 36
to 27 B. Option A6 (LoRa payload CRC off, relying on the tag as LoRaWAN
downlinks do; saves 16 bits on air, i.e. 10–30 % of a small frame) is kept
open until the corruption rate is measured (§18).

## 12. Service classes

Choices: class 2 runs over class 1 at every hop (local retries fix most
losses within seconds); a class 2 message is kept until acknowledged (no
default timeout: nothing is lost silently); a receiver without state
resynchronises from the sender's tail [oldest unacknowledged, last] (nothing
is written to flash on reception); sender sequences persist by blocks, and
sequences lost at a sender reboot are declared *gone*. Figures come from section F of
`mesh_budget.py`.

### Common rules

- The application chooses the class of each message (MP4). Classes 1 and 2
  carry a 16-bit sequence per flow (origin, destination, port) (§11).
- No class guarantees order: messages are delivered as they arrive.
- **Explicit failures** (MP5), reported to the application with the message
  identity and a reason:
  - at submission: payload too long (MP6), transmit queue full, class 2 send
    window full, class 1 or 2 requested for a broadcast;
  - later: class 1 or 2 error received from the network (port 4, reasons in
    §11); class 2 per-flow timeout, if the application set one; on the
    receiving side, messages declared *gone* by their sender.
- **Transparency** (MP3): applications address nodes or the root, never
  routes; a topology change shows only as delay, or as one of the failures
  above.

### Class 0 — datagram

- Sent once per hop: no acknowledgement, no retry, no error message (losses
  are counted locally, §13).
- **Replace by newer** (optional, per port): a queued class 0 message is
  replaced by a newer one with the same origin and port. The mesh's own
  presence and topology reports use it; a forwarded presence held for a
  bundle, or that came in the same frame, is kept, the newer one queued
  beside it (§7 bundling).
- Broadcasts are class 0 in v1 (§9); class 1 or 2 broadcasts are refused.
  Applications confirm themselves when they need to (SILy: each node confirms
  its mode in the presence application extension, and the Gateway
  repeats the broadcast until every node has confirmed).

### Class 1 — hop by hop

- Every hop keeps the message until the next hop acknowledges it, with up to
  **3 attempts** per next hop. Timeout (§9): time on air of a 255-byte frame
  + 6 slots; when the next hop is the root, the root's acknowledgement
  batching delay is added (§16).
- **Retry delay**: after a timeout the retry waits a random delay, uniform
  in [0, w), drawn once per frame so that its messages are retried
  together. Two senders hidden from each other whose frames collided at
  their common next hop time out together: retried at the timeout, they
  would collide again at every attempt (host simulator, before the delay:
  about 70 % of such retries collided again, mostly with the same partner,
  against a third of all frames). The delay moves the retry only: timeouts
  and failure decisions stay anchored on the end of the frame.
- **Retry backoff**: w is 32 slots doubled per frame of the node timed out
  since its last acknowledgement (any next hop), that one included, at
  most 3 times: 64, 128, then 256 slots (3.3, 6.7, 13.3 s at SF7; 6.0,
  11.9, 23.8 s at SF8; 10.6, 21.1, 42.2 s at SF9). Any acknowledgement of
  one of its frames (explicit, passive, or late from the root) resets the
  count. Binary exponential backoff, as 802.11 and 802.15.4, against
  congestion collapse: with a fixed range, sustained collisions between
  hidden terminals kept the channel at a relay about 90 % busy, retries a
  third of the air time, never slowing down (30-node star of the host
  simulator). The cap keeps every delay below one presence period (256
  slots: 13 s at SF7, 24 s at SF8, 42 s at SF9, 84 s at SF10, 169 s at
  SF11, 338 s at SF12; a fourth doubling would exceed it from SF8, 48 s
  against 30 s), so that the holding of 2 periods (MP15) and the silence
  limits keep their meaning. A base of 32 slots rather than one scaled to
  the timeout: the relay timeout (1.8 frames of 255 B) spreads two retries
  too little, and on 30-node networks of the host simulator the scaled
  range gave more retries and detaches. Cost: a failed link is left later
  (§9 repair table), and a lost message takes longer to recover (class 2
  NACK delay below).
- **Passive acknowledgement**: the sender overhears the next hop forwarding
  the message (identified by origin, destination, port and sequence).
- **Explicit acknowledgement** (port 3, link-local), sent by:
  - the final destination: the root batches up to 8 entries per frame (§16),
    any other node acknowledges at once;
  - the root, for a frame of a root child carrying the child's own
    presence and no class 1/2 message (presence probe, §9; a relaying
    root child's at once, below): a lazy entry, kept apart from the
    batch, which starts no batching delay; it goes
    with the next batch or in the next beacon's frame (messages of 8
    entries; at most 24 waiting). The batch keeps its own frame and
    timing: merged into the beacon, it would have removed root frames
    that a root child under hidden terminals hears as the root's presence
    (host simulator, the overloaded 64-node star: more silence-limit
    detaches of the relay);
  - the root, **at once**, for a relaying root child's presence probe and
    its retransmissions (a duplicate): **immediate reply** (§8 reply
    window). The entry leaves with the batch and lazy entries waiting, up
    to 8 in all, in a frame the root sends before its other traffic,
    within the window that the child and the child's children keep clear;
    the entries left keep their rule. The child's first copies are
    batched;
  - a relay that accepted the message but will not forward it within half a
    timeout (message held during repair, duty-cycle budget, queue);
  - a node that receives a duplicate (the sender missed the acknowledgement).
  One entry (link source, low 16 bits of the frame counter) acknowledges
  every class 1 and 2 message of the frame. Each frame is one sample of the
  next hop's acknowledgement window, whatever its messages; towards the
  root, at most one failed sample per batching delay, one lost batch being
  one loss (§9).
- **Late root acknowledgement**: under load the root's medium access can
  delay its batched acknowledgement beyond the timeout. Towards the root
  the retry still goes after the timeout (and its delay), but the sender
  keeps the frame counters of the message's last 3 transmissions: an
  acknowledgement of any of them removes the message, whether it waits for
  an acknowledgement, is queued for its retry or is held. A frame's failed
  sample is decided one root timeout after its timeout, and an
  acknowledgement of that frame arriving before makes it a success
  instead; after the last attempt the sender waits one more root timeout
  before the upward failure below. Ignored, late acknowledgements would
  fail samples although no frame was lost and, with a drop of the root
  after three attempts, drop it (TLA+ `DODAG_line_lateignore_drop`;
  accepted: `DODAG_*_lateack_*`).
- **Duplicate cache** on every node: (origin, destination, port, sequence),
  128 entries, each kept for at least 2 presence periods; at the root,
  where every upward message ends, 256 entries kept 6 periods. At the
  destination the window **slides**: a duplicate dropped there refreshes
  its entry, so the window runs from the last copy received, not from the
  first. A duplicate is always acknowledged. **Custody**: the final destination drops it; any
  other node drops it only while it still holds a copy (queued, waiting for
  an acknowledgement, or held during repair) and otherwise takes it again
  as a new arrival (forwarded, or held), counted. A message that comes back
  through a transient loop to a relay that has handed it over is thus never
  dropped without a copy left (MP5; TLA+ `DODAG`). A copy waiting for the
  acknowledgement of the node the duplicate comes from does not count:
  that node took it, and its acknowledgement may still arrive. Cost: after
  a lost acknowledgement, the retransmission reaching a relay that has
  already forwarded the message travels the rest of the path once more;
  the destination filters it. A copy so taken again that its holder fails
  (end of a holding) after another copy was delivered gives its origin a
  false failure (never a silent loss).
- **Duplicates delivered** (class 1): no bound holds on the time between
  two copies of a message reaching its destination. When the
  destination's acknowledgements are lost on the last hop (collisions
  under load), the relay keeps retrying a destination it keeps (the root,
  above): the destination drops each copy within its window and
  acknowledges it again, and those acknowledgements may collide too; a
  copy taken again under custody by the last hop, or sent again by an
  origin that rerouted, comes later still. A copy that arrives more than
  the window after the last copy received is delivered again (MP5
  exception). In the host simulator's large-network suite, with a fixed
  window of 2 periods counted from the first copy, the root delivered
  about 3 % of the class 1 messages twice (rarely three times), from 2.0
  to 6.8 periods after the first copy; the sliding window alone removes
  about two thirds of them, and with the root's 6 periods and 256
  entries none was left in the runs checked. Class 2 (the receiver's bitmap) and the application
  (SILy deduplicates punches on their content) filter what remains. A
  longer window adds no real risk of taking a new message for a copy: a
  node's class 1 sequence starts at a random value at boot and takes
  65536 messages to come back.
- **False failure after a delivery**: a message delivered, the
  acknowledgement of its last frame lost, then the origin's own copy
  held while the origin is ungrounded (§9 grounding) and failed at the
  end of the holding (reason 3, no route). The origin gets a failure for
  a message delivered: a false failure, never a silent loss. In the
  host simulator's overloaded star with a single relay, about half of
  the failures are of this kind.
- **Upward failure**: after 3 attempts a relay parent is dropped (§9) and
  the message goes to the next parent with fresh attempts. **The root is
  kept** while it is a candidate apart from the drop (heard within the
  silence limit, link eligible, of the node's version, within the bound),
  and so is **the preferred parent when it is the node's last candidate**
  (no other candidate: dropping it would detach the node): one root
  timeout after the last attempt towards the root (late acknowledgement,
  above), after the last timeout towards a relay, the message gets fresh
  attempts towards it, after a retry delay: these transmissions are the
  probes of the parent's reachability. Only the silence limit or the
  link's ineligibility (its margin, or unreachable: 4 consecutive failed
  samples and a silence limit without acknowledgement of the parent, §9;
  not ETX above 4) removes it. The keep is decided at each exhaustion,
  never remembered: a candidate heard since (a dropped neighbour heard
  again, a neighbour whose rank fell below L) makes the next exhaustion
  drop the kept relay, unless it takes its place by the switch threshold
  first. Under the test against L the root is a root child's only
  candidate, and a relay often a hop-2 node's: a drop would be a detach,
  its subtree following, after mere collisions at the parent (TLA+
  `DODAG_line_drop_rootloss`, `DODAG_line_reachetx_relaydrop`; kept:
  `DODAG_*_keeproot_*`, `DODAG_*_reachall_*`, no silent loss and the root
  never dropped with up to 3 losses in any pattern, left over a dead
  link), and so would the parent link's ETX above 4 after the parent's
  acknowledgements collide at the node (`DODAG_line_etx_detach`,
  `DODAG_line_keepbothetx_detach`; reachability: `DODAG_*_reach_*`,
  `DODAG_*_reachall_*`). Cost: a failed link to such a parent is left
  later, about one silence limit after its last acknowledgement (§9
  repair table).
- **Downward failure** (source route): error to the root (port 4, reason 1 or
  2); the root reroutes (§10) and sends the message again, being its origin
  (or, for P2P, the origin of the downward half).
- **Holding during repair** (MP15): a node without route, or ungrounded
  (detached, or floating: §9, root sequence and grounding), keeps its
  upward class 1 and 2 messages for **2 presence periods counted from the
  loss of grounding** (its detach, or the moment it became ungrounded),
  longer than a detach and rejoin at every SF (§9). Then it fails them:
  the origin of each relayed one is told by an error (reason 3, error of
  an upward message below), the node's own fail to its application.
  After a detach, the queued
  upward class 1/2 messages, those waiting for an acknowledgement
  included, are held; queued class 0 messages are dropped. An ungrounded
  node forwards no upward message: its queued ones are held, a waiting one
  is held at its timeout (no retry, no drop of the parent), one it receives
  is held and acknowledged explicitly. The node's own upward messages (its
  submissions) count their 2 periods from their own hold: they are no
  hand-over, and one submitted late in a hold would otherwise fail at
  once, without a chance to reach the root once the node is grounded
  again; so do all the messages of a node never grounded
  since boot (no loss of grounding to count from; floating, it is no
  candidate parent and receives no hand-over).
- **The hold is not renewed** at a hand-over nor at a rejoin: a message
  received by an ungrounded node is held until that node's deadline, set
  when it lost grounding, before the message arrived; only grounding
  again (a newer root sequence from its preferred parent, §9) ends the
  hold, and the messages leave. A hold restarted at each holder let a
  message handed over inside a rootless structure get a new hold at
  every node and circulate without end, neither delivered nor failed
  (host simulator, 30-node star after its relay died: median 26
  transmissions, up to 75, up to 321 s on air). Bound: a node cut off from
  the root is ungrounded within G of its last advance and grounds again
  only through a parent that is not floating and holds a newer sequence;
  it then takes that sequence, however many increments ahead, so this
  happens at most once per distinct sequence the cut-off part holds
  beyond its oldest, and per hop of that part. Every held message is
  delivered or failed within one G of the last such advance, plus 2
  periods, whatever the number of hand-overs. The Nodes of a dead relay
  (one hop) hold the sequence of its last presence (or DODAG
  information) or, having lost it, of an earlier one, about two
  increments older per presence lost (the root increments twice per
  period, the relay's presence goes once): with at most one of those
  frames lost per Node, two distinct sequences, 2 G + 2 periods; one more
  G per further frame lost.
- **Errors are class 1** (port 4). An error about a message failed on a
  source route goes upward to the root (downward failure above, §10); the
  error of an upward message stays with the relay that failed it (below).
  The root forwards an error about a P2P message to its origin. An error
  it cannot route (no
  downward route to the origin: until downward routing exists, §10, any
  origin that is not its neighbour, direct error below) is dropped and
  counted at once, not held: with no route to wait for, holding it only
  delayed the same outcome and kept it 2 periods in the root's queue. An
  error about an error is never generated, only counted.
- **Error of an upward message** (failed by a relay without route, end of
  holding, reason 3): it never goes upward. It goes to the origin
  directly, link-local (mode 0, link destination the origin), whatever the
  relay's route or grounding, when the origin is heard within the silence
  limit: one hop, no path to the root needed (the **direct error**).
  Otherwise the relay holds it, and re-tests while it holds it: it goes
  direct as soon as the origin is heard, and is dropped and counted at the
  end of its holding (2 presence periods from the failure, the re-test
  done once more then). A direct error's attempts follow the class 1
  rules; once they are exhausted it gets fresh attempts, after a retry
  delay, while the origin is still heard, for at most the holding from
  the first exhaustion; then it is dropped and counted. Why not upward:
  an upward error needs the route whose lack failed the message, so it
  was held in turn and dropped at the end of its own holding, or arrived
  once the route was back, when the message itself would have passed; and
  at the root, without downward routing (§10), an error for an origin that
  is not its neighbour is dropped (above): in simulation no upward error
  of a relay reached its origin (none of the 144 that reached the root in
  15 overloaded 64-node star runs). Why the re-test: a path decided once, at the failure, sent the
  error upward when the origin, a neighbour, was quiet at that instant
  (detached, or its frames lost on a busy channel); the error expired at
  the relay, still without route, after the origin had been heard again
  (a silent loss in the overloaded 64-node star; TLA+
  `DODAG_line_erronce_MP5`, held by `DODAG_line_errlocal_MP5`). The root sends its
  errors (forwarded, or about its own messages) to a neighbour origin
  the same way; once their fresh attempts end, they take the downward
  route as any error of the root, dropped without one (above). Without
  the direct error, an error had to reach the root first: a relay cut off
  from the root by an overload (its uplink's acknowledgements drowned by
  hidden terminals, the 30-node star with a single relay after its
  burst) looks, from where it stands, like a relay
  over a dead uplink; it failed its held messages after the holding and
  its errors expired in turn before the relay could rejoin (the
  reachability of the link it left comes back a silence limit after its
  last failure, longer than the holding): silent losses, although the
  origins were one hop away. Cost: an error to a neighbour origin is a
  frame of its own (one link destination per frame), where upward errors
  share the frames to the parent, and its sender keeps the reply window
  after it, the origin acknowledging at once (§8); it is one hop instead
  of the path to the root and back.
- Class 1 thus delivers the message, or its origin gets an explicit
  failure (MP5), **except** when a relay that already acknowledged the
  message reboots before forwarding it: the message is then lost silently
  (accepted: custody records in RTC memory would cost writes per message
  and still not survive a power loss); and when a relay without route
  fails a held message (end of holding) whose origin is not its
  neighbour, stays unheard by the relay over the error's holding (dead,
  cut off from it, or its frames lost), or does not answer its direct
  error: the error stays with the relay, which knows no downward route,
  and is dropped and counted there, about 4 presence periods after the
  relay lost its route, whether the origin is cut off too or has a route
  through another branch (TLA+ `DODAG_line_errlocal_*`,
  `DODAG_diamond_errlocal_cutrelay`: no silent loss outside this
  exception). Accepted: with no link at all nobody can communicate, not
  even a failure; and in simulation, relays holding other nodes' messages
  on deep lossy topologies were back on a route within 3.4 periods, while
  a relay drowned by hidden terminals for longer (the overloaded
  single-relay star) has its origins among its neighbours. The return
  path of an error to an origin that is not the relay's neighbour is an
  open point of downward routing (§10; candidate: each node keeps the
  neighbour that first handed it each message, and the error goes back
  hop by hop through them); until it exists the failure is explicit at
  the relay (counted), not at the origin. Applications that cannot accept
  these risks use class 2, whose end-to-end recovery covers them.
- A frame holding a refused message is not acknowledged at all (one entry
  per frame): its other, delivered messages may then be retried (duplicates,
  filtered) or reported failed although delivered (a false failure, never a
  silent loss).
- Identity of a link-local class 1 message: (link source, link destination,
  port, sequence).

### Class 2 — end to end

Class 2 is class 1 at every hop, plus recovery between
the **sender** (origin) and the **receiver** (destination). The message is
delivered exactly once to the receiver, unordered. This is SILy's punch
recovery made generic:
hop-by-hop retries fix most losses on the spot, so the end-to-end recovery
only handles the rest (a relay rebooting with messages in its queue, holding
expired, a whole path lost).

- **Sender**:
  - consecutive sequences per flow, persisted by blocks of 64 (as the frame
    counter, §14); at boot it jumps to the next block;
  - a **send window** of 64 unacknowledged messages per flow, kept in a
    buffer; when the window is full, submissions are refused (back-pressure,
    MP5);
  - **no timeout by default**: a message is kept until acknowledged;
    the application may set a timeout per flow, which then reports the
    failure.
- **Receiver**, per flow: a cumulative point C (every sequence ≤ C received or
  declared gone) and a bitmap of the sequences received in (C, C + 64].
  Each new message is delivered at once; duplicates are dropped.
- **NACK**: a received sequence above the highest one so far reveals a gap.
  After the **NACK delay** (3 timeouts towards the root and 2 retry
  delays, 64 then 128 slots: the time a message retried on the last hop
  needs to arrive), the
  receiver sends a NACK with C and the missing ranges (port 10). It repeats
  it every presence period while a gap remains.
- **Tail**: a flow with unacknowledged messages, and none sent since the
  previous presence report, announces its tail [oldest unacknowledged, last].
  Towards the root, the tail rides on the presence report (§11). Towards any
  other destination, it is a port 10 message, once per presence period. The
  tail reveals a lost last message, and resynchronises a receiver that lost
  its state.
- **Lazy cumulative acknowledgement** (port 10, C without ranges): sent when C
  has advanced by 32 since the last acknowledgement, or upon a tail when every
  message up to the tail's last one has arrived. NACKs carry C as well. The
  sender frees every message ≤ C and stops announcing the tail. No message is
  acknowledged individually: an acknowledgement per message would roughly
  double the airtime per hop.
- **Resending**: on a NACK, the sender resends the missing messages from its
  buffer, with their sequence. Sequences it no longer holds (lost at its own
  reboot) are declared **gone** (port 10). The receiver then moves C past
  them and reports the loss to its application: nothing is lost silently on
  either side. An application keeping its own journal may submit those
  messages again (SILy: from the punch journal of each board; the Gateway
  deduplicates punches on their content).
- **Receiver reboot**: the receiver has no state for the flow. The flow's
  next tail gives [oldest, last]; the receiver sets C = oldest − 1 and NACKs
  what it lacks. Messages delivered before the reboot but not yet
  acknowledged may then be delivered a second time. Class 2 is therefore
  exactly-once **except across a receiver reboot**; applications that need
  strict uniqueness deduplicate on content (as SILy does for punches). Nothing is written to
  flash on reception.

Recovery times (worst depth 8, a hop costing at most one class 1 timeout):

| SF | NACK delay (s) | lost message, after the gap is seen (s) | lost last message, from its sending (s) | presence period if every node carried a tail (s) |
|---|---|---|---|---|
| 7 | 16.6 | 28 | 71 | 30 |
| 8 | 30.5 | 51 | 80 | 45 |
| 9 | 54.0 | 90 | 156 | 90 |
| 10 | 105.5 | 174 | 308 | 180 |
| 11 | 216.2 | 359 | 743 | 300 |
| 12 | 422.0 | 693 | 1471 | 600 |

- At SF7–9, a lost message is recovered within 28 to 90 s of the gap being
  seen, and a lost last message within the detection targets (135 s at
  SF7–8, 270 s at SF9, §15).
- **Tails must stay transient.** If every presence report carried one (6 B),
  the presence period at SF9 would rise from 60 to 90 s, and detection from
  270 to 405 s. Hence a tail is only carried by an idle, unacknowledged flow,
  and the receiver acknowledges as soon as the tail shows the flow complete:
  about one tail per flow per burst.

### Queues and resources (MP13)

| Resource | Size (default) | When exceeded |
|---|---|---|
| transmit queue | 64 messages; above 32, 16 per origin (§7); plus 3 entries for the node's own DODAG information and presence | origin over its quota refused as below; local submission refused; forwarded class 0 dropped (lowest priority, oldest first); forwarded class 1/2 not accepted (no acknowledgement, the sender retries or switches parent); presence flag *queue overflow* |
| neighbour table | 64 entries | stalest entry that is not a parent evicted (§9) |
| duplicate cache | 128 entries, 2 presence periods; root: 256 entries, 6 periods (window from the last copy received at the destination) | oldest evicted; a late duplicate may then be forwarded or, at its destination, delivered again in class 1 (MP5 exception); the class 2 receiver drops it |
| class 2 send window | 64 messages per flow, 8 flows per node | submission refused |
| class 2 receiver | 64-sequence bitmap per flow | sequences beyond C + 64 are dropped unacknowledged (the sender's window prevents them) |
| root graph | 64 nodes, depth 8 | new nodes not routed downward; alarm *graph full* (§13) |
| notice backoff (§14 counter-behind notice) | 8 sources | least recently used source evicted (its queued notice with it): its next rejection notifies at once, within the cap of 1 notice per presence period |

Reading of the table: the class 2 send window is the sender's own
buffer, separate from the transmit queue; a class 1/2 message occupies a queue
entry (counted in the size and the quota) only until the next hop
acknowledges it. Only an arriving forwarded class 0 message evicts, and only
a queued class 0 message of the same or lower priority, oldest first; local
and class 1/2 arrivals are refused, never evict.

Three admissions keep the control plane and MP5 working when the queue is
full of held or forwarded messages (a detached or ungrounded relay, §12
holding; a relay under load):

- **Control reserve**: the node's own DODAG information (port 9: one
  advertisement, one solicitation queued at most) and its own presence
  (first hop: one queued at most, replaced by newer) take 3 entries
  beyond the 64 and are never refused for room nor by the quota.
  Otherwise a detached relay whose queue is full of held messages, or
  holds its own errors beyond its quota, cannot queue its poison nor its
  solicitation: it stays detached until the holding of those messages
  expires, then of their errors (the TLA+ `DODAG` model assumes a queue
  that never refuses). In the overloaded 30-node star the relay stayed
  detached 2 to 4 presence periods this way, and its subtree's holdings
  expired meanwhile. Likewise a relay whose queue is full of forwarded
  traffic (held class 1 messages after a reattachment) had its presence
  refused: no probe of the link to its parent (§9 presence probe), no
  sample of it, nothing for the root to acknowledge (a root child), for
  as long as the queue stayed full (in the overloaded 64-node star,
  no presence of the relay for 345 s, over 11 periods, exposing it to a
  false silent-node alarm). The reserve held 2 entries, DODAG information
  only, before.
- **Acknowledgements outside the quota**: the node's own acknowledgements
  (port 3) are not refused by the quota (still by a full queue: their
  number is not bounded). Before this rule, the errors the root could not
  route yet (§10), which it then held (it now drops them, §12), took its
  quota, which refused its acknowledgements to its child: the child then
  left the root as unreachable.
- **An error takes the entry of its message**: the error a relay queues
  for a message it fails (§12 class 1) is admitted whatever its own
  quota: it occupies no more room than the message did. Refused, it was a
  silent loss (MP5): a relay failing its 64 held messages at the end of a
  holding could queue only 16 errors.

With these sizes, a node's mesh state is a few tens of KB of MicroPython
heap (out of 2 MB of PSRAM on the T3S3). Measured on the bench: 31 KB for a
bench node with routing, 73 KB for the imported modules of the bench
application as source (`docs/measurements.md`); the state in a full-size
network remains to be measured (§18).

## 13. Supervision and diagnostics

### Local observability (MP18, MP21)

Every node exposes its mesh state through a local API (SILy: web UI over
WiFi):

- **Neighbours** (§9): delivery ratio in, passive acknowledgement ratio, ETX,
  margin, rank, version, age; the **parent set** with path costs, and the
  reason for the preferred parent (lowest path cost, kept by hysteresis,
  margin as tie-break) (MP21).
- **Routing state**: rank, L, DODAG version, Trickle interval, detached or
  not.
- **Queues**: transmit queue by priority and origin, quota refusals per
  origin (§7), class 2 windows and receivers per flow, held messages.
- **Duty cycle**: use over the window, per priority, refusals.
- **Counters** since boot: frames sent and received per port; drops by cause
  (queue full, origin quota, duty-cycle budget, holding expired, duplicate,
  rank error, loop, version rejected, authentication failure, replay, foreign
  profile); replay-table evictions; class 1 attempts and parent switches;
  class 2 NACKs, resends, gone; channel busy and backoffs; reply windows
  kept for the preferred parent's frames and, at the root, immediate
  replies (§8); counter-behind notices (§14) queued (those on air count
  among the messages sent on port 11), refused by the cap,
  received, and received but not acted upon by reason (counter already
  above X, echo not sent since boot, ceiling, own address heard, jumps per
  boot spent, malformed), and counter jumps.
- **Counter jumps** (§14): each jump is reported to the application as it
  happens (old and new counter, notifier, X, E), for its journal.
- **Own address heard**: the time of the last accepted frame of the
  node's own address whose counter the node did not send since boot,
  another board alive at the address (§14; a replay of the node's own
  frames does not count). It refuses jumps for the silence limit; a
  supervision signal for the application (SILy: the gateway's alarm of a
  second gateway).
- **Route-change log**: the last 32 events with time and cause (attempts
  exhausted, parent silent, better parent, new version, detach, rejoin).
- **Authentication failures and replays per sender address** (MP22, §14).
- **Security state** (§14): fingerprints of the current and next keys, grace
  period, frame counter.

### Remote supervision (MP19)

- **Presence and topology reports** (§11) feed the root's graph (§10), which
  the application displays (SILy: mesh map).
- **Root alarms**: node silent (`K_MISS` = 4 missed presences: no presence
  for 4.5 presence periods, §16); **subtree
  silent** (a relay and its descendants silent together: one alarm, §16);
  address conflict; second root; foreign regional profile; custom profile in
  use (compliance under the operator's responsibility, §4); authentication
  failures (senders never authenticated: wrong key or foreign network; senders
  authenticated before: key switch missed, §14); nodes ready for a key switch;
  asymmetric link; repeated rank errors, and the global repairs
  issued; graph full.
- **Management query** (port 8, class 1, from the root or any node): a
  request names an object (0 counters, 1 neighbour table, 2 routing state and
  parent set, 3 queues and duty cycle, 4 route-change log, 5 node
  information) and an offset; the response returns it as TLV entries of at
  most 200 B, paged by offset. Read-only in v1: network-wide parameters
  change only through the DODAG version (§9).

### Diagnostics (MP20)

- **Echo** (port 6, class 0, any addressing mode): every relay increments the
  hop count of the current leg; the responder returns the identifier, the
  outward hop count and the optional padding (to test a frame size). The
  origin measures the round trip on its own clock (no time synchronisation).
- **Traceroute** (port 7, class 0): every relay, and the destination, append
  an entry (address, margin of the frame received, link cost) on the way out
  and on the way back; at most 16 entries. In non-storing mode, a P2P
  traceroute shows the path through the root (§10).
- Relays may modify these payloads: they belong to mesh ports, and frames are
  decrypted and rebuilt at every hop anyway (§11).

### Misconfiguration (MP22)

- **Wrong key**: neighbours count authentication failures per sender address;
  a presence flag alerts the root, the management query gives the addresses;
  the key fingerprints shown in each board's UI locate the mistyped password
  (§14).
- **Duplicate address**: a node receiving a frame whose link source is its own
  address raises a presence flag; the root also sees two MACs for one address
  in node-information reports (§11). A frame of its own address with a
  counter it did not send since boot is the evidence of another board
  alive at the address (own address heard, above): its jumps are refused
  meanwhile (§14 counter-behind notice).
- **Second root**: a root hearing frames from 0x0000 that it did not send
  (the same evidence) raises an alarm. The root has no presence of its own,
  so its address-conflict flag is never cleared: the alarm and the jump
  refusal rest on the time of the evidence, not on the flag.
- **Foreign regional profile** (§9) and **unknown protocol version** (MP25)
  are counted and reported.
- A **wrong SF** cannot be detected over the radio (§5).

## 14. Security

Choices: one **network key shared** by every board, its limits documented
(the adversaries in scope are outsiders without a board, and
misconfiguration); **4-byte tag**; key change by a **staged switch** over
the air; the next key **distributed** by the root's application, wrapped
under the current key (SILy: over WiFi); replays possible once after a
receiver's **power loss**, a residual risk accepted (bounded effects,
below).

### Threat model (MP17)

- **Assets**, by importance: integrity of messages and routing information
  (a forged punch or route is worse than a lost one); availability;
  confidentiality of payloads (low for SILy: results are published live).
- **In scope**: an eavesdropper; a transmitter without the key (a competitor
  injecting punches, a prankster disturbing the network); a foreign network on
  the same channel; a misconfigured board (wrong password).
- **Out of scope**: jamming (no defence on a single channel; it shows as
  silence and the root reports it, §13); an insider holding a configured
  board or the password (limits below); attacks on the hardware.
- **Reference level** for SILy: SportIdent itself (SI cards and SRR stations
  are not authenticated). SILy must not make cheating easier than with
  SportIdent; the finish readout remains the reference.

Properties obtained:

- **S1** Only key holders inject frames: every frame is authenticated,
  advertisements, solicitations and acknowledgements included; no frame is
  processed before its tag is verified.
- **S2** Replays are rejected (frame counter, below).
- **S3** Messages are encrypted. The frame header stays in clear (addresses,
  counter, rank, versions): an eavesdropper can map the network and its
  traffic volume, not read punches. Accepted.
- **S4** Failures are visible: authentication failures and replays are
  counted per sender and reported (§13, MP22).

### Algorithm

**AES-128-CCM** (NIST SP 800-38C, RFC 3610), as IEEE 802.15.4 CCM* and
LoRaWAN: key 16 B, nonce 13 B (length field L = 2), tag 4 B. Associated data:
the frame header (bytes 0–8, §11); plaintext: the messages; the ciphertext has
the plaintext's length. CCM is composed from `cryptolib` (ECB for the counter
mode, CBC for the CBC-MAC), validated in the platform spike against NIST and RFC 3610
vectors: 1.7 ms per 32-byte frame, 5.4 ms per 240-byte frame at 240 MHz.
`cryptolib` is also available on the MicroPython unix port, so host tests
run the same CCM code.
Every frame heard is decrypted, whatever its link destination (overheard
frames feed passive acknowledgements and link estimation, §9): 200 frames per
minute cost about 1 % of a core.

**Tag: 4 bytes** (MIC-32 as LoRaWAN and IEEE 802.15.4).
Each forgery attempt succeeds with probability 2^-32 and has to be
transmitted: about 2^31 frames on average, years of continuous emission at
SF7, every failure counted and reported. A successful guess gains little: the
replay check forces a fresh frame counter, hence a fresh nonce, so the
decrypted content is uncontrolled and almost always rejected by message
parsing. Offline, the tag lets an eavesdropper test password guesses (a
second frame confirms a candidate): the strength of the password matters
(key derivation, below). The frame format and the budget (§16) are unchanged.

### Nonce

13 bytes: **link source** (2 B) ‖ **frame counter** (3 B), as in the header,
then 8 zero bytes. CCM is broken if a nonce repeats under one key (the
keystream repeats: the XOR of two plaintexts leaks; authenticity weakens), so
(link source, frame counter) must never repeat:

- **The frame counter of a board increases for the board's whole life**,
  across reboots, power losses and key changes; it is never reset (below)
  and only ever moves up (a jump, counter-behind notice below).
- **An address is held by one board at a time**, with two exceptions.
  - A collision of MAC-derived addresses (0.7 % for 30 boards, §11) is a
    static property of the fleet: the same two boards collide at every
    event. The root reports it at the first bench test (address conflict,
    §13) and the operator overrides one address. Until then, the two
    boards reuse nonces: the address-conflict alarm must be cleared before
    any use in a race.
  - An address moves between boards: the root's 0x0000 and configured
    addresses belong to roles (§11), so a replacement board takes an
    address another board used, with its own counter. Below the previous
    holder's counters, its frames are rejected as replays by the
    neighbours that heard that board and may repeat its nonces; the
    counter-behind notice (below) moves it above them. Residual nonce
    repeats under one key: (a) the replacement's frames before its jump
    (usually seconds), when their counters fall in the previous holder's
    range; (b) after the jump, if the previous holder sent more than the
    margin (65 536) frames above the notifier's baseline that the notifier
    never heard; (c) a live twin (two boards on at one address, hidden
    from each other): the one ahead, rejected nowhere, reaches the range
    of the one that jumped after the margin's frames, about 9.5 h at the
    duty-cycle maximum (the shortest frame, 47 ms at SF7, within 324 s
    per hour) and about 130 h at a busy relay's 500 frames per hour.
    Procedure: after a board replacement or a duplicate-address alarm,
    change the network password at the next occasion (key switch, below),
    as after a full flash erase.
- Rejected: the full MAC in the nonce (802.15.4 style). A receiver would need
  each neighbour's MAC before decrypting its first frame, hence an extra
  exchange.

### Frame counter persistence

- Kept in **NVS** (`esp32.NVS`, its own flash partition), not in the
  configuration: it survives reboots, power losses, factory reset and a
  reformatted file system.
- **Blocks of 256**: the record holds the first counter of the next block. It
  is written before the block's first frame (in advance, once half of the
  current block is used, so that no transmission waits for flash: a write
  and commit takes 2–2.6 ms on average and up to 16 ms on the bench,
  `docs/measurements.md`). At boot,
  the board starts at the recorded value and records the next block. A reset
  or power loss can skip up to about 1.5 blocks (≤ 512 counters, since the
  next block is recorded at the half-block point), never repeat one. The
  last counter sent is 2^24 − 2; then the node stops sending (alarm).
- The same record holds the class 2 sender sequences (blocks of 64, §12).
- **Lifetime**: 2^24 frames. A busy relay sends about 500 frames per hour;
  10 h a day, 50 days a year, plus up to 512 counters per reboot (20 reboots
  a day), uses about 0.76 million counters a year: about 20 years. A board reaching
  2^24 − 1 stops transmitting and reports it.
- **Wear**: one write per 256 frames and one per boot, i.e. about one write
  per 2 h for an ordinary node, 2 per hour for a busy relay; NVS levels wear.
- **Jump**, the second write path (counter-behind notice, below): the
  counter moves up to a target, never down, never above the ceiling
  0xC00000. The record moves to the target's block and is committed before
  the counter moves (one write and commit, as at boot; at most 3 per
  boot): a counter at or above the target is never used unrecorded. A jump
  spends the counters it skips, up to millions (random starts span
  [0, 2^23)); the ceiling keeps at least 2^22 − 1 counters, about 5 years
  of a busy relay, whatever a notice says. In RAM the board keeps the
  ranges it sent since boot (from its start to its next counter, the at
  most 3 ranges jumped over excluded): the echo and the own-address
  evidence below read them.
- **Full flash erase** (`esptool erase_flash`, firmware reinstallation): the
  record is lost. The board then starts at a random block in [0, 2^23), which
  makes a reuse unlikely without excluding it. A restart below the board's
  earlier counters is rejected as a replay by neighbours that heard them,
  which resynchronise it by notices as a replacement (nonce residuals
  above). Procedure: change the network password (key switch, below) after
  a full erase of a board.

### Replay protection

- Every receiver keeps, per sender (link source), the highest frame counter
  authenticated so far, and accepts a frame only if its counter is **strictly
  greater**. A sender transmits one frame at a time, so its frames never
  arrive out of order. The check follows the tag verification; a replay is
  dropped, counted per sender (§13) and not used for link estimation.
- **Replay table**, separate from the neighbour table: a neighbour entry
  expires after 4 silent presence periods (§9), a replay entry does not.
  128 entries (twice the default network size, MP13), the least recently
  heard sender evicted when full (degradation: an evicted sender's frames can
  be replayed once; evictions are counted).
- Kept in **RTC memory** with the duty-cycle window (§6): it survives soft
  resets and the watchdog. 4 B + 128 × 5 B for the table and 257 B for the
  window (901 B in all), within the 2 KB of RTC user memory of
  MicroPython on the ESP32 (2048 B measured on the T3S3, kept across soft
  reset and `machine.reset()`, `docs/measurements.md`).
- **After a power loss** (residual risk accepted) the table
  is empty and the first frame of each sender sets its baseline. An attacker
  who recorded frames can replay old ones once each: every replay raises the
  baseline, the genuine frames, with higher counters, are accepted again as
  soon as they arrive. Effects: old messages delivered again (duplicates, which
  class 2 already allows across a receiver reboot, §12; SILy deduplicates
  punches on content); stale advertisements, superseded by the sender's
  next genuine frame. Application commands must carry their own freshness
  (SILy: mode commands carry a sequence persisted with the mode). Covered
  by a host scenario on the scripted medium (MP23).
- **Wormhole**: a frame recorded in one place and retransmitted elsewhere, to
  receivers that never heard its sender, is genuine and accepted; it creates
  a phantom link. Class 1 acknowledgements fail across it and its ETX removes
  it from parent sets (§9). No further defence.
- **A sender behind** (a board that took an address another board used, a
  random restart after a full erase): its frames are rejected as replays
  by every neighbour that heard the higher counters; each such neighbour
  sends it a counter-behind notice (below), which moves its counter above.

### Counter-behind notice

A board that takes an address another board used (§11; nonce, above)
with a lower frame counter is rejected as a replay by every neighbour that
heard the previous holder, until each neighbour loses power (the replay
table is in RTC memory). At the home rehearsal a relay that had heard
another board configured as gateway rejected the real gateway's frames
for 53 minutes (729 frames, none accepted), until it was power-cycled
(`docs/measurements.md`). The notice resynchronises such a board in band,
without touching its neighbours: a gateway can be replaced during a race.

**Notifier**: a receiver R rejecting a frame of link source S as a replay
(its tag verified, its counter at or below R's baseline X for S).

- No notice when S is R's own address: a twin's frames come back as
  replays (R's replay table holds its own address once R accepted a frame
  of it).
- **The notice**: port 11 (§11), class 0, link-local to link destination
  S, priority 1 (§6), normal admission (neither the control reserve nor
  beyond the quota, §12). Payload X, then E, the echo: the lowest counter
  R rejected from S since its last notice to S went on air. One notice per
  source in the queue: a later rejection lowers its echo, never queues a
  second one. X read when the notice is queued is X on air: R's baseline
  for S rises only on an accepted frame of S, which drops the queued
  notice (one already packed in the frame being sent then still goes on
  air, with the new baseline: S, above it, ignores it).
- **Backoff per source**: the first rejection of S notifies at once; the
  next notices to S wait 1, 2, 4, then 8 presence periods. The gap goes
  back to 1 period only after 8 presence periods without a rejection from
  S (a new episode). An accepted frame of S drops a notice still queued to
  S and restarts the echo, but keeps the backoff: with a live twin (below)
  the twin ahead is accepted between the other's rejections, and ending
  the backoff there would hold R's notices at the cap. 8 sources, the
  least recently used evicted (§12). A notice refused by the queue or
  lost is sent again at the next rejection after the backoff.
- **Cap**: at most 1 notice per presence period by R, all sources
  together. Without it an outsider replaying recorded frames of many
  sources gets one notice per replayed frame from every receiver: an
  airtime amplification. A notice alone in its frame is 21 B, 57 ms at
  SF7 and 103 ms at SF8 (§4 formula): the cap holds R's notices to 6.8 s
  per hour at SF7 and 12.4 s per hour at SF8, the worst SF (2.1 % and
  3.8 % of the 324 s budget).

**Board at S** receiving a notice (X, E) addressed to it:

- Acted upon in an accepted frame and also in a frame rejected as a
  replay, when its link destination is the board's own address; nothing
  else of a rejected frame is used (no link estimation, no other
  message). A port 11 message not link-local, in a frame to another link
  destination (broadcast included), or shorter than 6 B is malformed:
  counted and ignored.
- It **jumps**, its next counter becoming X + the margin + 1 (margin
  65 536), recorded before use (frame counter persistence, above), when
  all of these hold:
  - its next counter is at or below X (otherwise it is ahead already);
  - it sent E since boot (the echo);
  - X + the margin + 1 is at most the ceiling, 0xC00000;
  - it did not hear its own address within the silence limit (2.5
    presence periods, §9): an accepted frame of its address (above its
    baseline for that address) with a counter it did not send since boot,
    another board alive there;
  - it jumped fewer than 3 times since boot.

  Each refusal is counted by reason and each jump reported to the
  application (§13).

Why each rule (TLA+ `CounterNotice`, `spec/README.md`):

- **Notices inside rejected frames**: a notice only raises a counter.
  Without the rule, two boards behind at each other reject each other's
  notices for ever (`CounterNotice_mutual_noJ1_live`).
- **The + 1 of the target**: the previous holder's frames unheard by the
  notifier are covered up to the margin; one more repeats a nonce
  (residual b, above).
- **The echo**: a notice is authentic but not fresh for a board whose
  replay table does not know the notifier. Without the echo, a notice
  recorded when sent to the previous holder and replayed to the
  replacement sends it to a stale baseline + the margin, inside the
  previous holder's range: nonces repeat without any loss, and its jumps
  are spent. With it, a board acts only upon a notice provoked by its own
  frames of this boot. "Sent since boot" excludes the ranges jumped over:
  their counters were never sent.
- **The lowest echo**: the notifier cannot tell a replayed frame of the
  previous holder from the replacement's (both authentic, both at or
  below its baseline). Echoing the latest rejection, one replay before
  each notice spoils every echo and blocks the replacement while the
  replays go on. With the lowest echo the spoil needs recorded frames
  below the replacement's counters: none when the replacement starts below
  the previous holder's range.
- **Own address heard, fresh frames only**: if any frame of the own
  address counted, replays included, one replay before each notice would
  refuse every jump; with accepted frames only, an outsider refuses at
  most one notice per fresh recorded frame of the previous holder, a
  finite stock. A twin's frames inside a range the board jumped over
  count. The evidence is time-bounded, not the address-conflict flag,
  which the root never clears (§13).
- **3 jumps per boot**: genuine notices may spend jumps too (neighbours'
  baselines more than the margin apart, the lowest notice first: one jump
  per level); 3 covers three levels. With a live twin it is the only hard
  bound: without it and the own-address evidence, twins hidden from each
  other leapfrog.
- **The ceiling** is not a bound on the step: random starts span
  [0, 2^23), so an honest gap reaches millions of counters. It bounds the
  counter any notice reaches, an insider's forged one included.

**No storm**: a notice is sent only on an authenticated replay, acting on
one only raises a counter, and a higher counter never causes a
rejection. Each jump removes causes of rejection and creates none:
without a live twin the notices stop once the board is above every
baseline of its neighbours (the model: a replacement, two boards behind
at each other, a board behind at two neighbours, losses included). The
only loop is a **live twin**, two boards on at one address, hidden from
each other: each jump of one puts the other behind, until both have spent
their 3 jumps. The notices then go on while both live, at the backoff
of every receiver hearing both: one notice per 8 presence periods (the
accepted frames of the twin ahead keep it), 0.86 s per hour at SF7 and
1.5 s per hour at SF8 (0.26 % and 0.48 % of the 324 s budget; host
scenario: 10 notices in 30 minutes, the 6 jumps within the first 12).
The twins count the refused jumps (§13) and the root sees two MACs for
one address (§11).

**What remains possible**:

- **Outsider** (no key): it cannot forge a notice, and a replayed one is
  acted upon only by the board that sent the echoed counter in its
  current boot; no counter moves down. Replayed data frames make
  receivers notify, within the backoff and the cap. It can delay a
  replacement, while it transmits: by replaying to it fresh recorded
  frames of the previous holder (one notice refused per frame), or to its
  notifiers recorded frames below the replacement's counters (blocked
  while the replays go on). No lasting effect, no nonce repeat: a denial
  of service while transmitting, accepted as jamming is (threat model,
  above).
- **Insider** (key holder, limits below): pushes a board's counter at
  most to the ceiling, 3 times per boot; forged frames of a board's
  address keep its jumps refused; forged frames with a low counter spoil
  a notifier's echo.

**Parameters**, chosen on paper (§18): margin 65 536 (one jump spends at
least 1/256 of the counter range, about a month of a busy relay); ceiling
0xC00000; 3 jumps per boot; backoff 1 to 8 presence periods over 8
sources, back to 1 after 8 periods without a rejection; 1 notice per
presence period.

### Key derivation

- **Master key** = PBKDF2-HMAC-SHA256(password in UTF-8, salt = `mesh/1` ‖
  network name, iterations N, 32 B). The network name is a configuration item
  (empty by default): two networks with the same password still get different
  keys, and a dictionary precomputed for one network is useless for another.
  N is set so that derivation takes 1–2 s on the board: N = 6000, 1.44 s
  measured on a T3S3 with the application loaded (0.24 ms per iteration;
  half that on a freshly reset board, `docs/measurements.md`). N is network-wide. Derivation
  happens when the password is entered, not at each boot.
- From the master key (HMAC-SHA256 with a label per use; not HKDF-Expand,
  which would append a counter byte):
  **frame key** = first 16 B of HMAC(master, `frame`); **key fingerprint** =
  first 4 B of HMAC(master, `fingerprint`), shown in hexadecimal in the local
  UI. Comparing fingerprints finds a mistyped password without revealing it
  (MP22). **Wrapping key** = first 16 B of HMAC(master, `key-wrap`) (key
  distribution, below).
- **Storage**: the configuration keeps the frame key and the fingerprint, not
  the password. JSON export omits the key; JSON import accepts a
  password, derived on import (mass deployment).
- **Strength**: from one recorded frame, an attacker tests guesses offline.
  With N = 6000, a GPU tests in the order of 10^6 guesses per second: a
  40-bit password falls within days to weeks on one GPU, an 80-bit one never. The UI
  offers a generated password (16 base32 characters, 80 bits) and refuses
  fewer than 12 characters.
- **No flash encryption** in v1: the key can be read from a captured board's
  flash (limits below).

### Key change (key epochs)

Staged switch (Thread's key switch on the first frame
received under the next key):

- A board holds its **current** key (the epoch bit e of the header, §11) and
  at most one other: the **next** key (bit 1 − e) before a switch, the
  **previous** key (bit 1 − e) for a grace period after it.
- A board sends under its current key. On reception the epoch bit selects the
  key; a frame without a matching key is an authentication failure.
- **Switch**: a frame that authenticates under the next key proves that its
  sender has switched. The receiver switches too: the next key becomes
  current, the former current key becomes previous, accepted for a **grace
  period** of 4 presence periods and then erased. Only a key holder can thus
  trigger a switch. A new next key can be loaded after the grace period only.
- The frame counter continues across switches (nonce uniqueness holds even if
  a key is used again later).
- **Procedure**:
  1. The next key reaches every board: distributed by the root's application
     (below; SILy: over WiFi, nothing to do on the Nodes), or entered locally
     (password through the UI or JSON). A board holding a next key sets the
     presence flag **next key loaded** (bit 7, §11); the root shows how many
     nodes are ready.
  2. The operator commands the switch at the root, normally once every node is
     ready. The root switches and resets its Trickle timer, as for a new DODAG
     version.
  3. Each node switches on the first frame it authenticates under the next
     key, from any neighbour: the switch crosses the network as a version
     does, within one Imin per hop (§9). Frames still sent under the old key
     are accepted during the grace period: no outage.
  4. A node that was off keeps the next key and switches on the first frame it
     hears. A node without the next key fails authentication and appears
     silent; the root reports it (§13) and the operator configures it.
- **Uses**: a new key per event (recommended, and cheap with distribution:
  an older recording loses its value), after a full flash erase of a board
  (above), after the loss of a board (the switch then proceeds without it; it
  must not hold the next key, so the next key is then entered locally, not
  distributed).

### Key distribution

Key changes must not require a manipulation on every board. The mesh
provides the cryptographic part; the transport belongs to the application,
which runs on the root (SILy: the Gateway, over WiFi):

- **Generation**: the root generates the next key as a random password of
  26 base32 characters (128 bits), so that offline guessing no longer applies
  once the network has switched to it. Its master key is derived as above;
  the password can be shown on explicit request in the root's authenticated
  administration, to configure a new or erased board by hand. An
  operator-chosen password remains possible.
- **Wrapped next key** (mesh API at the root): version 1 B, fingerprint of the
  current key 4 B, random nonce 13 B, next master key 32 B encrypted with
  AES-128-CCM under the current wrapping key, tag 16 B (no airtime
  constraint): 66 B. The associated data are the version, the current
  fingerprint and a 16-byte nonce chosen by the requesting board, so that a
  recorded answer cannot be replayed.
- **Loading** (mesh API at a node): the node checks the current fingerprint,
  then the tag, then loads the result as its next key. A valid tag also
  proves that the sender holds the current key: a fake access point cannot
  impose a key.
- **Trust**: whoever holds the current key can obtain the next one. The
  distribution therefore cannot exclude a captured board: the
  root's application offers the wrapped key only while the operator has
  opened the distribution, and after the loss of a board the next key is
  entered locally on the remaining ones. Per-board enrolment with revocation
  is an evolution (limits below).

### Coexistence (MP16)

- The radio uses the **private LoRa sync word** (0x12; 0x1424 on the SX1262):
  LoRaWAN traffic (public sync word) is filtered by the radio itself.
- Frames of other networks using the private sync word, another network of
  this mesh included, fail authentication. They are counted per sender and
  cannot be told from a misconfigured board. The root reports them in two
  groups: senders that never authenticated (wrong key or foreign network) and
  senders that did before (a key switch missed).
- Two networks within range share the channel capacity, which the budget
  (§16) does not include: tolerated, not supported in v1. Separate networks
  need separate channels (regional profiles, §4).

### Reception order

1. LoRa CRC (unless option A6, below), then protocol version (MP25).
2. Key selected by the epoch bit; CCM verification and decryption. Failure:
   counted per sender (MP22), frame dropped.
3. Replay check (above). Failure: counted per sender, frame dropped; if
   the link source is not the node's own address, a counter-behind notice
   to it may be queued, and a notice the frame carries for the node (link
   destination its own address) is acted upon, nothing else of the frame
   (above).
4. Only then: neighbour table and link estimation (counter gap, rank,
   version, §9), duplicate address check (link source equal to the node's own,
   §13), a notice still queued to the source dropped, key switch, and the
   messages (link destination: own address or 0xFFFF; other frames are
   overheard for passive acknowledgements, §9).

### Option A6 (LoRa CRC off)

v1 keeps the LoRa payload CRC on. With CRC off (saves 16 bits on air, §11),
the tag still rejects corrupted frames, with a false acceptance of 2^-32 per
corrupted frame (better than the 16-bit CRC), but noise and a wrong key then
both show as authentication failures; separating them relies on their
pattern (wrong key: every frame of a sender fails; noise: sporadic failures).
Decided after measuring the corruption rate on the bench (§18).

### Limits of the shared network key (MP17)

- **Any holder of a configured board or of the password is a full insider**:
  it decrypts everything, can impersonate any node (the link source is not
  bound to a key), and can forge messages, routing information (attract
  traffic with a low rank, then drop it) and counter-behind notices (a
  counter pushed up to the ceiling, above). Detection is only indirect:
  class 2 gaps, rank errors, an inconsistent graph at the root.
- **A captured board yields the key** (flash not encrypted): change the
  password on every other board (key switch above).
- **Header in clear**: topology and traffic volume visible (S3).
- **Jamming** and selective jamming: out of scope, visible as silence.
- **Offline guessing**: protection rests on the password's strength.
- **Key distribution** reaches any holder of the current key: a lost board
  cannot be excluded by it.
- Evolutions: per-node keys (the root holds the master key, each node a key
  derived from its MAC, with end-to-end authentication of the origin);
  per-board enrolment and revocation for key distribution; flash encryption
  and secure boot of the ESP32-S3 (they complicate over-the-air updates).

### Security state

| State | Where | Survives |
|---|---|---|
| frame counter, class 2 sender sequences | NVS, by blocks | reboot, power loss, factory reset; not a full flash erase (random restart) |
| current, next or previous key; fingerprints | configuration (flash) | reboot, power loss (a reboot restarts the grace period); erased by factory reset |
| replay table (with the duty-cycle window, §6) | RTC memory | soft reset, watchdog; not a power loss |
| counter ranges sent since boot, jumps done; notice backoff, own address heard | RAM | nothing: a reboot restarts them |

# Part II — SILy profile

## 15. Traffic model

Scenario, parameters of `tools/mesh_budget.py`:

- 30 Nodes (networks of the order of tens of nodes), one Gateway (root) with one radio.
- Peak 1000 punches/h through the busiest relay; bursts of 100 punches/min
  (mass start, relays).
- A silent Node (or a lost last punch) must be reported within about
  135 s at SF7–8 and 270 s at SF9 in *competition* (the consequence of
  `K_MISS` = 4, §16).
- Worst case for a relay: all 29 other Nodes one hop behind it, the relay one
  hop from the Gateway (`SUBTREE = 30`). All boards share one collision domain.

Message sizes follow §11. Compared with a first budget (records of 5, 21 and
14 B in 20 B of frame overhead), the compact layered format (13 B of frame
overhead, first-hop compression, bundling) shortens the small frames that
dominate the channel: presence periods shorten at SF8–10, so that
**detection within the targets holds up to SF9** (§16); aggregated punch
capacity is about the same, single-punch capacity higher.

## 16. Airtime budget

### Time on air (ms)

| SF | beacon 24 B | presence ×1 18 B | presence ×30 197 B | punch ×1 27 B | punch ×17 255 B |
|---|---|---|---|---|---|
| 7 | 62 | 51 | 313 | 67 | 400 |
| 8 | 113 | 93 | 553 | 123 | 707 |
| 9 | 206 | 185 | 984 | 226 | 1250 |
| 10 | 371 | 330 | 1804 | 412 | 2296 |
| 11 | 823 | 659 | 3936 | 823 | 5001 |
| 12 | 1483 | 1319 | 7217 | 1647 | 9019 |

(Beacon: the root's DODAG information message, §9. ×1: a node's own message
on its first hop; ×30 and ×17: bundles forwarded by a relay.)

### Naive heartbeat (rejected)

One 44-byte heartbeat per Node, forwarded hop by hop as is (SILy-Arduino
style): to keep heartbeats under 30 % of the busiest relay's budget, the
period must be 2 min at SF7, 10 min at SF9, 1 h at SF12. Incompatible with the
detection target beyond SF7.

### Retained scheme: split presence / topology, aggregation at relays

Policy: presence ≤ 30 % and topology ≤ 10 % of a relay's budget; presence +
topology ≤ 15 % channel load, the root beacon included (two per presence
period, §9); topology period ≥ 5 × presence period; a Node is reported silent
after 4 missed presences (`K_MISS` = 4: no presence for 4.5 presence periods,
finding 2 below). The presence period is sized on presence + one beacon per
period ≤ 75 % of the 15 % (topology the other 25 %); the second beacon is
counted in the channel load only, so that periods and detection times stay
those of one beacon per period (it takes the presence share to 103 % at SF8,
the channel load stays at 13.9 %).

| SF | presence period (s) | detection (s) | topology period (s) | relay budget left (s/h) | punches/h, 1 per frame | punches/h, aggregated | burst/min, 1 per frame | burst/min, aggregated | channel load idle | channel load at peak |
|---|---|---|---|---|---|---|---|---|---|---|
| 7 | 30 | 135 | 180 | 259 | 3871 | 11002 | 225 | 638 | 9 % | 12 % |
| 8 | 30 | 135 | 300 | 228 | 1849 | 5486 | 122 | 361 | 14 % | 21 % |
| 9 | 60 | 270 | 600 | 239 | 1056 | 3248 | 66 | 204 | 13 % | 26 % |
| 10 | 120 | 540 | 900 | 238 | 579 | 1764 | 36 | 111 | 13 % | 36 % |
| 11 | 300 | 1350 | 3600 | 259 | 287 | 882 | 17 | 51 | 10 % | 58 % |
| 12 | 600 | 2700 | 3600 | 249 | 151 | 469 | 9 | 28 | 11 % | 102 % |

("Channel load idle" counts presence, topology and two root beacons per
presence period; "at peak" adds 1000 single-punch frames per hour over two
hops. Burst capacity keeps the channel around the relay under 50 %.)

### Root acknowledgements (class 1, last hop)

The root forwards nothing, so class 1 cannot rely on passive acknowledgement
on the last hop: the root batches acknowledgements (8 entries per frame) and
keeps the batches under 5 % of the channel. Batching delay: 1.8 s at SF7,
6.2 s at SF9, 46 s at SF12; at most 180 s/h of the root's budget for the
batches, reached only under saturating traffic (1000 single-punch frames/h
at SF7 cost about 51 s/h).
The root beacon, two per presence period, takes 15 to 27 s/h of the root's
budget besides (27 s/h at SF8).
Class 1 retransmission timeouts must exceed this delay (§9). Under load the
root's medium access can delay a batch beyond the timeout; such a late
acknowledgement is still accepted (§12).

The root also acknowledges each presence frame of its children (the
presence probe of their link, §9), with lazy entries that ride in its
beacons' frames (a relaying root child's at once, below): 4 bytes per
root child and presence period, a 3-byte message header per 8 entries.
With all 30 Nodes root children, idle (`mesh_budget.py` section D):
23 s/h of the root's budget at SF7, 39 s/h
at SF8, 26–37 s/h at SF9–12; channel load +0.6 % at SF7, +1.1 % at SF8
(idle load 15.0 %, the 15 % of the policy), +0.7–1.0 % at SF9–12. With
a few root children (a relay or two next to the Gateway, the SILy
layout) about +0.1 %. Separate acknowledgement frames per batching delay
would have cost 3 to 5 times more (one frame of 13 B overhead and a
preamble per one or two entries).

**Immediate replies** (reply window, §8) come on top: the root answers at
once a relaying root child's presence probe, one frame per presence period
when idle (one entry, the entries waiting riding with it: 6 s/h per
relaying child at SF7, 12 s/h at SF8, 8–11 s/h at SF9–12, `mesh_budget.py`
section D), and each of its retransmissions. The 180 s/h are therefore no
longer a bound by construction but a measured margin: under the §15 load
the root's acknowledgements took 93–109 s/h with the reply window against
63–84 s/h without (host simulator, `geometric` and `grid` networks);
answering every frame of a relaying child at once took 139–157 s/h. A token
bucket limiting the immediate replies to 5 % of the channel was considered
and not adopted: it never triggered at 64 nodes, and the root's duty-cycle
allowance (§6) bounds its airtime anyway. To reconsider if statistical runs
or the bench approach the ceiling.

### Findings

1. **The shared channel is the bottleneck, not the relay duty cycle.** With
   aggregation, every presence period is limited by channel load, because all
   last-hop frames converge on the root's single receiver. Spreading the
   traffic over several first-hop relays (`mesh_budget.py 10`: 3 relays of 10)
   barely changes the periods (presence periods unchanged, topology periods
   shorter); it mainly frees relay budget (≈ 280–295 s/h left). The
   single-relay case stays the worst case for a relay's own duty cycle.
2. **Detection within the targets holds up to SF9**: 135 s at SF7 and SF8,
   270 s at SF9; it degrades to 9 min at SF10 and 45 min
   at SF12. Faster detection at high SF would exceed a sane channel load.
   The root threshold, 4.5 periods after the last presence heard, follows
   from the ±10 % jitter (TLA+ `KMiss`, `Silence`, no on-air delay):
   tolerating 3 lost presences needs more than 4 × 1.1 = 4.4 periods,
   detecting 4 at most 5 × 0.9 = 4.5, avoiding a false alarm after a relay
   failure more than 1.1 + 2.5 periods plus the report delay (§9). With
   `K_MISS` = 3 the band is empty (tolerating 2 losses needs ≥ 3.35 periods,
   detecting 3 ≤ 3.6, no false alarm ≥ 3.7). At 4.5 periods an on-air delay
   variation of the presence frames below 0.1 period keeps 3 losses
   tolerated, but any variation may let 4 consecutive losses pass
   unreported (5 are reported while it stays within 0.9 period). One reply
   window (§8) delays a presence by at most 0.025 period (0.73 s at SF8);
   windows back to back under load remain to be measured (§18).
3. **1000 punches/h needs SF ≤ 9 with one punch per frame, SF ≤ 10 with
   aggregation**; SF11–12 cannot carry it (the channel saturates). Bursts of
   100/min need SF ≤ 8, or SF ≤ 10 with aggregation.
4. **Loss rate is the main unknown.** At the peak load the presence loss rate
   lies between the carrier-sense bound (frames collide only when they start
   within ~6 symbols, one collision domain) and pure ALOHA (hidden terminals
   everywhere). False "silent Node" reports per hour (4 consecutive lost
   presences): SF7 0.002–8.0, SF9 0.04–49, SF12 0.9–103. The real figure
   must be measured on the bench and in the field; `K_MISS` and
   the periods are configuration parameters.

### Design consequences

- **Presence and topology are separate mesh reports.** Presence (small)
  every presence period; neighbour list every topology period, and on change
  in *deployment*. SILy's battery and mode ride on the presence application
  extension (§11); the last punch sequence is the class 2 tail carried by
  presence until acknowledged (MP4).
- **Opportunistic aggregation** of opaque messages per next hop (§7), with
  bundling of same-size messages and first-hop compression (§11); a relay
  defers its children's reports to its own presence while its queue is
  lightly loaded, so that it sends one bundle per period, as budgeted
  above (§7 bundling of reports); under load its frames carry them.
- **Routing information travels in frame headers** (version, rank); only the
  root emits a periodic beacon, every half presence period (its own jittered
  timer, §9: three consecutive lost beacons tolerated by its children),
  counted in the 15 % channel load; no flooded routing beacons (other
  advertisements: Trickle, §9). Broadcasts are rare.
- **Any authenticated frame proves its sender alive** to its neighbours; at
  the root, any upward message proves its origin alive, so a node that sent
  traffic recently may skip its presence report.
- **Root-side diagnosis**: a lost relay frame drops many reports at once; the
  Gateway reports "relay X and its subtree silent" rather than 30 separate
  alarms; with parent sets (§1), the subtree normally re-attaches by itself.

## 17. Periods per operating mode

Periods follow §16 for the current SF (`presence(SF)`, `topology(SF)`). The
mode manager (application, on the Gateway) sets them through the root's
run-time parameters (MP21); the root issues a new DODAG version carrying them
in the DODAG information message (§9), so every node applies them:

| Mode | Presence | Topology | Notes |
|---|---|---|---|
| configuration | presence(SF) | topology(SF) | bench |
| deployment | presence(SF) | on change, at least topology(SF) | mesh map feedback while installing; link margins and recommended SF (§5) |
| competition | presence(SF) | topology(SF) | punches have priority (§6) |
| retrieval | 2 × presence(SF) | 2 × topology(SF) | only liveness matters; WiFi on for locating the board |

## 18. Open points

- Measure the frame loss rate under load on the bench (≥ 3 boards) and in
  the field, then set `K_MISS` and the periods (§16). Measure also the
  variation of the on-air delay of presence frames: the root alarm at 4.5
  periods tolerates three lost presences only while it stays below about
  T/20 (§16, finding 2). One reply window adds at most 0.73 s at SF8
  (T/20 = 1.5 s, §8); windows back to back under load add up: measure
  them, and the root's turnaround for its immediate reply (1 slot of the
  window).
- Adaptive SF (§5, deferred): reconsider once loss rates and margin
  stability are measured.
- Check the decision in force (ARCEP 2014-1263 as amended) for 869.4–869.65 MHz.
- Option A6 (§11, §14): LoRa payload CRC off, relying on the AEAD tag;
  measure the corruption rate on the bench and check that diagnostics
  still separate sporadic failures (noise) from systematic ones (wrong key).
- CPU under load: on two boards at SF7, sending takes 12.3 ms of CPU per
  frame and receiving 6.8 ms, about 4 % of one core at 200 frames per
  minute (`docs/measurements.md`); to check again under load.
- Link estimation (§9) to watch on the bench: the 16-frame window always
  ends on a received frame (inbound ratio biased up by ≤ 1/16); a gap > 16
  restarts the window, so a neighbour that went silent for more than 16 of
  its frames reads as a perfect link until new samples arrive; a link whose
  failures aged out reads good again until it is used (a one-way link heard
  well is retried every 2.5 periods); a bad link seen only through presence
  needs 13 lost presences to become ineligible; the link to the root is
  left only after a silence limit without its acknowledgement, so a root
  child keeps a root whose batches mostly collide at it (in the simulator's
  star with the root hidden, none reached the root child for longer than
  that during the burst: the root was left all the same). Revisit if
  repairs choose bad links.
- Fairness parameters (quota 16 per origin above half a queue, §7): checked
  in a host scenario with a flooding node; to check on the bench.
- Parameters chosen on paper (Imin, k, MaxRankIncrease, attempts,
  timeouts, holding, windows, cache sizes): check on the bench, together
  with the memory footprint of the mesh state (§12).
- Counter-behind notice (§14): the margin (65 536), the backoff (1 to 8
  presence periods, back to 1 after 8 periods without a rejection) and
  the cap (1 notice per presence period) to check on boards: a
  replacement gateway, a live twin (one notice per 8 periods per
  receiver while it lives).
- Extended frame counter, planned: the counter's high part in the nonce's
  8 zero bytes, not on air (as LoRaWAN's 32-bit counter with 16 bits
  sent), the receiver inferring it from its baseline; the counter-behind
  notice then carries the full counter (its reserved longer payload,
  §11), and the ceiling goes. A nonce format change: every board
  reflashed together.
