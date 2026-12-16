from datetime import datetime
import pytest
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, String, Text, DateTime, select
from sqlalchemy.orm import Session
from app.services.scheduling.calendar_assignment import adjustment_history

@pytest.mark.parametrize("text_key", [True, False])
def test_adjustment_history_accepts_rebuilt_and_fresh_schema(text_key):
    engine = create_engine("sqlite://")
    md = MetaData()
    table = Table("at_emp_shift_log", md,
        Column("emp_shift_log_code", String(80) if text_key else Integer, primary_key=True, nullable=False),
        Column("emp_shift_code", String(80), nullable=False),
        Column("action", String(64), nullable=False),
        Column("before_data", Text), Column("after_data", Text),
        Column("change_reason", Text), Column("changed_by", String(6)),
        Column("changed_at", DateTime, nullable=False))
    try:
        md.create_all(engine)
        with Session(engine) as db:
            adjustment_history(db,"ADJ1","CREATE",None,{"reason":"test"},"ADM001","test")
            adjustment_history(db,"ADJ1","UPDATE",{"reason":"test"},{"reason":"new"},"ADM001","new")
            db.commit()
            rows=db.execute(select(table)).mappings().all()
            assert len(rows)==2
            assert len({row["emp_shift_log_code"] for row in rows})==2
            assert {row["action"] for row in rows}=={"ADJUSTMENT_CREATE","ADJUSTMENT_UPDATE"}
    finally:
        engine.dispose()
