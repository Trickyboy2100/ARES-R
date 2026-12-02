"""Run the reviewed site overlay with the additive dryer catalog."""
import hashlib
import os
from pathlib import Path

from console_adapter import install as install_dryer_catalog

original = Path(os.environ['ARES_DRYER_BASE_OVERLAY'])
payload = original.read_bytes()
if hashlib.sha256(payload).hexdigest() != os.environ['ARES_DRYER_BASE_SHA256']:
    raise RuntimeError('DRYER_BASE_OVERLAY_CHANGED')

boundary = "os.chdir(site)\n"
source = payload.decode('utf-8')
if source.count(boundary) != 1:
    raise RuntimeError('DRYER_BASE_OVERLAY_BOUNDARY_CHANGED')
source = source.replace(
    boundary,
    'ares_r.demos.console.DemoConsole = install_dryer_catalog(ares_r.demos.console.DemoConsole)\n'
    + boundary,
)
exec(compile(source, str(original), 'exec'), {
    '__name__': '__main__',
    '__file__': str(original),
    'install_dryer_catalog': install_dryer_catalog,
})
