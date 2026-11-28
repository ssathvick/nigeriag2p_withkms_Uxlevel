"""Install into the Nigeria sandbox. Run with the lab venv and openg2p-lab on PYTHONPATH."""
import datetime, json, os, subprocess, tempfile
from pathlib import Path
from native import transform
from test_mbr_db_connection import connect

root=Path(__file__).parent
def kube(*args):
    return subprocess.check_output(['kubectl','-n','nigeria',*args],text=True)
maps={'native-meeting-register-staff-portal-api':{'f5':'create','f6':'integration'},
      'nsipa-record-security':{'scope':'registry_scope'},
      'nsipa-awe-record-security':{'scope':'awe_scope','request':'awe_request'}}
deployments=['commons-services-awe','register-staff-portal-api']
def apply(name,pairs):
    changes=[]
    for key,(old,new) in pairs.items():
        changes.extend([{'op':'test','path':'/data/'+key,'value':old},
                        {'op':'replace','path':'/data/'+key,'value':new}])
    with tempfile.NamedTemporaryFile(mode='w') as f:
        json.dump(changes,f);f.flush()
        kube('patch','cm',name,'--type=json','--patch-file',f.name)
def rollout():
    for dep in deployments:
        kube('rollout','restart','deploy/'+dep)
    for dep in deployments:
        kube('rollout','status','deploy/'+dep,'--timeout=180s')
def main():
    backup=Path('/opt/openg2p-lab/knowledge-corrections')/('scoped-registry-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    backup.mkdir(mode=0o700)
    patches={}
    for name,keys in maps.items():
        data=json.loads(kube('get','cm',name,'-o','json'))['data']
        pairs={key:(data[key],transform(kind,data[key])) for key,kind in keys.items()}
        patches[name]={k:v for k,v in pairs.items() if v[0]!=v[1]}
        (backup/(name+'.json')).write_text(json.dumps({k:v[0] for k,v in pairs.items()}))
    for db,file in [('awe','awe.sql'),('register','registry.sql')]:
        with connect(db) as c,c.cursor() as q:
            q.execute((root/file).read_text())
    changed=[]
    try:
        for name,pairs in patches.items():
            if pairs:
                apply(name,pairs);changed.append(name)
        if changed: rollout()
    except BaseException:
        for name in reversed(changed):
            apply(name,{k:(new,old) for k,(old,new) in patches[name].items()})
        if changed: rollout()
        raise
    print('Healthy deployments:',', '.join(deployments),flush=True)
if __name__=='__main__':main()
