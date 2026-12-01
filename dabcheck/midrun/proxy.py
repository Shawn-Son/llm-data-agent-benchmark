"""Host-local logging proxy for the equivalence phase (spec Sec. 8, phase E). Not used in trial runs.

The agent's Claude Code process gets ANTHROPIC_BASE_URL=http://127.0.0.1:<port>. Every request is forwarded
unchanged to the upstream API; the response (including streamed server-sent events) is relayed byte for byte
as it arrives. One JSON line per request is appended to the log: method, path, a few non-secret headers, the
parsed JSON body and the response status. Authorization headers and API keys are never logged.
"""
from __future__ import annotations
import argparse, datetime, hashlib, http.client, json, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

UPSTREAM = 'https://api.anthropic.com'
LOGGED_HEADERS = ('user-agent', 'anthropic-version', 'anthropic-beta', 'content-type', 'x-app')
HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailers',
       'transfer-encoding', 'upgrade', 'host', 'content-length'}


def _read_body(handler) -> bytes:
    if 'chunked' in (handler.headers.get('Transfer-Encoding') or '').lower():
        out = b''
        while True:
            size = int(handler.rfile.readline().split(b';')[0].strip() or b'0', 16)
            if size == 0:
                while handler.rfile.readline() not in (b'\r\n', b'\n', b''): pass
                return out
            out += handler.rfile.read(size); handler.rfile.readline()
    n = int(handler.headers.get('Content-Length') or 0)
    return handler.rfile.read(n) if n else b''


def make_handler(log: Path, upstream: str, lock: threading.Lock):
    up = urllib.parse.urlsplit(upstream)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *a): pass   # keep stderr quiet; the JSON log is the record

        def _relay(self):
            body = _read_body(self)
            entry = {'ts': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'method': self.command, 'path': self.path,
                     'headers': {k: self.headers[k] for k in LOGGED_HEADERS if self.headers.get(k) is not None},
                     'body_sha256': hashlib.sha256(body).hexdigest(), 'body_bytes': len(body)}
            try: entry['body'] = json.loads(body) if body else None
            except ValueError: entry['body'] = None; entry['body_not_json'] = True
            conn = _upstream_connection(up)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            headers['Host'] = up.netloc
            if body or self.command in ('POST', 'PUT', 'PATCH'): headers['Content-Length'] = str(len(body))
            try:
                conn.request(self.command, (up.path.rstrip('/') + self.path) if up.path not in ('', '/') else self.path, body=body or None, headers=headers)
                resp = conn.getresponse()
                entry['status'] = resp.status
                length = resp.getheader('Content-Length')
                self.send_response_only(resp.status, resp.reason)
                for k, v in resp.getheaders():
                    if k.lower() not in HOP: self.send_header(k, v)
                chunked = length is None and self.command != 'HEAD' and resp.status not in (204, 304)
                if chunked: self.send_header('Transfer-Encoding', 'chunked')
                elif length is not None: self.send_header('Content-Length', length)
                self.end_headers()
                while True:   # relay as it arrives (SSE): read1 returns what is available
                    data = resp.read1(65536) if hasattr(resp, 'read1') else resp.read(65536)
                    if not data: break
                    if chunked: self.wfile.write(b'%x\r\n' % len(data) + data + b'\r\n')
                    else: self.wfile.write(data)
                    self.wfile.flush()
                if chunked: self.wfile.write(b'0\r\n\r\n'); self.wfile.flush()
            except Exception as e:
                entry['proxy_error'] = f'{type(e).__name__}: {e}'[:300]
                if 'status' not in entry:
                    try:
                        msg = json.dumps({'type': 'error', 'error': {'type': 'proxy_error', 'message': entry['proxy_error']}}).encode()
                        self.send_response(502); self.send_header('Content-Type', 'application/json')
                        self.send_header('Content-Length', str(len(msg))); self.end_headers(); self.wfile.write(msg)
                    except Exception: pass
                self.close_connection = True
            finally:
                conn.close()
                with lock, Path(log).open('a') as f: f.write(json.dumps(entry, ensure_ascii=False) + '\n')

        do_POST = do_GET = do_PUT = do_DELETE = do_PATCH = do_HEAD = _relay

    return Handler


def start_proxy(log: Path, upstream: str = UPSTREAM, host: str = '127.0.0.1', port: int = 0):
    """Start the proxy in a daemon thread; returns (server, base_url). Call server.shutdown() to stop it."""
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((host, port), make_handler(Path(log), upstream, threading.Lock()))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://{host}:{server.server_address[1]}'


def stop_proxy(server) -> None:
    server.shutdown(); server.server_close()


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--log', type=Path, required=True)
    p.add_argument('--port', type=int, default=0); p.add_argument('--upstream', default=UPSTREAM); a = p.parse_args()
    srv, url = start_proxy(a.log, a.upstream, port=a.port); print('PROXY', url, flush=True)
    try: threading.Event().wait()
    except KeyboardInterrupt: stop_proxy(srv)


def _upstream_connection(up):
    """Connection to the upstream API. http.client ignores proxy env vars, so honour HTTPS_PROXY (CONNECT tunnel)
    unless the host is in NO_PROXY; cluster compute nodes reach the internet only through the site proxy."""
    import os
    proxy = os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') if up.scheme == 'https' else None
    no = [h.strip().lstrip('.') for h in (os.environ.get('NO_PROXY') or os.environ.get('no_proxy') or '').split(',') if h.strip()]
    if proxy and not any(up.hostname == h or up.hostname.endswith('.' + h) for h in no):
        pu = urllib.parse.urlsplit(proxy)
        conn = http.client.HTTPSConnection(pu.hostname, pu.port or 3128, timeout=900)
        conn.set_tunnel(up.hostname, up.port or 443)
        return conn
    cls = http.client.HTTPSConnection if up.scheme == 'https' else http.client.HTTPConnection
    return cls(up.hostname, up.port, timeout=900)
