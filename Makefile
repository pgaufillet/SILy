# SILy: host tests, lint, firmware and deployment.
#
# Tools come from the t3s3-micropython development environment: MicroPython
# source tree, ESP-IDF, unix port binary (`make unix` there) and a venv with
# mpremote, esptool, ruff and codespell (`make venv` there).

T3S3 ?= $(HOME)/git/t3s3-micropython
MICROPYTHON ?= $(T3S3)/micropython/ports/unix/build-standard/micropython
MPY_LIB ?= $(T3S3)/micropython/lib/micropython-lib
VENV ?= $(T3S3)/.venv/mpremote
MPREMOTE ?= $(VENV)/bin/mpremote
RUFF ?= $(VENV)/bin/ruff
CODESPELL ?= $(VENV)/bin/codespell

# Serial device of the board for flash and deploy.
PORT ?= /dev/ttyACM0

# Firmware variant built out of tree by the t3s3-micropython Makefile.
BOARD = SILY_T3S3
BOARD_DIR = $(CURDIR)/firmware/$(BOARD)

# Host tests: application sources, the host-only simulator (sim/, from the
# repository root) and micropython-lib's unittest, without installing anything
# into the MicroPython tree.
TEST_PATH = .frozen:$(CURDIR)/src:$(CURDIR):$(MPY_LIB)/python-stdlib/unittest
# Heap of the unix port for host tests (default 2 MB): simulated hours of
# multi-node traffic keep their traces in memory.
TEST_HEAP ?= 32M

# TLA+ models of spec/ (TLC from tla2tools.jar, Java 11 or later), run by
# spec/run.sh: JOBS configurations at a time, each with WORKERS TLC workers
# and a Java heap of HEAP (-Xmx; with JOBS > 1 both default to a share of
# the processors and memory), MAXSECS a time limit per configuration, the
# quick tier the configurations recorded in spec/durations.txt at most
# QUICK_SECS seconds. NICE prefixes local runs (NICE="nice -n 19").
TLA_JAR ?= $(HOME)/.local/lib/tla2tools.jar
JOBS ?= 1
WORKERS ?=
HEAP ?=
MAXSECS ?=
QUICK_SECS ?= 60
NICE ?=
SPEC = $(NICE) env TLA_JAR=$(TLA_JAR) JOBS=$(JOBS) WORKERS=$(WORKERS) HEAP=$(HEAP) \
	MAXSECS=$(MAXSECS) QUICK_SECS=$(QUICK_SECS) sh spec/run.sh

# Full tier on a remote Linux machine (spec/remote.sh): SPEC_HOST=user@host,
# SPEC_DIR the remote directory, SPEC_JOBS configurations at a time there,
# SPEC_NAMES what to run (all, quick or configuration names), the results
# fetched into SPEC_FETCH.
SPEC_HOST ?=
SPEC_DIR ?= sily-spec
SPEC_JOBS ?= 8
SPEC_NAMES ?= all
SPEC_FETCH ?= build/spec-remote
SPEC_REMOTE = env TLA_JAR=$(TLA_JAR) REMOTE_DIR=$(SPEC_DIR) FETCH=$(SPEC_FETCH) \
	JOBS=$(SPEC_JOBS) WORKERS=$(WORKERS) HEAP=$(HEAP) MAXSECS=$(MAXSECS) \
	QUICK_SECS=$(QUICK_SECS) sh spec/remote.sh

# Per-box hardware check (`make box-check`, src/sily/boxcheck.py,
# docs/hardware.md) on the board at PORT, its code deployed: BATTERY=0 for a
# board without battery (its reading reported, not judged), HOLD seconds of
# LED blinking, test page and WiFi access point. Fails unless the last line
# is `SUMMARY: PASS`.
BATTERY ?= 1
HOLD ?= 15

# Box configuration (`make configure`, tools/box.py): NETWORK, the network
# file, and BOX, the box's file (both kept outside the repository: they hold
# passwords; templates in tools/), merged and checked, the key derived on
# the host, written to the board at PORT as /config.json; then the start
# guard is cleared, the RTC set to the host's UTC, a `host` line (the
# laptop's anchor) appended to the stopped boot's journal and the board
# reset (the application starts).
NETWORK ?=
BOX ?=
PYTHON ?= $(VENV)/bin/python

# Journal read-back (`make journal`, tools/box.py journal,
# tools/journal_summary.py): the application of the board at PORT stopped
# (mpremote's Ctrl-C: a `stop` line, the journal synced and closed), the
# laptop's end anchor taken and, when it passes its checks, the RTC set to
# the host's UTC and a `host` line appended to the journal; its /journal
# copied into OUT/journal (OUT given on the command line, else
# build/journal; an earlier copy there replaced), the board reset (the
# application starts again, in a new segment), then the summary printed.
JOURNAL_OUT = $(if $(filter command line,$(origin OUT)),$(OUT),build/journal)

# The host's clock against NTP in the `host` line of `make configure` and
# `make journal` (tools/sntp.py): NTP, the servers, comma-separated (unset:
# the pool's, 0 to 2.pool.ntp.org), or off for none. Offline, the line's
# `ntp` and `ntp_rtt` are null and the command waits at most 2 s more.
NTP ?=
NTP_OPTION = $(if $(NTP),--ntp $(NTP))

# Field capture (`make sniff`, tools/sniff.py, src/sily/sniff.py): the board
# at PORT, configured as a box, its application stopped, prints every frame
# it hears; each line, stamped with the host's UTC, goes into SNIFF_OUT (OUT
# given on the command line, else build/sniff/capture.txt; replaced) until
# Ctrl-C, then the board's sniffer is stopped (radio asleep, the REPL free;
# its next reset starts the application). `make sniff-trace`
# (tools/capture.py, on the unix port: the AES of mesh.ccm) turns the
# capture CAPTURE into a trace for tools/traceview.html (OUT given on the
# command line, else CAPTURE with .jsonl), the boxes named by their files
# BOXES and the frames opened by the key derived from NETWORK (none
# without it), and prints the frames per transmitter and the ciphertext
# check; heap CAPTURE_HEAP.
SNIFF_OUT = $(if $(filter command line,$(origin OUT)),$(OUT),build/sniff/capture.txt)
CAPTURE ?= build/sniff/capture.txt
BOXES ?=
CAPTURE_HEAP ?= 256M
CAPTURE_OPTIONS = $(if $(NETWORK),--network $(NETWORK)) \
	$(if $(filter command line,$(origin OUT)),--out $(OUT))

# Field analysis (`make field`, tools/field.py, CPython 3): the journals
# JOURNALS (directories `make journal` copied, OUT/journal, one per box)
# placed on one clock as one trace for tools/traceview.html, field.jsonl,
# and its report, field.md, also printed, into FIELD_OUT (OUT given on the
# command line, else build/field); NETWORK, the network file, gives the
# profile; FROM and TO (YYYY-MM-DDThh:mm:ss and a zone, Z or +hh:mm) leave
# out the boots wholly outside them; MARKS, a file of the operator's notes
# (one "UTC LABEL" per line: off ADDRESS, on ADDRESS, phase NAME or free
# text), places them in the trace and the figures; TRACE, a capture's trace
# (`make sniff-trace`), given on the command line (TRACE also names the
# command of `make trace`), merges its frames into the trace and the figures.
FIELD_OUT = $(if $(filter command line,$(origin OUT)),$(OUT),build/field)
JOURNALS ?=
FROM ?=
TO ?=
MARKS ?=
FIELD_OPTIONS = $(if $(NETWORK),--network $(NETWORK)) $(if $(FROM),--from $(FROM)) \
	$(if $(TO),--to $(TO)) $(if $(MARKS),--marks $(MARKS)) \
	$(if $(filter command line,$(origin TRACE)),--capture $(TRACE))

# Top-level entries of src/ copied to the board's filesystem root, from a
# staged copy without the host's __pycache__ directories (files of the
# board's root that src/ lacks, /config.json among them, stay). The staged
# copy only gains sily/build.py, the build id (the commit, `git describe`; `unknown`
# outside a git tree) that `sily.build_id` reads for the boot record.
DEPLOY_DIR = build/deploy
DEPLOY_ITEMS = $(filter-out __pycache__,$(notdir $(wildcard src/*)))

LINT_PATHS = src sim tests tools docs firmware Makefile README.md

# Scenario suites on several seeds (`make seeds`, tests/seeds.py): seed
# shifts SEEDS_FIRST to SEEDS_FIRST + SEEDS - 1 in chunks of SEEDS_CHUNK
# shifts, SEEDS_JOBS chunks at a time, their JSON lines into SEEDS_OUT, then
# the failure rates per test class and each failing (shift, class, test)
# with the command reproducing it alone; fails on a failing, missing or
# crashed shift. SEEDS_CLASS: only these test classes (CLASS or
# MODULE.CLASS). SEEDS_JOBS=1: the shifts in turn, with the unittest output.
SEEDS ?= 500
SEEDS_FIRST ?= 0
SEEDS_JOBS ?= 8
SEEDS_CHUNK ?= 5
SEEDS_CLASS ?=
SEEDS_OUT ?= build/seeds
SEEDS_PY = env MICROPYPATH=$(TEST_PATH) $(MICROPYTHON) -X heapsize=$(TEST_HEAP) tests/seeds.py
SEEDS_OPTIONS = $(foreach c,$(SEEDS_CLASS),--class $(c))
SEEDS_JOB = $(SEEDS_PY) "$$2" --first "$$1" --json $(SEEDS_OPTIONS)

# Simulator benchmark (`make simbench`): grid of NODES boards for MINUTES
# simulated minutes from SEED.
NODES ?= 30
MINUTES ?= 10
SEED ?= 1

# Large-network suite (`make large`, tests/large.py): every scenario and
# topology at 30 nodes on LARGE_SEEDS seeds, plus one 64-node run per
# scenario, LARGE_JOBS runs at a time; RUN="SCENARIO TOPOLOGY SEED [NODES
# [LOAD]]" runs one of them alone with its full report (TOPOLOGY: domain,
# star, star-domain, star2b, geometric, or for single runs grid, course: at
# most 14 nodes; LOAD: s15, the default, steady or idle). The star runs at
# s15 are overload cases: result "overload" when they pass on their
# recovery criterion.
LARGE_SEEDS ?= 3
LARGE_JOBS ?= 4
RUN ?=
LARGE = env MICROPYPATH=$(TEST_PATH) $(MICROPYTHON) -X heapsize=$(TEST_HEAP) tests/large.py

# Sweeps of the large-network suite (`make sweep`): the runs of `large.py
# sweep-plan $(SWEEP)` (e.g. SWEEP="--seeds 1-300 --topologies star
# --loads steady"), SWEEP_JOBS at a time, each recorded into SWEEP_OUT
# (a run already recorded there is skipped: an interrupted sweep resumes),
# then their failure rates with 95 % Wilson intervals; SWEEP_VARIANT and
# SWEEP_REV label the records.
SWEEP ?=
SWEEP_JOBS ?= 4
SWEEP_OUT ?= build/sweep
SWEEP_VARIANT ?= current
SWEEP_REV ?= $(shell git describe --always --dirty --exclude='*' 2>/dev/null)

# Verification campaigns (tools/campaign.py, tools/campaign.sh): `make
# campaign-plan` prints the jobs of the plan CAMPAIGN_PLAN (one group per
# line: large-network runs, seeds shifts, the TLC models), their cost per
# group from the time table CAMPAIGN_TIMES and the wall time on
# CAMPAIGN_JOBS vCPUs. `make campaign` starts them on a rented machine,
# CAMPAIGN_HOST=user@host, in CAMPAIGN_DIR there: the TLC models (SPEC_JOBS
# configurations at a time; WORKERS, HEAP, MAXSECS passed on) beside one
# pool of the other jobs under nice, CAMPAIGN_JOBS at a time, for this tree
# (label current) and each tree of CAMPAIGN_TREES ("LABEL=DIR ...").
# `make campaign-fetch` tells its progress; once it has ended, copies its
# records into CAMPAIGN_FETCH, merges their run times into CAMPAIGN_TIMES,
# packs them (records-REV.tar.xz) and judges them: `bounds` of each label,
# and with BASELINE (the records of an earlier campaign, a directory or a
# .tar.xz) `compare` of its label BASELINE_LABEL with each label, COMPARE
# more options (--exact: record identity, for a change meant to keep
# behaviour).
CAMPAIGN_PLAN ?= tools/campaign.txt
CAMPAIGN_JOBS ?= 32
CAMPAIGN_TIMES ?= tools/campaign_times.txt
CAMPAIGN_HOST ?=
CAMPAIGN_DIR ?= sily-campaign
CAMPAIGN_TREES ?=
CAMPAIGN_FETCH ?= build/campaign
BASELINE ?=
BASELINE_LABEL ?= current
COMPARE ?=
CAMPAIGN = env MICROPYPATH=$(TEST_PATH) $(MICROPYTHON) -X heapsize=$(TEST_HEAP) tools/campaign.py
CAMPAIGN_REMOTE = env MICROPYTHON=$(MICROPYTHON) MPY_LIB=$(MPY_LIB) TLA_JAR=$(TLA_JAR) \
	PLAN=$(CAMPAIGN_PLAN) TIMES=$(CAMPAIGN_TIMES) JOBS=$(CAMPAIGN_JOBS) SPEC_JOBS=$(SPEC_JOBS) \
	WORKERS=$(WORKERS) HEAP=$(HEAP) MAXSECS=$(MAXSECS) REMOTE_DIR=$(CAMPAIGN_DIR) \
	FETCH=$(CAMPAIGN_FETCH) BASELINE=$(BASELINE) BASELINE_LABEL=$(BASELINE_LABEL) \
	COMPARE="$(COMPARE)" sh tools/campaign.sh

# Trace recording (`make trace`, tools/trace.py, sim/trace.py): TEST=MODULE[.CLASS]
# records every network a test class of tests/ builds, RUN="SCENARIO TOPOLOGY
# SEED [NODES [LOAD]]" one run of the large-network suite; JSON Lines files into OUT.
TEST ?=
OUT ?= build/trace
TRACE = env MICROPYPATH=$(TEST_PATH) $(MICROPYTHON) -X heapsize=$(TEST_HEAP) tools/trace.py $(OUT)

.PHONY: help check test seeds simbench large sweep sweep-summary campaign-plan \
	campaign campaign-fetch trace lint push-check firmware flash deploy box-check configure journal \
	sniff sniff-trace field \
	spec spec-quick spec-pass spec-defects spec-calibrate spec-remote spec-remote-fetch

help:
	@echo "make test                 host tests on the MicroPython unix port"
	@echo "make seeds [SEEDS=500 SEEDS_JOBS=8]  scenario suites on SEEDS seed shifts (not in check)"
	@echo "make simbench             simulator benchmark: wall clock, digest (NODES, MINUTES, SEED)"
	@echo "make large [LARGE_SEEDS=3] large-network invariants (not part of check); RUN=\"...\": one run"
	@echo "make sweep SWEEP=\"<sweep-plan options>\" [SWEEP_JOBS=4 SWEEP_OUT=build/sweep]  failure rates"
	@echo "make sweep-summary [SWEEP_OUT=build/sweep]  the failure rates of the records there"
	@echo "make campaign-plan [CAMPAIGN_PLAN=tools/campaign.txt CAMPAIGN_JOBS=32]  jobs, vCPU-h, wall time"
	@echo "make campaign CAMPAIGN_HOST=user@host [CAMPAIGN_TREES=\"LABEL=DIR ...\"]  start it there"
	@echo "make campaign-fetch CAMPAIGN_HOST=user@host [BASELINE=DIR|.tar.xz]  progress; when done,"
	@echo "                          the records, run times, bounds and comparison [COMPARE=--exact]"
	@echo "make trace TEST=M[.C]|RUN=\"...\" record traces of a test class or a large run [OUT=build/trace]"
	@echo "make lint                 ruff (check, format), codespell, no logbook references"
	@echo "make check                lint + test"
	@echo "make push-check           before a push: lint + the unpushed commits' messages and added lines"
	@echo "make firmware             build the $(BOARD) firmware"
	@echo "make flash PORT=<dev>     flash the $(BOARD) firmware"
	@echo "make deploy PORT=<dev>    copy src/ to the board and reset it"
	@echo "make box-check PORT=<dev> [BATTERY=0 HOLD=15]  per-box hardware check (docs/hardware.md)"
	@echo "make configure PORT=<dev> NETWORK=<file> BOX=<file>  write the box's /config.json, reset"
	@echo "make journal PORT=<dev> [OUT=build/journal]  laptop anchor, copy the box's journal, reset, summary"
	@echo "  configure, journal: [NTP=<server,...>|off] the laptop's clock against NTP (default: the pool)"
	@echo "make sniff PORT=<dev> [OUT=build/sniff/capture.txt]  frames heard by a box, until Ctrl-C"
	@echo "make sniff-trace [CAPTURE=...] [NETWORK=<file>] [BOXES=\"<files>\"] [OUT=<trace>]  capture"
	@echo "                          to trace (tools/traceview.html), per box counts, ciphertext check"
	@echo "make field JOURNALS=\"<dirs>\" [NETWORK=<file>] [MARKS=<file>] [FROM=<UTC>] [TO=<UTC>]"
	@echo "                          [TRACE=<capture trace>] [OUT=build/field]  the boxes' journals"
	@echo "                          as one trace on one clock, and a report; MARKS: a file of"
	@echo "                          \"UTC LABEL\" lines; TRACE: a capture's frames merged"
	@echo "make spec                 TLC: every model, each against its expected outcome (full tier)"
	@echo "make spec-quick           TLC: the models recorded at most QUICK_SECS=60 s (quick tier)"
	@echo "make spec-pass            TLC: the models that must hold"
	@echo "make spec-defects         TLC: the models that must fail (defects, limits)"
	@echo "make spec-calibrate       TLC: every model with MAXSECS=QUICK_SECS, to record durations"
	@echo "  spec options: JOBS=1 WORKERS HEAP MAXSECS QUICK_SECS=60 NICE=\"nice -n 19\""
	@echo "make spec-remote SPEC_HOST=user@host  start the full tier there, detached [SPEC_JOBS=8]"
	@echo "make spec-remote-fetch SPEC_HOST=user@host  its state; when done, logs and durations"

check: lint test

test:
	MICROPYPATH=$(TEST_PATH) $(MICROPYTHON) -X heapsize=$(TEST_HEAP) tests/run.py tests

seeds:
ifeq ($(strip $(SEEDS_JOBS)),1)
	$(SEEDS_PY) $(SEEDS) --first $(SEEDS_FIRST) $(SEEDS_OPTIONS)
else
	@mkdir -p $(SEEDS_OUT) && rm -f $(SEEDS_OUT)/seeds_*.jsonl && start=$$(date +%s) && \
	$(SEEDS_PY) plan $(SEEDS) $(SEEDS_CHUNK) --first $(SEEDS_FIRST) | xargs -P $(SEEDS_JOBS) -L 1 \
		sh -c '$(SEEDS_JOB) >$(SEEDS_OUT)/seeds_$$1.jsonl' seeds; \
	$(SEEDS_PY) aggregate --expect $(SEEDS_FIRST)-$$(($(SEEDS_FIRST) + $(SEEDS) - 1)) \
		$(SEEDS_OUT); status=$$?; echo "seeds: $$(($$(date +%s) - start)) s"; exit $$status
endif

simbench:
	MICROPYPATH=$(TEST_PATH) $(MICROPYTHON) -X heapsize=$(TEST_HEAP) tools/simbench.py $(NODES) $(MINUTES) $(SEED)

large:
ifeq ($(strip $(RUN)),)
	@dir=$$(mktemp -d) && start=$$(date +%s) && \
	$(LARGE) plan $(LARGE_SEEDS) | xargs -P $(LARGE_JOBS) -L 1 $(LARGE) run $$dir; \
	$(LARGE) summary $$dir $$(($$(date +%s) - start)); status=$$?; rm -rf $$dir; exit $$status
else
	$(LARGE) run - $(RUN)
endif

sweep:
	@mkdir -p $(SWEEP_OUT) && $(LARGE) sweep-plan $(SWEEP) >$(SWEEP_OUT)/plan.lst || exit 2; \
	SWEEP_VARIANT=$(SWEEP_VARIANT) SWEEP_REV=$(SWEEP_REV) \
		xargs -P $(SWEEP_JOBS) -L 1 $(LARGE) record $(SWEEP_OUT) <$(SWEEP_OUT)/plan.lst; \
	status=$$?; $(LARGE) aggregate $(SWEEP_OUT) || exit; exit $$status

sweep-summary:
	$(LARGE) aggregate $(SWEEP_OUT)

campaign-plan:
	$(CAMPAIGN) plan $(CAMPAIGN_PLAN) --jobs $(CAMPAIGN_JOBS) --times $(CAMPAIGN_TIMES)

campaign:
	@test -n "$(CAMPAIGN_HOST)" || { echo "make campaign CAMPAIGN_HOST=user@host"; exit 2; }
	$(CAMPAIGN_REMOTE) start $(CAMPAIGN_HOST) $(CAMPAIGN_TREES)

campaign-fetch:
	@test -n "$(CAMPAIGN_HOST)" || { echo "make campaign-fetch CAMPAIGN_HOST=user@host"; exit 2; }
	$(CAMPAIGN_REMOTE) fetch $(CAMPAIGN_HOST)

trace:
ifneq ($(strip $(TEST)),)
	$(TRACE) test $(TEST)
else ifneq ($(strip $(RUN)),)
	$(TRACE) large $(RUN)
else
	@echo 'make trace TEST=MODULE[.CLASS] or RUN="SCENARIO TOPOLOGY SEED [NODES [LOAD]]"'; exit 2
endif

lint:
	$(RUFF) check .
	$(RUFF) format --check .
	$(CODESPELL) $(LINT_PATHS)
	sh tools/public_text.sh

push-check: lint
	sh tools/public_text.sh --commits

firmware:
	$(MAKE) -C $(T3S3) build BOARD=$(BOARD) BOARD_DIR=$(BOARD_DIR)

flash:
	$(MAKE) -C $(T3S3) flash BOARD=$(BOARD) BOARD_DIR=$(BOARD_DIR) PORT=$(PORT)

deploy:
	rm -rf $(DEPLOY_DIR) && mkdir -p $(DEPLOY_DIR) && cp -r src/. $(DEPLOY_DIR)/ && \
		find $(DEPLOY_DIR) -name __pycache__ -prune -exec rm -rf {} +
	build=$$(git describe --always --dirty --exclude='*' 2>/dev/null || echo unknown) && \
		printf '# Generated by make deploy.\nBUILD = "%s"\n' "$$build" >$(DEPLOY_DIR)/sily/build.py
	cd $(DEPLOY_DIR) && $(MPREMOTE) connect $(PORT) resume fs cp -r $(DEPLOY_ITEMS) : + reset

box-check:
	@log=$$(mktemp) && $(MPREMOTE) connect $(PORT) exec \
		"from sily import boxcheck; boxcheck.run(battery=$(BATTERY), hold_s=$(HOLD))" | tee $$log; \
	tail -n 1 $$log | grep -q '^SUMMARY: PASS'; status=$$?; rm -f $$log; exit $$status

configure:
	@test -n "$(NETWORK)" && test -n "$(BOX)" || \
		{ echo "make configure PORT=<dev> NETWORK=<file> BOX=<file>"; exit 2; }
	$(PYTHON) tools/box.py config $(NETWORK) $(BOX) --port $(PORT) --mpremote $(MPREMOTE) \
		$(NTP_OPTION)

journal:
	rm -rf $(JOURNAL_OUT)/journal && mkdir -p $(JOURNAL_OUT)
	$(PYTHON) tools/box.py journal $(JOURNAL_OUT) --port $(PORT) --mpremote $(MPREMOTE) \
		$(NTP_OPTION)
	$(PYTHON) tools/journal_summary.py $(JOURNAL_OUT)/journal

sniff:
	@mkdir -p $(dir $(SNIFF_OUT))
	$(PYTHON) tools/sniff.py $(SNIFF_OUT) --port $(PORT) --mpremote $(MPREMOTE)

sniff-trace:
	env MICROPYPATH=$(TEST_PATH) $(MICROPYTHON) -X heapsize=$(CAPTURE_HEAP) tools/capture.py \
		$(CAPTURE) $(CAPTURE_OPTIONS) $(BOXES)

field:
	@test -n "$(JOURNALS)" || { echo 'make field JOURNALS="<dirs>" [NETWORK=<file>]'; exit 2; }
	$(PYTHON) tools/field.py $(FIELD_OPTIONS) --out $(FIELD_OUT) $(JOURNALS)

spec:
	$(SPEC) all

spec-quick:
	$(SPEC) quick

spec-pass:
	$(SPEC) pass

spec-defects:
	$(SPEC) defects

spec-calibrate:
	$(NICE) env TLA_JAR=$(TLA_JAR) JOBS=$(JOBS) WORKERS=$(WORKERS) HEAP=$(HEAP) \
		MAXSECS=$(QUICK_SECS) QUICK_SECS=$(QUICK_SECS) sh spec/run.sh all

spec-remote:
	@test -n "$(SPEC_HOST)" || { echo "make spec-remote SPEC_HOST=user@host"; exit 2; }
	$(SPEC_REMOTE) start $(SPEC_HOST) $(SPEC_NAMES)

spec-remote-fetch:
	@test -n "$(SPEC_HOST)" || { echo "make spec-remote-fetch SPEC_HOST=user@host"; exit 2; }
	$(SPEC_REMOTE) fetch $(SPEC_HOST)
