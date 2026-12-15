from copy import deepcopy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from tools import decoded_runtime as decoded, lion_acquisition as policy
from tools import run_lion_restaurant as restaurant
from tools.lion_task_ui import grid_target
from test_lion_loop import data


def restaurant_board():
    state = data()
    state['packageVersion'] = '108'
    ctx = state['familyContext']
    ctx.update(personalTasks=[], staff=[dict(itemId=181, posts=[dict(buildingItemId=5)])])
    state['family']['tasks'][65].update(acceptor=dict(uid=8))
    state['inventory']['records'] = [r for r in state['inventory']['records'] if r['uid'] != 500]
    state['inventory']['records'].append(dict(itemId=14, count=160, uid=901))
    task = state['family']['tasks'][2]
    req = dict(kind='party_takeout', staffItemId=181, count=3, workplace='restaurant')
    task.update(status='unclaimed', acceptor=None, taskItemId=5428, isRare=True, canUpgrade=True,
                text='餐厅3单', requirement=req, target=3, bellReward=dict(count=45),
                upgrade=dict(requirement=dict(req, count=6), isRare=True, bellReward=dict(count=90)))
    state['inventory']['records'].insert(0,dict(itemId=154,count=350,uid=902))
    state['orders'] = []
    state['orderCapacity'] = dict(complete=True,semanticsPackageVersion='108',entries=[])
    for k, kind in enumerate(('party','takeout')):
        state['orderCapacity']['entries'].append(dict(category=kind, tokenItemId=103+k, limit=6,
                                                     remaining=0,emptyTokenCache=True))
        orders = {4:63,6:63,8:64} if k else {3:53,5:52,7:55}
        for i in range(1,10):
            costs = [dict(itemId=x,count=orders[i]) for x in (14,154)] if i in orders else [dict(itemId=15,count=23)]
            state['orders'].append(dict(category=kind,uid=i+600+100*k,slot=i,statusCode=1,costs=costs,
                                materialsSufficient=True,rareType=0,requiredStaff=None,
                                menuEligibility=dict(unlocked=True,levelSufficient=True)))
    return state


class RestaurantTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        guard = patch.object(decoded,'validate')
        guard.start()
        self.addCleanup(guard.stop)
        self.state = restaurant_board()
        self.task = restaurant.candidate(self.state, 3, 5428)
        self.capacity = dict(party=6,takeout=0)
        self.jobs = restaurant.proposal(self.state, 3, self.capacity)
        self.record = policy.begin(self.state, dict(budget=0, tiers=[], max_refreshes=0), Path(self.temp.name))

    def test_shared_inventory_capacity_and_duty(self):
        self.assertEqual([j['slot'] for j in self.jobs], [5,3,7])
        self.state['inventory']['records'][-1]['count'] = 159
        with self.assertRaises(decoded.DecodeError):
            restaurant.proposal(self.state, 3, self.capacity)
        with self.assertRaises(decoded.DecodeError):
            restaurant.proposal(self.state, 3, dict(party=2,takeout=0))
        self.state['familyContext']['staff'][0]['posts'] = []
        with self.assertRaises(decoded.DecodeError):
            restaurant.candidate(self.state, 3, 5428)

    def test_competing_acceptance_during_inspection_never_sends(self):
        for change in (dict(acceptor=dict(uid=8),status='occupied'), dict(upgrader=dict(uid=8)),
                       dict(taskItemId=5451), dict(requirement=dict(kind='star_orders'))):
            updated = deepcopy(self.state)
            updated['family']['tasks'][2].update(change)
            ui = Mock()
            with self.assertRaises(decoded.DecodeError):
                restaurant.accept_slot(ui, self.record, self.task, self.capacity, self.jobs, time.monotonic(),
                                       read=Mock(side_effect=[self.state,updated]))
            self.assertEqual(self.record['actions'], [])
            ui.accept.assert_not_called()

    def test_directed_accept_once_requires_personal_readback(self):
        ui = Mock()
        after = deepcopy(self.state)
        own = dict(uid=900, taskItemId=5428, slotUid=self.task['uid'], status=1, deadlineUnix=2**32)
        after['familyContext']['personalTasks'] = [own]
        after['inventory']['records'].append(dict(uid=900,itemId=5428,count=1,
                                                  extra=dict(status='1',r_id=str(self.task['uid']))))
        read = Mock(side_effect=[self.state, self.state, after, after, after])
        for _ in range(2):
            result = restaurant.accept_slot(ui, self.record, self.task, self.capacity, self.jobs, time.monotonic(), read)
            self.assertEqual(result['personalUid'], 900)
        ui.accept.assert_called_once()
        ui.upgrade.assert_not_called()
        ui.refresh.assert_not_called()
        self.assertEqual(self.record['actions'][0]['status'], 'confirmed')

    def test_three_corners_are_for_navigation_only(self):
        visible = [(2,362,435), (5,362,581), (6,547,580)]
        self.assertEqual(grid_target(visible,3), (3,547,435))
        self.assertIsNone(grid_target(visible[:2],3))
        self.assertIsNone(grid_target(visible+[(2,362,470)],3))
        self.assertIsNone(grid_target(visible[:2]+[(6,547,538)],3))
