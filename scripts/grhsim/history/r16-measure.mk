SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ARCHIVE := $(ROOT)/ptmp/firrtl-ingest
ROUNDS := $(ARCHIVE)/F54/rounds
ROUND := $(ROUNDS)/R16
RUN := $(ROUND)/run
F49 := $(ARCHIVE)/F49
READY := $(ROOT)/testcase/xiangshan/ready-to-run
R15 := $(ROUNDS)/R15/attempt-1/emu/grhsim-compile/emu
FRONTIER := $(shell jq -er '.current.path' "$(ARCHIVE)/F53/frontier.json")
FRONTIER_SHA := $(shell jq -er '.current.sha256' "$(ARCHIVE)/F53/frontier.json")
GSIM := $(ROUNDS)/R07/gsim-baseline/gsim-compile/emu
PYTHON ?= $(ROOT)/.venv/bin/python
RELAY := $(ROUND)/measure_io.py
EVENTS := cycles:u,instructions:u,branches:u,branch-misses:u,stalled-cycles-frontend:u

export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1
export EMU_PROGRESS_EVERY_CYCLES := 100
export EMU_RUNTIME_PROFILE := 0
export EMU_PHASE_TIMING := 0

.PHONY: measure verify-traces
measure:
	@cd "$(ROOT)"
	sha256sum -c "$(F49)/$$(jq -er '.runtime_inputs' '$(F49)/identity.json')"
	printf '%s  %s\n' "$(FRONTIER_SHA)" "$(FRONTIER)" | sha256sum -c -
	sha256sum -c "$(ROUNDS)/R07/gsim-baseline/binary.sha256"
	test -x "$(R15)"
	taskset -c 2 true
	mkdir "$(RUN)"
	export TMPDIR="$(RUN)"
	perf record -q --clockid mono -F 79 -e cycles:u --no-buildid-cache \
	    -o "$(RUN)/preflight.data" -- perf stat -I 1000 -x ';' -e "$(EVENTS)" \
	    -o "$(RUN)/preflight.csv" -- taskset -c 2 sleep 0.11
	if rg -q '<not supported>|<not counted>' "$(RUN)/preflight.csv"; then
	    cat "$(RUN)/preflight.csv" >&2
	    exit 1
	fi
	for side in r15 frontier gsim; do
	    case "$$side" in
	        r15) binary="$(R15)" ;;
	        frontier) binary="$(FRONTIER)" ;;
	        gsim) binary="$(GSIM)" ;;
	    esac
	    dir="$(RUN)/$$side"
	    mkdir -p "$$dir/emu"
	    ln -s "$$binary" "$$dir/emu/emu"
	    sha256sum "$$binary" > "$$dir/binary.sha256"
	    (
	        cd "$$dir/emu"
	        export TMPDIR="$$dir"
	        prefix=()
	        if [[ "$$side" == r15 ]]; then
	            prefix=(perf record --clockid mono -F 79 -e cycles:u --no-buildid-cache -o "$$dir/perf.data" --)
	        fi
	        status=0
	        "$${prefix[@]}" perf stat -I 1000 -x ';' -e "$(EVENTS)" -o "$$dir/perf-stat.csv" -- \
	            "$(PYTHON)" "$(RELAY)" mark "$$dir/clock.tsv" \
	            /usr/bin/time -o "$$dir/simulation.time" -f 'wall_seconds=%e exit_status=%x' \
	            timeout --signal=KILL 300s taskset -c 2 stdbuf -oL -eL \
	            ./emu -i "$(READY)/coremark-2-iteration.bin" \
	            --diff "$(READY)/riscv64-nemu-interpreter-so" -b 0 -e 50001 -C 50000 --dump-commit-trace \
	            2> "$$dir/perf.stderr" | "$(PYTHON)" "$(RELAY)" relay "$$dir" || status=$$?
	        printf '%s\n' "$$status" > "$$dir/exit-status"
	        printf '%s %s\n' "$$side" "$$status"
	    )
	done

verify-traces:
	@export TMPDIR="$(ROUND)" PYTHONPATH="$(ROOT)/scripts/f49:$(ROOT)/scripts/f47:$(ROOT)/scripts/grhsim:$(ROOT)/scripts"
	"$(PYTHON)" "$(ROUND)/verify_traces.py" "$(RUN)" "$(F49)/reference/complete" \
	    "$(ROUNDS)/R12/run/gsim/xs_grhsim_f49-r00a.log"
