"""Check the F53 instruction counter's section, coverage, and verdict rules."""

import unittest

from static_count import Section, comparison, count_disassembly, executable_sections


READELF = """
ELF Header:
  Class:                             ELF64
  Type:                              DYN (Position-Independent Executable file)
  Machine:                           Advanced Micro Devices X86-64
  Number of section headers:         4

Section Headers:
  [Nr] Name              Type            Address          Off    Size   ES Flg Lk Inf Al
  [ 0]                   NULL            0000000000000000 000000 000000 00      0   0  0
  [ 1] .text             PROGBITS        0000000000001000 000100 000008 00  AX  0   0 16
  [ 2] .data             PROGBITS        0000000000002000 000108 000003 00  WA  0   0  1
  [ 3] .unallocated      PROGBITS        0000000000000000 00010b 000004 00   X  0   0  1
"""
TEXT = Section(1, ".text", 0x1000, 0x100, 8)
ELF = bytes(0x100) + bytes.fromhex("90 66 90 2e 0f 1f 00 c3")
DISASSEMBLY = b"""
Disassembly of section .text:

0000000000001000 <start>:
    1000:\t90                   \tnop
    1001:\t66 90                \txchg   %ax,%ax
    1003:\t2e 0f 1f 00          \tcs nopl (%rax)
    1007:\tc3                   \tret # a symbol called (bad)
"""


class StaticCountTest(unittest.TestCase):
    def count(self, disassembly=DISASSEMBLY):
        return count_disassembly(disassembly.splitlines(), {".text": TEXT}, ELF)

    def test_selects_both_section_flags(self):
        self.assertEqual(executable_sections(READELF), {".text": TEXT})

    def test_rejects_incomplete_section_table(self):
        with self.assertRaisesRegex(ValueError, "incomplete ELF section table"):
            executable_sections(READELF.replace("headers:         4", "headers:         5"))

    def test_counts_encoded_prefix_and_nop_once(self):
        self.assertEqual(self.count(), [{
            "index": 1, "name": ".text", "address": 0x1000, "file_offset": 0x100,
            "instructions": 4, "elf_bytes": 8, "decoded_bytes": 8, "nops": 3, "nop_bytes": 7,
        }])

    def test_counts_equal_addresses_in_distinct_sections(self):
        additional = b"Disassembly of section .fini:\n 1000:\tc3 \tret\n"
        report = count_disassembly((DISASSEMBLY + additional).splitlines(), {
            ".text": TEXT,
            ".fini": Section(2, ".fini", 0x1000, 0x107, 1),
        }, ELF)
        self.assertEqual([section["instructions"] for section in report], [4, 1])

    def test_rejects_address_gap_and_duplicate(self):
        for replacement in (b"1002:", b"1000:"):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, "address coverage"):
                self.count(DISASSEMBLY.replace(b"1001:", replacement))

    def test_rejects_missing_tail(self):
        with self.assertRaisesRegex(ValueError, "incomplete byte coverage"):
            self.count(DISASSEMBLY.rsplit(b"    1007:", 1)[0])

    def test_rejects_different_raw_bytes(self):
        with self.assertRaisesRegex(ValueError, "ELF bytes differ"):
            self.count(DISASSEMBLY.replace(b"c3 ", b"91 "))

    def test_rejects_data_invalid_and_incomplete_encodings(self):
        for assembly, message in ((b".byte 0xc3", "undecoded data"), (b"(bad)", "invalid instruction"),
                                  (b"rex.W", "incomplete instruction")):
            with self.subTest(assembly=assembly), self.assertRaisesRegex(ValueError, message):
                self.count(DISASSEMBLY.replace(b"ret # a symbol called (bad)", assembly))

    def test_exact_threshold_boundary(self):
        accepted = comparison(10_770_499, 9_791_363)
        self.assertTrue(accepted["within_target"])
        self.assertEqual(accepted["ceiling_instructions"], 10_770_499)
        rejected = comparison(10_770_500, 9_791_363)
        self.assertFalse(rejected["within_target"])
        self.assertEqual(rejected["excess_instructions"], 1)


if __name__ == "__main__":
    unittest.main()
