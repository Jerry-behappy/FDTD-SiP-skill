# 三次 Bézier 型 S 弯：几何、FDTD 与可审计交付

本参考页适用于平面 SOI 波导的三次 Bézier 型 S 弯。它补充而不替代
`eme-euler-bend.md`：两者的中心线、参数语义和曲率规律不同，不能把拟合得到
的 Bézier 曲线称为 Euler 弯。

任务范围、PyLumerical MCP 联用和可见求解遵循[主 skill](../SKILL.md#核心原则)。
这里的三个 Python 工具只处理几何或已导出的数据，
不会启动 Lumerical 或调用 solver。

## 1. 参数化定义

令横向跨度为 `X > 0`，纵向偏移为 `H`，两端控制柄比例为 `alpha`、`beta`，其中
`0 < alpha < 1`、`0 < beta < 1`。中心线的四个控制点定义为：

```text
P0 = (0, 0)
P1 = (alpha * X, 0)
P2 = (X - beta * X, H)
P3 = (X, H)
```

```text
B(t) = (1-t)^3 P0 + 3(1-t)^2 t P1 + 3(1-t)t^2 P2 + t^3 P3,  0 <= t <= 1
```

这一定义使两端切线沿 `+x` 方向，适合与水平输入、输出直波导相接。`H` 可以为正或
负；波导宽度始终以法线方向偏置，而不是以 `y` 方向简单加减。

若项目中的原始参数是端点控制柄绝对长度 `a`、`b`，转换为可复用比例：

```text
alpha = a / X
beta  = b / X
```

只有当扫描意图是“仅改横向跨度”时才固定 `H`、`alpha`、`beta`、波导宽度、层叠、
直波导长度和端口定义，仅改变 `X`。把绝对 `a`、`b` 固定再改变 `X` 是另一种曲线族，
不能混用两者的 `Rmin(X)` 结果。

## 2. 从 GDS 识别与重建

GDS 中的边界是量化后的波导轮廓，不是中心线。不要从多边形拐点直接数值微分，
也不要根据视觉形状把曲线断言为 Euler、正弦或 Bézier。

建议流程如下：

1. 只读取目标硅芯层，明确 cell、layer/datatype、DBU 与坐标系。
2. 对每一个纵向截面配对上下边界，求中点形成平滑中心线；直波导段应先剔除。
3. 将中心线与三次 Bézier、Euler、余弦或其他候选曲线分别拟合，比较同一坐标系、
   同一采样密度下的残差。
4. 仅在残差、端点、端点切线和波导宽度都一致时，报告“与三次 Bézier 型相符”。
   除非获得原始设计脚本，结论必须标为几何拟合推断，不能声称恢复了原始设计代码。
5. 重新生成轮廓后，将重建轮廓与源 GDS 做截面或 Hausdorff 类距离比对，并记录采样、
   DBU 和最大偏差。

`scripts/analyze_cubic_bezier_sbend.py` 接受已确认的 Bézier 参数并生成中心线、轮廓和
曲率数据；它不从任意 GDS 自动猜测原始控制点。GDS 层/cell/BBox/SHA-256 的基础审计仍
使用 `scripts/audit_gds_geometry.py`。

## 3. 曲率、弧长与最小弯曲半径

对 `B(t)=(x(t),y(t))`，先使用解析一阶、二阶导数：

```text
kappa(t) = [x'(t)y''(t) - y'(t)x''(t)] / [x'(t)^2 + y'(t)^2]^(3/2)
R(t)     = 1 / |kappa(t)|
ds/dt    = sqrt(x'(t)^2 + y'(t)^2)
s(t)     = integral_0^t ds/dtau dtau
```

保存带符号的 `kappa`，并以弧长 `s` 为横轴生成曲率和半径数据。S 弯的两个高曲率叶瓣
一般符号相反；中间拐点附近 `kappa=0`，所以 `R` 会趋于无穷大。应把无穷半径作为数学
结果，不得用任意大但有限的数替换它。

`Rmin` 是 `1/max(|kappa|)`。端点曲率、粗采样点和局部峰值都要纳入搜索；仅从离散点的
最小值读取 `Rmin` 会依赖采样数。可复用脚本先密采样发现候选峰值，再用一维局部优化
细化峰值位置，并导出峰值的 `t`、`s`、坐标、符号和半径。

对于这类连续 S 弯：

- `Rmin` 约束最强局部弯曲、辐射损耗和潜在高阶模/散射激发风险。
- `Rmax` 常受拐点的零曲率支配并趋于无穷，因此通常不是紧凑 S 弯的有效制造指标。
- 传输损耗不只由 `Rmin` 决定。长度、相位、模式耦合、端口定义、网格和反射都会影响
  宽带结果；同一曲线族中的损耗不必随 `Rmin` 单调变化。

## 4. 由目标 Rmin 反求横向跨度

目标是固定 `H`、`alpha`、`beta`、宽度和其余仿真条件，仅反求 `X`。推荐做法：

1. 在明确的 `X` 区间内密集预扫描 `Rmin(X)`，检查目标值是否可达、是否有多个交叉，
   并检查该区间是否单调。
2. 对唯一的符号变化区间用二分或其他有界根求解器解 `Rmin(X)-Rtarget=0`。
3. 保存未舍入的 `X`，再按 GDS/版图网格将其舍入。
4. 对舍入后的 `X` 重新计算并记录实际 `Rmin`。最终仿真和 GDS 只能使用这一个实际值。

不要把“理论目标为 35 um”和“舍入后实际 34.999 um”写成同一个未经说明的值。
若预扫描发现多根或非单调，必须保留候选分支和扫描范围，再由紧凑度、损耗或制造约束
选择分支，不能任意取数值上第一个根。

示例（只生成几何与反解数据）：

```powershell
python scripts/analyze_cubic_bezier_sbend.py design.json --output-dir geometry_audit
```

输入 `design.json` 的核心字段：

```json
{
  "horizontal_span_um": 116.238,
  "vertical_offset_um": -62.362,
  "input_handle_fraction": 0.6973,
  "output_handle_fraction": 0.6973,
  "waveguide_width_um": 2.0,
  "target_rmin_um": [40, 35, 30, 25, 20],
  "span_search_bounds_um": [25, 160],
  "span_rounding_um": 0.001
}
```

该示例中的数字只是字段含义示范，不是其他项目的默认设计。

## 5. 轮廓离散和结构组

对中心线单位法线 `n=(-y'/v, x'/v)`，其中 `v=sqrt(x'^2+y'^2)`，芯层两侧边界为：

```text
upper(t) = B(t) + (W/2) n(t)
lower(t) = B(t) - (W/2) n(t)
```

多边形的顶点数由弦高误差和最大弦长共同控制。固定 `N=1024` 只能是某一设计的离散选择，
不能当作普适精度证据。每次参数变化后至少审计：

- 输入/输出端点、端点切线与直波导连续性；
- 法向宽度、轮廓闭合、退化边和自交；
- `x(t)` 是否单调（若所选结构族依赖此条件）；
- 实际最大弦高、最大弦长、顶点数和版图坐标量化；
- 真实子对象的 bbox、材料、厚度、mesh order 和输出端面。

`scripts/generate_cubic_bezier_sbend_lsf.py` 仅生成可粘贴到 Structure Group 的 LSF 几何
脚本及属性清单。它不含 `run()`、`runsetup()`、`save()` 或 `switchtolayout()`。由顶层
controller 读取真实 `Horizontal_Span` 后，同步更新以下依赖对象：

- 输出直波导的起点/长度和输出端面；
- output port、mode expansion monitor 和 source/monitor 参考面；
- FDTD 区域、PML 外延、包层/BOX bbox；
- 必要时局部 mesh 区域。

每次改变硅芯曲线参数后，在工作副本执行
`runsetup()` 重建几何，并回读 Structure Group 子对象及相关对象的全局坐标。

生成 LSF 的示例：

```powershell
python scripts/generate_cubic_bezier_sbend_lsf.py design.json `
  --geometry-summary geometry_audit/geometry_summary.json `
  --output sbend_group.lsf
```

在 Lumerical 中由用户或顶层脚本创建同名 Structure Group user properties，至少包含：
`Horizontal_Span`、`Vertical_Offset`、`Input_Handle_Fraction`、
`Output_Handle_Fraction`、`Waveguide_Width`、`Silicon_Thickness`、
`Input_Access_Length` 和 `Output_Access_Length`。属性单位为 SI；输出的 properties JSON
会同时列出默认值和物理关系。

## 6. FDTD 建模与结果定义

典型 SOI 假设必须在工程中显式记录，例如 220 nm Si、3 um BOX、3 um SiO2 上包层、
材料数据库条目、波导宽度、中心波长、波段、模式和 mesh 定义。它们不是由本参考页
自动推断的。

对“输入 TE0、看输出 TE0”的两端口问题，必须记录 source port、传播方向、port 法向、
mode index 和 mode expansion 定义。若用户需要 S 参数，应导出带清楚端口/模式映射的
复数 S 矩阵：

```text
S21: port 1 的入射 TE0 到 port 2 的正向 TE0
S11: port 1 的入射 TE0 到 port 1 的反向 TE0
```

两个 port 的原始 `T` 曲线数值相似，通常只说明它们各自采用了 local port normalization，
并不能自动证明那一张图是 `S21` 与 `S11`。不要把单一 output `T` 自动命名为 `S21`，
也不要把 input `T` 自动命名为 `S11`。对于多端口/多模器件，保存完整 complex S matrix、
power matrix、mode mapping、passivity、reciprocity 与能量闭合信息。

宽谱数据应先以线性功率保存，然后派生两种不同量：

```text
negative transmission dB = 10 * log10(T)
insertion loss dB        = -10 * log10(T)
```

`T=0` 的负 dB 为 `-Inf`、正损耗为 `+Inf`；`T<0` 是无效数值，必须保留并停止将其解释为
物理透射率。禁止为图形美观施加固定 dB 地板。宽谱的各扫描点必须共用同一波长网格，
或者在 manifest 中明确描述可复现的插值规则。

## 7. 宽谱后处理、图与证据

`scripts/summarize_sbend_spectra.py` 读取每个已完成仿真的逐点 CSV，将相同波长网格的
结果合并为：

- `combined_spectra.csv`：线性透射/反射、负 dB 与正插损；
- `sweep_summary.csv`：中心波长、最差采样点、阈值超标点数和扫描参数；
- `best_by_wavelength.csv`：每个波长的最小插损设计点；
- `spectra_summary.json`：输入 SHA-256、零/无效值统计、公式和用户提供的 provenance。

示例：

```powershell
python scripts/summarize_sbend_spectra.py spectra_sweep.json --output-dir broadband_summary
```

输入 CSV 必须来自原生 FDTD/MODE 导出，而不是从截图或已四舍五入的 dB 图抄录。该工具
将调用方给出的 `provenance` 随数据写入 manifest。正式仿真结果交付按主 skill 核验
working FSP、所依赖的 H5 及重开后可读的目标原生结果。

出图时保持所有曲线相同的波长、颜色、名称和数据采样。交付最少包括线性 transmission
图、`10*log10(T)` 负 dB 图、若需要则 `-10*log10(T)` 插损图，以及对应逐点 CSV。网格、
端口数、模式数或波长点数只在确有多档比较时才可用于收敛结论。

## 8. GDS 导出与复核

GDS 导出来自最终确认的 **Layout** 几何，不能从 Analysis FSP 或已运行工程中随意切回
Layout。导出前核对实际 `Horizontal_Span`、实际 `Rmin`、宽度、层映射、cell 名、DBU 和
轮廓离散。完成后至少保存：

1. GDS 文件绝对路径、SHA-256、cell、layer/datatype、DBU、polygon/text 计数和 bbox；
2. 源 Layout 与导出 GDS 的独立解析/readback 结果；
3. 端点、宽度、最小间距、顶点数与必要截面偏差；
4. 设计参数、舍入后的 `X`、实际 `Rmin` 和导出时间。

主 skill 的 `scripts/export_layout.lsf` 是既有 GDS 导出入口；只修改其顶部参数区，保留
主体错误处理和审计逻辑。几何复核不等同于工艺 DRC：DRC 仍要按实际 foundry 规则单独运行。

## 9. 交付前检查表

按本次交付选择适用项。

- [ ] 曲线类型来自平滑中心线拟合或原始设计，而不是 GDS 边缘视觉判断。
- [ ] `X`、`H`、控制柄比例、宽度、层叠、端口和 access 长度都有明确单位和固定/扫描语义。
- [ ] 目标 `Rmin` 经过有界预扫描、反解、量化和量化后复算。
- [ ] Structure Group 真正重建硅芯；所有依赖对象随真实输出端面更新。
- [ ] 如任务包含FDTD求解，已通过 `hide=false` 的 PyLumerical MCP 会话运行。
- [ ] 正式结果的原生数据、FSP及依赖H5已归档，并从交付位置重开验证。图、逐点CSV、运行日志和SHA-256按交付范围保留。
- [ ] 图中 `S21`/`S11`、negative dB 和插损的符号与定义均已写明。
- [ ] GDS 经过独立读回，且制造 DRC 状态与几何审计状态分开报告。
