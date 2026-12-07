import unittest
from datetime import date, datetime
from app.api.dependencies.authorization.evaluator import Assignment, Authority, Identity, Policy, decide

class PolicyDateTests(unittest.TestCase):
    def test_effective_dates(self):
        actor=Identity('TEST01')
        for start,end,expected in [
            ('2026-12-07','2026-12-07','ALLOW'),
            (date(2026,12,7),date(2026,12,7),'ALLOW'),
            (datetime(2026,12,7),None,'ALLOW'),
            ('2026-12-08',None,'DENY'),
            ('2026-12-01','2026-12-06','DENY'),
            ('invalid',None,'DENY'),
            ('2026-12-01','invalid','DENY'),
        ]:
            with self.subTest(start=start,end=end):
                result=decide(actor=actor,target=actor,resource='attendance',operation='checkin',day=date(2026,12,7),
                    assignments=[Assignment('a','p','auth','EMPLOYEE','TEST01',effective_from=start,effective_to=end)],
                    authorities={'auth':Authority('auth','EMPLOYEE',{'ids':['TEST01']})},
                    policies={'p':Policy('p',{'grants':[{'resource':'attendance','actions':['checkin']}]})})
                self.assertEqual(result.result,expected)
