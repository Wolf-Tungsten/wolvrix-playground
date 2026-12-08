SHELL := /bin/bash

PYTHON ?= python3
CXX = clang++
MILL ?= mill
GSIM_BIN ?= ../../reference/gsim/build/gsim/gsim
OBJDUMP ?= objdump
CACHE_DIR ?= ../../ptmp/xs-components/.sandbox-cache
MILL_ENV := COURSIER_CACHE=$(abspath $(CACHE_DIR)/coursier) XDG_CACHE_HOME=$(abspath $(CACHE_DIR)/xdg) IVY_HOME=$(abspath $(CACHE_DIR)/ivy2) MILL_COURSIER_CACHE=$(abspath $(CACHE_DIR)/mill-coursier)

CASES := XsReal000PipelineLoadunitLarge XsReal001RobRobLarge XsReal002MemMemblockLarge XsReal003DecodeDecodeunitcompLarge XsReal004LsqueueStorequeueLarge XsReal005MmuPagetablecacheLarge XsReal006DcacheDcachewrapperLarge XsReal007FuCsrLarge XsReal008DecodeDecodeunitLarge XsReal009NewcsrNewcsrLarge XsReal010IssueIssuequeueLarge XsReal011MainpipeMissqueueLarge XsReal012MmuPagetablewalkerLarge XsReal013PrefetchSmsprefetcherLarge XsReal014DispatchNewdispatchLarge XsReal015Tl2ChiMshrLarge XsReal016DecodeVecdecoderLarge XsReal017MmuL2TlbLarge XsReal018VectorVsegmentunitLarge XsReal019BackendCtrlblockLarge XsReal020DatapathDatapathLarge XsReal021Tl2ChiMainpipeLarge XsReal022BackendRegionLarge XsReal023RenameRenameLarge XsReal024MainpipeMainpipeLarge XsReal025IfuIfuLarge XsReal026LsqueueLoadqueuereplayLarge XsReal027SbufferSbufferLarge XsReal028PrefetchL1PrefetchcomponentLarge XsReal029PipelineStoreunitLarge XsReal030PrefetchBertiLarge XsReal031DataBankeddataarrayLarge XsReal032IssueEntriesLarge XsReal033XiangshanPackageLarge XsReal034MmuTlbLarge XsReal035BackendBackendLarge XsReal036VectorVeccommonLarge XsReal037Tl2TlMainpipeLarge XsReal038PrefetchBestoffsetprefetchLarge XsReal039LoadpipeLoadpipeLarge XsReal040MmuRepeaterLarge XsReal041ScScLarge XsReal042ExuExeunitLarge XsReal043TageTageLarge XsReal044SramSramtemplateLarge XsReal045NewcsrMachinelevelLarge XsReal046PipelineAtomicsunitLarge XsReal047LsqueueLoadmisalignbufferLarge XsReal048LsqueueStoremisalignbufferLarge XsReal049LsqueueLsqwrapperLarge XsReal050Coupledl2Coupledl2Large XsReal051DcacheUncacheLarge XsReal052WrapperCsrLarge XsReal053FtqFtqLarge XsReal054VectorVsplitLarge XsReal055DecodeFusiondecoderLarge XsReal056IcacheIcacheprefetchpipeLarge XsReal057BpuBpuLarge XsReal058LsqueueLoadqueueuncacheLarge XsReal059VectorVmergebufferLarge XsReal060MdpStoresetLarge XsReal061UtilityChiseltaggedtraceLarge XsReal062MmuBitmapcheckLarge XsReal063LsqueueLoadqueuerawLarge XsReal064IcacheIcachemissunitLarge XsReal065NewcsrCsrpermitmoduleLarge XsReal066LsqueueLoadqueueLarge XsReal067DatapathWbarbiterLarge XsReal068Tl2TlMshrLarge XsReal069IbufferIbufferLarge XsReal070PrefetchL1StreamprefetcherLarge XsReal071IcacheIcachemainpipeLarge XsReal072BackendVecexcpdatamergemoduleLarge XsReal073PrefetchPrefetcherwrapperLarge XsReal074DatapathBypassnetworkLarge XsReal075RobVtypebufferLarge XsReal076Coupledl2GrantbufferLarge XsReal077RegfileRegfileLarge XsReal078WrapperVfaluLarge XsReal079PrefetchPrefetcherLarge XsReal080XiangshanL2TopLarge XsReal081RenameRenametableLarge XsReal082Tl2ChiMmiobridgeLarge XsReal083ChiMessageLarge XsReal084IttageIttageLarge XsReal085MainpipeWritebackqueueLarge XsReal086DecodeDecodestageLarge XsReal087NewcsrInterruptfilterLarge XsReal088FuPmpLarge XsReal089LsqueueStorequeuedataLarge XsReal090PrefetchTemporalprefetchLarge XsReal091Coupledl2RequestbufferLarge XsReal092MmuTlbstorageLarge XsReal093FrontendFrontendLarge XsReal094Coupledl2RequestarbLarge XsReal095RobRabLarge XsReal096Coupledl2CommonLarge XsReal097FuSrt16DividerLarge XsReal098LsqueueVirtualloadqueueLarge XsReal099PrefetchPrefetchermonitorLarge XsReal100BackendNfmappedelemidxSmall
# Synthetic CAM-match isolation case (not in CASES; run via CASE=CamMatchSynthLarge)
# Synthetic WB-merge-array isolation cases (gsim giant-supernode repro)

CASE ?= XsReal000PipelineLoadunitLarge
BUILD_DIR ?= ../../ptmp/xs-components
CASE_BUILD := $(BUILD_DIR)/$(CASE)
FIR_DIR := $(CASE_BUILD)/chisel-fir
SV_DIR := $(CASE_BUILD)/chisel-sv
GSIM_DIR := $(CASE_BUILD)/gsim
GSIM_MODEL_DIR := $(GSIM_DIR)/model
STATS_DIR := $(CASE_BUILD)/stats

FIR := $(FIR_DIR)/$(CASE).fir
SV := $(SV_DIR)/$(CASE).sv
GSIM_GRAPH_STATS := $(GSIM_MODEL_DIR)/$(CASE)_0Final_Stats.json
GSIM_BUILD_STAMP := $(GSIM_DIR)/obj/.stamp

GSIM_FLAGS ?= --supernode-max-size=8 --cpp-max-size-KB=512
GSIM_CXXFLAGS ?= -O3 -std=c++17 -fbracket-depth=2048 -Wno-parentheses-equality -I$(abspath $(GSIM_MODEL_DIR))

.PHONY: all generate chisel-fir chisel-sv gsim clean stats list

all: gsim

list:
	@printf '%s\n' $(CASES)

generate: $(FIR) $(SV)

SCALA_SRCS := $(shell find src/main/scala -name '*.scala' | sort)

$(FIR): $(SCALA_SRCS) build.mill
	@mkdir -p $(FIR_DIR) $(CACHE_DIR)/coursier $(CACHE_DIR)/xdg $(CACHE_DIR)/ivy2 $(CACHE_DIR)/mill-coursier
	$(MILL_ENV) $(MILL) --no-daemon xscomponents.runMain xscomponents.XsComponentsMain --top-name $(CASE) --target chirrtl --target-dir $(FIR_DIR)
	test -f $@

$(SV): $(SCALA_SRCS) build.mill
	@mkdir -p $(SV_DIR) $(CACHE_DIR)/coursier $(CACHE_DIR)/xdg $(CACHE_DIR)/ivy2 $(CACHE_DIR)/mill-coursier
	$(MILL_ENV) $(MILL) --no-daemon xscomponents.runMain xscomponents.XsComponentsMain --top-name $(CASE) --target systemverilog --target-dir $(SV_DIR) --split-verilog
	test -f $@

chisel-fir: $(FIR)

chisel-sv: $(SV)

$(GSIM_MODEL_DIR)/$(CASE)0.cpp $(GSIM_MODEL_DIR)/$(CASE).h $(GSIM_GRAPH_STATS) &: $(FIR) $(GSIM_BIN)
	@mkdir -p $(GSIM_MODEL_DIR)
	set -o pipefail; $(GSIM_BIN) $(GSIM_FLAGS) --dump-stats-json --dump-stages=Final --dir $(GSIM_MODEL_DIR) $(FIR) | tee $(GSIM_DIR)/gsim.log
	test -f $(GSIM_MODEL_DIR)/$(CASE)0.cpp
	test -f $(GSIM_MODEL_DIR)/$(CASE).h
	test -f $(GSIM_GRAPH_STATS)

$(GSIM_BUILD_STAMP): $(GSIM_MODEL_DIR)/$(CASE)0.cpp
	@mkdir -p $(GSIM_DIR)/obj
	@for src in $(GSIM_MODEL_DIR)/*.cpp; do \
		obj="$(GSIM_DIR)/obj/$$(basename "$${src%.cpp}").o"; \
		echo "+ CXX $$src"; \
		$(CXX) $(GSIM_CXXFLAGS) -c "$$src" -o "$$obj" || exit $$?; \
	done
	@touch $@

gsim: $(GSIM_BUILD_STAMP)

$(STATS_DIR)/gsim.json: $(GSIM_BUILD_STAMP) scripts/objdump_stats.py
	@mkdir -p $(STATS_DIR)
	$(PYTHON) scripts/objdump_stats.py --label gsim --out $@ --objdump $(OBJDUMP) $(GSIM_DIR)/obj/*.o

stats: $(STATS_DIR)/gsim.json

clean:
	rm -rf $(BUILD_DIR) out

include rob.mk

# Read-only diagnostics over the retained plain-reference ROB waveform.
RAB_WRITE_STATS_WORK ?= $(abspath ../../ptmp/grhsim-perf-opt/NO00005-rab-write-stats)
RAB_WRITE_STATS_FST ?= $(abspath ../../ptmp/xs-components-rob/trace/xs_ref_rob_coremark100k.fst)
RAB_WRITE_STATS_SCOPE ?= TOP.SimTop.cpu.l_soc.core_with_l2.core.backend.inner_ctrlBlock.rob.rab
RAB_WRITE_STATS_RTL ?= $(abspath ../../ptmp/xs/rtl/rtl/RenameBuffer.sv)
RAB_WRITE_STATS_BIN := $(RAB_WRITE_STATS_WORK)/rab_write_stats
.PHONY: rab-write-stats-probe rab-write-stats-build rab-write-stats-selftest rab-write-stats
rab-write-stats-probe: $(ROB_REPO)/build/fst_diff/fst_diff
	@mkdir -p "$(RAB_WRITE_STATS_WORK)"
	/usr/bin/time -v "$(ROB_REPO)/build/fst_diff/fst_diff" get \
		"$(RAB_WRITE_STATS_FST)" "$(RAB_WRITE_STATS_SCOPE).realNeedAlloc_0" \
		> "$(RAB_WRITE_STATS_WORK)/probe-enable.tsv" 2> "$(RAB_WRITE_STATS_WORK)/probe.time"

$(RAB_WRITE_STATS_BIN): scripts/rab_write_stats.cpp $(ROB_FST_C_OBJS)
	@mkdir -p "$(RAB_WRITE_STATS_WORK)"
	$(CXX) -O2 -std=c++20 -Wall -Wextra -I"$(ROB_REPO)/wolvrix/external/libfst/src" \
		"$<" $(ROB_FST_C_OBJS) -lz -o "$@" > "$(RAB_WRITE_STATS_WORK)/build.log" 2>&1

rab-write-stats-build: $(RAB_WRITE_STATS_BIN)

rab-write-stats-selftest: $(RAB_WRITE_STATS_BIN)
	"$(RAB_WRITE_STATS_BIN)" --selftest "$(RAB_WRITE_STATS_WORK)/selftest" \
		> "$(RAB_WRITE_STATS_WORK)/selftest.log" 2>&1
	@cat "$(RAB_WRITE_STATS_WORK)/selftest.log"

rab-write-stats: rab-write-stats-selftest
	/usr/bin/time -v "$(RAB_WRITE_STATS_BIN)" "$(RAB_WRITE_STATS_FST)" \
		"$(RAB_WRITE_STATS_SCOPE)" "$(RAB_WRITE_STATS_WORK)/summary.json" \
		> "$(RAB_WRITE_STATS_WORK)/run.log" 2> "$(RAB_WRITE_STATS_WORK)/run.time"
	@cat "$(RAB_WRITE_STATS_WORK)/run.log"
	sha256sum "$(RAB_WRITE_STATS_FST)" "$(RAB_WRITE_STATS_RTL)" \
		"$(RAB_WRITE_STATS_BIN)" scripts/rab_write_stats.cpp Makefile \
		> "$(RAB_WRITE_STATS_WORK)/sources.sha256"
