"""Configuration-only right sieve offsets. No robot, Epic or DMP runtime dependency."""
import json
import os
import tempfile
import time

from . import offset_version_store as store

# Navigation names, never legacy ROS aliases. Each detection defines its own axes.
DATUM = {'fetch': 11, 'place': 2}


def reference(operation):
    if operation not in DATUM:
        raise ValueError('未知 D2 操作')
    return dict(station='D2', target='RIGHT_SIEVE', operation=operation,
                datum='LEFT_TRAY_REFERENCE', epic_id=DATUM[operation], space=2, camera=1)


def geometry(ref, offsets):
    if not isinstance(ref, dict) or ref != reference(ref.get('operation')):
        raise ValueError('D2 基准无效')
    return dict(schema=1, frame='DETECTION', units='m,rad', reference=ref,
                offsets=store.vector6(offsets), execution_bound=False)


class D2Offsets:
    """One selection per operation, serialized by OperationsRegistry._locked()."""
    def __init__(self, registry, operation):
        self.ref = reference(operation)
        self.root = registry.path.parent / 'd2-offsets' / operation
        self.folder = self.root / 'versions'
        self.pointer = self.root / 'selection.json'

    def selection(self):
        if not self.pointer.exists():
            return 0, None
        doc = json.loads(self.pointer.read_text())
        if (doc['reference'] != self.ref or type(doc['revision']) is not int
                or doc['revision'] < 1 or not isinstance(doc['selected'], str)):
            raise ValueError('D2 选用记录异常')
        return doc['revision'], doc['selected']

    def catalog(self):
        rows, invalid = store.catalog_files(self.folder, geometry, self.ref)
        revision, selected = self.selection()
        if selected and not any(v['id'] == selected and v['compatible'] for v in rows):
            raise ValueError('选用的 D2 偏置版本缺失或校验失败')
        return dict(reference=self.ref, selected=selected, revision=revision,
                    versions=rows, invalid=invalid, execution_bound=False)

    def update(self, action, body):
        revision, selected = self.selection()
        if (type(body.get('expected_revision')) is not int or body['expected_revision'] != revision
                or body.get('reference') != self.ref):
            raise ValueError('D2 版本或基准已变化，请刷新后核对')
        if action == 'd2_save':
            if body.get('offset_frame') != 'DETECTION':
                raise ValueError('D2 仅支持对应检测参考系')
            model = geometry(self.ref, body['offset_m_rad'])
            row = store.save_file(self.folder, model, body['name'], revision, selected, geometry)
        elif action == 'd2_select':
            row = store.read_file(self.folder, body['version'], geometry)
            if row['reference'] != self.ref or body.get('confirmation') != 'SELECT ' + row['id']:
                raise ValueError('请明确选用对应取放基准下的版本')
            if row['id'] != selected:
                doc = dict(reference=self.ref, selected=row['id'], revision=revision+1,
                           previous=selected, selected_at_unix=time.time(), execution_bound=False)
                fd, temp = tempfile.mkstemp(dir=self.root, prefix='.select-')
                try:
                    with os.fdopen(fd, 'w') as stream:
                        json.dump(doc, stream, indent=2, allow_nan=False)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temp, self.pointer)
                finally:
                    if os.path.exists(temp):
                        os.unlink(temp)
        else:
            raise ValueError('D2 仅允许保存和选用配置')
        return dict(version=row['id'], catalog=self.catalog(), execution_bound=False)


def catalogs(registry):
    result = {}
    for operation in DATUM:
        try:
            result[operation] = D2Offsets(registry, operation).catalog()
        except (KeyError, OSError, TypeError, ValueError):
            # Damage to one isolated draft library must not disable B or the other operation.
            result[operation] = dict(blocker='版本记录异常，请核对文件', execution_bound=False)
    return result
