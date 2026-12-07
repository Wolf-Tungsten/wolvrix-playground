SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:

MEASURE_MAKE := $(abspath $(lastword $(MAKEFILE_LIST)))
ROOT := $(abspath $(dir $(MEASURE_MAKE))/../../..)
ARCHIVE := $(ROOT)/ptmp/firrtl-ingest
ROUNDS := $(ARCHIVE)/F54/rounds
ROUND := $(ROUNDS)/R26
RUN := $(ROUND)/run
F49 := $(ARCHIVE)/F49
READY := $(ROOT)/testcase/xiangshan/ready-to-run
R25 := $(ROUNDS)/R25/attempt-1/emu/grhsim-compile/emu
FRONTIER := $(shell jq -er '.current.path' "$(ARCHIVE)/F53/frontier.json")
FRONTIER_SHA := $(shell jq -er '.current.sha256' "$(ARCHIVE)/F53/frontier.json")
PYTHON ?= $(ROOT)/.venv/bin/python
RELAY := $(ROUNDS)/R16/measure_io.py
FETCH := cycles,ic_tag_hit_miss.instruction_cache_miss,bp_l1_tlb_miss_l2_tlb_hit,bp_l1_tlb_miss_l2_tlb_miss.all,stalled-cycles-frontend
MEMORY := ls_dmnd_fills_from_sys.all,l2_cache_req_stat.ls_rd_blk_c,ls_dmnd_fills_from_sys.dram_io_all,ls_l1_d_tlb_miss.all,ls_l1_d_tlb_miss.all_l2_miss
FOCUS := instructions,branch-misses,ex_ret_brn_ind_misp,ic_cache_fill_l2,ic_cache_fill_sys
FRONTIER_FETCH := ic_tag_hit_miss.instruction_cache_miss,bp_l1_tlb_miss_l2_tlb_hit,bp_l1_tlb_miss_l2_tlb_miss.all,branch-misses,ex_ret_brn_ind_misp
GROUP_EVENTS = $(if $(filter fetch,$(GROUP)),$(if $(filter frontier,$(SIDE)),$(FRONTIER_FETCH),$(FETCH)),$(if $(filter memory,$(GROUP)),$(MEMORY),$(FOCUS)))
USER_EVENTS = $(subst $(comma),:u$(comma),$(GROUP_EVENTS)):u
comma := ,
DIR = $(RUN)/$(SIDE)/$(GROUP)

export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1
export EMU_PROGRESS_EVERY_CYCLES := 100
export EMU_RUNTIME_PROFILE := 0
export EMU_PHASE_TIMING := 0

.PHONY: preflight preflight-inner measure measure-inner
preflight:
	@cd "$(ROOT)"
	mkdir -p "$(RUN)/preflight"
	sha256sum -c "$(F49)/$$(jq -er '.runtime_inputs' '$(F49)/identity.json')"
	printf '%s  %s\n' "$(FRONTIER_SHA)" "$(FRONTIER)" | sha256sum -c -
	read -r sha rest < "$(ROUNDS)/R25/attempt-1/run/candidate/binary.sha256"
	printf '%s  %s\n' "$$sha" "$(R25)" | sha256sum -c -
	perf list --details > "$(RUN)/preflight/perf-list.txt"
	lscpu > "$(RUN)/preflight/lscpu.txt"
	cat /sys/devices/system/cpu/cpu2/topology/thread_siblings_list > "$(RUN)/preflight/cpu2-online-siblings"
	"$(PYTHON)" -S scripts/run_resource_capped.py --memory-max-bytes 17179869184 \
	    --runtime-max-seconds 15 --output "$(RUN)/preflight/resources.json" -- \
	    "$(MAKE)" -j1 -f "$(MEASURE_MAKE)" preflight-inner

preflight-inner:
	@cd "$(RUN)/preflight"
	export TMPDIR="$$PWD"
	workload='n=0; while [ "$$n" -lt 100000 ]; do n=$$((n + 1)); done'
	for group in FETCH MEMORY FOCUS FRONTIER_FETCH; do
	    case "$$group" in
	        FETCH) events="$(FETCH)" ;;
	        MEMORY) events="$(MEMORY)" ;;
	        FOCUS) events="$(FOCUS)" ;;
	        FRONTIER_FETCH) events="$(FRONTIER_FETCH)" ;;
	    esac
	    perf stat -I 1000 -x ';' --no-big-num -e "$${events//,/:u,}:u" \
	        -o "$$group.csv" -- taskset -c 2 sh -c "$$workload"
	done
	status=0
	perf stat -I 1000 -x ';' --no-big-num -e LLC-load-misses:u \
	    -o llc.csv -- taskset -c 2 sh -c "$$workload" || status=$$?
	printf '%s\n' "$$status" > llc.exit

measure:
	@cd "$(ROOT)"
	case "$(SIDE)" in r25) deadline=150 ;; frontier) deadline=120 ;; *) exit 2 ;; esac
	case "$(GROUP)" in fetch|memory|focus) ;; *) exit 2 ;; esac
	mkdir -p "$(RUN)"
	exec 9>"$(RUN)/measure.lock"
	flock -n 9
	test "$$(find "$(RUN)" -name launched -type f | wc -l)" -lt 5
	mkdir -p "$(RUN)/$(SIDE)"
	mkdir "$(DIR)"
	printf '%s\n' "$$deadline" > "$(DIR)/hard-timeout-seconds"
	"$(PYTHON)" -S scripts/run_resource_capped.py --memory-max-bytes 17179869184 \
	    --runtime-max-seconds "$$deadline" --output "$(DIR)/resources.json" -- \
	    "$(MAKE)" -j1 -f "$(MEASURE_MAKE)" measure-inner SIDE="$(SIDE)" GROUP="$(GROUP)"

measure-inner:
	@case "$(SIDE)" in r25) binary="$(R25)" ;; frontier) binary="$(FRONTIER)" ;; *) exit 2 ;; esac
	cd "$(DIR)"
	export TMPDIR="$$PWD"
	mkdir emu
	ln -s "$$binary" emu/emu
	printf '%s\n' "$(USER_EVENTS)" > events
	date +%s > launched
	cd emu
	status=0
	perf stat -I 1000 -x ';' --no-big-num -e "$(USER_EVENTS)" -o "$(DIR)/perf-stat.csv" -- \
	    "$(PYTHON)" "$(RELAY)" mark "$(DIR)/clock.tsv" \
	    /usr/bin/time -o "$(DIR)/simulation.time" -f 'wall_seconds=%e exit_status=%x' \
	    taskset -c 2 stdbuf -oL -eL \
	    ./emu -i "$(READY)/coremark-2-iteration.bin" \
	    --diff "$(READY)/riscv64-nemu-interpreter-so" -b 0 -e 50001 -C 50000 --dump-commit-trace \
	    2> "$(DIR)/perf.stderr" | "$(PYTHON)" "$(RELAY)" relay "$(DIR)" || status=$$?
	printf '%s\n' "$$status" > "$(DIR)/exit-status"
	exit "$$status"

.PHONY: snapshot
snapshot:
	@case "$(SIDE)" in r25) binary="$(R25)" ;; frontier) binary="$(FRONTIER)" ;; *) exit 2 ;; esac
	case "$(GROUP)" in fetch|memory|focus) ;; *) exit 2 ;; esac
	dir="$(DIR)"
	group=$$(jq -er '.cgroup.path' "$$dir/resources.json.start.json")
	for pid in $$(cat "/sys/fs/cgroup$$group/cgroup.procs"); do
	    if [[ "$$(readlink "/proc/$$pid/exe" 2>/dev/null)" == "$$binary" ]]; then
	        cat "/proc/$$pid/maps" > "$$dir/emu.maps"
	        cat "/proc/$$pid/smaps" > "$$dir/emu.smaps"
	        cat "/proc/$$pid/status" > "$$dir/emu.status"
	        date --iso-8601=seconds > "$$dir/snapshot.time"
	        exit 0
	    fi
	done
	exit 1

.PHONY: verify-traces
verify-traces:
	@cd "$(ROOT)"
	export TMPDIR="$(ROUND)"
	export PYTHONPATH="$(ROOT)/scripts/f49:$(ROOT)/scripts/f47:$(ROOT)/scripts/grhsim:$(ROOT)/scripts"
	prlimit --as=17179869184 -- "$(PYTHON)" "$(ROUND)/verify-traces.py" "$(RUN)" "$(F49)/reference/complete"
