"""Run: PYTHONPATH=backend python -m unittest discover -s backend/tests -p 'test_authorization_evaluator.py'"""
from datetime import date
from unittest import TestCase
from app.authorization.policy_scope_evaluator import Authority, Assignment, Identity, Policy, decide

class TestAuthorization(TestCase):
    def setUp(self):
        self.actor=Identity("EMP510",role_id=6,field_id=1,department_id=10,division_id=5)
        self.inside=Identity("EMP513",field_id=1,department_id=10,division_id=5)
        self.outside=Identity("EMP514",field_id=1,department_id=10,division_id=6)
        self.a=Assignment("PA011","202","AR023","EMPLOYEE","EMP510",overrides_json={"conditions":{"allowed_fields":["email"]}})
        self.auth={"AR023":Authority("AR023","DIVISION",{"ids":[5]})}
        self.policies={"202":Policy("202",{"grants":[{"resource":"employee","actions":["update"]}],"conditions":{"allowed_fields":["email","phone_number"]}})}
    def call(self,**kwargs):
        return decide(actor=self.actor,target=self.inside,resource="employee",operation="update",day=date(2026,10,22),assignments=[self.a],authorities=self.auth,policies=self.policies,changed_fields=["email"],**kwargs)
    def test_valid_narrow_permission(self):self.assertEqual(self.call().result,"ALLOW")
    def test_field_override(self):
        d=decide(actor=self.actor,target=self.inside,resource="employee",operation="update",day=date(2026,10,22),assignments=[self.a],authorities=self.auth,policies=self.policies,changed_fields=["phone_number"])
        self.assertEqual(d.result,"DENY")
    def test_outside_scope(self):
        d=decide(actor=self.actor,target=self.outside,resource="employee",operation="update",day=date(2026,10,22),assignments=[self.a],authorities=self.auth,policies=self.policies,changed_fields=["email"])
        self.assertEqual(d.result,"DENY")
    def test_inactive_authority(self):
        self.auth["AR023"]=Authority("AR023","DIVISION",{"ids":[5]},False)
        self.assertEqual(self.call().result,"DENY")
    def test_empty_scope(self):
        self.auth["AR023"]=Authority("AR023","DIVISION",{"ids":[]})
        self.assertEqual(self.call().result,"DENY")
    def test_privilege_escalation(self):
        d=decide(actor=self.actor,target=self.inside,resource="policy",operation="assign",day=date(2026,10,22),assignments=[self.a],authorities=self.auth,policies=self.policies)
        self.assertEqual(d.result,"DENY")
    def test_policy_read_is_not_policy_mutation(self):
        grant=Assignment("PA-READ","202","AR023","EMPLOYEE",self.actor.employee_code)
        policy={"202":Policy("202",{"grants":[{"resource":"policy","actions":["read"]}]})}
        decision=decide(actor=self.actor,target=self.actor,resource="policy",operation="read",day=date(2026,10,22),assignments=[grant],authorities=self.auth,policies=policy)
        self.assertEqual(decision.result,"ALLOW")
    def test_inherited_role(self):
        grant=Assignment("PA010","202","AR023","ROLE","6")
        d=decide(actor=self.actor,target=self.inside,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=self.auth,policies=self.policies,changed_fields=["email"])
        self.assertEqual(d.result,"ALLOW")
    def test_different_role(self):
        grant=Assignment("PA010","202","AR023","ROLE","7")
        d=decide(actor=self.actor,target=self.inside,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=self.auth,policies=self.policies,changed_fields=["email"])
        self.assertEqual(d.result,"DENY")

    def test_department_authority_covers_lower_division_and_route(self):
        target=Identity("EMP515",field_id=1,department_id=10,division_id=6,route_id=2)
        grant=Assignment("PA012","202","AR024","DEPARTMENT","10")
        authority={"AR024":Authority("AR024","DEPARTMENT",{"ids":[10]})}
        decision=decide(actor=self.actor,target=target,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(decision.result,"ALLOW")

    def test_field_only_actor_can_cover_a_descendant_with_a_field_grant(self):
        actor=Identity("EMP520",field_id=1)
        target=Identity("EMP521",field_id=1,department_id=10,division_id=6,route_id=2)
        grant=Assignment("PA015","202","AR027","FIELD","1")
        authority={"AR027":Authority("AR027","FIELD",{"ids":[1]})}
        decision=decide(actor=actor,target=target,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(decision.result,"ALLOW")

    def test_parent_only_path_is_valid_but_gap_is_denied(self):
        parent=Identity("EMP515",field_id=1,department_id=10)
        grant=Assignment("PA012","202","AR024","DEPARTMENT","10")
        authority={"AR024":Authority("AR024","DEPARTMENT",{"ids":[10]})}
        decision=decide(actor=self.actor,target=parent,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(decision.result,"ALLOW")
        broken=Identity("EMP516",field_id=1,division_id=5)
        decision=decide(actor=self.actor,target=broken,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(decision.result,"DENY")

    def test_organizational_assignment_cannot_cross_branch(self):
        target=Identity("EMP517",field_id=2,department_id=20,division_id=7)
        grant=Assignment("PA013","202","AR025","FIELD","1")
        authority={"AR025":Authority("AR025","FIELD",{"ids":[2]})}
        decision=decide(actor=self.actor,target=target,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(decision.result,"DENY")

    def test_route_id_reused_in_another_division_is_not_a_descendant(self):
        actor=Identity("EMP510",field_id=1,department_id=10,division_id=5,route_id=1)
        target=Identity("EMP517",field_id=1,department_id=10,division_id=6,route_id=1)
        grant=Assignment("PA014","202","AR026","ROUTE","1")
        authority={"AR026":Authority("AR026","ROUTE",{"ids":[1]})}
        decision=decide(actor=actor,target=target,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(decision.result,"DENY")

    def test_all_departments_does_not_include_field_only_target(self):
        grant=Assignment("PA016","202","AR028","EMPLOYEE",self.actor.employee_code)
        authority={"AR028":Authority("AR028","DEPARTMENT",{"all":True})}
        field_only=Identity("EMP518",field_id=1)
        allowed=decide(actor=self.actor,target=self.inside,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        denied=decide(actor=self.actor,target=field_only,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(allowed.result,"ALLOW")
        self.assertEqual(denied.result,"DENY")

    def test_empty_department_ids_grants_no_targets(self):
        grant=Assignment("PA016","202","AR028","EMPLOYEE",self.actor.employee_code)
        authority={"AR028":Authority("AR028","DEPARTMENT",{"ids":[]})}
        decision=decide(actor=self.actor,target=self.inside,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(decision.result,"DENY")

    def test_named_hr_actor_can_have_separate_cross_department_scope(self):
        hr_actor=Identity("HR001",field_id=1,department_id=11)
        operations_target=Identity("EMP523",field_id=1,department_id=10,division_id=2)
        grant=Assignment("PA017","202","AR029","EMPLOYEE",hr_actor.employee_code)
        authority={"AR029":Authority("AR029","DEPARTMENT",{"ids":[10]})}
        decision=decide(actor=hr_actor,target=operations_target,resource="employee",operation="update",day=date(2026,10,22),assignments=[grant],authorities=authority,policies=self.policies,changed_fields=["email"])
        self.assertEqual(decision.result,"ALLOW")
