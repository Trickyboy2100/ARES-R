"""Bind the shared DMP tray runner to the per-action Epic profile."""
import json
from pathlib import Path

from ares_r.adapters.epic import EpicClient
from epic_id3 import receive

class DmpEpicClient(EpicClient):
    def __init__(self, config, command):
        super().__init__(config)
        self.command = command

    def _exchange(self, command):
        if command != self.command:
            raise ValueError('DMP_EPIC_COMMAND_MISMATCH')
        self._connect()
        self.sock.sendall(command.encode('utf-8'))
        return receive(self.sock, self.timeout, self.terminator.encode('utf-8'))


