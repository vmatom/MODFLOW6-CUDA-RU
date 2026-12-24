"""Generate both optional IES models with FloPy 3.9.5. No solver required."""
import json
from pathlib import Path
from make_transient import build as make_model

OUT = Path(__file__).resolve().parents[1] / 'examples'
# Synthetic discharge from the stock 6.8.2 CPU control, m3/day.
DISCHARGE = {1: 812.0087678949428, 3: 774.3543448400137, 7: 735.307621729741, 14: 707.9126746459431, 21: 694.9244332711277, 30: 678.8527800338361, 45: 660.0145904659837, 60: 647.8285243029874, 100: 622.3881227911506, 180: 590.9912851489305, 365: 530.9026930366105, 730: 520.6575626177088, 1000: 532.3208564395397, 1500: 533.3316516495851, 2000: 565.8922808292878, 3000: 550.8574115364655, 4000: 531.5229308588256, 5000: 550.070156090172, 6000: 551.3014091798824, 7000: 532.7632687326849, 8000: 533.4658674667836, 9000: 556.3931945875078, 10000: 560.0245824708273}
CASES = {60: [1, 3, 7, 14, 21, 30, 45, 60],
         10000: [1, 3, 7, 14, 30, 60, 100, 180, 365, 730, 1000, 1500,
                 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000]}


def build(n, days):
    dest = make_model(OUT / f'ies_drn_{n}', n)
    truth = {day: DISCHARGE[day] for day in days}
    for name, old, new, count in [
        ('mine.npf', 'FACTOR  1.0', 'FACTOR  ~       kmult        ~', 1),
        ('mine.drn', '1.00000000E+00', '~       cdrain       ~', 400),
    ]:
        content = (dest / name).read_text()
        assert content.count(old) == count
        (dest / (name + '.tpl')).write_text('ptf ~\n' + content.replace(old, new))
    (dest / 'sim.ins').write_text('pif ~\n' + ''.join(f'l1 !q{day}!\n' for day in days))
    holdout = 45 if n == 60 else 8000
    obs = '\n'.join(f'q{day} {q:.16g} {0 if day > holdout else 0.2} drn' for day, q in truth.items())
    (dest / 'ies_drn.json').write_text(json.dumps(dict(
        times=days, steps=n, source='stock-mf6-6.8.2', truth=dict(kmult=1, cdrain=1)), indent=2))
    (dest / 'mine.pst').write_text(f"""pcf
* control data
restart estimation
2 {len(days)} 1 0 1
2 1 single point 1
20.0 -3.0 0.3 0.01 -7
10.0 10.0 0.001
0.1
3 0.01 3 3 0.01 3
0 0 0
* singular value decomposition
1
10000000 1.0E-06
1
* parameter groups
pargp relative 0.01 0.0 switch 2.0 parabolic
* parameter data
cdrain log factor 0.75 0.4 2.0 pargp 1.0 0.0 1
kmult log factor 0.70 0.3 3.0 pargp 1.0 0.0 1
* observation groups
drn
* observation data
{obs}
* model command line
mf6.exe
* model input/output
mine.npf.tpl mine.npf
mine.drn.tpl mine.drn
sim.ins sim.dat
++ies_num_reals(12)
++ies_subset_size(4)
++ies_lambda_mults(1.0)
++ies_save_binary(False)
++ies_include_base(True)
++random_seed(61224)
""")


if __name__ == '__main__':
    for steps, times in CASES.items():
        if not (OUT / f'ies_drn_{steps}').exists():
            build(steps, times)
