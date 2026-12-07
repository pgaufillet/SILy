"""Test-only observers of DODAG scenarios on `sim.net`: the frames on the
medium with their fates (`Air`), the detaches of the boards (`Poisons`).

Both only read: they draw nothing and schedule nothing, so a scenario runs
the same with or without them.
"""

from mesh.frame import FIRST_HOP, ROOT
from mesh.neighbours import UNREACH_RUN, silence_ms
from mesh.ports import DODAG_INFO, PRESENCE
from sim.medium import OK
from sim.medium import Observer as RadioObserver
from sim.net import Observer
from sim.trace import decode_frame


class Air(RadioObserver):
    """The frames on the medium from now on, in the order they end: (source,
    start, end, data, {receiver: fate}) each; `opened` decodes one with the
    network key. period: the presence period (ms)."""

    def __init__(self, medium, key, period):
        self.frames = []
        self.key = key
        self.period = period
        self._on_air = {}
        self._ciphers = {}
        self._opened = {}
        medium.observers.append(self)

    def transmitting(self, source, f, start, end, receivers):
        self._on_air[source] = (f, [r[0] for r in receivers])

    def ended(self, source, start, end, fates):
        sent = self._on_air.pop(source, None)
        if sent is not None:
            self.frames.append((source, start, end, sent[0], dict(zip(sent[1], fates))))

    def opened(self, x):
        """Return (link destination, messages) of the frame x of `frames`."""
        key = (x[0], x[1])
        out = self._opened.get(key)
        if out is None:
            rec = {}
            messages = decode_frame(rec, x[3], (self.key,), self._ciphers)
            out = self._opened[key] = (rec.get("d"), messages or [])
        return out

    def presences(self, x, origin, mode=None):
        """Return True if the frame x carries a presence report of origin
        (mode FIRST_HOP: its own, origin the link source)."""
        for m in self.opened(x)[1]:
            if m.port != PRESENCE or (mode is not None and m.mode != mode):
                continue
            if (x[0] if m.mode == FIRST_HOP else m.origin) == origin:
                return True
        return False

    def parent_lost(self, parent, node, at):
        """Return True if the medium shows that node lost parent at time at
        (§9 repair table): every frame of parent that ended within the
        silence limit before at lost at node (hidden terminals, half
        duplex), or the last `UNREACH_RUN` presences of node before at
        failed, each lost at parent, or every frame of parent carrying a
        presence of node from then on lost at node (a relay's forward is its
        acknowledgement)."""
        since = at - silence_ms(self.period)
        heard = [x[4].get(node) for x in self.frames if x[0] == parent and since < x[2] <= at]
        if heard and OK not in heard:
            return True
        own = [x for x in self.frames if x[0] == node and x[2] <= at]
        own = [x for x in own if self.presences(x, node, FIRST_HOP)][-UNREACH_RUN:]
        if len(own) < UNREACH_RUN:
            return False
        for x in own:
            if x[4].get(parent) == OK:
                ahead = [y for y in self.frames if y[0] == parent and x[2] <= y[1] and y[2] <= at]
                forwards = [y[4].get(node) for y in ahead if self.presences(y, node)]
                if not forwards or OK in forwards:
                    return False
        return True

    def journeys(self, origin, start, until):
        """Return how each presence of origin sent from start on went up the
        line by until: "root" (a frame carrying it reached the root), "lost"
        (a frame carrying it was lost at its link destination), "late" (a
        relay holding it had not forwarded it yet, within the bundling delay
        of 1.1 presence periods, §9) or "dropped" (held longer)."""
        out = []
        sent = [x for x in self.frames if x[0] == origin and start <= x[1] and x[2] <= until]
        for x in sent:
            if not self.presences(x, origin, FIRST_HOP):
                continue
            while True:
                hop = self.opened(x)[0]
                if x[4].get(hop) != OK:
                    out.append("lost")
                    break
                if hop == ROOT:
                    out.append("root")
                    break
                ahead = [y for y in self.frames if y[0] == hop and x[2] <= y[1] and y[2] <= until]
                ahead = [y for y in ahead if self.presences(y, origin)]
                if not ahead:
                    out.append("late" if until - x[2] < self.period * 11 // 10 else "dropped")
                    break
                x = ahead[0]
        return out

    def solicitations(self, source, start, until):
        """Return the fates (by receiver) of the solicitations of source on
        air from start on, ended by until."""
        out = []
        for x in self.frames:
            if x[0] == source and start <= x[1] and x[2] <= until:
                msgs = self.opened(x)[1]
                if any(m.port == DODAG_INFO and not len(m.payload) for m in msgs):
                    out.append(x[4])
        return out


class Poisons(Observer):
    """(time, address) of each poison (detach) of boards from now on."""

    def __init__(self, net, boards):
        self.net = net
        self.boards = list(boards)
        self.seen = [self._count(b) for b in self.boards]
        self.log = []
        net.observers.append(self)

    @staticmethod
    def _count(b):
        return 0 if b.routing is None else b.routing.dodag.counters.poisons

    def stepped(self, node, event):
        for i, b in enumerate(self.boards):
            n = self._count(b)
            if n > self.seen[i]:
                self.log.append((self.net.now, b.name))
            self.seen[i] = n
