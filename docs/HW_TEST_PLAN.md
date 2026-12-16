# Hardware test plan: pyinstrcomm

The unit tests (`python -m unittest discover tests`) check the transaction
logic with the built-in simulator, pyserial with `loop://` and a local TCP
server, and PyVISA with pyvisa-sim and (if installed) the real VISA library
over the same TCP server. This plan checks real serial ports, the NI GPIB
card and real instruments. Record OK / FAIL and a note for every step.

Useful tools:

    python -m pyinstrcomm list                              # serial ports, VISA devices, VISA library
    python -m pyinstrcomm COM3 115200 --rx-term LF          # console with traffic log
    python -m pyinstrcomm GPIB0::22::INSTR --tx-term LF     # the same for GPIB

Items marked **VERIFY** are assumptions that could not be checked without
hardware. The old modules `GenSerial` and `PVSerial` of the
Experiment-Skeleton-System project may be removed when sections 1-4 pass.

## 1. Choice of the library

| # | Action | Expected |
|---|--------|----------|
| 1.1 | `list` on a computer without NI software | serial ports; "VISA library: not found (serial ports only)" |
| 1.2 | `InstrComm("GPIB0::22::INSTR").open()` on the same computer | `ExceptionInstrComm` "cannot load the VISA library (NI-VISA is needed ...)" |
| 1.3 | `list` on the computer with the GPIB card | serial ports, the GPIB instruments, path of the VISA library |
| 1.4 | the same serial device on both computers | `transport == "SERIAL"`, the same responses |
| 1.5 | an alias defined in NI MAX: `InstrComm("<alias>").open()` | opens, `transport == "VISA"` |

## 2. Serial port (USB-RS232 adapter, pins 2-3 connected on the DB9)

| # | Action | Expected |
|---|--------|----------|
| 2.1 | `InstrComm("COMx", tx_term="LF", rx_term="LF").open()`, `query("HELLO")` | `"HELLO"` (the loop returns the command) |
| 2.2 | baudrate 9600, 115200, 921600; `configure(baudrate=...)` on the open port | `"HELLO"` |
| 2.3 | `echo="CHAR"`, `write("ABC")` | passes |
| 2.4 | `query_frame(b"\x00\x01\x02")` with `Frame(start=b"\x02", length="B", checksum="CRC16_MODBUS", end=b"\x03")` | `b"\x00\x01\x02"` |
| 2.5 | disconnect the loop, `query("X")` with `timeout=0.5` | `ExceptionInstrCommTimeout` after about 0.5 s |
| 2.6 | `timeout=None`, `query("X")` in a thread, `abort()` from the main thread | `ExceptionInstrCommAborted` within about 0.1 s |
| 2.7 | same as 2.6 with Ctrl+C in the console (`:query X`) | KeyboardInterrupt, port still usable |
| 2.8 | open the port twice (two programs) | second `open()` raises `ExceptionInstrComm` with the OS message |
| 2.9 | pull the USB adapter out during `query` | `ExceptionInstrComm` "port error", no hang |
| 2.10 | `rtscts=True` with RTS-CTS not connected, `write_bytes(b"x" * 10000)` | `ExceptionInstrCommTimeout` (write timeout) **VERIFY** (driver dependent) |
| 2.11 | 2.1-2.6 with the VISA name `ASRLx::INSTR` | the same results, `transport == "VISA"` |

## 3. Serial devices

| # | Action | Expected |
|---|--------|----------|
| 3.1 | CRDS laser: `InstrComm("COMx", baudrate=115200, tx_term="CR", rx_term="LF", error_pattern=r"^E", log=print_log)`, a query command | its value; the log shows CR LF or LF only **VERIFY** |
| 3.2 | an invalid command | `ExceptionInstrCommDevice` with the laser's error text |
| 3.3 | 1000 queries in a loop | no error, no shift of answers |
| 3.4 | echo device: send a command in the console, look at the log | whole line or per character, CR / CR LF / nothing **VERIFY** |
| 3.5 | `echo="LINE"` or `"CHAR"` according to 3.4, `query(...)` | the response, echo checked |
| 3.6 | ACK/NAK device: valid and invalid command in the console | codes and their position, error text after NAK **VERIFY** |
| 3.7 | `ack=..., nak=..., ack_position=...` according to 3.6, valid and invalid command | passes / `ExceptionInstrCommNak` with `detail` |
| 3.8 | ACK/ENQ device (vacuum gauge controller): `ack=b"\x06", nak=b"\x15", after_ack=b"\x05", rx_term="CRLF"` | the measured value |
| 3.9 | `retries=2` with a harmless query, cable shortly disconnected | the query succeeds after reconnecting within the retries |
| 3.10 | binary device: `Frame(...)` according to its manual, `query_frame(...)` | payload of the reply; checksum byte order **VERIFY** (`checksum_format` `<H` or `>H`) |

## 4. GPIB instrument (SCPI, NI GPIB card, NI-488.2)

| # | Action | Expected |
|---|--------|----------|
| 4.1 | `InstrComm("GPIB0::<addr>::INSTR", tx_term="LF").open()`, `idn()` | the identification; `kind == "MESSAGE"` |
| 4.2 | `log=print_log`: LF + EOI or EOI only? | note it; `rx_term="NONE"` must work in both cases |
| 4.3 | 1000 x `query("*IDN?")`, measure the time | no error; note ms per query |
| 4.4 | a slow query (long integration time), `timeout` long enough | the value; `SYST:ERR?` reports no error (no -410/-420 caused by the repeated 0.1 s probe reads) **VERIFY** |
| 4.5 | same as 4.4 with `abort()` from another thread while waiting | `ExceptionInstrCommAborted` within about 0.1 s; the next `idn()` works **VERIFY** |
| 4.6 | `query("NOTHING")` (no reply), `timeout=0.5` | `ExceptionInstrCommTimeout`; note `SYST:ERR?` **VERIFY** |
| 4.7 | `read_stb()` before and after a query whose reply has not been read | bit 4 (MAV, 16) set only with a pending reply |
| 4.8 | `wait="MAV"` and 4.3/4.4 | same results; note the time per query |
| 4.9 | `write("*SRE 16")`, `wait="SRQ"`, a query | the value; `wait_srq()` after `write("<query>")` returns STB with bits 4 and 6 |
| 4.10 | `*ESE 1; *SRE 32`, a long operation with `*OPC`, `wait_srq(30)` | returns when the operation completes; abort works |
| 4.11 | `clear()` during a long measurement | next `idn()` works |
| 4.12 | `trigger()` with `TRIG:SOUR BUS` | one reading is taken |
| 4.13 | `remote()`, `local()` | REM indicator on / off |
| 4.14 | `query_block(...)` of a large transfer, then again with `abort()` | the announced length; with abort Device Clear is sent and the next `idn()` works |
| 4.15 | `query_values(..., fmt="f" or "d", big_endian=...)` | correct numbers; note the default byte order **VERIFY** |
| 4.16 | instrument switched off, `idn()` | an exception, no hang |
| 4.17 | two objects on two GPIB addresses used from two threads | both work |

## 5. Other connections (if available)

| # | Action | Expected |
|---|--------|----------|
| 5.1 | USBTMC instrument `USB0::...::INSTR`: steps 4.1, 4.4, 4.7, 4.14 | as on GPIB |
| 5.2 | LAN instrument `TCPIP0::<ip>::inst0::INSTR` (VXI-11): steps 4.1, 4.4, 4.14 | as on GPIB |
| 5.3 | LAN instrument `socket://<ip>:5025` (no VISA) and `TCPIP0::<ip>::5025::SOCKET`, `rx_term="LF"`: `idn()`, a large `query_block`, a query after a timeout | the same results (both verified against a local TCP server only) |
