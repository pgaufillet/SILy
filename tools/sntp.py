#!/usr/bin/env python3
"""The laptop's clock against NTP (SNTP, RFC 4330; CPython 3, the standard library).

    tools/sntp.py [SERVER...]

prints one line: the UTC time, the laptop's clock minus NTP and the
round trip of the sample kept (ms), or ``no answer`` (exit status 1).
``tools/box.py`` takes one such measurement beside the board's commands
(`Background`): the ``ntp`` and ``ntp_rtt`` fields of its ``host`` lines.

A measurement (`measure`): `ROUNDS` rounds of one query to each server
(default `SERVERS`, the NTP pool's global zone), a round lasting at least
`GAP_S` (the pool's etiquette: no burst on one server); a server whose
query fails (its name not resolved, the network unreachable, no valid
reply within `TIMEOUT_S`) is left out of the next rounds. The sample of
the lowest delay is kept: its offset errs by at most half its delay (the
round trip's asymmetry).

A query (`query`): a request (`request`: mode 3, client; version 4; its
transmit timestamp the laptop's clock at departure, `stamp`) to the
server's first IPv4 address; a reply is accepted (`parse`) only from that
address, in mode 4 (server), of stratum 1 to 15 (0: a kiss-of-death),
its leap indicator not 3 (unsynchronised), its transmit timestamp set
and its originate timestamp the request's transmit timestamp (else a
stale or forged reply: skipped). With t1 the request's departure, t2
the server's receipt, t3 its reply, t4 the reply's arrival (`sample`):
the server's clock minus the laptop's is θ = ((t2 - t1) + (t3 - t4)) / 2,
the delay δ = (t4 - t1) - (t3 - t2); the laptop's clock minus NTP is -θ.
Times in ns; the server's timestamps placed in the era nearest the
laptop's clock.
"""

import socket
import sys
import time

SERVERS = ("0.pool.ntp.org", "1.pool.ntp.org", "2.pool.ntp.org")
PORT = 123
ROUNDS = 4  # queries per server: 12 with the default servers
GAP_S = 0.25  # least time between two queries to one server
TIMEOUT_S = 0.5  # wait for a valid reply (a slower one errs by up to half of it)
EPOCH_S = 2208988800  # 1900-01-01 (NTP) to 1970-01-01 (Unix), s
SIZE = 48  # bytes of a request and of a reply without extensions
MASK = (1 << 64) - 1
NS = 1000000000


def stamp(ns):
    """Return the NTP timestamp (64 bits: s since 1900 modulo the era, then
    their fraction in units of 2**-32 s) of ns since the Unix epoch."""
    s, frac = divmod(ns, NS)
    return (((s + EPOCH_S) & 0xFFFFFFFF) << 32) | ((frac << 32) // NS)


def request(transmit):
    """Return the request (`SIZE` bytes: LI 0, VN 4, mode 3) carrying the
    NTP timestamp transmit as its transmit timestamp."""
    return b"\x23" + bytes(39) + transmit.to_bytes(8, "big")


def parse(data, transmit):
    """Return (receive, transmit) NTP timestamps (t2, t3) of the server's
    reply data to the request of transmit timestamp transmit, None when
    it is refused (module documentation)."""
    if len(data) < SIZE:
        return None
    li = data[0] >> 6
    mode = data[0] & 7
    if mode != 4 or li == 3 or not 1 <= data[1] <= 15:
        return None
    if int.from_bytes(data[24:32], "big") != transmit:
        return None
    t3 = int.from_bytes(data[40:48], "big")
    if t3 == 0:
        return None
    return int.from_bytes(data[32:40], "big"), t3


def _signed(units):
    units &= MASK
    return units - (1 << 64) if units >> 63 else units


def _ns(units):
    # ns, rounded, of a signed count of 2**-32 s.
    return (units * NS + (1 << 31)) >> 32


def sample(t1, t2, t3, t4):
    """Return (the laptop's clock minus NTP, the delay; ns) of an exchange:
    t1, t4 the request's departure and the reply's arrival (ns since the
    Unix epoch, the laptop's clock), t2, t3 the server's receipt and reply
    (NTP timestamps)."""
    base = stamp(t1)
    t2 = t1 + _ns(_signed(t2 - base))
    t3 = t1 + _ns(_signed(t3 - base))
    return ((t1 - t2) + (t4 - t3)) // 2, (t4 - t1) - (t3 - t2)


def query(server, timeout_s=TIMEOUT_S, net=socket, clock=None, now_ns=None):
    """Return the `sample` of one exchange with server (a name or an
    address); OSError (ValueError: a malformed name) when the name is not
    resolved, the network fails or no valid reply comes within timeout_s.
    net: the socket module; clock: monotonic s; now_ns: the laptop's clock
    (ns since the Unix epoch)."""
    clock = clock or time.monotonic
    now_ns = now_ns or time.time_ns
    address = net.getaddrinfo(server, PORT, net.AF_INET, net.SOCK_DGRAM)[0][-1]
    s = net.socket(net.AF_INET, net.SOCK_DGRAM)
    try:
        deadline = clock() + timeout_s
        t1 = now_ns()
        transmit = stamp(t1)
        s.sendto(request(transmit), address)
        while True:
            left = deadline - clock()
            if left <= 0:
                raise OSError("no valid reply from %s" % server)
            s.settimeout(left)
            data, sender = s.recvfrom(512)
            t4 = now_ns()
            times = parse(data, transmit) if sender[:2] == address[:2] else None
            if times is not None:
                return sample(t1, times[0], times[1], t4)
    finally:
        s.close()


def measure(servers=SERVERS, rounds=ROUNDS, query=query, sleep=None, clock=None, gap_s=GAP_S):
    """Return the sample (laptop minus NTP, delay; ns) of the lowest delay
    of rounds queries to each of servers, None without one (module
    documentation). query(server) -> `sample` (raising OSError or
    ValueError on failure): `query`; sleep(s), clock(): monotonic s."""
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    live = list(servers)
    best = None
    for k in range(rounds):
        start = clock()
        for server in list(live):
            try:
                got = query(server)
            except (OSError, ValueError):  # name, network, timeout
                got = None
            if got is None:
                live.remove(server)
            elif best is None or got[1] < best[1]:
                best = got
        if not live or k + 1 == rounds:
            break
        rest = gap_s - (clock() - start)
        if rest > 0:
            sleep(rest)
    return best


def _daemon(function):
    import threading

    threading.Thread(target=function, daemon=True).start()


class Background:
    """work() run from the creation in a daemon thread (start(function): a
    daemon thread by default), its result taken by `result`; clock and
    sleep: monotonic s, as `measure`."""

    def __init__(self, work, start=None, clock=None, sleep=None):
        self.work = work
        self.done = False
        self.value = None
        self.clock = clock
        self.sleep = sleep
        (start or _daemon)(self._run)

    def _run(self):
        try:
            value = self.work()
        except Exception:  # whatever went wrong: no answer
            value = None
        self.value = value
        self.done = True

    def result(self, wait_s, step_s=0.01):
        """Return work's result, waiting at most wait_s s for it to end;
        None when it has not ended by then or it raised."""
        if self.done:
            return self.value
        clock = self.clock or time.monotonic
        sleep = self.sleep or time.sleep
        deadline = clock() + wait_s
        while not self.done:
            left = deadline - clock()
            if left <= 0:
                return None
            sleep(min(step_s, left))
        return self.value


def main(argv):
    servers = argv[1:] or SERVERS
    got = measure(servers)
    now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    if got is None:
        print("%s UTC: no answer from %s" % (now, ", ".join(servers)))
        return 1
    print(
        "%s UTC: laptop minus NTP %+.1f ms (round trip %.1f ms)"
        % (now, got[0] / 1000000, got[1] / 1000000)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
