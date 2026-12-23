import numpy as np
import pytest
import synthetic as syn
from nmr import process as P

Z = syn.spectrum(noise=0.002)
SIZE = Z.size
AT = lambda ppm: (syn.LEFT - ppm) / syn.WIDTH * SIZE        # noqa: E731


def turned(p0, p1, pivot):
    """位相が p0, p1 だけずれた測定。apply_phase(p0, p1) で元に戻る。"""
    z = Z * np.exp(-1j * np.deg2rad(P.phase_angles(SIZE, p0, p1, pivot)))
    return z.real, z.imag


@pytest.mark.parametrize("p0, p1", [(0, 0), (90, 0), (37, -80), (-150, 60)])
def test_phase_round_trip(p0, p1):
    pivot = AT(3.88)
    np.testing.assert_allclose(P.apply_phase(*turned(p0, p1, pivot), p0, p1, pivot), Z.real, atol=1e-9)


def test_moving_the_pivot_keeps_the_spectrum():
    real, imag = turned(20, 50, 1000)
    moved = P.move_pivot(20, 50, 1000, 25000, SIZE)
    np.testing.assert_allclose(P.apply_phase(real, imag, moved, 50, 25000), Z.real, atol=1e-9)


@pytest.mark.parametrize("p0, p1", [(0, 0), (40, -60), (-70, 90), (150, 30)])
def test_auto_phase(p0, p1):
    pivot = AT(3.88)
    a0, a1 = P.auto_phase(*turned(p0, p1, pivot), pivot)
    peaks = np.array([AT(p) for p, *_ in syn.LINES[1:6]])
    error = P.wrap_degrees(a0 - p0 + (a1 - p1) * (peaks - pivot) / SIZE)
    assert np.abs(error).max() < 2


def test_auto_phase_without_peaks():
    noise = np.random.default_rng(0).normal(size=(2, 4096))
    with pytest.raises(ValueError, match="ピーク"):
        P.auto_phase(noise[0], noise[1], 0)


def test_auto_baseline_removes_a_bend_and_keeps_peaks():
    u = P.scaled(SIZE, np.arange(SIZE))
    bend = 0.03 * Z.real.max() * (1 + 0.8 * u - 1.2 * u ** 2 + 0.5 * u ** 3)
    curve = P.polynomial(P.auto_baseline(Z.real + bend), SIZE)
    assert np.abs(curve - bend).max() < 10 * P.noise_level(Z.real)
    assert np.abs(P.polynomial(P.auto_baseline(Z.real), SIZE)).max() < 5 * P.noise_level(Z.real)


def test_curve_through_points():
    assert not P.curve_through([], 10).any()
    assert (P.curve_through([[3, 2.0]], 10) == 2).all()
    curve = P.curve_through([[80, 0.0], [20, 1.0], [50, 5.0], [50, 7.0]], 100)
    assert curve[20] == pytest.approx(1) and curve[50] == pytest.approx(6) and curve[80] == pytest.approx(0)
    assert curve[0] == pytest.approx(1) and curve.max() <= 6 + 1e-9     # 端は伸ばすだけ、行き過ぎない


def test_integrate_is_continuous_and_additive():
    y = np.random.default_rng(0).random(100)
    assert P.integrate(y, 10, 60) == pytest.approx(P.integrate(y, 10, 33.3) + P.integrate(y, 33.3, 60))
    assert P.integrate(y, 60, 10) == pytest.approx(P.integrate(y, 10, 60))
    assert P.integrate(y, 5, 5) == 0
    assert P.integrate(np.ones(50), -10, 100) == pytest.approx(49)


def test_running_integral_ends_at_one():
    index, part = P.running_integral(Z.real, AT(3.95), AT(3.80))
    assert part[-1] == pytest.approx(1) and abs(part[0]) < 0.01 and index.size <= 300
    assert P.running_integral(Z.real, 5.2, 5.4)[0].size == 2


def test_detect_peaks():
    found = P.detect_peaks(Z.real, 0.05 * Z.real.max())
    expected = [7.85, 7.83, 7.26, 6.95, 6.93, 3.88]
    assert [syn.LEFT - i * syn.WIDTH / SIZE for i in found] == pytest.approx(expected, abs=0.001)
    assert len(P.detect_peaks(Z.real, 0.05 * Z.real.max(), AT(7.0), AT(6.9))) == 2
    assert P.detect_peaks(Z.real, 1e9) == []
    assert P.detect_peaks(Z.real, 0, 5, 6) == []


def test_auto_ranges_group_and_do_not_overlap():
    peaks = P.detect_peaks(Z.real, 0.05 * Z.real.max())
    ranges = P.auto_ranges(Z.real, peaks, 0.04 / 16 * SIZE, 16, 130)
    assert len(ranges) == 4
    assert all(a[1] <= b[0] for a, b in zip(ranges, ranges[1:]))
    assert P.auto_ranges(Z.real, [], 1, 1, 1) == []
