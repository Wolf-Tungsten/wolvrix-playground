SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.NOTPARALLEL:

R58_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
R58_ROOT := $(abspath $(R58_SCRIPTS)/../../..)
R58_ARCHIVE := $(R58_ROOT)/ptmp/firrtl-ingest
R58_ROUNDS := $(R58_ARCHIVE)/F54/rounds
R58_ROUND := $(R58_ROUNDS)/R58
R58_FROZEN := $(R58_ROUNDS)/R07/gsim-baseline/gsim-compile
R58_BUILD := $(R58_ROUND)/line-build
R58_ELF := $(R58_BUILD)/gsim-compile/emu
R58_INPUT := $(R58_ARCHIVE)/F49/inputs
R58_XS := $(R58_ROOT)/testcase/xiangshan
R58_PYTHON := $(R58_ROOT)/.venv/bin/python
R58_LLVM := $(dir $(shell command -v clang-22))
R58_JOBS := 28

export LC_ALL := C
export TMPDIR := $(R58_ROUND)/tmp
export PYTHONDONTWRITEBYTECODE := 1
export DEBUGINFOD_URLS :=

R58_LOCK = mkdir -p "$(TMPDIR)"; exec 9>"$(R58_ROUND)/workflow.lock"; flock -n 9
R58_CAP = "$(R58_PYTHON)" -S "$(R58_ROOT)/scripts/run_resource_capped.py" \
	--memory-max-bytes $(1) --runtime-max-seconds $(2) --output "$(R58_ROUND)/$(3).resources.json" --

.PHONY: r58-build r58-text
r58-build:
	@$(R58_LOCK)
	test ! -e "$(R58_BUILD)"
	$(call R58_CAP,51539607552,247,build) make --no-print-directory -C "$(R58_XS)/difftest" -j$(R58_JOBS) gsim-build-emu \
		BUILD_DIR="$(R58_BUILD)" GSIM_GEN_CSRC_DIR="$(R58_FROZEN)/model" \
		RTL_DIR="$(R58_INPUT)/rtl-build/rtl" GEN_CSRC_DIR="$(R58_INPUT)/generated-src/gsim" \
		GEN_VSRC_DIR="$(R58_INPUT)/generated-src/gsim" THIS_MAKEFILE="$(R58_INPUT)/SHA256SUMS" \
		NOOP_HOME="$(R58_XS)" NUM_CORES=1 RTL_SUFFIX=sv WITH_CHISELDB=0 WITH_CONSTANTIN=0 GSIM=1 EMU_THREADS=0 \
		EMU_OPTIMIZE='-std=c++20 -O3 -march=native -fno-strict-aliasing -gline-tables-only' \
		GSIM_EMIT_RUNTIME_PROFILE=0 PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0 \
		CC="$(R58_LLVM)clang" GSIM_CXX="$(R58_LLVM)clang++" >"$(R58_ROUND)/build.log" 2>&1

r58-text:
	@$(R58_LOCK)
	$(call R58_CAP,17179869184,120,text) bash -eu -o pipefail -c ' cd "$$1"; sha256sum -c "$$2"; shift 2; \
		objcopy --dump-section .text="$$1/frozen.text" "$$2" "$$1/frozen.extracted"; \
		objcopy --dump-section .text="$$1/lines.text" "$$3" "$$1/lines.extracted"; \
		sha256sum "$$1/frozen.text" "$$1/lines.text" "$$2" "$$3"; \
		stat --printf="%s %n\n" "$$1/frozen.text" "$$1/lines.text"; \
		readelf -W -S "$$3" | grep -E "\.text |\.debug_line "; \
		if cmp -s "$$1/frozen.text" "$$1/lines.text"; then echo text-byte-identical; else echo text-differs; fi' \
		r58-text "$(R58_ROOT)" "$(R58_FROZEN)/../binary.sha256" "$(R58_ROUND)" \
		"$(R58_FROZEN)/emu" "$(R58_ELF)" >"$(R58_ROUND)/text.log" 2>&1

R58_SAMPLING = "$(R58_PYTHON)" -S "$(R58_SCRIPTS)/r58_sampling.py" "$(R58_ROUND)" "$(R58_ELF)"

.PHONY: r58-record r58-reduce r58-verify
r58-record:
	@$(R58_LOCK)
	test -s "$(R58_ROUND)/text.log"
	grep -Eq '^text-(byte-identical|differs)$$' "$(R58_ROUND)/text.log"
	$(R58_SAMPLING) record >"$(R58_ROUND)/record.log" 2>&1

r58-reduce:
	@$(R58_LOCK)
	for ordinal in 1 2; do
	    $(call R58_CAP,17179869184,150,reduce-$$ordinal) $(R58_SAMPLING) reduce "$$ordinal" \
	        >"$(R58_ROUND)/reduce-$$ordinal.log" 2>&1
	done

r58-verify:
	@$(R58_LOCK)
	PYTHONPATH="$(R58_ROOT)/scripts/f47" $(call R58_CAP,17179869184,150,trace) \
	    bash -eu -o pipefail -c '
	        python="$$1"; verifier="$$2"; samples="$$3"; wolf="$$4"; cross="$$5"
	        "$$python" -S "$$verifier" "$$samples" --checkpoint 20000 >"$$samples/trace-verification.json"
	        "$$python" -S "$$cross" "$$samples" "$$wolf" >"$$samples/trace-vs-r57.json"
	    ' trace "$(R58_PYTHON)" "$(R58_ROOT)/scripts/grhsim/verify_measurement_trace.py" "$(R58_ROUND)/samples" \
	    "$(R58_ROUNDS)/R57/samples/R56-1" "$(R58_SCRIPTS)/r58_trace.py" >"$(R58_ROUND)/trace.log" 2>&1

R58_ATTRIBUTION := $(R58_ROUND)/attribution
R58_TABLES := $(R58_ROUND)/tables
.PHONY: r58-attribute r58-tables
r58-attribute:
	@$(R58_LOCK)
	$(call R58_CAP,34359738368,600,attribution) "$(R58_PYTHON)" -S "$(R58_SCRIPTS)/r58-attribution.py" \
	    --elf "$(R58_ELF)" --model "$(R58_FROZEN)/model" --fir "$(R58_INPUT)/SimTop.fir" \
	    --symbolizer "$(R58_LLVM)llvm-symbolizer" --audit-seed 540058 \
	    --run "$(R58_ROUND)/samples/GSIM-1" --run "$(R58_ROUND)/samples/GSIM-2" \
	    --out "$(R58_ATTRIBUTION)" >"$(R58_ROUND)/attribution.log" 2>&1

r58-tables:
	@$(R58_LOCK)
	$(call R58_CAP,17179869184,150,tables) "$(R58_PYTHON)" -S "$(R58_SCRIPTS)/r58_compare.py" \
	    --r57 "$(R58_ROUNDS)/R57" --gsim "$(R58_ATTRIBUTION)" --output "$(R58_TABLES)" \
	    >"$(R58_ROUND)/tables.log" 2>&1

.PHONY: r58-audit-evidence
r58-audit-evidence:
	@$(R58_LOCK)
	$(call R58_CAP,17179869184,150,audit-evidence) bash -eu -o pipefail -c '
	    input="$$1"; elf="$$2"; disassembler="$$3"
	    while IFS= read -r ip; do
	        begin=$$((ip - 24)); end=$$((ip + 24))
	        echo "--- $$ip ---"
	        "$$disassembler" -d --start-address="$$begin" --stop-address="$$end" "$$elf"
	    done < <(cut -f1 "$$input" | tail -n +2)
	    ' r58-audit "$(R58_ATTRIBUTION)/audit.tsv" "$(R58_ELF)" \
	    "$(R58_LLVM)llvm-objdump" >"$(R58_ROUND)/audit-disassembly.txt" 2>"$(R58_ROUND)/audit-evidence.log"

.PHONY: r58-endpoint-evidence
r58-endpoint-evidence:
	@$(R58_LOCK)
	$(call R58_CAP,17179869184,150,endpoint-evidence) bash -eu -o pipefail -c '
	    model="$$1"; fir="$$2"; round="$$3"; wolf="$$4"
	    printf "== Endpoint and host logging wiring in frozen FIRRTL ==\n"
	    rg -n -m 15 "module LogPerfEndpoint|inst logEndpoint of|connect logEndpoint\.|node _logEnable_en_T|connect (clean|dump), difftest.perfCtrl" "$$fir" \
	        | cut -c1-420
	    printf "== Input setters and a guarded PERF call ==\n"
	    sed -n "681,702p" "$$model/SimTop1.cpp"
	    sed -n "2699,2702p" "$$model/SimTop22.cpp" | cut -c1-420
	    rg -n -g "*.cpp" "\blogEndpoint__DOT___T_(21660|23294)[[:space:]]*=" "$$model" | cut -c1-510
	    sed -n "23028,23037p" "$$model/SimTop19.cpp" | cut -c1-480
	    printf "== Shared supernode and preserved counters ==\n"
	    awk '\''/\/\/ id=/ { block=NR ":" $$0 } NR==8007 { print "entry " block } NR>=8002 && NR<=8010 { print NR ":" $$0 }'\'' "$$model/SimTop233.cpp" | cut -c1-480
	    sed -n "7573,7577p" "$$model/SimTop21.cpp" | cut -c1-480
	    printf "== Hot endpoint IPs and line prefixes ==\n"
	    awk -F "\t" '\''NR>1 {n=split($$4,a,"/");printf "%s\t%s\t%s:%s\t%s\t%.4f\t%.4f\t%s\n",$$1,$$2,a[n],$$5,$$7,$$10,$$11,substr($$13,1,260)}'\'' \
	        "$$round/attribution/endpoint-ips.tsv" | sort -t "$$('\''printf'\'' "\t")" -k6,6nr | sed -n "1,25p"
	    printf "== PERF lines in window, full run, and first time ==\n"
	    for log in "$$round/samples/GSIM-1/emu.log" "$$round/samples/GSIM-2/emu.log" \
	               "$$wolf/samples/R56-1/emu.log" "$$wolf/samples/R56-2/emu.log"; do
	        awk '\''/host_cycles=8000 /{in_window=1} /host_cycles=20000 /{in_window=0} /\[PERF /{full++; window+=in_window; if(!first) first=substr($$0,1,135)} END {print FILENAME, window+0, full+0, first}'\'' "$$log"
	    done
	    ' r58-endpoint "$(R58_FROZEN)/model" "$(R58_INPUT)/SimTop.fir" "$(R58_ROUND)" \
	    "$(R58_ROUNDS)/R57" \
	    >"$(R58_ROUND)/endpoint-evidence.log" 2>&1
