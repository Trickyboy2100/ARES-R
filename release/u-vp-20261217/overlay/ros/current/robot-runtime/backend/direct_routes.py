"""ROS revisions and stage contracts for the direct dual-arm utilities."""

DEFAULT_CODE = 'RAWU0-08'

DIRECT_ROUTES = {
    DEFAULT_CODE: {
        'revision': 'DUAL_TRANSFER_DIRECT_V2_1',
        'terminal_state': 'DUAL_STOW_COMPLETED',
        'required_start': None,
        'stages': (('PREPARE_POSITIONS', 'stow'), ('TRANSFER_RESTORE_POSITIONS', 'restore')),
        'title': '转场收臂（双臂）',
    },
    'RAWU0-09': {
        'revision': 'DUAL_TRANSFER_RETURN_DIRECT_V2_1',
        'terminal_state': 'DUAL_TRANSFER_RECOVERY_COMPLETED',
        'required_start': 'restore',
        'stages': (('RETURN_TO_PREPARATION_POSITIONS', 'stow'),),
        'title': '转移后双臂恢复',
    },
}
