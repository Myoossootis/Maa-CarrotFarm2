from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import decoded_runtime as d, lion_acquisition as acquisition, lion_orders as orders
from tools import lion_task_operation as lion
from tools.maa_frame_normalize import BackgroundInputBlocked
from test_lion_restaurant import restaurant_board
from test_lion_acquisition import regular, up


def item(data, number):
    return next(r for r in data['inventory']['records'] if r['itemId']==number)


def dinner():
    data=restaurant_board()
    item(data,14)['count']=350
    t=data['family']['tasks'][2]
    t.update(canUpgrade=False,upgrade=None,isUpgraded=True,taskItemId=5450,condition='3944,181,3948,6',
             target=6, durationSeconds=72000, bellReward=dict(count=90),deadlineUnix=int(time.time())+72000,
             requirement=dict(t['requirement'],count=6),completionCounter=dict(itemId=5740,count=1,carrierItemId=2739))
    return data


def bind(data,root):
    t=data['family']['tasks'][2]
    t.update(acceptor=dict(uid=7),status='occupied')
    data['inventory']['records'].append(dict(uid=501,itemId=t['taskItemId'],count=1,
                                        extra=dict(status='1',r_id=str(t['uid']),tk_c='3944_0')))
    return lion.begin(data,root=root)


class OrderTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        valid=patch.object(d,'validate')
        valid.start()
        self.addCleanup(valid.stop)
        self.root=Path(self.temp.name)
        self.data=dinner()
        self.task=self.data['family']['tasks'][2]

    def test_shared_stock_and_quota_do_not_double_count(self):
        p=orders.plan(self.data,6)
        self.assertEqual(p['totals'],[350,350])
        self.assertEqual(p['needsQuota'],['party','takeout'])
        self.assertEqual(p['used'],dict(party=3,takeout=3))
        self.assertEqual(len({r['uid'] for r in p['selected']}),6)
        self.assertFalse(p['replace'])
        item(self.data,14)['count']=214
        item(self.data,154)['count']=338
        self.assertEqual(orders.plan(self.data,6)['shortage'],{'番茄':136,'小麦':12})
        p=orders.plan(self.data,6,dict(party=1,takeout=1))
        self.assertEqual(p['missing'],4)
        self.assertIsNone(p['replace'])
        self.assertEqual(p['totals'],[115,115])
        self.data['orderCapacity']['entries'][0].update(emptyTokenCache=False,remaining=0)
        self.assertEqual(orders.plan(self.data,6)['used']['party'],0)
        with self.assertRaises(d.DecodeError):
            orders.plan(self.data,6,dict(party=1))

    def test_goal_respects_other_members_and_skips_stars(self):
        self.data['family']['tasks'][0]=regular(1,kind='star_orders')
        self.data['family']['tasks'][1]=dict(up(2),upgrader=dict(uid=7))
        self.assertEqual(acquisition.choose(self.data,supported_only=True,goal='restaurant'),('candidate',self.task))
        self.assertEqual(acquisition.choose(self.data,supported_only=True)[0],'reserved_wait')
        self.task.update(upgrader=dict(uid=8))
        self.assertEqual(acquisition.choose(self.data,supported_only=True,goal='restaurant'),('no_candidate',None))
        self.task.update(upgrader=dict(uid=7))
        item(self.data,14)['count']=0
        self.assertEqual(acquisition.choose(self.data,supported_only=True,goal='restaurant'),('reserved_wait',None))
        self.assertTrue(acquisition.preparable(self.task,self.data))
        self.data['familyContext']['staff'][0]['posts']=[dict(buildingItemId=17)]
        self.assertFalse(acquisition.preparable(self.task,self.data))

    def test_missing_recipe_only_replaces_non_target_unbound_card(self):
        self.data['orders'][0]['requiredStaff']=9
        self.data['orders'][2]['costs']=[dict(itemId=88,count=2)]
        p=orders.plan(self.data,6)
        self.assertEqual(p['missing'],1)
        card=p['replace']
        self.assertNotIn(card['uid'],{r['uid'] for r in p['selected']})
        self.assertIsNone(card['requiredStaff'])
        self.data['orders'][1]['statusCode']=2
        self.assertIsNone(orders.plan(self.data,6)['replace'])
        self.data['orders'][1]['uid']=self.data['orders'][0]['uid']
        with self.assertRaises(d.DecodeError):
            orders.plan(self.data,6)

    def test_no_acceptance_from_stale_or_changed_proposal(self):
        proposal=orders.plan(self.data,6,dict(party=6,takeout=6))
        proof=dict(selected=proposal['selected'],limits=proposal['limits'],observedUnix=time.time())
        orders.verify_proposal(proof,self.data,6)
        with self.assertRaises(d.DecodeError):
            orders.verify_proposal(dict(proof,observedUnix=time.time()-200),self.data,6)
        self.data['orders'][2]['costs'][0]['count']-=1
        with self.assertRaises(d.DecodeError):
            orders.verify_proposal(proof,self.data,6)

    def test_two_matching_controls_at_full_quota_and_local_count_takes_precedence(self):
        with patch.object(orders,'fresh',return_value=self.data),patch('time.sleep'), \
                patch.object(orders,'open_orders') as nav,patch.object(orders,'board_frame'), \
                patch.object(orders,'full_control',side_effect=[True,True,True,False]):
            self.assertEqual(orders.available(Mock(),'party',self.data),6)
            self.assertIsNone(orders.available(Mock(),'party',self.data))
            self.data['orderCapacity']['entries'][0].update(emptyTokenCache=False,remaining=3)
            self.assertEqual(orders.available(Mock(),'party',self.data),3)
            self.assertEqual(nav.call_count,2)
        record=dict(orderCapacityProof=dict(limits=dict(party=6),observedUnix=time.time(),offset=1),
                    delivered=[dict(category='party')]*3)
        self.assertEqual(orders.check_observed(dict(party=None),['party'],record)['party'],4)
        record['orderCapacityProof']['observedUnix']-=1801
        self.assertIsNone(orders.check_observed(dict(party=None),['party'],record)['party'])

    def test_six_single_orders_need_both_claims_and_personal_progress(self):
        record=bind(self.data,self.root)
        progress=item(self.data,5450)['extra']
        with patch.object(orders,'fresh',return_value=self.data),patch('time.sleep'):
            for i in range(6):
                uid=orders.plan(self.data,6-i)['selected'][0]['uid']
                row=orders.order_table(self.data)[uid]
                before=orders.inspect(record,uid,self.data)
                def accept():
                    row.update(statusCode=2)
                    for cost in row['costs']:
                        item(self.data,cost['itemId'])['count']-=cost['count']
                    return True
                orders.dispatch(record,'accept',before,accept)
                self.assertEqual(record['delivery']['uid'],uid)
                self.assertFalse(orders.finish_delivery(record,Mock(),self.data))
                row.update(statusCode=3)
                ready=orders.inspect(record,uid,self.data)
                def claim():
                    row.update(statusCode=4)
                    progress.update(tk_c=f'3944_{i+1}',status='2' if i==5 else '1')
                    return True
                orders.dispatch(record,'claim',ready,claim)
                self.assertFalse(orders.has_pending(record))
                self.assertEqual(record['delivered'][-1]['progress'],i+1)
        self.assertEqual(len(record['orderActions']),12)
        self.assertEqual([d.item_count(k,self.data) for k in (14,154)],[0,0])
        self.assertEqual(lion.validate_task(record['binding'],self.data),dict(current=6,status=2))
        before=deepcopy(self.data)
        progress['status']='3'
        item(self.data,3956)['count']-=1
        item(self.data,3638)['count']+=90
        item(self.data,2739)['extra']['it_rc']='5740_101'
        self.data['capturedAt']=datetime.now(timezone.utc).isoformat()
        record.update(status='completed',completed_tasks=1,returned_to_farm=True,reward_before=before,reward_after=self.data)
        self.assertTrue(lion.completed_receipt(record))
        item(self.data,3638)['count']-=1
        self.assertFalse(lion.completed_receipt(record))

    def test_missing_receipt_cannot_send_twice_or_count_progress(self):
        record=bind(self.data,self.root)
        uid=603
        before=orders.inspect(record,uid,self.data)
        send=Mock(return_value=True)
        with patch.object(orders,'fresh',return_value=self.data),patch('time.sleep'):
            for _ in range(2):
                with self.assertRaises(d.DecodeError):
                    orders.dispatch(record,'accept',before,send)
        send.assert_called_once()
        row=orders.order_table(self.data)[uid]
        row['statusCode']=2
        self.assertFalse(orders.reconcile(record,self.data))
        item(self.data,2)['count']-=1
        with self.assertRaises(d.DecodeError):
            orders.reconcile(record,self.data)
        self.assertNotIn('delivery',record)

    def test_free_card_change_has_no_resource_or_progress_cost(self):
        record=orders.begin(self.data,root=self.root)
        uid=601
        before=orders.inspect(record,uid,self.data)
        row=orders.order_table(self.data)[uid]
        with patch.object(orders,'fresh',return_value=self.data),patch('time.sleep'):
            with self.assertRaises(BackgroundInputBlocked):
                orders.dispatch(record,'replace',before,Mock(side_effect=BackgroundInputBlocked()))
            self.assertFalse(record['orderActions'])
            orders.dispatch(record,'replace',before,lambda:row.update(statusCode=4) or True)
            self.assertEqual(record['pendingRefresh'],uid)
            waiting=orders.inspect(record,uid,self.data)
            orders.dispatch(record,'free',waiting,lambda:row.update(statusCode=1) or True)
            self.assertFalse(orders.has_pending(record))
            with self.assertRaises(d.DecodeError):
                orders.dispatch(record,'replace',orders.inspect(record,603,self.data),Mock())
        self.assertEqual([a['kind'] for a in record['orderActions']],['replace','free'])
