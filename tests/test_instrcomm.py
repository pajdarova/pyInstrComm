# *****************************************************************************
# Unit tests of pyinstrcomm (no hardware needed).
# Run in the project folder:  python -m unittest discover tests
# Most tests run against the built-in SimDevice (stream mode = serial port,
# message mode = GPIB/USBTMC-like instrument with END, status byte, SRQ).
# The tests marked "pyserial" run the real pyserial layer with its URLs
# (loop:// returns everything that is sent, socket:// a local TCP server),
# those marked "pyvisa-sim" the real PyVISA layer with the simulated resources
# of the pyvisa-sim package; they are skipped when the package is missing.
# One test uses the installed VISA library (if any) with the TCP server.
# No real serial port or instrument is opened.
# The suite contains the tests of the original modules GenSerial and PVSerial.
# *****************************************************************************
import contextlib
import re
import socket
import threading
import time
import types
import unittest
from unittest import mock

import pyinstrcomm.instrcomm as module
from pyinstrcomm import (InstrComm, SimDevice, Frame, ExceptionInstrComm,
                         ExceptionInstrCommTimeout, ExceptionInstrCommEcho,
                         ExceptionInstrCommNak, ExceptionInstrCommProtocol,
                         ExceptionInstrCommDevice, ExceptionInstrCommFrame,
                         ExceptionInstrCommAborted, sum8, lrc8, xor8,
                         crc16_modbus, crc16_ccitt, crc32, ieee_block,
                         transport_of, visa_library, list_devices,
                         list_resources, STB_MAV, STB_RQS)

try:
    import serial as _pyserial      # noqa: F401  (pyserial)
    HAVE_PYSERIAL = True
except ImportError:
    HAVE_PYSERIAL = False

try:
    import pyvisa as _pyvisa        # noqa: F401
    import pyvisa_sim as _pyvisa_sim  # noqa: F401
    HAVE_PYVISA_SIM = True
except ImportError:
    HAVE_PYVISA_SIM = False

ACK, NAK, ENQ = b"\x06", b"\x15", b"\x05"
TCP_DATA = bytes(range(256)) * 4000        # 1 MB


def make(sim: SimDevice, **settings) -> InstrComm:
    """Open a InstrComm on the simulated device `sim`."""
    s = InstrComm("SIM", sim=sim, **settings)
    s.open()
    return s


class TestText(unittest.TestCase):

    def test_query_and_write(self):
        sim = SimDevice({"GL?": "1550.12345", "FE1": None})
        s = make(sim, tx_term="CR", rx_term="LF")
        self.assertEqual(s.query("GL?"), "1550.12345")   # CR LF reply, LF term + strip
        s.write("FE1")
        self.assertEqual(sim.requests, [b"GL?", b"FE1"])
        self.assertEqual(bytes(sim.written), b"GL?\rFE1\r")

    def test_multiline(self):
        sim = SimDevice({"STAT?": ["A 1", "B 2", "C 3"]})
        s = make(sim)
        self.assertEqual(s.query("STAT?", lines=3), ["A 1", "B 2", "C 3"])

    def test_several_terminators_and_prompt(self):
        sim = SimDevice({"X?": b"12\r\n>"}, request_term=b"\n")
        s = make(sim, tx_term="LF", rx_term=["CRLF", ">"], skip_empty=True)
        self.assertEqual(s.query("X?"), "12")
        # the prompt ">" is the next (empty) line; it is skipped -> timeout
        with self.assertRaises(ExceptionInstrCommTimeout):
            s.read_line(timeout=0.1)

    def test_error_pattern(self):
        sim = SimDevice({"BAD": "E12 invalid"})
        s = make(sim, error_pattern=r"^E\d+")
        with self.assertRaises(ExceptionInstrCommDevice) as cm:
            s.query("BAD")
        self.assertEqual(cm.exception.line, "E12 invalid")
        self.assertEqual(cm.exception.command, "BAD")

    def test_timeout_and_partial(self):
        sim = SimDevice({"SLOW?": b"12"})              # no terminator ever
        s = make(sim, timeout=0.2)
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommTimeout) as cm:
            s.query("SLOW?")
        self.assertLess(time.monotonic() - t0, 0.6)
        self.assertEqual(cm.exception.received, b"12")

    def test_inter_byte_timeout(self):
        sim = SimDevice({"Q?": b"12"})
        s = make(sim, timeout=2.0, inter_byte_timeout=0.1)
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommTimeout):
            s.query("Q?")
        self.assertLess(time.monotonic() - t0, 0.5)    # ended by the pause

    def test_rx_term_none_idle_end(self):
        sim = SimDevice({"Q?": b"no terminator"})
        s = make(sim, rx_term="NONE", inter_byte_timeout=0.05)
        self.assertEqual(s.query("Q?"), "no terminator")

    def test_chunked_delayed_reply(self):
        sim = SimDevice({"Q?": "0123456789ABCDEF"}, delay=0.1, chunk=3,
                        chunk_delay=0.02)
        s = make(sim, inter_byte_timeout=0.2)
        self.assertEqual(s.query("Q?"), "0123456789ABCDEF")

    def test_flush_before_discards_stale(self):
        sim = SimDevice({"Q?": "fresh"})
        s = make(sim)
        sim.inject(b"stale\r\n")
        time.sleep(0.01)
        self.assertEqual(s.query("Q?"), "fresh")

    def test_flush_off_keeps_stale(self):
        sim = SimDevice({"Q?": "fresh"})
        s = make(sim, flush_before=False)
        sim.inject(b"stale\r\n")
        time.sleep(0.01)
        self.assertEqual(s.query("Q?"), "stale")
        self.assertEqual(s.read_line(), "fresh")

    def test_unsolicited_lines(self):
        sim = SimDevice()
        s = make(sim)
        sim.inject(b"P=1.0e-5\r\nP=1.1e-5\r\n", delay=0.05)
        self.assertEqual(s.read_lines(2), ["P=1.0e-5", "P=1.1e-5"])

    def test_decode_error(self):
        sim = SimDevice({"Q?": b"\xff\xfe\r\n"})
        s = make(sim)
        with self.assertRaises(ExceptionInstrComm):
            s.query("Q?")

    def test_command_delay(self):
        sim = SimDevice({"A": None})
        s = make(sim, command_delay=0.15)
        t0 = time.monotonic()
        s.write("A")
        self.assertGreaterEqual(time.monotonic() - t0, 0.14)

    def test_char_delay(self):
        sim = SimDevice({"ABCD": "ok"})
        s = make(sim, char_delay=0.03)
        t0 = time.monotonic()
        self.assertEqual(s.query("ABCD"), "ok")
        self.assertGreaterEqual(time.monotonic() - t0, 0.14)   # 5 bytes incl. CR


class TestEcho(unittest.TestCase):

    def test_line_echo(self):
        sim = SimDevice({"SET 10": "DONE"}, echo="LINE", echo_suffix=b"\n")
        s = make(sim, echo="LINE")
        self.assertEqual(s.query("SET 10"), "DONE")

    def test_line_echo_mismatch(self):
        s = make(SimDevice(handler=lambda r: b"SET 11\r\n"), echo="LINE")
        with self.assertRaises(ExceptionInstrCommEcho) as cm:
            s.write("SET 10")
        self.assertIn(b"SET 11", cm.exception.received)

    def test_line_echo_nocase(self):
        s = make(SimDevice(handler=lambda r: b"set 10\r\nOK\r\n"),
                 echo="LINE", echo_compare="NOCASE")
        self.assertEqual(s.query("SET 10"), "OK")
        s2 = make(SimDevice(handler=lambda r: b"set 10\r\nOK\r\n"), echo="LINE")
        with self.assertRaises(ExceptionInstrCommEcho):
            s2.query("SET 10")

    def test_echo_replaced_by_error(self):
        s = make(SimDevice(handler=lambda r: b"E5\r\n"), echo="LINE",
                 error_pattern="^E")
        with self.assertRaises(ExceptionInstrCommDevice):
            s.write("XYZ")

    def test_char_echo(self):
        sim = SimDevice({"V?": "3.3"}, echo="CHAR")
        s = make(sim, echo="CHAR")
        self.assertEqual(s.query("V?"), "3.3")

    def test_char_echo_mismatch(self):
        class Bad(SimDevice):
            def write(self, data, timeout=None):
                data = bytes(data)
                self._deliver(data.replace(b"B", b"X"), 0.0)
                return len(data)
        s = make(Bad(), echo="CHAR")
        with self.assertRaises(ExceptionInstrCommEcho):
            s.write("AB")

    def test_binary_echo(self):
        sim = SimDevice(handler=lambda r: b"\x01\x02", request_term=None,
                        echo="LINE")
        s = make(sim, echo="LINE")
        self.assertEqual(s.query_bytes(b"\xA0\xA1", size=2), b"\x01\x02")


class TestAck(unittest.TestCase):

    def test_byte_ack_before(self):
        sim = SimDevice({"SET 1": None, "GET?": "42"}, ack=ACK, nak=NAK)
        s = make(sim, ack=ACK, nak=NAK)
        s.write("SET 1")
        self.assertEqual(s.query("GET?"), "42")

    def test_byte_nak_with_detail(self):
        sim = SimDevice({}, ack=ACK, nak=NAK, nak_detail=b"ERR 7\r\n")
        s = make(sim, ack=ACK, nak=NAK)
        with self.assertRaises(ExceptionInstrCommNak) as cm:
            s.write("WRONG")
        self.assertEqual(cm.exception.detail, "ERR 7")

    def test_byte_nak_without_detail_is_fast(self):
        sim = SimDevice({}, ack=ACK, nak=NAK)
        s = make(sim, ack=ACK, nak=NAK, timeout=2.0)
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommNak):
            s.write("WRONG")
        self.assertLess(time.monotonic() - t0, 0.5)

    def test_unexpected_instead_of_ack(self):
        s = make(SimDevice(handler=lambda r: b"?\r\n"), ack=ACK, nak=NAK)
        with self.assertRaises(ExceptionInstrCommProtocol):
            s.write("X")

    def test_echo_then_byte_ack(self):
        sim = SimDevice({"MOVE 5": None}, echo="LINE", echo_suffix=b"\n", ack=ACK)
        s = make(sim, echo="LINE", ack=ACK, nak=NAK)
        s.write("MOVE 5")

    def test_text_ack_after_data(self):
        sim = SimDevice({"READ?": ["1", "2"]}, ack=b"OK\r\n", ack_position="AFTER")
        s = make(sim, ack="OK", nak=re.compile(r"ERR.*"), ack_position="AFTER")
        self.assertEqual(s.query("READ?", lines=2), ["1", "2"])

    def test_text_nak_instead_of_data(self):
        sim = SimDevice(handler=lambda r: b"ERR 3\r\n")
        s = make(sim, ack="OK", nak=re.compile(r"ERR.*"), ack_position="AFTER")
        with self.assertRaises(ExceptionInstrCommNak) as cm:
            s.query("READ?")
        self.assertEqual(cm.exception.detail, "ERR 3")

    def test_text_ack_before(self):
        sim = SimDevice({"SET": None, "GET?": "5"}, ack=b"OK\r\n")
        s = make(sim, ack="OK", nak="ERR")
        s.write("SET")
        self.assertEqual(s.query("GET?"), "5")

    def test_ack_enq(self):
        # ACK/ENQ protocol: command -> ACK, host sends ENQ -> data
        sim = SimDevice({"PR1": "0,1.0E-05"}, ack=b"\x06\r\n", wait_for=ENQ)
        s = make(sim, ack=b"\x06", nak=b"\x15", after_ack=ENQ, rx_term="CRLF")
        self.assertEqual(s.query("PR1"), "0,1.0E-05")

    def test_retries(self):
        calls = []

        def flaky(req):
            calls.append(req)
            return NAK if len(calls) < 3 else ACK
        sim = SimDevice(handler=flaky)
        s = make(sim, ack=ACK, nak=NAK, retries=2, nak_detail=False)
        s.write("GO")
        self.assertEqual(len(calls), 3)
        calls.clear()
        s0 = make(SimDevice(handler=flaky), ack=ACK, nak=NAK, retries=1,
                  nak_detail=False)
        with self.assertRaises(ExceptionInstrCommNak):
            s0.write("GO")


class TestBinary(unittest.TestCase):

    def test_checksum_vectors(self):
        v = b"123456789"
        self.assertEqual(crc16_modbus(v), 0x4B37)
        self.assertEqual(crc16_ccitt(v), 0x29B1)
        self.assertEqual(crc32(v), 0xCBF43926)
        self.assertEqual(sum8(v), 0xDD)
        self.assertEqual((sum8(v) + lrc8(v)) & 0xFF, 0)
        self.assertEqual(xor8(b"\x01\x02\x04"), 0x07)

    def test_bytes_size_until_idle(self):
        sim = SimDevice(request_term=None, handler=lambda r: b"\x10\x20\x30\xFF")
        s = make(sim, inter_byte_timeout=0.05)
        self.assertEqual(s.query_bytes(b"\x01", size=4), b"\x10\x20\x30\xFF")
        self.assertEqual(s.query_bytes(b"\x01", until=b"\xFF"), b"\x10\x20\x30")
        self.assertEqual(s.query_bytes(b"\x01"), b"\x10\x20\x30\xFF")
        s.write_bytes(b"\x02")
        self.assertEqual(s.read_bytes(4), b"\x10\x20\x30\xFF")

    def test_frame_build_parse(self):
        fr = Frame(start=b"\x02", length="B", checksum="XOR", end=b"\x03")
        data = fr.build(b"\x10\x01")
        self.assertEqual(data, b"\x02\x02\x10\x01" + bytes([0x02 ^ 0x10 ^ 0x01]) + b"\x03")
        self.assertEqual(fr.parse(data), b"\x10\x01")
        bad = data[:4] + b"\x00" + data[5:]
        with self.assertRaises(ExceptionInstrCommFrame):
            fr.parse(bad)

    def test_modbus_like_frame(self):
        # address+function+data, CRC16 Modbus low byte first, fixed size
        fr = Frame(size=4, checksum="CRC16_MODBUS", checksum_includes=("payload",))
        data = fr.build(b"\x01\x03\x00\x00")
        self.assertEqual(data[-2:], crc16_modbus(b"\x01\x03\x00\x00").to_bytes(2, "little"))
        self.assertEqual(fr.parse(data), b"\x01\x03\x00\x00")

    def test_length_includes(self):
        fr = Frame(start=b"\xAA\x55", length="<H",
                   length_includes=("start", "length", "payload", "checksum"),
                   checksum="CRC16_CCITT")
        data = fr.build(b"abc")
        self.assertEqual(int.from_bytes(data[2:4], "little"), len(data))
        self.assertEqual(fr.parse(data), b"abc")

    def test_end_delimited_frame(self):
        fr = Frame(start=b"\x02", checksum="SUM8", end=b"\x03")
        self.assertEqual(fr.parse(fr.build(b"HELLO")), b"HELLO")

    def test_query_frame_with_resync(self):
        fr = Frame(start=b"\x02", length="B", checksum="CRC16_MODBUS", end=b"\x03")

        def handler(req):
            payload = fr.parse(req)
            return b"\x00\xFFgarbage" + fr.build(payload[::-1])
        sim = SimDevice(request_term=None, handler=handler)
        s = make(sim, frame=fr)
        self.assertEqual(s.query_frame(b"\x01\x02\x03"), b"\x03\x02\x01")

    def test_frame_checksum_error(self):
        fr = Frame(start=b"\x02", length="B", checksum="XOR", end=b"\x03")
        sim = SimDevice(request_term=None, handler=lambda r: b"\x02\x01\x41\x00\x03")
        s = make(sim, frame=fr)
        with self.assertRaises(ExceptionInstrCommFrame):
            s.query_frame(b"\x01")

    def test_frame_ack(self):
        fr = Frame(start=b"\x02", length="B", checksum="SUM8")
        sim = SimDevice(request_term=None, handler=lambda r: ACK + fr.build(b"OK"))
        s = make(sim, frame=fr, ack=ACK, nak=NAK)
        self.assertEqual(s.query_frame(b"\x05"), b"OK")
        s.configure(frame=None)
        sim2 = SimDevice(request_term=None, handler=lambda r: fr.build(b"\x07"))
        s2 = make(sim2)
        s2.write_bytes(b"\x00")
        self.assertEqual(s2.read_frame(frame=fr), b"\x07")

    def test_frame_config_errors(self):
        with self.assertRaises(ExceptionInstrComm):
            Frame(start=b"\x02")                       # payload end undefined
        with self.assertRaises(ExceptionInstrComm):
            Frame(size=2, checksum=lambda d: 0)        # custom without format
        with self.assertRaises(ExceptionInstrComm):
            Frame(size=2, checksum="MD5")


class TestStop(unittest.TestCase):

    def test_stop_from_thread(self):
        s = make(SimDevice(), timeout=None)
        threading.Timer(0.2, s.stop).start()
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommAborted):
            s.query("NOTHING?")
        self.assertLess(time.monotonic() - t0, 0.5)
        # the next call is not affected by the old stop()
        s.configure(timeout=0.1)
        with self.assertRaises(ExceptionInstrCommTimeout):
            s.query("NOTHING?")

    def test_stop_between_calls_has_no_effect(self):
        s = make(SimDevice({"Q?": "1"}))
        s.stop()
        self.assertEqual(s.query("Q?"), "1")

    def test_stop_ends_waiting_calls_of_other_threads(self):
        # thread A waits for a reply and holds the lock, thread B waits for
        # the lock; stop() ends both, a later call works normally
        s = make(SimDevice({"Q?": "1"}), timeout=None)
        results = {}

        def call(name, command):
            try:
                results[name] = s.query(command)
            except ExceptionInstrCommAborted:
                results[name] = "ABORTED"
        a = threading.Thread(target=call, args=("a", "NOTHING?"))
        a.start()
        time.sleep(0.1)
        b = threading.Thread(target=call, args=("b", "Q?"))
        b.start()
        time.sleep(0.1)
        s.stop()
        a.join(1)
        b.join(1)
        self.assertEqual(results, {"a": "ABORTED", "b": "ABORTED"})
        self.assertEqual(s.query("Q?"), "1")

    def test_stop_ends_all_steps_of_a_call(self):
        # read_lines(3): the first line is there, then stop(); no further
        # line is waited for
        sim = SimDevice()
        s = make(sim, timeout=None)
        sim.inject(b"L1\n")
        threading.Timer(0.2, s.stop).start()
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommAborted):
            s.read_lines(3)
        self.assertLess(time.monotonic() - t0, 0.5)

    def test_stop_keeps_partial_data(self):
        sim = SimDevice()
        s = make(sim, timeout=None)
        sim.inject(b"12")
        threading.Timer(0.2, s.stop).start()
        with self.assertRaises(ExceptionInstrCommAborted) as cm:
            s.read_line()
        self.assertEqual(cm.exception.received, b"12")

    def test_stop_ends_retries(self):
        s = make(SimDevice(), timeout=0.3, retries=5)
        threading.Timer(0.1, s.stop).start()
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommAborted):
            s.query("NOTHING?")
        self.assertLess(time.monotonic() - t0, 0.3)

    def test_stop_during_command_delay(self):
        s = make(SimDevice({"A": None}), command_delay=5)
        threading.Timer(0.1, s.stop).start()
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommAborted):
            s.write("A")
        self.assertLess(time.monotonic() - t0, 0.5)


class TestMisc(unittest.TestCase):

    def test_config_errors(self):
        for kw in (dict(echo="BOTH"), dict(parity="X"), dict(stopbits=3),
                   dict(tx_term=5), dict(timeout=-1), dict(nonsense=1),
                   dict(ack=b""), dict(ack_position="MIDDLE")):
            with self.assertRaises(ExceptionInstrComm, msg=str(kw)):
                InstrComm("SIM", **kw)

    def test_not_open(self):
        with self.assertRaises(ExceptionInstrComm):
            InstrComm("SIM").query("X")

    def test_context_and_settings(self):
        with InstrComm("SIM", sim=SimDevice({"A?": "1"}), rx_term=["LF", "CR"]) as s:
            self.assertTrue(s.is_open)
            self.assertEqual(s.query("A?"), "1")
            st = s.settings()
            self.assertEqual(st["rx_term"], [b"\n", b"\r"])
            self.assertEqual(st["address"], "SIM")
        self.assertFalse(s.is_open)
        with self.assertRaises(ExceptionInstrComm):
            s.open() or s.configure(address="COM1")

    def test_log(self):
        log = []
        s = make(SimDevice({"A?": "1"}), log=lambda d, b: log.append((d, b)))
        s.query("A?")
        self.assertEqual(log, [("TX", b"A?\r"), ("RX", b"1\r\n")])

    def test_read_available(self):
        sim = SimDevice()
        s = make(sim)
        sim.inject(b"abc", delay=0.05)
        self.assertEqual(s.read_available(idle=0.1, timeout=1), b"abc")
        self.assertEqual(s.read_available(idle=0.05, timeout=0.1), b"")


# =============================================================================
# Message connections (GPIB / USBTMC / VXI-11 like)
# =============================================================================
def make_msg(sim_kw=None, responses=None, **settings) -> InstrComm:
    """InstrComm on a message-mode SimDevice: LF terminated requests, every
    reply is one message ending with END."""
    kw = dict(request_term=b"\n", reply_term=b"\n", message=True)
    kw.update(sim_kw or {})
    return make(SimDevice(responses or {}, **kw),
                **{"tx_term": "LF", "rx_term": "LF", **settings})


class TestMessage(unittest.TestCase):

    def test_idn_and_kind(self):
        s = make_msg(responses={"*IDN?": "ACME,DMM1,123,1.0"})
        self.assertEqual(s.kind, "MESSAGE")
        self.assertEqual(s.idn(), "ACME,DMM1,123,1.0")

    def test_end_terminates_without_rx_term(self):
        # instrument sends no LF, only END (EOI)
        s = make_msg({"reply_term": b""}, {"V?": "1.25"}, rx_term="NONE")
        self.assertEqual(s.query("V?"), "1.25")
        # END also ends a line when rx_term is set but missing in the reply
        s2 = make_msg({"reply_term": b""}, {"V?": "2.5"})
        self.assertEqual(s2.query("V?"), "2.5")

    def test_query_bytes_to_end(self):
        s = make_msg(responses={"RAW?": b"\x00\x01\x02\n\x03"})
        self.assertEqual(s.query_bytes(b"RAW?\n"), b"\x00\x01\x02\n\x03")

    def test_slow_reply_sliced_and_chunked(self):
        s = make_msg({"delay": 0.35, "chunk": 4, "chunk_delay": 0.02},
                     {"Q?": "0123456789ABCDEF"}, timeout=1.0)
        t0 = time.monotonic()
        self.assertEqual(s.query("Q?"), "0123456789ABCDEF")
        self.assertGreaterEqual(time.monotonic() - t0, 0.3)

    def test_timeout(self):
        s = make_msg(timeout=0.3)
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommTimeout):
            s.query("NOTHING?")
        self.assertLess(time.monotonic() - t0, 0.7)

    def test_query_timeout_override(self):
        s = make_msg({"delay": 0.5}, {"MEAS?": "7"}, timeout=0.2)
        with self.assertRaises(ExceptionInstrCommTimeout):
            s.query("MEAS?")
        self.assertEqual(s.query("MEAS?", timeout=2.0), "7")
        self.assertEqual(s.settings()["timeout"], 0.2)

    def test_message_interrupted(self):
        # the message starts, then stops before END
        sim = SimDevice({"Q?": b"12345"}, request_term=b"\n", message=True,
                        chunk=2, chunk_delay=5.0)
        s = make(sim, tx_term="LF", timeout=0.3)
        with self.assertRaises(ExceptionInstrCommTimeout) as cm:
            s.query("Q?")
        self.assertTrue(cm.exception.received.startswith(b"12"))

    def test_stop_while_waiting(self):
        s = make_msg(timeout=None)
        threading.Timer(0.2, s.stop).start()
        t0 = time.monotonic()
        with self.assertRaises(ExceptionInstrCommAborted):
            s.query("NOTHING?")
        self.assertLess(time.monotonic() - t0, 0.6)

    def test_stop_during_transfer_sends_clear(self):
        sim = SimDevice({"CURV?": b"#510000" + b"x" * 10000 + b"\n"},
                        request_term=b"\n", message=True, chunk=100,
                        chunk_delay=0.01)
        s = make(sim, tx_term="LF", timeout=5.0, chunk_size=100)
        threading.Timer(0.2, s.stop).start()
        with self.assertRaises(ExceptionInstrCommAborted) as cm:
            s.query_block("CURV?")
        self.assertEqual(sim.clears, 1)
        self.assertGreater(len(cm.exception.received), 0)    # partial block

    def test_mav_wait(self):
        s = make_msg({"delay": 0.2}, {"Q?": "9"}, wait="MAV")
        self.assertEqual(s.query("Q?"), "9")
        self.assertGreater(s.sim.polls, 1)

    def test_srq_wait(self):
        s = make_msg({"delay": 0.2, "srq_on_mav": True}, {"Q?": "8"}, wait="SRQ")
        self.assertEqual(s.query("Q?"), "8")

    def test_wait_srq_public(self):
        s = make_msg({"srq_on_mav": True}, timeout=0.2)
        with self.assertRaises(ExceptionInstrCommTimeout):
            s.wait_srq()
        s.sim.inject(b"done\n", delay=0.1)
        stb = s.wait_srq(1.0)
        self.assertTrue(stb & STB_RQS and stb & STB_MAV)

    def test_control_functions(self):
        log = []
        s = make_msg(log=lambda d, b: log.append((d, b)))
        s.sim.inject(b"stale\n")
        time.sleep(0.01)
        self.assertEqual(s.read_stb() & STB_MAV, STB_MAV)
        s.clear()
        self.assertEqual(s.read_stb() & STB_MAV, 0)
        s.trigger()
        s.remote()
        self.assertEqual(s.sim.remote, "REMOTE")
        s.local()
        self.assertEqual((s.sim.clears, s.sim.triggers, s.sim.remote), (1, 1, "LOCAL"))
        self.assertIn(("CTRL", b"TRIGGER"), log)

    def test_block_definite(self):
        data = bytes(range(256)) * 4
        s = make_msg(responses={"CURV?": b":CURV " + ieee_block(data) + b"\n",
                                "N?": "1"})
        self.assertEqual(s.query_block("CURV?"), data)
        self.assertEqual(s.query("N?"), "1")          # the LF after the block was consumed

    def test_block_indefinite(self):
        s = make_msg(responses={"D?": b"#0ABC\x00\n"})
        self.assertEqual(s.query_block("D?"), b"ABC\x00")

    def test_block_on_stream(self):
        s = make(SimDevice({"D?": b"#13xyz\r\n", "N?": "2"}))
        self.assertEqual(s.query_block("D?"), b"xyz")
        self.assertEqual(s.query("N?"), "2")

    def test_block_missing(self):
        s = make_msg(responses={"D?": "-113,\"Undefined header\""})
        with self.assertRaises(ExceptionInstrCommProtocol):
            s.query_block("D?")

    def test_query_values(self):
        import struct
        s = make_msg(responses={
            "A?": "1.5,2.5,-3E-3",
            "F?": ieee_block(struct.pack(">3f", 1.0, 2.0, 3.0)) + b"\n",
            "H?": ieee_block(struct.pack("<2h", -1, 300)) + b"\n"})
        self.assertEqual(s.query_values("A?"), [1.5, 2.5, -0.003])
        self.assertEqual(s.query_values("F?", fmt="f", big_endian=True), [1.0, 2.0, 3.0])
        self.assertEqual(s.query_values("H?", fmt="h", container=tuple), (-1, 300))

    def test_ack_on_message(self):
        # an ACK byte as a separate message before the data message
        s = make_msg({"ack": ACK}, {"Q?": "5"}, ack=ACK, nak=NAK)
        self.assertEqual(s.query("Q?"), "5")

    def test_stale_message_flushed(self):
        s = make_msg(responses={"Q?": "fresh"})
        s.sim.inject(b"stale\n")
        time.sleep(0.01)
        self.assertEqual(s.query("Q?"), "fresh")

    def test_wait_mode_error(self):
        with self.assertRaises(ExceptionInstrComm):
            InstrComm("SIM", wait="POLL")


@unittest.skipUnless(HAVE_PYSERIAL, "pyserial not installed")
class TestPyserialLoop(unittest.TestCase):
    """Real pyserial transport; loop:// returns every sent byte."""

    def test_loop_query(self):
        with InstrComm("loop://", tx_term="LF", rx_term="LF", timeout=0.5) as s:
            self.assertEqual((s.transport, s.kind), ("SERIAL", "STREAM"))
            self.assertEqual(s.query("HELLO"), "HELLO")

    def test_loop_echo_char(self):
        # the loop echoes every character, so the CHAR echo check passes
        with InstrComm("loop://", echo="CHAR", timeout=0.2) as s:
            s.write("ABC")

    def test_loop_frame(self):
        fr = Frame(start=b"\x02", length="B", checksum="CRC16_MODBUS", end=b"\x03")
        with InstrComm("loop://", frame=fr, timeout=0.5) as s:
            self.assertEqual(s.query_frame(b"\x00\x01\x02"), b"\x00\x01\x02")

    def test_loop_block(self):
        # IEEE 488.2 functions work on a serial port too
        with InstrComm("loop://", tx_term="LF", rx_term="LF", timeout=0.5) as s:
            self.assertEqual(s.query_block("#13xyz"), b"xyz")
            self.assertEqual(s.query_values("1,2.5"), [1.0, 2.5])

    def test_loop_settings_on_open_port(self):
        with InstrComm("loop://", baudrate=9600) as s:
            s.configure(baudrate=19200, parity="E")
            self.assertEqual(s.instrument.baudrate, 19200)
            self.assertEqual(s.instrument.parity, "E")
        self.assertIsNone(s.instrument)

    def test_timeout_and_stop(self):
        with InstrComm("loop://", timeout=0.2) as s:
            with self.assertRaises(ExceptionInstrCommTimeout):
                s.read_line()
            threading.Timer(0.15, s.stop).start()
            t0 = time.monotonic()
            with self.assertRaises(ExceptionInstrCommAborted):
                s.read_line(timeout=None)
            self.assertLess(time.monotonic() - t0, 0.5)

    def test_write_timeout(self):
        # pyserial's loop:// simulates the transmission time of slow ports
        with InstrComm("loop://", baudrate=50, write_timeout=0.1) as s:
            with self.assertRaises(ExceptionInstrCommTimeout):
                s.write_bytes(b"x" * 100)

    def test_message_functions_refused(self):
        with InstrComm("loop://") as s:
            for func in (s.read_stb, s.clear, s.trigger, s.remote, s.local,
                         lambda: s.wait_srq(0.1)):
                with self.assertRaisesRegex(ExceptionInstrComm, "serial"):
                    func()

    def test_bad_port(self):
        for name in ("/dev/does_not_exist", "COM250", "nonsense://x"):
            with self.assertRaisesRegex(ExceptionInstrComm, "cannot open"):
                InstrComm(name).open()

    def test_tcp_socket_url(self):
        # LAN instrument with a raw socket, without VISA
        with tcp_instrument() as port:
            with InstrComm(f"socket://127.0.0.1:{port}", tx_term="LF") as s:
                check_tcp_instrument(self, s)


@contextlib.contextmanager
def tcp_instrument():
    """SCPI-like instrument on a local TCP port: *IDN? and a 1 MB block."""
    replies = {b"*IDN?\n": b"ACME,LAN,1,1\n", b"D?\n": ieee_block(TCP_DATA) + b"\n"}
    srv = socket.create_server(("127.0.0.1", 0))

    def serve():
        conn, _ = srv.accept()
        with conn, conn.makefile("rwb") as f:
            for line in f:
                f.write(replies.get(line, b""))
                f.flush()
    threading.Thread(target=serve, daemon=True).start()
    try:
        yield srv.getsockname()[1]
    finally:
        srv.close()


def check_tcp_instrument(test, s):
    """The long block must not be read byte by byte (it would time out)."""
    test.assertEqual(s.idn(), "ACME,LAN,1,1")
    test.assertEqual(s.query_block("D?"), TCP_DATA)
    with test.assertRaises(ExceptionInstrCommTimeout):
        s.query("NOTHING", timeout=0.2)
    test.assertEqual(s.idn(), "ACME,LAN,1,1")


class TestRealVisa(unittest.TestCase):
    """Installed VISA library (e.g. NI-VISA) with a local TCP server; skipped
    without the library. No instrument is needed."""

    def setUp(self):
        if visa_library() is None:
            self.skipTest("no VISA library")

    def test_visa_socket(self):
        with tcp_instrument() as port:
            with InstrComm(f"TCPIP0::127.0.0.1::{port}::SOCKET", tx_term="LF",
                           timeout=2.0) as s:
                self.assertEqual((s.transport, s.kind), ("VISA", "MESSAGE"))
                check_tcp_instrument(self, s)


class FakePyvisa:
    """Stands for the pyvisa package; only the backends in `good` open."""

    def __init__(self, good=()):
        self.good, self.tried = good, []

    def ResourceManager(self, backend):
        self.tried.append(backend)
        if backend not in self.good:
            raise OSError("no such library")
        return types.SimpleNamespace(visalib=types.SimpleNamespace(library_path=backend))


class TestTransport(unittest.TestCase):
    """Choice of the library by the address and the search for VISA."""

    def patched(self, good=(), ni=(), env=""):
        """Replace PyVISA by a fake; returns it."""
        fake = FakePyvisa(good)
        for p in (mock.patch.object(module, "pyvisa", fake),
                  mock.patch.object(module, "_RESOURCE_MANAGERS", {}),
                  mock.patch.object(module, "_ni_visa_files", lambda: list(ni)),
                  mock.patch.dict("os.environ", {"PYVISA_LIBRARY": env})):
            p.start()
            self.addCleanup(p.stop)
        return fake

    def test_transport_of(self):
        for address, expected in {
                "COM3": "SERIAL", " com12 ": "SERIAL", r"\\.\COM12": "SERIAL",
                "/dev/ttyUSB0": "SERIAL", "loop://": "SERIAL",
                "socket://192.168.1.5:5025": "SERIAL", "rfc2217://[::1]:3000": "SERIAL",
                "GPIB0::22::INSTR": "VISA", "gpib::5": "VISA", "ASRL3::INSTR": "VISA",
                "USB0::0x0957::0x0607::MY1::INSTR": "VISA",
                "TCPIP0::192.168.1.5::5025::SOCKET": "VISA",
                "DMM": "VISA", "COMPARATOR": "VISA",
                "SIM": "SIM", "sim": "SIM"}.items():
            self.assertEqual(transport_of(address), expected, address)
            self.assertEqual(InstrComm(address).transport, expected)
        self.assertIsNone(InstrComm().transport)

    @unittest.skipUnless(HAVE_PYSERIAL, "pyserial not installed")
    def test_serial_never_touches_visa(self):
        # the same with and without an installed VISA library
        for good in ((), ("@ivi",)):
            fake = self.patched(good)
            with InstrComm("loop://", tx_term="LF", timeout=0.5) as s:
                self.assertEqual(s.query("X"), "X")
            self.assertEqual(fake.tried, [])

    def test_visa_address_without_visa(self):
        self.patched()
        with self.assertRaisesRegex(ExceptionInstrComm, "GPIB0::5::INSTR.*NI-VISA is needed"):
            InstrComm("GPIB0::5::INSTR").open()
        with self.assertRaisesRegex(ExceptionInstrComm, "taken as a VISA alias"):
            InstrComm("CMO3").open()
        self.assertIsNone(visa_library())

    def test_library_search_order(self):
        fake = self.patched(good=("ni.dll",), ni=("ni.dll",))
        self.assertEqual(visa_library(), "ni.dll")
        self.assertEqual(fake.tried, ["@ivi", "ni.dll"])
        visa_library()                                  # found once, kept
        self.assertEqual(len(fake.tried), 2)
        fake = self.patched(good=("@ivi", "my.dll"), ni=("ni.dll",), env="my.dll")
        self.assertEqual(visa_library(), "my.dll")
        fake = self.patched(good=("@ivi",), ni=("ni.dll",))
        self.assertIsNone(visa_library("@py"))          # explicit: nothing else tried
        self.assertEqual(fake.tried, ["@py"])

    def test_missing_library_is_searched_again(self):
        fake = self.patched()
        self.assertIsNone(visa_library())
        fake.good = ("@ivi",)
        self.assertEqual(visa_library(), "@ivi")

    def test_list_devices(self):
        ports = [("COM3", "USB Serial", "VID")]
        res = [("ASRL3::INSTR", "COM3", "ASRL", "INSTR"),
               ("GPIB0::22::INSTR", "DMM", "GPIB", "INSTR")]
        self.patched(good=("@ivi",))
        with mock.patch.object(module, "list_ports", lambda: ports), \
                mock.patch.object(module, "list_resources", lambda **kw: res):
            self.assertEqual(list_devices(), [
                ("COM3", "SERIAL", "USB Serial"),
                ("GPIB0::22::INSTR", "VISA", "GPIB INSTR, alias DMM")])
            self.patched()                              # no VISA: serial ports only
            self.assertEqual(list_devices(), [("COM3", "SERIAL", "USB Serial")])


@unittest.skipUnless(HAVE_PYVISA_SIM, "pyvisa / pyvisa-sim not installed")
class TestPyvisaSim(unittest.TestCase):
    """Real PyVISA layer with the default pyvisa-sim instruments ("device 1":
    ?IDN -> LSG Serial #1234; ASRL1 expects CR LF, GPIB0::8 expects LF)."""

    def test_list_resources(self):
        names = [r[0] for r in list_resources(backend="@sim")]
        self.assertIn("GPIB0::8::INSTR", names)
        self.assertIn("ASRL1::INSTR", names)
        devices = {d[0]: d[1] for d in list_devices("@sim")}
        self.assertEqual(devices["GPIB0::8::INSTR"], "VISA")
        self.assertNotIn("ASRL1::INSTR", devices)

    def test_gpib_query(self):
        with InstrComm("GPIB0::8::INSTR", backend="@sim", tx_term="LF",
                       timeout=1.0) as s:
            self.assertEqual(s.kind, "MESSAGE")
            self.assertEqual(s.query("?IDN"), "LSG Serial #1234")
            s.write("!FREQ 123.00")
            self.assertEqual(s.read_line(), "OK")
            self.assertEqual(s.query("?FREQ"), "123.00")

    def test_serial_query(self):
        with InstrComm("ASRL1::INSTR", backend="@sim", tx_term="CRLF",
                       baudrate=9600, timeout=1.0) as s:
            self.assertEqual((s.transport, s.kind), ("VISA", "STREAM"))
            self.assertEqual(s.query("?IDN"), "LSG Serial #1234")
            s.configure(baudrate=19200)
            self.assertEqual(s.instrument.baud_rate, 19200)

    def test_timeout(self):
        with InstrComm("GPIB0::8::INSTR", backend="@sim", tx_term="LF",
                       timeout=0.3) as s:
            s.write("!CAL")
            self.assertEqual(s.read_line(), "OK")
            with self.assertRaises(ExceptionInstrCommTimeout):
                s.read_line()

    def test_bad_resource(self):
        with self.assertRaises(ExceptionInstrComm):
            InstrComm("GPIB0::30::INSTR", backend="@sim").open()


if __name__ == "__main__":
    unittest.main()
