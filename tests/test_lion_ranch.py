from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import decoded_runtime as decoded, lion_acquisition as acquisition
from tools import lion_ranch as ranch, lion_task_operation as lion, run_lion_loop, lion_wait
from test_lion_loop import data


def cattle():
    state = data()
    state['packageVersion'] = '108'
    task = state['family']['tasks'][65]
    task.update(taskItemId=3888, durationSeconds=72000, target=172,
                completionCounter=dict(itemId=5740, count=1, carrierItemId=2739),
                requirement=dict(kind='harvest', staffItemId=2014, productItemId=173,
                                 productName='牛肉', growSeconds=300, needsFeed=True))
    state['familyContext']['staff'][0]['posts'] = [dict(buildingItemId=17)]
    row = next(x for x in state['inventory']['records'] if x['uid']==500)
    row.update(itemId=3888)
    row['extra']['tk_c'] = '3944_46'
    state['inventory']['records'].extend([dict(uid=509,itemId=173,count=100),dict(uid=510,itemId=19,count=96)])
    state['production'] = dict(complete=True, semanticsPackageVersion='108',
                               manualControl=dict(totalControlEnabled=True), buildings=[])
    state['employees'] = dict(plans=[])
    for uid, item in enumerate((17,723), 1):
        state['production']['buildings'].append(dict(kind='ranch', buildingUid=uid, buildingItemId=item,
            complete=True, slotCount=12, slots=[dict(slot=i+1,cycleIndex=42,outputId=0,status='empty')
                                               for i in range(12)]))
        state['employees']['plans'].append(dict(buildingUid=uid,buildingItemId=item,employees=[dict(uid=34+uid)],
                                              accumulated=[],heldProducts=[],targets=[]))
    return state


class LionRanchTests(TestCase):
    def setUp(self):
        valid = patch.object(decoded,'validate')
        valid.start()
        self.addCleanup(valid.stop)
        self.state = cattle()
        self.task = self.state['family']['tasks'][65]
        self.binding = lion.bind(self.state)
        self.record = dict(binding=self.binding, ranchActions=[])

    def test_no_acceptance_for_missing_feed_busy_pen_unknown_or_short_period(self):
        self.assertTrue(acquisition.feasible(self.task,self.state))
        for damage in ('feed','busy','unknown','wrong_product','deadline','missing_clock'):
            state = deepcopy(self.state)
            task = state['family']['tasks'][65]
            if damage=='feed': state['inventory']['records'][-1]['count']=23
            if damage=='busy': state['employees']['plans'][0]['targets']=[dict(name='牛肉',count=1)]
            if damage=='unknown': state['production']['complete']=False
            if damage=='wrong_product': state['production']['buildings'][0]['slots'][0].update(outputId=202,productItemId=174)
            if damage=='deadline': task['deadlineUnix']=1
            if damage=='missing_clock': state['family']['period']=None
            with self.subTest(damage=damage):
                self.assertFalse(acquisition.feasible(task,state))

    def test_personal_upgrades_wait_for_feed_instead_of_accepting_slot_90(self):
        from tools import lion_workflow, run_lion_acquisition as runner
        from test_lion_acquisition import regular
        state = self.state
        self.task.update(acceptor=None, status='unclaimed', upgrader=dict(uid=7), slot=25, uid=1025)
        tasks = state['family']['tasks']
        tasks[65], tasks[24] = dict(regular(66), acceptor=dict(uid=9), status='occupied'), self.task
        tasks[70] = dict(deepcopy(self.task), slot=71, uid=1071, target=130)
        tasks[70]['requirement'].update(productName='猪肉', productItemId=175, growSeconds=3600)
        tasks[89] = regular(90)
        state['employees']['repeatEnabled'] = True
        state['production']['buildings'][1]['slots'].pop()
        state['production']['buildings'][1]['slotCount'] = 11
        state['inventory']['records'][-1]['count'] = 4
        state['inventory']['records'].append(dict(itemId=31, count=270))
        state['employees']['plans'].append(dict(buildingItemId=32, buildingUid=3,
            employees=[dict(itemId=2388, level=37)], productionOperations='546_100',
            extra=dict(status='2', lv='6', cd='710', rws='19_6')))
        record = dict(identity=acquisition.identity(state), status='searching', actions=[], skipped=[],
                      managedSlotUid=None)
        ui = Mock()
        with patch.object(acquisition,'save'):
            self.assertIsNone(runner.run(record, ui, read=lambda:state, supported_only=True))
        self.assertEqual(ui.mock_calls, [])
        self.assertEqual(record['waitReason'], 'reserved_wait')
        for text in ('25号牛肉', '还差52份', '71号猪肉', '重复生产已开启'):
            self.assertIn(text, record['waitDetails'])
        reviewed = lion_workflow.review(state)
        self.assertEqual([t['slot'] for t in reviewed['candidates'][:2]], [25, 71])
        self.assertIn('还差52份', reviewed['candidates'][0]['blockers'][0])
        self.assertIn('不接普通任务', reviewed['next'])
        state['inventory']['records'][-2]['count'] = 92
        self.assertEqual(acquisition.choose(state,supported_only=True)[1]['slot'],25)

    def test_costs_include_all_waves_and_waiting_for_mill_feed(self):
        self.state['inventory']['records'][-1]['count'] = 24
        self.state['inventory']['records'].append(dict(itemId=31, count=540))
        self.state['employees']['plans'].append(dict(buildingItemId=32, buildingUid=3,
            employees=[dict(itemId=2388, level=37)], productionOperations=None,
            extra=dict(ops='',status='2', lv='6', cd='710', rws='19_6')))
        self.assertTrue(acquisition.feasible(self.task, self.state))
        self.task['durationSeconds'] = 3000
        self.assertFalse(acquisition.feasible(self.task, self.state))
        self.task['durationSeconds'] = 72000
        self.state['inventory']['records'][-1]['count'] -= 1
        self.assertFalse(acquisition.feasible(self.task, self.state))

    def test_zero_progress_needs_distinct_personal_cache_reads_and_no_ui(self):
        row = next(x for x in self.state['inventory']['records'] if x['uid']==500)
        row['extra']['tk_c'] = ''
        self.state['familyContext']['personalTasks']=[dict(uid=500,slotUid=self.task['uid'],
            taskItemId=self.task['taskItemId'],target=172,status=1)]
        saved = dict(identity=acquisition.identity(self.state),readyPersonalUid=500,readyTask=self.task,status='ready')
        ui = Mock()
        with patch.object(acquisition,'save'),patch('time.sleep'):
            with self.assertRaises(decoded.DecodeError):
                run_lion_loop.verify_empty_progress(saved,ui,lambda:self.state)
            with self.assertRaises(decoded.DecodeError):
                lion.bind(self.state,selected=saved)
            second=deepcopy(self.state)
            second['capturedAt']='2099-12-01T00:00:00.000Z'
            run_lion_loop.verify_empty_progress(saved,ui,Mock(side_effect=[self.state,second]))
            binding=lion.bind(self.state,selected=saved)
            self.assertEqual(lion.validate_task(binding,self.state)['current'],0)
            ui.text.assert_not_called()
            ui.frame.assert_not_called()
            del row['extra']['tk_c']
            with self.assertRaises(decoded.DecodeError):
                lion.validate_task(binding,self.state)

    def test_each_gesture_requires_independent_readback(self):
        self.state['inventory']['records'][-1]['count'] = 25
        state = ranch.observe(self.binding,self.state)
        self.assertEqual(ranch.next_step(self.record,self.state),'raise')
        for step, change in [('raise',dict(states=['needs_feed']*24,cycles=[43]*24)),
                             ('feed',dict(states=['growing']*24,feed=1)),
                             ('harvest',dict(states=['empty']*24,stock=148,current=94))]:
            if step=='harvest':
                state['states']=['mature']*24
            action = dict(kind=step,status='intent',before=state)
            self.record['ranchActions'].append(action)
            result = dict(state,**change)
            with patch.object(lion,'save'):
                self.assertFalse(ranch.reconcile(self.record,state))
                with self.assertRaises(decoded.DecodeError):
                    ranch.reconcile(self.record,dict(result,pearls=0))
                if step=='harvest':
                    self.assertFalse(ranch.reconcile(self.record,dict(result,current=46)))
                if step=='feed':
                    self.assertFalse(ranch.reconcile(self.record,dict(result,feed=25)))
                self.assertTrue(ranch.reconcile(self.record,result))
                self.assertEqual(action['status'],'confirmed')
            state=result

    def test_mill_requires_exact_inventory_fuel_timer_and_preserved_boosters(self):
        before = dict(ranch.observe(self.binding, self.state), millUid=101, millClock='546_1000', fuel=90, feed=25)
        self.record['ranchActions'].append(dict(kind='mill', status='intent', quantity=6, before=before))
        after = dict(before, millClock='546_1525', fuel=45, feed=31)
        with patch.object(lion, 'save'):
            for delta in (dict(feed=30), dict(fuel=46), dict(millClock='546_1000'),
                          dict(millUid=102), dict(millClock='546_1526'), dict(current=47)):
                with self.subTest(delta=delta):
                    self.assertFalse(ranch.reconcile(self.record, dict(after, **delta)))
            with self.assertRaises(decoded.DecodeError):
                ranch.reconcile(self.record, dict(after, boosts=[1, 0]))
            self.assertTrue(ranch.reconcile(self.record, after))

    def test_mill_no_click_before_production_or_with_uncertain_previous_action(self):
        self.state['inventory']['records'][-1]['count'] = 2
        self.assertEqual(ranch.next_step(self.record, self.state), 'mill')
        with self.assertRaises(decoded.DecodeError):
            ranch.wait_for_feed(self.record, self.state)
        self.state['employees']['plans'].append(dict(buildingItemId=32, buildingUid=3,
            employees=[dict(itemId=2388, level=37)], productionOperations='546_1000', extra=dict(status='2', lv='6', cd='710', rws='19_6')))
        with patch.object(lion, 'save'), patch('time.time', return_value=1400), patch('time.sleep') as wait, patch('tools.lion_task_ui.LionUI') as ui:
            ranch.wait_for_feed(self.record, self.state)
            self.assertEqual(sum(c.args[0] for c in wait.call_args_list), 90)
            ui.assert_not_called()
            self.record['ranchActions'].append(dict(status='intent', kind='mill'))
            with self.assertRaises(decoded.DecodeError):
                ranch.wait_for_feed(self.record, self.state)
            self.state['employees']['plans'][-1]['extra']['rws'] = '287_6'
            with self.assertRaises(decoded.DecodeError):
                ranch.mill_started(self.state)

    def test_background_pause_waits_for_user_and_blocks_replaced_window(self):
        window = dict(hwnd=12, visible=True, minimized=False)
        with patch('tools.game_launcher.game_windows') as windows, patch('time.sleep') as sleep, \
                patch('tools.maa_frame_normalize._foreground_window', side_effect=[12, 12, 34, 34, 12]):
            windows.side_effect = [[dict(window, minimized=True)], [window], [window]]
            self.assertTrue(lion_wait.background(2**32))
            self.assertEqual(sleep.call_count, 3)
            windows.side_effect = [[dict(window, minimized=True)], [dict(window, hwnd=56)]]
            with self.assertRaises(decoded.DecodeError):
                lion_wait.background(2**32)

    def test_pending_action_never_replays_and_unknown_herd_never_receives_feed(self):
        before=ranch.observe(self.binding,self.state)
        self.record['ranchActions']=[dict(status='intent',kind='raise',before=before)]
        ui=Mock()
        with patch.object(decoded,'snapshot',return_value=self.state), self.assertRaises(decoded.DecodeError):
            ranch.act(self.record,ui)
        ui.frame.assert_not_called()
        self.record['ranchActions']=[]
        for area in self.state['production']['buildings']:
            for slot in area['slots']:
                slot.update(outputId=201,productItemId=173,status='needs_feed')
        with self.assertRaises(decoded.DecodeError):
            ranch.next_step(self.record,self.state)

    def test_pen_marker_requires_unique_border_and_visible_face(self):
        import cv2
        import numpy as np
        hsv=np.zeros((1358,720,3),dtype=np.uint8)
        def sign(x):
            hsv[610:689,x-11:x+113]=(17,145,135)
            hsv[627:680,x:x+101]=(31,70,252)
            # A few strokes break up the face without encoding a quantity.
            hsv[638:666,x+27:x+38]=(13,110,90)
            hsv[638:666,x+61:x+70]=(13,110,90)
        def read():
            return ranch.ranch_marker(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR))
        sign(365)
        self.assertEqual(read(),(415,653))
        sign(170)
        self.assertIsNone(read())
        hsv[:,:320]=0
        hsv[610:627]=0
        self.assertIsNone(read())

    def test_delayed_spinner_hidden_map_never_authorizes_input(self):
        import cv2
        import numpy as np
        from tools.configure_field_employee import loading
        frame=np.full((1358,720,3),115,dtype=np.uint8)
        self.assertFalse(loading(frame))
        for point in ((310,670),(410,670),(410,768),(310,768)):
            cv2.circle(frame,point,7,(250,250,250),-1)
        self.assertTrue(loading(frame))
        for tool in ('raise','feed','harvest'):
            self.assertFalse(ranch.ranch_control(frame,tool))

    def test_on_wechat_foreground_resumes_without_any_sleep(self):
        window=dict(hwnd=12,visible=True,minimized=False)
        with patch('tools.game_launcher.game_windows',return_value=[window]), \
                patch('tools.maa_frame_normalize._foreground_window',return_value=34), \
                patch('time.sleep') as wait:
            self.assertFalse(lion_wait.background(2**32))
            wait.assert_not_called()
