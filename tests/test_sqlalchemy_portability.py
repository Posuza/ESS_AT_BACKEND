"""Disposable database tests for the shared SQLAlchemy table registry."""
import os
import unittest
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, String, Date, select, insert, update, delete
from sqlalchemy.orm import Session
from sqlalchemy.exc import NoSuchTableError
from datetime import date
from app.core.table_registry import get_table, clear_table_registry

class PortabilityTests(unittest.TestCase):
    def test_shared_queries(self):
        urls=['sqlite+pysqlite:///:memory:']
        if os.environ.get('ESS_TEST_MYSQL_URL'):
            urls.append(os.environ['ESS_TEST_MYSQL_URL'])
        for url in urls:
            with self.subTest(dialect=url.split(':')[0]):
                engine=create_engine(url)
                meta=MetaData()
                t=Table('ess_ci_portability_fixture',meta,Column('id',Integer,primary_key=True),Column('usage',String(20)),Column('day',Date))
                try:
                    meta.create_all(engine)
                    with Session(engine) as db:
                        table=get_table(db,t.name)
                        self.assertIs(table,get_table(db,t.name))
                        db.execute(insert(table).values(id=1,usage='unused',day=date(2026,12,7)))
                        db.commit()
                        self.assertEqual(db.scalar(select(table.c.usage).where(table.c.day==date(2026,12,7))),'unused')
                        db.execute(update(table).where(table.c.id==1).values(usage='in'))
                        db.rollback()
                        self.assertEqual(db.scalar(select(table.c.usage)),'unused')
                        db.execute(delete(table).where(table.c.id==1))
                        db.commit()
                        self.assertIsNone(db.scalar(select(table.c.id)))
                        with self.assertRaises(NoSuchTableError):
                            get_table(db,'ess_ci_nonexistent_fixture')
                        self.assertIs(table,get_table(db,t.name))
                finally:
                    clear_table_registry(engine)
                    meta.drop_all(engine)
                    engine.dispose()

if __name__=='__main__':
    unittest.main()
