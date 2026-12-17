"""Read-only catalog and request correlation for the shared ROS1 Action."""

import hashlib
import json


def _read(path):
    return json.loads(path.read_text())


def contract_status(row, resolve):
    """Check registration by evaluating the Action contract without dispatching a goal."""
    goal = dict(block_id=row['block_id'], expected_profile_revision=row['expected_profile_revision'],
                request_id='read-only-catalog-check',
                target_id_or_slot_id=str(row['target_id_or_slot_id']),
                onsite_observer_confirmed=True, prepared_environment_confirmed=True,
                payload_session_id='')
    try:
        resolve(goal)
    except ValueError as error:
        if str(error) != 'PAYLOAD_SESSION_REQUIRED':
            return str(error)
        try:
            resolve(dict(goal, payload_session_id='catalog-check'))
            return 'PAYLOAD_SESSION_REQUIRED'
        except (ValueError, PermissionError) as error:
            return str(error)
    except PermissionError as error:
        return str(error)
    return None


def current_routes(site):
    manifest = _read(site/'ros/current/BLOCKS.json')
    registry = _read(site/'config/ros_function_registry.json')
    published = {entry['block_id']: entry for entry in manifest['blocks']}
    offline = {entry['block_id']: entry for entry in manifest.get('offline_preparation', [])}
    rows = {}
    for entry in registry['functions']:
        definition = entry['block']
        code = definition['block_id']
        active = published.get(code)
        error = ''
        if code in offline:
            active, error = offline[code], 'OFFLINE_PREPARATION_ONLY'
        elif not active:
            error = 'NO_RUNTIME_BINDING'
        elif code.startswith('RD') and any(active.get(key) != definition.get(key)
                for key in ('name', 'expected_profile_revision', 'epic_id')):
            active, error = definition, 'DMP_STATION_BINDING_PENDING'
        rows[code] = (dict(active or definition), error)
    return manifest['release'], rows


def require_current(routes, code, revision=None):
    if code not in routes:
        raise ValueError('UNKNOWN_SLOT_BLOCK')
    row, error = routes[code]
    if error:
        raise ValueError(error)
    if revision is not None and row.get('expected_profile_revision') != revision:
        raise ValueError('PROFILE_REVISION_MISMATCH')
    return row


def delivered(site, row):
    # Display metadata only. Never change callability, authorization or routing.
    if row.get('delivery_state') != 'DELIVERED':
        return False
    try:
        index = _read(site / row['acceptance_reference'])
        proof = index['blocks'][row['block_id']]
        return (index['release'] == (site/'ros/current').resolve().name
                and proof['delivery_state'] == 'DELIVERED'
                and proof['revision'] == row['expected_profile_revision']
                and proof['runner_build'] == row['runner_build']
                and proof['terminal'] == row['success_terminal_state']
                and bool(proof['sha256'])
                and all(hashlib.sha256((site/name).read_bytes()).hexdigest() == value
                        for name, value in proof['sha256'].items()))
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return False


def build_catalog(site, backend_resolve, check=None):
    release, routes = current_routes(site)
    functions = []
    for code, (row, error) in routes.items():
        if not error:
            error = contract_status(row, backend_resolve)
        if not error and check:
            try:
                check(row)
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                error = str(exc)
        status = 'DELIVERED' if delivered(site, row) else 'AVAILABLE_FOR_TEST'
        if row.get('delivery_state') == 'DELIVERED' and status != 'DELIVERED':
            row.update(delivery_state='PENDING_PHYSICAL_COMMISSIONING')
        if error:
            status = 'OFFLINE_PREPARATION' if error == 'OFFLINE_PREPARATION_ONLY' else 'PENDING_BINDING'
        row.update(status=status, callable=not error, reason=error or '')
        functions.append(row)
    return dict(interface='ARES-R ROS1', production_release=release, functions=functions)


def request_status(console, request_id):
    if not isinstance(request_id,str) or not 1 <= len(request_id) <= 128:
        raise ValueError('REQUEST_ID_REQUIRED')
    key = hashlib.sha256(request_id.encode()).hexdigest()
    index = console.root/'worklog/runtime/slot-ros-requests'/f'{key}.json'
    with console.lock:
        if not index.is_file():
            return dict(request_id=request_id,state='REQUEST_NOT_FOUND')
        entry = _read(index)
        goal = entry['goal']
        if goal.get('request_id') != request_id:
            raise RuntimeError('REQUEST_ID_BINDING_MISMATCH')
        run_id = entry.get('run_id')
        if not run_id and console.job.get('request_id') == request_id and console.job.get('alias') == goal.get('alias'):
            run_id = console.job.get('run_id')
        if not run_id:
            return dict(request_id=request_id,state='REQUEST_RESERVED_UNCERTAIN')
        job = console.slot_status(run_id)
        if job.get('request_id') != request_id:
            raise RuntimeError('REQUEST_RUN_BINDING_MISMATCH')
        public = ('run_id','execution_build','state','stage','payload_state','result','slot_events','recovery_blocker')
        binding = ('block_id','expected_profile_revision','target_id_or_slot_id','payload_session_id')
        return dict(request_id=request_id,goal_binding={key:goal.get(key,'') for key in binding},
                    **{key:job[key] for key in public if key in job})
