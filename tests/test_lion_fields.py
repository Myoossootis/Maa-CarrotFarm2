from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from tools import decoded_runtime as d, lion_fields as fields, run_farm_reset as farm
from test_farm_reset import completed


class IngredientFieldsTests(TestCase):
    def setUp(self):
        p = patch.object(d,'validate')
        p.start()
        self.addCleanup(p.stop)
        self.data = completed()
        self.slot = 'field_1'
        self.job = dict(slot=self.slot, items={'番茄':50}, phase='save_intent',
                        owner=farm.owner(self.slot,self.data), identity=farm.identity(self.data))
        self.data['employees']['repeatEnabled']=False

    def test_distinct_materials_first_then_split_by_limit(self):
        with patch.object(fields,'allowed',return_value=True),patch.object(d,'employee_wave_limit',return_value=50):
            self.assertEqual(fields.allocate({'玉米':20,'甘蔗':16,'土豆':12},self.data),
                          {'field_1':{'玉米':20},'field_2':{'甘蔗':16},'field_3':{'土豆':12}})
            self.assertEqual(fields.allocate({'番茄':136,'小麦':12},self.data),
                          {'field_1':{'番茄':50},'field_2':{'小麦':12},'field_3':{'番茄':50}})
        with patch.object(fields,'allowed',return_value=False):
            self.assertEqual(fields.allocate({'番茄':10},self.data),{})

    def test_partial_same_crop_save_adopts_actual_then_verifies_all_bonus_yield(self):
        p=d.plan(self.slot,self.data)
        p['targets'][0]['count']=35
        p['heldProducts'][0]['count']=36
        seen=fields.inspect(self.job,self.data)
        self.assertEqual(self.job['phase'],'growing')
        self.assertEqual(self.job['items'],{'番茄':35})
        self.assertEqual(self.job['requested'],{'番茄':50})
        self.job.update(phase='collect_intent',before=seen)
        p.update(heldProducts=[],targets=[])
        self.data['storageSequence']+=1
        self.data['inventory']['records'][0]['count']+=35
        with self.assertRaises(d.DecodeError):
            fields.inspect(self.job,self.data)
        self.data['inventory']['records'][0]['count']+=1
        fields.inspect(self.job,self.data)
        self.assertFalse(fields.unfinished(dict(fieldJobs=[self.job])))

    def test_rejects_wrong_or_larger_plan_and_repetition(self):
        for key in ('name','excess','repeat','owner'):
            data=deepcopy(self.data)
            plan=d.plan(self.slot,data)
            if key=='name':plan['targets'][0]['name']='土豆'
            if key=='excess':plan['targets'][0]['count']=51
            if key=='repeat':data['employees']['repeatEnabled']=True
            if key=='owner':plan['employees'][0]['uid']+=1
            with self.subTest(key=key), self.assertRaises(d.DecodeError):
                fields.inspect(self.job,data)

    def test_no_redispatch_on_same_sequence_or_changed_stock(self):
        before=farm.observe(self.slot,self.data)
        self.assertFalse(fields.unchanged_claim(before,before))
        after=dict(before,sequence=before['sequence']+1)
        self.assertTrue(fields.unchanged_claim(before,after))
        for key in ('stock','plan','held','owner','identity','complete','busy'):
            self.assertFalse(fields.unchanged_claim(before,dict(after,**{key:None})))
