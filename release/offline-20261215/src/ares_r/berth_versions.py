"""Immutable six-berth geometry. Only OperationsRegistry publishes to live slots."""
import json

from . import offset_version_store as store
from .offset_version_store import digest
from .offset_frames import AXIS_REVISION, convert_offset, offset_context

BERTH_IDS = tuple(level + '_' + side for level in ('upper', 'lower')
                  for side in ('left', 'middle', 'right'))
PROFILE = 'right_place_rightmost'
ID3 = '320,2,3,1,1,0'


def reference(root, dryer):
    path = root / 'config/system.json'
    profiles = json.loads(path.read_text())['epic']['task_profiles'] if path.exists() else {}
    profile = profiles.get(PROFILE, {})
    # The manually bound corner used by the operations page is a separate observation.
    return dict(axes=AXIS_REVISION, runner_profile=PROFILE, command=profile.get('command'),
                profile_sha256=digest(profile), anchor_semantics=dryer['anchor_semantics'])


def offsets(values):
    if not isinstance(values, dict) or set(values) != set(BERTH_IDS):
        raise ValueError('需要完整的六个泊位')
    return {key: store.vector6(values[key]) for key in BERTH_IDS}


def complete(dryer):
    return all(dryer['slots'][k].get('offset_m_rad') is not None for k in BERTH_IDS)


def geometry(ref, values):
    return dict(schema=1, frame='DETECTION', units='m,rad', reference=ref, offsets=offsets(values))


def save_file(folder, model, name, revision, parent):
    return store.save_file(folder, model, name, revision, parent, geometry)


def read_file(folder, key):
    return store.read_file(folder, key, geometry)


class BerthVersions:
    """All methods run under the registry's interprocess state lock."""
    def __init__(self, registry, state):
        self.folder = registry.path.parent / 'berth-versions'
        self.dryer = dryer = state['dryer']
        self.revision = state['revision']
        self.ref = reference(registry.root, dryer)
        self.model = self.active = None
        self.blocker = None
        if complete(dryer):
            self.model = geometry(self.ref, {k: dryer['slots'][k]['offset_m_rad'] for k in BERTH_IDS})
            self.active = digest(self.model)
            if any(row.get('offset_frame') != 'DETECTION' or
                   row.get('offset_axes_revision', AXIS_REVISION) != AXIS_REVISION
                   for row in dryer['slots'].values()):
                self.blocker = '现有偏置的坐标约定不一致'
            if dryer.get('offset_version', self.active) != self.active:
                self.blocker = '生效数据或检测配置与版本指纹不一致，请先核对'
        if self.ref['command'] != ID3:
            self.blocker = '执行端 Epic ID3 配置尚未核对'

    def catalog(self):
        items, damaged = store.catalog_files(self.folder, geometry, self.ref)
        return dict(active=self.active, revision=self.revision, versions=items,
                    reference=self.ref, invalid=damaged, blocker=self.blocker)

    def update(self, action, body, state, scene):
        if self.blocker:
            raise ValueError(self.blocker)
        if 'expected_active' not in body or body['expected_active'] != self.active:
            raise ValueError('生效版本已变化，请刷新后重试')
        if self.model:
            save_file(self.folder, self.model, '现场基线 R%d' % self.revision, self.revision, None)
        if action == 'berth_save':
            values = offsets(body['offsets'])
            frame = body['offset_frame']
            context = offset_context(state, scene)
            if (frame == 'BODY' or body.get('source_frame') == 'BODY') and body.get('offset_context_revision') != context['revision']:
                raise ValueError('坐标换算依据已变化，请刷新后重新核对')
            values = {k: convert_offset(v, frame, 'DETECTION', context['R_body_detection'])
                      for k, v in values.items()}
            row = save_file(self.folder, geometry(self.ref, values), body['name'],
                            self.revision, self.active)
            return dict(version=row, applied=False)
        if action != 'berth_activate':
            raise ValueError('unsupported berth action')
        row = read_file(self.folder, body['version'])
        if row['reference'] != self.ref:
            raise ValueError('角点模型或检测配置已变化，禁止跨参考系应用')
        if row['id'] == self.active:
            raise ValueError('该版本已经生效')
        if body.get('confirmation') != 'APPLY ' + row['id']:
            raise ValueError('需手动确认生效版本')
        if any(s.get('reservation') for s in self.dryer['slots'].values()):
            raise ValueError('有泊位已预留，禁止切换版本')
        changes = []
        for key, value in row['offsets'].items():
            slot = self.dryer['slots'][key]
            if slot.get('offset_m_rad') != value:
                changes.append(key)
                slot.update(offset_m_rad=value, offset_frame='DETECTION',
                            offset_input_frame='DETECTION', offset_axes_revision=AXIS_REVISION,
                            calibration_state='CANDIDATE', note='偏置版本 ' + row['name'])
            # Both B runners persist the entire slot in the detection and execution evidence.
            slot.update(offset_version=row['id'], offset_activation_revision=self.revision + 1)
        self.dryer.update(offset_version=row['id'], offset_activation_revision=self.revision + 1)
        return dict(previous=self.active, active=row['id'], changed=changes, applied=True)

