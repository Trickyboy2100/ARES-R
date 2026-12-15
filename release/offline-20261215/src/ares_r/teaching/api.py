"""Single Tools API used by terminal, rosrun and HTTP."""
import json
from pathlib import Path
import shlex
import uuid
from .session import Sessions
from .workflows import ALL as FLOWS


def command(call, tokens):
    args=list(tokens)
    if args and args[0]=='tools':
        args.pop(0)
    if not args or args==['list']:
        return call(dict(action='list'))
    code=args[0][:-6] if args[0].endswith('-Teach') else args[0]
    if code in FLOWS and len(args)==1:
        row=call(dict(action='create',code=code,request_id=uuid.uuid4().hex))
        return dict(id=row['id'],code=code,mode=row['mode'],revision=row['revision'],
                    page='/tools#'+row['id'],motion_sent=False)
    if len(args)==2 and args[0] in ('get','archive','line_archive','line_review'):
        return call(dict(action=args[0],id=args[1]))
    if len(args)==2 and args[0]=='report':
        row=call(dict(action='get',id=args[1]))
        return {k:row[k] for k in ('id','code','mode','state','trial','report','review',
                                   'diagnostics','recovery_hint','line','batch','motion_sent') if k in row}
    if len(args)==3 and args[0]=='trial':
        src=call(dict(action='get',id=args[1]))
        row=call(dict(action='trial',id=src['id'],revision=src['revision'],
                      version=args[2],request_id=uuid.uuid4().hex))
        return dict(id=row['id'],page='/tools#'+row['id'],mode=row['mode'],motion_sent=False)
    if len(args)==2 and args[0]=='json':
        return call(json.loads(args[1]))
    raise ValueError('tools list | tools RU0F0 | tools trial ID VERSION | tools report ID | tools get ID | tools archive ID | tools line_review ID | tools line_archive ID | tools json JSON')


def route(backend,method,args,kwargs=None):
    from .site import Site
    root=Path(backend.root)
    enabled=hasattr(type(backend),'manual_pose_prepare') and (root/'config/jaka_tcp.site.json').is_file()
    engine=Sessions(root,Site(backend) if enabled else None)
    if method=='tools':
        return engine.call(*args,**(kwargs or {}))
    return command(engine.call,shlex.split(args[0]))


def serve_page(handler):
    data=(Path(__file__).parent/'tools.html').read_bytes()
    handler.send_response(200)
    handler.send_header('Content-Type','text/html; charset=utf-8')
    handler.send_header('Cache-Control','no-store')
    handler.send_header('Content-Length',str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def post(handler,call):
    if handler.headers.get_content_type()!='application/json' or handler.headers.get('Sec-Fetch-Site')=='cross-site':
        return handler.send_error(403)
    length=int(handler.headers.get('Content-Length','0'))
    if not 0<length<=1024*1024:
        return handler.send_error(413)
    value=call(json.loads(handler.rfile.read(length)))
    return handler._json(value)

