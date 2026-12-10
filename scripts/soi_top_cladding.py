"""在 PyLumerical MCP 打开的 SOI 工程中导入默认上包层材料。"""

from pathlib import Path

import numpy as np

SOURCE = Path(__file__).resolve().parents[1] / "references" / "2-1UM-SIO2.txt"
MATERIAL_NAME = "JNU_PECVD_1um_film"
SPEED_OF_LIGHT = 299_792_458.0


def install_soi_top_cladding(model, wavelength_band_nm, *, name=MATERIAL_NAME):
    """核对波段覆盖，在已打开的 Layout 中创建材料并返回材料名。"""
    table = np.loadtxt(SOURCE, skiprows=5)
    wavelength_nm, n, k = table.T
    low_nm, high_nm = wavelength_band_nm
    if not wavelength_nm[0] <= low_nm <= high_nm <= wavelength_nm[-1]:
        raise ValueError(f"所需波段 {(low_nm, high_nm)} nm 超出实测数据覆盖范围")
    if not np.isfinite(table).all() or np.any(np.diff(wavelength_nm) <= 0):
        raise ValueError("样品数据必须有限且波长严格递增")

    # Sampled data 使用 Hz 升序及复介电常数。
    frequency = SPEED_OF_LIGHT / (1e-9 * wavelength_nm[::-1])
    permittivity = (n[::-1] + 1j * k[::-1]) ** 2
    samples = np.column_stack((frequency, permittivity))
    if model.materialexists(name):
        loaded = np.asarray(model.getmaterial(name, "sampled data"))
        if loaded.shape != samples.shape or not np.allclose(loaded, samples, rtol=1e-12, atol=1e-12):
            raise ValueError(f"工程中已有同名但数据不同的材料 {name!r}，请指定唯一材料名")
    else:
        material = model.addmaterial("Sampled data")
        model.setmaterial(material, "name", name)
        model.setmaterial(name, "sampled data", samples)
    return name
