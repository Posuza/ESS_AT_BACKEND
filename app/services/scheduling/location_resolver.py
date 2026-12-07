"""Read-only location resolution for a specific employee and work date."""
from datetime import date
from sqlalchemy import select, Table, MetaData


def resolve_location(db, *, employee_code, work_date, shift_type, location_type,
                     location_id=None, group_code=None):
    """Return preview eligibility, not GPS or attendance authorization."""
    day = date.fromisoformat(str(work_date)[:10])
    kind = str(location_type or '').strip().upper()
    group = str(group_code or '').strip() or None
    def result(state, locations=(), reason=None):
        return {"state": state, "location_type": kind or None,
                "group_code": group, "locations": list(locations), "reason": reason}
    if str(shift_type).upper() in ('OFF', 'HOLIDAY'):
        return result('NOT_APPLICABLE')
    if str(shift_type).upper() != 'WORK':
        return result('UNRESOLVED', reason='Unknown shift type')
    if kind == 'UNSPECIFIED':
        return result('UNRESTRICTED')
    if kind == 'SPECIFIED':
        t=Table('at_site_location',MetaData(),autoload_with=db.connection())
        rows=db.execute(select(t.c.location_id,t.c.location_name).where(t.c.location_id==location_id,t.c.is_active==1)).mappings().all()
    elif kind in ('GROUP_ASSIGNMENT', 'MULTI_GROUP_ASSIGNMENT'):
        from app.services.attendance_group_gate import policy_group_sites
        if (kind == 'GROUP_ASSIGNMENT' and not group) or location_id is not None or (kind == 'MULTI_GROUP_ASSIGNMENT' and group_code is not None):
            return result('UNRESOLVED', reason='Invalid group policy configuration')
        sites = policy_group_sites(db, employee_code, day, kind, group)
        if not sites:
            return result('UNRESOLVED', reason='No eligible active location')
        return result('RESOLVED', [{'location_id': site.location_id,
                                    'location_name': site.location_name} for site in sites])
    else:
        return result('UNRESOLVED', reason='Missing or unknown location type')
    if not rows:
        return result('UNRESOLVED', reason='No eligible active location')
    return result('RESOLVED', [dict(row) for row in rows])


def resolve_shift_locations(db, shift):
    return {side: resolve_location(db, employee_code=shift['employee_code'],
        work_date=shift['work_date'], shift_type=shift['shift_type'],
        location_type=shift.get(side+'_location_type'),
        location_id=shift.get(side+'_location_id'),
        group_code=shift.get(side+'_group_code')) for side in ('checkin','checkout')}
