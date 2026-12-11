# FDTD-SiP-Simulation

在 Codex 中通过 PyLumerical MCP 控制 Ansys Lumerical，完成硅光器件建模、参数扫描、优化和结果检查。支持 FDTD、MODE/FDE、EME 和 varFDTD。

## 快速开始

在装有 Ansys Lumerical 2025 R1 和 Python 3.11+ 的 Windows 电脑上，将本仓库克隆到 Codex 的技能目录，并在 Codex Desktop 中配置 PyLumerical MCP。

```powershell
git clone https://github.com/Jerry-behappy/FDTD-SiP-skill.git "$env:USERPROFILE\.codex\skills\fdtd-sip-simulation"
```

在 Codex 中输入任务，例如：

> 使用 $fdtd-sip-simulation 检查当前 MMI 工程的端口和监视器，并列出已有的透射谱结果。

## 文档与脚本

- [SKILL.md](SKILL.md) — 仿真流程、求解器选择与结果验收。
- [器件专题](references/) — MMI、光栅耦合器、偏振器件和弯曲波导的建模与验证。
- [可复用脚本](scripts/) — 工程配置、GDS 导入导出和结果校验。

## 致谢

感谢周务飞同学对本人的仿真教学和帮助。
