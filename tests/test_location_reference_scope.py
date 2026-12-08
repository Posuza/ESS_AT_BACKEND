import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, insert, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import NoSuchTableError
from fastapi import HTTPException

from app.core.reference_validation import validate_references
from app.core.at_auditlog import dedicated_history, should_emit_request_audit
from app.core.code_sequences import writer_lock


def test_group_commit_does_not_need_attendance_tables():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    group = Table("at_user_group", metadata, Column("id", Integer, primary_key=True))
    metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        writer_lock(session)
        session.execute(insert(group).values(id=1))
        session.commit()
        assert session.execute(select(group.c.id)).scalar_one() == 1
    engine.dispose()


def test_explicit_diagnostics_still_available():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    Table("at_site_location", metadata, Column("location_code", String, primary_key=True))
    assignment = Table("at_location_assignment", metadata, Column("id", Integer, primary_key=True),
                       Column("location_code", String))
    metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        session.execute(insert(assignment).values(id=1, location_code="MISSING"))
        with pytest.raises(HTTPException) as exc:
            validate_references(session, {"at_location_assignment"}, include_history=False)
        assert exc.value.status_code == 409
        session.rollback()
        with pytest.raises(NoSuchTableError):
            validate_references(session)
    engine.dispose()


def test_dedicated_history_skips_only_successful_request_duplicate():
    @dedicated_history
    def endpoint():
        pass

    assert not should_emit_request_audit(endpoint, 200)
    assert not should_emit_request_audit(endpoint, 201)
    assert should_emit_request_audit(endpoint, 403)
    assert should_emit_request_audit(endpoint, 500)
    assert should_emit_request_audit(lambda: None, 200)
    assert should_emit_request_audit(None, 200)
