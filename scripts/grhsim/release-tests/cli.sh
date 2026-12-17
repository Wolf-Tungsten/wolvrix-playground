#!/usr/bin/env bash
set -euo pipefail
unset WOLVRIX_GRHSIM_WAVEFORM WOLVRIX_GRHSIM_SNAPSHOT

fixtures="$GRHSIM_HOME/wolvrix/tests/ingest/data/firrtl/comb"
cd "$1"
mkdir -p rtl/include
cp "$fixtures/parallel_mixed.fir" rtl/top.firrtl
cp "$fixtures/parallel_mixed.sv" rtl/include/bridge.svh
cat > rtl/helper.sv <<'SV'
`ifdef DIFFTEST
`ifdef ENABLE_BRIDGE
`include "bridge.svh"
`endif
`endif
SV
printf '%s\n' 'top.firrtl' '+incdir+include' 'helper.sv // SV bridge' >rtl/files.f
printf '%s\n' '-F rtl/files.f' >sources.f

# Run from a caller directory with a conflicting Python module on the search path.
echo 'raise ImportError("unexpected host module")' >wolvrix.py
export PYTHONPATH="$PWD"
grhsim --version
mkdir -p uninstalled/bin unrelated
cp "$(command -v grhsim)" uninstalled/bin/
if uninstalled/bin/grhsim --version >missing.log 2>&1; then
    exit 1
fi
grep -q 'install.sh' missing.log
echo '# user Makefile' >unrelated/Makefile
if grhsim --top-module top --Mdir unrelated "$fixtures/parallel_mixed.fir" \
    "$fixtures/parallel_mixed.sv" >collision.log 2>&1; then
    exit 1
fi
grep -qx '# user Makefile' unrelated/Makefile

grhsim --cc --top-module top --Mdir model "$fixtures/parallel_mixed.fir" "$fixtures/parallel_mixed.sv"
grhsim --top-module top -f sources.f +define+DIFFTEST -DENABLE_BRIDGE --Mdir model
test -f model/grhsim_top.hpp
test -f model/Makefile
test -f model/manifest.json

expect_failure() {
    if grhsim --top-module top --Mdir model "$@" >failure.log 2>&1; then
        echo "Unexpected success for $*" >&2
        exit 1
    fi
    grep -q 'grhsim:' failure.log
    cmp saved.json model/manifest.json
}
cp model/manifest.json saved.json
expect_failure rtl/top.firrtl
grep -q 'bridge\|External' failure.log
expect_failure --bad-option rtl/top.firrtl
echo '-f recursive.f' >recursive.f
expect_failure -f recursive.f
