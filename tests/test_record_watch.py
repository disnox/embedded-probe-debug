import importlib.util
import io
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import record, watch
from scripts.trace_io import load, save


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "trial"
        self.root.mkdir()


class RecordTests(Temp):
    def record(self, data=b"abcdefghijkl", **options):
        params = {"budget": 100, "segment": 5, "duration": 20, "idle": 0.1, "reserve": 0}
        params.update(options)
        return record.record(io.BytesIO(data), self.root, {}, **params)

    def test_round_trip(self):
        data = bytes(range(256)) * 2048
        self.record(data, budget=len(data) + 1, segment=65535)
        result = self.root.parent / "restored"
        self.assertEqual(record.verify(self.root, result)["segments"], 9)
        self.assertEqual(result.read_bytes(), data)
        with self.assertRaises(FileExistsError):
            record.verify(self.root, result)

    def test_limit(self):
        self.assertEqual(self.record(budget=8)["status"], "byte_limit")
        self.assertEqual(record.verify(self.root)["bytes"], 8)

    def test_disk_full(self):
        with patch.object(record.shutil, "disk_usage") as usage:
            usage.return_value.free = 3
            self.assertEqual(self.record()["status"], "disk_limit")
            self.assertEqual(record.verify(self.root)["bytes"], 0)

    def test_interruption(self):
        class Broken:
            calls = 0

            def read(self, n):
                self.calls += 1
                if self.calls == 3:
                    raise OSError("disconnect")
                return b"a" * min(3, n)

        with self.assertRaises(OSError):
            record.record(
                Broken(), self.root, {}, budget=100, segment=4, duration=1, idle=0.1, reserve=0
            )
        self.assertEqual(load(self.root / "record.json")["status"], "interrupted")
        self.assertEqual((self.root / "00000.bin").read_bytes(), b"aaaa")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            record.verify(self.root)

    def test_tail_and_tamper(self):
        self.record()
        tail = self.root / "current.part"
        tail.write_bytes(b"pending")
        with self.assertRaisesRegex(ValueError, "unsealed"):
            record.verify(self.root)
        tail.rename(self.root / "saved-tail")
        (self.root / "00000.bin").write_bytes(b"XXXXX")
        with self.assertRaisesRegex(ValueError, "changed segment"):
            record.verify(self.root)

    def test_segment_order(self):
        s = self.record()
        s["segments"].reverse()
        save(self.root / "record.json", s)
        with self.assertRaisesRegex(ValueError, "order"):
            record.verify(self.root)

    def test_slow_seal_keeps_already_buffered_bytes(self):
        class Queue(io.BytesIO):
            @property
            def in_waiting(self):
                return len(self.getvalue()) - self.tell()

        with patch.object(record.time, 'monotonic', side_effect=range(20)):
            result = record.record(Queue(b'abcde'), self.root, {}, live=True, segment=2,
                                   budget=99, duration=15, idle=0.1, reserve=0)
        self.assertEqual((result['status'], record.verify(self.root)['bytes']), ('idle', 5))

    @unittest.skipUnless(importlib.util.find_spec("serial"), "pyserial loopback")
    def test_virtual_uart(self):
        import serial

        with serial.serial_for_url("loop://", timeout=0.005) as port:
            port.write(b"\x01\xff\x00\x01\x02")
            result = record.record(
                port, self.root, {}, live=True, segment=2, budget=99, duration=1, idle=0.03, reserve=0
            )
        self.assertEqual((result["status"], record.verify(self.root)["bytes"]), ("idle", 5))


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.request = {
            "board": "lab",
            "session": "s1",
            "symbol": "filter_gain",
            "operation_id": "A",
            "elf_sha256": "1" * 64,
            "min": 0,
            "max": 1,
            "before": 0.2,
            "requested": 0.3,
            "abs_tol": 0.001,
        }

    def test_readback(self):
        r = dict(self.request, state="applied", readback=0.3005)
        self.assertEqual(watch.audit(self.request, r), "readback_matches")
        for k in ("session", "operation_id", "symbol", "board", "elf_sha256", "state"):
            self.assertEqual(watch.audit(self.request, dict(r, **{k: "stale"})), "unconfirmed")
        self.assertEqual(watch.audit(self.request, None), "unconfirmed")
        self.assertEqual(watch.audit(self.request, dict(r, before=0.4)), "mismatch")
        self.assertEqual(watch.audit(self.request, dict(r, readback=0.4)), "mismatch")

    def test_bad_tolerance(self):
        for data in [{"abs_tol": 0.3}, {"abs_tol": -1}, {"requested": 1.1}, {"requested": True}]:
            with self.assertRaises(ValueError):
                watch.audit(dict(self.request, **data), None)

    def test_tcl_protocol(self):
        class Fake:
            def sendall(self, x):
                self.command = x

            def recv(self, n):
                return next(self.packets)

        fake = Fake()
        fake.packets = iter([b"0x12", b"34\x1a"])
        self.assertEqual(watch.exchange(fake, "target current"), "0x1234")
        self.assertEqual(fake.command, b"target current\x1a")
        for invalid in (b"", b"abc\x1adef", b"a" * 1025):
            fake.packets = iter([invalid])
            with self.assertRaises(ValueError):
                watch.exchange(fake, "target current")

    def test_disconnect(self):
        plan = {"target": "test.cpu", "fields": {"v": {"address": "0x20000000", "kind": "f32"}}}
        with (
            patch.object(watch, "exchange", side_effect=["test.cpu", "0x3f800000", "other.cpu"]),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            watch.read_once(None, plan)


@unittest.skipUnless(
    shutil.which("arm-none-eabi-gcc") and importlib.util.find_spec("elftools"), "ARM GCC and pyelftools"
)
class ArmTests(Temp):
    def setUp(self):
        super().setUp()
        source = self.root / "main.c"
        source.write_text(
            "volatile float feedback=0.5f; volatile unsigned int state=1; volatile char tiny; void entry(void) {}"
        )
        self.elf = self.root / "trial.elf"
        subprocess.run(
            [
                "arm-none-eabi-gcc",
                "-mcpu=cortex-m4",
                "-mthumb",
                "-g",
                "-nostdlib",
                source,
                "-Wl,-e,entry",
                "-Wl,-Ttext=0x08000000,-Tdata=0x20000000",
                "-o",
                self.elf,
            ],
            check=True,
            timeout=20,
        )
        self.cfg = {
            "board": "fixture",
            "session": "abc",
            "target": "mock.cpu",
            "sram": ["0x20000000", "0x20001000"],
            "symbols": {"feedback": "f32", "state": "u32"},
        }
        self.plan = watch.resolve(self.elf, self.cfg)

    def test_invalid_symbols(self):
        for profile in [
            {"symbols": {"entry": "u32"}},
            {"symbols": {"tiny": "u32"}},
            {"symbols": {"missing": "u32"}},
            {"sram": ["0x40000000", "0x50000000"]},
            {"sram": ["0x20002000", "0x20003000"]},
        ]:
            with self.assertRaises(ValueError):
                watch.resolve(self.elf, dict(self.cfg, **profile))

    def test_jlink_plan(self):
        from scripts import jlink_reader
        profile=dict(self.cfg,probe_sn=123456,speed_khz=1000,units={'feedback':'V'})
        plan=jlink_reader.plan_for(self.elf,profile)
        self.assertEqual(plan['elf_sha256'],self.plan['elf_sha256'])
        self.assertEqual(plan['probe_sn'],123456)
        self.assertEqual(len(jlink_reader.blocks(plan)),1)
        for value in [{'probe_sn':0},{'speed_khz':True},{'units':{'unknown':'V'}},{'target':'bad\nname'}]:
            with self.assertRaises(ValueError):
                jlink_reader.plan_for(self.elf,dict(profile,**value))

    def test_openocd_local_mock(self):
        commands = []
        responses = {b"target current": b"mock.cpu"}
        for name, field in self.plan["fields"].items():
            responses[f"read_memory {field['address']} 32 1".encode()] = (
                b"0x3f800000" if name == "feedback" else b"7"
            )

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                raw = b""
                while chunk := self.request.recv(1024):
                    raw += chunk
                    if raw.endswith(b"\x1a"):
                        commands.append(raw[:-1])
                        self.request.sendall(responses.get(raw[:-1], b"ERROR") + b"\x1a")
                        raw = b""

        save(self.root / "expected.json", self.plan)
        save(self.root / "config.json", self.cfg)
        out = self.root / "capture"
        with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                cmd = [
                    sys.executable,
                    "-B",
                    watch.__file__,
                    "sample",
                    self.elf,
                    self.root / "config.json",
                    "--plan",
                    self.root / "expected.json",
                    "--out",
                    out,
                    "--port",
                    str(server.server_address[1]),
                    "--count",
                    "4",
                    "--interval-ms",
                    "2",
                ]
                subprocess.run(cmd, capture_output=True, check=True, timeout=8)
                self.assertEqual(len(commands), 16)
                self.assertEqual(set(commands), set(responses))
                self.assertEqual(load(out / "status.json")["state"], "sealed")
                self.assertEqual((out / "samples.csv").read_text().count(",1.0,7"), 4)
                with self.elf.open("ab") as stream:
                    stream.write(b"changed")
                failed = subprocess.run(cmd, capture_output=True, timeout=8, check=False)
                self.assertEqual(failed.returncode, 2)
                self.assertIn(b"plan or ELF changed", failed.stderr)
                self.assertEqual(len(commands), 16)
            finally:
                server.shutdown()
                thread.join(timeout=2)
