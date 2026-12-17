#!/usr/bin/env bash
set -euo pipefail

source_file="$GRHSIM_HOME/wolvrix/tests/transform/data/grhsim-snapshot.sv"
cd "$1"
unset WOLVRIX_GRHSIM_WAVEFORM WOLVRIX_GRHSIM_SNAPSHOT
test -s "$(grhsim --fst-include)/fstapi.h"
test -s "$(grhsim --fst-library)"

# Reuse one model directory to exercise option changes in both directions.
generate() {
    grhsim --top-module SnapshotTop --Mdir debug "$@" "$source_file"
}
header=debug/grhsim_SnapshotTop.hpp
generate --trace-fst
grep -q 'dump_waveform(' "$header"
if grep -q 'save_snapshot(' "$header"; then exit 1; fi
generate --snapshot
grep -q 'save_snapshot(' "$header"
if grep -q 'dump_waveform(' "$header"; then exit 1; fi
generate
if grep -Eq 'dump_waveform\(|save_snapshot\(' "$header"; then exit 1; fi
WOLVRIX_GRHSIM_WAVEFORM=1 WOLVRIX_GRHSIM_SNAPSHOT=1 generate
cp "$header" env.hpp
generate --trace-fst --snapshot
cmp "$header" env.hpp
