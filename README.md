# SILy

Meshed LoRa network for SportIdent SRR orienteering stations, based on the
LilyGo T3S3 (ESP32-S3 + SX1262), written in MicroPython with asyncio.

Punch path:

**SI BSF8-SRR** --SRR--> **SI SRR module** --UART--> **SILy Node**
--LoRa mesh--> **SILy Gateway** --WiFi + TCP--> **MeOS**.

Nodes and the Gateway run the same application; the role comes from the
configuration. Work in progress: the MicroPython version is being written.
The previous Arduino version (v0.1.0) is on branch `arduino` and tag
`arduino-v0.1.0`.

## Layout

- `src/` — what goes on the board's filesystem:
  - `main.py` — entry point run at boot: starts the application;
  - `boot.py` — run at every boot and soft reset, before `main.py`: after
    a soft reset, feeds the hardware watchdog again (`sily/watchdog.py`);
    remounts the flash file system with options that bound its stalls
    (`sily/flashfs.py`);
  - `sily/` — the application (below), the bench console (`sily/bench.py`)
    and the per-box hardware check (`sily/boxcheck.py`, `make box-check`):
    - `app.py` — boot decision, safe mode, the application's tasks, Ctrl-C
      stop and crash path (*Application* below);
    - `config.py` — the box's configuration `/config.json`: checks,
      defaults, and the host merge of the network and box files (key
      derived on the host);
    - `guard.py` — start guard: crash count, one-shot skip flag;
    - `stack.py` — assembly of the mesh node on injected hardware, shared
      by the application and the bench;
    - `hw.py` — the board's hardware as the application takes it (over
      `board/`);
    - `watchdog.py` — the hardware watchdog: armed and fed by the
      application, fed by a hardware timer once it stops (*Application*);
    - `flashfs.py` — the littlefs mount options (1 KB reads, a lookahead
      over the whole partition, no time stamps): the file system's
      maintenance in 0.2 s instead of up to 2.5 s
      (`docs/measurements.md`);
    - `radio.py` — binding of the SX1262 adapter to the mesh radio;
    - `journal.py` — the field journal: JSON lines in size-bounded
      segments, sync policy, read-back (also on CPython);
    - `record.py` — what the journal records (boot, minute, events,
      gateway reports) and the presence extension (battery, mode);
    - `utc.py` — the journal's clock anchored to UTC by the phone's time
      of the page's polls and by the RTC (set by `make configure`), the
      RTC's calendar (*Application*);
    - `tap.py` — link measurements (frames, RSSI, SNR) per source heard;
    - `drop.py` — drop rates: a share of chosen sources' frames dropped on
      purpose, for losses on a bench (*Application*);
    - `traffic.py` — test traffic: numbered messages from the nodes,
      delivery, latency and clock offset per node at the gateway
      (*Application*);
    - `display.py` — the OLED status display: rotating pages of the box's
      status, written row by row (*Application*);
    - `sniff.py` — the field sniffer: a box's radio listening, one console
      line per frame heard (`make sniff`, *Field capture*);
  - `mesh/` — application-agnostic LoRa mesh; imports nothing from `sily`,
    `board` or `machine` (radio and platform are injected), so that it runs
    on the unix port and can be extracted later; its core is event-driven
    without I/O (time and events in, actions and next deadline out,
    `mesh/core.py`), driven by its asyncio runner on the board
    (`mesh/runner.py`) and by the simulator on the host; its design is
    described in `docs/MESH_DESIGN.md`;
  - `board/` — board support, the only hardware-specific code: T3S3 wiring
    (radio, battery voltage, LED, display bus, SRR receiver's UART; pin
    plan, box wiring and per-box procedure in `docs/hardware.md`), ESP32
    platform of the mesh (NVS, RTC memory, random source), SX1262 radio
    adapter (reception, transmission, carrier sense).
- `sim/` — host-only mesh simulator, not deployed: deterministic random
  generator, discrete-event scheduler, platform fakes, scripted radio medium
  (loss, asymmetry, partitions, collisions, half duplex, carrier sense), the
  host runner of mesh cores, and networks of link engines (`sim/net.py`:
  boards with reset and power loss, sniffer for replays); seeded topologies
  of large networks (`sim/topologies.py`), invariant checks observing a
  running network (`sim/invariants.py`) and a trace recorder writing
  everything a network plays as JSON Lines (`sim/trace.py`). Imports `mesh`
  only; goes with it if the mesh is extracted.
- `tests/` — host tests (`run.py` runner, `test_*.py` modules), scenario
  suites on several seeds (`seeds.py`) and the large-network suite
  (`large.py`), both outside `make test`.
- `tools/box.py` — configuration of the boxes from the host (`config`:
  one box and its RTC set to UTC, `make configure`; `journal`: the
  laptop's end anchor and the copy of a box's journal, `make journal`;
  `check`: a whole network), with the templates
  `tools/network.example.json` and `tools/box.example.json`.
- `tools/sniff.py` — the host side of `make sniff`: the sniffer's lines
  stamped with the host's UTC into a capture file, stopped by Ctrl-C
  (CPython 3, mpremote); `tools/capture.py` — a capture as a trace for
  `tools/traceview.html`, frames per box and the ciphertext check (`make
  sniff-trace`, the unix port; *Field capture*).
- `tools/journal_summary.py` — summary of a journal read back from a box
  (`make journal`), per boot (CPython 3 or the unix port).
- `tools/sntp.py` — the laptop's clock against NTP (SNTP), for the
  `host` lines of `tools/box.py`; alone, one line: the laptop's clock
  minus NTP (CPython 3).
- `tools/survey.py` — range survey: the links between a walking box and
  boxes at fixed positions by distance, from their journals and the
  walker's GPX track; the boxes' clocks in UTC, a node's through the
  gateway's clock offsets (`--clocks`; CPython 3 or the unix port).
- `tools/field.py` — field analysis: the journals of several boxes placed
  on one clock as one trace for `tools/traceview.html`, with a report
  (`make field`; CPython 3 or the unix port; *Field analysis*).
- `tools/bench.py` — two-board bench measurements, run from the host over
  the serial ports; results in `docs/measurements.md`.
- `tools/simbench.py` — simulator benchmark: wall-clock time and digest of
  a grid network (`make simbench`); figures in `docs/measurements.md`.
- `tools/trace.py` — traces of the networks of a test class or of one
  large-network run (`make trace`); `tools/traceview.html` — their offline
  viewer (one HTML file, opened in a browser).
- `tools/campaign.py` — verdicts of a sweep or campaign from its records
  and seeds lines: hard rules (`bounds`), and the seed-paired comparison
  with a baseline or record identity (`compare`, `compare --exact`); the
  jobs of a campaign plan with their cost and wall time (`plan`, `make
  campaign-plan`; the standard plan `tools/campaign.txt`), from per-run
  costs (`tools/campaign_times.txt`) merged from records by `times`;
  `tools/campaign.sh` runs a campaign on a rented machine and fetches its
  verdicts (`make campaign`, `make campaign-fetch`; README *Campaigns*).
- `tools/mesh_budget.py` — airtime budget and repair times of the mesh
  design (CPython 3), the source of the figures of `docs/MESH_DESIGN.md`.
- `firmware/SILY_T3S3/` — firmware variant: the upstream MicroPython
  `LILYGO_T3_S3` board plus the frozen `lora-async` package.

## Development environment

Builds and tools come from the `t3s3-micropython` development environment
(MicroPython, ESP-IDF, out-of-tree board builds), expected in
`~/git/t3s3-micropython` (override with `T3S3=<path>`). There, run
`make submodules`, `make unix` (host MicroPython) and `make venv` (mpremote,
esptool, ruff, codespell).

## Commands

```sh
make test                      # host tests on the MicroPython unix port
make lint                      # ruff check, ruff format --check, codespell
make check                     # lint + test
make push-check                # before a push: lint + messages and added lines of the unpushed commits
make simbench NODES=30         # simulator wall clock for 10 simulated minutes
make seeds                     # scenario suites on 500 seed shifts, about 10 min (not in check)
make large                     # large-network invariants, about 7 min (not in check)
make large RUN="lossy star 2"  # one run of it, with its full report
make large RUN="lossy star 2 30 steady"  # the same at another load
make sweep SWEEP="--seeds 1-300 --topologies star --loads steady"  # failure rates
make trace TEST=test_dodag_scenario.DetachRejoin  # traces into build/trace
make trace RUN="forming course 1 14"  # trace of one large run (nominal course)
make firmware                  # build the SILY_T3S3 firmware
make flash PORT=/dev/ttyACM0   # flash it
make deploy PORT=/dev/ttyACM0  # copy src/ to the board and reset it (keeps /config.json)
make box-check PORT=/dev/ttyACM0  # per-box hardware check (docs/hardware.md)
make configure PORT=/dev/ttyACM0 NETWORK=<file> BOX=<file>  # the box's /config.json, RTC, reset
make journal PORT=/dev/ttyACM0 OUT=build/box3  # laptop anchor, copy the box's journal, reset, summary
make sniff PORT=/dev/ttyACM2 OUT=build/sniff/house.txt  # frames a box hears, until Ctrl-C
make sniff-trace CAPTURE=build/sniff/house.txt NETWORK=<file> BOXES="<files>"  # its trace, check
make field JOURNALS="build/run/base/journal build/run/box3/journal"  # one trace of the journals
```

Host tests use micropython-lib's `unittest` from the MicroPython tree (through
`MICROPYPATH`, nothing installed). `make test` fails if a test fails, a test
module cannot be imported, or no test runs. The status page's script is
tested under Node.js (`tests/page_test.js`, run by `test_sily_page.py`;
those tests are skipped when `node` is not on the PATH).

## Large-network suite

`make large` (`tests/large.py`) checks the routing layer at the size of the
traffic model of `docs/MESH_DESIGN.md` (§15): 30 nodes and the root at SF8 with the
*competition* periods (presence 30 s, topology 300 s, root beacon every
15 s, Imin 3.0 s; §16–§17) and a class 1 load of 1000 punches per hour over
the network plus one burst of 100 punches within a minute (10-byte
payloads, 27-byte frames). Topologies (`sim/topologies.py`, seeded): one
collision domain (`domain`), the worst case of §16 (`star`: one relay next
to the root, the 29 others one hop behind it, hearing the relay and each
other, not the root), the same star in one collision domain (`star-domain`:
the root also hears and is heard by every board, on links too weak to be
parent links, SNR 1 dB above the SF8 limit) and a random geometric graph
with hidden terminals, the root at its centre (`geometric`: mean degree
about 6, depth 3–5).
Single runs (`RUN=`) also take `grid` and `course`, outside the plan: a
hand-placed orienteering course of up to 14 Nodes on three loops from the
arena, 1 to 3 hops, two possible parents beyond hop 1, the loops hidden
from each other (the nominal case, e.g. `RUN="relay-death course 1 14"`).
Scenarios: `forming`, `relay-death` (the relay that forwarded the most is
switched off at 6 minutes), `global-repair` (new DODAG version at 6
minutes), `lossy` (30 % of the links lose 10–25 % of their frames). Each
run lasts 15 simulated minutes, the last 2.5 without submissions; an
overload run (below) goes on, still without submissions, while a board
holds class 1 messages, for at most 2.5 more (its recovery wants nothing
queued at the end).

The checks (`sim/invariants.py`, each shown able to fail by
`tests/test_invariants.py`) sample every board each second and watch the
medium's transmissions: MP11 (no preferred-parent cycle longer than
7 (Imin + 8 slots)), MP10 (every node connected to the root has a route
within Imin + h (S + W) after start and S + 2 Imin + 8 slots + h (S + W)
after losing it, h its hop count, S the silence limit, W the answer window;
every node adopts a new version within (2^(f+1) - 1) Imin + 8 slots after
its parent, f the failed rounds of its exchange (frames lost on the medium,
its parent's Trickle suppressions), at least 2), MP5 (every class 1
message delivered or reported failed, design exceptions apart), MP9 (time
on air within the duty-cycle budget in every window, from the medium) and
MP13 (tables and queues within their sizes).
The bounds and their derivations are in the docstrings.

The plan is every scenario × topology at 30 nodes on `LARGE_SEEDS` seeds
(default 3), plus one 64-node run per scenario on the star (the relay's
neighbour table full at 64 entries), `LARGE_JOBS` runs at a time (default 4):
about 7 minutes on the development host (8 cores). It prints the report of each failing
run (statistics of each check, violations with time, nodes and detail, the
command reproducing it), then a summary line, and fails if any run fails.
The reports also give metrics that never fail a run: the false floats, the
detaches of relays and of leaves, the passive acknowledgements and those
overheard after the sender's relay timeout, the duplicates arriving before
the relay's copy went on air, and the class 1 failures split by the state
of their origin.

Loads (the fifth word of `RUN`): `s15` (default), the load above;
`steady`, the same rate without the burst; `idle`, no class 1 traffic.
Only at `s15` is the hidden-root `star` an overload case, judged on its
recovery; at the other loads it is judged like any topology.

### Sweeps

A pass on a few seeds says little about a rare failure. `make sweep`
plays the runs of `tests/large.py sweep-plan` (options in `SWEEP`:
`--seeds A-B`, default 1-100; `--scenarios`, `--topologies`, `--loads`,
comma-separated; `--nodes 30,64`), `SWEEP_JOBS` at a time (default 4),
records each run as one JSON file in `SWEEP_OUT` (default `build/sweep`;
a run recorded there is skipped, so an interrupted sweep resumes; the
report of a failing run beside it), then prints per variant, load,
scenario, topology and size the runs with each indicator (failed, any
violation, silent loss, duplicate, false float, relay detach, the same
without scenario event while connected, failure with
the origin connected, recovery failed, the root alone with messages
queued at the end of an overload run, a class 1 upward attempt to a hop
other than the next hop, each check violated) as k/n with a 95 % Wilson
interval, the totals of the per-run counts, and the commands reproducing the
failing runs. `make sweep-summary` prints that again;
`tests/large.py aggregate --csv DIR...` gives it as CSV.

The scenario suites run on many seeds too: `make seeds` (`tests/seeds.py`)
plays the test classes of the DODAG, routing and class 1 scenario modules
on seed shifts 0 to `SEEDS` - 1 (default 500; shift k adds 1000 k to the
seed of every network, shift 0 is `make test`'s), in chunks of
`SEEDS_CHUNK` shifts, `SEEDS_JOBS` chunks at a time (default 8: about 10
minutes on the development host), each chunk writing one JSON line per
shift and class (verdict, failures, run time) into `build/seeds`
(`SEEDS_OUT`). It then prints the failing shifts per class with their
95 % Wilson interval and each failing (shift, class, test, last message)
with the command reproducing it alone (`make seeds SEEDS=1 SEEDS_FIRST=k
SEEDS_CLASS=MODULE.CLASS SEEDS_JOBS=1`: the shifts in turn, with the
unittest output), and fails with status 1 when a shift failed, 2 when a
shift is missing or a chunk crashed. Its parts serve other job runners:
`tests/seeds.py COUNT --first K --class NAME --json` (a chunk),
`tests/seeds.py plan COUNT CHUNK --first K` (the chunks) and
`tests/seeds.py aggregate --expect FIRST-LAST PATH...` (the verdict).

### Campaigns

A campaign runs the large-network runs, the scenario-suite shifts and the
full TLC tier of one plan together on a rented machine, then judges the
records. The plan is a file of job groups, one per line (`tools/campaign.txt`,
the standard one: every 30-node cell, the 64-node star and the steady and
idle loads of the star on 100 to 300 seeds, shifts 0 to 1999, the full TLC
tier): `large OPTIONS` (the runs of `tests/large.py sweep-plan OPTIONS`),
`seeds --shifts A-B --chunk N [MODULE...] [--class NAME]...`, `spec
[NAMES...]` (none: the full tier).

1. `make campaign-plan` (`CAMPAIGN_PLAN`, `CAMPAIGN_JOBS=32`) prints the
   jobs of each group (a run or shift already in an earlier group is
   dropped), their vCPU-hours and the wall time on that many vCPUs, from
   the per-run costs of the time table `tools/campaign_times.txt`: about
   90 vCPU-hours and a little over 3 hours on a 32-vCPU Linux instance for
   the standard plan, the TLC tier included. Jobs of a cell absent from the
   table are of unknown cost: listed, run first, the totals then lower
   bounds.
2. `make campaign CAMPAIGN_HOST=user@host` (`tools/campaign.sh`) expands
   the plan here into its job list, the longest first; copies `src sim
   tests tools` of this tree (label `current`) and of each tree of
   `CAMPAIGN_TREES="LABEL=DIR ..."` (variants, e.g. other worktrees: each
   doubles the cost) into `~/sily-campaign` there (`CAMPAIGN_DIR`), with
   the MicroPython binary; checks that the remote interpreter gives the
   local `make simbench` digest and the same report of one run; then starts,
   detached (`nohup`: a dropped ssh session does not stop it), the TLC tier
   at normal priority through `spec/remote.sh` (`SPEC_JOBS=8`
   configurations at a time) and, beside it, one pool of every other job
   for every label under `nice -n 10`, `CAMPAIGN_JOBS` at a time, each
   limited to an hour: large runs recorded into `out/LABEL/large`, seeds
   chunks into `out/LABEL/seeds`. A job already recorded there is skipped:
   start again to resume an interrupted campaign or retry failed jobs. A
   second start is refused while one runs, and so is a start onto a
   directory holding a label at another revision.
3. `make campaign-fetch CAMPAIGN_HOST=user@host` tells the progress (pool
   jobs recorded against the list, failed ones, TLC configurations done).
   Once both have ended, it copies the records, the plan and the job list
   into `build/campaign` (`CAMPAIGN_FETCH`) and the TLC output into its
   `spec/` (durations merged into `spec/durations.txt`), lists the failed
   jobs (timeout or crash), merges the run times of the label `current`
   into the time table, packs `records-REV.tar.xz` (records, seeds lines,
   plan, job list), and writes and prints the verdicts, each in its file
   there, `verdicts.txt` summing them up. It exits with the worst status
   (make shows it as `Error N`): 0 all passed; 1 a breach, a difference
   or a TLC outcome not the expected one; 2 a job without record, a
   missing shift or an input problem.
4. Delete the instance (`spec/README.md`).

The verdicts (`tools/campaign.py`, also usable by hand on any records):
`bounds` of each label, the hard rules: a silent class 1 loss, a
violation of MP11, MP9 or MP13, an overload run whose recovery failed
with a board other than the root still holding messages; listed apart,
the recovery failures on the root's queue alone, MP10 outside the overload
runs, each failing seeds (shift, class, test) with its reproduction
command, and the shifts missing from the plan's range. With
`BASELINE=` the records of an earlier campaign (a directory or its
`records-REV.tar.xz`), `compare` of its label `current`
(`BASELINE_LABEL`) with each label of this one, on the cells present on
both sides: runs paired by seed (exact McNemar on each yes/no indicator,
Wilcoxon signed-rank on each count; Fisher and Welch below 20 common
seeds), McNemar per test class on the common seeds shifts,
Benjamini-Hochberg over all, the findings at q < 0.01. A change meant to
keep behaviour (a refactoring) is judged instead by record identity on
the same seeds, `COMPARE=--exact`: the simulator is deterministic, so
every common record must be identical but for its wall time, revision
and label (a field present on one side only, added since the baseline,
is listed, not compared). A variant against this campaign's own `current`:
`tools/campaign.py compare build/campaign/out build/campaign/out --label
current:LABEL`. Keep each campaign's archive: it is the next one's
baseline.

The time table holds per cell the cost of one run in vCPU-seconds: the
mean wall time of the runs measured, times the vCPUs per pool job when
they ran (at most 1). Each fetch merges the cells measured into it
(`CAMPAIGN_TIMES`). The pool runs beside the TLC tier, at a lower
priority: the jobs that ran beside it are counted slower than they are,
a conservative cost. The TLC tier's line is set by hand from a full run.

The host: Ubuntu 24.04 or Debian 13 with rsync and Java 11 or later
(`apt install rsync default-jre-headless`), since the local MicroPython
binary is copied there and needs glibc 2.38 and libffi 8 (the header of
`tools/campaign.sh` tells how to build the port there otherwise); 10 GB
of disk are enough. Here: ssh, rsync, and tar with xz.

## Traces

`make trace` records what simulated networks play (`sim/trace.py`), for
an offline viewer or a script: `TEST=MODULE[.CLASS]` runs the test classes
of `tests/MODULE.py` and writes every network they build to its own file;
`RUN="SCENARIO TOPOLOGY SEED [NODES]"` plays one run of the large-network
suite and prints its report. Files go to `OUT` (default `build/trace`,
ignored by git), one JSON object per line: a header (seed, SF, profile,
airtime, nodes with their positions when the topology has some, links),
then every transmission with its decoded messages and its receivers,
the fate of each reception (ok, loss, collision, half duplex, cut),
carrier senses and backoffs, rank, preferred parent and parent set
changes, the counters a step changed (retries, acknowledgements, errors,
Trickle resets...), submissions, deliveries, failures, reboots, link
changes, invariant violations and scenario events; the format is in the
docstring of `sim/trace.py`. The recorder only observes: a run computes
the same with or without it. `make trace RUN="relay-death star 1"` writes
about 3.5 MB (36 000 records) and takes 5 to 10 % longer than the run; the
small networks of the scenario tests take about 1.6 times as long.

A field capture becomes a trace of the same format (`make sniff-trace`,
*Field capture* below).

`tools/traceview.html` shows them: open it in a browser from the file
system (one file, no network, no server), then load one or several traces
with *Open traces…* or by dropping them on the page. One cursor on the
records and the simulated time drives every view, the state shown being
the state after the cursor's record and later events dimmed: step with
← → (journal events), Shift+← → (transmissions), ↑ ↓ (any record), [ ]
(selected node), , . (selected message), play with Space (0.01× to
1000×), jump to a time with T, or click the overview strip under the
toolbar (airtime and collisions of the whole run); `?` lists the
shortcuts.

- *Chronogram*: one lane per node (by address, DODAG tree or rank): its
  transmissions coloured by content (DODAG information, solicitation,
  presence, topology, acknowledgement, error, application data), carrier
  senses and backoffs, its receptions coloured by fate (ok, loss,
  collision, half duplex, cut), routing state changes, submissions,
  deliveries, failures, down periods; violations and scenario events on
  top. Wheel zooms, drag pans; a click selects a frame and its message.
- *Journal*: each record as a sentence, following the cursor; filters by
  kind, node and message; a click moves the cursor.
- *Messages*: the class 1/2 messages with their outcome; the lifecycle of
  the selected one lists every frame carrying it (hop, attempt), its
  reception at the next hop, the explicit (port 3 entry naming the frame)
  and passive (next hop's forward overheard) acknowledgements with their
  fate at the sender, late ones, errors, delivery or failure.
- *Graph*: the nodes (topology positions when the trace has them,
  otherwise the DODAG tree at the cursor), links, preferred parents, ranks,
  frames on air and the selected message's path.
- *Details*: every field of the selected frame, record or node, with
  names; the *Legend & concepts* tab explains the colours and the mesh
  mechanisms (MESH_DESIGN §8, §9, §11, §12).

## Application

Every box runs the same application (`src/sily/app.py`), started at boot by
`main.py`; its role (gateway or node), address, name, radio settings and
key come from `/config.json`, which `make deploy` keeps. The configuration
is made on the host from two files kept outside this repository, since
they hold passwords: one network file shared by every box (password,
network name, spreading factor, presence period, test traffic) and one
file per box (role, address, name, power, LED, display, WiFi access point,
journal), as in the templates `tools/network.example.json` and
`tools/box.example.json`. `make configure` merges them, checks the result
(every problem reported as `field: problem`), derives the frame key and its
fingerprint on the host (no password on the boxes), writes `/config.json`,
clears the start guard, sets the board's RTC to the host's UTC, writes the
laptop's anchor into the stopped boot's journal and resets the board (the
clock below). `tools/box.py check --network
NETWORK BOX...` checks a whole network: each box, unique addresses and
access point names, one gateway (without `--network`, each box on its own
fields).

Boxes on one bench all hear each other; two box file fields give them a
test topology. `allow`, the link sources a box hears (the neighbour filter;
null: every one), forces hops: a chain gateway 0, relay 2, node 1 with
`[2]`, `[0, 1]` and `[2]`. `drop`, `{"source": percent}` (null: none),
drops that share of a source's frames on purpose after the filter
(`src/sily/drop.py`), for the losses a bench lacks: retransmissions,
repairs and, with `"drop": {"0": 30}` on the relay, the gateway's
immediate replies to its retransmissions. Carrier sense still hears every
board: no hidden terminal. The `min` record counts the frames dropped per
source (`drp`).

At boot the board prints `SILY <version>`; then:

- without a valid `/config.json`, or after 3 crashes without 10 minutes of
  stable run, it stays in safe mode: one `SILY SAFE field: problem` line per
  reason, the LED blinking fast, the REPL free (a power-on clears the crash
  count: switching the box off and on retries); the reasons also go into
  the journal (a `safe` line, alone in that boot's segment);
- otherwise the application runs: the mesh node and, once a second, the
  LED showing whether it is attached (the gateway always is). Ctrl-C, as
  `mpremote` sends when it connects, stops it cleanly (radio in standby,
  LED off, `SILY STOP`) and leaves the REPL; any other error is a crash:
  `SILY FATAL` with its traceback, then a reset 5 s later (Ctrl-C in
  between keeps the REPL).

The application arms the ESP32's hardware watchdog (`src/sily/watchdog.py`,
20 s) and feeds it from its asyncio loop every second: a box whose loop
stops turning (a task that never yields, a call blocked in C, a frozen
chip) resets 20 s later instead of staying frozen. The next boot's record
gives the reset cause `watchdog`, counted as a crash (safe mode after 3
without 10 minutes of stable run, as above). The watchdog cannot be
disarmed and survives a soft reset: once the application stops (Ctrl-C,
`make journal`, a crash's pause), a hardware timer feeds it instead,
whose callback runs at the REPL, so that the REPL and every host tool
(`make deploy`, `journal`, `configure`, `box-check`, `tools/bench.py`)
work as before; after a soft reset (`mpremote` without `resume`), `boot.py`
starts that feed again. Safe mode and a skipped boot do not arm it (a soft
reset there arms it with that feed: the same REPL). A hang at the REPL
still resets the box.

Each box keeps a field journal in `/journal/` (`src/sily/journal.py`,
records in `src/sily/record.py`; kept by `make deploy`): JSON lines in
segments `NNNNNN.log`, a new one at each boot and every `journal.segment_kb`
(64 KB), the oldest removed beyond `journal.max_kb` (1024 KB, about 18 h of
a node, 10 h of a gateway with four nodes at SF7). Each boot writes a
`boot` record (with the build id: `make deploy` writes `git describe` into
the copy it sends, `build` null on a board it never deployed), then every
`journal.minute_s` (60 s) a `min` record: state (attached, parent, rank,
parent set, grounded, DODAG version and root sequence), battery, heap,
queue, duty cycle, about 60 counter totals (those of the counter-behind
notice only when not zero), the neighbours (margin, ETX,
d_in, age; frames, RSSI and SNR measured per source), the journal's own
longest write and sync; `ev` lines for the state changes seen by a poll
once a second, for failed messages, for the frame counter's jumps on a
counter-behind notice (`jump`: old and new counter, notifier, its
baseline, the echoed counter) and at the start of each episode of another
board heard at the box's own address (`twin`); on the gateway, the presence
(with each box's battery and mode, carried in its presence extension),
topology and node information reports received; `stop` or `fatal` (with
the traceback) at the end. On the gateway, the `min` record also carries
the turnaround of its immediate replies, timed as the bench's `timed` does
but with the journal, display, test traffic and web server running
(`src/sily/turn.py`, `tr`: replies, median, 90th percentile and maximum,
in 0.1 ms, from the RxDone interrupt of the frame answered to the start of
the reply). On every box, the `min` record carries the lateness of the
application's asyncio loop (`src/sily/lateness.py`, `lp`): a task
sleeping 20 ms measures how late each of its wakes comes, whoever held
the loop (a journal write or sync, a display refresh, the web server, a
garbage collection: their own figures tell which); per minute, its wakes,
the longest lateness and the `t` of that wake, the wakes later than 30 ms
(what an immediate reply absorbs at SF7: the 52 ms slot less the 21 ms
turnaround) and their lateness beyond it summed (the deaf time), then
these two since boot; the `boot` record gives the period and the bound
(`probe_ms`). An idle board's wakes come on its 10 ms FreeRTOS tick: a
lateness below 10 ms is no stall. A `clock` line anchors the board's
clock to UTC (`utc`, ms since the Unix epoch): a phone showing the box's
status page sends its own time with each poll (below); the first poll of
a boot is journaled, then
one every 10 minutes at most while the polls go on, and at once a poll
whose time departs by more than 2 s from the last anchor's estimate (the
phone's clock changed). Each anchor also sets the board's RTC, which keeps
its time across a soft reset, `machine.reset()` and a watchdog reset but
not across a power cut (measured on a board): the `boot` record carries
its time (`utc`) when set since the last power-on, null otherwise.
`make configure` also sets the RTC, to the host's UTC, before the reset
that starts the application: the board prints 8 readings of its RTC, the
host stamps each line on arrival, adds the smallest host-minus-board
difference to the RTC (relative: the delay of the call does not count)
and checks with 8 more readings (`rtc: ... check: +0 ms`; beyond 10 ms
the command fails). The RTC ends 1 to 3 ms ahead of the host's clock
(the shortest line's transfer: USB, the tty, mpremote's 10 ms poll of
the port, whose phase the readings spread), which is as good as the
laptop's time service. The gateway stays on the
laptop's or mains power, never on a battery pack, so that its boot
record keeps that anchor for the run; a node moved to a battery loses it
(harmless: the gateway places it, below). The
file stays open and is synced every `journal.sync_s`
(300 s), after the boot record and at stop or crash: a power cut loses at
most the last 5 minutes. `make journal PORT=... OUT=...` stops the
application, takes the laptop's end anchor (below), copies the journal
into `OUT/journal`, resets the board and prints a summary per boot
(`tools/journal_summary.py`: build, span and end, clock (the UTC of the
first line, the `clock` lines, the largest departure between consecutive
anchors), the laptop's anchor and the rate of `t` against it, attach
time, parent changes, frame counter jumps, another board heard at the
box's address,
DODAG versions and root sequence,
margins per link, frames dropped on purpose, counters, battery, write and
sync stalls; display, access point and web server; reply turnaround; loop
lateness, with its worst minutes; test traffic; safe mode's reasons).
Times are per boot (`t`, ms since the board started); an analysis maps
`t` to UTC by the latest anchor before it (`clock` line, else the `boot`
record's `utc`): `utc + t - t_anchor`, the poll's one-way delay (tens of
ms on the access point) not corrected. A node needs no anchor of its own:
the gateway journals its clock offset to each node every minute (test
traffic, below), and `tools/survey.py` places the node's journal on the
gateway's clock, hence in UTC by the gateway's anchors. Before a field
test, configure the gateway with `make configure` (its RTC set) and keep
it powered; opening a box's page with a phone whose clock is set by its
network still anchors it (a page left open keeps its box anchored), and
the survey compares the two placements:

    tools/survey.py --clocks build/run/base/journal build/run/box3/journal ...

prints, per box, its boots of another address left out (a board
configured for another box keeps its journal: the box is that of the
last boot record), then per boot how it is placed (the gateway's offsets: the
minute records with one, their span and the node's rate against the
gateway's clock in ppm, positive when fast; or its own anchors) and each anchor of its own
against the placement without it (a node's against the gateway's
offsets, a gateway's `clock` lines against its `boot` record's RTC), as
the difference in ms (that placement minus the anchor). Where a node's
boot has offsets they win over its anchors: they follow its clock minute
by minute where an anchor is held by its crystal (25 ppm: 90 ms an hour)
and put every box on one clock. Error budget of a node placed by the
gateway: the gateway's RTC within about 3 ms of the host's clock at
configuration, then the gateway's own drift (up to 25 ppm: 90 ms an
hour, common to every box) unless its page anchors it again; what is
left of the fastest delivery's delay beyond the time on air taken off,
the node placed late by it: about 20 ms for a node one hop away (the
node's step and channel sensing before the frame, the gateway's
interrupt service and step after it, from the bench's step timings: to
be measured), a hop's time on air and up to a slot's forwarding delay
more per hop beyond the second; the envelope follows the rate within a
few ms (a change of rate by Δ ppm bends it by at most Δ times 7.5 min),
and a late delivery at the first or last point of a node's boot is held
within 200 ppm of the other points (`survey.RATE_PPM`), not followed.

The laptop's anchors (`host` lines, `tools/box.py`): the host that runs
`make configure` and `make journal`, offline or not, is the reference of
an outing. Both commands stop the application (mpremote's Ctrl-C, then
`resume`: no soft reset, the stopped application stays in memory) and
read, with each RTC reading, the journal's clock (`t`) of that boot; the
reading with the lowest host-minus-`t` difference is kept (the host's
time at that `t` within the shortest transfer, 1 to 3 ms). After the RTC
is set and checked, the host appends one line to the stopped boot's
journal segment, in the journal's format: `{"b", "t", "k": "host",
"utc"` (the host's time at `t`), `"rtc"` (the RTC there, before the
set), `"n"` (readings kept), `"spread"` (of their host-minus-`t`, ms),
`"set"` (ms added to the RTC, null when not set), `"check"` (the lowest
host-minus-RTC difference after the set), `"ntp"` (the host's clock
minus NTP, ms), `"ntp_rtt"` (that sample's round trip, ms)`}`: the
laptop's own error against UTC, measured beside the board's commands
when it is online (`tools/sntp.py`: the lowest-delay sample of a few
SNTP queries to each server, the pool's by default; `NTP=<server,...>`
or `NTP=off` on the command line), null offline, the command then at
most 2 s slower. No line, the reason printed
(`host line: not written, ...`), when fewer than 4 readings carry `t`
(safe mode, a skipped boot, a board never configured: the application
is not running) or when `t` departs from the host's clock by more than
200 ppm (plus 10 ms) since the boot's previous `host` line (the laptop's
clock stepped between them). `make configure`'s line lands in the boot
of the old configuration (another address, perhaps); without a line it
sets the RTC all the same. `make journal` takes the end anchor before
the copy: when its line passes these checks, it sets the RTC to the
host's UTC (the next boot starts on the laptop's time) and writes the
line with the set; otherwise it sets nothing (every set of the RTC is in
a journal); the copy and the reset follow whatever happened. The
summary prints the last `host` line of a boot (the RTC minus the host's
clock there, the set and its check) and the rate of `t` against the
host's clock since the boot's first `host` line, else since the `boot`
record's `utc` (the RTC at boot: the host's time when a configure or a
journal read set it before that boot's reset), and the rate against NTP
when both ends carry `ntp` (for the `boot` record's `utc`, that of the
previous boot's last `host` line with a set): over minutes, the only
meaningful one, the laptop's clock moving by tens of ms. The analysis
(`tools/survey.py`, `tools/field.py`) does not use the `host` lines yet:
it places the boots as above (the gateway's offsets, the `clock` lines,
the `boot` record).

A range survey (`tools/survey.py`) sets the journals of a walking box and
of boxes at fixed positions against the walker's track. Before the walk,
configure the gateway (`make configure`: its RTC set) and keep it
powered, with test traffic on (the nodes' clocks come from it); after
it, read each journal back (`make journal PORT=... OUT=build/walk/box3`), export the walk from
Garmin Connect as a GPX file and read the fixed boxes' positions from a
map (decimal degrees); then

    tools/survey.py --gpx walk.gpx --walker 3 --at 0=LAT,LON --at 7=LAT,LON \
        --out build/walk build/walk/box3/journal build/walk/base/journal build/walk/box7/journal

Each minute record covers a window since the previous one; its UTC comes
from its box's clock (above: a node's through the gateway's offsets, else
its own anchors; `survey.md` has the clocks' section of `--clocks`) and
the walker's position at its middle from the track (interpolated; none beyond its ends nor across 30 s without a
point). `survey.csv` holds one row per window and link direction (`down`:
the walker hears a fixed box; `up`: a fixed box hears the walker) with the
distance, the frames heard in the window, RSSI and SNR means, last margin,
the walker's test messages and parent, and on the gateway's rows the
walker's messages it received; `survey.md`, also printed, a table per
link and direction by distance band (`--band`, 50 m): windows, share
heard, frames, RSSI and SNR means, lowest margin, the walker's messages
and its share of windows through a relay, then the farthest distance
heard; under the gateway's, the walker's messages submitted, received
and the delivery share by band. Submitted and received come from
different boxes' windows: the latency (seconds, against windows of 10 s)
and the retries move a few messages across windows and bands. The
records it cannot place are counted at its top. A boot whose
start the journal's bound removed is left out: with `journal.minute_s` at
10 s, the bound holds about a sixth of the hours above, so read the
journals back soon after the walk.

Test traffic (`src/sily/traffic.py`) measures the mesh in the field before
punches exist. With `traffic.enabled` in the network file, every node
sends a numbered class 1 message to the gateway on port 110 (high
priority, as punches) every `traffic.period_s` (30 s; each interval within
`jitter_pct`, 25 %, of it, the first at a random phase after the node's
first attachment), of `traffic.size` bytes (10, a punch's, to 200). A
period that would take the messages of 5 nodes through one relay above
half its duty-cycle budget is refused (for 10 bytes: 8 s at SF7, 14 s at
SF8, 26 s at SF9). The gateway always counts what it receives, per node:
messages received against expected (the span of the numbers of each node
boot: a reboot is neither losses nor duplicates; losses before the first
and after the last message received of a boot are not seen, the node's own
counts are), duplicates, reordered; and the latency *above the best case*:
the clocks of the boxes are not synchronised and no downward route exists
yet, so each message gives the gateway's reception time minus the node's
submission time, the unknown clock offset included, and the figure is that
minus its smallest value over the last 10 minute records of that node
boot. It shows queueing, medium access, retries and holding above the
fastest delivery seen, not the absolute delay (median, 90th percentile and
maximum per minute record). The same values give each node's *clock
offset*: per minute record, the smallest reception minus submission time
less the time on air of the hops the gateway can tell (its own frame
when the frame's link source is the node, 66 ms for 10 bytes at SF7;
that and a relay's frame otherwise, 133 ms), with the node's clock at
that message's submission (`offset_ms`, `offset_t`, the last columns of
the node's row): the gateway's clock minus the node's, plus what is left
of the fastest delivery's delay, from which `tools/survey.py` places the
node's journal (above). Nodes count their messages submitted,
accepted, refused at submission and failed afterwards, per reason. The
figures go into the `tt` field of the minute records and into
`App.status()` (`traffic`); the summary of `make journal` gives them over
the run.

The OLED display (`src/sily/display.py`), seen through the box's window,
shows four pages of `App.status()` in turn, 5 s each, refreshed every
second, each headed by the box (`GW0 base`, `N3 box3`) and the page
number: state (`ADDRESS SHARED` first while another board is heard at
the box's address, as the page's alarm below; attached, parent, rank,
battery, operating mode);
neighbours (address, margin in dB, ETX; `*` the preferred parent, `+`
another member of the parent set; parents first, as many as fit); test
traffic (on the gateway, per node, delivery % and median latency above the
best case in ms; on a node, its messages sent, accepted, refused, failed);
health (boot number, uptime, free heap, duty cycle used in % of the
budget, transmit queue, journal lines, frames sent and received). The box
file's `display.mode`: `always`, `window` (on for `window_min` minutes
after the application starts, then powered off) or `off` (never touched,
nor in safe mode). The display shares the asyncio loop with the mesh: it
never sends a whole frame (about 25 ms on I2C) but only the text lines
that changed, one 8-pixel row (about 3 ms) at a time, the loop free
between rows; the minute records keep the longest row write and page
refresh (`ow`, `or`, ms; in the summary of `make journal`). A display
absent at start or failing later is journaled (`ev` `display`) and the
application goes on without it.

Each box can serve a status page to a phone over its own WiFi access point
(`src/sily/web.py`, the page `src/sily/page.html`). The box file's `wifi.ap`
sets it: SSID `<prefix>-<name>` (`SILy-relay1` with the template), WPA2 with
the box file's password (8 to 63 characters; the template's is refused). The
access point starts after the display and stays on while the application
runs. A phone joins it (Android may warn that the network has no internet:
stay connected) and opens http://192.168.4.1/: the page asks the box for
`/status.json` every 5 s (none while hidden) and says how old its data is.
Each poll carries the phone's time (`/status.json?now=<ms since the Unix
epoch>`), which anchors the box's journal to UTC (`clock` lines, above);
the page shows the box's clock in the phone's time zone, with its offset
from UTC (`clock 16:30:00 UTC+1`, or `not set`).
The page is one file without library (no internet on the access point),
laid out for a phone held outdoors (large high-contrast text, no
horizontal scrolling, the header and its freshness mark kept on top) and
in two columns on a screen 900 px wide or more; it follows the phone's
light or dark setting. Its script
keeps one state, updated by each answer, from which every part of the page
is drawn again; all the figures below are derived in the browser from
`/status.json` as it was. Every box opens with a banner, then the event
log, then its own view (folded on a phone at the gateway): state
(attached, parent, rank), duty cycle, queue, heap, journal, frames; its
neighbours (margin, ETX, d_in, age, then the last margin, RSSI and SNR,
hidden on a phone; parents first); its test traffic, the gateway's reply
turnaround of the last minute and the web server's counters. A node's
banner gives its attachment, parent, battery, duty cycle and queue, and
its alarms (detached, address shared, battery, duty cycle). The
gateway's banner gives the nodes ok, late (no presence for 2.5 presence
periods, judged by the gateway, `sily.nodes`), silent (4.5 periods) and unreachable (their
parent chain does not reach the gateway: no hops); the recent delivery of
the test traffic (the received and expected counts' increase between the
answers of the last 5 minutes, beside the total); the weakest uplink
margin (a node's topology entry for its preferred parent and, below the
gateway, the gateway's own reading of the node: the lower one); the lowest
battery and the gateway's duty cycle; then the alarms, the red ones
first: the gateway's address shared (another board heard at it, a
frame with a counter the gateway did not send, within the silence limit,
2.5 presence periods: as long as the link engine refuses a jump for a
counter-behind notice; a spare gateway left powered at address 0 draws
the nodes' messages; on a node, the same alarm for its own address);
a node silent or unreachable; report flags D (duty cycle above
80 %), Q (queue overflow), R (rank errors), A (address conflict, red), K
(authentication failures, red); a node's uplink margin, recent delivery or
battery below its threshold (silent nodes left out: their figures are
old); the recent delivery of all nodes; the gateway's battery and duty
cycle (red); reports of nodes beyond the bound of 64. The thresholds are
constants at the top of the page's script:

- uplink margin 10 dB: the margin M every link of a route should keep
  (MESH_DESIGN §5, forest, bodies, rain, antenna orientation);
- recent delivery 95 %, judged on at least 20 expected messages (one loss
  alone, 95 %, never raises it), over a sliding window of 5 minutes: no
  target is documented, class 1 retries should deliver nearly every
  message;
- battery 3.50 V: one Li-ion cell, empty at about 3.0 V
  (`docs/hardware.md`), has little charge left below about 3.5 V;
- duty cycle 80 % of the budget: the threshold of the presence flag D
  (`DUTY_HIGH_PERCENT`, `src/mesh/link.py`);
- late and silent: the gateway's states (`sily.nodes`; the silent limit is
  the root's "node silent" alarm, MESH_DESIGN §13);
- no answer for 20 s: the data marked old, and a gap in the event log.

An alarm raised clears only past its threshold plus a margin (1 dB, 2
points of delivery, 60 mV, 5 points of duty cycle), so that a figure
hovering at its threshold does not fill the log. Below the banner, the
gateway draws the network: itself on top, the nodes in rows by hop count
(six per row at most), the unreachable ones apart below; the preferred
parent links solid, labelled with the uplink margin (and the link's
delivery when below 95 %), the other links of the parent sets dashed, the
other links heard thin (from the nodes' topology reports
and the gateway's neighbours); each node coloured by state, marked `!`
with an alarm (its links and their margins in its tooltip). Then one card per node (state, hops, uplink margin and
link delivery, test traffic recent and total, battery and mode, flags,
restarts and parent changes), and the detailed table (folded on a phone,
open on a wide screen): state, last heard, parent, hops, rank (the
gateway's neighbours), uplink margin, battery, mode, report flags, links,
test traffic received, its delivery in total and recent, its latency,
presences and restarts, parent changes, firmware. The event log, in the
phone's local time and newest first, comes from comparing each answer
with the previous one: the start of the watch, a node heard, turning
late, silent, unreachable or ok again, restarting (its restart count
rising), changing parent, an alarm raised or cleared (flags included), the
box rebooting (its boot number changing) and, on a node, its own
attachment and parent; a gap when no answer came for more than 20 s, with
its reason (no answer, page hidden or phone locked, page closed, another
box watched), so that the log never implies what it did not see. The
DODAG version is not shown: the root issues one at its boot and, for 4
presence periods after it, when it follows a network ahead of it, both
covered by the gateway's reboot. The log keeps 200 entries and, with the
last state compared, is kept in the browser's `localStorage` per box
(every box answers at 192.168.4.1): a reload, or a phone moving between
access points, keeps it; the page works without it (private window,
storage refused). The `clear` button empties it.
The page is read-only and carries no key, fingerprint nor password. The
server shares the loop with the mesh: the JSON is sent in 512-byte pieces,
at most 3 connections at once, every request and response bounded in time;
the minute records keep its requests, errors, longest synchronous stretch
and the stations joined (`web`). To switch the access point off, set
`"ap": null` in the box file and run `make configure` again. An access point
or server failing at start is journaled (`ev` `wifi`) and the application
goes on without them.

## Field capture

A sniffer is a board configured as a box (`make configure`: profile, SF,
power as the network's; any free address) whose radio only listens: `make
sniff PORT=... OUT=...` stops its application (mpremote's Ctrl-C at
connection, then its soft reset, after which `main.py` does not run, as
for `make box-check`), runs `src/sily/sniff.py` in its place and writes
into `OUT` (default `build/sniff/capture.txt`, replaced) every line the
board prints, each stamped with the host's UTC: a first `SNIFF` line with
the radio settings, the board's ticks and RTC, then per frame heard its
ticks and UTC at reception, RSSI, SNR and bytes in hex (`C` lines: the
frames whose CRC failed). The board never transmits, never uses the key
and writes nothing to flash (each line costs about a ms, estimated).
Ctrl-C ends the capture without losing a line (`tools/sniff.py`), then a
second mpremote stops the board's sniffer: radio asleep, the REPL free,
an `END` line with the radio's counters and the start guard's state
(crashes, skip flag), which nothing touched: the board's next reset (or
power-on) starts its application, a box that joins the mesh and
transmits: reset it after the run.

`make sniff-trace CAPTURE=... NETWORK=... BOXES="..."` (`tools/capture.py`,
on the unix port: the AES of `mesh.ccm` is MicroPython's) turns a capture
into a trace in the format of `sim/trace.py` (written next to it as
`.jsonl`, or to `OUT`), which `tools/traceview.html` opens as it opens a
simulated one: one lane per box of the box files (and per other
transmitter heard), the sniffer's lane with each reception, each frame
decoded as the recorder decodes it (`sim.trace.decode_frame`) with the
frame key derived on the host from `NETWORK` as `make configure` derives
it, and the boxes' rank, DODAG version and preferred parent as their
frames tell them (the parent: a box's own presence goes first to it),
which draws the DODAG tree in the graph. A sniffer cannot show the frames
it did not receive (out of its range, collided there; its CRC errors are
counted, not traced), what each box heard or lost, carrier sense,
backoffs, queues, counters, submissions, deliveries and failures (the
messages panel leaves them pending), parent sets, nor a change in a box
until the box sends again; its times are its own, a frame's start its
reception less its time on air.

The converter also prints, per transmitter, the frames heard, opened by
the key, not opened (the key fails: another network, or no `NETWORK`
given) and undecodable, and the **ciphertext check**, the evidence that
frames travel encrypted: each decoded payload of 4 bytes or
more is searched for in its raw frame's bytes, and each one found is
reported (exit status 1); shorter ones are counted, not judged (a 3-byte
match occurs by chance about once in 10^5 frames). Without `NETWORK`
every frame shows as not opened. The converter needs about 5 KB of heap
per frame (`CAPTURE_HEAP`, default 256M: some 50 000 frames) and about
3 s per hour of a five-box network.

## Field analysis

`make field JOURNALS="..." [NETWORK=...] [MARKS=...] [FROM=... TO=...] [TRACE=...] [OUT=...]`
(`tools/field.py`, CPython 3) sets the journals of several boxes, each
read back by `make journal` (`OUT/journal`), on one clock and writes
them as one trace in the format of `sim/trace.py`, `OUT/field.jsonl`
(default `build/field`), which `tools/traceview.html` opens: one lane per
box, named by its address. Each boot is placed as `tools/survey.py`
places it: a node's by the gateway's clock offsets when it has some,
else by its own anchors, the gateway's by its anchors (*Application*,
the field journal). The box is that of a journal's last boot record.
Left out and counted: a boot under another address (a board configured
for another box keeps its journal), in safe mode, of another network (a
key fingerprint other than the gateway's), without anchor nor offsets,
or wholly outside `FROM`/`TO` (the earlier tests a
journal still holds; times in ISO 8601 with their zone, `Z` for UTC or
the local offset: `2026-11-24T19:30:00Z`, `2026-11-24T20:30:00+01:00`).
Time 0 is the earliest placed line, floored to the second; its UTC is
the header's `utc0`. `NETWORK`, the network file, gives the profile of the
header's radio figures (default EU 869.525 MHz).

What the trace holds: each boot (reset cause, version, build) and its
end (`stop`, `fatal`, or without an end line, a power cut or a reset as
the next boot's reset cause tells, placed at the boot's last line: a
power cut loses up to `journal.sync_s` of lines before it), the gaps
where a box has no placed line, the state of each box (rank, DODAG
version, preferred parent, parent set, attached) from its events,
polled once a second, and its minute records, its transmit queue, the
increase of its counters per minute record (named as in the simulator
where they are the same), its failed messages, and the links it heard
(its neighbour rows: present or not, loss as 1 − d_in, RSSI and SNR,
written on a change of 10 points of d_in or of 3 dB). It lacks what a
journal does not tell: the frames themselves, receptions, carrier
sense, backoffs, submissions and deliveries (the viewer's messages
panel stays empty; a `make sniff` capture shows the frames, merged
with `TRACE`, below).

Marks: what the operator noted during the test, from the phone's clock,
in `MARKS`, a file of one `UTC LABEL` per line (blank lines and lines
starting with `#` skipped; `tools/field.py --mark UTC=LABEL` adds one
on the command line):

```
# rehearsal, the phone's time
2026-11-24T20:05:00+01:00 phase diamond
2026-11-24T20:31:05+01:00 off 1
2026-11-24T20:31:30+01:00 leaf moved
2026-11-24T20:41:10+01:00 on 1
2026-11-24T20:46:00+01:00 phase end
```

`off ADDRESS` (a box switched off), `on ADDRESS` (back on), `phase NAME`
(a phase starts, until the next one or the trace's end) or free text.
Each goes into the trace as a scenario event (`mark`, and `switch-off`
for `off`) and into the figures.

A capture's trace, `TRACE` (`make sniff-trace`; `tools/field.py
--capture`), merges the frames a sniffer heard into the trace: each
frame and its end on its transmitter's lane, the sniffer's lane with its
receptions, and the states of a transmitter without journal as its
frames tell them (a box with a journal keeps its journal's alone: beside
it, the frames' states would flip its version back and forth). The
capture's time 0 is placed at its UTC, the header's `utc0` (the
sniffer's RTC when set, else the host's clock at its start), else the
UTC its label ends with (a trace converted before `utc0` was written);
without either the merge is refused (exit status 1). Time 0 of the
merged trace is then the earliest line of the journals and of the
capture. The residual is the sniffer's clock against the gateway's: the
sniffer's RTC (or the host's clock) as set at its start, then its
crystal (some 90 ms an hour at 25 ppm), against the gateway's RTC and
anchors, through which the nodes are placed; it is not measured. The
header takes the capture's radio settings, the boxes of both (the
journals' names first, then the sniffer) and both labels; `eof` a box's
counts from its journal, the capture's for the others.

`OUT/field.md`, also printed, reports the trace's span and records,
then, each section stating the resolution of its times (an event's poll,
once a second; the minute records' period R):

- the inputs: per box the boots placed and left out per reason, the
  lines placed and skipped; the marks;
- formation and joins: T0, the gateway's first boot record; per node
  boot, the time from T0 (or its later boot) to its first attachment and
  to its first grounded state, and its hops then; the network's
  formation, the last join among the nodes up at T0; the hops of each
  node at the end of each phase (the parent chain of the boxes' states,
  a box without journal by the gateway's last presence report of it;
  `≥k` when the chain breaks: a box on it detached, down or unknown). A
  `phase` mark at the test's end closes the last phase measured;
- gateway restarts: per later gateway boot, the time since the `off 0`
  mark before it, its reset cause (for information: the RST button reads
  as a power-on, like a power cut), its version before and after; per
  node, attached or not at the return, which sets its bound, the
  simulator's worst (`RootReboot`: 2.2 P when still attached, a short
  restart; 5.4 P when detached, a long one), the interval in which it
  settled (attached, grounded and on the new version: its first minute
  record so, after the previous one), in s and in presence periods P
  against that bound, its first test message counted by the gateway, its
  test messages failed around the return and its detaches just after;
  with a capture, its first frame heard carrying the new version; the
  restart short, long or mixed by its nodes;
- switch-offs of nodes: at an `off` mark (noting the box's journal when
  it goes on after the mark), else inferred for a boot without end line
  (from the later of its last line and the start of the last minute
  record window in which another box counted its frames, to one sending
  period after that window); per child of the box then, the times to
  leave it, to be attached and grounded elsewhere, its new parent and its
  test messages failed on the way; the gateway's late and silent alarms
  for the box (2.5 P and 4.5 P after its last presence received); with a
  capture, a box without `off` mark is off from the end of its last
  frame heard to one sending period after it;
- delivery, latency and losses of the test traffic, per node: the
  gateway's counts (received of expected, duplicates, reordered, late,
  stale, node boots) summed over its boots, per phase and over the
  trace; the node's own (submitted, accepted, refused and failed per
  reason) and the messages the gateway cannot see (submitted minus
  expected: before the first or after the last one received of a node
  boot, or sent while the gateway was down; below 0 when the node's last
  lines were lost to a power cut); the latency above the best
  case as `tools/journal_summary.py` reads it (samples, median of the
  per-period medians, highest p90, maximum);
- the duty cycle per box and boot: the highest `dc` of the minute
  records (the time on air in the board's one-hour window, kept across
  resets, cleared at power-on), its time and share of the profile's
  budget, the share of time on air over the first hour (an upper bound
  after a reset other than a power-on), the duty-cycle waits and drops
  (0 expected);
- with a capture, the capture comparison: its time 0 and how it was
  read, its span and records merged; per box, its frames heard against
  those it sent (the link's `tf` between the same minute records: the
  sniffer misses the frames that collide where it is), and its `dc` at
  each minute record against the time on air of its frames heard in the
  hour before (from its power-on or its first boot placed, if later), a
  second left out at each
  end for the times' residual: `dc` at least that expected (the worst
  margin, the records below 0);
- the clocks' section of `tools/survey.py --clocks`, with the boots of
  another address a journal holds.

## Bench

`sily.bench` runs one link engine on a board with a line console (state
dump, send, echo, flood, carrier sense survey, neighbour filter), on the
node assembly of the application (`sily/stack.py`), started by hand from
the REPL once the application is stopped (Ctrl-C):

```python
from sily import bench

bench.run(1)  # address 1, SF7, bench password, -9 dBm
bench.run(2, allow=(1, 3))  # address 2, hears only 1 and 3
```

With the code deployed on two boards, `tools/bench.py` drives both and
records the measurements:

```sh
~/git/t3s3-micropython/.venv/mpremote/bin/python tools/bench.py --a <port A> --b <port B>
```

## References

- SportIdent SRR: <https://www.sportident.com>.
- MeOS: <http://www.melin.nu/meos/en/>.
- LilyGo T3S3: <https://github.com/Xinyuan-LilyGO/LilyGo-LoRa-Series>.
- MicroPython: <https://micropython.org>; LoRa drivers:
  <https://github.com/micropython/micropython-lib/tree/master/micropython/lora>.

## License

GPL-3.0, see `LICENSE`.
