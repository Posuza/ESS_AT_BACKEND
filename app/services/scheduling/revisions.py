"""Replace one future employee-day atomically; never rewrite old session snapshots."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
from .roster_repository import ITEM, execute, fail, get_roster, insert, now_day, one, require_sqlite, rows
from .session_builder import make_sessions


def _check_not_open(records):
    now = datetime.now(ZoneInfo('Asia/Bangkok')).replace(tzinfo=None)
    for record in records:
        if record['day_type'] != 'WORK':
            continue
        try:
            rules = json.loads(record['shift_rules_snapshot'])
            start = datetime.fromisoformat(record['planned_start_at'])
            minutes = int(rules['checkin_open_before_minutes'])
            if minutes < 0:
                raise ValueError()
            opens = start - timedelta(minutes=minutes)
        except (TypeError, KeyError, ValueError):
            fail('Published session has invalid attendance window rules', 409)
        if opens <= now:
            fail('The attendance window has opened; this session cannot be revised', 409)


def revise_day(db, id, p, actor):
    require_sqlite(db)
    day, emp = p['work_date'], p['employee_code']
    if day <= now_day():
        fail('Only future working dates can be revised', 409)
    # Serialize writes and use the roster version as the optimistic lock.
    result = execute(db, "UPDATE at_schedule SET version=version+1 WHERE schedule_id=:id AND roster_managed=1 AND lifecycle_status='PUBLISHED' AND version=:v", id=id, v=p['expected_version'])
    if result.rowcount != 1:
        fail('Published roster changed; reopen it', 409)
    roster = get_roster(db, id)
    member = next((m for m in roster['members'] if m['employee_code']==emp and m['effective_from']<=day<=m['effective_to']), None)
    if member is None:
        fail('Employee is not assigned on this date', 404)
    previous = rows(db, 'SELECT * FROM at_schedule_session WHERE schedule_id=:id AND employee_code=:e AND work_date=:d AND is_current=1 ORDER BY shift_sequence', id=id,e=emp,d=day)
    if not previous:
        fail('No current published employee-day found', 404)
    _check_not_open(previous)
    for table in ('at_time_record','at_work_readiness'):
        if one(db, f'SELECT 1 FROM {table} WHERE employee_code=:e AND work_date=:d LIMIT 1', e=emp,d=day):
            fail('Attendance or readiness already exists; use a reviewed historical correction process',409)
    items = p['items']
    if not items or not p['reason'].strip() or len(p['reason'].strip()) < 8:
        fail('A complete replacement and meaningful reason are required')
    # Complete replacement list, not a field-by-field patch. Shared items remain unchanged.
    for item in items:
        if item['work_date'] != day or item['employee_code'] != emp:
            fail('Every replacement item must match the employee and date')
    shared = [i for i in roster['items'] if i['work_date']==day and i['employee_code'] is None]
    plan = dict(roster,start=day,end=day,members=[dict(member,effective_from=day,effective_to=day)],items=shared+items)
    proposed = make_sessions(db, plan, actor)
    _check_not_open(proposed)
    # Compare with ALL other current dates, including adjacent overnight shifts.
    other = rows(db, '''SELECT work_date, planned_start_at, planned_end_at FROM at_schedule_session
        WHERE employee_code=:e AND is_current=1 AND NOT (schedule_id=:id AND work_date=:d)
        AND work_date BETWEEN date(:d,'-1 day') AND date(:d,'+1 day')''', e=emp,id=id,d=day)
    for r in proposed:
        if any(x['work_date']==day or (x['planned_start_at'] and r['planned_start_at'] and x['planned_start_at']<r['planned_end_at'] and x['planned_end_at']>r['planned_start_at']) for x in other):
            fail('Replacement conflicts with another published session',409)
    old_items = {i['shift_sequence']:i for i in rows(db,'SELECT * FROM at_schedule_item WHERE schedule_id=:id AND specific_date=:d AND employee_code=:e ORDER BY item_version,schedule_item_id',id=id,d=day,e=emp)}
    execute(db,"UPDATE at_schedule_item SET is_current=0,lifecycle_status='RETIRED',updated_at=CURRENT_TIMESTAMP WHERE schedule_id=:id AND specific_date=:d AND employee_code=:e AND is_current=1",id=id,d=day,e=emp)
    seq=one(db,'SELECT COALESCE(MAX(sequence_no),0) AS n FROM at_schedule_item WHERE schedule_id=:id',id=id)['n']
    new_items={}
    for item in items:
        seq+=1; slot=item['shift_sequence']; old=old_items.get(slot)
        new_items[slot]=insert(db,'at_schedule_item',dict(schedule_id=id,sequence_no=seq,match_type='DATE',specific_date=day,employee_code=emp,shift_sequence=slot,lifecycle_status='PUBLISHED',item_version=old['item_version']+1 if old else 1,supersedes_item_id=old['schedule_item_id'] if old else None,**{k:item[k] for k in ITEM}))
    execute(db,"UPDATE at_schedule_session SET is_current=0,session_status='SUPERSEDED' WHERE schedule_id=:id AND employee_code=:e AND work_date=:d AND is_current=1",id=id,e=emp,d=day)
    by_slot={r['shift_sequence']:r for r in rows(db,'SELECT session_id,shift_sequence,session_version FROM at_schedule_session WHERE schedule_id=:id AND employee_code=:e AND work_date=:d ORDER BY session_version,session_id',id=id,e=emp,d=day)}
    ids=[]
    for r in proposed:
        slot=r['shift_sequence']; old=by_slot.get(slot)
        r.update(schedule_item_id=new_items[slot],session_version=old['session_version']+1 if old else 1,supersedes_session_id=old['session_id'] if old else None,change_reason=p['reason'])
        ids.append(insert(db,'at_schedule_session',r))
    execute(db,'UPDATE at_schedule SET updated_by=:actor,updated_at=CURRENT_TIMESTAMP WHERE schedule_id=:id',actor=actor,id=id)
    return {'id':id,'version':roster['version'],'employee_code':emp,'work_date':day,'previous_session_ids':[r['session_id'] for r in previous],'session_ids':ids,'status':'PUBLISHED'}
