"""Bounded framing for the observed Epic ID3 command, isolated to dryer V1.2."""
import re
import socket
import time

from ares_r.adapters.epic import EpicClient

COMMAND = '320,2,3,1,1,0'
# Deployed ID3 emits one Cartesian waypoint and six fixed five-decimal values.
# With no delimiter, accept only that observed wire shape. Other formats need
# a configured terminator or peer EOF before the canonical parser is invoked.
_FIXED_POSE = re.compile(rb'320,0,1,(?:-?[0-9]+,){9}(?:[+-]?[0-9]+\.[0-9]{5},){5}[+-]?[0-9]+\.[0-9]{5}')
_ERROR = re.compile(rb'000,[0-9]{4}(?:,[0-9]+)?')


def receive(sock, timeout, terminator=b'', clock=time.monotonic):
    deadline = clock() + timeout
    data = bytearray()
    while True:
        remaining = deadline - clock()
        if remaining <= 0:
            raise TimeoutError('EPIC_RESPONSE_INCOMPLETE_TIMEOUT' if data else 'EPIC_RESPONSE_TIMEOUT')
        # Error frames may have an optional suffix. They are terminal failures,
        # so wait briefly for that suffix for diagnostic completeness.
        error_ready = not terminator and _ERROR.fullmatch(bytes(data).strip())
        sock.settimeout(min(remaining, .15) if error_ready else remaining)
        try:
            chunk = sock.recv(4096)
        except socket.timeout as error:
            if error_ready:
                break
            code = 'EPIC_RESPONSE_INCOMPLETE_TIMEOUT' if data else 'EPIC_RESPONSE_TIMEOUT'
            raise TimeoutError(code) from error
        if not chunk:
            if not data:
                raise ConnectionError('EPIC_EMPTY_RESPONSE')
            if terminator and not data.endswith(terminator):
                raise ValueError('EPIC_RESPONSE_MISSING_TERMINATOR')
            if not terminator and not (_FIXED_POSE.fullmatch(bytes(data).strip())
                                       or _ERROR.fullmatch(bytes(data).strip())):
                raise ValueError('EPIC_RESPONSE_INCOMPLETE_OR_UNSUPPORTED_EOF')
            break
        data.extend(chunk)
        if len(data) > 16384:
            raise ValueError('EPIC_RESPONSE_TOO_LARGE')
        if terminator and terminator in data:
            frame, _, extra = data.partition(terminator)
            if not frame.strip() or extra.strip():
                raise ValueError('EPIC_RESPONSE_INVALID_FRAME_BOUNDARY')
            data = frame
            break
        if not terminator and _FIXED_POSE.fullmatch(bytes(data).strip()):
            break
    return bytes(data).decode('ascii').strip()


class DryerEpicClient(EpicClient):
    def _exchange(self, command):
        if command.strip() != COMMAND:
            raise ValueError('DRYER_V12_EXPECTS_EPIC_ID3')
        self._connect()
        self.sock.sendall(command.encode('utf-8'))
        return receive(self.sock, self.timeout, self.terminator.encode('utf-8'))
