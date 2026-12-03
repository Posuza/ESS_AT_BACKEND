"""Apply bounded, field-level draft overrides; persist resolved daily items.
No changes to existing published sessions or membership history.
"""
from collections import defaultdict
from .roster_repository import LOC, ITEM, fail
from .roster_validation import validate, date_range

PATCH_FIELDS = {'planned_start_time','planned_end_time',*LOC}

def apply_overrides(db,p):
    overrides=p.get('overrides') or []
    if not overrides: return p
    dates,members,grouped=validate(db,p)
    grouped={k:[dict(i) for i in v] for k,v in grouped.items()}
    used=set()
    for o in overrides:
        e=o['employee_code']; a=o['effective_from']; b=o['effective_to']; slot=o['shift_sequence']
        changes=o['changes']
        if not changes or set(changes)-PATCH_FIELDS: fail('Unsupported or empty override')
        if a<p['start'] or b>p['end']: fail('Override outside roster period')
        for prefix in ('checkin','checkout'):
            t=prefix+'_location_type'; i=prefix+'_location_id'
            if (t in changes)!=(i in changes): fail('Location type and ID must be supplied together')
            if t in changes and (changes[t] not in ('REGISTERED','UNREGISTERED') or ((changes[t]=='REGISTERED') != (changes[i] is not None))): fail('Invalid override location')
        for d in date_range(a,b):
            if not any(m['effective_from']<=d<=m['effective_to'] for m in members.get(e,[])): fail('Override outside employee membership')
            k=(d,e); shared=grouped[d,None]
            if k not in grouped:
                grouped[k]=[dict(i,employee_code=e) for i in shared]
            item=next((i for i in grouped[k] if i['shift_sequence']==slot),None)
            if not item or item['day_type']!='WORK': fail('Override needs an existing working slot')
            for field,value in changes.items():
                key=(d,e,slot,field)
                if key in used: fail('Overlapping overrides for the same field')
                used.add(key); item[field]=value
            item['reason']=o['reason']
    items=[i for v in grouped.values() for i in v]
    if len(items)>10000: fail('Expanded draft exceeds 10,000 items')
    return dict(p,items=items,overrides=[])
