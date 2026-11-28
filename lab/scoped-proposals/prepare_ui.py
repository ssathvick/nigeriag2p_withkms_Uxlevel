from pathlib import Path
import shutil, sys
root = Path(sys.argv[1]) / 'src'
def edit(path, old, new):
    source = path.read_text(encoding='utf8')
    if new in source:
        return
    if source.count(old) != 1:
        raise RuntimeError(f'Unsupported source: {path}')
    path.write_text(source.replace(old,new),encoding='utf8')

shared = root/'components/shared'
shutil.copyfile(Path(__file__).with_name('HouseholdProposal.tsx'),shared/'HouseholdProposal.tsx')
edit(root/'app/api/me/route.ts',"'Registry Administrator':'admin'", "'Registry Administrator':'admin','Registry Household Submitter':'proposer'")
edit(shared/'RegistryScope.tsx',"  field:'Your records", "  proposer:'Open your assigned household to propose a Rooms value for independent review.',\n  field:'Your records")
workspace=shared/'RegistryWorkspace.tsx'
edit(workspace,"import RegistryScope,", "import HouseholdProposal from './HouseholdProposal';\nimport RegistryScope,")
edit(workspace,'<div className="workspace-content">{children}', '''<div className="workspace-content">{scope==='proposer' && can('changeRequest:create') && kind==='register' && parts[1]==='household' && parts.length===3 && register && <HouseholdProposal key={parts[2]} household={parts[2]} register={register.register_id}/>} {children}''')
page=root/'app/[locale]/page.tsx'
edit(page,'<div className={styles.quickActions}><span', '''{scope==='proposer' && can('register:view') && <Action href="/register/household" allowed icon="home">Open assigned household</Action>}
  <div className={styles.quickActions}><span''')
