# *****************************************************************************
# Command/response communication with instruments:
# serial ports (RS-232, RS-485, USB virtual COM ports) through pyserial, and
# GPIB, USB (USBTMC), LAN (VXI-11, HiSLIP) and raw sockets through PyVISA.
# *****************************************************************************
"""
pyinstrcomm.instrcomm - general command/response communication with instruments.

Overview
========
The module opens a connection to an instrument and runs one *transaction*
per call: send a command, optionally verify the device's echo, optionally
wait for an acknowledgement code (ACK/NAK), and read the response. Every
step is driven by settings, so a new instrument needs configuration, not
code. The commands are the same for all kinds of connections; the module
chooses the library (pyserial or PyVISA) by the address.

    from pyinstrcomm import InstrComm, Frame

    # serial device - pyserial, no VISA needed
    laser = InstrComm("COM3", baudrate=115200, tx_term="CR", rx_term="LF",
                      error_pattern=r"^E")
    laser.open()
    laser.write("FE1")                     # send, no data expected
    wl = laser.query("GL?")                # -> str
    laser.close()

    # device that echoes the command and confirms it with ACK/NAK bytes
    dev = InstrComm("COM5", echo="LINE", ack=b"\\x06", nak=b"\\x15")

    # binary frames: STX | length | payload | XOR | ETX
    fr = Frame(start=b"\\x02", length="B", checksum="XOR", end=b"\\x03")
    bdev = InstrComm("COM7", frame=fr, rx_term="NONE", tx_term="NONE")
    payload = bdev.query_frame(b"\\x10\\x01")

    # IEEE 488.2 / SCPI instrument on GPIB - PyVISA with NI-VISA
    with InstrComm("GPIB0::22::INSTR", tx_term="LF", timeout=2.0) as dmm:
        print(dmm.idn())                   # *IDN?
        dmm.write("TRIG:SOUR BUS")
        dmm.trigger()                      # GPIB Group Execute Trigger
        v = dmm.query_values("FETC?")      # [1.2345e-3, ...]
        raw = dmm.query_block("CURV?")     # IEEE 488.2 block #nLLLL... -> bytes

Address and transport
=====================
The address alone decides which library is used (``transport_of(address)``);
the presence of NI drivers never changes it, so a device behaves the same on
every computer:

==================================================  =========  ==============
Address                                             Transport  Library
==================================================  =========  ==============
``COM3``, ``\\\\.\\COM12``, ``/dev/ttyUSB0``            SERIAL     pyserial
pyserial URL: ``loop://``, ``socket://host:port``,  SERIAL     pyserial
``rfc2217://host:port``
``GPIB0::22::INSTR``, ``USB0::...::INSTR``,         VISA       PyVISA
``TCPIP0::...::INSTR``, every name with ``::``
any other name (an alias defined in NI MAX)         VISA       PyVISA
``SIM``                                             SIM        none
==================================================  =========  ==============

* pyserial and PyVISA are imported only when an address needs them. A
  computer without NI-VISA can use all serial devices; opening a VISA
  address there raises ``ExceptionInstrComm`` with the reason.
* A serial port can be forced through VISA by its VISA name,
  ``ASRL3::INSTR`` (= COM3). It is not needed normally.
* ``socket://192.168.1.5:5025`` reaches a LAN instrument with a raw SCPI
  socket without VISA (as a stream, see below).

Finding the VISA library
========================
With ``backend=""`` (default) the module tries, in this order: the library
named by the environment variable ``PYVISA_LIBRARY`` (if set), the library
PyVISA finds itself (``visa32.dll`` / ``visa64.dll``), and
``nivisa64.dll`` in the Windows system folder. The last one covers
computers where NI-VISA works but the shared ``visa32.dll`` is missing, so
that PyVISA alone reports no VISA. A library counts as found only when a
VISA session was really opened with it. ``visa_library()`` returns the
library that would be used, or None. ``backend`` may name a library file or
another PyVISA backend (``"@py"`` pyvisa-py, ``"@sim"`` pyvisa-sim); these
are never used automatically.

``"SIM"`` opens a simulated device (``SimDevice``) that needs neither
hardware nor any of the libraries; it is used by the unit tests.

Origin of the module
====================
InstrComm joins two older modules of the Experiment-Skeleton-System project,
``GenSerial`` (pyserial) and ``PVSerial`` (PyVISA). Settings and functions
keep their names, with these differences:

* ``port`` (GenSerial) and ``resource`` (PVSerial) are both ``address``.
* Exceptions are called ``ExceptionInstrComm...``.
* ``COM3`` always means pyserial (PVSerial opened it through VISA).
* ``list_devices()`` lists the devices of both libraries.

Two kinds of connections
========================
The module distinguishes how the end of a received message is recognised
(property ``kind``):

* **Stream** - serial ports and pyserial URLs (also ``ASRL`` through VISA).
  Bytes arrive one after another; the module itself looks for the
  terminators ``rx_term``. The number of waiting bytes is known, so reading
  is fully interruptible.
* **Message** - ``GPIB``, ``USB`` and ``TCPIP`` ``INSTR`` resources (and,
  with limits, ``TCPIP SOCKET``). The device marks the last byte of a
  message with END (the EOI line on GPIB, the EOM bit of USBTMC and
  VXI-11). The END is a line terminator here in addition to ``rx_term``,
  so ``rx_term="NONE"`` is fine for such instruments. VISA cannot interrupt
  a read once it is running, so the module waits for the beginning of the
  response in short slices and reads the rest of the message afterwards
  (see ``wait`` below). For ``TCPIP SOCKET`` the end of a TCP packet is not
  treated as END; ``rx_term`` is needed there.

The transaction
===============
``write(text)`` and ``query(text)`` (and the binary ``write_bytes``,
``query_bytes``, ``send_frame``, ``query_frame``) perform these steps;
every step except 2 can be switched off:

1. ``flush_before``: discard stale bytes in the input buffer.
2. Send the command (+ ``tx_term`` for text). ``char_delay`` inserts a pause
   between characters for slow devices. On message connections the END
   indicator is sent with the last byte (``send_end``, default True).
3. ``echo``: read the echo of the command and compare it with what was sent.
   ``"LINE"`` - the device returns the whole command line;
   ``"CHAR"`` - every character is echoed at once and the next character is
   sent only after its echo arrived (stream connections only; on message
   connections every character would become a separate message).
4. ``ack`` / ``nak`` (``ack_position="BEFORE"``): read the acknowledgement.
   NAK raises ``ExceptionInstrCommNak``; anything else raises
   ``ExceptionInstrCommProtocol``.
5. ``after_ack``: bytes sent by the computer after the ACK (e.g. ENQ 0x05
   in ACK/ENQ protocols, where the device answers only after ENQ).
6. Response: ``lines`` text lines up to ``rx_term`` (or END) / a byte
   block / a frame / an IEEE 488.2 block. Text lines are checked against
   ``error_pattern`` (and against ``nak`` when the acknowledgement comes
   after the data).
7. ``ack_position="AFTER"``: the acknowledgement follows the data
   (e.g. data lines followed by ``OK``).
8. ``command_delay``: pause before the device accepts the next command.

``write()`` performs steps 1-5 and 8 (no data are expected; an
acknowledgement is read wherever it is configured). Echo and ACK/NAK are
typical for serial devices; GPIB instruments normally use neither.

ACK / NAK patterns
==================
``ack`` and ``nak`` accept ``bytes``, ``str``, a compiled regular
expression, or a list of them.

* If every ACK and NAK pattern is ``bytes``, they are *byte codes*: they are
  matched at the very beginning of the received data, without a terminator
  (``b"\\x06"``, ``b"\\x15"``). Leading CR/LF bytes left over from an echo are
  skipped. After a NAK byte the module waits briefly (0.2 s) for an optional
  error text up to ``rx_term`` (``nak_detail=True``).
* Otherwise they are *line codes*: one line up to ``rx_term`` (or END) is
  read and compared - ``str``/``bytes`` for equality (after ``strip``), a
  regular expression with ``fullmatch``. Example:
  ``ack="OK", nak=re.compile("ERR.*")``.

Terminators
===========
``tx_term`` (one value) and ``rx_term`` (one value or a list) accept the
names ``"CR"``, ``"LF"``, ``"CRLF"``, ``"LFCR"``, ``"NONE"`` (case
insensitive), any other ``str`` taken literally (e.g. a prompt ``">"``), or
``bytes``. A received line ends at the earliest of the ``rx_term`` values
(the longest one wins at the same position) or at END on message
connections; the terminator is removed. With ``strip=True`` (default) white
space around the line is removed too, so ``rx_term="LF"`` handles CR LF
devices. Empty lines are skipped (``skip_empty=True``), which also absorbs
the second byte of a CR LF echo. On a stream connection with
``rx_term="NONE"`` a text response ends by ``inter_byte_timeout`` (a pause
in the data), which then must be set.

Timeouts
========
All in seconds, ``None`` = wait without limit (still interruptible while
waiting for the response to begin).

* ``timeout`` - waiting time for *each stage* (echo, acknowledgement, every
  response line, a byte block, a frame). Each stage gets its own time.
* ``echo_timeout`` - replaces ``timeout`` for the echo (``None`` = timeout).
* ``inter_byte_timeout`` - the largest pause between bytes inside one
  message. On a stream connection a longer pause ends the reading (with an
  error, or as the regular end where no terminator is defined). On a
  message connection it is the VISA timeout for the rest of a message that
  has already started (``None`` = ``timeout``).
* ``write_timeout`` - sending (blocked by hardware flow control or by a GPIB
  device that does not accept data). Default 1 s.

``ExceptionInstrCommTimeout.received`` carries the incomplete data.

Waiting for a response on message connections (``wait``)
========================================================
* ``"SLICED"`` (default) - the first byte of the response is read with a
  short VISA timeout (0.1 s) again and again until it arrives, the overall
  ``timeout`` expires or ``stop()`` is called. Reading one byte cannot lose
  data. The rest of the message is then read in chunks of ``chunk_size``
  bytes, each with the VISA timeout ``inter_byte_timeout`` (or
  ``timeout``). Works with every instrument.
* ``"MAV"`` - the status byte is polled (serial poll, every 50 ms) until
  the Message AVailable bit (bit 4, value 16, IEEE 488.2) is set; the
  message is read afterwards. Needs an IEEE 488.2 instrument; some older
  instruments do not set MAV.
* ``"SRQ"`` - waits for a Service Request (in 50 ms slices) and reads the
  status byte (which clears the request) before reading the message. The
  instrument must be told to request service when the response is ready,
  e.g. ``*SRE 16`` (SRQ on MAV) or ``*ESE 1; *SRE 32`` with ``*OPC``.

``stop()`` during the reading of a message that has already started (a
long binary block) sends Device Clear to the instrument (it discards its
output queue, so the rest of the message cannot spoil the next
transaction) and raises ``ExceptionInstrCommAborted``.

Interrupting long operations
============================
* ``stop()`` may be called from any thread (a GUI STOP button) at any
  time; it does not wait for the internal lock. It ends every call that
  started before it, as a whole: the call raises ``ExceptionInstrCommAborted``
  within about 0.1 s, including all its remaining steps (retries, further
  lines of ``read_lines``) and the calls of other threads that are still
  waiting for the lock. ``received`` of the exception holds the bytes
  received so far (the incomplete response, if any).
* ``stop()`` leaves nothing behind: a call made after it runs normally. A
  program that runs several calls in a row must therefore check its own
  stop request between them (a ``stop()`` made while no call is running
  has no effect).
* ``stop()`` does not close the connection and does not change the
  instrument (except Device Clear while a message is being transferred,
  see above); putting the instrument into a safe state is the job of the
  calling program.
* How it works: ``stop()`` increments a counter; each call remembers the
  counter when it starts (calls nested inside it share that value) and
  ends as soon as the counter differs.
* Ctrl+C (KeyboardInterrupt) discards the input buffer and is re-raised.
  A VISA call that is already running finishes first (at most one slice
  while waiting, one chunk while transferring).
* ``open()`` is not interruptible. The first search for the VISA library may
  take a moment.

IEEE 488.2 and GPIB functions
=============================
``read_stb()`` (serial poll), ``clear()`` (Device Clear, SDC on GPIB),
``trigger()`` (Group Execute Trigger), ``wait_srq(timeout)``, ``remote()``,
``local()`` (REN line / Go To Local), ``idn()``, ``query_block()``
(definite ``#nLLLL<data>`` and indefinite ``#0<data>`` blocks),
``query_values()`` (ASCII lists and binary blocks of numbers). The last
three work on serial ports as well. Status byte, Device Clear, trigger, SRQ
and remote/local do not exist on a serial line; with pyserial they raise
``ExceptionInstrComm``.

Errors
======
All errors raise subclasses of ``ExceptionInstrComm``; the message contains
the command and the reason, ``.command`` and ``.received`` carry the raw
data, ``.status`` the VISA status code of a VISA error (None for pyserial
and protocol errors). After
any error inside a transaction the input buffer is discarded.

``retries`` (default 0) repeats a transaction after a wrong echo, NAK,
unexpected acknowledgement, timeout or frame error. It is off by default
because repeating a command (moving a motor, starting a scan) need not be
safe; switch it on only for devices where it is harmless.

Decisions (approved by Andrea, 2026-10-23 and 2026-12-16)
==========================================================
* One module for serial ports and VISA; the transport is chosen by the
  address, not by the presence of NI drivers (2026-12-16).
* Configuration by keyword arguments (or a dict loaded from a settings
  file: ``InstrComm(**settings)``), no text configuration commands.
* Exceptions only (no text error mode).
* Device profiles belong to the application, the module stays general.
* No background reader thread: devices that send data on their own are read
  with ``read_line()`` in a loop of the application.
* No byte stuffing (DLE/SLIP) in frames.
* ``wait="SLICED"`` by default, ``MAV`` and ``SRQ`` optional.
* pyvisa-py and pyvisa-sim only when asked for by ``backend``.
* ``query_values()`` returns a list; NumPy only through ``container``.
* No VISA lock by default (``lock=True`` opens with an exclusive lock).
* No control of the whole GPIB interface (IFC, ``GPIB0::INTFC``), only
  single instruments.

Sources: pyserial API documentation (https://pyserial.readthedocs.io),
PyVISA documentation (https://pyvisa.readthedocs.io), NI-VISA
attribute reference (VI_ATTR_ASRL_AVAIL_NUM, VI_ATTR_TERMCHAR_EN,
VI_ATTR_SEND_END_EN, viRead status codes), IEEE 488.2 (status byte, MAV
bit 4, RQS bit 6, arbitrary block response data), CRC parameters from the
"Catalogue of parametrised CRC algorithms"
(https://reveng.sourceforge.io/crc-catalogue/).
"""

import functools
import os
import re
import struct
import sys
import threading
import time
import zlib

#> Both libraries are imported lazily, when an address needs them: serial
#> devices work without PyVISA/NI-VISA, GPIB instruments without pyserial,
#> the simulator without both. pyserial is the package `serial`.
pyserial = None
pyvisa = None

#> Longest time spent in one blocking call while waiting on a stream
#> connection or polling the status byte; it bounds the reaction time to
#> stop() and the resolution of all timeouts.
_SLICE = 0.05

#> VISA timeout of the one-byte probe read on message connections
#> (wait="SLICED"). NI-488.2 rounds timeouts up to its fixed steps
#> (..., 30 ms, 100 ms, 300 ms, ...); 0.1 s is one of them.
_MSG_SLICE = 0.1

#> How long to wait for an optional error text after a NAK byte code.
_NAK_DETAIL_WAIT = 0.2

#> IEEE 488.2 status byte bits
STB_MAV = 0x10          #> Message AVailable (bit 4)
STB_ESB = 0x20          #> Event Status Bit (bit 5)
STB_RQS = 0x40          #> ReQuest Service / Master Summary Status (bit 6)


# *****************************************************************************
# Calls that stop() can end
# *****************************************************************************
def _stoppable(method):
    """Decorator of the methods that start a call stop() can end. The
    outermost such method of a thread remembers the stop counter; methods
    called inside it (query_values -> query) share that value, so stop()
    ends the whole outer call."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        calls = self._calls
        depth = getattr(calls, "depth", 0)
        if depth == 0:
            calls.gen = self._stop_gen
        calls.depth = depth + 1
        try:
            return method(self, *args, **kwargs)
        finally:
            calls.depth = depth
            if depth == 0:
                del calls.gen
    return wrapper


# *****************************************************************************
# Exceptions
# *****************************************************************************
class ExceptionInstrComm(Exception):
    """Base class of all errors of this module (configuration, port, protocol).

    `command` is the sent command (str or bytes, None outside transactions),
    `received` the raw bytes received in the failing stage (may be b""),
    `status` the VISA status code of a VISA error (int, else None)."""

    def __init__(self, message: str, command=None, received: bytes = b"",
                 status: int = None):
        super().__init__(message)
        self.command = command
        self.received = bytes(received)
        self.status = status


class ExceptionInstrCommTimeout(ExceptionInstrComm):
    """No complete reply within `timeout` (or a pause longer than
    `inter_byte_timeout`). `received` holds the incomplete data."""


class ExceptionInstrCommEcho(ExceptionInstrComm):
    """The echo returned by the device differs from the sent command."""


class ExceptionInstrCommNak(ExceptionInstrComm):
    """The device answered with a NAK pattern. `detail` is the optional error
    text sent after it (str, may be empty)."""

    def __init__(self, message, command=None, received=b"", detail=""):
        super().__init__(message, command, received)
        self.detail = detail


class ExceptionInstrCommProtocol(ExceptionInstrComm):
    """An acknowledgement was expected but neither ACK nor NAK arrived, or an
    IEEE 488.2 block is malformed."""


class ExceptionInstrCommDevice(ExceptionInstrComm):
    """A response line matched `error_pattern` (the device reported an error).
    `line` is the decoded line."""

    def __init__(self, message, command=None, received=b"", line=""):
        super().__init__(message, command, received)
        self.line = line


class ExceptionInstrCommFrame(ExceptionInstrComm):
    """A binary frame is invalid (checksum, length, end bytes)."""


class ExceptionInstrCommAborted(ExceptionInstrComm):
    """The call was ended by stop(). `received` holds the bytes received so
    far (the incomplete response, if any)."""


class _FinderError(Exception):
    """Internal: a finder found invalid data. `consumed` bytes are dropped
    from the receive buffer, then `cls` is raised with `message`."""

    def __init__(self, message, consumed, cls=ExceptionInstrCommProtocol):
        super().__init__(message)
        self.consumed = consumed
        self.cls = cls


# *****************************************************************************
# Helpers
# *****************************************************************************
#> Named terminators (case insensitive)
_TERMS = {"CR": b"\r", "LF": b"\n", "CRLF": b"\r\n", "LFCR": b"\n\r",
          "NONE": b""}

_ECHO_MODES = ("OFF", "LINE", "CHAR")
_ECHO_COMPARE = ("EXACT", "STRIP", "NOCASE")
_ACK_POSITIONS = ("BEFORE", "AFTER")
_WAIT_MODES = ("SLICED", "MAV", "SRQ")
_PARITIES = ("N", "E", "O", "M", "S")
_STOPBITS = (1, 1.5, 2)
_BYTESIZES = (5, 6, 7, 8)


def _term(value, what: str) -> bytes:
    """Convert one terminator (name or bytes) to bytes."""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, str):
        key = value.strip().upper()
        if key in _TERMS:
            return _TERMS[key]
        #> any other text is the terminator itself, e.g. ">" or "\r\n"
        return value.encode("latin-1")
    raise ExceptionInstrComm(f"{what}: invalid terminator {value!r} "
                             f"(use {', '.join(_TERMS)}, a str or bytes)")


def _terms(value, what: str) -> list:
    """Convert one terminator or a list of them to a list of non-empty bytes
    (empty list = no terminator)."""
    values = value if isinstance(value, (list, tuple)) else [value]
    out = [_term(v, what) for v in values]
    return [t for t in out if t]


def _upper_choice(value, choices, what: str) -> str:
    """Return the upper-case form of `value` if it is one of `choices`."""
    key = str(value).strip().upper()
    if key not in choices:
        raise ExceptionInstrComm(f"{what}: invalid value {value!r} "
                                 f"(use {', '.join(choices)})")
    return key


def _seconds(value, what: str, allow_none=True):
    """Check a time in seconds (non-negative number or None)."""
    if value is None and allow_none:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ExceptionInstrComm(f"{what}: {value!r} is not a number of seconds")
    if value < 0:
        raise ExceptionInstrComm(f"{what}: must not be negative")
    return value


def transport_of(address: str) -> str:
    """Return how `address` is opened: "SERIAL" (pyserial), "VISA" (PyVISA)
    or "SIM". Only the form of the address matters, not installed drivers:

    "COM3", "\\\\.\\COM12", "/dev/...", pyserial URLs "xxx://..."   SERIAL
    names with "::" (GPIB0::22::INSTR, ASRL3::INSTR, ...)        VISA
    any other name (alias defined in NI MAX)                     VISA"""
    s = str(address).strip()
    if s.upper() == "SIM":
        return "SIM"
    if "::" in s and "://" not in s:
        return "VISA"
    if re.fullmatch(r"(?i)COM\d+", s) or "://" in s \
            or s.startswith(("/dev/", "\\\\.\\")):
        return "SERIAL"
    return "VISA"


def hexdump(data: bytes) -> str:
    """Return `data` as space separated hex bytes, e.g. "02 41 03"."""
    return " ".join(f"{b:02X}" for b in data)


def _show(data: bytes) -> str:
    """Readable form of raw bytes for messages: repr text + hex (long data
    are shortened)."""
    data = bytes(data)
    if len(data) > 64:
        return f"{data[:64]!r}... ({len(data)} bytes) [{hexdump(data[:64])} ...]"
    return f"{data!r} [{hexdump(data)}]"


def print_log(direction: str, data: bytes):
    """Ready-made `log` callback: prints time, direction, text and hex.

    Directions: "TX" sent, "RX" received and used, "DROP" received and
    discarded (stale input, rest of a broken reply), "CTRL" a control
    operation without data bytes (serial poll, clear, trigger, REN), its
    name given as ASCII bytes."""
    t = time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
    print(f"{t} {direction:<4} {_show(data)}")


def _import_pyserial():
    """Import pyserial on first use."""
    global pyserial
    if pyserial is None:
        try:
            import serial as _pyserial
            import serial.tools.list_ports          # noqa: F401
        except ImportError:
            raise ExceptionInstrComm("pyserial is not installed (pip install pyserial)")
        pyserial = _pyserial
    return pyserial


def _import_pyvisa():
    """Import PyVISA on first use."""
    global pyvisa
    if pyvisa is None:
        try:
            import pyvisa as _pyvisa
        except ImportError:
            raise ExceptionInstrComm("PyVISA is not installed (pip install pyvisa); "
                                     "it also needs a VISA library, e.g. NI-VISA")
        pyvisa = _pyvisa
    return pyvisa


#> One ResourceManager per backend; opening one is slow and it can be shared.
#> Only successes are kept, a missing library is searched again next time.
_RESOURCE_MANAGERS = {}


def _ni_visa_files() -> list:
    """Existing NI-VISA library files that PyVISA does not look for.

    The 64 bit NI-VISA installs nivisa64.dll besides the shared visa32.dll /
    visa64.dll; PyVISA searches only for the shared names. (The 32 bit
    NI-VISA is visa32.dll itself.)"""
    if sys.platform != "win32" or struct.calcsize("P") != 8:
        return []
    path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                        "nivisa64.dll")
    return [path] if os.path.isfile(path) else []


def _resource_manager(backend: str = ""):
    """Return the shared ResourceManager of `backend`; "" searches for the
    VISA library (see "Finding the VISA library" in the module docstring)."""
    _import_pyvisa()
    if backend in _RESOURCE_MANAGERS:
        return _RESOURCE_MANAGERS[backend]
    if backend:
        candidates = [backend]
    else:
        #> "@ivi" = only a real VISA library; plain "" would silently take
        #> pyvisa-py when it is installed
        candidates = [os.environ.get("PYVISA_LIBRARY", ""), "@ivi"] + _ni_visa_files()
    reasons = []
    for c in filter(None, candidates):
        try:
            #> opens a VISA session, so a broken library is not accepted
            _RESOURCE_MANAGERS[backend] = pyvisa.ResourceManager(c)
            return _RESOURCE_MANAGERS[backend]
        except Exception as e:
            reasons.append(f"{c}: {str(e).strip() or type(e).__name__}")
    raise ExceptionInstrComm("cannot load the VISA library (NI-VISA is needed for GPIB, "
                             "USB and TCPIP instruments, not for serial ports): "
                             + "; ".join(reasons))


def visa_library(backend: str = ""):
    """Return the path of the VISA library that is used for VISA addresses,
    or None when there is none (PyVISA or NI-VISA is not installed)."""
    try:
        return str(_resource_manager(backend).visalib.library_path)
    except ExceptionInstrComm:
        return None


def list_ports() -> list:
    """Return the serial ports known to pyserial as a list of tuples
    (device, description, hwid), e.g.
    ("COM3", "USB Serial Port", "USB VID:PID=0403:6001 ...")."""
    _import_pyserial()
    return [(p.device, p.description, p.hwid)
            for p in pyserial.tools.list_ports.comports()]


def list_resources(query: str = "?*", backend: str = "") -> list:
    """Return the available VISA resources as a list of tuples
    (resource name, alias or "", interface type, resource class), e.g.
    ("GPIB0::22::INSTR", "DMM", "GPIB", "INSTR").

    `query` is a VISA search expression: "?*" everything (default),
    "?*::INSTR" instruments only, "ASRL?*" serial ports, "GPIB?*" GPIB.
    A GPIB instrument appears only when it is switched on and NI MAX (or
    the VISA library) has found it; the interface itself is GPIB0::INTFC."""
    rm = _resource_manager(backend)
    try:
        info = rm.list_resources_info(query)
    except Exception as e:
        if "VI_ERROR_RSRC_NFOUND" in str(e):
            return []
        raise ExceptionInstrComm(f"list_resources: {e}")
    out = []
    for name, ri in info.items():
        itype = getattr(ri.interface_type, "name", str(ri.interface_type)).upper()
        out.append((name, ri.alias or "", itype, ri.resource_class or ""))
    return out


def list_devices(backend: str = "") -> list:
    """Return everything that can be opened as a list of tuples
    (address, transport, description): serial ports from pyserial, then the
    VISA resources except serial ports (ASRL), which are already listed.

    Works without pyserial or without VISA; the missing part is left out
    (see visa_library())."""
    out = []
    try:
        out += [(dev, "SERIAL", desc) for dev, desc, _hwid in list_ports()]
    except ExceptionInstrComm:
        pass
    if visa_library(backend) is not None:
        for name, alias, itype, rclass in list_resources(backend=backend):
            if itype != "ASRL":
                out.append((name, "VISA", f"{itype} {rclass}"
                            + (f", alias {alias}" if alias else "")))
    return out


# *****************************************************************************
# Checksums
# *****************************************************************************
def sum8(data: bytes) -> int:
    """Sum of all bytes modulo 256."""
    return sum(data) & 0xFF


def lrc8(data: bytes) -> int:
    """Two's complement of sum8 (Modbus ASCII LRC): sum8(data) + lrc8 = 0."""
    return (-sum(data)) & 0xFF


def xor8(data: bytes) -> int:
    """XOR of all bytes."""
    x = 0
    for b in data:
        x ^= b
    return x


def crc16_modbus(data: bytes) -> int:
    """CRC-16/MODBUS: poly 0x8005 reflected (0xA001), init 0xFFFF, no final
    XOR. Check value of b"123456789" is 0x4B37. Modbus RTU sends it low byte
    first (format "<H")."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def crc16_ccitt(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (IBM-3740): poly 0x1021, init 0xFFFF, not reflected,
    no final XOR. Check value of b"123456789" is 0x29B1."""
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def crc32(data: bytes) -> int:
    """CRC-32 (ISO-HDLC, as zlib/Ethernet). Check value 0xCBF43926."""
    return zlib.crc32(data) & 0xFFFFFFFF


#> name: (function, default struct format of the checksum field)
_CHECKSUMS = {"SUM8": (sum8, "B"), "LRC8": (lrc8, "B"), "XOR": (xor8, "B"),
              "CRC16_MODBUS": (crc16_modbus, "<H"),
              "CRC16_CCITT": (crc16_ccitt, ">H"),
              "CRC32": (crc32, "<I")}


# *****************************************************************************
# Binary frame
# *****************************************************************************
class Frame:
    """Layout of a binary frame:  start | length | payload | checksum | end.

    Every part is optional, but the end of the payload must be detectable:
    by the `length` field, by a fixed `size`, or by the `end` bytes.

    start        bytes at the beginning (b"\\x02", b"\\xAA\\x55"); received
                 bytes before them are skipped (resynchronisation).
    length       struct format of the length field ("B", "<H", ">H", "<I",
                 ">I"), None = no length field.
    length_includes  parts counted in the length value, any of "start",
                 "length", "payload", "checksum", "end" (default payload).
    size         fixed payload size in bytes (when there is no length field).
    checksum     "SUM8", "LRC8", "XOR", "CRC16_MODBUS", "CRC16_CCITT",
                 "CRC32", a function bytes -> int, or None.
    checksum_format  struct format of the checksum field (default from the
                 table: B, B, B, <H, >H, <I); required for a custom function.
    checksum_includes  parts covered by the checksum, any of "start",
                 "length", "payload" (default length + payload).
    end          bytes at the end (b"\\x03"). Without a length field the
                 frame ends at the first occurrence of `end` after the
                 header, so payload and checksum must not contain it (no
                 byte stuffing in this version).
    max_length   upper limit of the payload size; a larger length value is
                 treated as garbage (default 65536).
    """

    _PARTS = ("start", "length", "payload", "checksum", "end")

    def __init__(self, start: bytes = b"", length: str = None,
                 length_includes=("payload",), size: int = None,
                 checksum=None, checksum_format: str = None,
                 checksum_includes=("length", "payload"), end: bytes = b"",
                 max_length: int = 65536):
        self.start = bytes(start)
        self.end = bytes(end)
        self.max_length = int(max_length)
        #> length field
        self.length = length
        self._lsize = struct.calcsize(length) if length else 0
        bad = set(length_includes) - set(self._PARTS)
        if bad:
            raise ExceptionInstrComm(f"Frame: unknown parts in length_includes: {bad}")
        self.length_includes = tuple(length_includes)
        #> fixed payload size
        self.size = None if size is None else int(size)
        #> checksum
        if checksum is None:
            self._cfunc, self.checksum_format = None, None
        elif callable(checksum):
            if not checksum_format:
                raise ExceptionInstrComm("Frame: a custom checksum function needs checksum_format")
            self._cfunc, self.checksum_format = checksum, checksum_format
        else:
            name = _upper_choice(checksum, tuple(_CHECKSUMS), "Frame checksum")
            self._cfunc, fmt = _CHECKSUMS[name]
            self.checksum_format = checksum_format or fmt
        self.checksum = checksum
        self._csize = struct.calcsize(self.checksum_format) if self._cfunc else 0
        bad = set(checksum_includes) - {"start", "length", "payload"}
        if bad:
            raise ExceptionInstrComm(f"Frame: unknown parts in checksum_includes: {bad}")
        self.checksum_includes = tuple(checksum_includes)
        if not self.length and self.size is None and not self.end:
            raise ExceptionInstrComm("Frame: the payload end is undefined "
                                     "(set length, size or end)")

    # -------------------------------------------------------------------------
    def _length_value(self, n_payload: int) -> int:
        """Value of the length field for a payload of `n_payload` bytes."""
        sizes = {"start": len(self.start), "length": self._lsize,
                 "payload": n_payload, "checksum": self._csize,
                 "end": len(self.end)}
        return sum(sizes[p] for p in self.length_includes)

    def _fixed_in_length(self) -> int:
        """Part of the length value that does not depend on the payload."""
        return self._length_value(0)

    def _checksum_bytes(self, start: bytes, lfield: bytes, payload: bytes) -> bytes:
        """Packed checksum over the configured parts."""
        parts = {"start": start, "length": lfield, "payload": payload}
        covered = b"".join(parts[p] for p in ("start", "length", "payload")
                           if p in self.checksum_includes)
        mask = (1 << (8 * self._csize)) - 1
        return struct.pack(self.checksum_format, self._cfunc(covered) & mask)

    # -------------------------------------------------------------------------
    def build(self, payload: bytes) -> bytes:
        """Return the complete frame for `payload`."""
        payload = bytes(payload)
        if self.size is not None and not self.length and len(payload) != self.size:
            raise ExceptionInstrComm(f"Frame: payload must have {self.size} bytes, "
                                     f"got {len(payload)}")
        lfield = struct.pack(self.length, self._length_value(len(payload))) if self.length else b""
        csum = self._checksum_bytes(self.start, lfield, payload) if self._cfunc else b""
        return self.start + lfield + payload + csum + self.end

    def find(self, buf) -> tuple | None:
        """Look for a complete frame in the receive buffer `buf`.

        Returns (payload, consumed) where `consumed` counts all bytes up to
        the end of the frame (including skipped garbage before `start`), or
        None when more data are needed. Raises _FinderError for an invalid
        frame."""
        if self.start:
            i0 = bytes(buf).find(self.start)
            if i0 < 0:
                return None
        else:
            i0 = 0
        pos = i0 + len(self.start)
        lfield = b""
        if self.length:
            if len(buf) < pos + self._lsize:
                return None
            lfield = bytes(buf[pos:pos + self._lsize])
            value = struct.unpack(self.length, lfield)[0]
            n = value - self._fixed_in_length()
            pos += self._lsize
            if n < 0 or n > self.max_length:
                raise _FinderError(f"invalid frame length {value}", pos,
                                   ExceptionInstrCommFrame)
        elif self.size is not None:
            n = self.size
        else:
            j = bytes(buf).find(self.end, pos)
            if j < 0:
                return None
            n = j - pos - self._csize
            if n < 0:
                raise _FinderError("frame shorter than its checksum", j + len(self.end),
                                   ExceptionInstrCommFrame)
        total = pos + n + self._csize + len(self.end)
        if len(buf) < total:
            return None
        payload = bytes(buf[pos:pos + n])
        if self._cfunc:
            got = bytes(buf[pos + n:pos + n + self._csize])
            want = self._checksum_bytes(self.start, lfield, payload)
            if got != want:
                raise _FinderError(f"checksum error (received {hexdump(got)}, "
                                   f"computed {hexdump(want)})", total,
                                   ExceptionInstrCommFrame)
        if self.end and bytes(buf[total - len(self.end):total]) != self.end:
            raise _FinderError(f"frame end {hexdump(buf[total - len(self.end):total])} "
                               f"instead of {hexdump(self.end)}", total,
                               ExceptionInstrCommFrame)
        return payload, total

    def parse(self, data: bytes) -> bytes:
        """Return the payload of one complete frame `data` (for tests and
        offline decoding). Raises ExceptionInstrCommFrame when invalid."""
        try:
            hit = self.find(data)
        except _FinderError as e:
            raise ExceptionInstrCommFrame(str(e), received=data)
        if hit is None:
            raise ExceptionInstrCommFrame("incomplete frame", received=data)
        return hit[0]


# *****************************************************************************
# IEEE 488.2 arbitrary block
# *****************************************************************************
def ieee_block(data: bytes) -> bytes:
    """Return `data` as an IEEE 488.2 definite length block #nLLLL<data>
    (e.g. for sending a waveform: write_bytes(b"DATA " + ieee_block(d)))."""
    data = bytes(data)
    digits = str(len(data)).encode("ascii")
    if len(digits) > 9:
        raise ExceptionInstrComm("ieee_block: data longer than 999999999 bytes")
    return b"#" + str(len(digits)).encode("ascii") + digits + data


# *****************************************************************************
# ACK/NAK patterns
# *****************************************************************************
class _Codes:
    """Normalised list of ACK or NAK patterns (bytes, str, regex)."""

    def __init__(self, value, what: str):
        if value is None:
            items = []
        elif isinstance(value, (list, tuple)):
            items = list(value)
        else:
            items = [value]
        for item in items:
            if not isinstance(item, (bytes, bytearray, str, re.Pattern)):
                raise ExceptionInstrComm(f"{what}: {item!r} is not bytes, str or regex")
            if isinstance(item, (bytes, bytearray, str)) and len(item) == 0:
                raise ExceptionInstrComm(f"{what}: empty pattern")
        self.items = [bytes(i) if isinstance(i, bytearray) else i for i in items]

    def __bool__(self):
        return bool(self.items)

    def all_bytes(self) -> bool:
        return all(isinstance(i, bytes) for i in self.items)

    def match_line(self, raw: bytes, text: str) -> bool:
        """Compare one received line (stripped bytes and decoded text)."""
        for item in self.items:
            if isinstance(item, bytes) and raw == item:
                return True
            if isinstance(item, str) and text == item:
                return True
            if isinstance(item, re.Pattern):
                target = raw if isinstance(item.pattern, bytes) else text
                if item.fullmatch(target):
                    return True
        return False


# *****************************************************************************
# Port interface
# *****************************************************************************
# InstrComm talks to a "port" object with this small interface. _SerialPort
# implements it with pyserial, _VisaPort with a PyVISA resource, SimDevice
# simulates it. The transaction engine does not know which one it uses.
#
#   kind            "STREAM" (serial) or "MESSAGE" (GPIB, USB, TCPIP)
#   record_end      True: END of a message ends a line (INSTR resources)
#   is_open         bool
#   available()     number of bytes that can be read at once (STREAM; 0
#                   when unknown)
#   read(count, timeout) -> (data, end)
#                   wait at most `timeout` seconds (None = no limit) for
#                   data, return up to `count` bytes; `end` is True when the
#                   last returned byte carried END. b"" = nothing arrived.
#   write(data, timeout)   send the bytes, waiting at most `timeout` seconds
#   drain()         wait until everything written has left the computer
#   discard(), close()
#   apply(settings) set the serial line parameters (dict of _SERIAL_KEYS)
#   read_stb(), clear(), trigger(), wait_srq(timeout) -> bool, ren(mode)
# -----------------------------------------------------------------------------
class _SerialPort:
    """Adapter of an open pyserial port to the port interface above."""

    kind = "STREAM"
    record_end = False
    interface = "SERIAL"
    resource_class = ""

    #> Bytes requested at once from a socket:// connection
    _SOCKET_CHUNK = 65536

    def __init__(self, address: str, settings: dict, write_timeout):
        """Open `address` (port name or pyserial URL) with the serial line
        `settings`; errors of pyserial pass through."""
        kw = dict(settings, timeout=_SLICE, write_timeout=write_timeout)
        if "://" in address:
            self.inst = pyserial.serial_for_url(address, **kw)
        else:
            self.inst = pyserial.Serial(port=address, **kw)
        #> in_waiting of socket:// is only 0/1 ("something has arrived"), so
        #> reading that many bytes would transfer long replies byte by byte
        self._socket = address.lower().startswith("socket://")

    @property
    def is_open(self) -> bool:
        return self.inst is not None and bool(self.inst.is_open)

    def available(self) -> int:
        n = int(self.inst.in_waiting)
        return self._SOCKET_CHUNK if n and self._socket else n

    def read(self, count: int, timeout):
        if self._socket and self.inst.in_waiting:
            timeout = 0                   #> take what has arrived, do not wait
        #> assigning a timeout reconfigures the port, do it only when needed
        if self.inst.timeout != timeout:
            self.inst.timeout = timeout
        return bytes(self.inst.read(int(count))), False

    def write(self, data: bytes, timeout=None):
        if self.inst.write_timeout != timeout:
            self.inst.write_timeout = timeout
        self.inst.write(bytes(data))

    def drain(self):
        self.inst.flush()

    def discard(self):
        self.inst.reset_input_buffer()

    def apply(self, settings: dict):
        for key, value in settings.items():
            setattr(self.inst, key, value)

    def _unsupported(self, *args):
        raise ExceptionInstrComm("status byte, Device Clear, trigger, SRQ and "
                                 "remote/local control do not exist on a serial "
                                 "port (message instruments: GPIB, USB, TCPIP)")

    read_stb = clear = trigger = wait_srq = ren = _unsupported

    def close(self):
        if self.inst is not None:
            try:
                self.inst.close()
            finally:
                self.inst = None


class _VisaPort:
    """Adapter of an open PyVISA resource to the port interface above."""

    def __init__(self, inst, name: str):
        self.inst = inst
        self.name = name
        self._lib = inst.visalib
        self._session = inst.session
        self._tmo = object()                #> last VISA timeout set (cache)
        self._srq_enabled = False
        c = pyvisa.constants
        itype = inst.interface_type
        rclass = str(getattr(inst, "resource_class", "") or "").upper()
        self.interface = getattr(itype, "name", str(itype)).upper()
        self.resource_class = rclass
        if itype == c.InterfaceType.asrl:
            self.kind = "STREAM"
            self.record_end = False
        else:
            self.kind = "MESSAGE"
            #> END is meaningful for INSTR resources (EOI, USBTMC EOM, VXI-11)
            self.record_end = rclass == "INSTR"
            if rclass == "SOCKET":
                #> by default viRead on a socket waits for the full byte count
                #> and loses the data on a timeout; with this attribute off it
                #> returns as soon as no more bytes are waiting
                inst.set_visa_attribute(c.ResourceAttribute.suppress_end_enabled, False)
        #> the module looks for terminators itself: VISA termination
        #> characters off (pyvisa sets VI_ATTR_TERMCHAR_EN false for None)
        inst.read_termination = None
        inst.write_termination = None
        if self.kind == "STREAM":
            #> a serial read ends only by the byte count or the timeout
            inst.end_input = c.SerialTermination.none
            inst.end_output = c.SerialTermination.none

    @property
    def is_open(self) -> bool:
        return self.inst is not None

    def _set_timeout(self, seconds):
        """Set the VISA timeout (None = infinite); cached to save calls."""
        if seconds != self._tmo:
            self.inst.timeout = None if seconds is None else max(1, int(round(seconds * 1000)))
            self._tmo = seconds

    def available(self) -> int:
        if self.kind == "STREAM":
            return int(self.inst.bytes_in_buffer)
        return 0

    def read(self, count: int, timeout):
        """viRead of up to `count` bytes; a timeout without data gives b""."""
        c = pyvisa.constants
        self._set_timeout(timeout)
        try:
            #> "more data may follow" is a normal result here, not a warning
            with self._lib.ignore_warning(self._session,
                                          c.StatusCode.success_max_count_read):
                data, status = self._lib.read(self._session, int(count))
        except pyvisa.errors.VisaIOError as e:
            if e.error_code == c.StatusCode.error_timeout:
                return b"", False
            raise
        #> VI_SUCCESS = END received (or termchar, disabled here),
        #> VI_SUCCESS_MAX_CNT = more data may follow
        end = status != c.StatusCode.success_max_count_read
        if self.kind == "STREAM":
            end = False
        return bytes(data), end

    def write(self, data: bytes, timeout=None):
        self._set_timeout(timeout)
        self.inst.write_raw(bytes(data))

    def drain(self):
        """Nothing to do: viWrite returns when the data have been sent."""

    def apply(self, settings: dict):
        """Set the serial line parameters (ASRL); no effect on other types."""
        if self.kind != "STREAM":
            return
        c = pyvisa.constants
        inst = self.inst
        inst.baud_rate = settings["baudrate"]
        inst.data_bits = settings["bytesize"]
        inst.parity = {"N": c.Parity.none, "E": c.Parity.even, "O": c.Parity.odd,
                       "M": c.Parity.mark, "S": c.Parity.space}[settings["parity"]]
        inst.stop_bits = {1: c.StopBits.one, 1.5: c.StopBits.one_and_a_half,
                          2: c.StopBits.two}[settings["stopbits"]]
        #> VISA flow control is a bit mask (VI_ASRL_FLOW_*); 0 = none
        flow = 0
        if settings["xonxoff"]:
            flow |= c.ControlFlow.xon_xoff
        if settings["rtscts"]:
            flow |= c.ControlFlow.rts_cts
        if settings["dsrdtr"]:
            flow |= c.ControlFlow.dtr_dsr
        inst.set_visa_attribute(c.ResourceAttribute.asrl_flow_control, int(flow))

    def discard(self):
        """Discard the VISA input buffer (where the interface has one)."""
        c = pyvisa.constants
        try:
            self._lib.flush(self._session, c.BufferOperation.discard_read_buffer_no_io)
        except Exception:
            pass

    def read_stb(self) -> int:
        return int(self.inst.read_stb())

    def clear(self):
        self.inst.clear()

    def trigger(self):
        self.inst.assert_trigger()

    def wait_srq(self, timeout) -> bool:
        """Wait at most `timeout` seconds for a Service Request event."""
        c = pyvisa.constants
        if not self._srq_enabled:
            self.inst.enable_event(c.EventType.service_request, c.EventMechanism.queue)
            self._srq_enabled = True
        ms = None if timeout is None else max(1, int(round(timeout * 1000)))
        r = self.inst.wait_on_event(c.EventType.service_request,
                                    0xFFFFFFFF if ms is None else ms,
                                    capture_timeout=True)
        return not r.timed_out

    def ren(self, mode: str):
        """REMOTE: assert REN and address the device; LOCAL: Go To Local."""
        c = pyvisa.constants
        func = getattr(self.inst, "control_ren", None)
        if func is None:
            raise ExceptionInstrComm(f"{self.interface} {self.resource_class} "
                                     f"has no remote/local control")
        func(c.RENLineOperation.asrt_address if mode == "REMOTE"
             else c.RENLineOperation.address_gtl)

    def close(self):
        if self.inst is not None:
            try:
                if self._srq_enabled:
                    self.inst.disable_event(pyvisa.constants.EventType.service_request,
                                            pyvisa.constants.EventMechanism.queue)
            except Exception:
                pass
            try:
                self.inst.close()
            finally:
                self.inst = None


# *****************************************************************************
# Simulated device
# *****************************************************************************
class SimDevice:
    """Simulated instrument implementing the port interface.

    message=False   behaves like a serial (stream) device;
    message=True    like a GPIB/USBTMC instrument: every reply is one message
                    whose last byte carries END, it has a status byte with
                    MAV (bit 4) set while a reply is readable, Device Clear,
                    trigger and SRQ.

    It splits the written bytes into requests at `request_term` (None = each
    write() call is one request) and answers each request:

    * `handler(request) -> bytes | str | None` if given (full control over
      the reply; only the echo is added), otherwise
    * `responses[request]` (keys str or bytes without the terminator; a value
      is bytes = raw reply, str = text + `reply_term`, a list of str = several
      lines, a function(request) returning one of these, or None = no data).
      An unknown request is answered with `nak` + `nak_detail` if `nak` is
      set, otherwise with `unknown` (same types as values, None = silence).

    Further behaviour:
    echo         "OFF", "LINE" (request + request_term + echo_suffix before the
                 reply), "CHAR" (every written byte is echoed at once).
    ack          bytes added BEFORE or AFTER the data (`ack_position`).
    wait_for     bytes (e.g. ENQ b"\\x05"): the data are withheld after the ACK
                 until the host sends these bytes.
    delay        seconds before the reply becomes readable.
    chunk, chunk_delay  the reply is split into pieces of `chunk` bytes
                 arriving `chunk_delay` seconds apart (END on the last one).
    srq_on_mav   message mode: request service (wait_srq() returns True and
                 the RQS bit is set) while a reply is readable.
    stb          extra status byte bits (message mode), e.g. STB_ESB.
    inject(data, end)  unsolicited data (noise, stale bytes, streaming).

    `requests` lists all received requests, `written` all written bytes,
    `clears`, `triggers` count Device Clear and trigger, `remote` is the REN
    state ("REMOTE", "LOCAL" or None), `polls` counts serial polls.
    """

    def __init__(self, responses: dict = None, request_term: bytes = b"\r",
                 echo: str = "OFF", echo_suffix: bytes = b"", ack: bytes = None,
                 nak: bytes = None, nak_detail: bytes = b"",
                 ack_position: str = "BEFORE", reply_term: bytes = b"\r\n",
                 unknown=None, wait_for: bytes = None, delay: float = 0.0,
                 chunk: int = 0, chunk_delay: float = 0.0, handler=None,
                 encoding: str = "ascii", message: bool = False,
                 srq_on_mav: bool = False, stb: int = 0):
        self.responses = {self._key(k): v for k, v in (responses or {}).items()}
        self.request_term = request_term
        self.echo = echo.upper()
        self.echo_suffix = echo_suffix
        self.ack = ack
        self.nak = nak
        self.nak_detail = nak_detail
        self.ack_position = ack_position.upper()
        self.reply_term = reply_term
        self.unknown = unknown
        self.wait_for = wait_for
        self.delay = delay
        self.chunk = chunk
        self.chunk_delay = chunk_delay
        self.handler = handler
        self.encoding = encoding
        self.srq_on_mav = srq_on_mav
        self.stb = stb
        #> port interface attributes
        self.kind = "MESSAGE" if message else "STREAM"
        self.record_end = bool(message)
        self.interface = "SIM"
        self.resource_class = "INSTR"
        self.is_open = True
        #> state
        self.requests = []
        self.written = bytearray()
        self.clears = 0
        self.triggers = 0
        self.polls = 0
        self.remote = None
        self._req = bytearray()
        self._held = None                 #> data withheld until wait_for
        self._out = []                    #> list of [available_at, bytes, end]
        self._lock = threading.Lock()

    def _key(self, k) -> bytes:
        return k.encode("ascii") if isinstance(k, str) else bytes(k)

    def _encode(self, value) -> bytes:
        """Convert a response value to raw bytes."""
        if value is None:
            return b""
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
        if isinstance(value, str):
            return value.encode(self.encoding) + self.reply_term
        if isinstance(value, (list, tuple)):
            return b"".join(self._encode(v) for v in value)
        raise TypeError(f"SimDevice: unsupported response {value!r}")

    # --- data towards the host -------------------------------------------------
    def _deliver(self, data: bytes, delay: float = None, end: bool = None):
        """Schedule `data` to become readable after `delay` seconds; in
        message mode the last byte carries END (unless end=False)."""
        if not data:
            return
        end = self.record_end if end is None else end
        t = time.monotonic() + (self.delay if delay is None else delay)
        with self._lock:
            #> never deliver before data already scheduled (keeps the order)
            if self._out:
                t = max(t, self._out[-1][0])
            pieces = [data[i:i + self.chunk] for i in range(0, len(data), self.chunk)] \
                if self.chunk > 0 else [bytes(data)]
            for k, piece in enumerate(pieces):
                self._out.append([t, piece, end and k == len(pieces) - 1])
                t += self.chunk_delay

    def inject(self, data: bytes, delay: float = 0.0, end: bool = None):
        """Make unsolicited `data` readable after `delay` seconds."""
        self._deliver(bytes(data), delay, end)

    def _ready(self) -> int:
        now = time.monotonic()
        return sum(len(d) for t, d, e in self._out if t <= now)

    # --- requests from the host ------------------------------------------------
    def _answer(self, req: bytes):
        """Build and schedule the reply to one complete request."""
        self.requests.append(req)
        reply = b""
        if self.echo == "LINE":
            reply += req + (self.request_term or b"") + self.echo_suffix
        if self.handler is not None:
            self._deliver(reply + self._encode(self.handler(req)))
            return
        if req in self.responses:
            value = self.responses[req]
            if callable(value):
                value = value(req)
            data = self._encode(value)
        elif self.nak is not None:
            self._deliver(reply + self.nak + self.nak_detail)
            return
        else:
            data = self._encode(self.unknown)
        ack = self.ack or b""
        if self.wait_for:
            self._held = data
            reply += ack
        elif self.ack_position == "BEFORE":
            reply += ack + data
        else:
            reply += data + ack
        self._deliver(reply)

    # --- port interface ----------------------------------------------------------
    def write(self, data, timeout=None) -> int:
        data = bytes(data)
        self.written += data
        if self.echo == "CHAR":
            self._deliver(data, 0.0, end=False)
        if self.wait_for and self._held is not None and self.wait_for in data:
            held, self._held = self._held, None
            self._deliver(held)
            data = data.replace(self.wait_for, b"", 1)
            if not data:
                return len(self.wait_for)
        if self.request_term:
            self._req += data
            while self.request_term in self._req:
                i = self._req.index(self.request_term)
                req = bytes(self._req[:i])
                del self._req[:i + len(self.request_term)]
                self._answer(req)
        elif data:
            self._answer(data)
        return len(data)

    def drain(self):
        pass

    def apply(self, settings: dict):
        pass

    def available(self) -> int:
        if self.kind == "MESSAGE":
            return 0                      #> as on GPIB: unknown
        with self._lock:
            return self._ready()

    def read(self, count: int, timeout):
        """Return up to `count` readable bytes (stopping after a byte with
        END), waiting at most `timeout` seconds; (b"", False) on timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._lock:
                now = time.monotonic()
                out = bytearray()
                end = False
                while self._out and self._out[0][0] <= now and len(out) < count:
                    t, d, e = self._out[0]
                    take = d[:count - len(out)]
                    out += take
                    if len(take) == len(d):
                        self._out.pop(0)
                        if e:
                            end = True
                            break
                    else:
                        self._out[0][1] = d[len(take):]
                if out:
                    return bytes(out), end and self.record_end
            if deadline is not None and time.monotonic() >= deadline:
                return b"", False
            time.sleep(0.002)

    def discard(self):
        """Discard the bytes that have already arrived (not future ones)."""
        with self._lock:
            now = time.monotonic()
            self._out = [x for x in self._out if x[0] > now]

    def read_stb(self) -> int:
        self.polls += 1
        with self._lock:
            mav = self._ready() > 0
        stb = self.stb | (STB_MAV if mav else 0)
        if mav and self.srq_on_mav:
            stb |= STB_RQS
        return stb

    def clear(self):
        """Device Clear: drop pending input and output."""
        self.clears += 1
        with self._lock:
            self._out.clear()
            self._req.clear()
            self._held = None

    def trigger(self):
        self.triggers += 1

    def wait_srq(self, timeout) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._lock:
                if self.srq_on_mav and self._ready() > 0:
                    return True
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(0.002)

    def ren(self, mode: str):
        self.remote = mode

    def close(self):
        self.is_open = False


# *****************************************************************************
# Main class
# *****************************************************************************
class InstrComm:
    """General command/response instrument (see the module docstring).

    Connection:
        address         serial port ("COM3", "/dev/ttyUSB0"), pyserial URL
                        ("loop://", "socket://192.168.1.5:5025"), VISA name
                        ("GPIB0::22::INSTR", "USB0::0x0957::0x0607::MY123::INSTR",
                        "TCPIP0::192.168.1.5::inst0::INSTR",
                        "TCPIP0::192.168.1.5::5025::SOCKET", "ASRL3::INSTR"),
                        an NI MAX alias, or "SIM"
    Serial line (no effect on GPIB, USB, TCPIP):
        baudrate        default 9600
        bytesize        5, 6, 7, 8 (default 8)
        parity          "N", "E", "O", "M", "S" (default "N")
        stopbits        1, 1.5, 2 (default 1)
        xonxoff, rtscts, dsrdtr   flow control (default off)
    Text:
        encoding        default "ascii"; undecodable bytes raise an error
        tx_term         terminator of sent commands (default "CR")
        rx_term         terminator(s) of received lines (default "LF")
        strip           strip white space from received lines (default True)
        skip_empty      skip empty received lines (default True)
        error_pattern   regex (str or compiled) marking an error line
    Echo and acknowledgement:
        echo            "OFF", "LINE", "CHAR" (default "OFF")
        echo_compare    "EXACT", "STRIP", "NOCASE" (default "STRIP"; binary
                        echoes are always compared exactly)
        ack, nak        patterns (bytes, str, regex, list), default None
        ack_position    "BEFORE" or "AFTER" the data (default "BEFORE")
        nak_detail      read an error text after a NAK byte (default True)
        after_ack       bytes sent after the ACK, e.g. b"\\x05" (default None)
        retries         repetitions of a failed transaction (default 0)
    Timing (seconds):
        timeout         per stage (default 1.0), None = unlimited
        echo_timeout    for the echo (default None = timeout)
        inter_byte_timeout  largest pause inside a message (default None)
        write_timeout   default 1.0
        char_delay      pause between sent characters (default 0)
        command_delay   pause after a transaction (default 0)
        flush_before    discard stale input before a transaction (default True)
    VISA addresses only:
        backend         "" = find NI-VISA (default), a library file, "@py"
                        pyvisa-py, "@sim" pyvisa-sim
        lock            open with an exclusive VISA lock (default False)
        open_timeout    seconds to wait for the lock at open (default 0)
    Message connections (GPIB, USB, TCPIP):
        wait            "SLICED", "MAV", "SRQ" (default "SLICED")
        chunk_size      bytes per VISA read of a running message (default 20480)
        send_end        assert END with the last sent byte (default True)
    Others:
        frame           default Frame for send_frame/read_frame/query_frame
        log             callback log(direction, data), e.g. print_log
        sim             SimDevice used with address="SIM" (default: a new one)
    """

    #> Serial line settings, applied to an open port when they change
    _SERIAL_KEYS = ("baudrate", "bytesize", "parity", "stopbits", "xonxoff",
                    "rtscts", "dsrdtr")

    _DEFAULTS = dict(
        address=None, backend="", lock=False, open_timeout=0.0,
        baudrate=9600, bytesize=8, parity="N", stopbits=1,
        xonxoff=False, rtscts=False, dsrdtr=False,
        encoding="ascii", tx_term="CR", rx_term="LF", strip=True,
        skip_empty=True, error_pattern=None,
        echo="OFF", echo_compare="STRIP", ack=None, nak=None,
        ack_position="BEFORE", nak_detail=True, after_ack=None, retries=0,
        timeout=1.0, echo_timeout=None, inter_byte_timeout=None,
        write_timeout=1.0, char_delay=0.0, command_delay=0.0,
        flush_before=True, wait="SLICED", chunk_size=20480, send_end=True,
        frame=None, log=None, sim=None)

    def __init__(self, address: str = None, **settings):
        """Store the settings; the connection is opened by open() (or `with`)."""
        self._port = None                     #> _SerialPort, _VisaPort or SimDevice
        self._rx = bytearray()                #> received, not yet used bytes
        self._ends = []                       #> END positions in _rx (message mode)
        self._lock = threading.RLock()        #> one transaction at a time
        self._stop_gen = 0                    #> incremented by stop()
        self._stop_lock = threading.Lock()    #> guards _stop_gen
        self._calls = threading.local()       #> per thread: depth, gen of the call
        self._command = None                  #> command of the running transaction
        for key in self._DEFAULTS:
            setattr(self, self._attr(key), None)
        self.configure(**{**self._DEFAULTS, "address": address, **settings})

    # =========================================================================
    # Configuration
    # =========================================================================
    @staticmethod
    def _attr(key: str) -> str:
        """Attribute holding a setting: "_" + key, except "log" (_log is a
        method) and "lock" (_lock is the RLock)."""
        return {"log": "_logger", "lock": "_visa_lock"}.get(key, "_" + key)

    def configure(self, **settings):
        """Change settings (same keywords as the constructor). Serial line
        settings are applied at once to an open port; `address`,
        `backend` and `lock` can only change while it is closed."""
        unknown = set(settings) - set(self._DEFAULTS)
        if unknown:
            raise ExceptionInstrComm(f"unknown setting(s): {', '.join(sorted(unknown))}")
        if self.is_open:
            for key in ("address", "backend", "lock"):
                if key in settings and settings[key] != getattr(self, self._attr(key)):
                    raise ExceptionInstrComm(f"close the connection before changing '{key}'")
        s = settings
        #> validate everything first, assign afterwards (all or nothing)
        new = {}
        for key, value in s.items():
            if key == "address":
                new[key] = None if value is None else str(value).strip()
            elif key == "backend":
                new[key] = str(value or "")
            elif key == "baudrate":
                if int(value) <= 0:
                    raise ExceptionInstrComm("baudrate must be positive")
                new[key] = int(value)
            elif key == "bytesize":
                if value not in _BYTESIZES:
                    raise ExceptionInstrComm(f"bytesize: use {_BYTESIZES}")
                new[key] = value
            elif key == "parity":
                new[key] = _upper_choice(value, _PARITIES, "parity")
            elif key == "stopbits":
                if value not in _STOPBITS:
                    raise ExceptionInstrComm(f"stopbits: use {_STOPBITS}")
                new[key] = value
            elif key in ("xonxoff", "rtscts", "dsrdtr", "strip", "skip_empty",
                         "nak_detail", "flush_before", "lock", "send_end"):
                new[key] = bool(value)
            elif key == "encoding":
                "".encode(value)                      #> raises LookupError if unknown
                new[key] = value
            elif key == "tx_term":
                new[key] = _term(value, "tx_term")
            elif key == "rx_term":
                new[key] = _terms(value, "rx_term")
            elif key == "error_pattern":
                new[key] = None if value is None else (
                    value if isinstance(value, re.Pattern) else re.compile(value))
            elif key == "echo":
                new[key] = _upper_choice(value, _ECHO_MODES, "echo")
            elif key == "echo_compare":
                new[key] = _upper_choice(value, _ECHO_COMPARE, "echo_compare")
            elif key in ("ack", "nak"):
                new[key] = _Codes(value, key)
            elif key == "ack_position":
                new[key] = _upper_choice(value, _ACK_POSITIONS, "ack_position")
            elif key == "wait":
                new[key] = _upper_choice(value, _WAIT_MODES, "wait")
            elif key == "after_ack":
                new[key] = None if value is None else bytes(value)
            elif key == "retries":
                if int(value) < 0:
                    raise ExceptionInstrComm("retries must not be negative")
                new[key] = int(value)
            elif key == "chunk_size":
                if int(value) < 1:
                    raise ExceptionInstrComm("chunk_size must be positive")
                new[key] = int(value)
            elif key in ("timeout", "echo_timeout", "inter_byte_timeout",
                         "write_timeout"):
                new[key] = _seconds(value, key)
            elif key in ("char_delay", "command_delay", "open_timeout"):
                new[key] = _seconds(value, key, allow_none=False)
            elif key == "frame":
                if value is not None and not isinstance(value, Frame):
                    raise ExceptionInstrComm("frame must be a Frame or None")
                new[key] = value
            elif key == "log":
                if value is not None and not callable(value):
                    raise ExceptionInstrComm("log must be callable")
                new[key] = value
            elif key == "sim":
                if value is not None and not isinstance(value, SimDevice):
                    raise ExceptionInstrComm("sim must be a SimDevice or None")
                new[key] = value
        #> cross checks on the resulting configuration
        ack = new.get("ack", self._ack)
        nak = new.get("nak", self._nak)
        if ack is not None and nak is not None and (ack or nak):
            if not ((ack.all_bytes() and nak.all_bytes()) or
                    new.get("rx_term", self._rx_term) or
                    (self._port is not None and self._port.record_end)):
                raise ExceptionInstrComm("line ACK/NAK patterns need rx_term")
        for key, value in new.items():
            setattr(self, self._attr(key), value)
        #> apply settings to the open port
        if self.is_open:
            if any(k in new for k in self._SERIAL_KEYS):
                self._port_call(self._port.apply, self._serial_settings())
            if "send_end" in new and isinstance(self._port, _VisaPort) \
                    and self._port.kind == "MESSAGE":
                self._port_call(setattr, self._port.inst, "send_end", self._send_end)

    def _serial_settings(self) -> dict:
        """The serial line settings as a dict."""
        return {k: getattr(self, "_" + k) for k in self._SERIAL_KEYS}

    def settings(self) -> dict:
        """Return the current settings (as given to the constructor, with
        terminators as bytes and ACK/NAK as lists)."""
        out = {}
        for key in self._DEFAULTS:
            value = getattr(self, self._attr(key))
            out[key] = value.items if isinstance(value, _Codes) else value
        return out

    def __repr__(self):
        state = "open" if self.is_open else "closed"
        kind = f" {self._port.interface} {self._port.kind.lower()}" if self.is_open else ""
        return f"<InstrComm {self._address!r}{kind}, {state}>"

    # =========================================================================
    # Connection
    # =========================================================================
    @property
    def is_open(self) -> bool:
        return self._port is not None and bool(self._port.is_open)

    @property
    def kind(self) -> str:
        """"STREAM" (serial) or "MESSAGE" (GPIB, USB, TCPIP); None if closed."""
        return self._port.kind if self.is_open else None

    @property
    def transport(self) -> str:
        """"SERIAL" (pyserial), "VISA" (PyVISA) or "SIM", given by the address
        (known also before open()); None without an address."""
        return transport_of(self._address) if self._address else None

    @property
    def instrument(self):
        """The underlying pyserial port or PyVISA resource object (None for
        SIM or closed), for features this module does not cover."""
        return None if isinstance(self._port, SimDevice) or not self.is_open \
            else self._port.inst

    def open(self):
        """Open the connection with pyserial or PyVISA according to the
        address. "SIM" opens the simulated device (`sim` setting)."""
        with self._lock:
            if self.is_open:
                return
            if not self._address:
                raise ExceptionInstrComm("no address given")
            self._clear_rx()
            transport = self.transport
            if transport == "SIM":
                self._port = self._sim if self._sim is not None else SimDevice()
                self._sim = self._port
                self._port.is_open = True
            elif transport == "SERIAL":
                self._open_serial()
            else:
                self._open_visa()

    def _open_serial(self):
        """Open a serial port or a pyserial URL."""
        _import_pyserial()
        try:
            self._port = _SerialPort(self._address, self._serial_settings(),
                                     self._write_timeout)
        except (pyserial.SerialException, ValueError, OSError) as e:
            raise ExceptionInstrComm(f"cannot open {self._address}: {e}")

    def _open_visa(self):
        """Open a VISA resource."""
        name = self._address
        try:
            rm = _resource_manager(self._backend)
        except ExceptionInstrComm as e:
            hint = "" if "::" in name else \
                f" ({name!r} is not a serial port name, so it is taken as a VISA alias)"
            raise ExceptionInstrComm(f"cannot open {name}{hint}: {e}")
        c = pyvisa.constants
        mode = c.AccessModes.exclusive_lock if self._visa_lock else c.AccessModes.no_lock
        try:
            inst = rm.open_resource(name, access_mode=mode,
                                    open_timeout=int(self._open_timeout * 1000))
        except Exception as e:
            raise ExceptionInstrComm(f"cannot open {name}: {e}",
                                     status=getattr(e, "error_code", None))
        try:
            self._port = _VisaPort(inst, name)
            self._port.apply(self._serial_settings())
            if self._port.kind == "MESSAGE":
                inst.send_end = self._send_end
        except Exception as e:
            try:
                inst.close()
            finally:
                self._port = None
            raise ExceptionInstrComm(f"cannot configure {name}: {e}",
                                     status=getattr(e, "error_code", None))

    def close(self):
        """Close the connection (does nothing when it is closed)."""
        with self._lock:
            if self._port is not None:
                try:
                    self._port.close()
                except Exception:
                    pass
                self._port = None
            self._clear_rx()

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    @property
    def sim(self):
        """The SimDevice (address="SIM"), otherwise None."""
        return self._port if isinstance(self._port, SimDevice) else self._sim

    @property
    def in_waiting(self) -> int:
        """Number of received bytes not yet used (on message connections only
        the bytes already read by the module are known)."""
        self._need_open()
        return len(self._rx) + self._port_call(self._port.available)

    def _need_open(self):
        if not self.is_open:
            raise ExceptionInstrComm("the connection is not open", self._command)

    def _port_call(self, func, *args):
        """Call a port function, converting the errors of pyserial and PyVISA
        to ExceptionInstrComm."""
        try:
            return func(*args)
        except ExceptionInstrComm:
            raise
        except Exception as e:
            if pyvisa is not None and isinstance(e, pyvisa.errors.VisaIOError):
                code = e.error_code
                if code == pyvisa.constants.StatusCode.error_timeout:
                    raise ExceptionInstrCommTimeout(f"VISA timeout: {e}", self._command,
                                                    status=int(code))
                raise ExceptionInstrComm(f"VISA error: {e}", self._command,
                                         status=int(code))
            if pyserial is not None and isinstance(e, pyserial.SerialTimeoutException):
                raise ExceptionInstrCommTimeout(f"write timeout: {e}", self._command)
            #> SerialException is an OSError; ValueError = a parameter that the
            #> serial driver does not accept
            if isinstance(e, OSError) or (isinstance(e, ValueError) and
                                          isinstance(self._port, _SerialPort)):
                raise ExceptionInstrComm(f"port error: {e}", self._command)
            raise

    def _log(self, direction: str, data: bytes):
        """Pass traffic to the `log` callback (setting "log", kept as _logger)."""
        if self._logger is not None and data:
            self._logger(direction, bytes(data))

    # =========================================================================
    # Stop
    # =========================================================================
    def stop(self):
        """End every call that started before this one (any thread, no lock,
        returns at once). See "Interrupting long operations"."""
        with self._stop_lock:
            self._stop_gen += 1

    def _aborted(self) -> bool:
        """True when stop() was called after the current call started."""
        return getattr(self._calls, "gen", self._stop_gen) != self._stop_gen

    def _check_abort(self):
        if self._aborted():
            raise ExceptionInstrCommAborted("stopped by stop()", self._command, self._rx)

    def _sleep(self, seconds: float):
        """Interruptible sleep."""
        end = time.monotonic() + seconds
        while True:
            self._check_abort()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, _SLICE))

    # =========================================================================
    # Low level: receive buffer and reading with finders
    # =========================================================================
    def _consume(self, n: int) -> bytes:
        """Remove and return the first `n` bytes of the receive buffer and
        shift the END positions."""
        data = bytes(self._rx[:n])
        del self._rx[:n]
        self._ends = [e - n for e in self._ends if e > n]
        return data

    def _clear_rx(self) -> bytes:
        data = bytes(self._rx)
        self._rx.clear()
        self._ends = []
        return data

    def _read_chunk(self):
        """Read what has arrived, blocking at most about one slice.
        Returns (data, end)."""
        port = self._port
        if port.kind == "STREAM":
            n = self._port_call(port.available)
            return self._port_call(port.read, n if n > 0 else 1, _SLICE)
        return self._read_message_part()

    def _read_message_part(self):
        """Message connection: wait (according to `wait`) for the beginning
        of a message and read it to its END; for sockets read what has
        arrived. Returns (data, end); (b"", False) if nothing arrived within
        one slice."""
        port = self._port
        full = self._timeout
        if self._wait == "MAV":
            if not self._port_call(port.read_stb) & STB_MAV:
                time.sleep(_SLICE)
                return b"", False
            first = full
        elif self._wait == "SRQ":
            if not self._port_call(port.wait_srq, _SLICE):
                return b"", False
            self._port_call(port.read_stb)           #> serial poll clears RQS
            first = full
        else:
            first = _MSG_SLICE
        if not port.record_end:
            #> socket: viRead returns what has arrived, no END to wait for
            return self._port_call(port.read, self._chunk_size, first)
        #> one byte first: a timeout of a one-byte read cannot lose data
        data, end = self._port_call(port.read, 1, first)
        if not data:
            if self._wait != "SLICED":
                raise ExceptionInstrCommTimeout(
                    f"no data after the instrument reported a message ({self._wait})",
                    self._command)
            return b"", False
        out = bytearray(data)
        rest_tmo = self._inter_byte_timeout if self._inter_byte_timeout is not None else full
        while not end:
            if self._aborted():
                self._rx += out
                self._abort_message()
            more, end = self._port_call(port.read, self._chunk_size, rest_tmo)
            if not more:
                self._rx += out
                part = self._clear_rx()
                raise ExceptionInstrCommTimeout(
                    f"message interrupted: no data for {rest_tmo} s after "
                    f"{len(part)} bytes", self._command, part)
            out += more
        return bytes(out), end

    def _abort_message(self):
        """stop() while a message is being transferred: Device Clear makes
        the instrument drop the rest of its output."""
        part = self._clear_rx()
        self._log("DROP", part)
        try:
            self._log("CTRL", b"CLEAR")
            self._port.clear()
        except Exception:
            pass
        raise ExceptionInstrCommAborted("stopped by stop() during a message "
                                        "transfer (Device Clear sent)", self._command, part)

    def _read(self, finder, timeout, what: str, idle=None, idle_end=False):
        """Read until `finder(buffer)` returns (value, consumed).

        timeout   overall time for this read (None = unlimited)
        idle      inter-byte timeout for this read (None = setting); used on
                  stream connections only
        idle_end  True: a pause longer than `idle` (or the timeout) ends the
                  read regularly and returns all buffered bytes
        """
        idle = self._inter_byte_timeout if idle is None else idle
        if self._port.kind == "MESSAGE":
            idle = None if not idle_end else idle
        deadline = None if timeout is None else time.monotonic() + timeout
        last = None                                   #> time of the last byte
        while True:
            try:
                hit = finder(self._rx)
            except _FinderError as e:
                bad = self._consume(e.consumed)
                self._log("DROP", bad)
                raise e.cls(f"{what}: {e}", self._command, bad)
            if hit is not None:
                value, consumed = hit
                self._log("RX", self._consume(consumed))
                return value
            self._check_abort()
            now = time.monotonic()
            gap = idle is not None and last is not None and now - last > idle
            late = deadline is not None and now >= deadline
            if gap or late:
                if idle_end and (self._rx or late):
                    data = self._clear_rx()
                    self._log("RX", data)
                    return data
                part = bytes(self._rx)
                reason = "pause between bytes longer than inter_byte_timeout" if gap \
                    else f"no complete reply within {timeout:.3g} s"
                raise ExceptionInstrCommTimeout(
                    f"{what}: {reason}" + (f", received {_show(part)}" if part else ""),
                    self._command, part)
            chunk, end = self._read_chunk()
            if chunk:
                self._rx += chunk
                if end and self._port.record_end:
                    self._ends.append(len(self._rx))
                last = time.monotonic()

    def _discard_input(self):
        """Drop buffered and already arrived bytes (logged as DROP)."""
        if not self.is_open:
            return
        data = self._clear_rx()
        try:
            n = self._port.available()
            if n:
                data += self._port.read(n, _SLICE)[0]
            self._port.discard()
        except Exception:
            pass
        self._log("DROP", data)

    # --- finders ------------------------------------------------------------
    def _find_terms(self, buf, terms):
        """Earliest terminator or END position; the longest terminator wins
        at the same index. Returns (data_end, term_end) or None."""
        best = None
        for t in terms:
            i = buf.find(t)
            if i >= 0 and (best is None or i < best[0] or
                           (i == best[0] and i + len(t) > best[1])):
                best = (i, i + len(t))
        if self._ends and (best is None or self._ends[0] < best[0]):
            best = (self._ends[0], self._ends[0])
        return best

    def _line_finder(self, terms):
        """Finder of one line ending with one of `terms` (or END); returns
        bytes."""
        def finder(buf):
            hit = self._find_terms(buf, terms)
            if hit is None:
                return None
            return bytes(buf[:hit[0]]), hit[1]
        return finder

    @staticmethod
    def _size_finder(size):
        def finder(buf):
            return (bytes(buf[:size]), size) if len(buf) >= size else None
        return finder

    @staticmethod
    def _never(buf):
        return None

    def _block_finder(self):
        """Finder of an IEEE 488.2 arbitrary block response.

        Definite form  #<n><n digits length><data>, indefinite form #0<data>
        ending with END (message connections only). Bytes before "#" (a
        response header such as ":CURV ") are skipped. After the data, the
        rest of the message (up to END) or one rx_term is consumed too."""
        def tail(buf, pos):
            """Consumed count including the terminator after the data, or
            None while it has not arrived."""
            ends = [e for e in self._ends if e >= pos]
            if ends:
                return ends[0]
            if self._port.record_end:
                return None
            if not self._rx_term:
                return pos
            hit = self._find_terms_only(bytes(buf[pos:]), self._rx_term)
            if hit is None:
                return None
            return pos + hit[1]

        def finder(buf):
            i = buf.find(b"#")
            if i < 0:
                if self._ends:
                    raise _FinderError("no IEEE 488.2 block (#) in the message",
                                       self._ends[0])
                return None
            if len(buf) < i + 2:
                return None
            n = buf[i + 1] - 0x30
            if not 0 <= n <= 9:
                raise _FinderError(f"invalid block header {_show(buf[i:i + 2])}", i + 2)
            if n == 0:
                #> indefinite block: data up to END (minus a final LF)
                ends = [e for e in self._ends if e > i + 1]
                if not ends:
                    if not self._port.record_end:
                        raise _FinderError("indefinite block #0 needs a message "
                                           "connection (END)", i + 2)
                    return None
                data = bytes(buf[i + 2:ends[0]])
                if data.endswith(b"\n"):
                    data = data[:-1]
                return data, ends[0]
            if len(buf) < i + 2 + n:
                return None
            digits = bytes(buf[i + 2:i + 2 + n])
            if not digits.isdigit():
                raise _FinderError(f"invalid block length {digits!r}", i + 2 + n)
            size = int(digits)
            pos = i + 2 + n + size
            if len(buf) < pos:
                return None
            end = tail(buf, pos)
            if end is None:
                return None
            return bytes(buf[i + 2 + n:pos]), end
        return finder

    @staticmethod
    def _find_terms_only(buf, terms):
        best = None
        for t in terms:
            i = buf.find(t)
            if i >= 0 and (best is None or i < best[0]):
                best = (i, i + len(t))
        return best

    # =========================================================================
    # Text lines
    # =========================================================================
    def _decode(self, raw: bytes) -> str:
        try:
            text = raw.decode(self._encoding)
        except UnicodeDecodeError as e:
            raise ExceptionInstrComm(f"cannot decode {_show(raw)} as {self._encoding}: {e}",
                                     self._command, raw)
        return text.strip() if self._strip else text

    def _raw_line(self, timeout, terms=None, what="response") -> bytes:
        """Read one line (bytes without terminator, empty lines skipped if
        set). On a stream connection without terminators a pause
        (inter_byte_timeout) ends the line; on a message connection END."""
        terms = self._rx_term if terms is None else terms
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            if terms or self._port.record_end:
                raw = self._read(self._line_finder(terms), left, what)
            else:
                if self._inter_byte_timeout is None:
                    raise ExceptionInstrComm("rx_term is NONE: set inter_byte_timeout "
                                             "to end text responses", self._command)
                raw = self._read(self._never, left, what, idle_end=True)
                if not raw:
                    raise ExceptionInstrCommTimeout(f"{what}: no reply within {timeout:.3g} s",
                                                    self._command)
            stripped = raw.strip() if self._strip else raw
            if stripped or not self._skip_empty:
                return raw

    def _check_line(self, raw: bytes, text: str, nak_too: bool):
        """Raise for an error line (error_pattern, NAK line after the data)."""
        if self._error_pattern is not None and self._error_pattern.search(text):
            raise ExceptionInstrCommDevice(f"device error: {text!r}", self._command,
                                           raw, line=text)
        if nak_too and self._nak and not self._nak.all_bytes() \
                and self._nak.match_line(raw.strip() if self._strip else raw, text):
            raise ExceptionInstrCommNak(f"NAK: {text!r}", self._command, raw, detail=text)

    def _read_text_lines(self, lines: int) -> list:
        nak_too = self._ack_position == "AFTER"
        out = []
        for _ in range(lines):
            raw = self._raw_line(self._timeout)
            text = self._decode(raw)
            self._check_line(raw, text, nak_too)
            out.append(text)
        return out

    # =========================================================================
    # Echo and acknowledgement
    # =========================================================================
    def _write_port(self, data: bytes):
        self._port_call(self._port.write, data, self._write_timeout)

    def _send(self, data: bytes, checked: int, text: bool):
        """Send `data`; with echo CHAR the first `checked` bytes are sent one
        by one, each after the echo of the previous one."""
        self._log("TX", data)
        if self._echo == "CHAR":
            t = self._echo_timeout if self._echo_timeout is not None else self._timeout
            for i, b in enumerate(data[:checked]):
                self._write_port(bytes([b]))
                got = self._read(self._size_finder(1), t, f"echo of byte {i}")
                same = got[0] == b or (text and self._echo_compare == "NOCASE" and
                                       chr(got[0]).lower() == chr(b).lower())
                if not same:
                    raise ExceptionInstrCommEcho(
                        f"echo of character {i}: sent {_show(bytes([b]))}, "
                        f"received {_show(got)}", self._command, got)
                if self._char_delay:
                    self._sleep(self._char_delay)
            rest = data[checked:]
            if rest:
                self._write_port(rest)
        elif self._char_delay:
            for b in data:
                self._write_port(bytes([b]))
                self._sleep(self._char_delay)
        else:
            self._write_port(data)
        self._port_call(self._port.drain)

    def _read_echo_text(self, cmd: str):
        """LINE echo of a text command."""
        t = self._echo_timeout if self._echo_timeout is not None else self._timeout
        terms = list(self._rx_term)
        if self._tx_term and self._tx_term not in terms:
            terms.append(self._tx_term)
        raw = self._raw_line(t, terms, what="echo")
        try:
            got = raw.decode(self._encoding)
        except UnicodeDecodeError:
            got = None
        if got is not None:
            a, b = got, cmd
            if self._echo_compare in ("STRIP", "NOCASE"):
                a, b = a.strip(), b.strip()
            if self._echo_compare == "NOCASE":
                a, b = a.casefold(), b.casefold()
            if a == b:
                return
            #> the device may answer an invalid command with an error/NAK line
            self._check_line(raw, got.strip(), nak_too=True)
        raise ExceptionInstrCommEcho(f"echo {_show(raw)} differs from the command {cmd!r}",
                                     self._command, raw)

    def _read_echo_bytes(self, data: bytes):
        """LINE echo of a binary block: exactly the sent bytes."""
        t = self._echo_timeout if self._echo_timeout is not None else self._timeout
        got = self._read(self._size_finder(len(data)), t, "echo")
        if got != data:
            raise ExceptionInstrCommEcho(f"echo {_show(got)} differs from the sent "
                                         f"{_show(data)}", self._command, got)

    def _read_ack(self):
        """Read the acknowledgement (ACK passes, NAK and others raise)."""
        if not self._ack and not self._nak:
            return
        if self._ack.all_bytes() and self._nak.all_bytes():
            codes = [("ACK", c) for c in self._ack.items] + \
                    [("NAK", c) for c in self._nak.items]
            skip_crlf = not any(c[:1] in (b"\r", b"\n") for _, c in codes)

            def finder(buf):
                i = 0
                if skip_crlf:
                    while i < len(buf) and buf[i] in b"\r\n":
                        i += 1
                rest = bytes(buf[i:])
                for kind, c in codes:
                    if rest.startswith(c):
                        n = i + len(c)
                        #> an END right after the code belongs to it
                        return (kind, c), n
                if any(c.startswith(rest) for _, c in codes):
                    return None                       #> wait for more bytes
                raise _FinderError(f"expected ACK/NAK, received {_show(rest)}", len(buf))

            kind, code = self._read(finder, self._timeout, "acknowledgement")
            if kind == "ACK":
                return
            detail = ""
            if self._nak_detail and (self._rx_term or self._port.record_end):
                try:
                    raw = self._read(self._line_finder(self._rx_term),
                                     min(_NAK_DETAIL_WAIT, self._timeout or _NAK_DETAIL_WAIT),
                                     "NAK detail")
                    detail = raw.decode(self._encoding, errors="replace").strip()
                except ExceptionInstrCommTimeout:
                    pass
            raise ExceptionInstrCommNak(f"NAK {_show(code)}" + (f": {detail}" if detail else ""),
                                        self._command, code, detail=detail)
        #> line codes
        raw = self._raw_line(self._timeout, what="acknowledgement")
        text = self._decode(raw)
        key = raw.strip() if self._strip else raw
        if self._ack.match_line(key, text):
            return
        if self._nak.match_line(key, text):
            raise ExceptionInstrCommNak(f"NAK: {text!r}", self._command, raw, detail=text)
        self._check_line(raw, text, nak_too=False)
        raise ExceptionInstrCommProtocol(f"expected ACK/NAK, received {text!r}",
                                         self._command, raw)

    # =========================================================================
    # Transaction
    # =========================================================================
    @_stoppable
    def _transaction(self, command, data: bytes, checked: int, text: bool, reader,
                     timeout=-1):
        """Run one transaction (see the module docstring), with retries.

        command  what is reported in errors (str or bytes)
        data     bytes to send; `checked` = how many of them are echoed
        reader   function reading the response (None = no response)
        timeout  replaces the `timeout` setting for this transaction (-1 = no)"""
        with self._lock:
            self._need_open()
            self._check_abort()
            self._command = command
            saved = self._timeout
            if timeout != -1:
                self._timeout = _seconds(timeout, "timeout")
            try:
                for attempt in range(self._retries + 1):
                    try:
                        self._check_abort()
                        if self._flush_before:
                            self._discard_input()
                        self._send(data, checked, text)
                        if self._echo == "LINE":
                            if text:
                                self._read_echo_text(command)
                            else:
                                self._read_echo_bytes(data)
                        if reader is None or self._ack_position == "BEFORE":
                            self._read_ack()
                        if self._after_ack:
                            self._log("TX", self._after_ack)
                            self._write_port(self._after_ack)
                        result = reader() if reader is not None else None
                        if reader is not None and self._ack_position == "AFTER":
                            self._read_ack()
                        if self._command_delay:
                            self._sleep(self._command_delay)
                        return result
                    except (ExceptionInstrCommEcho, ExceptionInstrCommNak,
                            ExceptionInstrCommProtocol, ExceptionInstrCommTimeout,
                            ExceptionInstrCommFrame):
                        self._discard_input()
                        if attempt >= self._retries:
                            raise
                    except BaseException:
                        #> KeyboardInterrupt, stop(), device error, VISA error
                        self._discard_input()
                        raise
            finally:
                self._timeout = saved
                self._command = None

    def _encode(self, text: str) -> bytes:
        try:
            return text.encode(self._encoding)
        except UnicodeEncodeError as e:
            raise ExceptionInstrComm(f"cannot encode {text!r} as {self._encoding}: {e}", text)

    # =========================================================================
    # Public API: text
    # =========================================================================
    def write(self, command: str):
        """Send a text command (+ tx_term); verify echo and acknowledgement
        as configured. No response data are read."""
        data = self._encode(command)
        self._transaction(command, data + self._tx_term, len(data), True, None)

    def query(self, command: str, lines: int = 1, timeout: float = -1):
        """Send a text command and return the response: a str for lines=1,
        a list of `lines` str otherwise. `timeout` replaces the setting for
        this query (e.g. a long measurement); -1 = the setting."""
        if int(lines) < 1:
            raise ExceptionInstrComm("lines must be at least 1", command)
        data = self._encode(command)
        out = self._transaction(command, data + self._tx_term, len(data), True,
                                lambda: self._read_text_lines(int(lines)), timeout)
        return out[0] if lines == 1 else out

    @_stoppable
    def read_line(self, timeout: float = -1) -> str:
        """Read one text line without sending (e.g. data a device sends on
        its own). timeout -1 = the `timeout` setting."""
        with self._lock:
            self._need_open()
            self._check_abort()
            t = self._timeout if timeout == -1 else timeout
            try:
                raw = self._raw_line(t)
                text = self._decode(raw)
                self._check_line(raw, text, nak_too=False)
                return text
            except BaseException:
                self._discard_input()
                raise

    @_stoppable
    def read_lines(self, n: int, timeout: float = -1) -> list:
        """Read `n` text lines without sending."""
        return [self.read_line(timeout) for _ in range(int(n))]

    # =========================================================================
    # Public API: bytes
    # =========================================================================
    def write_bytes(self, data: bytes):
        """Send raw bytes (no terminator); verify echo and acknowledgement as
        configured."""
        data = bytes(data)
        self._transaction(data, data, len(data), False, None)

    def query_bytes(self, data: bytes, size: int = None, until: bytes = None,
                    timeout: float = -1) -> bytes:
        """Send raw bytes and return the response: `size` bytes, or bytes up
        to the terminator `until` (removed), or - with neither - the rest of
        the message (message connections: up to END) or all bytes up to a
        pause longer than inter_byte_timeout (stream connections)."""
        data = bytes(data)
        return self._transaction(data, data, len(data), False,
                                 lambda: self._read_block(size, until, self._timeout),
                                 timeout)

    def _read_block(self, size, until, timeout) -> bytes:
        if size is not None:
            return self._read(self._size_finder(int(size)), timeout, "response")
        if until is not None:
            return self._read(self._line_finder([_term(until, "until")]), timeout, "response")
        if self._port.record_end:
            return self._read(self._line_finder([]), timeout, "response")
        if self._inter_byte_timeout is None:
            raise ExceptionInstrComm("give size or until, or set inter_byte_timeout",
                                     self._command)
        data = self._read(self._never, timeout, "response", idle_end=True)
        if not data:
            raise ExceptionInstrCommTimeout(f"response: no reply within {timeout:.3g} s",
                                            self._command)
        return data

    def read_bytes(self, size: int, timeout: float = -1) -> bytes:
        """Read exactly `size` bytes without sending."""
        return self._plain_read(lambda t: self._read_block(int(size), None, t), timeout)

    def read_until(self, term, timeout: float = -1) -> bytes:
        """Read bytes up to the terminator `term` (bytes or a name, removed)."""
        return self._plain_read(lambda t: self._read_block(None, term, t), timeout)

    def read_available(self, idle: float = 0.1, timeout: float = -1) -> bytes:
        """Read whatever arrives until no byte came for `idle` seconds or the
        timeout expires; never raises a timeout (may return b"")."""
        def reader(t):
            return self._read(self._never, t, "read", idle=idle, idle_end=True)
        return self._plain_read(reader, timeout)

    @_stoppable
    def _plain_read(self, reader, timeout):
        with self._lock:
            self._need_open()
            self._check_abort()
            try:
                return reader(self._timeout if timeout == -1 else timeout)
            except BaseException:
                self._discard_input()
                raise

    def flush_input(self):
        """Discard all received, unused bytes."""
        with self._lock:
            self._need_open()
            self._discard_input()

    # =========================================================================
    # Public API: frames
    # =========================================================================
    def _frame_of(self, frame) -> Frame:
        frame = frame or self._frame
        if frame is None:
            raise ExceptionInstrComm("no frame layout (set frame=Frame(...))")
        return frame

    def send_frame(self, payload: bytes, frame: Frame = None):
        """Send `payload` in a frame; verify echo and acknowledgement."""
        data = self._frame_of(frame).build(payload)
        self._transaction(data, data, len(data), False, None)

    def query_frame(self, payload: bytes, frame: Frame = None) -> bytes:
        """Send `payload` in a frame and return the payload of the response
        frame (checksum verified)."""
        fr = self._frame_of(frame)
        data = fr.build(payload)
        return self._transaction(data, data, len(data), False,
                                 lambda: self._read(fr.find, self._timeout, "frame"))

    def read_frame(self, frame: Frame = None, timeout: float = -1) -> bytes:
        """Read one frame without sending; return its payload."""
        fr = self._frame_of(frame)
        return self._plain_read(lambda t: self._read(fr.find, t, "frame"), timeout)

    # =========================================================================
    # Public API: IEEE 488.2 blocks and number lists
    # =========================================================================
    def query_block(self, command: str, timeout: float = -1) -> bytes:
        """Send a text command and return the data of the IEEE 488.2 block
        in the response (#nLLLL<data> or #0<data>END), without its header.
        `timeout` applies to the whole block (-1 = the setting)."""
        data = self._encode(command)
        return self._transaction(command, data + self._tx_term, len(data), True,
                                 lambda: self._read(self._block_finder(), self._timeout,
                                                    "block"), timeout)

    def read_block(self, timeout: float = -1) -> bytes:
        """Read one IEEE 488.2 block without sending."""
        return self._plain_read(lambda t: self._read(self._block_finder(), t, "block"),
                                timeout)

    @_stoppable
    def query_values(self, command: str, fmt: str = "ASCII", big_endian: bool = False,
                     separator: str = ",", converter=float, container=list,
                     timeout: float = -1):
        """Query a list of numbers.

        fmt="ASCII": one text line split at `separator`, each item converted
                     by `converter` (float; e.g. int).
        fmt=struct code ("b", "B", "h", "H", "i", "I", "f", "d", ...): an
                     IEEE 488.2 binary block of such numbers; byte order by
                     `big_endian` (SCPI FORM:BORD NORM = big endian, SWAP =
                     little endian; check the instrument's default).
        container    applied to the list, e.g. numpy.array (NumPy is not
                     required by this module)."""
        if str(fmt).upper() == "ASCII":
            line = self.query(command, timeout=timeout)
            items = [x for x in line.split(separator) if x.strip()]
            try:
                values = [converter(x.strip()) for x in items]
            except ValueError as e:
                raise ExceptionInstrComm(f"query_values: cannot convert {line!r}: {e}",
                                         command)
            return container(values)
        size = struct.calcsize(fmt)
        raw = self.query_block(command, timeout=timeout)
        if len(raw) % size:
            raise ExceptionInstrCommProtocol(f"query_values: block of {len(raw)} bytes is "
                                             f"not a multiple of {size} ({fmt})",
                                             command, raw)
        order = ">" if big_endian else "<"
        values = list(struct.unpack(f"{order}{len(raw) // size}{fmt}", raw))
        return container(values)

    def idn(self) -> str:
        """Return the answer to *IDN? (manufacturer, model, serial, firmware)."""
        return self.query("*IDN?")

    # =========================================================================
    # Public API: IEEE 488.2 / GPIB control
    # =========================================================================
    def _control(self, name: str, func, *args):
        """Run a control operation (no data bytes) under the lock."""
        with self._lock:
            self._need_open()
            self._log("CTRL", name.encode("ascii"))
            return self._port_call(func, *args)

    def read_stb(self) -> int:
        """Serial poll: return the status byte (STB_MAV 16, STB_ESB 32,
        STB_RQS 64, other bits are instrument specific). Not available on
        serial ports (raises ExceptionInstrComm)."""
        return self._control("STB", self._port.read_stb)

    def clear(self):
        """Device Clear (GPIB SDC, USBTMC INITIATE_CLEAR, VXI-11 device_clear):
        the instrument empties its input and output queues. Also empties the
        module's receive buffer."""
        with self._lock:
            self._control("CLEAR", self._port.clear)
            self._log("DROP", self._clear_rx())

    def trigger(self):
        """Trigger the instrument (GPIB Group Execute Trigger, USBTMC TRIGGER,
        VXI-11 device_trigger)."""
        self._control("TRIGGER", self._port.trigger)

    @_stoppable
    def wait_srq(self, timeout: float = -1) -> int:
        """Wait for a Service Request, interruptibly in slices; return the
        status byte read by the following serial poll (it clears the
        request). Raises ExceptionInstrCommTimeout or ...Aborted."""
        with self._lock:
            self._need_open()
            self._check_abort()
            t = self._timeout if timeout == -1 else _seconds(timeout, "timeout")
            deadline = None if t is None else time.monotonic() + t
            while True:
                self._check_abort()
                if self._port_call(self._port.wait_srq, _SLICE):
                    return self._control("STB", self._port.read_stb)
                if deadline is not None and time.monotonic() >= deadline:
                    raise ExceptionInstrCommTimeout(f"no service request within {t:.3g} s")

    def remote(self):
        """Assert REN and address the instrument (remote state)."""
        self._control("REMOTE", self._port.ren, "REMOTE")

    def local(self):
        """Go To Local: return the front panel to the operator."""
        self._control("LOCAL", self._port.ren, "LOCAL")


# *****************************************************************************
# Interactive console:  python -m pyinstrcomm ADDRESS [baudrate] [options]
#                       python -m pyinstrcomm list
# *****************************************************************************
_CONSOLE_HELP = """\
Each typed line is sent with tx_term; everything received within the
timeout is printed (text and hex). Console commands:
  :hex 02 41 03      send raw bytes given in hex
  :query TEXT        full transaction (echo/ACK settings) and its response
  :block TEXT        query an IEEE 488.2 block, print its size and start
  :stb               serial poll (status byte)         | GPIB, USB
  :clear             Device Clear                      | and TCPIP
  :trg               trigger                           | devices
  :local / :remote   REN control                       | only
  :list              list serial ports and VISA devices
  :quit              end
"""


def _print_devices(backend):
    for address, transport, description in list_devices(backend):
        print(f"  {address:<45} {transport:<7} {description}")
    print(f"  VISA library: {visa_library(backend) or 'not found (serial ports only)'}")


def console(argv=None) -> None:
    """Interactive console (used by ``python -m pyinstrcomm``); `argv` are the
    command line arguments without the program name (None = sys.argv)."""
    import argparse
    ap = argparse.ArgumentParser(prog="pyinstrcomm", description="InstrComm console")
    ap.add_argument("address", help='COM3, /dev/ttyUSB0, URL, GPIB0::22::INSTR, '
                                    'VISA alias, SIM, or "list"')
    ap.add_argument("baudrate", nargs="?", type=int, default=9600)
    ap.add_argument("--backend", default="", help='VISA: "" NI-VISA, "@py", "@sim"')
    ap.add_argument("--parity", default="N")
    ap.add_argument("--stopbits", type=float, default=1)
    ap.add_argument("--tx-term", default="CR")
    ap.add_argument("--rx-term", default="LF")
    ap.add_argument("--echo", default="OFF")
    ap.add_argument("--wait", default="SLICED")
    ap.add_argument("--timeout", type=float, default=1.0)
    ap.add_argument("--idle", type=float, default=0.2,
                    help="pause that ends a printed reply (s)")
    a = ap.parse_args(argv)
    if a.address.lower() == "list":
        _print_devices(a.backend)
        return
    stop = 1.5 if a.stopbits == 1.5 else int(a.stopbits)
    s = InstrComm(a.address, backend=a.backend, baudrate=a.baudrate,
                  parity=a.parity, stopbits=stop, tx_term=a.tx_term,
                  rx_term=a.rx_term, echo=a.echo, wait=a.wait,
                  timeout=a.timeout, log=print_log)
    s.open()
    print(f"{s}\n{_CONSOLE_HELP}")
    try:
        while True:
            try:
                line = input("> ")
            except EOFError:
                break
            try:
                if line.startswith(":quit"):
                    break
                elif line.startswith(":list"):
                    _print_devices(a.backend)
                elif line.startswith(":hex"):
                    data = bytes.fromhex(line[4:])
                    s.flush_input()
                    s._log("TX", data)
                    s._write_port(data)
                    s.read_available(a.idle)
                elif line.startswith(":query"):
                    print(repr(s.query(line[6:].strip())))
                elif line.startswith(":block"):
                    d = s.query_block(line[6:].strip())
                    print(f"{len(d)} bytes: {_show(d[:32])}")
                elif line.startswith(":stb"):
                    stb = s.read_stb()
                    print(f"STB = {stb} (0x{stb:02X})")
                elif line.startswith(":clear"):
                    s.clear()
                elif line.startswith(":trg"):
                    s.trigger()
                elif line.startswith(":local"):
                    s.local()
                elif line.startswith(":remote"):
                    s.remote()
                else:
                    data = s._encode(line) + s._tx_term
                    s.flush_input()
                    s._log("TX", data)
                    s._write_port(data)
                    s.read_available(a.idle)
            except (ExceptionInstrComm, ValueError) as e:
                print(f"ERROR {type(e).__name__}: {e}")
    except KeyboardInterrupt:
        pass
    finally:
        s.close()


if __name__ == "__main__":
    console(sys.argv[1:])
