"""Folder allocation, launcher metadata and calibration history on Windows."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

if __name__ == '__main__' and '--app' in sys.argv:
    pos = sys.argv.index('--app')
    app = Path(sys.argv[pos+1]).resolve()
    del sys.argv[pos:pos+2]
else:
    app = Path(__file__).resolve().parents[1]/'app'
sys.path.insert(0, str(app))
import forward_gui
import particle_gui
import results
import run_folders


class FolderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.runs = self.root / 'runs'
        self.model = self.root / 'Участок [A]_7' / 'mfsim.nam'
        self.model.parent.mkdir()
        self.model.touch()
        self.day = datetime.now().strftime('%Y%m%d')
        self.prefix = self.day + '_Участок [A]_7_'

    def test_duplicate_and_gap(self):
        first = run_folders.new_run(self.runs, self.model)
        self.assertEqual(first.name, self.prefix+'1')
        (first/'keep').touch()
        for name in (self.prefix+'3', self.prefix+'4_backup', self.prefix+'zone_12',
                     self.prefix.lower()+'9', '20000101_Участок [A]_7_66'):
            (self.runs / name).mkdir()
        self.assertEqual(run_folders.new_run(self.runs,self.model,mode='gpu',forward=True).name,
                         self.prefix+'10_F_GPU')
        self.assertEqual(run_folders.new_run(self.runs,self.model,mode='cpu').name, self.prefix+'11_CPU')
        self.assertEqual(run_folders.new_run(self.runs,self.model,mode='check').name, self.prefix+'12')
        self.assertEqual(run_folders.new_run(self.runs,self.root/'B/mfsim.nam').name, self.day+'_B_1')
        self.assertTrue((first/'keep').is_file())

    def test_parallel(self):
        def launch(i):
            mode = 'gpu' if i%2 else 'cpu'
            return run_folders.new_run(self.runs, self.model, mode=mode, forward=True)
        with ThreadPoolExecutor(max_workers=8) as pool:
            paths = list(pool.map(launch, range(25)))
        self.assertEqual({p.name.rsplit('_F_',1)[0] for p in paths},{self.prefix+str(i) for i in range(1,26)})
        for i,p in enumerate(paths):
            self.assertTrue(p.name.endswith('_F_GPU' if i%2 else '_F_CPU'))
        self.assertTrue(all(p.is_dir() and p.parent == self.runs for p in paths))

    @patch('subprocess.Popen')
    def test_forward_and_tracking(self, proc):
        for i, mode in enumerate(('cpu', 'gpu', 'opencl'), 1):
            source = self.model if i == 1 else self.model.parent
            folder, _ = forward_gui.launch(str(source), str(self.runs), mode)
            suffix = '_F_CPU' if mode == 'cpu' else '_F_GPU'
            self.assertEqual(folder.name, self.prefix+str(i)+suffix)
            self.assertEqual(proc.call_args.kwargs['cwd'], folder)
            request = json.loads((folder/'request.json').read_text())
            self.assertEqual(request, {'mode':mode, 'source':str(self.model)})
        (folder/'result.json').write_text(json.dumps(request))
        (folder/'model').mkdir()
        seeds = self.root/'seeds.csv'
        seeds.touch()
        tracking, _ = particle_gui.launch(folder/'model', seeds, str(self.root/'track'), 'gpu', .25)
        self.assertEqual(tracking.name, self.prefix+'1_GPU')

    @unittest.skipUnless((app/'ies_run.py').is_file(), 'IES is in PEST_GPU')
    @patch('subprocess.Popen')
    def test_ies(self, proc):
        import ies_run
        pst = self.root/'fit.pst'
        pst.touch()
        cfg = dict(action='compare', source=str(self.model), pst=str(pst), exe='')
        for count,(action,suffix) in enumerate([('compare','_CPU_GPU'),('cpu','_CPU'),
                                                ('gpu','_GPU'),('check','')],1):
            cfg['action'] = action
            path, _ = ies_run.launch(cfg, str(self.runs))
            self.assertEqual(path.name, self.prefix+str(count)+suffix)
            self.assertEqual(proc.call_args.kwargs['cwd'], path)

    def test_history_order_and_old_names(self):
        history = self.root/'out'
        history.mkdir()
        old = self.runs/'20201224_125700_04etbrf1'
        old.mkdir(parents=True)
        early = run_folders.new_run(self.runs,self.root/'Z/mfsim.nam')
        late = run_folders.new_run(self.runs,self.root/'A/mfsim.nam',mode='gpu')
        for i, folder in enumerate((old, early, late)):
            config = folder/'settings.json'
            config.write_text(json.dumps(dict(pst='file.pst',agents=4,slots=2)))
            timestamp = datetime(2026,12,25,12,i).timestamp()
            os.utime(config, (timestamp,timestamp))
            (folder/'result.json').write_text(json.dumps(dict(seconds=5,cuda_runs=3)))
        with patch.object(results, 'ROOT', self.root), patch.object(results, 'OUT', history):
            rows = results.collect()
            self.assertEqual(rows, results.collect())
        self.assertEqual([r[8] for r in rows], [old.name,early.name,late.name])
        self.assertEqual(rows[0][0], '2020-12-24T12:57:00')
        self.assertEqual(rows[2][0], '2026-12-25T12:02:00')


if __name__ == '__main__':
    unittest.main()
