"""Clean open-source unit test suite for orca-company (zero private data or external volume dependencies)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
sys.path.insert(0, str(ROOT / 'orca-v4'))

import breaker
import cli
import evidence
import governance
import smart


class CoreTests(unittest.TestCase):
    def test_risk_classification_and_dispatch_modes(self):
        c1 = smart.classify('整理下列会议要点，输出一句中文摘要。')
        self.assertEqual(c1['dispatch_mode'], 'inline')
        self.assertFalse(c1['dual'])

        c2 = smart.classify('讨论下季度企业数据分析方案和用户分层设计，输出对比评估。')
        self.assertEqual(c2['dispatch_mode'], 'new_chat')

        c3 = smart.classify(
            '修复前端样式与权限隔离、身份认证、协议架构问题。禁止接入生产、真实客户数据、外发、付费和部署。不得传递密钥、口令、令牌。' + '补充说明' * 400,
            stage='DEV',
        )
        self.assertEqual(c3['level'], 'standard')
        self.assertEqual(c3['dispatch_mode'], 'worker')
        self.assertFalse(c3['dual'])

        c4 = smart.classify('申请预算', stage='ADS', flags={'touches_money': True, 'difficulty': 'standard'})
        self.assertEqual(c4['level'], 'critical')
        self.assertTrue(c4['dual'])

    def test_zero_token_evidence_preflight(self):
        missing = evidence.check_evidence_pack(json.dumps({'commit': 'bad', 'exit_code': 1, 'actual': 'ok'}))
        self.assertGreaterEqual(len(missing), 2)
        ok = evidence.check_evidence_pack(json.dumps({'commit': 'a1b2c3d4e5f6', 'exit_code': 0, 'actual': '12 passed'}))
        self.assertEqual(ok, [])

    def test_dual_gate_budget_and_scope_expansion(self):
        self.assertEqual(governance.tier('调整产品交互方案并推送到开发分支', 'D1'), 'L2')
        self.assertEqual(governance.tier('申请新增广告投放预算 500 元', 'D1'), 'L4')
        blocked = governance.check_scope_expansion('GOAL-1', ['ALPHA'], ['ALPHA', 'BETA'])
        self.assertTrue(blocked['blocked'])
        self.assertEqual(blocked['added'], ['BETA'])
        allowed = governance.check_scope_expansion('GOAL-1', ['ALPHA', 'BETA'], ['ALPHA'])
        self.assertFalse(allowed['blocked'])

    def test_breaker_and_status_guard(self):
        with self.assertRaises(ValueError):
            breaker.guard_status_transition('waiting', 'waiting')
        tripped = breaker.check_task_breaker('DEMO-1', rework_rounds=3, events=35, tokens=1000, idle_hours=0.5, apply=False)
        self.assertTrue(tripped['tripped'])
        self.assertEqual(len(tripped['reasons']), 2)

        with tempfile.TemporaryDirectory() as tmp:
            import api as a
            old_rt = a.runtime
            a.runtime = lambda: Path(tmp)
            try:
                breaker.pause_task('DEMO-RESET', items=[99], bots=['Alpha-Dev'], reason='breaker:event_limit')
                self.assertIsNotNone(breaker.is_task_paused(item=99))
                res = breaker.resume_task('DEMO-RESET')
                self.assertTrue(res['resumed'])
                self.assertIsNone(breaker.is_task_paused(item=99))
                self.assertTrue(bool(breaker.resumed_at(task_key='DEMO-RESET')))
                self.assertTrue(bool(breaker.resumed_at(item=99)))
            finally:
                a.runtime = old_rt

        short_ext = breaker.externalize_comment('UNKNOWN', 'K-1', 1, '简短结论', limit=500)
        self.assertFalse(short_ext['externalized'])
        long_ext = breaker.externalize_comment('UNKNOWN', 'K-1', 1, '长证据' * 300, limit=500)
        self.assertTrue(long_ext['externalized'])
        self.assertLessEqual(len(long_ext['comment']), 520)

    def test_qa_domain_words_and_single_review_checked(self):
        qa_task = smart.classify('复验权限隔离、身份认证、架构和数据隔离边界', stage='QA')
        self.assertNotEqual(qa_task['level'], 'critical')
        self.assertFalse(qa_task['dual'])

        import automation
        ev_single = {
            'purpose': 'review',
            'dual': False,
            'status': '评审通过',
            'digest': 'abc',
            'results': [{'call': 'c1', 'output': 'o1', 'ok': True, 'verdict': 'pass', 'input': 'abc'}],
        }
        self.assertTrue(automation.checked(ev_single))
        ev_bad = dict(ev_single, dual=True)
        self.assertFalse(automation.checked(ev_bad))

    def test_strategy_active_goal_dedup(self):
        import api as a
        import strategy
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            old_rt, old_save, old_load = a.runtime, strategy.save, strategy.load
            state = {'schema': '5.3', 'goals': []}
            a.runtime = lambda: tmp_path
            strategy.load = lambda: json.loads(json.dumps(state))
            def _save(d):
                state.clear()
                state.update(d)
            strategy.save = _save
            proj_codes = list(a.PROJECTS)[:2]
            try:
                g1 = strategy.create('GOAL-2026Q4-901', '战役一', '目标一', proj_codes, proj_codes[0])
                self.assertEqual(g1['key'], 'GOAL-2026Q4-901')
                with self.assertRaises(ValueError):
                    strategy.create('GOAL-2026Q4-902', '重复战役', '目标二', proj_codes, proj_codes[0])
                g2 = strategy.create('GOAL-2026Q4-902', '独立新战役', '目标二', proj_codes, proj_codes[0], force_new=True)
                self.assertEqual(g2['key'], 'GOAL-2026Q4-902')
            finally:
                a.runtime, strategy.save, strategy.load = old_rt, old_save, old_load

    def test_init_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = cli.run_init(tmp)
            self.assertTrue(res['ok'])
            self.assertTrue(Path(res['config']).is_file())


if __name__ == '__main__':
    unittest.main()
