"""Resolve official employee sessions and capture immutable rules."""
from datetime import date, datetime, time, timedelta
import json
from .roster_repository import LOC, fail, one
from .roster_validation import validate

def snapshot_site(db,kind,id,cache):
    if kind=='UNREGISTERED' and id is None: return {'type':kind,'id':None,'name':None}
    if kind!='REGISTERED' or id is None: fail('Unresolved location')
    if id not in cache:
        s=one(db,'SELECT location_id,location_name,latitude,longitude,radius_meter,grace_meter,is_active FROM at_site_location WHERE location_id=:id',id=id)
        if not s or not s['is_active']: fail(f'Inactive or missing site {id}')
        cache[id]={'type':kind,'id':id,'name':s['location_name'],'latitude':s['latitude'],'longitude':s['longitude'],'radius_meter':s['radius_meter'],'grace_meter':s['grace_meter']}
    return cache[id]


def make_sessions(db,p,actor,historical=False):
    dates,members,grouped=validate(db,p,historical=historical); shifts={}; sites={}; output=[]
    for e,periods in members.items():
        employee=[]
        for d in dates:
            m=next((m for m in periods if m['effective_from']<=d<=m['effective_to']),None)
            if m is None: continue
            shared=grouped[d,None]; custom=grouped.get((d,e)); selected=custom or shared
            for i in sorted(selected,key=lambda x:x['shift_sequence']):
                rec={'schedule_code':p['id'],'schedule_member_code':m.get('schedule_member_code'),'schedule_item_code':i.get('schedule_item_code'),'employee_code':e,'work_date':d,'shift_sequence':i['shift_sequence'],'day_type':i['day_type'],'work_mode':i['work_mode'],'shift_code':i['shift_code'],'schedule_code_snapshot':p['code'],'schedule_name':p['name'],'shift_code_snapshot':None,'shift_name':None,'planned_start_at':None,'planned_end_at':None,'shift_rules_snapshot':None,'location_rules_snapshot':None,'published_by':actor}
                for k in LOC: rec[k]=None
                rec.update(checkin_location_name=None,checkout_location_name=None)
                if i['day_type']=='WORK':
                    id=i['shift_code']
                    if id not in shifts: shifts[id]=one(db,'SELECT * FROM at_shift WHERE shift_code=:id',id=id)
                    s=shifts[id]
                    if not s or not s['is_active'] or s['mark_flag'] or str(s['effective_from'])[:10]>d or (s['effective_to'] and str(s['effective_to'])[:10]<d): fail(f'Invalid shift {id} for {d}')
                    st=datetime.combine(date.fromisoformat(d),time.fromisoformat(i['planned_start_time'] or s['start_time'])); en=datetime.combine(date.fromisoformat(d),time.fromisoformat(i['planned_end_time'] or s['end_time']))
                    if en<=st: en+=timedelta(days=1)
                    if en-st>=timedelta(days=1): fail('A shift must be shorter than 24 hours')
                    rec.update(shift_code_snapshot=s['shift_code'],shift_name=s['shift_name'],planned_start_at=st.isoformat(' '),planned_end_at=en.isoformat(' '),shift_rules_snapshot=json.dumps({k:v for k,v in s.items() if k not in ('created_by','updated_by')},default=str,ensure_ascii=False))
                    loc={}
                    for prefix in ('checkin','checkout'):
                        tk,ik=prefix+'_location_type',prefix+'_location_id'
                        shared_slot=next((x for x in shared if x['shift_sequence']==i['shift_sequence']),None)
                        source=next((x for x in (i,shared_slot,p) if x and x.get(tk)),None)
                        if source is None: fail('Unresolved location')
                        site=snapshot_site(db,source[tk],source[ik],sites);loc[prefix]=site
                        rec.update({tk:site['type'],ik:site['id'],prefix+'_location_name':site['name']})
                    rec['location_rules_snapshot']=json.dumps(loc,default=str,ensure_ascii=False)
                employee.append(rec)
        working=sorted((r for r in employee if r['day_type']=='WORK'),key=lambda r:r['planned_start_at'])
        for a,b in zip(working,working[1:]):
            if a['planned_end_at']>b['planned_start_at']: fail(f'Overlapping shifts for {e}: {a["work_date"]}, {b["work_date"]}',409)
        output.extend(employee)
        if len(output)>100000: fail("Pilot publication limit is 100,000 sessions; split this roster into smaller batches")
    return output


