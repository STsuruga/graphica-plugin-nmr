"""合成した TopSpin の測定フォルダ(研究データはリポジトリに入れない)。"""
import numpy as np

SF = 400.0
SIZE = 32768
LEFT, WIDTH = 14.0, 16.0
# (ppm, 面積, 幅 Hz)。クロロホルム 7.26、芳香族 2H の二重線が2組、OMe 3H、水
LINES = [(7.26, 0.3, 1.2), (7.85, 1, 1.2), (7.83, 1, 1.2), (6.95, 1, 1.2), (6.93, 1, 1.2), (3.88, 3, 1.2),
         (1.56, 0.2, 2.5)]


def spectrum(lines=LINES, size=SIZE, left=LEFT, width=WIDTH, sf=SF, noise=0.0, shift=0.0, seed=1):
    """吸収形の実部と、TopSpin と同じ符号の虚部。1つの線の実部の和が、ほぼ面積 × 定数になる。"""
    ppm = left - np.arange(size) * width / size
    z = np.zeros(size, dtype=complex)
    for center, area, hz in lines:
        half = hz / 2 / sf
        x = (ppm - center - shift) / half
        z += area / half * 1e-3 * (1 + 1j * x) / (1 + x * x)
    rng = np.random.default_rng(seed)
    return z + noise * (rng.normal(size=size) + 1j * rng.normal(size=size))


def write(folder, z=None, expno="10", name="sample", nucleus="1H", solvent="CDCl3", nc_proc=-4, intrng=(), values=(),
          peaks=(), imaginary=True, left=LEFT, width=WIDTH, sf=SF, dtype="<i4", procs_extra=""):
    """測定フォルダを作り、測定名のフォルダを返す。"""
    z = spectrum(noise=0.002) * 1e6 if z is None else z
    exp = folder / name / expno
    proc = exp / "pdata" / "1"
    proc.mkdir(parents=True)
    (exp / "acqus").write_text(f"##TITLE= x\n##$NUC1= <{nucleus}>\n##$SOLVENT= <{solvent}>\n##$D= (0..3)\n0 1 2 3\n",
                               encoding="latin-1")
    order, kind = int(dtype[0] == ">"), 0 if dtype[1] == "i" else 2
    (proc / "procs").write_text(
        f"##TITLE= x\n##$SI= {z.size}\n##$SF= {sf}\n##$SW_p= {width * sf}\n##$OFFSET= {left}\n"
        f"##$NC_proc= {nc_proc}\n##$BYTORDP= {order}\n##$DTYPP= {kind}\n{procs_extra}", encoding="latin-1")
    for file, part in (("1r", z.real), ("1i", z.imag)):
        if file == "1r" or imaginary:
            np.asarray(np.round(part / 2.0 ** nc_proc)).astype(dtype).tofile(proc / file)
    (proc / "title").write_text("題名\n2行目", encoding="utf-8")
    if intrng:
        (proc / "intrng").write_text("A 1.0 #regions in PPM\n# low field   high field  bias  slope\n" + "".join(
            f" {a} {b} 0 0 # for region {k}\n" for k, (a, b) in enumerate(intrng, 1)), encoding="latin-1")
    if values:
        (proc / "integrals.txt").write_text("Number Integrated Region Integral\n" + "".join(
            f" {k} {a:.3f} {b:.3f} {v}\n" for k, ((a, b), v) in enumerate(zip(intrng, values), 1)), encoding="latin-1")
    if peaks:
        rows = "".join(f'<Peak1D F1="{p}" intensity="1" type="0"/>' for p in peaks)
        (proc / "peaklist.xml").write_text(f'<?xml version="1.0"?><PeakList><PeakList1D>{rows}</PeakList1D></PeakList>',
                                           encoding="utf-8")
    return folder / name
