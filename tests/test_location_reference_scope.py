import pytest
from fastapi import HTTPException
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, insert, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import NoSuchTableError

from app.core.reference_validation import (
    commit_with_reference_scope, install_reference_validation,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    site = Table("at_site_location", metadata, Column("location_code", String, primary_key=True))
    assignment = Table("at_location_assignment", metadata, Column("id", Integer, primary_key=True),
                       Column("location_code", String))
    group = Table("at_user_group", metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    install_reference_validation(factory)
    with factory() as session:
        yield session, site, assignment, group
    engine.dispose()


def test_group_commit_without_attendance_history(db):
    session, site, assignment, group = db
    session.execute(insert(site).values(location_code="SL905"))
    session.execute(insert(group).values(id=1))
    session.execute(insert(assignment).values(id=1, location_code="SL905"))
    commit_with_reference_scope(session, "at_user_group", "at_location_assignment", "at_location_assignment_log")
    assert session.execute(select(group.c.id)).scalar_one() == 1


def test_invalid_location_reference_still_rejected(db):
    session, _, assignment, _ = db
    session.execute(insert(assignment).values(id=1, location_code="MISSING"))
    with pytest.raises(HTTPException) as exc:
        commit_with_reference_scope(session, "at_location_assignment")
    assert exc.value.status_code == 409
    session.rollback()
    assert session.execute(select(assignment.c.id)).first() is None


def test_scope_does_not_leak_to_regular_commit(db):
    session, _, _, group = db
    session.execute(insert(group).values(id=1))
    commit_with_reference_scope(session, "at_user_group")
    session.execute(insert(group).values(id=2))
    with pytest.raises(NoSuchTableError):
        session.commit()
    session.rollback()
