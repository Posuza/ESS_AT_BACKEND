"""Validate roster dates, membership and shift sequences."""
from collections import defaultdict
from datetime import date, timedelta
from .roster_repository import fail, now_day, rows

def date_range(start,end,max_days=31):
    a,b=date.fromisoformat(start),date.fromisoformat(end); n=(b-a).days+1
    if not 1<=n<=max_days: fail(f'Roster supports 1–{max_days} days per publication')
    return [(a+timedelta(days=i)).isoformat() for i in range(n)]


def validate(db,p,historical=False):
    dates=date_range(p['start'],p['end'],366 if historical else 31); valid=set(dates)
    if not historical and p['start']<now_day(): fail('Past dates cannot be published or edited in the pilot')
    if not p['code'].strip() or not p['name'].strip(): fail('Code and name required')
    if not p['members']: fail('Select at least one employee')
    if p['target_scope'] not in ('EMPLOYEE','FIELD','DEPARTMENT','DIVISION'): fail('Unsupported scope')
    col={'FIELD':'field_id','DEPARTMENT':'department_id','DIVISION':'division_id','EMPLOYEE':'employee_code'}[p['target_scope']]
    # Non-overlapping effective periods per employee within this finite roster.
    members={}
    people={x['employee_code']:x for x in rows(db,f'SELECT employee_code,start_date,leave_date,{col} AS scope_value,is_active FROM employees WHERE {col}=:target',target=p['target_id'])}
    for m in p['members']:
        e=m['employee_code']; a=m['effective_from']; b=m['effective_to']
        if a not in valid or b not in valid or a>b or any(a<=x['effective_to'] and b>=x['effective_from'] for x in members.get(e,[])): fail('Invalid or duplicate member period')
        person=people.get(e)
        if not person or (not historical and not person['is_active']) or str(person['scope_value'])!=p['target_id']: fail(f'Employee {e} outside active assignment scope')
        if (person['start_date'] and a<str(person['start_date'])[:10]) or (person['leave_date'] and b>str(person['leave_date'])[:10]): fail(f'Employee {e} outside employment dates')
        members.setdefault(e,[]).append(m)
    grouped=defaultdict(list); keys=set()
    for i in p['items']:
        d,e,n=i['work_date'],i['employee_code'],i['shift_sequence']; k=(d,e,n)
        if k in keys or d not in valid or (e and (e not in members or not any(m['effective_from']<=d<=m['effective_to'] for m in members[e]))): fail('Duplicate item or date/employee outside roster')
        keys.add(k); grouped[d,e].append(i)
    for d in dates:
        if not grouped[d,None]: fail(f'Missing shared plan for {d}')
    for (d,e),items in grouped.items():
        if sorted(x['shift_sequence'] for x in items)!=list(range(1,len(items)+1)): fail('Shift sequences must be contiguous from 1')
        if any(x['day_type']!='WORK' for x in items) and len(items)!=1: fail('Off/holiday cannot coexist with a working shift')
    return dates,members,grouped


