"""Evaluate fictional leave routes using database policies and scoped grants."""
from __future__ import annotations

import json
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authorization.policy_scope_evaluator import Assignment, Authority, Policy, decide
from app.authorization.attendance_action_authorization import _identity
from app.models.action_registry import ActionRegistryRecord
from app.models.authority import AuthorityRecord
from app.models.policy import PolicyRecord
from app.models.policy_assignment import PolicyAssignmentRecord
from app.models.employees import Employees

ROUTES = {
    'SUPERVISOR_ONLY': ('SUPERVISOR',), 'DEPARTMENT_ONLY': ('DEPARTMENT',),
    'SUPERVISOR_HR': ('SUPERVISOR', 'HR'), 'DEPARTMENT_HR': ('DEPARTMENT', 'HR'),
    'HR_ONLY': ('HR',),
    'DIVISION_ONLY': ('DIVISION',),
    'DIVISION_DEPARTMENT': ('DIVISION', 'DEPARTMENT'),
    'DIVISION_FIELD': ('DIVISION', 'FIELD'),
    'DEPARTMENT_FIELD': ('DEPARTMENT', 'FIELD'),
    'DIVISION_DEPARTMENT_FIELD': ('DIVISION', 'DEPARTMENT', 'FIELD'),
}
HIERARCHY_ROLE_SCOPES = {'DIVISION': 'DIVISION', 'DEPARTMENT': 'DEPARTMENT', 'FIELD': 'FIELD'}

SIMULATION_KINDS = {
    'LEAVE': ('leave', 'leave_simulation'),
    'WFH': ('wfh', 'wfh_simulation'),
    'ATTENDANCE_EXCEPTION': ('attendance_exception', 'attendance_exception_simulation'),
    'OVERTIME': ('overtime', 'overtime_simulation'),
    'OVERSEAS': ('overseas', 'overseas_simulation'),
    'HIERARCHY': ('hierarchy', 'hierarchy_simulation'),
}


def _covers_org_branch(actor: Employees, target: Employees) -> bool:
    """An actor with a blank lower level covers descendants of their own node."""
    if actor.field_id is None:
        return actor.department_id is None and actor.division_id is None
    if actor.field_id != target.field_id:
        return False
    if actor.department_id is None:
        return actor.division_id is None
    if actor.department_id != target.department_id:
        return False
    return actor.division_id is None or actor.division_id == target.division_id


def evaluate_grant(db: Session, assignment_id: str, actor_code: str, target_code: str,
                   operation: str, day: date, scenario_kind: str = 'LEAVE') -> dict:
    prefix, resource = SIMULATION_KINDS[scenario_kind]
    assignment = db.get(PolicyAssignmentRecord, assignment_id)
    actor, target = db.get(Employees, actor_code), db.get(Employees, target_code)
    if not assignment or not actor or not target:
        return {'authorization_result': 'DENY', 'reason': 'Missing assignment or employee'}
    policy = db.get(PolicyRecord, assignment.policy_id)
    authority = db.get(AuthorityRecord, assignment.auth_id)
    action_code = prefix + '.simulate_' + operation
    action = db.scalar(select(ActionRegistryRecord).where(ActionRegistryRecord.action_code == action_code))
    if not policy or not authority or not action or not action.is_active:
        return {'authorization_result': 'DENY', 'reason': 'Missing or inactive action, policy, or authority'}
    try:
        action_rules = json.loads(action.action_json)
        if action_rules.get('resource') != resource or action_rules.get('operation') != operation:
            raise ValueError('Action definition does not match the simulation')
        rules, scope = json.loads(policy.rules_json), json.loads(authority.scope_json)
        if (not isinstance(rules, dict) or rules.get('simulation_only') is not True
                or policy.parent_policy_id is not None or json.loads(policy.protected_rules_json)
                or json.loads(assignment.overrides_json)):
            raise ValueError('Unsupported simulation policy')
        if rules.get('require_org_branch') is True and not _covers_org_branch(actor, target):
            return {'authorization_result': 'DENY', 'reason': 'Actor is outside the target organization branch'}
        if operation == 'review' and actor_code == target_code:
            return {'authorization_result': 'DENY', 'reason': 'Self approval is not allowed'}
        decision = decide(
            actor=_identity(actor), target=_identity(target), resource=resource,
            operation=operation, day=day,
            assignments=[Assignment(assignment.assignment_id, str(policy.policy_id), authority.auth_id,
                                    assignment.subject_type, assignment.subject_id, assignment.status,
                                    assignment.effective_from, assignment.effective_to)],
            authorities={authority.auth_id: Authority(authority.auth_id, authority.auth_scope, scope, authority.active)},
            policies={str(policy.policy_id): Policy(str(policy.policy_id), rules, {}, policy.status)},
        )
    except (ValueError, TypeError, AttributeError):
        return {'authorization_result': 'DENY', 'reason': 'Invalid simulation policy configuration'}
    return {
        'authorization_result': decision.result, 'reason': decision.reason,
        'policy_id': policy.policy_id, 'policy_assignment_id': assignment.assignment_id,
        'authority_id': authority.auth_id, 'action_code': action_code,
        'actor_employee_code': actor_code, 'target_employee_code': target_code,
        'actor_name_at_event': f'{actor.first_name} {actor.last_name}'.strip(),
        'target_name_at_event': f'{target.first_name} {target.last_name}'.strip(),
        'policy_name_at_event': policy.policy_name, 'policy_code_at_event': policy.policy_code,
        'policy_version_at_event': policy.version, 'policy_rules_at_event': rules,
        'authority_name_at_event': authority.auth_name, 'authority_scope_at_event': scope,
        'authority_type_at_event': authority.auth_scope,
        'assignment_subject_type': assignment.subject_type, 'assignment_subject_id': assignment.subject_id,
    }


def evaluate_leave(db: Session, *, employee_code: str, request_assignment_id: str,
                   evaluation_date: date, decisions: dict[str, str], scenario_kind: str = 'LEAVE') -> dict:
    """Scenario assignment is explicit; approval route and approvers come from its policy."""
    if scenario_kind not in SIMULATION_KINDS:
        raise ValueError('Unknown simulation kind')
    request = evaluate_grant(db, request_assignment_id, employee_code, employee_code, 'request', evaluation_date, scenario_kind)
    result = {'simulation_only': True, 'scenario_kind': scenario_kind, 'request_authorization': request,
              'evaluation_date': evaluation_date.isoformat(), 'steps': [], 'status': 'DENIED'}
    if request['authorization_result'] != 'ALLOW':
        return result
    rules = request['policy_rules_at_event']
    route = rules.get('approval_route')
    assignments = rules.get('review_assignments', {})
    if route not in ROUTES or not isinstance(assignments, dict) or set(assignments) != set(ROUTES[route]):
        raise ValueError('Policy has an invalid approval route')
    result['approval_route'] = route
    reviewers = {}
    for role in ROUTES[route]:
        assignment = db.get(PolicyAssignmentRecord, assignments[role])
        if not assignment or assignment.subject_type != 'EMPLOYEE':
            raise ValueError('Review policy must identify a named approver')
        reviewers[role] = assignment.subject_id
    if set(decisions) - set(reviewers.values()) or any(v not in {'APPROVED', 'REJECTED', 'PENDING'} for v in decisions.values()):
        raise ValueError('Decisions must belong to the policy approvers')
    preceding_approved = True
    for role, reviewer in reviewers.items():
        grant = evaluate_grant(db, assignments[role], reviewer, employee_code, 'review', evaluation_date, scenario_kind)
        decision = decisions.get(reviewer, 'PENDING')
        reviewer_record = db.get(Employees, reviewer)
        role_scope = HIERARCHY_ROLE_SCOPES.get(role) if scenario_kind == 'HIERARCHY' else None
        role_level_matches = (
            role_scope is None or (
                reviewer_record is not None and
                ((role == 'DIVISION' and reviewer_record.division_id is not None)
                 or (role == 'DEPARTMENT' and reviewer_record.department_id is not None
                     and reviewer_record.division_id is None)
                 or (role == 'FIELD' and reviewer_record.field_id is not None
                     and reviewer_record.department_id is None and reviewer_record.division_id is None))
            )
        )
        if (grant['authorization_result'] != 'ALLOW'
                or grant['policy_rules_at_event'].get('approval_role') != role
                or (role_scope is not None and grant.get('authority_type_at_event') != role_scope)
                or not role_level_matches):
            decision = 'UNAUTHORIZED'
        elif not preceding_approved and decision != 'PENDING':
            decision = 'BLOCKED'
        result['steps'].append({**grant, 'approver_role': role, 'decision': decision})
        preceding_approved = preceding_approved and decision == 'APPROVED'
    states = [step['decision'] for step in result['steps']]
    result['status'] = ('DENIED' if any(v in {'UNAUTHORIZED', 'BLOCKED'} for v in states)
                        else 'REJECTED' if 'REJECTED' in states
                        else 'APPROVED' if all(v == 'APPROVED' for v in states) else 'PENDING')
    return result
