#!/bin/sh
# Read the inherited Linux personality before exec carries it into the emulator.
IFS= read -r personality < "/proc/$$/personality" || exit 1
stack_kib=$(ulimit -s) || exit 1
if [ "$((0x$personality & 0x40000))" -eq 0 ] || [ "$stack_kib" != 8192 ]; then
    printf 'Unexpected F48 launch personality=%s stack_soft_kib=%s\n' "$personality" "$stack_kib" >&2
    exit 1
fi
printf '[F48 launch] pid=%s personality=%s stack_soft_kib=%s\n' "$$" "$personality" "$stack_kib" >&2
exec "$@"
