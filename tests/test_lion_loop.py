from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import decoded_runtime as decoded, lion_acquisition as acquisition, lion_task_operation as lion
from tools import lion_loop_operation as campaign, run_lion_loop as runner
from tools.employee_operation import read
from tools.runtime_state import write_json
from tools.task_control import TaskCancelled
from test_lion_acquisition import snapshot, up, accept


def data():
    result=accept(snapshot(up()))
    result.update(readOnly=True,source='local_client_cache')
    result['familyContext']['staff'][0]['posts']=[dict(buildingItemId=286)]
    result['family']['period']=dict(season=126,endsUnix=int((datetime.now(timezone.utc)+timedelta(days=4)).timestamp()),
        status=1,completed=2,points=164,source='shared_3921_and_3972',selfUid=7)
    result['family']['tasks'][65]['deadlineUnix']=(datetime.now(timezone.utc)+timedelta(hours=20)).timestamp()
    result['inventory']['records'].append(dict(uid=10,itemId=2739,count=1,extra=dict(it_rc='5740_100')))
    result['inventory']['records'].append(dict(uid=11,itemId=3638,count=164,extra={}))
    stamp_ui(result)
    return result


def stamp_ui(result):
    value=result['family']['period']
    result['lionCounterUi']={k:value[k] for k in ('season','selfUid','completed','points')}


class LionLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        for target,value in ((decoded,'validate'),):
            p=patch.object(target,value);p.start();self.addCleanup(p.stop)
        for module in (acquisition,lion):
            p=patch.object(module,'ROOT',self.root/module.__name__.split('.')[-1]);p.start();self.addCleanup(p.stop)
        self.options=dict(tiers=[20],budget=600,max_refreshes=20,max_tasks=2,poll_seconds=60)
        self.state=data();self.clicks=[]

    def begin(self):
        return campaign.begin(self.state,self.options,self.root/'campaign')

    def test_idle_round_checks_cache_without_constructing_an_input_controller(self):
        self.state['family']['tasks'][65].update(acceptor=dict(uid=9))
        self.state['inventory']['records'] = [r for r in self.state['inventory']['records'] if r['uid'] != 500]
        self.state['familyContext']['personalTasks'] = []
        record = self.begin()
        entry = campaign.new_round(record, self.state)
        with patch.object(runner.lion_wait, 'background', return_value=False), \
                patch.object(runner, 'selection_snapshot', return_value=self.state), \
                patch('tools.lion_task_ui.LionUI') as controller:
            self.assertIsNone(runner.select_round(record, entry, self.state))
            saved = campaign.acquisition_record(record, entry)
            self.assertEqual((saved['waitReason'], saved['actions']), ('no_candidate', []))
            self.assertIsNone(runner.select_round(record, entry, self.state))
            controller.assert_not_called()

    def test_resume_owned_from_verified_farm_without_board_round_trip(self):
        task = self.state['family']['tasks'][65]
        self.state['familyContext']['personalTasks'] = [dict(task, uid=500, slotUid=task['uid'],status=1)]
        record = self.begin()
        entry = campaign.new_round(record, self.state)
        with patch.object(runner.lion_wait, 'background', return_value=False), \
                patch.object(runner, 'selection_snapshot', return_value=self.state), \
                patch.object(runner.task_runner, 'counter_snapshot', return_value=self.state), \
                patch.object(runner.time, 'sleep'), patch('tools.enter_farm.farm_visible', return_value=True), \
                patch('tools.lion_task_ui.LionUI') as controller:
            self.assertEqual(runner.select_round(record, entry, self.state)['slot'],66)
            saved = campaign.acquisition_record(record, entry)
            self.assertTrue(saved['returned_to_farm'])
            self.assertEqual((saved['readyPersonalUid'], saved['actions']), (500, []))
            self.assertEqual(controller.return_value.frame.call_count, 2)
            for method in ['open_board','show_tasks','select_slot','leave_board','recover_prepared']:
                getattr(controller.return_value, method).assert_not_called()
            controller.reset_mock()
            self.assertEqual(runner.select_round(record, entry, self.state)['slot'],66)
            controller.assert_not_called()

    def test_changed_personal_instance_or_second_frame_cannot_mark_ready(self):
        task = self.state['family']['tasks'][65]
        changed = deepcopy(self.state)
        changed['familyContext']['personalTasks'] = [dict(task, uid=888, slotUid=task['uid'], status=1)]
        record = self.begin()
        entry = campaign.new_round(record, self.state)
        saved = campaign.prepare_acquisition(record, entry, self.state)
        for second in [False,True]:
            with patch.object(runner.task_runner, 'counter_snapshot', return_value=changed), \
                    patch.object(runner.time, 'sleep'), patch('tools.enter_farm.farm_visible', side_effect=[True,second]), \
                    patch('tools.lion_task_ui.LionUI') as controller:
                with self.assertRaises(decoded.DecodeError):
                    runner.resume_on_farm(saved, task, self.state, controller.return_value, None)
            self.assertEqual(campaign.acquisition_record(record, entry)['status'], 'searching')

    def select(self,record,entry,current):
        saved=campaign.prepare_acquisition(record,entry,current)
        task=self.state['family']['tasks'][65]
        if task.get('acceptor') is None:
            self.state=accept(self.state,task,personal_uid=500+entry['number'])
            task=self.state['family']['tasks'][65]
            self.clicks.append('accept')
        saved.update(status='ready',readyTask=deepcopy(task),
                     readyPersonalUid=acquisition.personal(task,self.state)['uid'])
        acquisition.save(saved)
        return task

    def execute(self,task):
        if task['status']=='completed':
            return True
        before=deepcopy(self.state)
        binding=task['binding']
        for row in before['inventory']['records']:
            if row['uid']==binding['personalUid']:row['extra'].update(status='2',tk_c='3944_204')
        after=deepcopy(before)
        after['inventory']['records']=[r for r in after['inventory']['records'] if r['uid']!=binding['personalUid']]
        for row in after['inventory']['records']:
            if row['itemId']==3956:row['count']-=1
            if row['itemId']==3638:row['count']+=82
            if row['itemId']==2739:
                value=int(row['extra']['it_rc'].split('_')[1])+1;row['extra']['it_rc']=f'5740_{value}'
        after['family']['period']['completed']+=1;after['family']['period']['points']+=82
        stamp_ui(after)
        after['family']['tasks'][65].update(acceptor=None,status='unclaimed')
        task.update(status='completed',completed_tasks=1,returned_to_farm=True,reward_before=before,reward_after=after)
        lion.save(task);self.state=after;self.clicks.append('reward')
        return True

    def run_campaign(self,record,**overrides):
        options=dict(read=lambda:deepcopy(self.state),select=self.select,execute=self.execute,
                     read_counter=lambda *_:deepcopy(self.state),sleep=lambda *_:None)
        options.update(overrides)
        return runner.run(record,**options)

    def test_directed_goal_counts_one_receipt_and_preserves_original_limits(self):
        task=self.state['family']['tasks'][65]
        task.update(taskItemId=3879,requirement=dict(task['requirement'],productName='牛肉',productItemId=173),
                    completionCounter=dict(itemId=5740,count=1,carrierItemId=2739))
        next(r for r in self.state['inventory']['records'] if r['uid']==500)['itemId']=3879
        record=self.run_campaign(self.begin(),goal='beef')
        self.assertEqual(record['status'],'run_limit')
        self.assertEqual(record['options'],self.options)
        self.assertEqual(self.clicks,['reward'])
        self.assertEqual(len(record['completed']),1)
        self.assertEqual(record['rounds'][0]['goal'],'beef')

    def test_wrong_goal_never_executes_or_unbinds_unrelated_task(self):
        record=self.begin()
        with self.assertRaisesRegex(decoded.DecodeError,'目标不一致'):
            self.run_campaign(record,goal='restaurant')
        self.assertEqual(record['current'],1)
        self.assertFalse(self.clicks)
        with self.assertRaisesRegex(decoded.DecodeError,'不能改换类型'):
            self.run_campaign(record,goal='beef')
        self.assertFalse(self.clicks)

    def test_window_blocked_before_dispatch_rechecks_same_round(self):
        from tools.maa_frame_normalize import BackgroundInputBlocked
        attempts=[]
        def interrupted(record,entry,data):
            attempts.append(entry['number'])
            if len(attempts)==1:
                raise BackgroundInputBlocked()
            return self.select(record,entry,data)
        with patch('tools.lion_wait.background',return_value=True):
            result=self.run_campaign(self.begin(),select=interrupted)
        self.assertEqual(attempts,[1,1,2])
        self.assertEqual(len(result['completed']),2)

    def test_two_complete_rounds_use_distinct_instances_and_advance_without_ui_restart(self):
        record=self.run_campaign(self.begin())
        self.assertEqual(record['status'],'run_limit')
        self.assertEqual(record['observedPeriod']['completed'],4)
        self.assertEqual(len(record['completed']),2)
        self.assertEqual(self.clicks,['reward','accept','reward'])
        self.assertEqual(len({r['personalUid'] for r in record['completed']}),2)
        self.assertEqual([r['status'] for r in record['rounds']],['counted','counted'])

    def test_crash_after_reward_before_count_recovers_receipt_without_second_reward(self):
        self.options['max_tasks']=1;record=self.begin()
        def stop(*_):raise TaskCancelled('after reward')
        with self.assertRaises(TaskCancelled):self.run_campaign(record,read_counter=stop)
        self.assertEqual(record['status'],'stopped')
        self.assertEqual(record['completed'],[])
        self.assertEqual(self.clicks,['reward'])
        resumed=self.begin()
        self.run_campaign(resumed)
        self.assertEqual(len(resumed['completed']),1)
        self.assertEqual(self.clicks,['reward'])

    def test_positive_click_result_without_exact_reward_receipt_does_not_advance(self):
        record=self.begin()
        with self.assertRaisesRegex(decoded.DecodeError,'证据'):self.run_campaign(record,execute=lambda _:True)
        self.assertEqual(record['completed'],[])
        self.assertEqual(len(record['rounds']),1)

    def test_counter_must_add_exactly_one_and_corresponding_points(self):
        record=self.begin()
        def stale(*_):
            result=deepcopy(self.state);result['family']['period']['completed']-=1;stamp_ui(result);return result
        with self.assertRaisesRegex(decoded.DecodeError,'恰好增加'):self.run_campaign(record,read_counter=stale)
        self.assertEqual(record['completed'],[])
        self.assertEqual(self.clicks,['reward'])

    def test_period_26_or_zero_quota_stops_without_accepting(self):
        for reason in ('period_target','quota_exhausted'):
            with self.subTest(reason=reason),tempfile.TemporaryDirectory() as temp:
                self.state=data()
                if reason=='period_target':self.state['family']['period']['completed']=26
                else:self.state['inventory']['records'][0]['count']=0
                stamp_ui(self.state)
                record=campaign.begin(self.state,self.options,Path(temp))
                self.run_campaign(record)
                self.assertEqual(record['status'],reason)
                self.assertEqual(record['rounds'],[])
        self.assertEqual(self.clicks,[])

    def test_season_conflict_unknown_counter_or_27_never_starts(self):
        for change in ('missing','season','27','expired'):
            result=data()
            if change=='missing':result['family']['period']=None
            if change=='season':result['family']['period']['season']+=1
            if change=='27':result['family']['period']['completed']=27
            if change=='expired':result['family']['period']['endsUnix']=1
            with self.subTest(change=change),self.assertRaises(decoded.DecodeError):campaign.begin(result,self.options,self.root/change)

    def test_old_ready_acquisition_is_adopted_and_its_80_vouchers_are_not_reset(self):
        previous=acquisition.begin(self.state,{k:self.options[k] for k in ('tiers','budget','max_refreshes')},acquisition.ROOT)
        previous.update(status='ready',readyTask=self.state['family']['tasks'][65],readyPersonalUid=500,spent=80,
                        actions=[dict(action='upgrade',status='confirmed',cost=80)])
        acquisition.save(previous)
        record=self.begin();entry=campaign.new_round(record,self.state)
        self.assertEqual(entry['source'],'legacy_acquisition')
        self.assertEqual(campaign.totals(record),(80,0))
        self.assertEqual(campaign.prepare_acquisition(record,entry,self.state)['id'],previous['id'])
        with self.assertRaises(decoded.DecodeError):campaign.begin(self.state,dict(self.options,budget=599),self.root/'campaign')
        raised=campaign.begin(self.state,dict(self.options,budget=1000),self.root/'campaign')
        self.assertEqual(campaign.totals(raised),(80,0))
        self.assertEqual(raised['options']['budget'],1000)

    def test_confirmed_expired_selection_survives_package_and_season_change(self):
        old = acquisition.begin(self.state, self.options, acquisition.ROOT)
        task = dict(self.state['family']['tasks'][65], deadlineUnix=1)
        old.update(status='ready', readyTask=task, readyPersonalUid=501, returned_to_farm=True,
                   actions=[dict(action='upgrade', status='confirmed', cost=80)], spent=80)
        acquisition.save(old)
        self.state['packageVersion'] = '108'
        self.state['familyContext'].update(season=131, personalTasks=[])
        self.state['family']['period']['season'] = 131
        self.state['family']['tasks'][65] = up()
        self.state['inventory']['records'] = [r for r in self.state['inventory']['records'] if r['uid'] != 500]
        stamp_ui(self.state)
        record = self.begin()
        for changes in (dict(actions=[dict(status='intent')]), dict(returned_to_farm=False),
                        dict(identity=dict(old['identity'], familyUid=30)), dict(readyTask={})):
            acquisition.save(dict(old, **changes))
            with self.assertRaises(decoded.DecodeError):
                campaign.new_round(record, self.state)
        acquisition.save(old)
        entry = campaign.new_round(record, self.state)
        self.assertEqual(entry['expiredAcquisitionId'], old['id'])
        self.assertEqual(entry['source'], 'campaign')
        self.assertEqual(campaign.totals(record), (0, 0))
        self.assertEqual(read(acquisition.ROOT/'active.json')['id'], old['id'])

    def test_resume_after_counted_round_does_not_replay_old_receipt(self):
        self.options['max_tasks']=1;record=self.run_campaign(self.begin())
        old_clicks=list(self.clicks)
        self.run_campaign(self.begin())
        self.assertEqual(self.clicks,old_clicks)
        self.assertEqual(len(record['completed']),1)

    def test_duplicate_personal_instance_or_pending_production_blocks_next_round(self):
        record=self.begin();entry=campaign.new_round(record,self.state);self.select(record,entry,self.state)
        receipt=campaign.prepare_execution(record,entry,self.state);self.execute(receipt)
        record['completed']=[dict(personalUid=receipt['binding']['personalUid'])]
        with self.assertRaisesRegex(decoded.DecodeError,'重复'):campaign.count_completed(record,entry,receipt,self.state)
        record['completed']=[]
        with patch.object(campaign,'unfinished_active',return_value={'status':'saved'}):
            with self.assertRaisesRegex(decoded.DecodeError,'未决生产'):campaign.count_completed(record,entry,receipt,self.state)

    def test_nonapple_harvest_requires_configuration_reward_proof_and_known_product(self):
        task=dict(up(),taskItemId=3876,requirement=dict(kind='harvest',staffItemId=2014,productItemId=30,productName='黄桃'))
        self.assertFalse(lion.supports(task))
        task['completionCounter']=dict(itemId=5740,count=1,carrierItemId=2739)
        self.assertTrue(lion.supports(task))
        task['requirement']['productName']='鱼肉'
        self.assertFalse(lion.supports(task))

    def test_old_reward_evidence_can_be_counted_without_authorizing_fresh_input(self):
        record=self.begin();entry=campaign.new_round(record,self.state);self.select(record,entry,self.state)
        receipt=campaign.prepare_execution(record,entry,self.state);self.execute(receipt)
        for key in ('reward_before','reward_after'):
            receipt[key]['capturedAt']='2026-01-01T00:00:00+00:00'
        self.assertTrue(lion.completed_receipt(receipt))
        receipt['reward_after']['inventory']['records'][0]['count']+=1
        self.assertFalse(lion.completed_receipt(receipt))

    def test_108_resume_mid_feed_to_reward_without_duplicate_action(self):
        from test_lion_ranch import cattle
        from tools import employee_operation, lion_ranch as ranch, lion_wait, run_lion_task as executor
        from unittest.mock import Mock
        self.state = cattle()
        self.options['max_tasks'] = 1
        record = self.begin()
        actions = []
        def row(item):
            return next(r for r in self.state['inventory']['records'] if r['itemId'] == item)
        def herd():
            return [s for b in self.state['production']['buildings'] for s in b['slots']]
        def take_step(task, ui, *, expected):
            def send():
                actions.append(expected)
                for slot in herd():
                    if expected == 'raise':
                        slot.update(outputId=201, productItemId=173, cycleIndex=slot['cycleIndex']+1,
                                    status='needs_feed')
                    elif expected == 'feed':
                        slot.update(status='growing', remainingSeconds=300)
                    elif expected == 'harvest':
                        slot.update(status='empty', outputId=0)
                    else:
                        self.fail('unexpected gesture')
                if expected == 'feed':
                    row(19)['count'] -= len(herd())
                    if actions.count('feed') == 1:
                        raise TaskCancelled()  # client applied the gesture, worker has no receipt yet
                if expected == 'harvest':
                    amount = 2 * len(herd())
                    row(173)['count'] += amount
                    extra = row(3888)['extra']
                    progress = min(172, int(extra['tk_c'].split('_')[1]) + amount)
                    extra.update(tk_c=f'3944_{progress}', status='2' if progress == 172 else '1')
                return Mock()
            ranch.perform(task, expected, ranch.observe(task['binding'], self.state), send)
        def mature(*_):
            for slot in herd():
                self.assertEqual(slot['status'], 'growing')
                slot.update(status='mature', remainingSeconds=0)
        def reward(label, roi):
            self.assertEqual(label, '领取')
            self.assertEqual(row(3888)['extra']['status'], '2')
            row(3888)['extra']['status'] = '3'
            row(3956)['count'] -= 1
            row(3638)['count'] += 82
            row(2739)['extra']['it_rc'] = '5740_101'
            self.state['family']['period'].update(completed=3, points=246)
            stamp_ui(self.state)
            actions.append('reward')
        ui = Mock()
        ui.text.side_effect = ['领取', '', '']
        ui.click_label.side_effect = reward
        with patch.object(decoded, 'snapshot', side_effect=lambda:deepcopy(self.state)), \
                patch('tools.lion_task_ui.LionUI', return_value=ui), patch('time.sleep'), \
                patch.object(employee_operation, 'unfinished_active', return_value=None), \
                patch.object(lion_wait, 'background', return_value=False), \
                patch.object(lion_wait, 'checkpoint', side_effect=mature), patch.object(ranch, 'act', side_effect=take_step):
            with self.assertRaises(TaskCancelled):
                self.run_campaign(record, execute=executor.execute)
            saved = campaign.active(self.root / 'campaign')
            self.assertEqual(saved['status'], 'stopped')
            runner.recover_pending(saved)
            result = self.run_campaign(saved, execute=executor.execute)
        self.assertEqual(actions, ['raise','feed','harvest'] * 3 + ['reward'])
        self.assertEqual(result['observedPeriod']['completed'], 3)
        self.assertEqual(result['status'], 'run_limit')
        self.assertEqual(row(19)['count'], 24)

    def test_hud_uses_receipt_and_marks_pending_without_live_input(self):
        root = self.root / 'campaign'
        self.assertIn('暂无', campaign.summary(root))
        record = self.begin()
        entry = campaign.new_round(record, self.state)
        self.select(record, entry, self.state)
        task = campaign.prepare_execution(record, entry, self.state)
        task['wait'] = dict(reason='等待成熟', detail='', wakeUnix=1)
        lion.save(task)
        with patch.object(decoded, 'snapshot', side_effect=AssertionError('read-only receipts')):
            self.assertIn('等待成熟', campaign.summary(root))
            self.assertIn('已到检查时间', campaign.summary(root))
            task.update(status='reward_unconfirmed')
            lion.save(task)
            self.assertIn('有未确认操作', campaign.summary(root))

    def test_new_receipts_do_not_deduct_upgrades_from_refresh_budget(self):
        record = self.begin()
        entry = campaign.new_round(record, self.state)
        saved = campaign.prepare_acquisition(record, entry, self.state)
        saved.update(spent=100, refreshes=1, actions=[dict(action='upgrade', status='confirmed', cost=80),
                                                     dict(action='refresh', status='confirmed', cost=20)])
        acquisition.save(saved)
        self.assertEqual(campaign.totals(record), (100, 1))
        self.assertEqual(campaign.totals(record, budget_only=True), (20, 1))

    def test_next_round_only_receives_the_remaining_global_voucher_budget(self):
        previous=acquisition.begin(self.state,{k:self.options[k] for k in ('tiers','budget','max_refreshes')},acquisition.ROOT)
        previous.update(status='ready',readyTask=self.state['family']['tasks'][65],readyPersonalUid=500,spent=80,
                        actions=[dict(action='upgrade',status='confirmed',cost=80)])
        previous.pop('budgetScope')  # historical combined cap
        acquisition.save(previous)
        record=self.begin();entry=campaign.new_round(record,self.state)
        receipt=campaign.prepare_execution(record,entry,self.state);self.execute(receipt)
        campaign.count_completed(record,entry,receipt,self.state)
        next_entry=campaign.new_round(record,self.state)
        saved=campaign.prepare_acquisition(record,next_entry,self.state)
        self.assertEqual(saved['options']['budget'],520)
        self.assertEqual(campaign.totals(record),(80,0))

    def test_supported_only_selection_leaves_good_but_unimplemented_up_for_family(self):
        self.state['family']['tasks'][65].update(acceptor=None,status='unclaimed',taskItemId=999,
            requirement=dict(kind='party_takeout',staffItemId=2014,count=6))
        choice,task=acquisition.choose(self.state,supported_only=True)
        self.assertEqual((choice,task),('no_candidate',None))

    def test_generic_wave_uses_product_and_current_capacity_without_overwriting_other_routes(self):
        from tools.run_lion_task import wave_allocation
        self.state['family']['tasks'][65].update(taskItemId=3876,completionCounter=dict(itemId=5740,count=1,carrierItemId=2739),
            requirement=dict(kind='harvest',staffItemId=2014,productItemId=30,productName='黄桃'))
        self.state['inventory']['records'][3]['itemId']=3876
        binding=lion.bind(self.state)
        with patch.object(decoded,'assignment_blocker',return_value=None):
            result=wave_allocation(binding,self.state,dict(orchard_1=73,orchard_2=61,field_1=100))
        self.assertEqual([j['items'] for j in result['jobs']],[{'黄桃':73}])
        self.assertEqual([j['slot_id'] for j in result['jobs']],['orchard_1'])

    def test_completed_one_task_run_may_switch_to_two_voucher_tier(self):
        self.options['max_tasks'] = 1
        old = self.run_campaign(self.begin())
        self.assertEqual(old['status'], 'run_limit')
        first = old['rounds'][0]
        original = campaign.acquisition_record(old, first)
        options = dict(self.options, tiers=[2], max_tasks=26)
        campaign.check_options(old, options)
        self.assertEqual(old['options']['tiers'], [20])
        updated = campaign.begin(self.state, options, self.root / 'campaign')
        self.assertEqual(updated['id'], old['id'])
        self.assertEqual(updated['completed'], old['completed'])
        self.assertEqual(updated['limitChanges'][-1]['before']['tiers'], [20])
        entry = campaign.new_round(updated, self.state)
        selected = campaign.prepare_acquisition(updated, entry, self.state)
        self.assertEqual(selected['options']['tiers'], [2])
        self.assertEqual(acquisition.refresh_tier(selected, self.state), 2)
        self.assertEqual(campaign.acquisition_record(updated, first), original)

    def test_manual_release_allows_shorter_run_but_not_tier_reset_or_pending_input(self):
        self.options['max_tasks'] = 20
        record = self.begin()
        entry = campaign.new_round(record,self.state)
        saved = campaign.prepare_acquisition(record,entry,self.state)
        saved.update(status='waiting', actions=[dict(status='confirmed', action='accept', cost=0),
                                                 dict(status='confirmed', action='manual_quit', cost=0)])
        acquisition.save(saved)
        smaller = dict(self.options, max_tasks=1)
        campaign.check_options(record, smaller)
        for unsafe in (dict(smaller, tiers=[2]), dict(smaller, budget=400), dict(smaller,max_refreshes=10)):
            with self.assertRaises(decoded.DecodeError):
                campaign.check_options(record, unsafe)
        saved['actions'].append(dict(status='intent', action='refresh', cost=20))
        acquisition.save(saved)
        with self.assertRaises(decoded.DecodeError):
            campaign.check_options(record, smaller)

    def test_in_flight_tier_change_is_blocked_before_any_config_write(self):
        old = self.begin()
        campaign.new_round(old, self.state)
        with self.assertRaisesRegex(decoded.DecodeError, '20礼券'):
            campaign.begin(self.state, dict(self.options, tiers=[2]), self.root / 'campaign')
        self.assertEqual(campaign.active(self.root / 'campaign'), old)

    def test_tier_switch_preserves_cumulative_charges_and_rejects_pending_intent(self):
        self.options['max_tasks'] = 1
        old = self.run_campaign(self.begin())
        saved = campaign.acquisition_record(old, old['rounds'][0])
        saved.update(spent=40, refreshes=2, actions=[
            dict(status='confirmed', action='refresh', cost=20) for _ in range(2)])
        acquisition.save(saved)
        options = dict(self.options, tiers=[2,20], max_tasks=2, budget=60, max_refreshes=4)
        for change in (dict(budget=39), dict(max_refreshes=1), dict(tiers=[])):
            with self.subTest(change=change), self.assertRaises(decoded.DecodeError):
                campaign.check_options(old, dict(options, **change))
        saved['actions'].append(dict(status='intent', action='refresh', cost=20))
        acquisition.save(saved)
        with self.assertRaises(decoded.DecodeError):
            campaign.check_options(old, options)
        saved['actions'].pop()
        acquisition.save(saved)
        updated = campaign.begin(self.state, options, self.root / 'campaign')
        entry = campaign.new_round(updated, self.state)
        result = campaign.prepare_acquisition(updated, entry, self.state)
        self.assertEqual(result['options'], dict(tiers=[2,20], budget=20, max_refreshes=2))
        self.assertEqual(campaign.totals(updated), (40,2))

    def test_new_season_gets_new_campaign_only_after_all_old_rounds_are_counted(self):
        self.options['max_tasks']=1;old=self.run_campaign(self.begin())
        self.state['familyContext']['season']=127;self.state['family']['period']['season']=127
        stamp_ui(self.state)
        new=self.begin()
        self.assertNotEqual(old['id'],new['id'])
        self.assertEqual(new['previousCampaignId'],old['id'])
        self.assertEqual(new['completed'],[])
        self.assertEqual(len(read(Path(old['folder'])/'loop.json')['completed']),1)

    def test_unresolved_round_blocks_new_season_without_replacing_pointer(self):
        old=self.begin();campaign.new_round(old,self.state)
        self.state['familyContext']['season']=127;self.state['family']['period']['season']=127
        stamp_ui(self.state)
        with self.assertRaises(decoded.DecodeError):self.begin()
        self.assertEqual(campaign.active(self.root/'campaign')['id'],old['id'])


if __name__=='__main__':unittest.main()
