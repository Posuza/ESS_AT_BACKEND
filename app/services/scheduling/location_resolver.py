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
        from app.services.attendance_group_gate import permitted_shift_group_sites
        if not group:
            return result('UNRESOLVED', reason='Named group is required')
        sites = permitted_shift_group_sites(db, employee_code, day, group)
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
