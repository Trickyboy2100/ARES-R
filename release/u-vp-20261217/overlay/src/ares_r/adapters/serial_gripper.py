"""Inspire/因时 gripper serial adapter."""

import os
import struct
from typing import Dict
from ..interfaces import Gripper
from ..models import DeviceState

try:
    import serial
except ImportError:  # reported clearly when this adapter is selected
    serial = None


class SerialGripper(Gripper):
    FORCE_MIN_RAW = 100
    FORCE_MAX_RAW = 1000
    # EG2-4X2 Modbus map confirmed by readback on both installed grippers.
    _FORCE_REGISTER = 12

    def __init__(self, name: str, config: Dict[str, object]) -> None:
        self.name = name
        self.port = str(config["port"])
        self.baudrate = int(config.get("baudrate", 115200))
        self.device_id = int(config.get("device_id", 1))
        self.min_position = int(config.get("min_position", 0))
        self.max_position = int(config.get("max_position", 1000))
        self._last_position = None

    @staticmethod
    def _checksum(data: bytes) -> int:
        return sum(data) & 0xFF

    def _frame(self, command: int, data: bytes = b"") -> bytes:
        body = bytes([self.device_id, len(data) + 1, command]) + data
        return bytes([0xEB, 0x90]) + body + bytes([self._checksum(body)])

    def _exchange(self, frame: bytes, response_length: int, **serial_options) -> bytes:
        if serial is None:
            raise RuntimeError("pyserial is required; activate the dope3.8 environment")
        try:
            with serial.Serial(self.port, self.baudrate, timeout=1.0, **serial_options) as stream:
                stream.reset_input_buffer()
                stream.write(frame)
                response = stream.read(response_length)
        except PermissionError as exc:
            raise RuntimeError("permission denied for %s; user must belong to dialout" % self.port) from exc
        if len(response) != response_length:
            raise RuntimeError("%s gripper response length %d, expected %d" % (self.name, len(response), response_length))
        return response

    @staticmethod
    def _modbus_crc(payload: bytes) -> bytes:
        crc = 0xFFFF
        for byte in payload:
            crc ^= byte
            for _ in range(8):
                crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
        return struct.pack("<H", crc)

    def _force_exchange(self, function: int, value: int, length: int) -> bytes:
        request = struct.pack(">BBHH", self.device_id, function, self._FORCE_REGISTER, value)
        reply = self._exchange(request + self._modbus_crc(request), length,
                               write_timeout=1.0, exclusive=True)
        if reply[:2] != request[:2] or reply[-2:] != self._modbus_crc(reply[:-2]):
            raise RuntimeError("夹爪力度应答校验失败")
        return reply

    def force_setting(self) -> int:
        reply = self._force_exchange(0x03, 1, 7)
        if reply[2] != 2:
            raise RuntimeError("夹爪力度回读格式错误")
        raw = struct.unpack(">H", reply[3:5])[0]
        if not 0 <= raw <= self.FORCE_MAX_RAW:
            raise RuntimeError("夹爪力度回读超出设备设定范围")
        return raw

    def set_force(self, raw: int) -> None:
        if type(raw) is not int or not self.FORCE_MIN_RAW <= raw <= self.FORCE_MAX_RAW:
            raise ValueError("夹爪力设定必须是 100–1000 的整数")
        reply = self._force_exchange(0x06, raw, 8)
        expected = struct.pack(">HH", self._FORCE_REGISTER, raw)
        if reply[2:6] != expected:
            raise RuntimeError("夹爪力度写入应答与请求不一致")

    def move_to(self, position: int) -> None:
        if position < self.min_position or position > self.max_position:
            raise ValueError("position must be between %d and %d" % (self.min_position, self.max_position))
        self._exchange(self._frame(0x54, struct.pack("<H", position)), 7)

    def position(self) -> int:
        response = self._exchange(self._frame(0xD9), 8)
        if (response[:2] != b"\xee\x16" or response[2] != self.device_id
                or response[3:5] != b"\x03\xd9"
                or response[-1] != self._checksum(response[2:-1])):
            raise RuntimeError("GRIPPER_POSITION_INVALID_FRAME: " + response.hex())
        raw = int.from_bytes(response[5:7], "little")
        # Onsite 2026-12-10: closed right gripper alternates valid 0 / 0xffff.
        # Handle only the observed -1 boundary; never clamp arbitrary bad data.
        normalized = 0 if raw == 0xffff and self.min_position == 0 else raw
        self.position_diagnostic = dict(wire_raw=raw, frame_hex=response.hex(),
            zero_boundary_normalized=(normalized != raw))
        if not self.min_position <= normalized <= self.max_position:
            raise RuntimeError("GRIPPER_POSITION_OUT_OF_RANGE: %d" % raw)
        self._last_position = normalized
        return self._last_position

    def open(self) -> None:
        self.move_to(self.max_position)

    def close(self) -> None:
        self.move_to(self.min_position)

    def has_object(self) -> bool:
        return self.position() > self.min_position

    def stop(self) -> None:
        self._exchange(self._frame(0x16), 6)

    def state(self) -> DeviceState:
        exists = os.path.exists(self.port)
        accessible = exists and os.access(self.port, os.R_OK | os.W_OK)
        detail = "%s; %s" % (self.name, self.port)
        if self._last_position is None:
            detail += "; position=not read"
        else:
            detail += "; position=%d" % self._last_position
        if exists and not accessible: detail += "; permission denied"
        return DeviceState(exists, accessible and serial is not None, detail)
