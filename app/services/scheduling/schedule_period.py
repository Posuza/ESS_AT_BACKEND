"""Calendar window and repeat eligibility, independent of database queries."""
from datetime import date


def schedule_period_allows(schedule, work_date: date, assignment_start: date) -> bool:
    # An explicitly configured validity window must apply to every design.
    anchor = schedule.period_start or assignment_start
    if work_date < anchor or (schedule.period_end and work_date > schedule.period_end):
        return False
    elapsed_days = (work_date - anchor).days
    count = max(1, schedule.period_count)
    interval = max(1, schedule.repeat_interval)
    if schedule.period_type == "DAY" and schedule.repeat_enabled:
        return elapsed_days % interval == 0
    if schedule.period_type == "WEEK":
        elapsed_weeks = elapsed_days // 7
        if not schedule.repeat_enabled:
            return elapsed_weeks < count
        return elapsed_weeks % (count * interval) < count
    if schedule.period_type == "MONTH":
        elapsed_months = (work_date.year - anchor.year) * 12 + work_date.month - anchor.month
        return elapsed_months % interval == 0 if schedule.repeat_enabled else elapsed_months < count
    # Non-repeating daily/yearly/custom schedules use exact-date selectors.
    return True


def exact_assignment_end(schedule, start: date, end: date | None, exact_dates: set[date]) -> date:
    """Validate a finite, fully configured assignment without materializing a huge range."""
    end = end or schedule.period_end
    if end is None:
        raise ValueError("An exact-date schedule assignment needs an end date")
    if end < start:
        raise ValueError("End date must be on or after start date")
    if (schedule.period_start and start < schedule.period_start) or (schedule.period_end and end > schedule.period_end):
        raise ValueError("Assignment dates must be within the fixed schedule pattern")
    if sum(start <= day <= end for day in exact_dates) != (end - start).days + 1:
        raise ValueError("Schedule has no item for part of the assignment period")
    return end
