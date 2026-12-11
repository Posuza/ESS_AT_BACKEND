"""Offline MySQL migration; dry run by default. Stop application writers first."""
import argparse
import os
import pymysql
from dotenv import load_dotenv

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    load_dotenv(".env",override=True)
    db=pymysql.connect(host=os.environ["DB_HOST"],port=int(os.getenv("DB_PORT","3306")),user=os.environ["DB_USER"],password=os.environ["DB_PASSWORD"],database=os.environ["DB_NAME"],charset="utf8mb4",cursorclass=pymysql.cursors.DictCursor,autocommit=False)
    try:
        with db.cursor() as cur:
            cur.execute("SELECT DATABASE() AS name")
            print("DATABASE:",cur.fetchone()["name"])
            cur.execute("SHOW COLUMNS FROM at_unassigned_location")
            cols={x["Field"] for x in cur.fetchall()}
            if "effective_to" in cols and "effective_from" in cols and "expires_at" not in cols:
                print("ALREADY MIGRATED"); return
            if "expires_at" not in cols or "effective_to" in cols: raise RuntimeError("Unexpected schema")
            cur.execute("SELECT COUNT(*) AS n, COALESCE(SUM(created_at IS NULL OR expires_at IS NULL OR expires_at<=created_at),0) AS invalid FROM at_unassigned_location")
            stats=cur.fetchone()
            print("Rows:",stats["n"],"invalid:",stats["invalid"])
            if stats["invalid"]: raise RuntimeError("Invalid legacy dates; review before migration")
            if not args.apply:
                print("DRY RUN SUCCESS; no changes"); return
            if "effective_from" not in cols:
                cur.execute("ALTER TABLE at_unassigned_location ADD COLUMN effective_from DATETIME NULL AFTER employee_code")
            cur.execute("UPDATE at_unassigned_location SET effective_from=created_at WHERE effective_from IS NULL")
            cur.execute("SELECT COUNT(*) AS n FROM at_unassigned_location WHERE effective_from IS NULL OR effective_from>=expires_at")
            if cur.fetchone()["n"]: raise RuntimeError("Invalid effective range")
            db.commit()
            cur.execute("ALTER TABLE at_unassigned_location MODIFY COLUMN effective_from DATETIME NOT NULL, RENAME COLUMN expires_at TO effective_to")
            cur.execute("SHOW INDEX FROM at_unassigned_location")
            indexes={x["Key_name"] for x in cur.fetchall()}
            if "ix_unassigned_employee_effective" not in indexes:
                cur.execute("CREATE INDEX ix_unassigned_employee_effective ON at_unassigned_location(employee_code,is_active,effective_from,effective_to)")
            cur.execute("SELECT COUNT(*) AS n FROM at_unassigned_location")
            if cur.fetchone()["n"]!=stats["n"]: raise RuntimeError("Row count mismatch")
            print("MIGRATION SUCCESS; rows preserved:",stats["n"])
    finally: db.close()
if __name__=="__main__": main()
