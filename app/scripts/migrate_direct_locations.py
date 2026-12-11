"""Offline SQLite location migration. Run with --apply only after reviewing the report.
Creates a backup before changing the database. MySQL requires a separate reviewed migration.
"""
import argparse
import sqlite3
import json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4

def migrate(path, apply=False):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("Database missing or empty")
    db=sqlite3.connect(path)
    db.row_factory=sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required={"at_location_assignment","at_user_group","at_location_assignment_log","at_auditlog","at_site_location","employees"}
        if not required <= tables:
            raise ValueError("Missing legacy tables: "+str(required-tables))
        columns={r[1] for r in db.execute("PRAGMA table_info(at_location_assignment)")}
        if "employee_code" in columns or "at_unassigned_location" in tables:
            raise ValueError("Already migrated or partially migrated")
        now=datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)
        today=now.date().isoformat()
        members={(r["group_code"],r["employee_code"]) for r in db.execute("SELECT * FROM at_user_group WHERE is_active=1 AND is_deleted=0")}
        employees={r[0] for r in db.execute("SELECT employee_code FROM employees WHERE is_active=1")}
        sites={r[0] for r in db.execute("SELECT location_code FROM at_site_location WHERE is_active=1")}
        pairs={}; review=[]; old=list(db.execute("SELECT * FROM at_location_assignment"))
        for row in old:
            if not row["is_active"] or row["is_deleted"] or row["end_date"]<today: continue
            if row["start_date"]>today or row["status"]!="NORMAL":
                review.append(row["assignment_code"]); continue
            snapshot=json.loads(row["employee_snapshot"])
            if not isinstance(snapshot,list) or any(not isinstance(e,str) for e in snapshot):
                raise ValueError("Invalid employee snapshot")
            for e in snapshot:
                if (row["group_code"],e) in members and e in employees and row["location_code"] in sites:
                    pairs.setdefault((e,row["location_code"]),row)
        print(json.dumps({"legacy_rows":len(old),"regular_pairs":len(pairs),"requires_review":sorted(set(review)),"apply":apply},ensure_ascii=False))
        if not apply: return
        if review: raise ValueError("Review non-normal or future permissions before migration; no changes applied")
        # Do not silently reinterpret fixed named-group rules on published shifts.
        for name in ("at_emp_shift","at_shift_template"):
            if name not in tables: continue
            cols={r[1] for r in db.execute(f"PRAGMA table_info({name})")}
            for side in ("checkin","checkout"):
                col=side+"_group_code"
                if col in cols and db.execute(f"SELECT 1 FROM {name} WHERE {col} IS NOT NULL AND trim({col})<>'' LIMIT 1").fetchone():
                    raise ValueError("Review existing named group references in "+name)
        # Backup from a separate read connection while the writer reservation is held.
        backup=path.with_name(path.name+".before-direct-"+now.strftime("%Y%m%d%H%M%S")+".db")
        with sqlite3.connect(path) as source, sqlite3.connect(backup) as target: source.backup(target)
        print("Backup:",backup)
        db.execute("""CREATE TABLE at_location_assignment_new (
            assignment_code VARCHAR(80) PRIMARY KEY NOT NULL,
            employee_code VARCHAR(6) NOT NULL, location_code VARCHAR(32) NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
            created_by VARCHAR(6) NOT NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_by VARCHAR(6), updated_at DATETIME,
            UNIQUE(employee_code,location_code))""")
        db.execute("""CREATE TABLE at_unassigned_location (
            unassigned_location_code VARCHAR(80) PRIMARY KEY NOT NULL,
            employee_code VARCHAR(6) NOT NULL, effective_from DATETIME NOT NULL, effective_to DATETIME NOT NULL,
            reason TEXT NOT NULL CHECK(length(trim(reason))>0),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
            created_by VARCHAR(6) NOT NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_by VARCHAR(6), updated_at DATETIME)""")
        for (e,site),row in pairs.items():
            code="LA"+uuid4().hex
            db.execute("INSERT INTO at_location_assignment_new VALUES (?,?,?,?,?,?,?,?)",(code,e,site,1,row["created_by"],row["created_at"],row["updated_by"],row["updated_at"]))
        def archive(domain,row,actor,stamp):
            action=json.dumps({"domain":domain,"legacy":dict(row)},ensure_ascii=False,default=str)
            db.execute("INSERT INTO at_auditlog(employee_code,user_name,ip_address,action,timestamp) VALUES (?,?,?,?,?)",(actor,actor or "SYSTEM","UNKNOWN",action,stamp or now.isoformat(sep=" ")))
        for row in old: archive("legacy_location_assignment",row,row["created_by"],row["created_at"])
        for row in db.execute("SELECT * FROM at_user_group"): archive("legacy_location_group",row,row["created_by"],row["created_at"])
        for row in db.execute("SELECT * FROM at_location_assignment_log"): archive("legacy_location_history",row,row["changed_by"],row["changed_at"])
        # Refuse to remove tables with physical incoming references.
        retired={"at_user_group","at_location_assignment_log","at_location_assignment"}
        for name in tables-retired:
            quoted='"'+name.replace('"','""')+'"'
            if any(r[2] in retired for r in db.execute("PRAGMA foreign_key_list("+quoted+")")):
                raise ValueError("Incoming legacy foreign key in "+name)
        for name in ("at_location_assignment_log","at_location_assignment","at_user_group"):
            db.execute("DROP TABLE "+name)
        db.execute("ALTER TABLE at_location_assignment_new RENAME TO at_location_assignment")
        db.execute("CREATE INDEX ix_location_assignment_employee ON at_location_assignment(employee_code,is_active)")
        db.execute("CREATE INDEX ix_unassigned_employee_effective ON at_unassigned_location(employee_code,is_active,effective_from,effective_to)")
        if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Integrity check failed")
        db.commit()
        print("Migration committed")
    finally:
        db.close()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("database",type=Path)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    migrate(args.database,args.apply)
