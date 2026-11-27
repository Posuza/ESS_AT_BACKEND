import getpass
import json
import sys
from datetime import date, datetime, time
from decimal import Decimal

try:
 import mysql.connector
 from mysql.connector import Error
except ImportError:
 print('MySQL connector is missing from the active Python environment.')
 print('Activate the existing backend virtual environment:')
 print(' source .venv/bin/activate')
 print('Then check: python -m pip show mysql-connector-python')
 sys.exit(1)

EMPLOYEE_CODE = 'DHR001-DEMO'
CHECK_DATE = date(2026, 11, 7)
MAX_ROWS = 30


def serialize(value):
 if isinstance(value, (date, datetime, time)):
 return value.isoformat()
 if isinstance(value, Decimal):
 return str(value)
 if isinstance(value, bytes):
 return '<binary data>'
 raise TypeError(f'Unsupported value: {type(value).__name__}')


def show(title, rows):
 print('\n' + '=' * 65)
 print(title)
 print('=' * 65)
 if not rows:
 print('No records found.')
 return
 for row in rows[:MAX_ROWS]:
 print(json.dumps(row, ensure_ascii=False, indent=2, default=serialize))
 if len(rows) > MAX_ROWS:
 print(f'... {len(rows) - MAX_ROWS} additional rows omitted')


def execute(cursor, title, sql, params=()):
 try:
 cursor.execute(sql, params)
 rows = cursor.fetchall()
 show(title, rows)
 return rows
 except Error as exc:
 print(f'\nSQL error while checking {title}: {exc}')
 return []


def get_columns(cursor, table):
 cursor.execute(
 'SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS '
 'WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s',
 (table,),
 )
 return {row['COLUMN_NAME'] for row in cursor.fetchall()}


def first_column(columns, *candidates):
 return next((name for name in candidates if name in columns), None)


def inspect_assignments(cursor, columns):
 scope_col = first_column(columns, 'target_scope')
 target_col = first_column(columns, 'target_id')
 if not scope_col or not target_col:
 print('\nCannot filter employee assignments: target_scope or target_id is missing.')
 return

 execute(
 cursor,
 f'Direct assignments for {EMPLOYEE_CODE}',
 'SELECT * FROM at_schedule_assignment '
 'WHERE target_scope = %s AND target_id = %s LIMIT 100',
 ('EMPLOYEE', EMPLOYEE_CODE),
 )

 conditions = []
 params = []
 if 'effective_from' in columns:
 conditions.append('(effective_from IS NULL OR effective_from <= %s)')
 params.append(CHECK_DATE)
 if 'effective_to' in columns:
 conditions.append('(effective_to IS NULL OR effective_to >= %s)')
 params.append(CHECK_DATE)
 if not conditions:
 print('\nNo recognized assignment effective-date columns were found.')
 return

 where = ' AND '.join(conditions)
 execute(
 cursor,
 f'Assignments effective on {CHECK_DATE} (all scopes)',
 f'SELECT * FROM at_schedule_assignment WHERE {where} LIMIT 100',
 tuple(params),
 )


def inspect_schedule_days(cursor, columns):
 weekday_col = first_column(columns, 'weekday', 'day_of_week')
 if not weekday_col:
 print('\nCannot check Saturday: no recognized weekday column.')
 return

 execute(
 cursor,
 f'Saturday schedule days ({weekday_col}=6)',
 f'SELECT * FROM at_schedule_day WHERE `{weekday_col}` = %s LIMIT 100',
 (CHECK_DATE.isoweekday(),),
 )


def main():
 print('GutsTimeAttance - MySQL Attendance Diagnostics')
 print(f'Employee: {EMPLOYEE_CODE}')
 print(f'Check date: {CHECK_DATE} ({CHECK_DATE.strftime("%A")})')
 print('This script performs SELECT and metadata queries only.')
 print('Use the database configuration already used by your backend.')
 print('Do not share your database password or connection details.')

 try:
 host = input('\nMySQL host [127.0.0.1]: ').strip() or '127.0.0.1'
 port = int(input('MySQL port [3306]: ').strip() or '3306')
 username = input('MySQL username: ').strip()
 password = getpass.getpass('MySQL password: ')
 database = input('MySQL database name: ').strip()
 except (EOFError, KeyboardInterrupt):
 print('\nInput cancelled. Run this script as a normal Python file.')
 return 1
 except ValueError:
 print('\nInvalid port. Enter a numeric MySQL port.')
 return 1

 if not username or not database:
 print('\nMySQL username and database name are required.')
 return 1

 connection = None
 cursor = None
 try:
 connection = mysql.connector.connect(
 host=host,
 port=port,
 user=username,
 password=password,
 database=database,
 connection_timeout=10,
 )
 cursor = connection.cursor(dictionary=True)
 print('\nConnected to MySQL successfully.')

 execute(
 cursor,
 'Database date and time',
 'SELECT NOW() AS server_time, CURDATE() AS server_date, '
 'DATABASE() AS database_name',
 )

 tables = execute(
 cursor,
 'Available attendance tables',
 "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
 "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE 'at\\_%' "
 "ORDER BY TABLE_NAME",
 )
 available = {row['TABLE_NAME'] for row in tables}

 relevant = [
 'at_schedule_assignment',
 'at_schedule',
 'at_schedule_day',
 'at_schedule_rotation',
 'at_schedule_rotation_week',
 'at_schedule_calendar_day',
 'at_schedule_calendar_override',
 'at_time_record',
 ]

 for table in relevant:
 if table not in available:
 print(f'\nTable not found: {table}')
 continue

 columns = get_columns(cursor, table)
 show(f'{table} columns', [{'column': c} for c in sorted(columns)])

 if table == 'at_schedule_assignment':
 inspect_assignments(cursor, columns)
 elif table == 'at_schedule_day':
 inspect_schedule_days(cursor, columns)
 elif table == 'at_schedule':
 execute(cursor, 'Configured schedules', 'SELECT * FROM at_schedule LIMIT 100')

 print('\n' + '=' * 65)
 print('DIAGNOSTIC NOTES')
 print('=' * 65)
 print('1. Check whether DHR001-DEMO has a direct employee assignment.')
 print('2. Check assignments inherited through HR department, division, or other scopes.')
 print('3. Check whether Saturday is WORK, OFF, or HOLIDAY.')
 print('4. For WORK, verify that the resolved schedule has a valid shift_id.')
 print('5. Verify assignment dates, lifecycle status, and schedule activation.')
 print('6. An empty direct assignment does not prove that no inherited assignment exists.')
 print('7. This script does not reproduce the backend schedule-resolution algorithm.')
 print('\nInspection completed. No database records were changed.')
 return 0

 except Error as exc:
 print(f'\nMySQL connection or query error: {exc}')
 return 1
 finally:
 if cursor is not None:
 cursor.close()
 if connection is not None and connection.is_connected():
 connection.close()


if __name__ == '__main__':
 sys.exit(main())
