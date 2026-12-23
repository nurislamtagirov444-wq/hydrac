"""Loopback-only dashboard for the real local fixture queue.

No provider identity, secrets, file API, arbitrary shell, CORS or public binding.
"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import urlsplit, parse_qs

class RequestError(ValueError):
    def __init__(self,status,reason): self.status,self.reason=status,reason

def require(test,status=400,reason="invalid_request"):
    if not test: raise RequestError(status,reason)

def unique(pairs):
    out={}
    for k,v in pairs:
        require(k not in out,400,"duplicate_field")
        out[k]=v
    return out

class LocalServer(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    def __init__(self,store,port):
        self.store=store
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="ssfx-dashboard")
        self.pending=set()
        self.pending_lock=threading.Lock()
        try:
            super().__init__(("127.0.0.1",port),Handler)
        except BaseException:
            self.executor.shutdown(wait=False,cancel_futures=True); raise
        self.origin="http://127.0.0.1:"+str(self.server_port)
        self.expected_host="127.0.0.1:"+str(self.server_port)
        self.html=files("ssfx").joinpath("batch_dashboard.html").read_bytes()
    def schedule(self,run):
        rid=run["id"]
        if not run["counts"]["queued"]:return
        with self.pending_lock:
            if rid in self.pending:return
            self.pending.add(rid)
            try:f=self.executor.submit(self.store.run,rid)
            except BaseException:
                self.pending.remove(rid);raise
        def ended(_):
            with self.pending_lock:self.pending.discard(rid)
        f.add_done_callback(ended)
    def server_close(self):
        super().server_close()
        self.executor.shutdown(wait=True,cancel_futures=True)

class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    timeout=8
    server_version="SSFX-Fixture"
    sys_version=""
    def log_message(self,*args):pass
    def reply(self,status,data,kind="application/json; charset=utf-8"):
        payload=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False,separators=(",",":")).encode()
        self.send_response(status)
        self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control","no-store");self.send_header("Connection","close")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers();self.close_connection=True
        if self.command!="HEAD":self.wfile.write(payload)
    def check_request(self):
        h=self.headers.get_all
        require(h("Host")==[self.server.expected_host],403,"invalid_host")
        o=h("Origin") or []
        require(not o or o==[self.server.origin],403,"invalid_origin")
        require(not h("Transfer-Encoding") and not h("Content-Encoding"))
        require(len(self.path)<=2048 and self.path.startswith("/") and not self.path.startswith("//"))
    def json_body(self):
        h=self.headers.get_all;length=h("Content-Length") or []
        require(len(length)==1 and length[0].isascii() and length[0].isdigit() and len(length[0])<=6)
        n=int(length[0]);require(0<n<=32768,413,"body_too_large")
        require(self.headers.get_content_type()=="application/json",415,"expected_json")
        raw=self.rfile.read(n);require(len(raw)==n)
        return json.loads(raw.decode("utf-8"),object_pairs_hook=unique)
    def handle_api(self):
        try:
            self.check_request();u=urlsplit(self.path);s=self.server
            if self.command in ("GET","HEAD") and self.path=="/":
                self.reply(200,s.html,"text/html; charset=utf-8");return
            if self.command=="GET" and u.path=="/api/snapshot":
                q=parse_qs(u.query,keep_blank_values=True,strict_parsing=True,max_num_fields=1)
                require(not q or (set(q)=={"id"} and len(q["id"])==1));data=s.store.snapshot(q.get("id",[None])[0]);status=200
            elif self.command=="POST" and self.path=="/api/runs":
                b=self.json_body();require(type(b) is dict and set(b)=={"request_id","group","prompt","jobs","concurrency"})
                data=s.store.create(**b);s.schedule(data);status=202
            elif self.command=="POST" and self.path=="/api/resume":
                b=self.json_body();require(type(b) is dict and set(b)=={"request_id"})
                data=s.store.snapshot(b["request_id"])["selected"];s.schedule(data);status=202
            elif self.command=="POST" and self.path=="/api/cancel":
                b=self.json_body();require(type(b) is dict and set(b)=={"request_id"})
                data=s.store.cancel(b["request_id"]);status=200
            else:raise RequestError(404,"unknown_endpoint")
        except RequestError as e:status,data=e.status,{"error":e.reason}
        except (ValueError,TypeError,UnicodeError,RecursionError) as e:
            status=409 if "idempotency conflict" in str(e) else 400
            data={"error":"idempotency_conflict" if status==409 else "invalid_request"}
        except Exception:
            status,data=503,{"error":"local_service_unavailable"}
        try:self.reply(status,data)
        except (OSError,BrokenPipeError):self.close_connection=True
    do_GET=do_POST=do_HEAD=do_OPTIONS=do_PUT=do_DELETE=do_PATCH=do_TRACE=handle_api
    def __getattr__(self,name):
        if name.startswith("do_"):return self.handle_api
        raise AttributeError(name)

def make_server(store,port=0):
    if type(port) is not int or not 0<=port<=65535:raise ValueError("invalid port")
    return LocalServer(store,port)

def serve(store,port=8789):
    with make_server(store,port) as server:
        print(server.origin,flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
