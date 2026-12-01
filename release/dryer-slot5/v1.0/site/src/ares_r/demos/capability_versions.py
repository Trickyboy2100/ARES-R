"""Per-capability immutable profile selection; no hardware or auto switching."""
import hashlib,json,re
from pathlib import Path

def versions(root,code):
 if not re.fullmatch(r'[A-Za-z0-9_-]+',code):raise ValueError('INVALID_CAPABILITY_CODE')
 return json.loads((Path(root)/'demos/capability_versions'/(code+'.json')).read_text())

def resolve_version(root,code,version=None):
 root=Path(root).resolve();registry=versions(root,code);requested=version or registry['default_version']
 row=next((r for r in registry['versions'] if r['version']==requested),None)
 if row is None:raise ValueError('UNKNOWN_CAPABILITY_VERSION')
 folder=(root/row['profile_dir']).resolve()
 if root/'demos' not in folder.parents:raise ValueError('VERSION_PROFILE_OUTSIDE_REPOSITORY')
 calibration=json.loads((folder/'calibration.json').read_text())
 if hashlib.sha256((folder/'parameters.json').read_bytes()).hexdigest()!=calibration['parameters_sha256']:raise ValueError('VERSION_PROFILE_CHANGED')
 return dict(row,profile_dir=str(folder),parameters_sha256=calibration['parameters_sha256'])
