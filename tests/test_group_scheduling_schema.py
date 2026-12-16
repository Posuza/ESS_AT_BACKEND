from app.core.schema_init import attendance_metadata

def test_new_schedule_tables_registered():
    expected = {
        "at_employee_group": 7, "at_group_shift": 17,
        "at_calendar_item": 6, "at_employee_group_assignment": 12,
        "at_emp_shift_adjustment": 17, "at_emp_shift_log": 8,
    }
    for dialect in ("sqlite", "mysql"):
        md = attendance_metadata(dialect)
        for name, count in expected.items():
            assert len(md.tables[name].columns) == count
            assert not md.tables[name].foreign_keys
        assert not {"at_emp_shift", "at_shift_template",
                    "at_schedule_template", "at_schedule_template_item"} & set(md.tables)
