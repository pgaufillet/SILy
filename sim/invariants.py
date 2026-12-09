"""Invariant checks of a running simulated mesh (MESH_DESIGN §2 properties).

A `Checker` observes a `sim.net.Network` whose boards run their routing
(`mesh.routing.Routing`): it samples every board on the scheduler every
``every_ms`` (reading their state, never changing it), observes the
medium's transmissions (`sim.medium.Medium.on_transmit`; for the checks
that override `Check.aired`, a medium observer gives each frame with the
fates of its receptions), and records a `Violation` (time, check, nodes,
detail) whenever an invariant fails. The checks are a list of `Check`
objects, so that later steps (downward
routing, class 2, key change) add theirs. Scenario events go through the
checker, which tells the checks: `Checker.switch_off` (a board dies),
`Checker.global_repair` (new DODAG version), `Checker.links_changed` (links
cut, restored or changed by the scenario). The network's observers
(`sim.net.Observer`, e.g. `sim.trace.Recorder`) are told of each violation
and scenario event too.

Bounds are computed from the network's parameters at the time of the check
(the root's DODAG information): presence period T, Imin, slot (time on air
of a presence frame, §8), silence limit S = 2.5 T (§9). Checks:

- `Loops` (MP11): no node is ever in a preferred-parent cycle;
- `Attachment` (MP10): every node connected to the root attaches within
  the forming bound after start, and again within the repair bound after
  losing its route (`Attachment.bound_ms`);
- `VersionWave` (MP10, global repair): every connected node adopts a new
  DODAG version within a bound per hop after its parent (`VersionWave.hop_ms`),
  widened by the failed rounds of its exchange (lost frames, its parent's
  suppressions);
- `Delivery` (MP5): every class 1 message submitted through it is, by the
  end of the run, delivered to the root or reported failed to its sender;
- `DutyCycle` (MP9): no board transmits more than the duty-cycle budget in
  any window, measured from the medium's transmissions;
- `Resources` (MP13): tables and queues within their configured bounds;
- `Recovery` (overload cases only, not a §2 property): after an overload
  ends, every board not routed since routed or detached by a deadline
  (a route lost after the end is a repair, MP10's), nothing left queued
  at the end; `overload` splits such a run's violations into failing and
  accepted (MP10 beyond its bounds within the overload window);
- `Floats` (not a §2 property, never a violation): the false floats,
  losses of grounding without a scenario event to cause them (§9
  grounding), counted with the time the nodes spent ungrounded;
- `Detaches` and `Acknowledgements` (metrics, never a violation): the
  detaches of relays and of leaves; the passive acknowledgements, those
  that came after the sender's relay timeout, and the duplicates a slow
  forward causes. `Delivery` also splits the class 1 failures by the
  state of their origin;
- `Errors` and `RootChildren` (metrics, never a violation): the error
  messages transmitted, sent direct and dropped; the longest time a root
  child was without route after a given time (the end of an overload).

Graph notions: a link is **usable** when it is up both ways, delivers at
least `USABLE` of the frames both ways without collisions (ETX ≤ 2, well
within the eligibility limit ETX ≤ 4 of §9, collisions taking part of the
rest) and has an SNR margin of at least 3 dB both ways (§9 eligibility);
a board is **connected** when usable links join it to the
root through boards switched on; a node is **routed** when its chain of
preferred parents reaches the root through boards switched on and links up
both ways, without cycle (a parent that died or a link cut breaks the
chain at once, before the node notices).
"""

from mesh.airtime import snr_limit_x10
from mesh.dodag import DESYNC_SLOTS, HOLD_IMIN, WINDOW_SLOTS
from mesh.frame import (
    BROADCAST,
    FIRST_HOP,
    LINK_LOCAL,
    RANK_INFINITE,
    ROOT,
    UPWARD,
    FormatError,
    decode_header,
)
from mesh.link import SENDERS
from mesh.neighbours import CAPACITY, MARGIN_LOW, silence_ms
from mesh.parents import SIZE as PARENT_SET
from mesh.platform import JITTER_PERCENT
from mesh.ports import DODAG_INFO, ERROR
from mesh.reliable import (
    _PENDING,
    ACK_BATCH,
    DUPLICATES,
    LAZY_BATCH,
    ROOT_DUPLICATES,
    UNREACHABLE,
    decode_error,
    identity,
)
from mesh.txqueue import SIZE as QUEUE_SIZE
from sim.medium import OK
from sim.medium import Observer as MediumObserver
from sim.trace import decode_frame

USABLE = 0.5  # delivery both ways without collisions for a usable link
OFF = 10**9  # off time of a board switched off for the rest of the run (ms)


class Violation:
    """An invariant that failed: time (ms), check name, nodes, detail (text)."""

    __slots__ = ("time", "check", "nodes", "detail")

    def __init__(self, time, check, nodes, detail):
        self.time = time
        self.check = check
        self.nodes = nodes
        self.detail = detail

    def __repr__(self):
        nodes = " ".join("%04x" % n for n in self.nodes)
        return "%9.1f s %s [%s] %s" % (self.time / 1000, self.check, nodes, self.detail)


class Check:
    """One invariant; subclasses override what they need.

    ``name``: the property (MP number); ``checker``: set by `bind`.
    """

    name = None

    def bind(self, checker):
        """Attach to checker, before the first sample."""
        self.checker = checker

    def sample(self, now):
        """Check the boards' state at now."""

    def transmitted(self, source, start, end):
        """A transmission of source on the medium over [start, end)."""

    def aired(self, source, frame, start, end, receivers, fates):
        """A transmission of source on the medium ended, frame (bytes) over [start, end).

        receivers: the addresses of its receptions; fates: their outcomes
        in the same order (`sim.medium` OK, LOSS, COLLISION, HALF_DUPLEX,
        CUT). Only a check that overrides it makes the checker observe the
        medium this way (`Checker.start`).
        """

    def switched_off(self, board, now):
        """board is about to be switched off for the rest of the run."""

    def new_version(self, now):
        """The root issued a new DODAG version at now."""

    def links_changed(self, now):
        """The scenario cut, restored or changed links at now."""

    def finish(self, now):
        """End of the run (after a last sample)."""

    def stats(self):
        """Return a short text of what the check measured (summary)."""
        return ""

    def violate(self, now, nodes, detail):
        self.checker.violate(Violation(now, self.name, tuple(nodes), detail))


class Checker:
    """Observes net (a `sim.net.Network`) with checks (a list of `Check`).

    every_ms: sampling period. `start` before running the network, `finish`
    after: it returns ``violations``, a list of `Violation` in time order.
    """

    def __init__(self, net, checks, every_ms=1000):
        self.net = net
        self.checks = list(checks)
        self.every_ms = every_ms
        self.violations = []
        self.root = None
        for b in net.boards.values():
            if b.address == ROOT:
                self.root = b
        if self.root is None:
            raise ValueError("no root")
        self._hops = None
        self._off = []
        self._air = None
        self.started = None

    # --- Parameters (§8, §9) ---------------------------------------------------------

    @property
    def period_ms(self):
        """Presence period T of the root's DODAG information."""
        return self.root.routing.dodag.info.presence_s * 1000

    @property
    def imin_ms(self):
        return self.root.routing.dodag.imin_ms

    @property
    def slot_ms(self):
        return self.root.engine.slot_ms

    @property
    def silence_ms(self):
        return silence_ms(self.period_ms)

    @property
    def window_ms(self):
        """Answer window of a solicitation: Imin + 8 slots (§9 Trickle)."""
        return self.imin_ms + WINDOW_SLOTS * self.slot_ms

    # --- Running ------------------------------------------------------------------------

    def start(self):
        """Bind the checks, observe the medium and sample from now on.

        The checks that override `Check.aired` are fed by a medium observer
        (`_Air`) from now until `finish`; it draws and schedules nothing.
        """
        self.started = self.net.now
        for c in self.checks:
            c.bind(self)
        self.net.medium.on_transmit = self._transmitted
        aired = [c for c in self.checks if type(c).aired is not Check.aired]
        self._air = _Air(aired) if aired else None
        if self._air is not None:
            self.net.medium.observers.append(self._air)
        self.net.at(self.net.now, self._sample)

    def finish(self):
        """Last sample and end of the checks; return the violations in time order."""
        now = self.net.now
        for c in self.checks:
            c.sample(now)
        for c in self.checks:
            c.finish(now)
        self.net.medium.on_transmit = None
        if self._air is not None:
            self.net.medium.observers.remove(self._air)
            self._air = None
        self.violations.sort(key=lambda v: v.time)
        return self.violations

    def violate(self, violation):
        self.violations.append(violation)
        for o in self.net.observers:
            o.violated(violation)

    def _sample(self):
        now = self.net.now
        for c in self.checks:
            c.sample(now)
        self.net.at(now + self.every_ms, self._sample)

    def _transmitted(self, source, start, end):
        for c in self.checks:
            c.transmitted(source, start, end)

    # --- Scenario events ------------------------------------------------------------------

    def switch_off(self, name):
        """Switch board name off for the rest of the run (power loss, no reboot)."""
        board = self.net.boards[name]
        now = self.net.now
        for o in self.net.observers:
            o.scenario("switch-off", name)
        for c in self.checks:
            c.switched_off(board, now)
        self._off.append(name)
        board.power_loss(off_ms=OFF)
        self._hops = None

    def global_repair(self, info=None):
        """Root: issue the next DODAG version (new parameters info) now."""
        now = self.net.now
        dodag = self.root.routing.dodag
        dodag.set_version(dodag.version + 1, now, info)
        for o in self.net.observers:
            o.scenario("global-repair", dodag.version)
        self.root.node.wake()
        for c in self.checks:
            c.new_version(now)

    def links_changed(self):
        """The scenario changed links: connectivity is computed again."""
        for o in self.net.observers:
            o.scenario("links-changed", None)
        self._hops = None
        for c in self.checks:
            c.links_changed(self.net.now)

    # --- Graph -----------------------------------------------------------------------------

    def alive(self):
        """Return the boards switched on (with an engine), the root included."""
        return [b for b in self.net.boards.values() if b.engine is not None]

    def nodes(self):
        """Return the boards switched on, the root excluded."""
        return [b for b in self.alive() if b is not self.root]

    def hops(self):
        """Return {name: hop count} of the boards connected to the root by usable links."""
        if self._hops is not None:
            return self._hops
        boards = self.net.boards
        on = set(b.name for b in self.alive())
        adj = {}
        medium = self.net.medium
        limit = snr_limit_x10(self.net.sf)
        for src, dst, link in medium.links():
            if src not in on or dst not in on or not link.up:
                continue
            back = medium.get_link(dst, src)
            if back is None or not back.up:
                continue
            if (1 - link.loss) * (1 - back.loss) < USABLE:
                continue
            if min(link.snr, back.snr) * 10 - limit < MARGIN_LOW:
                continue
            adj.setdefault(src, []).append(dst)
        hops = {}
        if self.root.name in on:
            hops[self.root.name] = 0
            frontier = [self.root.name]
            while frontier:
                nxt = []
                for n in frontier:
                    for m in adj.get(n, ()):
                        if m not in hops and m in boards:
                            hops[m] = hops[n] + 1
                            nxt.append(m)
                frontier = nxt
        self._hops = hops
        return hops

    def linked(self, a, b):
        """True if the links a -> b and b -> a exist and are up."""
        medium = self.net.medium
        for s, d in ((a, b), (b, a)):
            link = medium.get_link(s, d)
            if link is None or not link.up:
                return False
        return True

    def preferred(self, board):
        """Return the name of board's preferred parent, None (none, or board off)."""
        if board.engine is None or board is self.root:
            return None
        return board.routing.parents.preferred

    def chain(self, board):
        """Return the depth of board's chain of preferred parents to the root, None if broken."""
        boards = self.net.boards
        seen = set()
        cur = board
        depth = 0
        while cur is not self.root:
            if cur.name in seen:
                return None
            seen.add(cur.name)
            p = self.preferred(cur)
            if p is None:
                return None
            parent = boards.get(p)
            if parent is None or parent.engine is None or not self.linked(cur.name, p):
                return None
            cur = parent
            depth += 1
        return depth


class _Air(MediumObserver):
    """Medium observer of a `Checker`: each transmission, once ended, to the
    checks' `Check.aired`. Only reads: draws nothing, schedules nothing."""

    def __init__(self, checks):
        self.checks = checks
        self._on_air = {}  # source: (frame, receivers)

    def transmitting(self, source, frame, start, end, receivers):
        self._on_air[source] = (frame, [r[0] for r in receivers])

    def ended(self, source, start, end, fates):
        sent = self._on_air.pop(source, None)
        if sent is None:  # began before the checker started
            return
        for c in self.checks:
            c.aired(source, sent[0], start, end, sent[1], fates)


def repair_ms(checker, hops):
    """Repair bound of `Attachment` for a node at hops from the root (ms)."""
    c = checker
    hold = HOLD_IMIN * c.imin_ms + 2 * DESYNC_SLOTS * c.slot_ms
    return c.silence_ms + hold + hops * (c.silence_ms + c.window_ms)


# --- MP11 ---------------------------------------------------------------------------------


class Loops(Check):
    """MP11: no node is ever in a preferred-parent cycle.

    §2 MP11 and §9 (loop freedom): with the root sequence (Babel's
    feasibility condition, L kept across a detach) no loop forms, whatever
    was lost; any cycle sampled is a violation, reported once per episode.
    The bound of about 7 Imin (rank following up to L + 56) holds only
    without the root sequence and is not what the code promises.
    ``episodes`` counts the cycles seen (any length), ``longest`` the longest
    time a node spent in one (ms, as sampled).
    """

    name = "MP11"

    def bind(self, checker):
        super().bind(checker)
        self.since = {}  # name -> first sample in a cycle
        self.reported = set()
        self.episodes = 0
        self.longest = 0

    def cycles(self):
        """Return the cycles of preferred parents among the boards switched on."""
        c = self.checker
        boards = c.net.boards
        state = {}  # name -> 1 on the current path, 2 done
        out = []
        for b in c.nodes():
            if b.name in state:
                continue
            path = []
            cur = b
            while cur is not None and cur.name not in state:
                state[cur.name] = 1
                path.append(cur.name)
                p = c.preferred(cur)
                cur = boards.get(p) if p is not None else None
                if cur is not None and cur.engine is None:
                    cur = None
            if cur is not None and state.get(cur.name) == 1:
                out.append(path[path.index(cur.name) :])
            for n in path:
                state[n] = 2
        return out

    def sample(self, now):
        looped = {}
        for cycle in self.cycles():
            for n in cycle:
                looped[n] = cycle
        for n in list(self.since):
            if n not in looped:
                self.longest = max(self.longest, now - self.since.pop(n))
                self.reported.discard(n)
        for n, cycle in looped.items():
            if n not in self.since:
                self.since[n] = now
                if n == min(cycle):
                    self.episodes += 1
            if n not in self.reported:
                self.reported.update(cycle)
                boards = self.checker.net.boards
                ranks = " ".join("%04x:%d" % (m, boards[m].engine.rank) for m in cycle)
                self.violate(now, cycle, "cycle (ranks %s)" % ranks)

    def finish(self, now):
        for since in self.since.values():
            self.longest = max(self.longest, now - since)

    def stats(self):
        return "cycles %d, longest %.1f s (none allowed)" % (self.episodes, self.longest / 1000)


# --- MP10 ---------------------------------------------------------------------------------


class Attachment(Check):
    """MP10: every connected node is routed within the forming or repair bound.

    Bounds per node, h being its hop count from the root over usable links
    (§9 does not state a forming bound nor a bound for several hops; derived
    from its mechanisms, tolerating one lost frame per hop as the silence
    limit does):

    - per hop, once a neighbour has a route: S + W, W = Imin + 8 slots the
      answer window. The node, detached, takes the best candidate heard in
      the window of a solicitation (answered within Imin, §9), or the first
      one heard afterwards; it solicits once per presence period while it
      has no route. One lost exchange costs at most the next solicitation
      (T + 4 slots of delay) or the next frame of the neighbour (within the
      silence limit S = 2.5 T, which tolerates one loss): S + W covers both;
    - forming, from start: Imin (boot solicitation delay) + h (S + W);
    - repair, from the time the node's chain breaks: S (an idle node
      detects a silent parent at the silence limit, §9 "switch, idle") +
      2 Imin + 8 slots (detach hold, random delays of the poison and the
      solicitation) + h (S + W). The §9 table's "detach + rejoin" figure is
      the no-loss case of one hop.

    ``slowest`` records the longest time a node took to get a route, per
    cause ('start', 'repair'), as sampled.
    """

    name = "MP10"
    START = "start"
    REPAIR = "repair"

    def bind(self, checker):
        super().bind(checker)
        self.since = {}  # name -> (time the route was lost, cause)
        self.routed = set()  # names routed at least once
        self.reported = set()
        self.slowest = {self.START: 0, self.REPAIR: 0}
        self.pending = []
        self.depth = 0  # largest hop count seen

    def bound_ms(self, hops, cause):
        c = self.checker
        if cause == self.START:
            return c.imin_ms + hops * (c.silence_ms + c.window_ms)
        return repair_ms(c, hops)

    def sample(self, now):
        c = self.checker
        hops = c.hops()
        for b in c.nodes():
            n = b.name
            h = hops.get(n)
            if h is not None and h > self.depth:
                self.depth = h
            depth = c.chain(b)
            if depth is not None:
                lost = self.since.pop(n, None)
                if lost is not None:
                    cause = lost[1]
                    self.slowest[cause] = max(self.slowest[cause], now - lost[0])
                self.routed.add(n)
                self.reported.discard(n)
                continue
            if h is None:
                self.since.pop(n, None)  # cut off: no route expected
                self.reported.discard(n)
                continue
            lost = self.since.get(n)
            if lost is None:
                cause = self.REPAIR if n in self.routed else self.START
                lost = (c.started if cause == self.START else now, cause)
                self.since[n] = lost
            bound = self.bound_ms(h, lost[1])
            if now - lost[0] > bound and n not in self.reported:
                self.reported.add(n)
                self.violate(
                    now,
                    (n,),
                    "no route %.1f s after %s at %.1f s, %d hops, bound %.1f s "
                    "(preferred %s, rank %d)"
                    % (
                        (now - lost[0]) / 1000,
                        lost[1],
                        lost[0] / 1000,
                        h,
                        bound / 1000,
                        _name(c.preferred(b)),
                        b.engine.rank,
                    ),
                )

    def finish(self, now):
        # Nodes still without route within their bound: inconclusive, listed.
        hops = self.checker.hops()
        for n, (t, cause) in sorted(self.since.items()):
            if n not in self.reported and n in hops:
                self.pending.append((n, cause, now - t))

    def stats(self):
        depth = self.depth
        out = "forming %.1f s (bound %.1f s at %d hops), repair %.1f s" % (
            self.slowest[self.START] / 1000,
            self.bound_ms(depth, self.START) / 1000,
            depth,
            self.slowest[self.REPAIR] / 1000,
        )
        if self.pending:
            out += ", without route at the end (within bound): %s" % " ".join(
                "%04x" % n for n, _, _ in self.pending
            )
        return out


class VersionWave(Check):
    """MP10 (global repair): connected nodes adopt a new version within the bound.

    §9 (repair times, global repair wave): a hop whose exchange has f
    failed rounds (a frame of the round lost, or every advertisement or
    answer of the newer neighbours suppressed by Trickle) takes at most
    (2^(f+1) - 1) Imin, without detach. Bound per hop (`hop_ms`):
    (2^(max(`LOSSES`, f)+1) - 1) Imin + 8 slots (an advertisement's
    access, as in the answer window), `LOSSES` failed rounds tolerated
    whatever f.

    f is counted for each node X while it has not the version, on the
    medium (`Check.aired`) and from its parent's Trickle counter
    ``suppressed`` (read at the frames' ends and the samples). X's round
    index is the number of its solicitations on air (frames with an empty
    DODAG information message). A round fails, once, when in it:

    - a frame lost at X carried the new version, a finite rank and a DODAG
      information message;
    - X's solicitation that opened it was lost at X's parent at issue;
    - that parent, already of the new version, suppressed an advertisement
      and none of its frames carrying the new version's DODAG information
      reached X intact.

    The parent is the neighbour to watch: an attached node adopts its
    preferred parent's newer information whatever its other neighbours
    do, theirs only when they are candidates in the new version
    (`mesh.dodag`), so a round in which the parent advertised without
    loss does not fail. A loss counts at once, a suppression when the round
    ends (X's next solicitation: its information may still come): while X
    is in round f, the bound for f failed rounds covers that whole round.

    A node whose chain of preferred parents reached the root when the
    version was issued adopts it within the bound per hop after its
    parent at issue (its sampled adoption time; the issue for the root's
    children); it is not judged before that parent adopts (the parent is
    judged itself), unless the parent is switched off or no longer
    connected. Such a node, and a node without chain at issue (its f
    counts only the lost frames): within its depth times the bound per hop
    after the issue (depth: the hops of its chain at issue, else its hop
    count over usable links). ``slowest``: the longest adoption time; over
    the waves, ``most``: the highest count of failed rounds of a node,
    ``above``: the nodes whose count exceeded `LOSSES`, ``quiet``: the
    rounds failed by a parent's suppression (a loss in it or not).
    """

    name = "MP10"
    LOSSES = 2  # failed rounds tolerated per hop whatever the count

    def bind(self, checker):
        super().bind(checker)
        self.issued = None  # (time, version)
        self.depth = {}
        self.parent = {}  # name: preferred parent at issue, chain to the root
        self.adopted = {}  # name: adoption time after the issue (sampled)
        self.reported = set()
        self.solicits = {}  # name: solicitations on air while waiting
        self.lost = {}  # name: rounds with a frame lost (or its solicitation)
        self.quiet = {}  # name: rounds failed by its parent's suppression
        self.heard = {}  # name: rounds in which its parent's information reached it
        self.marks = {}  # name: its parent's suppressions when its round began
        self.bases = {}  # parent: its suppressions when first seen of the version
        self._pending = set()  # parents not seen of the version yet
        self.slowest = 0
        self.waves = 0
        self.most = 0
        self.above = 0
        self.suppressed = 0
        self._ciphers = {}

    def hop_ms(self, failed=0):
        """Bound per hop of a node with failed rounds (ms)."""
        c = self.checker
        rounds = max(self.LOSSES, failed)
        return ((1 << (rounds + 1)) - 1) * c.imin_ms + WINDOW_SLOTS * c.slot_ms

    def failed(self, name):
        """Return the failed rounds counted for name in the current wave."""
        return len(self.lost.get(name, set()) | self.quiet.get(name, set()))

    def new_version(self, now):
        c = self.checker
        self._tally()
        self.issued = (now, c.root.routing.dodag.version)
        self.waves += 1
        hops = c.hops()
        self.depth = {}
        self.parent = {}
        self.adopted = {}
        self.reported = set()
        self.solicits = {}
        self.lost = {}
        self.quiet = {}
        self.heard = {}
        self.marks = {}
        self.bases = {}
        for b in c.nodes():
            d = c.chain(b)
            if d is not None:
                self.parent[b.name] = c.preferred(b)
            self.depth[b.name] = d if d is not None else hops.get(b.name)
        self._pending = set(self.parent.values())
        self._observe()

    def _waiting(self, address, version):
        b = self.checker.net.boards.get(address)
        if b is None or b is self.checker.root or b.engine is None or b.routing is None:
            return False
        return b.routing.dodag.version != version

    def _suppressed(self, address):
        """Return the Trickle counter ``suppressed`` of a board, None if it is off."""
        b = self.checker.net.boards.get(address)
        if b is None or b.engine is None or b.routing is None:
            return None
        return b.routing.dodag.trickle.suppressed

    def _observe(self):
        """Record the counter of each parent seen of the version for the first time."""
        if not self._pending:
            return
        version = self.issued[1]
        boards = self.checker.net.boards
        for p in list(self._pending):
            b = boards.get(p)
            if b is not None and b.engine is not None and b.routing is not None:
                if b.routing.dodag.version == version:
                    self.bases[p] = b.routing.dodag.trickle.suppressed
                    self._pending.discard(p)

    def _quiet(self, name, r):
        """True if name's parent suppressed an advertisement of the version in name's
        round r, its information not heard by name in it (r ending now)."""
        p = self.parent.get(name)
        if p not in self.bases or r in self.heard.get(name, ()):
            return False
        count = self._suppressed(p)
        mark = self.marks.get(name)
        base = self.bases[p] if mark is None else max(mark, self.bases[p])
        return count is not None and count > base

    def _open(self, frame):
        return decode_frame({}, frame, (self.checker.net.key,), self._ciphers) or ()

    def aired(self, source, frame, start, end, receivers, fates):
        if self.issued is None:
            return
        self._observe()
        version = self.issued[1]
        messages = None
        if self._waiting(source, version):
            messages = self._open(frame)
            if any(m.port == DODAG_INFO and not len(m.payload) for m in messages):
                r = self.solicits.get(source, 0)
                if self._quiet(source, r):
                    self.quiet.setdefault(source, set()).add(r)
                p = self.parent.get(source)
                self.marks[source] = self._suppressed(p) if p in self.bases else None
                self.solicits[source] = r + 1
                if p in receivers and fates[receivers.index(p)] != OK:
                    self.lost.setdefault(source, set()).add(r + 1)
        info = None
        for dst, fate in zip(receivers, fates):
            if fate == OK and self.parent.get(dst) != source:
                continue
            if not self._waiting(dst, version):
                continue
            if info is None:
                try:
                    h = decode_header(frame, len(frame))
                except FormatError:
                    return
                if h.dodag_version != version or h.rank == RANK_INFINITE:
                    return
                if messages is None:
                    messages = self._open(frame)
                info = any(m.port == DODAG_INFO and len(m.payload) for m in messages)
                if not info:
                    return
            r = self.solicits.get(dst, 0)
            if fate == OK:  # from its parent
                self.heard.setdefault(dst, set()).add(r)
            else:
                self.lost.setdefault(dst, set()).add(r)

    def sample(self, now):
        if self.issued is None:
            return
        self._observe()
        t0, version = self.issued
        c = self.checker
        hops = c.hops()
        boards = c.net.boards
        root = c.root.name
        for b in c.nodes():
            n = b.name
            if n in self.adopted:
                continue
            if b.routing.dodag.version == version:
                self.adopted[n] = now - t0
                self.slowest = max(self.slowest, now - t0)
                continue
            if n not in hops or n in self.reported:
                continue
            failed = self.failed(n)
            hop = self.hop_ms(failed)
            p = self.parent.get(n)
            if p is not None and p != root and p not in self.adopted:
                parent = boards.get(p)
                if parent is not None and parent.engine is not None and p in hops:
                    continue  # judged once its parent adopts
                p = None  # the parent is gone: judged on its depth
            if p is None:
                depth = self.depth.get(n) or hops[n]
                if now - t0 <= depth * hop:
                    continue
                how = "depth %d, %d failed rounds, bound %d x %.1f s" % (
                    depth,
                    failed,
                    depth,
                    hop / 1000,
                )
            else:
                since = 0 if p == root else self.adopted[p]
                if now - t0 - since <= hop:
                    continue
                how = "parent %s %s at %.1f s, %d failed rounds, hop bound %.1f s" % (
                    _name(p),
                    "issued it" if p == root else "adopted it",
                    since / 1000,
                    failed,
                    hop / 1000,
                )
            self.reported.add(n)
            self.violate(
                now,
                (n,),
                "version %d not adopted %.1f s after issue: %s (version %d, preferred %s, "
                "rank %d)"
                % (
                    version,
                    (now - t0) / 1000,
                    how,
                    b.routing.dodag.version,
                    _name(c.preferred(b)),
                    b.engine.rank,
                ),
            )

    def _tally(self):
        for n in set(self.lost) | set(self.quiet) | set(self.solicits):
            f = self.failed(n)
            self.most = max(self.most, f)
            if f > self.LOSSES:
                self.above += 1
            self.suppressed += len(self.quiet.get(n, ()))

    def finish(self, now):
        self._tally()

    def stats(self):
        if not self.waves:
            return ""
        return (
            "wave %.1f s (%.1f Imin; bound per hop %.1f s up to %d failed rounds; "
            "most failed rounds %d, hops above %d: %d, rounds failed by a parent's "
            "suppression %d)"
            % (
                self.slowest / 1000,
                self.slowest / self.checker.imin_ms,
                self.hop_ms() / 1000,
                self.LOSSES,
                self.most,
                self.LOSSES,
                self.above,
                self.suppressed,
            )
        )


# --- MP5 ----------------------------------------------------------------------------------


class Delivery(Check):
    """MP5: no silent class 1 loss; messages go through `submit`.

    Each message is a class 1 message to the root on port, its payload
    unique (`payload`). At the end of the run, every message submitted
    before the end minus drain_ms must be: delivered to the root (its
    inbox; the root listens on port), refused at submission, or reported
    failed to its sender (``Board.failures``). Not counted (§2 MP5, §12
    exceptions): the messages of a board switched off (the sender is gone)
    and those a switched-off relay held a copy of when it died, unless they
    arrive anyway (a relay rebooting after acknowledging; here it never
    comes back); and those failed by a relay cut off from the root while
    their origin is cut off too (no usable path to the root from either
    when the relay fails it: the error cannot travel, the partition
    counterexample of the TLA+ `DODAG_line_partition_MP5Live`), counted
    ``partition`` (when no drop of their error is recorded, below).

    A relay that fails a forwarded message keeps its error (§12 error of an
    upward message): direct to the origin when it hears it, else held and
    dropped at the end of its holding unless the origin is heard meanwhile;
    a direct error the origin never acknowledges is dropped once its fresh
    attempts end. Each such drop of an error about a message on port is
    recorded (``dropped``: (origin, sequence) -> [(time, relay, path,
    heard, routed)]): path ``held`` (end of the holding) or ``unanswered``
    (direct, its fresh attempts ended); heard, the relay heard the origin
    since it failed the message (its neighbour entry); routed, the origin
    had a route at the drop (finite rank and grounded, its own view). A
    message whose error was dropped this way, unheard over the holding or
    unanswered, is counted apart (``at_relay``), not as a violation: the
    MP5 exception of §2 and §12 (the failure is explicit at the relay,
    which knows no downward route). Sub-counts: ``at_relay_unanswered``,
    and ``at_relay_routed`` (held, the origin routed at the drop: the far
    origin with a route of the accepted limit). An error held to the end
    although the relay heard the origin since the failure is a silent
    loss (``lost``), whatever the partition: that origin could have had
    its error, one hop away.

    The root forwards an error it receives about a message to its origin,
    only to one among its neighbours until downward routing exists (§10):
    any other it drops at once, without route. Such a message, whose error
    reached the root and not its sender, is counted apart (``at_root``),
    not as a violation. No node running this code sends the root such an
    error (a relay's error stays local), so ``at_root`` stays 0; kept for
    records and for the errors of downward routing.

    Copies delivered more than once (§2 MP5 exceptions, §12 duplicates: a
    copy arriving after the root's duplicate window) are counted
    (``duplicates``: deliveries beyond the first), not a violation.

    ``outcomes`` lists the outcome of each message counted (its submission
    time and its key in ``counts``), for the accounting of an overload run
    (`overload`).

    For the diagnosis of a violation, the failures of forwarded messages
    by relays are recorded (``relayed``: payload -> (time, relay, reason,
    cut off)), by wrapping each board's ``Reliable.fail`` (the wrapper
    calls it unchanged), which records the drops of errors above too.

    The failures reported to the senders (``Board._failed``, wrapped the
    same way) are split by the state of their origin (``failures``):
    ``detached``, the origin was detached when it submitted the message or
    detached since; otherwise ``connected``, the origin connected to the
    root by usable links when the message failed (a failure the graph did
    not force), or ``cut_off``.
    """

    name = "MP5"

    def __init__(self, port, drain_ms, size=10):
        self.port = port
        self.drain_ms = drain_ms
        self.size = size
        self.sent = []  # (time, board name, sequence or refusal, payload)
        self.root_errors = set()  # (origin, sequence) of the errors heard by the root
        self.lost_with = {}  # payload -> relay switched off holding it
        self.off = set()
        self.counts = {}
        self.relayed = {}
        self.dropped = {}  # (origin, sequence) -> [(time, relay, path, heard, routed)]
        self._failed_at = {}  # (relay, origin, sequence) -> time the relay failed it
        self.outcomes = []  # (submission time, outcome key of ``counts``), at the end
        self.failures = {"connected": 0, "detached": 0, "cut_off": 0}
        self._detaches = {}  # (board name, sequence) -> its detaches at submission, None: detached

    def bind(self, checker):
        super().bind(checker)
        for b in checker.alive():
            if b is not checker.root:
                self._watch(b)
                self._watch_failures(b)
        engine = checker.root.engine
        reliable = engine.reliable

        def on_error(origin, msg, header):
            try:
                _, _, failed, _, port, seq = decode_error(bytes(msg.payload))
            except ValueError:
                failed = None
            if failed is not None and port == self.port:
                self.root_errors.add((failed, seq))
            reliable.on_error(origin, msg, header)

        engine.bind_mesh(ERROR, on_error)

    def _watch(self, board):
        reliable = board.engine.reliable
        fail = reliable.fail

        def watched(slot, msg, reason, hop, now):
            if msg.port == self.port and msg.origin is not None:
                hops = self.checker.hops()
                cut = board.name not in hops and msg.origin not in hops
                self.relayed[bytes(msg.payload)] = (now, board.name, reason, cut)
                self._failed_at[(board.name, msg.origin, msg.seq)] = now
            elif msg.port == ERROR and msg.mode == LINK_LOCAL:
                self._drop(board, msg, reason, now)  # a relay's error: dropped
            return fail(slot, msg, reason, hop, now)

        reliable.fail = watched

    def _drop(self, board, msg, reason, now):
        # Record board dropping its error msg, if about a message on port.
        try:
            _, _, origin, _, port, seq = decode_error(bytes(msg.payload))
        except ValueError:
            return
        if port != self.port:
            return
        since = self._failed_at.get((board.name, origin, seq))
        n = board.engine.neighbours.get(origin)
        heard = since is not None and n is not None and n.heard is not None and n.heard >= since
        path = "unanswered" if reason == UNREACHABLE else "held"
        record = (now, board.name, path, heard, self._routed(origin))
        self.dropped.setdefault((origin, seq), []).append(record)

    def _routed(self, address):
        # address has a route, its own view: finite rank and grounded.
        for b in self.checker.alive():
            if b.address == address:
                routing = b.routing
                if routing is None:
                    return False
                p = routing.parents
                return p.rank != RANK_INFINITE and p.grounded
        return False

    def _watch_failures(self, board):
        failed = board._failed

        def watched(dest, port, seq, reason):
            if port == self.port:
                self._failure(board, seq)
            return failed(dest, port, seq, reason)

        board._failed = watched
        board.engine.on_failure(watched)

    def _failure(self, board, seq):
        # Split one failure reported to board (`failures`).
        detached = False
        if (board.name, seq) in self._detaches:
            at = self._detaches[(board.name, seq)]
            routing = board.routing
            detached = at is None or (routing is not None and routing.parents.detaches > at)
        if detached:
            key = "detached"
        elif board.name in self.checker.hops():
            key = "connected"
        else:
            key = "cut_off"
        self.failures[key] += 1

    def _detached(self, board):
        # Detaches of board so far, None while it is detached (or without routing).
        routing = board.routing
        if routing is None or routing.parents.rank == RANK_INFINITE:
            return None
        return routing.parents.detaches

    def payload(self, board):
        """Return a unique payload of `size` bytes (origin 2 B, number 4 B, padding)."""
        n = len(self.sent)
        p = bytearray(self.size)
        a = board.address
        p[0] = a >> 8
        p[1] = a & 0xFF
        for i in range(4):
            p[2 + i] = (n >> (24 - 8 * i)) & 0xFF
        return bytes(p)

    def submit(self, board):
        """Submit one class 1 message from board to the root; return its sequence or refusal."""
        payload = self.payload(board)
        result = board.submit(self.port, 1, ROOT, payload)
        self.sent.append((self.checker.net.now, board.name, result, payload))
        if result is not None and result >= 0:
            self._detaches[(board.name, result)] = self._detached(board)
        return result

    def switched_off(self, board, now):
        self.off.add(board.name)
        if board.engine is None:
            return
        for _, msg in board.engine.queue.select(lambda m: m.cls and m.port == self.port, True):
            self.lost_with[bytes(msg.payload)] = board.name

    def _copies(self, payload):
        out = []
        for b in self.checker.alive():
            for _, msg in b.engine.queue.select(lambda m: m.port == self.port, True):
                if bytes(msg.payload) == payload:
                    out.append(b.name)
        return out

    def finish(self, now):
        c = self.checker
        delivered = set()
        duplicates = 0
        for r in c.root.inbox:
            if r[2] == self.port:
                if r[3] in delivered:
                    duplicates += 1
                delivered.add(r[3])
        failed = {}
        for b in c.net.boards.values():
            failed[b.name] = set(f[3] for f in b.failures if f[2] == self.port)
        counts = {
            "submitted": 0,
            "delivered": 0,
            "refused": 0,
            "failed": 0,
            "at_root": 0,
            "at_relay": 0,
            "at_relay_routed": 0,
            "at_relay_unanswered": 0,
            "exempt": 0,
            "partition": 0,
            "late": 0,
            "lost": 0,
            "duplicates": duplicates,
        }
        self.outcomes = []
        for t, name, seq, payload in self.sent:
            if t > now - self.drain_ms:
                counts["late"] += 1
                continue
            counts["submitted"] += 1
            if payload in delivered:
                key = "delivered"
            elif seq < 0:
                key = "refused"
            elif seq in failed[name]:
                key = "failed"
            elif (name, seq) in self.root_errors:
                key = "at_root"
            else:
                drops = self.dropped.get((name, seq), ())
                silent = [d for d in drops if d[2] == "held" and d[3]]
                if drops and not silent:
                    key = "at_relay"
                    if any(d[2] == "unanswered" for d in drops):
                        counts["at_relay_unanswered"] += 1
                    elif any(d[4] for d in drops):
                        counts["at_relay_routed"] += 1
                elif name in self.off or payload in self.lost_with:
                    key = "exempt"
                elif not drops and payload in self.relayed and self.relayed[payload][3]:
                    key = "partition"
                else:
                    key = "lost"
            counts[key] += 1
            self.outcomes.append((t, key))
            if key == "lost":
                where = "copies at: %s" % (
                    " ".join("%04x" % n for n in self._copies(payload)) or "none"
                )
                relayed = self.relayed.get(payload)
                if relayed is not None:
                    where += "; failed by %04x at %.1f s (reason %d), error lost" % (
                        relayed[1],
                        relayed[0] / 1000,
                        relayed[2],
                    )
                for d in self.dropped.get((name, seq), ()):
                    if d[2] == "held" and d[3]:
                        where += (
                            "; its error dropped by %04x at %.1f s at the end of its "
                            "holding, the origin heard since the failure" % (d[1], d[0] / 1000)
                        )
                self.violate(
                    now,
                    (name,),
                    "class 1 message %s seq %d submitted at %.1f s neither delivered nor "
                    "failed (%s)" % (_hex(payload), seq, t / 1000, where),
                )
        self.counts = counts

    def stats(self):
        k = self.counts
        if not k:
            return ""
        f = self.failures
        split = ""
        if f["connected"] or f["detached"] or f["cut_off"]:
            split = " (origin connected %(connected)d, detached %(detached)d, cut off %(cut_off)d)"
            split = split % f
        return (
            "class 1: %(submitted)d submitted, %(delivered)d delivered, %(failed)d failed" % k
            + split
            + ", %(refused)d refused, %(at_root)d failed at a relay (error at the root), "
            "%(at_relay)d failed at a relay (error dropped there: origin routed "
            "%(at_relay_routed)d, unanswered %(at_relay_unanswered)d), "
            "%(exempt)d exempt, %(partition)d failed in a partition, %(lost)d silent; "
            "%(duplicates)d duplicates delivered" % k
        )


# --- MP9 ----------------------------------------------------------------------------------


class DutyCycle(Check):
    """MP9: no board transmits more than its budget in any duty-cycle window.

    §6: a charge counts for at least one window W (60 bins of 60 s plus the
    current bin, in the EU profile) and a transmission starts only if the
    window's use plus its time on air fits the allowance (at most the budget,
    90 % of the profile's limit: 324 s per hour in the EU profile). Hence,
    for every transmission starting at t, the transmissions of its board
    starting in [t - W, t] last at most the budget in total. Measured from
    the medium's transmit times, not from the cores' accounting. W and the
    budget are the network's (`sim.net.Network` ``window_ms``,
    ``budget_ms``), the profile's by default. A board that loses power
    restarts with an empty window (§6, accepted): not supported here (no
    reboot in these runs). ``busiest``: (time on air in a window, board).
    """

    name = "MP9"

    def bind(self, checker):
        super().bind(checker)
        net = checker.net
        self.window = net.window_ms if net.window_ms else net.profile.window_ms()
        self.budget = net.budget_ms if net.budget_ms else net.profile.budget_ms()
        self.recent = {}  # source -> [starts, durations, first index, total]
        self.reported = set()
        self.busiest = (0, None)

    def transmitted(self, source, start, end):
        r = self.recent.get(source)
        if r is None:
            r = [[], [], 0, 0]
            self.recent[source] = r
        starts, durations, first, total = r
        while first < len(starts) and starts[first] < start - self.window:
            total -= durations[first]
            first += 1
        if first > 64:  # drop the expired entries now and then
            del starts[:first]
            del durations[:first]
            first = 0
        starts.append(start)
        durations.append(end - start)
        total += end - start
        r[2] = first
        r[3] = total
        if total > self.busiest[0]:
            self.busiest = (total, source)
        if total > self.budget and source not in self.reported:
            self.reported.add(source)
            self.violate(
                start,
                (source,),
                "%d ms on air in the window of %d s before this transmission > budget %d ms"
                % (total, self.window // 1000, self.budget),
            )

    def stats(self):
        total, source = self.busiest
        return "busiest %s: %.1f s on air in a window (budget %.1f s)" % (
            _name(source),
            total / 1000,
            self.budget / 1000,
        )


# --- MP13 ---------------------------------------------------------------------------------


class Resources(Check):
    """MP13: tables and queues within their bounds (§12 queues and resources, §9).

    Bounds (defaults: the cores' configured sizes): neighbour table 64
    entries (§9), parent set 3 (§9), duplicate cache 128 (256 at the root,
    ``root_duplicates``; §12), transmit
    queue 64 messages (§12), per-address counters 32 (§13), root
    acknowledgement batch 8 entries and 24 lazy ones of presence frames
    (32 waiting, §12, §16). ``highest``: the largest value
    seen of each.
    """

    name = "MP13"

    def __init__(
        self,
        neighbours=CAPACITY,
        parents=PARENT_SET,
        duplicates=DUPLICATES,
        root_duplicates=ROOT_DUPLICATES,
        queue=QUEUE_SIZE,
        senders=SENDERS,
        batch=ACK_BATCH + LAZY_BATCH,
    ):
        self.bounds = {
            "neighbours": neighbours,
            "parents": parents,
            "duplicates": duplicates,
            "root_duplicates": root_duplicates,
            "queue": queue,
            "senders": senders,
            "batch": batch,
        }
        self.highest = dict((k, 0) for k in self.bounds)

    def bind(self, checker):
        super().bind(checker)
        self.reported = set()

    def sample(self, now):
        for b in self.checker.alive():
            e = b.engine
            sizes = {
                "neighbours": len(e.neighbours),
                "parents": len(b.routing.parents.members()),
                "root_duplicates" if b is self.checker.root else "duplicates": len(
                    e.reliable.duplicates
                ),
                "queue": e.queue.messages(),  # the reserve (own DODAG information, presence) apart
                "senders": len(e.senders),
                # root batch and lazy entries (no accessor)
                "batch": len(e.reliable._batch) + len(e.reliable._lazy),
            }
            for k, v in sizes.items():
                if v > self.highest[k]:
                    self.highest[k] = v
                if v > self.bounds[k] and (b.name, k) not in self.reported:
                    self.reported.add((b.name, k))
                    self.violate(now, (b.name,), "%s %d > bound %d" % (k, v, self.bounds[k]))

    def stats(self):
        return "highest " + ", ".join(
            "%s %d/%d" % (k, self.highest[k], self.bounds[k]) for k in sorted(self.bounds)
        )


# --- Overload: recovery -----------------------------------------------------------------


class Recovery(Check):
    """Overload criterion: the network has recovered by a deadline after the load peak.

    An overload case (the hidden-root star at the §15 load, beyond its
    capacity) may lose routes and messages during the burst, but not its
    recovery once the load is back to the steady rate. after_ms: the end of
    the overload (the burst minute, or a later scenario event). Deadline:
    after_ms + D + R, D the time a node takes to leave a parent link whose
    acknowledgements stopped at after_ms (§9 repair times, "left with
    traffic, last candidate relay", the longest of them: the silence limit,
    then the next selection at the latest at the parent's next presence,
    1.1 T: 3.6 T), R the repair bound of `Attachment` at the largest hop
    count seen (detach, hold, rejoin hop by hop: the subtree detached when
    its parent leaves follows). At SF8 (T 30 s) and 2 hops: 108 + 239 s,
    11.6 T. At the first sample from the deadline, every board switched on
    and not routed at any sample after after_ms (its outage began before
    the overload ended, or with the event that ended it) must be:

    - connected to the root (usable links): routed (`Checker.chain`), the
      relays included;
    - cut off: detached (no preferred parent, rank 255): no rootless
      structure.

    A board routed again after after_ms and without a route at the
    deadline is in an ordinary repair, which `Attachment` judges (MP10,
    its bound applies after the deadline too): not a failure here.
    ``unrouted`` counts the boards neither routed nor, cut off, detached
    at the deadline, ``repairing`` those of them routed again after
    after_ms: information, the count of a single-instant rule.

    At the end of the run, no class 1 or 2 message left in any queue
    (waiting or held included, `queued`): nothing still circulating;
    ``copies`` counts those left, ``nodes`` names the boards holding them.
    The suite (`tests/large.py`) stops its submissions a drain of 5 periods
    before its planned end, then goes on, still without submissions, while
    anything is queued, for at most 5 more periods: the error of a message
    failed late outlives the drain (the message's holding of 2 periods,
    MP15; its error's holding while the origin is unheard, 2 more; then its
    direct error's attempts and fresh ones, up to 2 more; their retries).
    ``deadline`` is known from the first sample at or after after_ms; a run
    ending before it is judged at its end.
    """

    name = "recovery"

    def __init__(self, after_ms):
        self.after_ms = after_ms
        self.deadline = None
        self.depth = 0
        self.checked = None  # time of the route check
        self.routed = 0
        self.detached = 0
        self.unrouted = 0
        self.repairing = 0
        self.copies = 0
        self.nodes = []  # names of the boards with messages queued at the end
        self.since_end = set()  # names routed at a sample after after_ms

    def detect_ms(self):
        """D: a parent link left after its last acknowledgement (§9: 3.6 T)."""
        c = self.checker
        return c.silence_ms + c.period_ms * (100 + JITTER_PERCENT) // 100

    def sample(self, now):
        c = self.checker
        if self.checked is not None:
            return
        hops = c.hops()
        depth = max(hops.values()) if hops else 0
        if depth > self.depth:
            self.depth = depth
        if now > self.after_ms:
            for b in c.nodes():
                if b.name not in self.since_end and c.chain(b) is not None:
                    self.since_end.add(b.name)
        if self.deadline is None and now >= self.after_ms:
            self.deadline = self.after_ms + self.detect_ms() + repair_ms(c, self.depth)
        if self.deadline is not None and now >= self.deadline:
            self._routes(now)

    def _routes(self, now):
        c = self.checker
        self.checked = now
        hops = c.hops()
        for b in c.nodes():
            if c.chain(b) is not None:
                self.routed += 1
                continue
            p = c.preferred(b)
            rank = b.engine.rank
            connected = b.name in hops
            if not connected and p is None and rank == RANK_INFINITE:
                self.detached += 1
                continue
            self.unrouted += 1
            if b.name in self.since_end:
                self.repairing += 1  # an outage begun after the overload: MP10's
                continue
            if p is None and rank == RANK_INFINITE:
                what = "connected, no route"
            else:
                what = "rootless (preferred %s, rank %d)" % (_name(p), rank)
                if not connected:
                    what = "cut off, " + what
            self.violate(
                now,
                (b.name,),
                "not recovered at %.1f s, %.1f s after the overload ended at %.1f s, "
                "not routed since: %s"
                % (now / 1000, (now - self.after_ms) / 1000, self.after_ms / 1000, what),
            )

    def queued(self):
        """Return [(board, [(slot, msg)])], the boards switched on holding class 1/2 messages.

        Waiting and held messages included: what `finish` wants empty.
        """
        out = []
        for b in self.checker.alive():
            held = b.engine.queue.select(lambda m: m.cls, True)
            if held:
                out.append((b, held))
        return out

    def finish(self, now):
        if self.checked is None:
            self._routes(now)
        for b, held in self.queued():
            self.copies += len(held)
            self.nodes.append(b.name)
            ports = sorted(set(m.port for _, m in held))
            self.violate(
                now,
                (b.name,),
                "%d class 1/2 messages still queued at the end (ports %s)"
                % (len(held), " ".join(str(p) for p in ports)),
            )

    def stats(self):
        if self.deadline is None:
            return "overload end %.1f s not reached" % (self.after_ms / 1000)
        return (
            "overload ended %.1f s, deadline %.1f s (left %.1f s + repair %.1f s at %d hops), "
            "checked %.1f s: %d routed, %d cut off and detached, %d neither (%d routed "
            "since the end: repairs, MP10's); %d messages queued at the end"
            % (
                self.after_ms / 1000,
                self.deadline / 1000,
                self.detect_ms() / 1000,
                repair_ms(self.checker, self.depth) / 1000,
                self.depth,
                self.checked / 1000,
                self.routed,
                self.detached,
                self.unrouted,
                self.repairing,
                self.copies,
            )
        )


# --- Grounding ----------------------------------------------------------------------------


class Floats(Check):
    """False floats: losses of grounding with no scenario event to cause them (§9).

    Counted, never a violation. A loss of grounding of a node
    (`Parents.floats`: G ran out without advance of its root sequence, its
    preferred parent floating, or a detach) is **false** when the root is
    on and no scenario event (a board switched off, links changed, a new
    DODAG version) happened within the node's G (`Parents.ground_ms`, at
    its rank when sampled) before it: the root sequence kept flowing, lost
    frames alone kept it from the node. Lossy links set from the start are
    no event: their floats are false. Read at each sample (several losses
    between two samples counted from the counter): ``count``, ``by_g``
    (those whose G ran out, the node's own loss, as opposed to a parent
    floating or a detach), ``nodes`` (in order of their first false
    float), ``ungrounded_ms`` (node-ms from each false float to the
    node's next grounding, the switch-off or the end, at the sampling
    resolution), ``longest`` (ms); at the end, the solicitations sent by
    the nodes (``solicits``), among them those one presence period before
    G runs out (``ground_solicits``, `mesh.dodag`).
    """

    name = "grounding"
    SHOWN = 8  # nodes listed in `stats`

    def bind(self, checker):
        super().bind(checker)
        self.count = 0
        self.by_g = 0
        self.nodes = []
        self.ungrounded_ms = 0
        self.longest = 0
        self.solicits = 0
        self.ground_solicits = 0
        self._event_at = None  # last scenario event
        self._floats = {}  # name -> `Parents.floats` at the last sample
        self._since = {}  # name -> start of its false float, until grounded again

    def switched_off(self, board, now):
        self._event_at = now
        self._ended(board.name, now)
        self._solicits(board)

    def new_version(self, now):
        self._event_at = now

    def links_changed(self, now):
        self._event_at = now

    def sample(self, now):
        c = self.checker
        root_on = c.root.engine is not None
        event = self._event_at
        for b in c.nodes():
            n = b.name
            p = b.routing.parents
            if p.grounded and n in self._since:
                self._ended(n, now)
            floats = p.floats
            new = floats - self._floats.get(n, 0)
            self._floats[n] = floats
            if new <= 0 or not root_on:
                continue
            at = p.ungrounded_at
            if at is None:
                at = now  # grounded again since
            if event is not None and at - event < p.ground_ms():
                continue
            self.count += new
            if n not in self.nodes:
                self.nodes.append(n)
            seq = p.sequence_at
            if at != now and seq is not None and at == seq + p.ground_ms():
                self.by_g += 1
            if not p.grounded and n not in self._since:
                self._since[n] = at

    def _ended(self, name, now):
        since = self._since.pop(name, None)
        if since is not None:
            d = now - since
            self.ungrounded_ms += d
            if d > self.longest:
                self.longest = d

    def _solicits(self, board):
        k = board.routing.dodag.counters
        self.solicits += k.solicits
        self.ground_solicits += k.ground_solicits

    def finish(self, now):
        for n in list(self._since):
            self._ended(n, now)
        for b in self.checker.nodes():
            self._solicits(b)

    def stats(self):
        out = "false floats %d (G ran out %d), %.1f node-s ungrounded, longest %.1f s" % (
            self.count,
            self.by_g,
            self.ungrounded_ms / 1000,
            self.longest / 1000,
        )
        if self.nodes:
            shown = " ".join("%04x" % n for n in self.nodes[: self.SHOWN])
            more = len(self.nodes) - self.SHOWN
            out += " (%s%s)" % (shown, " +%d" % more if more > 0 else "")
        return out + "; solicitations %d, %d before G runs out" % (
            self.solicits,
            self.ground_solicits,
        )


# --- Metrics -----------------------------------------------------------------------------


class Detaches(Check):
    """Detaches of relays and of leaves (§9 poisoning): counted, never a violation.

    Each node's detach (``Parents._detach``, wrapped: the wrapper calls it
    unchanged) from an attached state is recorded in ``records``: (time,
    node, children, connected, event). children: the nodes switched on
    whose preferred parent the node is at that time (a **relay** has some,
    a **leaf** none); connected: the node is connected to the root by
    usable links; event: a scenario event (a board switched off, links
    changed, a new DODAG version) happened within the node's G before.
    ``relay``, ``leaf``: the detaches of each kind; ``relay_false``: the
    relay detaches of a connected node without event (a subtree the graph
    still held, detached).
    """

    name = "detaches"

    def bind(self, checker):
        super().bind(checker)
        self.records = []
        self.relay = 0
        self.leaf = 0
        self.relay_false = 0
        self._event_at = None
        for b in checker.nodes():
            if b.routing is not None:
                self._watch(b)

    def _watch(self, board):
        parents = board.routing.parents
        detach = parents._detach

        def watched(now):
            if parents.rank != RANK_INFINITE:
                self._record(board, parents, now)
            return detach(now)

        parents._detach = watched

    def _record(self, board, parents, now):
        c = self.checker
        name = board.name
        children = 0
        for b in c.nodes():
            if c.preferred(b) == name:
                children += 1
        connected = name in c.hops()
        event = self._event_at is not None and now - self._event_at < parents.ground_ms()
        self.records.append((now, name, children, connected, event))
        if children:
            self.relay += 1
            if connected and not event:
                self.relay_false += 1
        else:
            self.leaf += 1

    def switched_off(self, board, now):
        self._event_at = now

    def new_version(self, now):
        self._event_at = now

    def links_changed(self, now):
        self._event_at = now

    def stats(self):
        return "relay %d (%d connected without event), leaf %d" % (
            self.relay,
            self.relay_false,
            self.leaf,
        )


class Acknowledgements(Check):
    """Passive acknowledgements and the duplicates of slow forwards: counted, never a violation.

    Each node's ``Reliable.overheard`` (wrapped, called unchanged): a class
    1 message of a pending slot overheard as its next hop forwards it, that
    next hop not the root, is a passive acknowledgement (``passive``); it
    is **late** (``late``) when the slot's relay timeout has already fired
    (the slot waits for its retry delay or its access, or is held): the
    forward came after the sender gave up waiting, which made it retry.
    Each node's ``engine.repeated`` (a class 1/2 copy dropped as a
    duplicate, `mesh.link`; the root apart): ``duplicates``, among them
    ``spurious``, those arriving while the node's own copy has not gone on
    air yet (its ``Reliable.sent`` wrapped too): retries made because the
    node forwarded too slowly, not because an acknowledgement was lost.
    In that wrapper too: the attempts of a class 1 upward message to a
    link destination other than the node's next hop for it when the frame
    goes on air (``engine.next_hop``, None included: a queued message
    keeps its hop for its remaining attempts after a parent switch),
    ``stale_hop``, and the distinct messages concerned, network-wide
    (``stale_messages``, their identities).
    """

    name = "acks"

    def bind(self, checker):
        super().bind(checker)
        self.passive = 0
        self.late = 0
        self.duplicates = 0
        self.spurious = 0
        self.stale_hop = 0
        self.stale_messages = set()
        for b in checker.nodes():
            self._watch(b)

    def _watch(self, board):
        engine = board.engine
        reliable = engine.reliable
        overheard = reliable.overheard
        sent = reliable.sent
        repeated = engine.repeated
        own = engine.address
        on_air = set()  # identities of the class 1/2 messages this node sent

        def watched_overheard(header, messages, now):
            source = header.source
            if reliable._keys and source != ROOT:
                for m in messages:
                    if not m.cls:
                        continue
                    slot = reliable._keys.get(identity(m, source, header.dest))
                    if slot is not None and reliable._hop[slot] == source:
                        self.passive += 1
                        if reliable._state[slot] != _PENDING:
                            self.late += 1
            return overheard(header, messages, now)

        def watched_sent(sel, counter, now):
            dest = sel.dest
            for j in range(sel.count):
                m = sel.messages[j]
                if m.cls:
                    key = identity(m, own, dest)
                    if key is not None:
                        on_air.add(key)
                    if m.cls == 1 and (m.mode == UPWARD or m.mode == FIRST_HOP):
                        route = engine.next_hop
                        if dest != (route(m) if route is not None else None):
                            self.stale_hop += 1
                            self.stale_messages.add(key)
            return sent(sel, counter, now)

        def watched_repeated(msg, header, now):
            self.duplicates += 1
            key = identity(msg, header.source, header.dest)
            if key is not None and key not in on_air:
                for _, m in engine.queue.select(_classed, True):
                    if identity(m, own, BROADCAST) == key:
                        self.spurious += 1
                        break
            return repeated(msg, header, now)

        reliable.overheard = watched_overheard
        reliable.sent = watched_sent
        engine.repeated = watched_repeated

    def stats(self):
        return (
            "passive %d, late %d; duplicates at the nodes %d, %d before the copy went on air; "
            "upward attempts to a hop other than the next hop %d (%d messages)"
            % (
                self.passive,
                self.late,
                self.duplicates,
                self.spurious,
                self.stale_hop,
                len(self.stale_messages),
            )
        )


def _classed(msg):
    return msg.cls


class Errors(Check):
    """Error traffic (port 4, §12): counted, never a violation.

    Summed over the boards, the root included, from their link counters
    since boot (`mesh.link.Counters`; a board switched off is read at its
    switch-off): the error messages transmitted, every attempt counted
    (``transmissions``, ``tx_messages`` of port 4), the errors sent to
    their origin link-local (``direct``, ``errors_direct``) and those
    dropped (``dropped``, ``errors_dropped``). Transmissions per direct
    error: the attempts each one took, the retries of errors whose
    acknowledgements were lost.
    """

    name = "errors"

    def bind(self, checker):
        super().bind(checker)
        self.transmissions = 0
        self.direct = 0
        self.dropped = 0
        self._off = [0, 0, 0]  # the same, of the boards switched off

    def _add(self, totals, engine):
        c = engine.counters
        totals[0] += c.tx_messages[ERROR]
        totals[1] += c.errors_direct
        totals[2] += c.errors_dropped

    def switched_off(self, board, now):
        if board.engine is not None:
            self._add(self._off, board.engine)

    def finish(self, now):
        totals = list(self._off)
        for b in self.checker.alive():
            self._add(totals, b.engine)
        self.transmissions, self.direct, self.dropped = totals

    def stats(self):
        return "transmissions %d, sent direct %d, dropped %d" % (
            self.transmissions,
            self.direct,
            self.dropped,
        )


class RootChildren(Check):
    """Root children without route after a time: measured, never a violation.

    A root child: a board switched on with a usable link to the root
    (`Checker.hops` 1; on the star topologies, the relays). From after_ms
    on, at each sample, a root child not routed (`Checker.chain`) is
    without route from that sample to the first one where it is routed
    again or no longer a root child, its switch-off or the end of the
    run. ``longest_ms``: the longest such time (0 if none), None when no
    root child was sampled from after_ms on; ``node``: its board. The
    suite (`tests/large.py`) measures it from the end of the overload: a
    relay kept off its route afterwards (by its own error traffic, for
    instance) delays the whole subtree behind it.
    """

    name = "outage"

    def __init__(self, after_ms):
        self.after_ms = after_ms
        self.longest_ms = None
        self.node = None
        self._since = {}  # name -> first sample without route

    def sample(self, now):
        if now < self.after_ms:
            return
        c = self.checker
        hops = c.hops()
        for b in c.nodes():
            name = b.name
            if hops.get(name) != 1:
                self._close(name, now)
                continue
            if self.longest_ms is None:
                self.longest_ms = 0
            if c.chain(b) is None:
                if name not in self._since:
                    self._since[name] = now
            else:
                self._close(name, now)

    def _close(self, name, now):
        start = self._since.pop(name, None)
        if start is not None and now - start > self.longest_ms:
            self.longest_ms = now - start
            self.node = name

    def switched_off(self, board, now):
        self._close(board.name, now)

    def finish(self, now):
        for name in list(self._since):
            self._close(name, now)

    def stats(self):
        if self.longest_ms is None:
            return "no root child from %.1f s" % (self.after_ms / 1000)
        if not self.longest_ms:
            return "root children routed from %.1f s" % (self.after_ms / 1000)
        return "root children from %.1f s: longest without route %.1f s (%s)" % (
            self.after_ms / 1000,
            self.longest_ms / 1000,
            _name(self.node),
        )


ACCEPTED = ("MP10",)  # liveness checks whose misses an overload case accepts in its window
# Outcomes of `Delivery`: failed with an error.
FAILED = ("failed", "at_root", "at_relay", "partition")


def overload(violations, start_ms, end_ms, outcomes=()):
    """Split an overload run's violations; return (failing, accepted, refused, failed).

    accepted: the violations of the `ACCEPTED` checks (MP10: attachment and
    version wave beyond their bounds) at a time in [start_ms, end_ms], the
    overload window (from the burst to the `Recovery` deadline): capacity
    losses; failing: the others (MP5, MP9, MP11, MP13, recovery; MP10
    outside the window). refused, failed: the messages submitted in the
    window refused at submission or failed with an error (outcomes of
    `Delivery`), counted for the report.
    """
    failing = []
    accepted = []
    for v in violations:
        if v.check in ACCEPTED and start_ms <= v.time <= end_ms:
            accepted.append(v)
        else:
            failing.append(v)
    refused = 0
    failed = 0
    for t, key in outcomes:
        if start_ms <= t <= end_ms:
            if key == "refused":
                refused += 1
            elif key in FAILED:
                failed += 1
    return failing, accepted, refused, failed


def standard(port, drain_ms):
    """Return the checks of the large-network suite: MP11, MP10, MP5, MP9, MP13, metrics.

    The metrics (`Floats`, `Detaches`, `Acknowledgements`, `Errors`) never
    fail a run.
    """
    return [
        Loops(),
        Attachment(),
        VersionWave(),
        Delivery(port, drain_ms),
        DutyCycle(),
        Resources(),
        Floats(),
        Detaches(),
        Acknowledgements(),
        Errors(),
    ]


def _name(address):
    return "-" if address is None else "%04x" % address


def _hex(data):
    return "".join("%02x" % c for c in data)
