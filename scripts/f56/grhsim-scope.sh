#!/usr/bin/env bash
set -eu

run=$1
shift
cgroup_path=$(awk -F: '$1 == 0 {print $3; exit}' /proc/self/cgroup)
cgroup=/sys/fs/cgroup${cgroup_path}

if [[ $(<"$cgroup/memory.max") == max || $(<"$cgroup/memory.swap.max") != 0 ]]; then
    printf 'Unexpected cgroup memory or swap limit in %s\n' "$cgroup" >&2
    exit 1
fi

record_cgroup() {
    local metric
    printf 'path\t%s\n' "$cgroup_path"
    for metric in memory.max memory.swap.max memory.current memory.peak memory.events; do
        awk -v metric="$metric" '{print metric "\t" $0}' "$cgroup/$metric"
    done
}

record_cgroup > "$run/cgroup.before.tsv"
status=0
"$@" || status=$?
record_cgroup > "$run/cgroup.after.tsv"
if awk '$1 == "memory.events" && $2 ~ /^(max|oom|oom_kill|oom_group_kill)$/ && $3 > 0 {exceeded = 1}
        END {exit !exceeded}' "$run/cgroup.after.tsv"; then
    printf 'GRHSIM hit the scope memory limit. See %s/cgroup.after.tsv\n' "$run" >&2
    exit 137
fi
exit "$status"
