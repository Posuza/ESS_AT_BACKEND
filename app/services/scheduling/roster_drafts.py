"""Save versioned draft schedules. Caller owns the transaction."""
from .roster_repository import LOC, ITEM, require_sqlite, get_roster, fail, execute, rows, one, insert
from .roster_validation import validate
from .session_builder import make_sessions
from .draft_overrides import apply_overrides

def save(db,p,actor,id=None):
    require_sqlite(db); p=apply_overrides(db,p); validate(db,p)
    if id is not None:
        old=get_roster(db,id)
        if old['status']!='DRAFT' or old['version']!=p['expected_version']: fail('Roster published or changed; reopen it',409)
        result=execute(db,"UPDATE at_schedule SET version=version+1 WHERE schedule_code=:id AND version=:v AND roster_managed=1 AND lifecycle_status='DRAFT'",id=id,v=p['expected_version'])
        if result.rowcount!=1: fail('Roster changed',409)
    old_items={}
    if id is not None:
        old_items={(i['specific_date'],i['employee_code'],i['shift_sequence']):i for i in rows(db,'SELECT * FROM at_schedule_item WHERE schedule_code=:id AND is_current=1',id=id)}
    fields=dict(schedule_name=p['name'].strip(),period_start=p['start'],period_end=p['end'],target_scope=p['target_scope'],target_id=p['target_id'],source_schedule_template_code=p.get('source_schedule_template_code'),source_design_version=p.get('source_design_version'),updated_by=actor,**{k:p[k] for k in LOC})
    if id is None:
        id=insert(db,'at_schedule',dict(fields,created_by=actor,operational=1,roster_managed=1,lifecycle_status='DRAFT',period_type='DAY',period_count=1,design_type='CUSTOM',repeat_enabled=0,repeat_type=None))
    else:
        execute(db,'UPDATE at_schedule SET '+','.join(f'{k}=:{k}' for k in fields)+',updated_at=CURRENT_TIMESTAMP WHERE schedule_code=:id',id=id,**fields)
        execute(db,'DELETE FROM at_schedule_member WHERE schedule_code=:id',id=id)
    for m in p['members']: insert(db,'at_schedule_member',dict(schedule_code=id,employee_code=m['employee_code'],effective_from=m['effective_from'],effective_to=m['effective_to'],assigned_by=actor))
    incoming={(i['work_date'],i['employee_code'],i['shift_sequence']):i for i in p['items']}
    def same(a,b): return all(a[k]==b[k] for k in ITEM)
    for key,old in old_items.items():
        if key not in incoming or not same(old,incoming[key]): execute(db,"UPDATE at_schedule_item SET is_current=0,lifecycle_status='RETIRED',updated_at=CURRENT_TIMESTAMP WHERE schedule_item_code=:id",id=old['schedule_item_code'])
    seq=one(db,'SELECT COALESCE(MAX(sequence_no),0) AS n FROM at_schedule_item WHERE schedule_code=:id',id=id)['n']
    for key,i in incoming.items():
        old=old_items.get(key)
        if old and same(old,i): continue
        seq+=1
        insert(db,'at_schedule_item',dict(schedule_code=id,sequence_no=seq,match_type='DATE',specific_date=i['work_date'],employee_code=i['employee_code'],shift_sequence=i['shift_sequence'],lifecycle_status='DRAFT',item_version=old['item_version']+1 if old else 1,previous_schedule_item_code=old['schedule_item_code'] if old else None,**{k:i[k] for k in ITEM}))
    result=get_roster(db,id); make_sessions(db,result,actor) # validate all resolved work plans before commit
    return result


