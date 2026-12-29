import pytest
from fastapi import HTTPException
from app.services import location_authorization as auth
from sqlalchemy import inspect

class DB:
    def connection(self):
        return self

def setup(monkeypatch,grant,sites):
    monkeypatch.setattr(auth,"uses_direct_locations",lambda db: True)
    monkeypatch.setattr(auth,"active_unassigned",lambda db,employee: grant)
    monkeypatch.setattr(auth,"regular_sites",lambda db,employee: sites)
    import sqlalchemy
    from types import SimpleNamespace
    monkeypatch.setattr(sqlalchemy,"inspect",lambda conn: SimpleNamespace(has_table=lambda name: True))

def test_active_grant_keeps_registered_selection_and_allows_explicit_outside(monkeypatch):
    setup(monkeypatch,{"is_active":1},[{"location_id":3}])
    assert auth.punch_location_type(DB(),"E1","GROUP_ASSIGNMENT",3,explicit_selection=True)=="GROUP_ASSIGNMENT"
    assert auth.punch_location_type(DB(),"E1","GROUP_ASSIGNMENT",None,explicit_selection=True)=="UNSPECIFIED"
    with pytest.raises(HTTPException):
        auth.punch_location_type(DB(),"E1","GROUP_ASSIGNMENT",5,explicit_selection=True)

def test_expired_explicit_outside_selection_cannot_fall_back_to_regular_site(monkeypatch):
    setup(monkeypatch,None,[{"location_id":3}])
    with pytest.raises(HTTPException):
        auth.punch_location_type(DB(),"E1","GROUP_ASSIGNMENT",None,explicit_selection=True)

def test_expired_grant_requires_assigned_site(monkeypatch):
    setup(monkeypatch,None,[{"location_id":3}])
    assert auth.punch_location_type(DB(),"E1","UNSPECIFIED",3)=="GROUP_ASSIGNMENT"
    with pytest.raises(HTTPException):
        auth.punch_location_type(DB(),"E1","UNSPECIFIED",5)

def test_no_grant_no_location_denied(monkeypatch):
    setup(monkeypatch,None,[])
    with pytest.raises(HTTPException):
        auth.punch_location_type(DB(),"E1","UNSPECIFIED",None)
