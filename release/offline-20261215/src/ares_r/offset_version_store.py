"""Content-addressed offset files shared by the independent B and D registries."""
import hashlib
import json
import math
import os
import re
import tempfile
import time

def digest(data):
    encoded = json.dumps(data, sort_keys=True, allow_nan=False, separators=(',', ':'))
    return hashlib.sha256(encoded.encode()).hexdigest()


def vector6(value):
    if (not isinstance(value, list) or len(value) != 6 or
            not all(type(x) in (float, int) and math.isfinite(x) for x in value)):
        raise ValueError('需要六个有限数值')
    return [float(x) for x in value]


def save_file(folder, model, name, revision, parent, geometry):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or not name.isprintable():
        raise ValueError('版本名需为 1 至 64 个可见字符')
    key = digest(model)
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / (key + '.json')
    if file.exists():
        return read_file(folder, key, geometry)
    data = dict(id=key, name=name.strip(), source_revision=revision, parent=parent,
                created_at_unix=time.time(), **model)
    fd, temp = tempfile.mkstemp(dir=folder, prefix='.saving-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp, file)  # Atomic, never replace an existing version.
        directory = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        os.unlink(temp)
    return data


def read_file(folder, key, geometry):
    if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{64}', key):
        raise ValueError('版本编号无效')
    path = folder / (key + '.json')
    if path.is_symlink() or not path.is_file():
        raise ValueError('找不到偏置版本')
    data = json.loads(path.read_text())
    model = geometry(data['reference'], data['offsets'])
    if (not isinstance(data.get('name'), str) or type(data.get('created_at_unix')) not in (int,float) or
            not math.isfinite(data['created_at_unix']) or data['id'] != key or digest(model) != key or
            any(data.get(k) != v for k, v in model.items())):
        raise ValueError('版本内容或坐标系校验失败')
    return data


def catalog_files(folder, geometry, reference):
    items, damaged = [], []
    for path in folder.glob('*.json'):
        try:
            row = read_file(folder, path.stem, geometry)
            row['compatible'] = row['reference'] == reference
            items.append(row)
        except (ValueError, KeyError, TypeError, OSError, OverflowError):
            damaged.append(path.stem)
    items.sort(key=lambda i: i['created_at_unix'], reverse=True)
    return items, damaged
