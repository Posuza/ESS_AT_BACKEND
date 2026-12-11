"""Restore dedicated location history after the direct-location MySQL migration.
Run offline: python -m app.scripts.restore_location_history [--apply].
The general audit table is read once for recovery, never during ordinary history requests.
Existing audit entries and backup tables are retained.
"""
import argparse
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo
import pymysql
from dotenv import load_dotenv

TABLE = "at_location_assignment_log"
DDL = """
CREATE TABLE at_location_assignment_log (
 log_code BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
 employee_code VARCHAR(6) NOT NULL,
 entity_code VARCHAR(80) NOT NULL,
 entity_type VARCHAR(32) NOT NULL,
 action VARCHAR(64) NOT NULL,
 before_data LONGTEXT NULL,
 after_data LONGTEXT NULL,
 changed_by VARCHAR(6) NOT NULL,
 changed_at DATETIME NOT NULL,
 INDEX ix_location_history_employee(employee_code,changed_at,log_code),
 INDEX ix_location_history_employee_cursor(employee_code,log_code),
 INDEX ix_location_history_entity(entity_type,entity_code,changed_at,log_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

def decode(value):
    if isinstance(value,str):
        try: return json.loads(value)
        except ValueError: return None
    return value

def members(obj):
    if isinstance(obj,list):
        return set().union(*(members(x) for x in obj)) if obj else set()
    if not isinstance(obj,dict): return set()
    codes=set()
    for k in ("employee_codes","employee_snapshot"):
        v=decode(obj.get(k))
        if isinstance(v,list): codes.update(x for x in v if isinstance(x,str) and len(x)==6)
    if isinstance(obj.get("employee_code"),str) and len(obj["employee_code"])==6: codes.add(obj["employee_code"])
    return codes

def dumps(x):
    return json.dumps(x,ensure_ascii=False,default=str) if x is not None else None

def scoped(obj,employee):
    # Never expose other employees' membership snapshots to a team manager.
    if isinstance(obj,list):
        return [scoped(x,employee) for x in obj if not isinstance(x,dict) or not members(x) or employee in members(x)]
    if not isinstance(obj,dict): return obj
    out={}
    for k,v in obj.items():
        if k in ("employee_codes","employee_snapshot"):
            out[k]=[employee] if employee in (decode(v) or []) else []
        elif k=="employee_code" and v!=employee: continue
        elif isinstance(v,(dict,list)): out[k]=scoped(v,employee)
        else: out[k]=v
    return out

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    load_dotenv(".env",override=True)
    db=pymysql.connect(host=os.environ["DB_HOST"],port=int(os.getenv("DB_PORT","3306")),user=os.environ["DB_USER"],password=os.environ["DB_PASSWORD"],database=os.environ["DB_NAME"],charset="utf8mb4",cursorclass=pymysql.cursors.DictCursor,autocommit=False)
    try:
        with db.cursor() as cur:
            cur.execute("SELECT DATABASE() AS db")
            print("TARGET:",cur.fetchone()["db"])
            cur.execute("SHOW COLUMNS FROM at_location_assignment")
            if "employee_code" not in {r["Field"] for r in cur.fetchall()}: raise RuntimeError("Direct assignment migration required")
            cur.execute("SHOW TABLES")
            tables={next(iter(r.values())) for r in cur.fetchall()}
            if "at_unassigned_location" not in tables: raise RuntimeError("Missing direct permission table")
            if TABLE in tables:
                cur.execute("SHOW COLUMNS FROM at_location_assignment_log")
                if "entity_type" not in {r["Field"] for r in cur.fetchall()}: raise RuntimeError("Unexpected old table; do not overwrite")
                cur.execute("SELECT COUNT(*) AS n FROM at_location_assignment_log")
                if cur.fetchone()["n"]: raise RuntimeError("History already populated; refusing duplicate import")
            cur.execute("""SELECT log_id,employee_code,timestamp,action FROM at_auditlog
                WHERE CASE WHEN JSON_VALID(action) THEN JSON_UNQUOTE(JSON_EXTRACT(action,'$.domain')) IN
                ('location_authorization','legacy_location_assignment','legacy_location_history','legacy_location_group') ELSE 0 END
                ORDER BY log_id""")
            source=cur.fetchall()
            records=[]; unresolved=[]
            for row in source:
                event=decode(row["action"])
                domain=event.get("domain")
                if domain=="legacy_location_group": continue
                actor=row["employee_code"] or "SYSTEM"
                stamp=row["timestamp"]
                if domain=="location_authorization":
                    employee=event.get("employee_code")
                    before=event.get("before"); after=event.get("after")
                    action=event.get("action","UNKNOWN")
                    kind="UNASSIGNED" if action.endswith("_OUTSIDE") else "REGULAR"
                    entity=(after or before or {}).get("unassigned_location_code") if kind=="UNASSIGNED" else employee
                    if not employee or not entity: unresolved.append(row["log_id"]); continue
                    records.append((employee,entity,kind,action,dumps(before),dumps(after),actor,stamp))
                else:
                    old=event.get("legacy") or event.get("data") or event.get("row")
                    if not isinstance(old,dict): unresolved.append(row["log_id"]); continue
                    if domain=="legacy_location_assignment":
                        before=None; after=old; action="MIGRATE_ASSIGNMENT"; code=old.get("assignment_code")
                    else:
                        before=decode(old.get("before_data")); after=decode(old.get("after_data"))
                        action="MIGRATE_HISTORY"; code=old.get("entity_code")
                    employees=members(before)|members(after)
                    if not employees or not code: unresolved.append(row["log_id"]); continue
                    for employee in sorted(employees):
                        b=scoped(before,employee); a=scoped(after,employee)
                        if domain=="legacy_location_history":
                            a={"legacy_action":old.get("action"),"reason":old.get("reason"),"snapshot":a}
                        records.append((employee,code,"REGULAR",action,dumps(b),dumps(a),actor,stamp))
            print("Recoverable history rows:",len(records),"unresolved source audit IDs:",unresolved)
            if unresolved: raise RuntimeError("Review unresolved audit records before importing; original audit preserved")
            if not records: raise RuntimeError("No recoverable records found; inspect archive format")
            if not args.apply:
                print("DRY RUN SUCCESS; no changes");return
            if TABLE not in tables: cur.execute(DDL)
            # MySQL trigger creation commits DDL, so install before data import.
            for action in ("UPDATE","DELETE"):
                name="direct_location_log_no_"+action.lower()
                cur.execute("SELECT COUNT(*) AS n FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() AND TRIGGER_NAME=%s",(name,))
                if not cur.fetchone()["n"]:
                    cur.execute("CREATE TRIGGER "+name+" BEFORE "+action+" ON "+TABLE+" FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Append-only location history'")
            cur.executemany("""INSERT INTO at_location_assignment_log
                (employee_code,entity_code,entity_type,action,before_data,after_data,changed_by,changed_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",records)
            cur.execute("SELECT COUNT(*) AS n FROM at_location_assignment_log")
            if cur.fetchone()["n"]!=len(records): raise RuntimeError("History count mismatch")
            db.commit()
            print("MIGRATION SUCCESS:",len(records),"history rows; existing audit and backups preserved")
    except Exception:
        db.rollback();raise
    finally: db.close()

if __name__=="__main__": main()
