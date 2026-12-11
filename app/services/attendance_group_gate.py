# ESS_REDUCED_LOCATION_V1
from app.core.table_registry import get_table
from sqlalchemy import text, select, Table, MetaData, literal
import json
from fastapi import HTTPException

# Higher priority wins when multiple effective assignments overlap.
LOCATION_STATUS_PRIORITY = {'NORMAL': 0, 'TEMPORARY': 1, 'SPECIAL': 2, 'ABNORMAL': 3}
SUPPORTED_LOCATION_STATUSES = frozenset(LOCATION_STATUS_PRIORITY)

def preferred_location_status(statuses):
    return max((st for st in statuses if st in SUPPORTED_LOCATION_STATUSES), key=LOCATION_STATUS_PRIORITY.__getitem__, default=None)

QUERY = """SELECT a.assignment_code,s.location_id,a.status FROM at_location_assignment a
JOIN at_site_location s ON s.location_code=a.location_code
WHERE a.is_active=1 AND a.is_deleted=0 AND a.start_date<=:day AND a.end_date>=:day
AND EXISTS (SELECT 1 FROM json_each(a.employee_snapshot) m WHERE m.value=:employee)
AND EXISTS (SELECT 1 FROM at_user_group gm WHERE gm.group_code=a.group_code AND gm.employee_code=:employee AND gm.is_active=1 AND gm.is_deleted=0)
ORDER BY a.assignment_code,s.location_id"""
def group_sql(db, sql):
    if db.get_bind().dialect.name == "mysql":
        return sql.replace("EXISTS (SELECT 1 FROM json_each(a.employee_snapshot) m WHERE m.value=:employee)", "JSON_CONTAINS(a.employee_snapshot, JSON_QUOTE(CAST(:employee AS CHAR))) = 1")
    return sql

def _group_rows(db, employee_code, work_date):
    metadata=MetaData()
    a=get_table(db,'at_location_assignment')
    s=get_table(db,'at_site_location')
    if 'employee_code' in a.c:
        stmt = select(a.c.assignment_code, s.c.location_id, literal('NORMAL').label('status'), literal(None).label('group_code')).select_from(a.join(s,s.c.location_code==a.c.location_code)).where(a.c.employee_code==employee_code,a.c.is_active==1,s.c.is_active==1).order_by(a.c.assignment_code,s.c.location_id)
        return list(db.execute(stmt))
    g=get_table(db,'at_user_group')
    member=select(literal(1)).where(g.c.group_code==a.c.group_code,g.c.employee_code==employee_code,g.c.is_active==1,g.c.is_deleted==0).exists()
    stmt=select(a.c.assignment_code,s.c.location_id,a.c.status,a.c.group_code,a.c.employee_snapshot).select_from(a.join(s,s.c.location_code==a.c.location_code)).where(a.c.is_active==1,a.c.is_deleted==0,a.c.start_date<=work_date,a.c.end_date>=work_date,member).order_by(a.c.assignment_code,s.c.location_id)
    result=[]
    for row in db.execute(stmt):
        snapshot=row.employee_snapshot
        try:
            snapshot=json.loads(snapshot) if isinstance(snapshot,str) else snapshot
        except (ValueError,TypeError):
            raise HTTPException(409,'Invalid location assignment snapshot')
        if not isinstance(snapshot,list):
            raise HTTPException(409,'Invalid location assignment snapshot')
        if employee_code in snapshot:
            result.append(row)
    return result

def group_name(db,employee_code,group_code):
    from app.services.location_authorization import uses_direct_locations
    if uses_direct_locations(db): return None
    g=get_table(db,'at_user_group')
    return db.scalar(select(g.c.group_name).where(g.c.group_code==group_code,g.c.employee_code==employee_code,g.c.is_active==1,g.c.is_deleted==0))

def resolve_group_assignment(rows,location_id):
    rows=list(rows)
    if not rows: return None
    preferred = preferred_location_status(st for _,site,st in rows if site==location_id)
    matches=sorted({code for code,site,st in rows if site==location_id and st==preferred}) if preferred is not None else []
    if not matches: raise HTTPException(403,'Location is not permitted by group assignment')
    return matches[0]
def validate_group_location(db,employee_code,work_date,site):
    rows = selected_group_rows(db,employee_code,work_date)
    from app.services.location_authorization import uses_direct_locations
    if uses_direct_locations(db) and not rows:
        raise HTTPException(403,'No active employee location assignment')
    return resolve_group_assignment(rows,getattr(site,'location_id',None))


def permitted_group_sites(db, employee_code, work_date, selected_group=None):
    from app.models.site_location import SiteLocation
    candidates=selected_group_rows(db, employee_code, work_date, selected_group)
    result=[]
    for location_id in sorted({site for _,site,st in candidates if st in SUPPORTED_LOCATION_STATUSES}):
        site=db.get(SiteLocation,location_id)
        if site is not None and site.is_active and not getattr(site,'is_deleted',False) and site.latitude is not None and site.longitude is not None:
            result.append(site)
    return result

def permitted_shift_group_sites(db, employee_code, work_date, selected_group):
    if not str(selected_group or '').strip():
        return []
    return permitted_group_sites(db, employee_code, work_date, selected_group)


def policy_group_sites(db, employee_code, work_date, policy, selected_group=None):
    """Both group modes resolve all effective employee assignments.

    Legacy named group codes are descriptive only, not punch restrictions.
    """
    if policy in ('GROUP_ASSIGNMENT', 'MULTI_GROUP_ASSIGNMENT'):
        return permitted_group_sites(db, employee_code, work_date)
    return []


def group_site_payload(site):
    return dict(location_id=site.location_id,location_code=getattr(site,"location_code",None),location_type='SPECIFIED',contract_code=getattr(site,'contract_code',None),location_name=site.location_name,latitude=float(site.latitude),longitude=float(site.longitude),radius_meter=site.radius_meter,grace_meter=site.grace_meter,location_detail=site.location_detail,allowed_actions=[])

# ESS_GROUP_SHIFT_MODE_V1


def group_location_statuses(db, employee_code, work_date):
    """Display classification only; never grants permission to punch."""
    result = {}
    for _, site, status in selected_group_rows(db,employee_code,work_date):
        preferred = preferred_location_status((result.get(str(site)), status))
        if preferred is not None:
            result[str(site)] = preferred
    return result


# Named group selection remains available for configuration; attendance uses effective assignments.
def selected_shift_group(plan, kind):
    return ((getattr(plan, 'snapshot', None) or {}).get(kind + '_group_code'))

def selected_group_rows(db, employee_code, work_date, selected_group=None):
    rows=_group_rows(db,employee_code,work_date)
    from app.services.location_authorization import uses_direct_locations
    return [(row.assignment_code,row.location_id,row.status) for row in rows if uses_direct_locations(db) or selected_group is None or row.group_code==selected_group]

def validate_shift_group(db, employee_code, work_date, group_code):
    from app.services.location_authorization import uses_direct_locations
    if uses_direct_locations(db):
        if not permitted_group_sites(db,employee_code,work_date):
            raise HTTPException(422,'Employee has no permitted active location')
        return 'Employee assignments'
    name=group_name(db,employee_code,group_code)
    if name is None:
        raise HTTPException(422, 'Selected group is not available to this employee')
    if not permitted_group_sites(db, employee_code, work_date, group_code):
        raise HTTPException(422, 'Selected group has no permitted location for this date')
    return name

def validate_selected_shift_location(db, plan, kind, site):
    group = selected_shift_group(plan, kind)
    policy = getattr(plan, kind + '_location_type', None)
    if policy not in ('GROUP_ASSIGNMENT', 'MULTI_GROUP_ASSIGNMENT'):
        raise HTTPException(403, 'Invalid group location policy')
    if getattr(site, 'location_id', None) not in {s.location_id for s in policy_group_sites(db, plan.employee_code, plan.work_date, policy, group)}:
        raise HTTPException(403, 'No permitted active location for this shift')
    rows = selected_group_rows(db, plan.employee_code, plan.work_date)
    if not rows:
        raise HTTPException(403, 'No effective group assignment')
    code = resolve_group_assignment(rows, getattr(site,'location_id',None))
    if code is None:
        raise HTTPException(403, 'No effective group assignment')
    return code

# ESS_NAMED_SHIFT_GROUP_V1

# ESS_AUTO_GROUP_BACKEND_V4


def group_names_by_location(db,employee_code,work_date):
    result={}
    for row in _group_rows(db,employee_code,work_date):
        if row.status not in SUPPORTED_LOCATION_STATUSES:
            continue
        name=group_name(db,employee_code,row.group_code)
        if name is not None:
            result.setdefault(row.location_id,set()).add(name)
    return {key:sorted(values) for key,values in result.items()}


def effective_group_location_payloads(db, employee_code, work_date):
    """Visibility only: include effective NORMAL and ABNORMAL assignments."""
    from app.models.site_location import SiteLocation
    items = {}
    for row in _group_rows(db, employee_code, work_date):
        if row.status not in SUPPORTED_LOCATION_STATUSES:
            continue
        site = db.get(SiteLocation, row.location_id)
        if site is None or not site.is_active or getattr(site, 'is_deleted', False):
            continue
        if site.latitude is None or site.longitude is None:
            continue
        item = items.setdefault(row.location_id, dict(group_site_payload(site),
            assignment_status=row.status, group_names=[]))
        item['assignment_status'] = preferred_location_status((item['assignment_status'], row.status))
        name = group_name(db, employee_code, row.group_code)
        if name and name not in item['group_names']:
            item['group_names'].append(name)
    for item in items.values():
        item['group_names'].sort()
    return list(items.values())


def recorded_location_status(db, employee_code, work_date, site):
    """Use the existing attendance status vocabulary; abnormal assignments are valid punches."""
    if site is None:
        return 'UNKNOWN'
    location_id = getattr(site, 'location_id', None)
    if location_id is None:
        return 'UNKNOWN'
    preferred = preferred_location_status(st for _, sid, st in selected_group_rows(db, employee_code, work_date) if sid == location_id)
    # Preserve the historical ABNORMAL -> WRONG recording contract.
    return 'WRONG' if preferred == 'ABNORMAL' else preferred or 'NORMAL'
