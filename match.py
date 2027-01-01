"""โอกาสชนะ/เสมอ/แพ้ จากฟอร์มทีม (โมเดล Poisson จากสกอร์ นัดใหม่มีน้ำหนักมากกว่า)"""
import math

HOME, AVG, DECAY, PRIOR = 1.12, 1.4, 0.9, 4


def ratings(results):
    """results = [(ลำดับเวลา, เหย้า, เยือน, ประตูเหย้า, ประตูเยือน)] -> {team: (รุก, รับ)}"""
    hist = {}
    for _, h, a, hg, ag in sorted(results, key=lambda r: r[0]):
        hist.setdefault(h, []).append((hg / HOME, ag * HOME))
        hist.setdefault(a, []).append((ag * HOME, hg / HOME))
    out = {}
    for t, rows in hist.items():
        w = [DECAY ** (len(rows) - 1 - i) for i in range(len(rows))]
        total = sum(w) + PRIOR
        out[t] = tuple((sum(x * r[k] for x, r in zip(w, rows)) + PRIOR * AVG) / total / AVG for k in (0, 1))
    return out


def probabilities(rating, home, away):
    """คืน (ชนะเหย้า, เสมอ, ชนะเยือน, ประตูคาดเหย้า, ประตูคาดเยือน)"""
    ha, hd = rating.get(home, (1.0, 1.0))
    aa, ad = rating.get(away, (1.0, 1.0))
    lh, la = AVG * ha * ad * HOME, AVG * aa * hd / HOME
    pois = lambda lam: [math.exp(-lam) * lam**k / math.factorial(k) for k in range(11)]
    ph, pa = pois(lh), pois(la)
    win = sum(ph[i] * pa[j] for i in range(11) for j in range(i))
    draw = sum(ph[i] * pa[i] for i in range(11))
    loss = sum(ph[i] * pa[j] for j in range(11) for i in range(j))
    s = win + draw + loss
    return win / s, draw / s, loss / s, lh, la
