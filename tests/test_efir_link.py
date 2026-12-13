"""13.12: ссылка на эфиры Антона, Яны, Гульназ и Тани."""
import datetime as dt, unittest
from bot import efir_link as E
D=dt.date(2026,12,15)
def B(tr,times,names=True):
    ts=[dt.time(*map(int,t.split(':'))) for t in times]
    return E.Block(D,tr,ts,['x']*len(ts) if names else [],ts if names else [])
class EfirWindowsTests(unittest.TestCase):
    def test_three(self):
        bl=[B('АНТОН',['10:00','10:15','10:30','10:45']),B('ЯНА',['11:00','11:15','11:30','11:45']),B('ТАНЯ',['16:00']),B('ГУЛЬНАЗ',['17:00','17:15'])]
        w=E.windows(bl,D,('АНТОН','ЯНА','ГУЛЬНАЗ'),dt.timedelta(0),dt.timedelta(minutes=1))
        self.assertEqual([(p.strftime('%H:%M'),d.strftime('%H:%M')) for p,d in w],[('10:00','10:59'),('11:00','11:59'),('17:00','17:29')])
    def test_default(self):
        self.assertEqual(E.EFIR_TRAINERS,('АНТОН','ЯНА','ГУЛЬНАЗ','ТАНЯ'))

if __name__ == "__main__":
    unittest.main()
