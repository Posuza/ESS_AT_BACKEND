"""Read-only location resolution for a specific employee and work date."""
from datetime import date
from sqlalchemy import text


def resolve_location(db, *, employee_code, work_date, shift_type, location_type,
                     location_id=None, group_code=None):
    """Return preview eligibility, not GPS or attendance authorization."""
    day = date.fromisoformat(str(work_date)[:10]).isoformat()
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
        rows = db.execute(text("""SELECT location_id, location_name FROM at_site_location
            WHERE location_id=:location_id AND is_active=1"""),
            {'location_id': location_id}).mappings().all()
    elif kind == 'GROUP_ASSIGNMENT':
        rows = db.execute(text("""SELECT DISTINCT l.location_id, l.location_name
            FROM at_user_group g JOIN at_location_assignment a ON a.group_code=g.group_code
            JOIN at_site_location l ON l.location_id=a.location_id
            WHERE g.employee_code=:employee AND g.is_active=1 AND g.is_deleted=0
              AND (:group_code IS NULL OR g.group_code=:group_code)
              AND a.is_active=1 AND a.is_deleted=0 AND UPPER(a.status)='NORMAL'
              AND (a.start_date IS NULL OR a.start_date<=:day)
              AND (a.end_date IS NULL OR a.end_date>=:day)
              AND l.is_active=1 ORDER BY l.location_id"""),
            {'employee': employee_code, 'group_code': group, 'day': day}).mappings().all()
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
