"""pyinstrcomm - command/response communication with laboratory instruments
over serial ports (pyserial) and GPIB, USB and LAN (PyVISA).

    from pyinstrcomm import InstrComm

    with InstrComm("COM3", baudrate=115200) as laser:
        print(laser.query("GL?"))

The address decides which library is used. See ``pyinstrcomm.instrcomm`` for
the complete description of the settings and of the transaction.
"""
from .instrcomm import (
    InstrComm, Frame, SimDevice, transport_of, list_devices, list_ports,
    list_resources, visa_library, print_log, hexdump, ieee_block, sum8, lrc8,
    xor8, crc16_modbus, crc16_ccitt, crc32, STB_MAV, STB_ESB, STB_RQS,
    ExceptionInstrComm, ExceptionInstrCommTimeout, ExceptionInstrCommEcho,
    ExceptionInstrCommNak, ExceptionInstrCommProtocol,
    ExceptionInstrCommDevice, ExceptionInstrCommFrame,
    ExceptionInstrCommAborted)

__all__ = [
    "InstrComm", "Frame", "SimDevice", "transport_of", "list_devices",
    "list_ports", "list_resources", "visa_library", "print_log", "hexdump",
    "ieee_block", "sum8", "lrc8", "xor8", "crc16_modbus", "crc16_ccitt",
    "crc32", "STB_MAV", "STB_ESB", "STB_RQS", "ExceptionInstrComm",
    "ExceptionInstrCommTimeout", "ExceptionInstrCommEcho",
    "ExceptionInstrCommNak", "ExceptionInstrCommProtocol",
    "ExceptionInstrCommDevice", "ExceptionInstrCommFrame",
    "ExceptionInstrCommAborted"]
__version__ = "0.1.0"
