"""Offline regression tests only. No solver, GPU, subprocess or benchmark is needed."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'app'))
from calibration import Control, ROOT
from ies_bridge import request
from ies_case import (EXAMPLES, check_control, observations, settings, template, prepare,
                      extract_drn, export_best)
from ies_report import analyse, comparison
from ies_run import main
from ies_worker import evaluate


def example(n):
    src = EXAMPLES / f'ies_drn_{n}'
    return dict(action='check', source=str(src / 'mfsim.nam'), pst=str(src / 'mine.pst'),
                exe='', settings=settings(12, 3, 61224, 4), persistent=False)


class TestIES(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        popen = patch('subprocess.Popen', side_effect=AssertionError('offline only'))
        popen.start()
        self.addCleanup(popen.stop)

    def test_file_check_short_and_full(self):
        for days, withheld in ((60, ['q60']), (10000, ['q9000', 'q10000'])):
            folder = self.root / str(days)
            folder.mkdir()
            (folder / 'request.json').write_text(json.dumps(example(days)))
            with patch('ies_run.run_case', side_effect=AssertionError('Unexpected solve')):
                self.assertEqual(main(folder), 0)
            self.assertEqual(json.loads((folder / 'state.json').read_text())['status'], 'checked')
            case = json.loads((folder / 'check/case.json').read_text())
            self.assertEqual([key for key, (_, w) in case['obs'].items() if not w], withheld)
            self.assertEqual(case['drn']['steps'], days)
            pst = Control(folder / 'check/pest/fit.pst')
            self.assertIn('ies_bridge.py', pst.command)
            self.assertEqual(pst.iterations, 3)
            self.assertEqual(pst.outputs, ['out0.dat'])
            self.assertNotIn('forward_cuda', sys.modules)

    def test_inputs_and_export(self):
        cfg = example(60)
        case = prepare(self.root / 'cpu', cfg, 'cpu')
        other = prepare(self.root / 'gpu', cfg, 'gpu')
        self.assertEqual(case['input_hash'], other['input_hash'])
        export_best(self.root / 'cpu', case, dict(parameters=dict(kmult=1.2, cdrain=.5)))
        dest = self.root / 'cpu/best_model'
        self.assertIn('FACTOR  1.2', (dest / 'mine.npf').read_text())
        self.assertEqual((dest / 'mine.drn').read_text().count(' 0.5\n'), 400)
        self.assertEqual((dest / 'mine.rcha').read_bytes(), Path(cfg['source']).with_name('mine.rcha').read_bytes())
        self.assertNotIn(' 0.5\n', Path(cfg['source']).with_name('mine.drn').read_text())
        self.assertFalse((dest / 'mine.hds').exists())

    def test_reject_scripts_external_templates_bad_settings(self):
        ctl = Control(example(60)['pst'])
        ctl.script = True
        with self.assertRaises(ValueError):
            check_control(ctl)
        with self.assertRaises(ValueError):
            template('ptf ~\n~ x ~ FILEOUT ../evil', '1 FILEOUT data', {'x': {}})
        with self.assertRaises(ValueError):
            settings(12, 3, 61224, 13)

    def test_extract_rejects_short_unbalanced_or_nan_series(self):
        spec = dict(times=[1, 2], steps=2)
        for end in ['', '2,7,1\n', '2,nan,0\n', '3,7,0\n']:
            (self.root / 'water.csv').write_text('time,DRN(DRN_0)_OUT,PERCENT_DIFFERENCE\n1,2,0\n'+end)
            with self.assertRaises(ValueError):
                extract_drn(self.root, self.root / 'sim.dat', spec)
            self.assertFalse((self.root / 'sim.dat').exists())

    def test_worker_discards_stale_results(self):
        work, pest = self.root / 'model', self.root / 'pest'
        work.mkdir()
        pest.mkdir()
        (work / 'water.csv').write_text('stale')
        (pest / 'in0.dat').write_text('new')
        (pest / 'out0.dat').write_text('stale')
        (self.root / 'linear.jsonl').write_text('old')
        case = dict(inputs=['mine.npf'], outputs=['sim.dat'], mode='cpu', drn=dict(times=[2], steps=2))
        def fake_solve(*args):
            self.assertFalse((work / 'water.csv').exists())
            self.assertFalse((pest / 'out0.dat').exists())
            self.assertFalse((self.root / 'linear.jsonl').exists())
            self.assertEqual((work / 'mine.npf').read_text(), 'new')
            (work / 'water.csv').write_text('time,DRN(DRN_0)_OUT,PERCENT_DIFFERENCE\n1,3,0\n2,7,0\n')
        def fake_verify(folder, manifest, info):
            info.update(balances={}, warnings=[])
        with patch('ies_worker.solve', fake_solve), patch('ies_worker.verify', fake_verify):
            evaluate(self.root, case, dict(outputs=['water.csv']), False)
        self.assertEqual((pest / 'out0.dat').read_text().strip(), '7')

    def test_bridge_requires_matching_response(self):
        marker = self.root / 'solve.request'
        stale = self.root / ('0'*32 + '.done')
        stale.touch()
        def acknowledge(_):
            token = marker.read_text()
            self.assertRegex(token, '^[0-9a-f]{32}$')
            marker.unlink()
            (self.root / (token + '.done')).touch()
        with patch('ies_bridge.time.sleep', side_effect=acknowledge) as poll:
            request(self.root)
            poll.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [stale])

    def test_stop_before_staging(self):
        (self.root / 'request.json').write_text(json.dumps(example(60)))
        (self.root / 'stop.request').touch()
        self.assertEqual(main(self.root), 2)
        self.assertEqual(json.loads((self.root / 'state.json').read_text())['status'], 'stopped')
        self.assertFalse((self.root / 'check').exists())

    def test_holdout_never_selects_best(self):
        case = dict(obs={'q1': (1, 1), 'q2': (9, 0)}, params={'x': dict(lo=0, hi=2, fixed=False)},
                    drn=dict(truth=dict(x=1)))
        (self.root / 'fit.phi.actual.csv').write_text('iteration,total_runs,mean\n0,3,1\n1,6,0.1\n')
        for i in (0, 1):
            (self.root / f'fit.{i}.par.csv').write_text('real_name,x\nbase,1\n0,0.9\n1,1.1\n')
            (self.root / f'fit.{i}.obs.csv').write_text(
                f'real_name,q1,q2\n0,{2-i},150\n1,1.2,9\nbase,1.3,0\n')
        result = analyse(self.root, case)
        self.assertEqual(result['best']['realization'], '0')
        self.assertEqual(result['best']['iteration'], 1)
        self.assertEqual(result['forecasts']['q2']['error'], 141)
        self.assertEqual(result['forecasts']['q2']['p50'], 79.5)
        self.assertAlmostEqual(result['parameter_check']['x']['error'], -.1)

    def test_different_prior_rejected_before_reporting(self):
        for mode, param in (('cpu', 1), ('gpu', 2)):
            folder = self.root / mode / 'pest'
            folder.mkdir(parents=True)
            (folder / 'fit.0.par.csv').write_text(f'real_name,x\n0,{param}\n')
        with self.assertRaisesRegex(ValueError, 'стартовые ансамбли'):
            comparison(self.root, dict(input_hash='a'), dict(input_hash='a'))
        self.assertFalse((self.root / 'comparison.json').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
