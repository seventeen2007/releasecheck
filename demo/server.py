"""Local synthetic fixture. No external requests."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import time

GOOD = b'''<!doctype html><html lang="en"><head><title>Demo Store</title></head><body>
<h1>Demo Store</h1><label for="sku">SKU</label><input id="sku"><img src="/logo.png" alt="">
<a href="/catalog">Catalog</a><a href="/missing">Missing</a><a href="https://example.invalid">External</a><a href="/catalog">Duplicate</a><a href="/action?delete=1">Action</a></body></html>'''
BAD = b'<html><head></head><body><img src="x"><input name="email"></body></html>'
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def do_GET(self):
        self.server.requests.append(self.path)
        status, typ, data = 200, 'text/html; charset=utf-8', GOOD
        if self.path in ('/redirect','/loop','/external','/r1','/r2','/r3','/r4'):
            targets={'/redirect':'/catalog','/loop':'/loop','/external':'https://example.invalid/','/r1':'/r2','/r2':'/r3','/r3':'/r4','/r4':'/catalog'}
            self.send_response(302); self.send_header('Location',targets[self.path]); self.end_headers();return
        elif self.path == '/catalog':
            data=b'<html lang="en"><title>Catalog</title><a href="/nested">Nested</a><h1>Catalog</h1></html>'
        elif self.path == '/bad':
            data=BAD
        elif self.path == '/health':
            typ, data='application/json',b'{"status":"ok"}'
        elif self.path == '/slow':
            time.sleep(0.3)
        elif self.path == '/oversize':
            data=b'x'*1_000_001
        elif self.path == '/escape':
            data=b'<html lang="en"><title>Safe</title><input name="&lt;script&gt;alert(1)&lt;/script&gt;"></html>'
        elif self.path != '/':
            status, data=404,b'Not found'
        self.send_response(status); self.send_header('Content-Type',typ); self.send_header('Content-Length',str(len(data))); self.end_headers()
        try:self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):pass

def make_server(port=0):
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.requests=[]
    return server

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8766)
    args=p.parse_args()
    with make_server(args.port) as server:
        print(f'Synthetic fixture on http://127.0.0.1:{server.server_port}', flush=True)
        server.serve_forever()
