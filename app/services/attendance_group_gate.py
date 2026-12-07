# ESS_REDUCED_LOCATION_V1
from sqlalchemy import text
from fastapi import HTTPException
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

def resolve_group_assignment(rows,location_id):
    rows=list(rows)
    if not rows: return None
    if any(site==location_id and st=='ABNORMAL' for _,site,st in rows): raise HTTPException(403,'Location denied by group assignment')
    matches=sorted({code for code,site,st in rows if site==location_id and st=='NORMAL'})
    if not matches: raise HTTPException(403,'Location is not permitted by group assignment')
    return matches[0]
def validate_group_location(db,employee_code,work_date,site):
    return resolve_group_assignment(db.execute(text(group_sql(db, QUERY)),{'employee':employee_code,'day':str(work_date)}).all(),getattr(site,'location_id',None))


def permitted_group_sites(db, employee_code, work_date, selected_group=None):
    from app.models.site_location import SiteLocation
    candidates=selected_group_rows(db, employee_code, work_date, selected_group)
    denied={site for _,site,st in candidates if st=='ABNORMAL'}
    result=[]
    for location_id in sorted({site for _,site,st in candidates if st=='NORMAL'}-denied):
        site=db.get(SiteLocation,location_id)
        if site is not None and site.is_active and not getattr(site,'is_deleted',False) and site.latitude is not None and site.longitude is not None:
            result.append(site)
    return result

def permitted_shift_group_sites(db, employee_code, work_date, selected_group):
    if not str(selected_group or '').strip():
        return []
    return permitted_group_sites(db, employee_code, work_date, selected_group)


def policy_group_sites(db, employee_code, work_date, policy, selected_group=None):
    if policy == 'MULTI_GROUP_ASSIGNMENT':
        if selected_group is not None:
            return []
        return permitted_group_sites(db, employee_code, work_date)
    if policy == 'GROUP_ASSIGNMENT':
        return permitted_shift_group_sites(db, employee_code, work_date, selected_group)
    return []


def group_site_payload(site):
    return dict(location_id=site.location_id,location_code=getattr(site,"location_code",None),location_type='SPECIFIED',contract_code=getattr(site,'contract_code',None),location_name=site.location_name,latitude=float(site.latitude),longitude=float(site.longitude),radius_meter=site.radius_meter,grace_meter=site.grace_meter,location_detail=site.location_detail,allowed_actions=[])

# ESS_GROUP_SHIFT_MODE_V1


def group_location_statuses(db, employee_code, work_date):
    """Display classification only; never grants permission to punch."""
    result = {}
    for _, site, status in db.execute(text(group_sql(db, QUERY)), {'employee': employee_code, 'day': str(work_date)}).all():
        if status == 'ABNORMAL':
            result[str(site)] = 'ABNORMAL'
        elif status == 'NORMAL' and str(site) not in result:
            result[str(site)] = 'NORMAL'
    return result


# Named group selection narrows normal permissions; any effective denial still wins.
def selected_shift_group(plan, kind):
    return ((getattr(plan, 'snapshot', None) or {}).get(kind + '_group_code'))

def selected_group_rows(db, employee_code, work_date, selected_group=None):
    rows = db.execute(text(group_sql(db, QUERY)), {'employee': employee_code, 'day': str(work_date)}).all()
    if selected_group is None:
        return rows
    codes = set(db.execute(text(group_sql(db, """SELECT DISTINCT a.assignment_code FROM at_location_assignment a
        WHERE a.group_code=:group_code AND a.is_active=1 AND a.is_deleted=0
        AND a.start_date<=:day AND a.end_date>=:day
        AND EXISTS (SELECT 1 FROM at_user_group g WHERE g.group_code=a.group_code
        AND g.employee_code=:employee AND g.is_active=1 AND g.is_deleted=0)
        AND EXISTS (SELECT 1 FROM json_each(a.employee_snapshot) m WHERE m.value=:employee)""")),
        {'group_code': selected_group, 'employee': employee_code, 'day': str(work_date)}).scalars().all())
    return [row for row in rows if row[2] == 'ABNORMAL' or row[0] in codes]

def validate_shift_group(db, employee_code, work_date, group_code):
    name = db.execute(text("""SELECT group_name FROM at_user_group WHERE group_code=:group_code
        AND employee_code=:employee AND is_active=1 AND is_deleted=0"""),
        {'group_code':group_code,'employee':employee_code}).scalar()
    if name is None:
        raise HTTPException(422, 'Selected group is not available to this employee')
    if not permitted_group_sites(db, employee_code, work_date, group_code):
        raise HTTPException(422, 'Selected group has no permitted location for this date')
    return name

def validate_selected_shift_location(db, plan, kind, site):
    group = selected_shift_group(plan, kind)
    policy = getattr(plan, kind + '_location_type', None)
    if policy == 'MULTI_GROUP_ASSIGNMENT':
        if group is not None:
            raise HTTPException(403, 'Automatic group policy cannot specify a group')
    elif policy != 'GROUP_ASSIGNMENT' or not str(group or '').strip():
        raise HTTPException(403, 'Named group is required for this shift')
    if getattr(site, 'location_id', None) not in {s.location_id for s in policy_group_sites(db, plan.employee_code, plan.work_date, policy, group)}:
        raise HTTPException(403, 'No permitted active location for this shift')
    rows = selected_group_rows(db, plan.employee_code, plan.work_date, group)
    if not rows:
        raise HTTPException(403, 'No effective group assignment')
    code = resolve_group_assignment(rows, getattr(site,'location_id',None))
    if code is None:
        raise HTTPException(403, 'No effective group assignment')
    return code

# ESS_NAMED_SHIFT_GROUP_V1

# ESS_AUTO_GROUP_BACKEND_V4
