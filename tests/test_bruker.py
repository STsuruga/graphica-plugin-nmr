import numpy as np
import pytest
import synthetic as syn
from nmr import bruker


def test_finds_every_level(tmp_path):
    folder = syn.write(tmp_path)
    syn.write(tmp_path, expno="9")
    syn.write(tmp_path, name="other")
    proc = str(folder / "10" / "pdata" / "1")
    for start in (folder / "10", folder / "10" / "pdata", folder / "10" / "pdata" / "1"):
        assert bruker.find_spectra(str(start)) == [proc]
    # 実験番号は数の順(9 が 10 より先)
    assert bruker.find_spectra(str(folder)) == [str(folder / n / "pdata" / "1") for n in ("9", "10")]
    assert len(bruker.find_spectra(str(tmp_path))) == 3


def test_reads_values_axis_and_scale(tmp_path):
    z = syn.spectrum() * 1e6
    raw = bruker.read_spectrum(bruker.find_spectra(str(syn.write(tmp_path, z)))[0])
    assert (raw.name, raw.expno, raw.procno, raw.nucleus, raw.solvent) == ("sample", "10", "1", "1H", "CDCl3")
    assert raw.title == "題名\n2行目"
    assert not raw.imag_estimated
    np.testing.assert_allclose(raw.real, z.real, atol=0.04)     # NC_proc を戻した値(丸めは 2^-4 の半分)
    np.testing.assert_allclose(raw.imag, z.imag, atol=0.04)
    assert raw.left_ppm - np.argmax(raw.real) * raw.step_ppm == pytest.approx(3.88, abs=raw.step_ppm)


@pytest.mark.parametrize("dtype", [">i4", "<f8"])
def test_other_number_formats(tmp_path, dtype):
    z = syn.spectrum() * 1e6
    raw = bruker.read_spectrum(bruker.find_spectra(str(syn.write(tmp_path, z, dtype=dtype)))[0])
    np.testing.assert_allclose(raw.real, z.real, atol=0.04)


def test_missing_imaginary_is_computed_with_the_same_sign(tmp_path):
    z = syn.spectrum() * 1e6
    raw = bruker.read_spectrum(bruker.find_spectra(str(syn.write(tmp_path, z, imaginary=False)))[0])
    assert raw.imag_estimated
    assert np.corrcoef(raw.imag, z.imag)[0, 1] > 0.99


def test_integrals_and_peaks(tmp_path):
    folder = syn.write(tmp_path, intrng=[(7.9, 7.8), (3.95, 3.80), (2.0, 1.9)], values=[2.0123, 3.0],
                       peaks=[3.88, 7.85, 3.88])
    raw = bruker.read_spectrum(bruker.find_spectra(str(folder))[0])
    assert raw.integrals == [(7.9, 7.8, 2.0123), (3.95, 3.80, 3.0), (2.0, 1.9, None)]
    assert raw.peaks == [7.85, 3.88]


def test_broken_extras_do_not_stop_reading(tmp_path):
    folder = syn.write(tmp_path)
    proc = folder / "10" / "pdata" / "1"
    (proc / "peaklist.xml").write_text("<broken", encoding="utf-8")
    (proc / "intrng").write_text("garbage\n1 nan 0 0\n", encoding="utf-8")
    raw = bruker.read_spectrum(str(proc))
    assert raw.peaks == [] and raw.integrals == []


@pytest.mark.parametrize("line, message", [("##$SI= 99999999", "長さが足りません"), ("##$DTYPP= 7", "対応していない"),
                                           ("##$SF= 0", "SF"), ("##$OFFSET= abc", "OFFSET")])
def test_bad_procs(tmp_path, line, message):
    folder = syn.write(tmp_path, procs_extra=line + "\n")
    with pytest.raises(bruker.BrukerError, match=message):
        bruker.read_spectrum(str(folder / "10" / "pdata" / "1"))


def test_explains_what_is_missing(tmp_path):
    assert "見つかりません" in bruker.explain_missing(str(tmp_path))
    (tmp_path / "a" / "1").mkdir(parents=True)
    (tmp_path / "a" / "1" / "fid").write_bytes(b"")
    assert "フーリエ変換" in bruker.explain_missing(str(tmp_path))
    (tmp_path / "a" / "1" / "ser").write_bytes(b"")
    assert "2次元" in bruker.explain_missing(str(tmp_path / "a"))
