"""Regression tests for named ending lines in FloPy OBS files."""
from pathlib import Path
import sys, tempfile, unittest

if __name__ == '__main__' and '--app' in sys.argv:
    pos = sys.argv.index('--app')
    app = Path(sys.argv[pos+1]).resolve()
    del sys.argv[pos:pos+2]
else:
    app = Path(__file__).resolve().parents[1]/'app'
sys.path.insert(0,str(app))
from forward_inputs import stage


class TestObsStaging(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base=Path(t.name)
        self.src=self.base/'simulation'
        self.src.mkdir()
        self.write('mfsim.nam',
                   'BEGIN TIMING\n TDIS6 time.tdis\nEND TIMING\n'
                   'BEGIN MODELS\n GWF6 model.nam model\nEND MODELS\n'
                   'BEGIN SOLUTIONGROUP 1\n IMS6 model.ims model\nEND SOLUTIONGROUP 1\n')
        self.write('model.nam','BEGIN PACKAGES\n DISV6 grid.disv\n OBS6 heads.obs\n'
                   ' DRN6 springs.drn\n OC6 flow.oc\nEND PACKAGES\n')
        for file in ('grid.disv','time.tdis','model.ims','springs.obs','heads.obs'):
            self.write(file,'')
        self.write('flow.oc','BEGIN OPTIONS\n HEAD FILEOUT h.bin\nEND OPTIONS\n')
        self.write('springs.drn','BEGIN OPTIONS\n OBS6 FILEIN springs.obs\nEND OPTIONS\n')

    def write(self,name,contents):
        (self.src/name).write_text(contents,encoding='utf-8')

    def prepare(self,mode='gpu'):
        return stage(self.src,self.base/('copy_'+mode),mode,lambda:None)

    def test_standalone_and_package_obs(self):
        self.write('heads.obs',"BEGIN continuous FILEOUT 'ab heads.csv'\n"
                   " OPEN/CLOSE 'well list.txt'\nEND continuous FILEOUT 'ab heads.csv' # FloPy\n")
        self.write('well list.txt','A HEAD 1 1\n')
        self.write('springs.obs','BEGIN CONTINUOUS FILEOUT drain.csv\nEND CONTINUOUS FILEOUT drain.csv\n'
                   'BEGIN CONTINUOUS FILEOUT other.csv\nEND CONTINUOUS\n'
                   'BEGIN CONTINUOUS FILEOUT binary.bin (BINARY)\nEND CONTINUOUS FILEOUT binary.bin (BINARY)\n')
        for mode in ('cpu','gpu','export'):
            m=self.prepare(mode)
            self.assertIn('well list.txt',m['inputs'])
            for filename in ('ab heads.csv','drain.csv','other.csv','binary.bin'):
                self.assertEqual(m['outputs'].count(filename),1)
            for filename in ('heads.obs','springs.obs'):
                self.assertEqual((self.base/('copy_'+mode)/filename).read_bytes(),(self.src/filename).read_bytes())

    def test_two_blocks_cannot_write_same_file(self):
        self.write('heads.obs','BEGIN CONTINUOUS FILEOUT a.csv\nEND CONTINUOUS FILEOUT a.csv\n'*2)
        with self.assertRaisesRegex(ValueError,'Одинаковые'):
            self.prepare()

    def test_two_packages_cannot_share_output(self):
        obs='BEGIN CONTINUOUS FILEOUT a.csv\nEND CONTINUOUS FILEOUT a.csv\n'
        self.write('heads.obs',obs)
        self.write('springs.obs',obs)
        with self.assertRaisesRegex(ValueError,'Одинаковые'):
            self.prepare()

    def test_oc_conflict(self):
        self.write('heads.obs','BEGIN CONTINUOUS FILEOUT h.bin\nEND CONTINUOUS FILEOUT h.bin\n')
        with self.assertRaisesRegex(ValueError,'Одинаковые'):
            self.prepare()

    def test_wrong_label_or_second_end(self):
        for i,end in enumerate(('END CONTINUOUS FILEOUT b.csv','END CONTINUOUS\nEND CONTINUOUS FILEOUT a.csv',
                                'END CONTINUOUS FILEOUT a.csv FILEOUT b.csv')):
            self.write('heads.obs','BEGIN CONTINUOUS FILEOUT a.csv\n'+end+'\n')
            with self.assertRaisesRegex(ValueError,'Несовпадение'):
                self.prepare(('cpu','gpu','export')[i])

    def test_output_cannot_overwrite_input(self):
        self.write('heads.obs','BEGIN CONTINUOUS FILEOUT grid.disv\nEND CONTINUOUS FILEOUT grid.disv\n')
        with self.assertRaisesRegex(ValueError,'перезапишет'):
            self.prepare()

    def test_external_path_in_end(self):
        self.write('heads.obs','BEGIN CONTINUOUS FILEOUT a.csv\nEND CONTINUOUS FILEOUT ../a.csv\n')
        with self.assertRaisesRegex(ValueError,'Внешняя'):
            self.prepare()


if __name__=='__main__':
    unittest.main()
