import sys
sys.path.insert(0,'/opt/nsipa-current/lab')
from labdb import query
print(query('odkdb',"select table_name,column_name from information_schema.columns where table_name in ('submissions','submission_defs','forms') order by table_name,ordinal_position;"))
