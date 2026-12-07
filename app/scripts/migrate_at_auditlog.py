"""Run from backend: python -m scripts.migrate_at_auditlog [--apply] [--copy-legacy]."""
import argparse
from sqlalchemy import MetaData, Table, func, inspect, select


def migrate(engine, apply=False, copy_legacy=False):
    meta = MetaData()
    from sqlalchemy import Column, Integer, BigInteger, String, DateTime, Text
    target = Table("at_auditlog", meta,
        Column("log_id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
        Column("employee_code", String(6), index=True),
        Column("user_name", String(150), nullable=False),
        Column("timestamp", DateTime, nullable=False, server_default=func.current_timestamp(), index=True),
        Column("ip_address", String(512), nullable=False),
        Column("action", Text, nullable=False))
    tables = inspect(engine).get_table_names()
    with engine.connect() as conn:
        legacy = Table("audit_logs", MetaData(), autoload_with=conn) if "audit_logs" in tables else None
        old_count = conn.scalar(select(func.count()).select_from(legacy)) if legacy is not None else 0
        new_count = conn.scalar(select(func.count()).select_from(target)) if "at_auditlog" in tables else 0
    print(f"Legacy audit_logs: {old_count}; at_auditlog: {new_count}")
    if not apply:
        print("Preview only. Use --apply to create; add --copy-legacy ONLY for Attendance-owned historical logs.")
        return
    if copy_legacy and legacy is None:
        raise SystemExit("No legacy audit_logs table to copy")
    if copy_legacy and new_count:
        raise SystemExit("Target already has rows; refusing copy to prevent duplicates or ID collisions")
    columns = [c.name for c in target.columns]
    if copy_legacy and not set(columns).issubset(legacy.c.keys()):
        raise SystemExit("Legacy table has incompatible columns")
    target.create(engine, checkfirst=True)
    with engine.begin() as conn:
        if copy_legacy:
            if conn.scalar(select(func.count()).select_from(target)):
                raise RuntimeError("Target not empty; refusing copy")
            conn.execute(target.insert().from_select(columns, select(*(legacy.c[c] for c in columns))))
        print("at_auditlog rows:", conn.scalar(select(func.count()).select_from(target)))
    print("Original audit_logs unchanged.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--copy-legacy", action="store_true")
    args = parser.parse_args()
    from app.core.database import engine
    print("Database:", engine.url.render_as_string(hide_password=True))
    migrate(engine, args.apply, args.copy_legacy)

if __name__ == "__main__":
    main()
