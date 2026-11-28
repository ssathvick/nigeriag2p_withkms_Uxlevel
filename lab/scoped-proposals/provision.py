"""Provision the dedicated synthetic-household submitter using sandbox operator access."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
import json, os, secrets, subprocess
import requests, yaml
from test_mbr_db_connection import connect

login='household-proposal-01@nsipa.example.invalid'
role='Registry Household Submitter'
household='8fbb9a5c-2c21-4282-8062-e93a0a4fb2b7'
register='a0000000-0000-4000-8000-000000000002'
policy='registry.change_request.household'
allowed={'register:view','registerDefinition:view','registerTab:view','registerSection:view',
         'changeRequest:create','changeRequest:view','referenceData:view'}
private=Path('/opt/openg2p-lab/knowledge-corrections/scoped-household-submitter.json')
os.umask(0o077)
host=subprocess.check_output(['kubectl','-n','nigeria','get','svc','commons-keycloak','-o','jsonpath={.spec.clusterIP}'],text=True)
base='http://'+host+'/admin/realms/staff'
session=requests.Session()
token=session.post('http://'+host+'/realms/master/protocol/openid-connect/token',timeout=20,data={
    'grant_type':'password','client_id':'admin-cli','username':'admin',
    'password':yaml.safe_load(Path('/opt/openg2p-lab/credentials.yaml').read_text())['admin_password']})
token.raise_for_status()
session.headers['Authorization']='Bearer '+token.json()['access_token']
def api(method,path,**kw):
    result=session.request(method,base+path,timeout=20,**kw)
    result.raise_for_status()
    return result
def users(name):
    return api('GET','/users',params={'username':name,'exact':'true'}).json()
client=api('GET','/clients',params={'clientId':'register-staff-portal'}).json()[0]['id']
roles='/clients/'+client+'/roles'
with connect('register') as c,c.cursor() as q:
    q.execute('select record_name,rooms_count from g2p_register_households where internal_record_id=%s',(household,))
    assert q.fetchone()==('Fictional KM UAT 5bb1dc8945b3',None)
with connect('awe') as c,c.cursor() as q:
    q.execute("""select s.stage_order,r.rule_value->>'user_id' from approval_policy p
       join approval_stage s on s.policy_id=p.id join approver_rule r on r.stage_id=s.id
       where p.policy_key=%s and p.status='active' and p.forbid_self_approval and p.forbid_repeat_approvers
       order by s.stage_order""",(policy,))
    stages=q.fetchall()
assert [x[0] for x in stages]==[1,2]
reviewers=[]
for i,name in stages:
    found=users(name)
    assert len(found)==1 and found[0]['enabled']
    uid=found[0]['id']
    assigned=api('GET','/users/'+uid+'/role-mappings/clients/'+client).json()
    assert ('Registry First Reviewer' if i==1 else 'Registry Second Reviewer') in {r['name'] for r in assigned}
    reviewers.append(uid)
assert len(set(reviewers))==2
found=users(login)
if not private.exists():
    assert not found,'Reserved login already exists'
    private.write_text(json.dumps({'login':login,'password':secrets.token_urlsafe(32),
                 'expires_at':(datetime.now(timezone.utc)+timedelta(days=30)).replace(microsecond=0).isoformat(),
                 'marker':secrets.token_hex(12)}))
account=json.loads(private.read_text())
assert datetime.fromisoformat(account['expires_at'])>datetime.now(timezone.utc)
if not found:
    result=api('POST','/users',json={'username':login,'email':login,'emailVerified':True,
         'firstName':'Household Proposal','lastName':'Sandbox Submitter','enabled':False,
         'attributes':{'sandbox_provision_id':[account['marker']]},
         'credentials':[{'type':'password','temporary':False,'value':account['password']}]})
    account['uid']=result.headers['Location'].rsplit('/',1)[-1]
    private.write_text(json.dumps(account))
else:
    assert len(found)==1 and found[0]['id']==account['uid']
uid=account['uid']
assert uid not in reviewers
known=api('GET',roles).json()
if role not in {r['name'] for r in known}:
    api('POST',roles,json={'name':role,'description':'Propose a Rooms change on a specifically granted sandbox household'})
role_record=api('GET',roles+'/'+role).json()
assert not role_record.get('composite')
role_path='/users/'+uid+'/role-mappings/clients/'+client
assert {r['name'] for r in api('GET',role_path).json()} <= {role}
with connect('iam') as c,c.cursor() as q:
    q.execute("select id from staff_portal_applications where application_mnemonic='register-staff-portal'")
    app=q.fetchone()[0]
    q.execute('select id from staff_roles where application_id=%s and role_mnemonic=%s',(app,role))
    prior=q.fetchone()
    if prior: rid=prior[0]
    else:
        q.execute('insert into staff_roles(role_mnemonic,role_description,application_id,active,created_at,updated_at) values(%s,%s,%s,true,now(),now()) returning id',(role,'Assigned synthetic household proposals',app))
        rid=q.fetchone()[0]
        q.execute('''insert into staff_role_permissions(role_id,permission_id,active,created_at,updated_at)
            select %s,id,true,now(),now() from staff_application_permissions where application_id=%s
            and active and permission_mnemonic=any(%s)''',(rid,app,list(allowed)))
    q.execute('''select p.permission_mnemonic from staff_role_permissions rp join staff_application_permissions p on p.id=rp.permission_id where rp.role_id=%s and rp.active and p.active''',(rid,))
    assert {x[0] for x in q.fetchall()}==allowed
for db in ['register','awe']:
    fields=['subject','household_id','register_id','first_subject','second_subject','expires_at']
    values=[uid,household,register,*reviewers,datetime.fromisoformat(account['expires_at'])]
    if db=='awe':
        fields.extend(['first_login','second_login'])
        values.extend([name for _,name in stages])
    with connect(db) as c,c.cursor() as q:
        columns=','.join(fields)
        q.execute('insert into nsipa_security.proposal_grant ('+columns+') values ('+','.join(['%s']*len(fields))+') on conflict (subject) do nothing',values)
        q.execute('select '+columns+' from nsipa_security.proposal_grant where subject=%s',(uid,))
        assert tuple(values)==q.fetchone()
api('POST',role_path,json=[role_record])
assert [r['name'] for r in api('GET',role_path).json()]==[role]
api('PUT','/users/'+uid,json={'enabled':True})
print('Single-household submitter enabled. Grant expires '+account['expires_at'])
