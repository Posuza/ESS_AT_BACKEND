"""Stable schedule-day and day-item codes, with transactional revision history."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
from .roster_repository import execute, fail, insert, one, rows


def snapshot(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)


def window_fields(item):
    keys = ('checkin_open_at','checkin_close_at','checkout_open_at','checkout_close_at')
    if item['day_type'] != 'WORK':
        return dict.fromkeys(keys)
    rules = json.loads(item['shift_rules_snapshot'])
    start,end = (datetime.fromisoformat(item[k]) for k in ('planned_start_at','planned_end_at'))
    a,b,c,d = (int(rules[k]) for k in ('checkin_open_before_minutes','checkin_open_after_minutes','checkout_open_before_minutes','checkout_open_after_minutes'))
    if min(a,b,c,d)<0 or end<=start:
        fail('Invalid attendance window',409)
    return dict(zip(keys,(x.isoformat(' ') for x in (start-timedelta(minutes=a),start+timedelta(minutes=b),end-timedelta(minutes=c),end+timedelta(minutes=d)))))


def store_day_items(db, records, actor, *, revise=False, reason=None):
    grouped=defaultdict(list)
    for record in records:
        grouped[record['employee_code'],record['work_date']].append(dict(record))
    codes=[]
    for (emp,day),items in grouped.items():
        kinds={r['day_type'] for r in items}
        if len(kinds)!=1 or (kinds!={'WORK'} and len(items)!=1):
            fail('A working day cannot mix work, off and holiday items',409)
        old_day=one(db,'SELECT * FROM at_schedule_day WHERE employee_code=:e AND work_date=:d',e=emp,d=day)
        if bool(old_day)!=revise:
            fail('Schedule day already exists or is missing',409)
        kind=next(iter(kinds)); why=reason or 'Generated from roster'
        previous=[]
        if old_day:
            day_code=old_day['day_code']
            previous=rows(db,'SELECT * FROM at_schedule_day_item WHERE day_code=:id AND is_current=1 ORDER BY shift_sequence',id=day_code)
            if not previous or any(r['schedule_code']!=items[0]['schedule_code'] for r in previous):
                fail('Existing day belongs to another roster or has no active items',409)
            # Never revise a session that was used by attendance or readiness.
            for table in ('at_time_record','at_work_readiness'):
                if one(db, f'SELECT 1 FROM {table} WHERE employee_code=:e AND work_date=:d LIMIT 1', e=emp,d=day):
                    fail('Attendance or readiness already exists; use reviewed correction',409)
            version=old_day['version']+1
            execute(db,"UPDATE at_schedule_day SET version=:v,day_type=:k,status='PUBLISHED',updated_by=:a,updated_at=CURRENT_TIMESTAMP WHERE day_code=:id",v=version,k=kind,a=actor,id=day_code)
        else:
            version=1
            day_code=insert(db,'at_schedule_day',dict(employee_code=emp,work_date=day,day_type=kind,status='PUBLISHED',version=version,created_by=actor,updated_by=actor))
        previous_by_slot={r['shift_sequence']:r for r in previous}
        saved=[]
        for r in items:
            slot=r['shift_sequence']; old=previous_by_slot.get(slot)
            source=one(db,'SELECT reason FROM at_schedule_item WHERE schedule_item_code=:id',id=r['schedule_item_code'])
            r.update(day_code=day_code,reason_snapshot=source['reason'] if source else None,**window_fields(r))
            if old:
                code=old['day_item_code']
                # Stable item identity: update only its live state. Store the full old version below.
                r.update(version=old['version']+1,change_reason=why)
                for key in ('day_code','employee_code','work_date'):
                    r.pop(key,None)
                execute(db,'UPDATE at_schedule_day_item SET '+','.join(f'{k}=:{k}' for k in r)+',published_at=CURRENT_TIMESTAMP WHERE day_item_code=:key',key=code,**r)
            else:
                code=insert(db,'at_schedule_day_item',r)
            codes.append(code)
            current=one(db,'SELECT * FROM at_schedule_day_item WHERE day_item_code=:id',id=code); saved.append(current)
            insert(db,'at_schedule_day_item_log',dict(day_code=day_code,day_item_code=code,previous_day_item_code=None,action='REVISED' if old else 'CREATED',old_version=old['version'] if old else None,new_version=current['version'],before_data=snapshot(old) if old else None,after_data=snapshot(current),change_reason=why,changed_by=actor))
        slots={r['shift_sequence'] for r in items}
        for old in previous:
            if old['shift_sequence'] not in slots:
                code=old['day_item_code']
                execute(db,"UPDATE at_schedule_day_item SET is_current=0,status='CANCELLED',version=version+1,change_reason=:why WHERE day_item_code=:id",why=why,id=code)
                removed=one(db,'SELECT * FROM at_schedule_day_item WHERE day_item_code=:id',id=code)
                insert(db,'at_schedule_day_item_log',dict(day_code=day_code,day_item_code=code,previous_day_item_code=None,action='REMOVED',old_version=old['version'],new_version=removed['version'],before_data=snapshot(old),after_data=snapshot(removed),change_reason=why,changed_by=actor))
        new_day=one(db,'SELECT * FROM at_schedule_day WHERE day_code=:id',id=day_code)
        insert(db,'at_schedule_day_log',dict(day_code=day_code,action='REVISED' if revise else 'CREATED',old_version=old_day['version'] if old_day else None,new_version=version,before_data=snapshot({'day':old_day,'items':previous}) if old_day else None,after_data=snapshot({'day':new_day,'items':saved}),change_reason=why,changed_by=actor))
    return codes
