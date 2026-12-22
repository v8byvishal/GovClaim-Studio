import json,sqlite3,pathlib,datetime
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from urllib.parse import urlparse,parse_qs
D=pathlib.Path(__file__).parent
def db():
    c=sqlite3.connect(D/'claims.db');c.row_factory=sqlite3.Row
    c.execute('create table if not exists claims(id integer primary key,at,scheme,bill,name,ip,ward,total,rev,data)')
    c.execute('create table if not exists settings(id integer primary key,data)')
    return c
class H(BaseHTTPRequestHandler):
    def send(s,o,code=200,t='application/json'):
        b=o if isinstance(o,bytes) else json.dumps(o).encode()
        s.send_response(code);s.send_header('Content-Type',t);s.end_headers();s.wfile.write(b)
    def local(s): return s.headers.get('Host','').split(':')[0] in ('127.0.0.1','localhost')
    def do_GET(s):
        if not s.local(): return s.send({},403)
        u=urlparse(s.path);p=u.path
        if p=='/': return s.send((D/'index.html').read_bytes(),t='text/html; charset=utf-8')
        c=db()
        if p=='/api/settings':
            r=c.execute('select data from settings where id=1').fetchone()
            return s.send(json.loads(r[0]) if r else {})
        if p=='/api/claims':
            q='%'+parse_qs(u.query).get('q',[''])[0]+'%'
            r=c.execute('select id,at,scheme,bill,name,total,rev from claims where id in (select max(id) from claims group by scheme,bill) and (bill like ? or name like ? or ip like ?) order by id desc limit 50',(q,q,q))
            return s.send([dict(x) for x in r])
        if p.startswith('/api/claims/'):
            r=c.execute('select * from claims where id=?',(p.rsplit('/',1)[1],)).fetchone()
            if r: return s.send({**dict(r),'data':json.loads(r['data'])})
        s.send({},404)
    def do_POST(s):
        if not s.local() or s.headers.get('Content-Type')!='application/json': return s.send({},403)
        o=json.loads(s.rfile.read(int(s.headers['Content-Length'])));c=db();out=None
        with c:
            if s.path=='/api/settings':
                c.execute('replace into settings values(1,?)',(json.dumps(o),));out={}
            elif s.path=='/api/claims':
                rev=c.execute('select count(*) from claims where scheme=? and bill=?',(o['scheme'],o['bill'])).fetchone()[0]+1
                c.execute('insert into claims(at,scheme,bill,name,ip,ward,total,rev,data) values(?,?,?,?,?,?,?,?,?)',(datetime.datetime.now().isoformat(),o['scheme'],o['bill'],o.get('name'),o.get('ip'),o['ward'],o['total'],rev,json.dumps(o['data'])))
                out={'rev':rev}
        s.send(out,200) if out is not None else s.send({},404)
    def log_message(s,*a): pass
print('GovClaim Studio: http://127.0.0.1:8000  (band karne ke liye ye window band karein)')
ThreadingHTTPServer(('127.0.0.1',8000),H).serve_forever()
