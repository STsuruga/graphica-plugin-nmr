"""位相・ベースラインの補正と、積分・ピーク検出の計算。Qt にも本体にも依存しない。

位置はすべて点の番号(0 = いちばん大きい ppm。小数も可)で扱う。化学シフトの校正は軸をずらすだけなので、
番号で持っておけば、積分の範囲もピークも一緒に動く。
"""
import numpy as np
from scipy.optimize import minimize
from scipy.signal import find_peaks, hilbert, peak_prominences, peak_widths

AUTO_BASELINE_DEGREE = 5     # TopSpin の abs の既定(ABSG)と同じ


# ---------------------------------------------------------------- 位相
def imaginary_from_real(real):
    """1i が無いときの虚部。TopSpin の 1i と同じ符号。"""
    return -np.imag(hilbert(real))


def phase_angles(size, p0, p1, pivot):
    """各点の位相(度)。基準の点 pivot で p0、全幅で p1 だけ変わる。"""
    return p0 + p1 * (np.arange(size) - pivot) / size


def apply_phase(real, imag, p0, p1, pivot):
    if p0 == 0 and p1 == 0:
        return real.copy()
    if p1 == 0:
        angle = np.deg2rad(p0)
        return real * np.cos(angle) - imag * np.sin(angle)
    angles = np.deg2rad(phase_angles(real.size, p0, p1, pivot))
    return real * np.cos(angles) - imag * np.sin(angles)


def move_pivot(p0, p1, old, new, size):
    """基準の点を変えても、スペクトルが変わらないような p0。"""
    return p0 + p1 * (new - old) / size


def wrap_degrees(angle):
    return (np.asarray(angle) + 180.0) % 360.0 - 180.0


def auto_phase(real, imag, pivot):
    """自動の位相補正。(p0, p1) を返す。

    吸収と分散の混ざったピークを、その中心について対称な幅で足すと、分散の分は消えて位相だけが残る。
    強いピークごとにこの位相を求め、位置に対する直線を当てはめてから、ピークの裾が最も小さくなる所まで詰める。
    """
    z = real + 1j * imag
    size = z.size
    magnitude = np.abs(z)
    noise = noise_level(real)
    floor = max(magnitude.max() * 0.01, noise * 12)
    peaks, _ = find_peaks(magnitude, height=floor, prominence=floor * 0.5)
    if not peaks.size:
        raise ValueError("位相を合わせられる強さのピークがありません。")
    groups = _groups(peaks, gap=size * 0.004)
    centers, angles, weights = [], [], []
    for lo, hi in groups:
        members = peaks[(peaks >= lo) & (peaks <= hi)]
        heights = magnitude[members]
        width = float(np.median(peak_widths(magnitude, members, rel_height=0.5)[0]))
        center = float((magnitude[lo:hi + 1] ** 2 @ np.arange(lo, hi + 1)) / (magnitude[lo:hi + 1] ** 2).sum())
        half = max((hi - lo) / 2 + 4 * width, 6.0)
        a, b = int(round(center - half)), int(round(center + half))
        if a < 0 or b >= size:
            continue
        edge = max(3, int(width))
        window = z[a:b + 1]
        base = 0.5 * (np.median(z[max(0, a - 6 * edge):a + 1].real) + np.median(z[b:b + 6 * edge].real))
        total = window.sum() - base * window.size
        centers.append(center)
        angles.append(np.degrees(np.angle(total)))
        weights.append(np.sqrt(heights.sum()))
    if not centers:
        raise ValueError("位相を合わせられるピークがありません。")
    centers, angles, weights = map(np.array, (centers, angles, weights))
    p0, p1 = _fit_phase(centers / size, -angles, weights)
    p0, p1 = _refine_phase(z, magnitude, peaks, noise, p0, p1)
    p0 += p1 * pivot / size
    return float(wrap_degrees(p0)), float(p1)


def _refine_phase(z, magnitude, peaks, noise, p0, p1):
    """分散が残ると裾が広がり、片側が負になる。ピークの周りで √|y| の和と負の部分を小さくする。

    実データ17件で、エントロピー・絶対値の和・負の部分だけの評価より、人が合わせた位相に近かった(中央値 0.7°)。
    """
    size = z.size
    near = np.zeros(size, dtype=bool)
    for p, width in zip(peaks, peak_widths(magnitude, peaks, rel_height=0.5)[0]):
        near[max(0, int(p - 25 * width)):int(p + 25 * width) + 1] = True
    index = np.flatnonzero(near)
    if index.size > 40000:
        index = index[::index.size // 20000]
    top = magnitude.max()
    values, t, floor = z[index] / top, index / size, noise / top

    def cost(v):
        y = (values * np.exp(1j * np.deg2rad(v[0] + v[1] * t))).real
        return np.sqrt(np.abs(y) + floor).sum() + 2 * np.sqrt(np.maximum(-y - 2 * floor, 0)).sum()

    start = [(p0, p1), (p0 + 8, p1), (p0, p1 + 15)]
    return minimize(cost, (p0, p1), method="Nelder-Mead",
                    options={"initial_simplex": start, "xatol": 0.05, "fatol": 1e-9, "maxiter": 200}).x


def _groups(peaks, gap):
    """近いピークを1つのまとまりにする(多重線は全体で対称になる)。"""
    out = []
    for p in peaks:
        if out and p - out[-1][1] <= gap:
            out[-1][1] = p
        else:
            out.append([p, p])
    return [(int(a), int(b)) for a, b in out]


def _fit_phase(t, angles, weights):
    """角度(360°の折り返しあり)に p0 + p1·t を当てはめる。離れた位置のピークが少ないと p1 は決まらないので、
    0 に寄せる項を足す。"""
    best = None
    for slope in np.arange(-200.0, 201.0, 4.0):
        rest = np.exp(1j * np.deg2rad(angles - slope * t))
        mean = np.angle((weights * rest).sum())
        error = np.abs(wrap_degrees(np.degrees(np.angle(rest)) - np.degrees(mean)))
        cost = (weights * np.minimum(error, 25.0)).sum() / weights.sum() + 0.004 * abs(slope)
        if best is None or cost < best[0]:
            best = (cost, np.degrees(mean), slope)
    _, p0, p1 = best
    for _ in range(8):       # 外れたピーク(溶媒や重なり)の重みを下げながら、最小二乗で詰める
        error = wrap_degrees(angles - p0 - p1 * t)
        w = weights / np.maximum(np.abs(error), 2.0)
        a = np.array([[w.sum(), (w * t).sum()], [(w * t).sum(), (w * t * t).sum() + 0.002 * w.sum()]])
        b = np.array([(w * error).sum(), (w * t * error).sum() - 0.002 * w.sum() * p1])
        d0, d1 = np.linalg.solve(a, b)
        p0, p1 = p0 + d0, p1 + d1
    return p0, p1


# ---------------------------------------------------------------- ベースライン
def noise_level(y):
    """雑音の標準偏差。隣との差の中央値から求めるので、ピークとゆるい傾きには影響されない。"""
    d = np.abs(np.diff(y, n=2))
    return float(np.median(d) / 0.6745 / np.sqrt(6)) or float(np.abs(y).max() * 1e-9)


def scaled(size, index):
    """点の番号を -1〜1 にする(多項式の横の値)。"""
    return 2.0 * np.asarray(index, dtype=float) / size - 1.0


def polynomial(coefficients, size, index=None):
    """係数(定数項から)の多項式。A + Bu + Cu² + …"""
    index = np.arange(size) if index is None else index
    return np.polynomial.polynomial.polyval(scaled(size, index), coefficients)


def auto_baseline(y, degree=AUTO_BASELINE_DEGREE):
    """ピークの無い所を通る多項式の係数。

    細かい区間の中央値(細いピークは消える)に、上へ外れた区間の影響を頭打ちにした当てはめを繰り返す。
    頭打ちの高さを少しずつ下げるので、ベースラインの歪みがピークほど大きくても、小さくても合う。
    """
    size = y.size
    count = min(1024, size // 16)
    width = size // count
    middle = np.median(y[:count * width].reshape(count, width), axis=1)
    design = np.polynomial.polynomial.polyvander(scaled(size, (np.arange(count) + 0.5) * width), degree)
    solve = np.linalg.pinv(design)
    # 中央値の雑音。区間の中の雑音は隣どうし似ているので、区間どうしの差から見積もる
    noise = max(np.median(np.abs(np.diff(middle, n=2))) / 0.6745 / np.sqrt(6), noise_level(y) * 0.05)
    limit = max(np.ptp(middle), 3 * noise)
    fit = design @ (solve @ middle)
    while True:
        for _ in range(60):
            target = np.where(np.abs(middle - fit) > limit, fit, middle)     # 外れた区間は今の線の上にあるとみなす
            new = design @ (solve @ target)
            done = np.abs(new - fit).max() < 0.02 * limit
            fit = new
            if done:
                break
        if limit <= 3 * noise:
            break
        limit = max(limit * 0.6, 3 * noise)
    use = np.abs(middle - fit) <= 3 * noise
    if use.sum() < max(4 * degree, count // 10):
        return solve @ fit
    return np.linalg.lstsq(design[use], middle[use], rcond=None)[0]


def curve_through(points, size):
    """置いた点を結ぶなめらかな線(行き過ぎない)。両端は最後の点の高さのまま伸ばす。"""
    if not points:
        return np.zeros(size)
    merged = {}
    for x, v in points:
        merged.setdefault(float(x), []).append(float(v))
    xs = np.array(sorted(merged))
    ys = np.array([np.mean(merged[x]) for x in xs])
    if xs.size == 1:
        return np.full(size, ys[0])
    from scipy.interpolate import PchipInterpolator
    grid = np.clip(np.arange(size, dtype=float), xs[0], xs[-1])
    return PchipInterpolator(xs, ys)(grid)


# ---------------------------------------------------------------- 積分
def integrate(y, a, b):
    """点 a〜b の和。端の点は、かかっている割合だけ足す(端を動かしたときに値が飛ばない)。"""
    a, b = max(min(a, b), 0.0), min(max(a, b), y.size - 1.0)
    if b <= a:
        return 0.0
    total = np.concatenate([[0.0], np.cumsum(y[int(a):int(b) + 2])])
    offset = int(a)

    def upto(x):
        x -= offset
        i = min(int(x), total.size - 2)
        return total[i] + (total[i + 1] - total[i]) * (x - i)
    return float(upto(b) - upto(a))


def running_integral(y, a, b, points=300):
    """積分曲線。(点の番号, 0〜1 に直した途中までの和)。"""
    a, b = max(min(a, b), 0.0), min(max(a, b), y.size - 1.0)
    lo, hi = int(np.ceil(a)), int(np.floor(b))
    if hi - lo < 2:
        return np.array([a, b]), np.array([0.0, 1.0])
    total = np.cumsum(y[lo:hi + 1])
    end = total[-1] if total[-1] != 0 else 1.0
    index = np.unique(np.linspace(0, hi - lo, min(points, hi - lo + 1)).astype(int))
    return lo + index.astype(float), total[index] / end


def auto_ranges(y, peaks, gap, margin, longest):
    """ピークの周りの積分範囲。gap より近いピークは1つの範囲にし、裾がピークの 1% に下がるところまで広げる。"""
    peaks = np.sort(np.round(np.asarray(peaks, dtype=float)).astype(int))
    if not peaks.size:
        return []
    noise = noise_level(y)
    smooth = np.convolve(y, np.ones(5) / 5, mode="same")
    ranges = []
    for lo, hi in _groups(peaks, gap):
        level = max(0.01 * y[lo:hi + 1].max(), 3 * noise)
        ranges.append([_edge(smooth, lo, -1, level, margin, longest), _edge(smooth, hi, 1, level, margin, longest)])
    for left, right in zip(ranges, ranges[1:]):      # 隣とぶつかったら間のいちばん低い点で分ける
        if left[1] >= right[0]:
            lo, hi = sorted((right[0], left[1]))
            cut = lo + int(np.argmin(smooth[lo:hi + 1]))
            left[1], right[0] = cut, cut
    return [(float(a), float(b)) for a, b in ranges if b > a]


def _edge(y, start, step, level, margin, longest):
    i = start
    limit = start + step * int(longest)
    while 0 < i < y.size - 1 and i != limit and y[i] > level:
        i += step
    return int(np.clip(i + step * int(margin), 0, y.size - 1))


# ---------------------------------------------------------------- ピーク
def detect_peaks(y, threshold, a=0, b=None, min_distance=1):
    """a〜b にある、threshold より高いピークの位置(頂点を放物線で補間した番号)。"""
    b = y.size - 1 if b is None else b
    lo, hi = max(int(np.floor(min(a, b))), 0), min(int(np.ceil(max(a, b))), y.size - 1)
    if hi - lo < 2:
        return []
    noise = noise_level(y)
    found, _ = find_peaks(y[lo:hi + 1], height=threshold, distance=max(1, int(min_distance)))
    if not found.size:
        return []
    found = found + lo
    # 肩に乗った雑音の山を外す。多重線の谷は深いので残る
    prominence = peak_prominences(y, found, wlen=min(y.size, 4001))[0]
    keep = prominence > np.maximum(5 * noise, 0.03 * y[found])
    return [parabolic_top(y, int(i)) for i in found[keep]]


def parabolic_top(y, i):
    if not 0 < i < y.size - 1:
        return float(i)
    left, top, right = y[i - 1], y[i], y[i + 1]
    curve = left - 2 * top + right
    return float(i) if curve >= 0 else float(i + np.clip(0.5 * (left - right) / curve, -0.5, 0.5))


def nearest_top(y, index, reach):
    """クリックした位置の近くでいちばん高い点。"""
    lo, hi = max(int(index - reach), 0), min(int(index + reach) + 1, y.size)
    if hi <= lo:
        return float(np.clip(index, 0, y.size - 1))
    return parabolic_top(y, lo + int(np.argmax(y[lo:hi])))
