"""D01–D03: disposable ARM objects and an injected, read-only PyLink double."""

import importlib.util
import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from scripts import jlink_reader as probe, watch


BASE = 0x20000000
PROFILE = {
    "board": "fixture", "session": "offline", "target": "EXAMPLE_DEVICE",
    "probe_sn": 98765, "speed_khz": 1000, "sram": [hex(BASE), hex(BASE + 0x100)],
    "symbols": {"state": "u32", "feedback": "f32", "delta": "i32"},
    "units": {"feedback": "V"},
}


def backend():
    link = Mock(spec_set=["open", "serial_number", "disable_dialog_boxes", "set_tif", "connect",
                          "target_connected", "halted", "memory_read32", "close"])
    link.serial_number = PROFILE["probe_sn"]
    link.target_connected.return_value = True
    link.halted.return_value = False
    link.set_tif.return_value = True
    link.memory_read32.side_effect = [[0x3F800000, 0xFFFFFFFF], [8]]
    enums = SimpleNamespace(JLinkInterfaces=SimpleNamespace(SWD=1))
    return SimpleNamespace(JLink=Mock(return_value=link), enums=enums), link


@unittest.skipUnless(
    shutil.which("arm-none-eabi-gcc") and importlib.util.find_spec("elftools"), "ARM GCC and pyelftools"
)
class ElfPlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        main, other = root / "main.c", root / "other.c"
        main.write_text('''
            volatile float feedback = 1.f;
            volatile int delta = -1;
            volatile unsigned unused[2] = {1, 2};
            volatile unsigned state = 8;
            volatile unsigned shared = 3;
            extern volatile unsigned alias __attribute__((alias("shared")));
            static volatile unsigned duplicate = 4;
            volatile unsigned time_ms = 5;
            volatile unsigned zero;
            volatile char tiny;
            const unsigned readonly = 6;
            volatile unsigned outside __attribute__((section(".outside"))) = 7;
            void entry(void) {}
        ''', encoding="ascii")
        other.write_text("static volatile unsigned duplicate = 9;", encoding="ascii")
        cls.elf = root / "trial.elf"
        subprocess.run([
            "arm-none-eabi-gcc", "-mcpu=cortex-m4", "-mthumb", "-nostdlib", "-fno-toplevel-reorder",
            main, other, "-Wl,-e,entry,-Ttext=0x08000000,-Tdata=0x20000000",
            "-Wl,--section-start=.outside=0x20000100,--section-start=.rodata=0x20000080",
            "-o", cls.elf,
        ], check=True, timeout=20, cwd=root)

    def test_display_order_survives_sorted_json_and_address_coalescing(self):
        with patch.dict("sys.modules", {"pylink": None}):
            plan = probe.plan_for(self.elf, PROFILE)
        self.assertEqual(plan.get("field_order"), ["state", "feedback", "delta"])
        self.assertTrue(all(f["width_bytes"] == 4 for f in plan["fields"].values()))
        reverse = dict(reversed(PROFILE["symbols"].items()))
        self.assertNotEqual(plan, probe.plan_for(self.elf, dict(PROFILE, symbols=reverse)))
        reordered = json.loads(json.dumps(plan, sort_keys=True))
        fake, link = backend()
        with probe.reader(reordered, fake) as read:
            self.assertEqual(read(0), [8, 1.0, -1])
        self.assertEqual(link.memory_read32.call_args_list, [call(BASE, 2), call(BASE + 16, 1)])

    def test_only_unique_writable_words(self):
        for name in ("entry", "missing", "tiny", "unused", "outside", "readonly", "duplicate", "time_ms"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                watch.resolve(self.elf, dict(PROFILE, symbols={name: "u32"}))
        plan = watch.resolve(self.elf, dict(PROFILE, symbols={"zero": "u32"}))
        self.assertEqual(plan["fields"]["zero"]["kind"], "u32")

    def test_address_aliases_are_ambiguous_even_if_only_one_is_named(self):
        for symbols in ({"alias": "u32"}, {"shared": "u32", "alias": "i32"}):
            with self.subTest(symbols=symbols), self.assertRaisesRegex(ValueError, "alias|overlap"):
                watch.resolve(self.elf, dict(PROFILE, symbols=symbols))

    def test_exact_exclusive_boundary(self):
        profile = dict(PROFILE, symbols={"feedback": "f32"})
        watch.resolve(self.elf, dict(profile, sram=[hex(BASE), hex(BASE + 4)]))
        for lo, hi in [(BASE, BASE + 3), (BASE + 1, BASE + 8), (BASE, 2**32 + BASE + 4)]:
            with self.subTest(lo=lo, hi=hi), self.assertRaises(ValueError):
                watch.resolve(self.elf, dict(profile, sram=[hex(lo), hex(hi)]))

    def test_wrong_elf_class_machine_and_type(self):
        original = self.elf.read_bytes()
        bad = self.elf.with_name("bad.elf")
        for offset, value in [(4, 2), (5, 2), (16, 1), (18, 3)]:
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                bad.write_bytes(original[:offset] + bytes([value]) + original[offset + 1:])
                watch.resolve(bad, PROFILE)

    def test_elf64_with_readable_arm_symbol_table(self):
        # Changing EI_CLASS on a compiled ELF32 alone can fail for unrelated layout errors.
        # Build a minimal ELF64 ET_EXEC tagged EM_ARM with a real, readable four-byte symbol.
        names = b"\0.data\0.strtab\0.symtab\0feedback\0"
        ident = b"\x7fELF\x02\x01\x01" + bytes(9)
        header = struct.pack("<16sHHIQQQIHHHHHH", ident, 2, 40, 1, 0, 0, 64, 0, 64, 0, 0, 64, 4, 2)
        section = struct.Struct("<IIQQQQIIQQ")
        data_offset = len(header) + 4 * section.size
        symbols = bytes(24) + struct.pack("<IBBHQQ", names.index(b"feedback"), 0x11, 0, 1, BASE, 4)
        elf64 = self.elf.with_name("wide.elf")
        elf64.write_bytes(b"".join([
            header, bytes(section.size),
            section.pack(names.index(b".data"), 1, 3, BASE, data_offset, 4, 0, 0, 4, 0),
            section.pack(names.index(b".strtab"), 3, 0, 0, data_offset + 8, len(names), 0, 0, 1, 0),
            section.pack(names.index(b".symtab"), 2, 0, 0, data_offset + 8 + len(names), len(symbols), 2, 1, 8, 24),
            bytes(8), names, symbols,
        ]))
        with self.assertRaisesRegex(ValueError, "32-bit"):
            watch.resolve(elf64, dict(PROFILE, symbols={"feedback": "f32"}))

    def test_malformed_section_extent_or_index(self):
        from elftools.elf.elffile import ELFFile

        bad = self.elf.with_name("bad-section.elf")
        with self.elf.open("rb") as stream:
            image = ELFFile(stream)
            table = image.get_section_by_name(".symtab")
            i = next(i for i, s in enumerate(table.iter_symbols()) if s.name == "feedback")
            section = table.get_symbol(i)["st_shndx"]
            # ELF32 sh_size, st_shndx. Neither may make the approved word look accessible.
            size_offset = image["e_shoff"] + section * image["e_shentsize"] + 20
            index_offset = table["sh_offset"] + i * table["sh_entsize"] + 14
        for offset, fmt, value in [(size_offset, "<I", 0xFFFFFFFF), (index_offset, "<H", 999)]:
            data = bytearray(self.elf.read_bytes())
            struct.pack_into(fmt, data, offset, value)
            bad.write_bytes(data)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                watch.resolve(bad, PROFILE)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.plan = dict(PROFILE, fields={
            "feedback": {"address": hex(BASE), "kind": "f32"},
            "delta": {"address": hex(BASE + 4), "kind": "i32"},
            "state": {"address": hex(BASE + 16), "kind": "u32"},
        }, field_order=list(PROFILE["symbols"]))

    def test_invalid_span_or_order_never_constructs_driver(self):
        for change in [{"address": hex(BASE)}, {"address": hex(BASE + 1)}, {"width_bytes": 8},
                       {"address": hex(BASE + 0x100)}, {"kind": "u64"}]:
            with self.subTest(change=change):
                fields = dict(self.plan["fields"], state=dict(self.plan["fields"]["state"], **change))
                self.reject_before_open(dict(self.plan, fields=fields))
        for order in (["feedback", "delta"], ["delta", "state", "state"], ["delta", "state", "missing"]):
            with self.subTest(order=order):
                self.reject_before_open(dict(self.plan, field_order=order))

    def reject_before_open(self, plan):
        fake, _ = backend()
        with self.assertRaises(ValueError), probe.reader(plan, fake):
            self.fail("invalid plan reached probe")
        fake.JLink.assert_not_called()

    def test_read_only_call_sequence(self):
        fake, link = backend()
        with probe.reader(self.plan, fake) as read:
            self.assertEqual(read(0), [8, 1.0, -1])
        check = [call.target_connected(), call.halted()]
        self.assertEqual(link.mock_calls, [
            call.open(serial_no=98765), call.disable_dialog_boxes(), call.set_tif(1),
            call.connect("EXAMPLE_DEVICE", speed=1000), *check, *check,
            call.memory_read32(BASE, 2), *check, call.memory_read32(BASE + 16, 1), *check, call.close(),
        ])

    def test_connection_failures_release_once_before_any_read(self):
        for failure in ("open", "serial", "set_tif", "connect", "halted", "unknown"):
            fake, link = backend()
            if failure == "serial":
                link.serial_number += 1
            elif failure == "set_tif":
                link.set_tif.return_value = False
            elif failure in ("halted", "unknown"):
                link.halted.return_value = True if failure == "halted" else None
            else:
                getattr(link, failure).side_effect = OSError(failure)
            with self.subTest(failure=failure):
                with self.assertRaises((ValueError, OSError)), probe.reader(self.plan, fake):
                    self.fail("unexpected connection")
                if failure in ("open", "serial", "set_tif"):
                    link.connect.assert_not_called()
                link.memory_read32.assert_not_called()
                link.close.assert_called_once_with()
                self.assertEqual(link.mock_calls[-1], call.close())

    def test_lost_or_halted_after_read_discards_row_and_stops(self):
        for method, bad in [("target_connected", False), ("halted", True)]:
            for block in (1, 2):
                with self.subTest(method=method, block=block):
                    fake, link = backend()

                    def read_block(address, count):
                        if link.memory_read32.call_count == block:
                            getattr(link, method).return_value = bad
                        return [0] * count

                    link.memory_read32.side_effect = read_block
                    with self.assertRaisesRegex(ValueError, "unavailable|halted"), probe.reader(self.plan, fake) as read:
                        read(0)
                    self.assertEqual(link.memory_read32.call_count, block)
                    link.close.assert_called_once_with()
                    self.assertEqual(link.mock_calls[-1], call.close())

    def test_failures_never_yield_partial_values_or_retry(self):
        for words in ([1], [0x7FC00000, 0], [0x7F800000, 0], [True, 0], [-1, 0], [2**32, 0], OSError("lost")):
            with self.subTest(words=words):
                fake, link = backend()
                link.memory_read32.side_effect = [words]
                with self.assertRaises((ValueError, OSError)), probe.reader(self.plan, fake) as read:
                    read(0)
                link.memory_read32.assert_called_once_with(BASE, 2)
                link.close.assert_called_once_with()
                self.assertEqual(link.mock_calls[-1], call.close())
