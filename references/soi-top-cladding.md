# SOI 上包层 PECVD SiO₂ 材料数据

后续 SOI 仿真默认使用 [1 µm PECVD SiO₂ 样品原始色散表](2-1UM-SIO2.txt) 建立上包层材料。原始文件包含 341 行波长（nm）、实部折射率 (n) 和消光系数 (k)，范围为约 300–2000 nm。SHA-256 为 `932a6f67390bc4de4210ae0683cccac34eedb972bfa15972247ead078bd2637c`。

| 波长（nm） | (n) | (k) |
|---:|---:|---:|
| 1520 | 1.462974 | 0 |
| 1550 | 1.462906 | 0 |
| 1580 | 1.462842 | 0 |

1 µm 是材料样品厚度。器件上包层几何厚度取设计或工艺值。由同一步沉积填充的浅槽和全刻蚀槽使用相同材料。BOX、硅芯和衬底分别按项目层叠取值。用户明确指定其他上包层材料或对照工况时，按该工况执行。

## 在 Lumerical 中应用与复核

1. 通过 PyLumerical MCP 打开目标 Layout，在 `execute_python_code` 中取得会话句柄。将本技能的 `scripts` 路径加入 `sys.path`，导入 `soi_top_cladding.install_soi_top_cladding`。以完整求解波段（FDTD 包含源的实际带宽）调用 `material = install_soi_top_cladding(model, (low_nm, high_nm))`。脚本将原始波长转换为升序频率，以 `(n + 1j*k)**2` 写入 `Sampled data`。若计划波段超出样品覆盖范围，核对其他适用材料数据来源。
2. 给模型实际的上包层及同一步沉积填充对象赋值 `model.setnamed(object_name, "material", material)`。回读各对象的材料名称及几何边界。显式槽填充对象还需核对材料优先级。
3. 使用 `model.getindex(material, frequencies_hz)` 回读至少波段首、中、末三个点的 (n,k)，与实测表在目标波段对照。FDTD 另外按实际源频率范围调用 `getfdtdindex`，检查带内拟合误差并记录；varFDTD 还需检查有效材料拟合。将材料名称、数据哈希、波段和实际拟合误差写入项目记录。
