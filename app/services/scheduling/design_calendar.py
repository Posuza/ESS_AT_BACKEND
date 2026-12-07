"""Resolve reusable template rules to calendar days, retaining all shift slots."""
from collections import defaultdict
from datetime import date
from types import SimpleNamespace

from .schedule_period import schedule_period_allows


def resolve_design_rows(settings, rules, dates, assignment_start):
    """Exact date > cycle day > weekday; order within a selector is preserved."""
    cfg = dict(settings)
    for key in ('period_start', 'period_end'):
        value = cfg.get(key)
        cfg[key] = date.fromisoformat(value) if isinstance(value, str) else value
    schedule = SimpleNamespace(**cfg)
    lookup = defaultdict(list)
    for rule in rules:
        lookup[(rule['match_type'], rule.get('specific_date'), rule.get('cycle_week'), rule.get('weekday'))].append(rule)
    output = []
    for day in dates:
        selected = []
        eligible = schedule_period_allows(schedule, day, assignment_start)
        if eligible:
            selected = lookup.get(('DATE', day.isoformat(), None, None), [])
            if not selected and schedule.period_type == 'MONTH':
                selected = lookup.get(('CYCLE_DAY', None, (day.day - 1) // 7 + 1, day.isoweekday()), [])
            if not selected and schedule.period_type == 'WEEK' and schedule.period_count > 1:
                n = (day - (schedule.period_start or assignment_start)).days // 7
                if n >= 0:
                    week = n % schedule.period_count + 1 if schedule.repeat_enabled else n + 1
                    selected = lookup.get(('CYCLE_DAY', None, week, day.isoweekday()), [])
            if not selected:
                selected = lookup.get(('WEEKDAY', None, None, day.isoweekday()), [])
        # Recurrence gaps inside a repeating template's validity window are rest days.
        # Missing rules on eligible days remain unconfigured; dates outside validity stay blank.
        anchor = schedule.period_start or assignment_start
        if (not eligible and schedule.repeat_enabled and day >= anchor
                and (schedule.period_end is None or day <= schedule.period_end)):
            selected = [{'day_type': 'OFF'}]
        for sequence, rule in enumerate(selected or [{}], 1):
            item = {k: rule.get(k) for k in ('day_type','shift_code','work_mode','reason','planned_start_time','planned_end_time')}
            item['shift_code'] = rule.get('shift_template_code') or rule.get('shift_code')
            if item['day_type'] == 'WORK' and not item['work_mode']:
                item['work_mode'] = 'ONSITE'
            output.append(dict(item, work_date=day.isoformat(), employee_code=None, shift_sequence=sequence))
    return output
