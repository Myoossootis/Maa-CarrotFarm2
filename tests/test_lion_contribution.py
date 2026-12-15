import unittest
from unittest.mock import patch, Mock

from tools import run_lion_loop as loop, lion_task_ui as vision
from tools.maa_frame_normalize import BackgroundInputBlocked
from test_lion_loop import data


class ContributionRecovery(unittest.TestCase):
    def setUp(self):
        self.mock(loop.decoded, 'validate')
        self.state = data()
        self.ui = Mock()
        self.ui.read_period.return_value = self.state
        self.ui.board_visible.return_value = False
        self.read = self.mock(loop.decoded, 'snapshot', return_value=self.state)
        self.background = self.mock(loop.lion_wait, 'background')
        self.farm = self.mock('tools.enter_farm', 'farm_visible', return_value=True)
        self.mock(vision, 'LionUI', return_value=self.ui)

    def mock(self, obj, name, **kwargs):
        stub = patch(obj + '.' + name, **kwargs) if isinstance(obj, str) else patch.object(obj, name, **kwargs)
        self.addCleanup(stub.stop)
        return stub.start()

    def test_lost_page_returns_to_farm_once(self):
        self.ui.read_period.side_effect = [vision.ScorePageChanged(), self.state]
        self.assertIs(loop.refresh_on_board('unused'), self.state)
        self.assertEqual(self.ui.close.call_count, 2)
        self.assertEqual(self.read.call_count, 3)

    def test_foreground_wait_rechecks_identity(self):
        self.ui.read_period.side_effect = BackgroundInputBlocked()
        changed = data()
        changed['familyContext']['season'] += 1
        self.read.side_effect = [self.state, self.state, changed]
        with self.assertRaisesRegex(RuntimeError, '期数改变'):
            loop.refresh_on_board('unused')
        self.assertEqual(self.background.call_count, 2)
        self.ui.read_period.assert_called_once()

    def test_no_retry_unknown_or_uncertain(self):
        self.farm.return_value = False
        for error in (vision.ScorePageChanged(), RuntimeError('点击结果不明')):
            self.ui.read_period.reset_mock()
            self.ui.read_period.side_effect = error
            with self.assertRaises(type(error)):
                loop.refresh_on_board('unused')
            self.ui.read_period.assert_called_once()

    def test_repeated_loss_stops(self):
        self.ui.read_period.side_effect = vision.ScorePageChanged()
        with self.assertRaises(vision.ScorePageChanged):
            loop.refresh_on_board('unused')
        self.assertEqual(self.ui.read_period.call_count, 2)


class ScoreChecks(unittest.TestCase):
    def test_transient_title_read(self):
        ui = Mock()
        ui.board_visible.side_effect = [False, True]
        ui.text.return_value = '贡献'
        ui.task_board_visible.return_value = False
        with patch.object(vision.time, 'sleep'):
            vision.LionUI.require_score_page(ui)
        self.assertEqual(ui.board_visible.call_count, 2)
        ui.board_visible.side_effect = None
        ui.task_board_visible.return_value = True
        with patch.object(vision.time, 'sleep'), self.assertRaises(vision.ScorePageChanged):
            vision.LionUI.require_score_page(ui)


class LocalCounterTests(unittest.TestCase):
    def setUp(self):
        self.first = data()
        self.first.pop('lionCounterUi')
        self.first['capturedAt']='2026-01-01T00:00:00.000Z'
        from copy import deepcopy
        self.second=deepcopy(self.first)
        self.second['capturedAt']='2026-01-01T00:00:01.000Z'
        for p in [patch.object(loop.decoded,'validate'),patch.object(loop.time,'sleep')]:
            self.addCleanup(p.stop)
            p.start()
        self.identity=loop.campaign.counter_identity(self.first)

    def test_direct_without_navigation_or_fake_ui(self):
        with patch.object(loop.decoded,'snapshot',return_value=self.first), \
             patch.object(loop.task_runner,'counter_snapshot',side_effect=[self.first,self.second]), \
             patch.object(vision,'LionUI',side_effect=AssertionError('UI')):
            got=loop.refresh_period('unused')
        self.assertNotIn('lionCounterUi',got)
        self.assertEqual(got['lionCounterLocal']['value']['completed'],2)
        loop.campaign.require_ui_counter(got)
        got['family']['period']['points']+=1
        with self.assertRaises(loop.decoded.DecodeError):
            loop.campaign.require_ui_counter(got)

    def test_stale_pair_or_wrong_delta_does_not_authorize_input(self):
        with self.assertRaises(loop.CounterUnavailable):
            loop.local_counter(self.identity,read=Mock(return_value=self.first))
        with self.assertRaises(loop.CounterUnavailable):
            loop.local_counter(self.identity,read=Mock(side_effect=[self.first,self.second]*2),expected=(3,246))
        self.second['familyContext']['season']+=1
        with self.assertRaisesRegex(loop.decoded.DecodeError,'身份|期数'):
            loop.local_counter(self.identity,read=Mock(side_effect=[self.first,self.second]))

    def test_cold_cache_opens_once_then_requires_fresh_pair(self):
        with patch.object(loop.decoded,'snapshot',return_value=self.first), \
            patch.object(loop.task_runner,'counter_snapshot',side_effect=[dict(self.first,family={}),self.first,self.second]), \
            patch.object(loop,'refresh_on_board',return_value=self.first) as sync:
            self.assertIs(loop.refresh_period('unused'),self.second)
            sync.assert_called_once_with('unused')

    def test_missing_counter_report_can_never_authorize_input(self):
        with patch.object(loop.decoded, '_request_report', return_value=dict(family={'period':None})), \
                self.assertRaises(loop.decoded.FamilyNotLoaded):
            loop.task_runner.counter_snapshot()

    def test_cold_board_only_opens_before_selection_and_rereads_after_return(self):
        record = dict(identity=self.identity,seasonEndsUnix=2**32)
        entry = dict(acquisitionId='acq')
        ui=Mock()
        with patch.object(loop.task_runner,'full_snapshot',side_effect=[
                loop.decoded.FamilyNotLoaded(),self.first,self.second]) as full, \
                patch.object(loop.campaign,'acquisition_record',return_value=dict(actions=[])), \
                patch.object(loop.campaign,'round_folder',return_value=loop.campaign.ROOT), \
                patch.object(loop.lion_wait,'background'), \
                patch.object(loop.decoded,'snapshot',return_value=self.first), \
                patch.object(vision,'LionUI',return_value=ui), \
                patch('tools.enter_farm.farm_visible',return_value=True), \
                patch.object(loop.acquisition,'identity',return_value=self.identity):
            self.assertIs(loop.selection_snapshot(record, entry), self.second)
            self.assertEqual(full.call_count,3)
        ui.open_board.assert_called_once()
        ui.show_tasks.assert_called_once()
        ui.leave_board.assert_called_once()
        ui.close.assert_called_once()

    def test_cold_board_does_not_ignore_intent_or_other_identity(self):
        record = dict(identity=self.identity,seasonEndsUnix=2**32)
        entry = dict(acquisitionId='acq')
        self.second['familyContext']['season']+=1
        for pending, block in (([dict(status='intent')],'待核对'),([],'改变')):
            with patch.object(loop.task_runner,'full_snapshot',side_effect=loop.decoded.FamilyNotLoaded()), \
                    patch.object(loop.campaign,'acquisition_record',return_value=dict(actions=pending)), \
                    patch.object(loop.lion_wait,'background'), \
                    patch.object(loop.decoded,'snapshot',return_value=self.second), \
                    patch.object(vision,'LionUI',side_effect=AssertionError('UI')), \
                    self.assertRaisesRegex(loop.decoded.DecodeError,block):
                loop.selection_snapshot(record, entry)
