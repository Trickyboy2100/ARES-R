"""Standalone loopback preview, no ART or device plugins."""
import argparse
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlparse
from .api import serve_page,post
from .session import Sessions


class Handler(BaseHTTPRequestHandler):
    def _json(self,obj,status=200):
        data=json.dumps(obj,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if urlparse(self.path).path in ('/','/tools','/tools/'):
            return serve_page(self)
        self.send_error(404)

    def do_POST(self):
        if self.path!='/api/tools':
            return self.send_error(404)
        try:
            return post(self,self.server.sessions.call)
        except Exception as exc:
            self._json(dict(error=str(exc)),409)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8791)
    parser.add_argument('--examples',action='store_true',help='create three isolated synthetic review sessions')
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[3])
    args=parser.parse_args()
    with ThreadingHTTPServer(('127.0.0.1',args.port),Handler) as server:
        server.sessions=Sessions(args.root,workspace=args.root/'worklog/runtime/teaching-preview')
        print('http://127.0.0.1:%s/tools'%server.server_port,flush=True)
        if args.examples:
            from .examples import example
            from .workflows import FLOWS
            for code in FLOWS:
                row=example(server.sessions.call,code)
                print(code,'http://127.0.0.1:%s/tools#%s'%(server.server_port,row['id']),flush=True)
        server.serve_forever()

