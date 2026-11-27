"""Convert published operational schedules to roster records in place.

Preview runs on a SQLite backup copy. Use --apply only after reviewing its output.
Existing schedule IDs, items, assignments, and attendance records are retained.
"""
import argparse
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.services import roster_sessions as roster


def backup(source: Path, destination: Path) -> None:
    with sqlite3.connect(source) as original, sqlite3.connect(destination) as copy:
        original.backup(copy)


def convert(path: Path) -> list[tuple[str, int, int]]:
    engine = create_engine(f"sqlite:///{path}")
    converted = []
    try:
        with Session(engine) as db, db.begin():
            schedules = roster.rows(db, """SELECT schedule_id, schedule_code, target_scope, target_id,
                period_start, period_end, created_by, updated_by FROM at_schedule
                WHERE operational=1 AND roster_managed=0 AND lifecycle_status='PUBLISHED'
                ORDER BY schedule_id""")
            for schedule in schedules:
                sid = schedule['schedule_id']
                scope = schedule['target_scope']
                column = {'EMPLOYEE': 'employee_code', 'FIELD': 'field_id',
                          'DEPARTMENT': 'department_id', 'DIVISION': 'division_id'}.get(scope)
                if not column:
                    raise ValueError(f"{schedule['schedule_code']}: unsupported scope {scope}")
                people = roster.rows(db, f"""SELECT employee_code, start_date, leave_date FROM employees
                    WHERE {column}=:target ORDER BY employee_code""",
                    target=schedule['target_id'])
                members = []
                for person in people:
                    start = max(schedule['period_start'], str(person['start_date'])[:10] if person['start_date'] else schedule['period_start'])
                    end = min(schedule['period_end'], str(person['leave_date'])[:10] if person['leave_date'] else schedule['period_end'])
                    if start <= end:
                        members.append((person['employee_code'], start, end))
                if not members:
                    raise ValueError(f"{schedule['schedule_code']}: no eligible employees")
                actor = schedule['updated_by'] or schedule['created_by']
                for code, start, end in members:
                    db.execute(text("""INSERT INTO at_schedule_member
                        (schedule_id,employee_code,effective_from,effective_to,assigned_by)
                        VALUES (:sid,:code,:start,:end,:actor)"""),
                        {'sid': sid, 'code': code, 'start': start, 'end': end, 'actor': actor})
                db.execute(text('UPDATE at_schedule SET roster_managed=1 WHERE schedule_id=:sid'), {'sid': sid})
                plan = roster.get_roster(db, sid)
                sessions = roster.make_sessions(db, plan, actor, historical=True)
                if not sessions:
                    raise ValueError(f"{schedule['schedule_code']}: no sessions generated")
                columns = list(sessions[0])
                db.execute(text('INSERT INTO at_schedule_session (' + ','.join(columns) +
                    ') VALUES (' + ','.join(':' + name for name in columns) + ')'), sessions)
                converted.append((schedule['schedule_code'], len(members), len(sessions)))
    finally:
        engine.dispose()
    return converted


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    source = args.database.resolve(strict=True)
    if args.apply:
        destination = source.with_name(source.name + '.before-roster-conversion-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.bak')
        backup(source, destination)
        print(f'Backup: {destination}')
        result = convert(source)
    else:
        with tempfile.TemporaryDirectory() as directory:
            copy = Path(directory) / source.name
            backup(source, copy)
            result = convert(copy)
    for code, members, sessions in result:
        print(f'{code}: {members} members, {sessions} published sessions')
    print(f'{len(result)} schedules converted' + ('' if args.apply else ' (preview only; source unchanged)'))
