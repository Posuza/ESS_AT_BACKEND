import pytest
from fastapi import HTTPException
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, insert, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import NoSuchTableError

from app.core.reference_validation import (
    commit_with_reference_scope, install_reference_validation, validate_references,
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


def test_regular_group_commit_without_history(db):
    session, _, _, group = db
    session.execute(insert(group).values(id=1))
    session.commit()
    assert session.execute(select(group.c.id)).scalar_one() == 1


def test_regular_invalid_location_reference_rejected(db):
    session, _, assignment, _ = db
    session.execute(insert(assignment).values(id=1, location_code="MISSING"))
    with pytest.raises(HTTPException):
        session.commit()
    session.rollback()


def test_explicit_full_integrity_check_still_checks_history(db):
    session, _, _, _ = db
    with pytest.raises(NoSuchTableError):
        validate_references(session)


def test_scope_clears_after_commit_and_rollback(db):
    session, _, assignment, group = db
    session.execute(insert(group).values(id=1))
    commit_with_reference_scope(session, "at_user_group")
    session.execute(insert(assignment).values(id=2, location_code="MISSING"))
    with pytest.raises(HTTPException):
        session.commit()
    session.rollback()
    session.execute(insert(group).values(id=3))
    session.commit()
    assert session.execute(select(group.c.id).order_by(group.c.id)).scalars().all() == [1, 3]


def test_orm_employee_profile_update_does_not_require_shifts():
    from sqlalchemy.orm import declarative_base
    base = declarative_base()

    class Employee(base):
        __tablename__ = "employees"
        employee_code = Column(String, primary_key=True)
        name = Column(String)

    engine = create_engine("sqlite://")
    base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    install_reference_validation(factory)
    with factory() as session:
        session.add(Employee(employee_code="E1", name="old"))
        session.commit()
        row = session.get(Employee, "E1")
        row.name = "new"
        session.commit()
        assert row.name == "new"
        session.delete(row)
        with pytest.raises(NoSuchTableError):
            session.commit()
        session.rollback()
    engine.dispose()


def test_sqlite_writer_reservation_without_history():
    from app.core.code_sequences import writer_lock
    engine = create_engine("sqlite://")
    factory = sessionmaker(bind=engine)
    with factory() as session:
        session.execute(select(1))
        writer_lock(session)
        assert session.connection().connection.driver_connection.in_transaction
        writer_lock(session)
        session.rollback()
    engine.dispose()
