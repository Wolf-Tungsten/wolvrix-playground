SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.DEFAULT_GOAL := variant

R27_MAKE := $(abspath $(lastword $(MAKEFILE_LIST)))
ROOT := $(abspath $(dir $(R27_MAKE))/../../..)
FIRRTL := $(ROOT)/ptmp/firrtl-ingest
ROUNDS := $(FIRRTL)/F54/rounds
ROUND := $(ROUNDS)/R27
R25 := $(ROUNDS)/R25/attempt-1
F49 := $(FIRRTL)/F49
REFERENCE := $(F49)/reference/complete
READY := $(ROOT)/testcase/xiangshan/ready-to-run
LLVM := /home/gaoruihao/wksp/LLVM-22.1.2-Linux-X64/bin
PYTHON := $(ROOT)/.venv/bin/python
RESOURCE_CAP = "$(PYTHON)" -S "$(ROOT)/scripts/run_resource_capped.py"
RELAY := $(ROUNDS)/R16/measure_io.py
EVIDENCE := $(ROUNDS)/R18/evidence.py
EVENTS := cycles:u,instructions:u,ic_tag_hit_miss.instruction_cache_miss:u,stalled-cycles-frontend:u,branch-misses:u
R27_VARIANT ?= o2
R27_OPT ?= -O2
R27_ALIGN ?= 0
R27_ORDER ?=
R27_NO_ALIGN = $(if $(filter -Os,$(R27_OPT)),-falign-functions=1,-mllvm -align-all-functions=1) -falign-loops=1
DIR := $(ROUND)/$(R27_VARIANT)
RUN := $(DIR)/run
BINARY := $(DIR)/emu
CPU := 2
COMPILE_MEMORY := 51539607552
SIM_MEMORY := 17179869184
ORDER_COMPILE_FLAGS = $(if $(strip $(R27_ORDER)),-ffunction-sections)
OPT_FLAGS = -std=c++20 $(R27_OPT) -march=native -fno-strict-aliasing $(if $(filter 1,$(R27_ALIGN)),$(R27_NO_ALIGN)) $(ORDER_COMPILE_FLAGS)
MODEL_FLAGS := $(OPT_FLAGS) -DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0
ORDER_FLAGS = $(if $(strip $(R27_ORDER)),-fuse-ld=lld -Wl$(comma)--symbol-ordering-file=$(R27_ORDER))
comma := ,

export PATH := $(ROOT)/.venv/bin:$(LLVM):$(PATH)
export LC_ALL := C
export WOLF_ENV_SOURCED := 1
export PYTHONDONTWRITEBYTECODE := 1
export CCACHE_DISABLE := 1
unexport LD_LIBRARY_PATH LD_PRELOAD PYTHONHOME WOLVRIX_GRHSIM_COUNTS_PATH
unexport WOLVRIX_GRHSIM_COUNTS_EVAL_OFFSET WOLVRIX_GRHSIM_COUNTS_EVALS_PER_CYCLE

progress = printf -- '- %s %s %s\n' "$$(date +%T)" "$(R27_VARIANT)" "$(1)" >>"$(ROUND)/progress.md"
lock = exec 9>"$(ROUND)/workflow.lock"; flock -n 9
check_time = read -r start <"$(ROUND)/start.epoch"; test "$$(date +%s)" -lt "$$((start + 2700 - $(1)))"
check_name = [[ "$(R27_VARIANT)" =~ ^[a-z0-9-]+$$ ]]

.PHONY: variant baseline _simulate preflight _preflight
variant:
	+@$(lock)
	$(check_name)
	$(call check_time,560)
	mkdir "$(DIR)"
	mkdir "$(DIR)/model" "$(DIR)/tmp"
	export TMPDIR="$(DIR)/tmp"
	if [[ -n "$(R27_ORDER)" ]]; then
		test -s "$(R27_ORDER)" && test -x "$(LLVM)/ld.lld"
	fi
	find "$(R25)/model" -maxdepth 1 -type f \( -name '*.cpp' -o -name '*.hpp' -o -name Makefile -o -name '*.json' \) \
		-exec cp --reflink=auto -t "$(DIR)/model" -- {} +
	printf '%s\n%s\n' "$(OPT_FLAGS)" "$(ORDER_FLAGS)" >"$(DIR)/flags"
	$(call progress,冷编译启动，247 秒 / 48 GiB / 28 jobs / PCH。)
	status=0
	$(MAKE) --no-print-directory -C "$(ROOT)" build_grhsim_xiangshan_bench_emu "PYTHON=$(PYTHON)" \
		"GRHSIM_XIANGSHAN_BENCH_WORK=$(ROUND)" "GRHSIM_XIANGSHAN_BENCH_MODEL_DIR=$(DIR)/model" "GRHSIM_XIANGSHAN_BENCH_BUILD_DIR=$(DIR)/build" \
		"GRHSIM_XS_COMPILE_OUTPUT=$(DIR)/compile" "GRHSIM_XS_CLANG_BIN=$(LLVM)/" \
		GRHSIM_XIANGSHAN_BENCH_COMPILE_JOBS=28 GRHSIM_XS_COMPILE_TIMEOUT_SECONDS=247 \
		GRHSIM_XS_COMPILE_MEMORY_MAX_BYTES=$(COMPILE_MEMORY) GRHSIM_MODEL_PCH=1 \
		"GRHSIM_XS_OPTIMIZE=$(OPT_FLAGS)" "GRHSIM_XIANGSHAN_BENCH_MODEL_CXXFLAGS=$(MODEL_FLAGS)" \
		$(if $(strip $(R27_ORDER)),"GRHSIM_LDFLAGS=-lz -lzstd -ldl $(ORDER_FLAGS)") \
		>"$(DIR)/compile.make.log" 2>&1 || status=$$?
	printf '%s\n' "$$status" >"$(DIR)/compile.exit"
	if [[ -s "$(DIR)/compile/build-summary.json" ]]; then
		result=$$(jq -r '[.cgroup_result, .wall_seconds, ((.user_seconds + .system_seconds) // null), .executable.text_bytes] | join(" / ")' "$(DIR)/compile/build-summary.json")
		$(call progress,编译结果（状态 / 墙钟秒 / CPU 秒 / .text 字节）$$result。)
	fi
	if [[ "$$status" = 0 ]]; then
		mv "$(DIR)/build/emu/grhsim-compile/emu" "$(BINARY)"
	fi
	find "$(DIR)/model" -maxdepth 1 -type f -delete
	rmdir "$(DIR)/model"
	if [[ -d "$(DIR)/build" ]]; then
		find "$(DIR)/build" -depth -delete
	fi
	if [[ "$$status" != 0 ]]; then exit "$$status"; fi
	readelf -W -l "$(BINARY)" >"$(DIR)/program-headers.txt"
	readelf -p .comment "$(BINARY)" >"$(DIR)/linker-comment.txt"
	if [[ -n "$(R27_ORDER)" ]]; then
		rg -q 'Linker: LLD 22\.1\.2' "$(DIR)/linker-comment.txt"
		"$(PYTHON)" -S "$(ROUND)/order-symbols.py" verify "$(BINARY)" "$(R27_ORDER)" \
			>"$(DIR)/order-verified.json"
		result=$$(jq -r '[.found_symbols, .missing_symbols, .address_order_reversals] | join(" / ")' "$(DIR)/order-verified.json")
		$(call progress,ELF 调度符号（匹配 / 缺失 / 地址逆序）$$result。)
	fi
	$(MAKE) --no-print-directory -f "$(R27_MAKE)" _run

baseline:
	+@$(lock)
	test "$(R27_VARIANT)" = baseline
	$(call check_time,315)
	mkdir "$(DIR)"
	mkdir "$(DIR)/tmp"
	read -r sha _ <"$(R25)/run/candidate/binary.sha256"
	printf '%s  %s\n' "$$sha" "$(R25)/emu/grhsim-compile/emu" | sha256sum -c - >"$(DIR)/baseline.sha256.check"
	ln -s "$(R25)/emu/grhsim-compile/emu" "$(BINARY)"
	$(MAKE) --no-print-directory -f "$(R27_MAKE)" _run

.PHONY: _run
_run:
	+@$(check_name)
	$(call check_time,310)
	test -x "$(BINARY)"
	mkdir "$(RUN)"
	cd "$(ROOT)"
	{ sha256sum -c "$(F49)/$$(jq -er '.runtime_inputs' '$(F49)/identity.json')";
		(cd "$(REFERENCE)" && sha256sum -c SHA256SUMS); } >"$(RUN)/input-checks.log"
	sha256sum "$(BINARY)" >"$(RUN)/binary.sha256"
	$(call progress,CoreMark 50k 启动，300 秒 / 16 GiB / CPU 2。)
	export TMPDIR="$(DIR)/tmp"
	status=0
	$(RESOURCE_CAP) --memory-max-bytes "$(SIM_MEMORY)" --runtime-max-seconds 300 \
		--output "$(RUN)/resources.json" -- \
		$(MAKE) --no-print-directory -j1 -f "$(R27_MAKE)" _simulate || status=$$?
	printf '%s\n' "$$status" >"$(RUN)/exit-status"
	result=$$(jq -r '[.result, .elapsed_s, .memory_peak_bytes, .enforcement_verified] | map(tostring) | join(" / ")' "$(RUN)/resources.json")
	timing=$$(cat "$(RUN)/simulation.time" 2>/dev/null || true)
	$(call progress,仿真结果（状态 / cgroup 墙钟秒 / 内存峰值字节 / 限制验证）$$result。$$timing)
	$(MAKE) --no-print-directory -f "$(ROOT)/scripts/grhsim/history/r27-metrics.mk" metrics "RUN_DIR=$(RUN)" \
		>"$(RUN)/metrics.log" 2>&1 || true
	if [[ -s "$(RUN)/segments.tsv" ]]; then
		while IFS= read -r counts; do
			$(call progress,每仿真周期 $$counts。)
		done < <(awk -F'\t' 'NR > 1 && $$4 != "" {printf "%s–%s %s %.3f（覆盖 %.3f%%，最低驻留 %.2f%%）\n", $$1, $$2, $$3, $$4, 100 * $$7, $$6}' "$(RUN)/segments.tsv")
	fi
	if [[ "$$status" != 0 ]]; then exit "$$status"; fi
	PYTHONPATH="$(ROOT)/scripts/f47:$(ROOT)/scripts/grhsim" \
		"$(PYTHON)" -S "$(EVIDENCE)" normalize "$(RUN)" "$(REFERENCE)/coremark-50k.json" \
		>"$(RUN)/normalize.log" 2>&1
	$(MAKE) --no-print-directory -C "$(ROOT)" -f "$(ROOT)/scripts/f49/Makefile" complete-compare \
		F49_COMPLETE_LOG="$(RUN)/normalized" F49_REFERENCE="$(REFERENCE)" "PYTHON=$(PYTHON)" \
		>"$(RUN)/comparison.log" 2>&1 || status=$$?
	printf '%s\n' "$$status" >"$(RUN)/comparison-exit-status"
	result=$$(cat "$(RUN)/comparison.log")
	$(call progress,完整比较退出 $$status。$$result)
	exit "$$status"

_simulate:
	@group=$$(cut -d: -f3 /proc/self/cgroup)
	read -r memory_max <"/sys/fs/cgroup$$group/memory.max"
	read -r swap_max <"/sys/fs/cgroup$$group/memory.swap.max"
	test "$$memory_max" = "$(SIM_MEMORY)" && test "$$swap_max" = 0
	cd "$(RUN)"
	export TMPDIR="$(DIR)/tmp" EMU_PROGRESS_EVERY_CYCLES=100 EMU_RUNTIME_PROFILE=0 EMU_PHASE_TIMING=0
	perf stat -I 1000 -x ';' --no-big-num -e "$(EVENTS)" -o "$(RUN)/perf-stat.csv" -- \
		"$(PYTHON)" "$(RELAY)" mark "$(RUN)/clock.tsv" \
		/usr/bin/time -o "$(RUN)/simulation.time" -f 'wall_seconds=%e exit_status=%x' \
		taskset -c "$(CPU)" stdbuf -oL -eL "$(BINARY)" -i "$(READY)/coremark-2-iteration.bin" \
		--diff "$(READY)/riscv64-nemu-interpreter-so" -b 0 -e 50001 -C 50000 --dump-commit-trace \
		2>"$(RUN)/perf.stderr" | "$(PYTHON)" "$(RELAY)" relay "$(RUN)"

preflight:
	+@$(lock)
	mkdir -p "$(ROUND)/preflight"
	export TMPDIR="$(ROUND)/preflight"
	$(RESOURCE_CAP) --memory-max-bytes "$(SIM_MEMORY)" --runtime-max-seconds 15 \
		--output "$(ROUND)/preflight/resources.json" -- \
		$(MAKE) --no-print-directory -f "$(R27_MAKE)" _preflight

_preflight:
	@cd "$(ROUND)/preflight"
	perf stat -I 1000 -x ';' --no-big-num -e "$(EVENTS)" -o perf-stat.csv -- \
		taskset -c "$(CPU)" bash -c 'for ((n=0; n<120000; n++)); do :; done'
	awk -F';' '!/^#/ && NF >= 6 {if ($$2 !~ /^[0-9]+$$/ || $$6 + 0 < 99) exit 1; count++} \
		END {if (count < 5) exit 1}' perf-stat.csv

.PHONY: toolchain-info
toolchain-info:
	@cd "$(ROUND)"
	export TMPDIR="$(ROUND)/preflight"
	{
		"$(LLVM)/clang++" --version
		"$(LLVM)/clang++" -print-prog-name=ld
		ld --version | head -1
		"$(LLVM)/ld.lld" --version
		"$(LLVM)/clang++" -### -std=c++20 -O2 -march=native $(R27_NO_ALIGN) \
			-S -x c++ /dev/null
	} >toolchain.log 2>&1
	! rg -q 'unknown argument|unused command.line argument|not supported|error:' toolchain.log

.PHONY: alignment-info
alignment-info:
	+@$(lock)
	mkdir -p "$(ROUND)/preflight"
	export TMPDIR="$(ROUND)/preflight"
	$(RESOURCE_CAP) --memory-max-bytes "$(COMPILE_MEMORY)" --runtime-max-seconds 15 \
		--output "$(ROUND)/preflight/alignment-resources.json" -- \
		$(MAKE) --no-print-directory -f "$(R27_MAKE)" _alignment
.PHONY: _alignment
_alignment:
	@out="$(ROUND)/preflight"
	printf '%s\n' 'extern int work(int);' \
		'__attribute__((noinline)) int checked(int argc) {' \
		'    int sum = 0;' \
		'    for (int index = 0; index < argc; ++index) sum += work(index);' \
		'    return sum;' \
		'}' >"$$out/alignment-input.cpp"
	"$(LLVM)/clang++" -std=c++20 -O2 -march=native \
		-S "$$out/alignment-input.cpp" -o "$$out/alignment-default.s"
	"$(LLVM)/clang++" -std=c++20 -O2 -march=native \
		-falign-functions=1 -falign-loops=1 -S "$$out/alignment-input.cpp" -o "$$out/alignment-1.s"
	"$(LLVM)/clang++" -std=c++20 -O2 -march=native \
		$(R27_NO_ALIGN) -S "$$out/alignment-input.cpp" -o "$$out/alignment-llvm.s"
	"$(LLVM)/clang++" -std=c++20 -Os -march=native \
		-S "$$out/alignment-input.cpp" -o "$$out/alignment-os-default.s"
	"$(LLVM)/clang++" -std=c++20 -Os -march=native \
		-falign-functions=1 -falign-loops=1 -S "$$out/alignment-input.cpp" -o "$$out/alignment-os-1.s"
	for asm in "$$out"/alignment-*.s; do
		printf '%s\n' "$$asm"
		{ rg -o '\.p2align\s+\d+' "$$asm" || true; } | sort | uniq -c
	done >"$$out/alignment-counts.log"
