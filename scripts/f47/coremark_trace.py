"""Align CoreMark DiffTest traces and report the first cycle or retire difference."""

from dataclasses import asdict, dataclass
from itertools import zip_longest
import re


TRACE = re.compile(
    r"(?<!\[)\[(\d+)\] (commit|exception|interrupt) cycle (\d+) pc ([0-9a-f]+) inst ([0-9a-f]+)([^\r\n]*)"
)
RETIRE = re.compile(r" wen ([01]) dst (\d+) data ([0-9a-f]+) idx ([0-9a-f]+)")
ENDPOINT = re.compile(r"Core-0 instrCnt = ([\d,]+), cycleCnt = ([\d,]+)")
GUEST_CYCLES = re.compile(r"Seed=0 Guest cycle spent: (\d+)")
END_PC = re.compile(r"EXCEEDING CYCLE/INSTR LIMIT at pc = (0x[0-9a-f]+)")
UART_STORES = {("80001cee", "00a78223"), ("80001d08", "00e78223")}


@dataclass(frozen=True)
class Trace:
    index: int
    cycle: int
    event: str
    pc: str
    inst: str
    effect: str
    detail: str

    def architectural(self):
        return self.event, self.pc, self.inst, self.effect


def read_run(path, expected_guest_cycles):
    traces = []
    uart = []
    metadata = {}
    previous_blank = False
    with path.open(errors="replace", newline="\n") as stream:
        for line in stream:
            if "Difftest enabled" in line:
                metadata["difftest"] = True
            if line.startswith("The image is "):
                metadata["image"] = line.removeprefix("The image is ").strip()
            if "The reference model is" in line:
                metadata["reference_model"] = line[line.index("The reference model is"):].strip()
            if match := ENDPOINT.search(line):
                metadata["instructions"], metadata["cycles"] = (
                    int(value.replace(",", "")) for value in match.groups()
                )
            if match := GUEST_CYCLES.search(line):
                metadata["guest_cycles"] = int(match[1])
            if match := END_PC.search(line):
                metadata["pc"] = match[1]
            if match := TRACE.search(line):
                index, event, cycle, pc, inst, detail = match.groups()
                if int(index) != len(traces):
                    raise ValueError(f"{path}: expected trace index {len(traces)}, found {index}")
                if event == "commit":
                    retire = RETIRE.match(detail)
                    if retire is None:
                        raise ValueError(f"{path}: missing retire fields at trace index {index}")
                    effect = " ".join(retire.groups()[:3]) if retire[1] == "1" else ""
                else:
                    effect = detail.split(" cause ")[-1].split()[0] if " cause " in detail else ""
                traces.append(Trace(int(index), int(cycle), event, pc, inst, effect, detail))
                prefix = line[:match.start()]
                # For this CoreMark image, the harness prints TX bytes before the
                # DiffTest rows for one of the two putchar stores. A bare newline
                # is a preceding blank line. The cycle below is the commit's.
                if event == "commit" and (pc.lstrip("0"), inst) in UART_STORES:
                    if not prefix and previous_blank:
                        prefix = "\n"
                    if len(prefix) == 1:
                        uart.append({"byte": ord(prefix), "following_commit_index": int(index),
                                     "following_commit_cycle": int(cycle)})
            previous_blank = line == "\n"
    required = {"difftest", "image", "reference_model", "instructions", "cycles", "guest_cycles", "pc"}
    if not traces or not required <= metadata.keys() or metadata["guest_cycles"] != expected_guest_cycles:
        raise ValueError(f"{path}: incomplete CoreMark trace or cycle-limit endpoint")
    first_commit = next((trace for trace in traces if trace.event == "commit"), None)
    if first_commit is None:
        raise ValueError(f"{path}: missing first commit")
    metadata["first_commit"] = asdict(first_commit)
    metadata["trace_events"] = len(traces)
    metadata["uart"] = {"text": "".join(chr(event["byte"]) for event in uart), "events": uart}
    return metadata, traces


def first_mismatch(reference, candidate, key):
    for index, (ref, actual) in enumerate(zip_longest(reference, candidate)):
        if ref is None or actual is None or key(ref) != key(actual):
            return {
                "index": index,
                "reference": asdict(ref) if ref is not None else None,
                "candidate": asdict(actual) if actual is not None else None,
            }
    return None


def compare_uart(reference, candidate):
    first = None
    for index, (ref, actual) in enumerate(zip_longest(reference["events"], candidate["events"])):
        if ref != actual:
            first = {"index": index, "reference": ref, "candidate": actual}
            break
    return {"text_matches": reference["text"] == candidate["text"], "first_observation_difference": first}
