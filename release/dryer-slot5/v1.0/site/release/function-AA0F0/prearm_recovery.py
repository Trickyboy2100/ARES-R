"""AA0-only recovery for the audited sender's failure before arming.

No controller reset. The caller retains its one-retry bound, cancellation,
Native validation and unchanged start/tool/scene checks.
"""
import math

REASON = ('controller safety gate errcode=4128769 power=1 enabled=1 '
          'estop=0 collision=0 limit=0 drag=0')

def prearm_transient_retry_allowed(events, telemetry, start_rad, tool_id):
    rows = list(events)
    # Audited sender emits snapshot before any servo enable. Only the complete
    # failed/logout trace with no snapshot or other event proves pre-arm exit.
    if len(rows) != 2 or [r.get('event') for r in rows] != ['failed', 'logout']:
        return False
    if rows[0].get('reason') != REASON or rows[1].get('code') != 0:
        return False
    if telemetry.get('errors'):
        return False
    arm = (telemetry.get('arms') or {}).get('right') or {}
    state = arm.get('controller_status') or {}
    if arm.get('tool_id') != tool_id or state.get('errcode') != 0:
        return False
    if any(state.get(k) is not True for k in
           ('powered_on', 'enabled', 'in_position', 'sdk_socket_connected')):
        return False
    if any(state.get(k) is not False for k in
           ('emergency_stop', 'protective_stop', 'drag_mode', 'on_soft_limit')):
        return False
    q = arm.get('joints_rad') or []
    if len(q) != 6 or len(start_rad) != 6:
        return False
    try:
        values = [float(v) for v in list(q) + list(start_rad)]
    except (TypeError, ValueError):
        return False
    return (all(math.isfinite(v) for v in values) and
            max(abs(values[i]-values[i+6]) for i in range(6)) <= math.radians(.02))

def install_prearm_recovery(runner):
    previous = runner.zero_motion_sender_failure
    def allowed(events, telemetry, start_rad, tool_id):
        rows = list(events)
        return (previous(rows, telemetry, start_rad, tool_id) or
                prearm_transient_retry_allowed(rows, telemetry, start_rad, tool_id))
    runner.zero_motion_sender_failure = allowed
