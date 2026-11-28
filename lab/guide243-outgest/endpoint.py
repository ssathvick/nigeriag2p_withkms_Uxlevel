"""Fixed-topic Registry sandbox hub and independent subscriber, in separate containers."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

TOPIC = 'urn:openg2p:sandbox:km243:v1'
CALLBACK = 'http://subscriber:8080/callback'
ROLE = sys.argv[1]
assert ROLE in ('hub','subscriber')
db = sqlite3.connect('/state/events.sqlite')
db.execute('CREATE TABLE IF NOT EXISTS receipts (ref TEXT PRIMARY KEY, digest TEXT, id TEXT UNIQUE, at TEXT)')
db.execute('CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT)')
def now():
    return datetime.now(timezone.utc).isoformat()
def setting(name):
    row = db.execute('SELECT value FROM settings WHERE name=?',(name,)).fetchone()
    return row[0] if row else None
def remember(name,value):
    with db:
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(name,value))
def signature(body):
    return 'sha256='+hmac.new(os.environ['KM243_DELIVERY_KEY'].encode(),body,hashlib.sha256).hexdigest()
def validate(body):
    data=json.loads(body)
    ref=data['synthetic_reference']
    if (set(data)!={'synthetic_reference','event_type'} or data['event_type']!='registry.fixture.changed.v1'
        or not isinstance(ref,str) or str(uuid.UUID(ref))!=ref):
        raise ValueError('Invalid sandbox projection')
    return ref
def receipt(ref):
    row=db.execute('SELECT ref,digest,id,at FROM receipts WHERE ref=?',(ref,)).fetchone()
    return dict(zip(['event','sha256','receipt','at'],row)) if row else None
def record(ref,digest,identifier):
    prior=receipt(ref)
    if prior and (prior['sha256']!=digest or prior['receipt']!=identifier):
        raise ValueError('Conflicting delivery')
    with db:
        db.execute('INSERT OR IGNORE INTO receipts VALUES (?,?,?,?)',(ref,digest,identifier,now()))
    return receipt(ref)

class Endpoint(BaseHTTPRequestHandler):
    def reply(self,status=200,body=b'',kind='text/plain'):
        self.send_response(status)
        self.send_header('Content-Type',kind)
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        path=urlsplit(self.path)
        if path.path=='/health':
            return self.reply()
        if path.path.startswith('/receipts/'):
            item=receipt(path.path.split('/')[-1])
            return self.reply(200 if item else 404,json.dumps(item).encode(),'application/json')
        params=parse_qs(path.query)
        if ROLE=='subscriber' and path.path=='/callback' and params.get('hub.topic')==[TOPIC] and params.get('hub.mode')==['subscribe'] and params.get('hub.challenge'):
            return self.reply(body=params['hub.challenge'][0].encode())
        self.reply(404)
    def do_POST(self):
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=8192:
                return self.reply(413)
            body=self.rfile.read(size)
            if ROLE=='subscriber' and self.path=='/callback':
                if not hmac.compare_digest(signature(body),self.headers.get('X-Hub-Signature-256','')):
                    return self.reply(403)
                ref=validate(body)
                prior=receipt(ref)
                item=record(ref,hashlib.sha256(body).hexdigest(),prior['receipt'] if prior else str(uuid.uuid4()))
                return self.reply(200,json.dumps(item).encode(),'application/json')
            if ROLE!='hub' or self.path!='/hub/':
                return self.reply(404)
            form=parse_qs(body.decode(),strict_parsing=True)
            if form.get('hub.topic')!=[TOPIC]:
                return self.reply(400)
            mode=form['hub.mode'][0]
            if mode=='register':
                remember('topic',TOPIC)
                return self.reply(204)
            if setting('topic')!=TOPIC:
                return self.reply(409)
            if mode=='subscribe' and form.get('hub.callback')==[CALLBACK]:
                challenge=secrets.token_urlsafe(20)
                query=urlencode({'hub.mode':'subscribe','hub.topic':TOPIC,'hub.challenge':challenge,'hub.lease_seconds':86400})
                with urlopen(CALLBACK+'?'+query,timeout=5) as response:
                    if response.read(256)!=challenge.encode():
                        return self.reply(409)
                remember('subscription',now())
                return self.reply(204)
            if mode=='publish' and setting('subscription'):
                start=datetime.fromisoformat(setting('subscription'))
                if (datetime.now(timezone.utc)-start).total_seconds()>=86400:
                    return self.reply(409)
                content=form['hub.content'][0].encode()
                ref=validate(content)
                req=Request(CALLBACK,data=content,headers={'Content-Type':'application/json','X-Hub-Signature-256':signature(content)})
                with urlopen(req,timeout=10) as response:
                    item=json.load(response)
                digest=hashlib.sha256(content).hexdigest()
                if item['event']!=ref or item['sha256']!=digest:
                    return self.reply(502)
                record(ref,digest,item['receipt'])
                return self.reply(204)
            self.reply(400)
        except (KeyError,ValueError,TypeError):
            self.reply(400)
        except OSError:
            self.reply(502)
HTTPServer(('0.0.0.0',8080),Endpoint).serve_forever()
