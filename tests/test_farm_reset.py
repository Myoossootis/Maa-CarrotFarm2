from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import decoded_runtime as d, run_farm_reset as farm


def completed():
    return dict(packageVersion='108', familyContext=dict(selfUid=5), storageSequence=21,
                inventory=dict(records=[dict(itemId=14,count=100)]),
                employees=dict(repeatEnabled=True,plans=[
                    dict(buildingUid=42,buildingItemId=12,employees=[dict(uid=99,itemId=2009,level=37,bagLimit=50)],
                         accumulated=[],targets=[dict(itemId=14,name='番茄',count=50)],
                         heldProducts=[dict(itemId=14,count=50)],productionOperations=None)]))


class FarmResetTests(TestCase):
    def setUp(self):
        p = patch.object(d,'validate')
        p.start()
        self.addCleanup(p.stop)
        self.slot = 'field_1'
        self.state = completed()
        self.record = farm.make_record(self.state,[self.slot])
        self.job = self.record['fields'][self.slot]

    def test_collect_then_clear_with_independent_proof(self):
        phases = []
        def receive(controller,slot,**kwargs):
            kwargs['before_click'](self.state)
            self.assertEqual(self.job['phase'],'collect_intent')
            self.state['storageSequence'] += 1
            self.state['inventory']['records'][0]['count'] += 50
            d.plan(slot,self.state)['heldProducts'] = []
            return dict(collected=True)
        def clear(controller,tasker,slot,before_reset):
            self.assertEqual(self.job['phase'],'collected')
            before_reset(self.state)
            self.assertEqual(self.job['phase'],'clear_intent')
            self.state['storageSequence'] += 1
            d.plan(slot,self.state)['targets'] = []
        with patch.object(farm,'fresh',return_value=self.state), \
                patch('tools.configure_field_employee.collect_finished_slot',side_effect=receive) as claim, \
                patch('tools.configure_field_employee.reset_plan',side_effect=clear) as reset:
            for _ in range(2):
                farm.run_field(self.record,self.slot,Mock(),lambda r:phases.append(self.job['phase']))
            claim.assert_called_once()
            reset.assert_called_once()
        self.assertEqual(self.job['phase'],'done')
        self.assertLess(phases.index('collect_intent'), phases.index('clear_intent'))
        self.assertEqual(self.job['collectedSequence'],22)
        self.assertEqual(self.job['clearedSequence'],23)

    def test_uncertain_claim_or_personnel_change_does_not_clear(self):
        self.job.update(phase='collect_intent',before=self.job['source'])
        for change in ('none','stock','owner','other','account','version'):
            data=deepcopy(self.state)
            p=d.plan(self.slot,data)
            if change=='stock': p['heldProducts']=[]
            if change=='owner': p['employees'][0]['uid']+=1
            if change=='other': p['targets'][0]['name']='玉米'
            if change=='account': data['familyContext']['selfUid']+=1
            if change=='version': data['packageVersion']='109'
            with self.subTest(change=change),self.assertRaises(d.DecodeError):
                farm.reconcile(self.record,self.slot,data)
            self.assertEqual(self.job['phase'],'collect_intent')

    def test_unfinished_plan_and_unconfirmed_clear_are_preserved(self):
        d.plan(self.slot,self.state)['heldProducts'][0]['count']=49
        with patch.object(farm,'fresh',return_value=self.state), \
                patch('tools.configure_field_employee.collect_finished_slot') as claim, \
                patch('tools.configure_field_employee.reset_plan') as reset:
            for phase in ('inspect','clear_intent'):
                self.job['phase']=phase
                with self.assertRaises(d.DecodeError):
                    farm.run_field(self.record,self.slot,Mock(),Mock())
            claim.assert_not_called()
            reset.assert_not_called()

    def test_local_capacity_is_bounded_and_unavailable_skill_is_not_guessed(self):
        self.assertEqual(d.employee_wave_limit(self.slot,self.state,56),50)
        self.assertEqual(d.employee_wave_limit(self.slot,self.state,46),46)
        d.plan(self.slot,self.state)['employees'][0].pop('bagLimit')
        with self.assertRaises(d.DecodeError):
            d.employee_wave_limit(self.slot,self.state,56)
