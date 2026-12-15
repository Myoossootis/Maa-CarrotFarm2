from copy import deepcopy
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import decoded_runtime as d, lion_supply as mill, lion_ranch, lion_wait
from tools.maa_frame_normalize import BackgroundInputBlocked
from test_lion_ranch import cattle


class SupplyTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = cattle()
        self.task = self.data['family']['tasks'][65]
        p = patch.object(d, 'validate')
        p.start()
        self.addCleanup(p.stop)
        self.data['employees']['plans'].append(dict(
            buildingItemId=32, buildingUid=3, employees=[dict(itemId=2388,level=37,uid=412)],
            productionOperations='546_100',extra=dict(lv='6',status='2',cd='710',rws='19_6')))
        self.data['inventory']['records'][-1]['count'] = 4
        for item,count in ((31,270),(155,20),(157,16),(156,12),(287,18),(5897,674)):
            self.data['inventory']['records'].append(dict(itemId=item,uid=item+5000,count=count))
        self.record = mill.begin(self.task, self.data, root=self.root)
        self.before = mill.observe(self.data)

    def test_full_waves_and_one_click_per_sack_batch(self):
        self.data['production']['buildings'][1]['slots'].pop()
        self.data['production']['buildings'][1]['slotCount'] = 11
        self.assertEqual(mill.required(self.task,self.data),92)
        self.assertEqual(mill.missing(self.before,92),9)
        self.assertEqual(mill.ready(self.before,624),0)
        self.assertEqual(mill.ready(self.before,625),1)
        self.assertEqual(mill.ready(self.before,9999),6)
        for area in self.data['production']['buildings']:
            for slot in area['slots']:
                slot.update(outputId=201,productItemId=173,status='mature')
        self.assertEqual(mill.required(self.task,self.data),69)
        slot.update(status='growing')
        with self.assertRaises(d.DecodeError):
            mill.required(self.task,self.data)

    def test_claim_only_one_batch_and_handle_last_clock(self):
        action=dict(kind='collect',before=self.before,batches=1,status='intent')
        self.record['actions'] = [action]
        with patch.object(mill,'check',return_value=dict(self.before,feed=40,fuel=0,started=None)):
            self.assertFalse(mill.reconcile(self.record,self.data))
        with patch.object(mill,'check',return_value=dict(self.before,feed=10,fuel=225,started=625)):
            self.assertTrue(mill.reconcile(self.record,self.data))
        self.assertEqual(action['receivedBatches'],1)
        action.update(status='intent',before=dict(self.before,fuel=45))
        with patch.object(mill,'check',return_value=dict(self.before,feed=10,fuel=0,started=None)):
            self.assertTrue(mill.reconcile(self.record,self.data))

    def test_exact_refill_costs_and_protected_items(self):
        action=dict(kind='refill',before=self.before,batches=4,status='intent')
        self.record['actions'] = [action]
        self.assertEqual(mill.refill_capacity(self.before),4)
        self.assertEqual(mill.crops(self.before,5),{'玉米':5,'甘蔗':4,'土豆':3})
        self.assertEqual(mill.crops(self.before,4,first=True),{'玉米':20,'甘蔗':16,'土豆':12})
        after=dict(self.before,fuel=450,materials=[0,0,0])
        for key,bad in (('fuel',405),('materials',[0,0,1]),('feed',5),('started',None)):
            with patch.object(mill,'check',return_value=dict(after,**{key:bad})):
                self.assertFalse(mill.reconcile(self.record,self.data))
        for i in range(4):
            bad=deepcopy(after)
            bad['protected'][i]-=1
            with patch.object(mill,'check',return_value=bad), self.assertRaises(d.DecodeError):
                mill.reconcile(self.record,self.data)
        with patch.object(mill,'check',return_value=after):
            self.assertTrue(mill.reconcile(self.record,self.data))

    def test_recovery_identity_and_history_are_bound(self):
        mill.save(self.record)
        self.assertEqual(mill.begin(self.task,self.data,root=self.root),self.record)
        self.data['employees']['plans'][-1]['employees'][0]['uid'] += 1
        with self.assertRaises(d.DecodeError):
            mill.begin(self.task,self.data,root=self.root)
        with self.assertRaises(d.DecodeError):
            mill.check(self.record,self.data)
        self.data['employees']['plans'][-1]['extra']['rws']='287_6'
        with self.assertRaises(d.DecodeError):
            lion_ranch.mill_started(self.data)

    def test_blocked_pre_dispatch_does_not_authorize_ambiguous_retry(self):
        with patch.object(mill,'read',return_value=self.data), \
                patch('tools.maa_frame_normalize.post_click_normalized') as send:
            send.side_effect=BackgroundInputBlocked('no input')
            with self.assertRaises(BackgroundInputBlocked):
                mill.perform(self.record,Mock(),self.before,'collect',1,(1,2))
            self.assertFalse(self.record['actions'])
            send.side_effect=RuntimeError('unknown result')
            with self.assertRaises(RuntimeError):
                mill.perform(self.record,Mock(),self.before,'collect',1,(1,2))
            self.assertEqual(self.record['actions'][-1]['status'],'intent')
            with self.assertRaises(d.DecodeError):
                mill.perform(self.record,Mock(),self.before,'collect',1,(1,2))
            self.assertEqual(send.call_count,2)

    def test_second_dialog_never_erases_prior_dispatch(self):
        actions = [dict(status='intent', confirmation='intent')]
        with self.assertRaises(BackgroundInputBlocked):
            lion_wait.send_once({},actions,Mock(),Mock(side_effect=BackgroundInputBlocked()))
        self.assertEqual(len(actions),1)
