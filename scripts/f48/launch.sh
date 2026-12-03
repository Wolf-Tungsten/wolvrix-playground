#!/bin/sh
# Read the inherited Linux personality before exec carries it into the emulator.
IFS= read -r personality < "/proc/$$/personality" || exit 1
stack_kib=$(ulimit -s) || exit 1
if [ "$((0x$personality & 0x40000))" -eq 0 ] || [ "$stack_kib" != 8192 ]; then
    printf 'Unexpected F48 launch personality=%s stack_soft_kib=%s\n' "$personality" "$stack_kib" >&2
    exit 1
fi
printf '[F48 launch] pid=%s personality=%s stack_soft_kib=%s\n' "$$" "$personality" "$stack_kib" >&2
if [ "${1-}" = --exec ]; then
    executable=$2
    shift 2
    # Make exports the command-line prefix, including the experimental arguments.
    unset XS_EMU_PREFIX MAKEFLAGS MFLAGS MAKEOVERRIDES
    while [ "$#" -gt 0 ] && [ "$1" != -- ]; do
        export "$1" || exit 1
        shift
    done
    if [ "$#" -lt 5 ] || [ "$1" != -- ] || [ "$2" != stdbuf ] ||
        [ "$3" != -oL ] || [ "$4" != -eL ] || [ "$5" != ./emu ]; then
        printf 'Unexpected F48 emulator command\n' >&2
        exit 1
    fi
    shift 5
    exec stdbuf -oL -eL "$executable" "$@"
fi
exec "$@"
