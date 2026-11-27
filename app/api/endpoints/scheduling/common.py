"""Shared scheduling access and validation."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Literal
from fastapi import HTTPException
from app.api.endpoints import attendance_schedules as legacy, team_schedules as team
from app.api.endpoints.hr_workspace import require_hr_or_admin
from app.api.endpoints.hr_governance import _check
from app.models.employees import Employees
from app.models.route import Route
from app.models.site_location import SiteLocation

Mode = Literal['hr','team']
Scope = Literal['FIELD','DEPARTMENT','DIVISION','SECTOR','ZONE','ROUTE','EMPLOYEE']
LocationType = Literal['REGISTERED','UNREGISTERED']

def today(): return datetime.now(ZoneInfo('Asia/Bangkok')).date()


def days(start, end):
    n=(end-start).days+1
    if not 1 <= n <= 366: raise HTTPException(400,'Choose a date range of 1–366 days')
    return [start+timedelta(days=i) for i in range(n)]


def access(db,actor,mode):
    if not actor.is_active: raise HTTPException(403,'Inactive account')
    if mode=='hr': require_hr_or_admin(db,actor)
    else: team.require_team_manager(db,actor)


def write_access(db,actor,mode):
    access(db,actor,mode)
    if mode=='hr': _check(db,actor,'attendance.schedule_manage','attendance','schedule_manage')


def check_target(db,actor,mode,p):
    if mode=='team' and (p.target_scope!='EMPLOYEE' or p.target_id not in team.team_codes(db,actor)): raise HTTPException(403,'Only team employees may be assigned')
    models={'FIELD':legacy.FieldModel,'DEPARTMENT':legacy.Department,'DIVISION':legacy.Divisions,'SECTOR':legacy.Sector,'ZONE':legacy.Zone,'ROUTE':legacy.Route}
    if p.target_scope=='EMPLOYEE': target=db.get(Employees,p.target_id)
    else:
        try: target=db.get(models[p.target_scope],int(p.target_id))
        except ValueError: target=None
    if target is None: raise HTTPException(400,'Assignment target does not exist')


def belongs(db,employee,scope,id):
    if not employee or not employee.is_active: return False
    if scope=='EMPLOYEE': return employee.employee_code==id
    if scope in {'FIELD','DEPARTMENT','DIVISION','ROUTE'}: return str(getattr(employee,{'FIELD':'field_id','DEPARTMENT':'department_id','DIVISION':'division_id','ROUTE':'routes_id'}[scope]))==id
    route=db.get(Route,employee.routes_id) if employee.routes_id is not None else None
    return route is not None and str(getattr(route,'sector_id' if scope=='SECTOR' else 'zone_id'))==id


def check_sites(db,obj):
    for k in ('checkin_location_id','checkout_location_id'):
        i=getattr(obj,k)
        if i is not None:
            site=db.get(SiteLocation,i)
            if not site or not site.is_active: raise HTTPException(400,f'Location {i} is not active')


