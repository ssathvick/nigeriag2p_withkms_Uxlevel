"""Operator entry point for the private KM243 Compose project (WSL sandbox host)."""
from pathlib import Path
import fcntl, json, os, secrets, subprocess, sys, uuid
root=Path(__file__).resolve().parent
state=Path('/opt/openg2p-lab/knowledge-corrections/km243')
os.umask(0o077)
state.mkdir(mode=0o700,parents=True,exist_ok=True)
env=state/'exercise.env'
if not env.exists():
    with env.open('x') as f:
        for key in ['DB','OBJECTS','DELIVERY_KEY']:
            f.write('KM243_'+key+'='+secrets.token_hex(32)+'\n')
base=['docker','compose','--project-name','km243','--env-file',str(env),'-f',str(root/'compose.yaml')]
overlay=state/'registry-source.json'
def prepare_registry_source():
    # Use the same Python module overlays as the running Nigeria Registry worker.
    kube=['kubectl','-n','nigeria']
    dep=json.loads(subprocess.check_output([*kube,'get','deploy','register-celery-worker','-o','json']))
    spec=dep['spec']['template']['spec']
    worker=next(c for c in spec['containers'] if c['name']=='celery-worker')
    mounts=[]
    for m in worker['volumeMounts']:
        path=m['mountPath']
        if not path.startswith('/usr/local/lib/python3.12/site-packages/openg2p_registry_') or not path.endswith('.py'):
            continue
        dest=state/'modules'/path.split('/site-packages/')[1]
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(subprocess.check_output([*kube,'exec','deploy/register-celery-worker','-c','celery-worker','--','cat',path]))
        mounts.append(str(dest)+':'+path+':ro')
    overlay.write_text(json.dumps({'services':{'registry':{'volumes':mounts}}}))
def compose(*args):
    return subprocess.run([*base,'-f',str(overlay),*args],check=True)
def read_json(*args):
    result=subprocess.check_output([*base,'-f',str(overlay),*args],text=True)
    return json.loads(result.strip().splitlines()[-1])
if __name__=='__main__':
    action=sys.argv[1]
    lock=(state/'exercise.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX)
    if action=='up':
        prepare_registry_source()
        compose('up','-d','--wait','--wait-timeout','60','database','objects','hub','subscriber')
    elif action in ('send','receipt'):
        ref=str(uuid.UUID(sys.argv[2]))
        if action=='send':
            compose('run','--rm','--no-deps','registry','configure')
            subscribe=("import urllib.request as u, urllib.parse as p; "
                       "form={'hub.mode':'subscribe','hub.topic':'urn:openg2p:sandbox:km243:v1',"
                       "'hub.callback':'http://subscriber:8080/callback'}; "
                       "r=u.urlopen('http://hub:8080/hub/',p.urlencode(form).encode(),timeout=10); "
                       "assert r.status==204; print('Subscriber challenge confirmed')")
            compose('exec','-T','subscriber','python','-c',subscribe)
            compose('run','--rm','--no-deps','registry',ref)
        else:
            sender=read_json('run','--rm','--no-deps','registry','receipt',ref)
            result={'sender':sender}
            for role in ['hub','subscriber']:
                result[role]=read_json('exec','-T',role,'python','-c',
                        "import urllib.request;print(urllib.request.urlopen('http://localhost:8080/receipts/"+ref+"').read().decode())")
            assert all(row['event']==ref and row['sha256']==sender['sha256'] for row in result.values())
            assert result['subscriber']['receipt']==result['hub']['receipt']
            print(json.dumps(result,indent=2))
    else:
        sys.exit('Use up, send EVENT_UUID, or receipt EVENT_UUID')
