#!/usr/bin/env python3
"""审计三次 Bézier 型 S 弯几何，并反求仅改横向跨度时的目标 Rmin。

该脚本只使用 Python 标准库，不调用 Lumerical、lumapi 或 PyLumerical MCP。
它以微米为输入/输出几何单位，生成中心线、曲率、轮廓、目标 Rmin 反解和 JSON
审计摘要。FDTD 建模和求解仍须按主 skill 通过可见的 PyLumerical MCP 会话执行。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Iterable


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _artifact_utils import atomic_write_json, sha256_file  # noqa: E402


EPSILON = 1.0e-14


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须是有限数值。")
    converted = float(value)
    if not math.isfinite(converted):
        raise ValueError(f"{name} 必须是有限数值。")
    return converted


def _positive_number(value: Any, name: str) -> float:
    converted = _finite_number(value, name)
    if converted <= 0.0:
        raise ValueError(f"{name} 必须大于 0。")
    return converted


def _positive_integer(value: Any, name: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数。")
    if value < minimum:
        raise ValueError(f"{name} 必须不小于 {minimum}。")
    return value


def _optional_number_list(value: Any, name: str) -> list[float]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{name} 必须是数值列表。")
    return [_positive_number(item, f"{name}[{index}]") for index, item in enumerate(value)]


def _write_csv(path: Path, fields: list[str], rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with temporary.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temporary, path)


def _float_text(value: float) -> str:
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    if math.isnan(value):
        return "nan"
    return f"{value:.15g}"


class CubicBezierSBend:
    """以微米为内部单位的三次 Bézier S 弯。"""

    def __init__(self, span_um: float, offset_um: float, alpha: float, beta: float) -> None:
        self.span_um = span_um
        self.offset_um = offset_um
        self.alpha = alpha
        self.beta = beta
        self.p0 = (0.0, 0.0)
        self.p1 = (alpha * span_um, 0.0)
        self.p2 = (span_um - beta * span_um, offset_um)
        self.p3 = (span_um, offset_um)

    def state(self, t: float) -> dict[str, float]:
        """返回位置、一二阶导数、速度和带符号曲率。"""

        if t < 0.0 or t > 1.0:
            raise ValueError("Bézier 参数 t 必须位于 [0, 1]。")
        u = 1.0 - t
        p0x, p0y = self.p0
        p1x, p1y = self.p1
        p2x, p2y = self.p2
        p3x, p3y = self.p3

        x = u**3 * p0x + 3.0 * u**2 * t * p1x + 3.0 * u * t**2 * p2x + t**3 * p3x
        y = u**3 * p0y + 3.0 * u**2 * t * p1y + 3.0 * u * t**2 * p2y + t**3 * p3y
        dx = (
            3.0 * u**2 * (p1x - p0x)
            + 6.0 * u * t * (p2x - p1x)
            + 3.0 * t**2 * (p3x - p2x)
        )
        dy = (
            3.0 * u**2 * (p1y - p0y)
            + 6.0 * u * t * (p2y - p1y)
            + 3.0 * t**2 * (p3y - p2y)
        )
        ddx = 6.0 * u * (p2x - 2.0 * p1x + p0x) + 6.0 * t * (p3x - 2.0 * p2x + p1x)
        ddy = 6.0 * u * (p2y - 2.0 * p1y + p0y) + 6.0 * t * (p3y - 2.0 * p2y + p1y)
        speed = math.hypot(dx, dy)
        if speed <= EPSILON:
            raise ValueError(f"t={t:.17g} 处的一阶导数退化，无法计算法线/曲率。")
        curvature = (dx * ddy - dy * ddx) / speed**3
        radius = math.inf if abs(curvature) <= EPSILON else 1.0 / abs(curvature)
        return {
            "t": t,
            "x_um": x,
            "y_um": y,
            "dx_dt_um": dx,
            "dy_dt_um": dy,
            "d2x_dt2_um": ddx,
            "d2y_dt2_um": ddy,
            "speed_um": speed,
            "signed_curvature_um_inv": curvature,
            "radius_um": radius,
        }

    def normal_offset(self, t: float, half_width_um: float, side: float) -> tuple[float, float]:
        state = self.state(t)
        nx = -state["dy_dt_um"] / state["speed_um"]
        ny = state["dx_dt_um"] / state["speed_um"]
        return (
            state["x_um"] + side * half_width_um * nx,
            state["y_um"] + side * half_width_um * ny,
        )


def _read_design(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("设计 JSON 顶层必须是对象。")
    return raw


def _validated_design(raw: dict[str, Any]) -> dict[str, Any]:
    span = _positive_number(raw.get("horizontal_span_um"), "horizontal_span_um")
    offset = _finite_number(raw.get("vertical_offset_um"), "vertical_offset_um")
    if abs(offset) <= EPSILON:
        raise ValueError("vertical_offset_um 不得为 0；零偏移不是本工具的 S 弯目标。")
    alpha = _finite_number(raw.get("input_handle_fraction"), "input_handle_fraction")
    beta = _finite_number(raw.get("output_handle_fraction"), "output_handle_fraction")
    if not 0.0 < alpha < 1.0:
        raise ValueError("input_handle_fraction 必须位于 (0, 1)。")
    if not 0.0 < beta < 1.0:
        raise ValueError("output_handle_fraction 必须位于 (0, 1)。")

    width = _positive_number(raw.get("waveguide_width_um"), "waveguide_width_um")
    profile_samples = _positive_integer(raw.get("profile_samples", 2001), "profile_samples", 101)
    if profile_samples % 2 == 0:
        profile_samples += 1
    curvature_search_samples = _positive_integer(
        raw.get("curvature_search_samples", 4097), "curvature_search_samples", 1025
    )
    if curvature_search_samples % 2 == 0:
        curvature_search_samples += 1
    prescan_samples = _positive_integer(raw.get("span_prescan_samples", 161), "span_prescan_samples", 17)
    max_sag_nm = _positive_number(raw.get("max_boundary_sag_nm", 0.15), "max_boundary_sag_nm")
    max_chord_um = _positive_number(raw.get("max_boundary_chord_um", 0.35), "max_boundary_chord_um")
    max_segments = _positive_integer(raw.get("max_segments_per_side", 16384), "max_segments_per_side", 64)
    rounding = _positive_number(raw.get("span_rounding_um", 0.001), "span_rounding_um")
    targets = _optional_number_list(raw.get("target_rmin_um"), "target_rmin_um")
    bounds_raw = raw.get("span_search_bounds_um")
    bounds: tuple[float, float] | None = None
    if bounds_raw is not None:
        if not isinstance(bounds_raw, list) or len(bounds_raw) != 2:
            raise ValueError("span_search_bounds_um 必须是 [min_um, max_um]。")
        lower = _positive_number(bounds_raw[0], "span_search_bounds_um[0]")
        upper = _positive_number(bounds_raw[1], "span_search_bounds_um[1]")
        if lower >= upper:
            raise ValueError("span_search_bounds_um 必须满足 min < max。")
        bounds = (lower, upper)
    if targets and bounds is None:
        raise ValueError("反求 target_rmin_um 时必须提供 span_search_bounds_um。")

    monotonic = raw.get("require_monotonic_x", True)
    if not isinstance(monotonic, bool):
        raise ValueError("require_monotonic_x 必须是 true 或 false。")

    return {
        "horizontal_span_um": span,
        "vertical_offset_um": offset,
        "input_handle_fraction": alpha,
        "output_handle_fraction": beta,
        "waveguide_width_um": width,
        "profile_samples": profile_samples,
        "curvature_search_samples": curvature_search_samples,
        "span_prescan_samples": prescan_samples,
        "max_boundary_sag_nm": max_sag_nm,
        "max_boundary_chord_um": max_chord_um,
        "max_segments_per_side": max_segments,
        "span_rounding_um": rounding,
        "target_rmin_um": targets,
        "span_search_bounds_um": bounds,
        "require_monotonic_x": monotonic,
    }


def _profile(curve: CubicBezierSBend, samples: int) -> list[dict[str, float]]:
    points = [curve.state(index / (samples - 1)) for index in range(samples)]
    accumulated = 0.0
    points[0]["arc_length_um"] = 0.0
    for previous, current in zip(points, points[1:]):
        dt = current["t"] - previous["t"]
        accumulated += 0.5 * (previous["speed_um"] + current["speed_um"]) * dt
        current["arc_length_um"] = accumulated
    return points


def _arc_length_to_t(curve: CubicBezierSBend, t: float, subdivisions: int = 2048) -> float:
    """用复合 Simpson 积分计算从 0 到 t 的弧长。"""

    if t <= 0.0:
        return 0.0
    intervals = max(32, int(math.ceil(subdivisions * t)))
    if intervals % 2:
        intervals += 1
    step = t / intervals
    total = curve.state(0.0)["speed_um"] + curve.state(t)["speed_um"]
    for index in range(1, intervals):
        weight = 4.0 if index % 2 else 2.0
        total += weight * curve.state(index * step)["speed_um"]
    return total * step / 3.0


def _maximize_abs_curvature(curve: CubicBezierSBend, lower: float, upper: float) -> float:
    """在闭区间内以黄金分割细化 |kappa| 峰值。"""

    if lower >= upper:
        return lower
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    left, right = lower, upper
    c = right - ratio * (right - left)
    d = left + ratio * (right - left)
    fc = abs(curve.state(c)["signed_curvature_um_inv"])
    fd = abs(curve.state(d)["signed_curvature_um_inv"])
    for _ in range(80):
        if fc < fd:
            left = c
            c = d
            fc = fd
            d = left + ratio * (right - left)
            fd = abs(curve.state(d)["signed_curvature_um_inv"])
        else:
            right = d
            d = c
            fd = fc
            c = right - ratio * (right - left)
            fc = abs(curve.state(c)["signed_curvature_um_inv"])
    candidates = [lower, upper, c, d, 0.5 * (left + right)]
    return max(candidates, key=lambda item: abs(curve.state(item)["signed_curvature_um_inv"]))


def _curvature_peaks(curve: CubicBezierSBend, scan_samples: int) -> list[dict[str, float]]:
    ts = [index / (scan_samples - 1) for index in range(scan_samples)]
    values = [abs(curve.state(t)["signed_curvature_um_inv"]) for t in ts]
    intervals: list[tuple[float, float]] = [(0.0, 0.0), (1.0, 1.0)]
    for index in range(1, scan_samples - 1):
        if values[index] >= values[index - 1] and values[index] >= values[index + 1]:
            intervals.append((ts[index - 1], ts[index + 1]))

    candidates: list[float] = []
    for lower, upper in intervals:
        candidate = _maximize_abs_curvature(curve, lower, upper)
        if all(abs(candidate - existing) > 1.0e-9 for existing in candidates):
            candidates.append(candidate)

    output: list[dict[str, float]] = []
    for t in candidates:
        state = curve.state(t)
        output.append(
            {
                "t": t,
                "arc_length_um": _arc_length_to_t(curve, t),
                "x_um": state["x_um"],
                "y_um": state["y_um"],
                "signed_curvature_um_inv": state["signed_curvature_um_inv"],
                "radius_um": state["radius_um"],
            }
        )
    output.sort(key=lambda item: abs(item["signed_curvature_um_inv"]), reverse=True)
    return output


def _rmin(curve: CubicBezierSBend, scan_samples: int) -> tuple[float, list[dict[str, float]]]:
    peaks = _curvature_peaks(curve, scan_samples)
    if not peaks or not math.isfinite(peaks[0]["radius_um"]):
        raise ValueError("未找到有限曲率峰值，无法定义 Rmin。")
    return peaks[0]["radius_um"], peaks


def _distance_to_segment(point: tuple[float, float], start: tuple[float, float], end: tuple[float, float]) -> float:
    vx = end[0] - start[0]
    vy = end[1] - start[1]
    wx = point[0] - start[0]
    wy = point[1] - start[1]
    length_squared = vx * vx + vy * vy
    if length_squared <= EPSILON:
        return math.hypot(wx, wy)
    fraction = max(0.0, min(1.0, (wx * vx + wy * vy) / length_squared))
    return math.hypot(point[0] - (start[0] + fraction * vx), point[1] - (start[1] + fraction * vy))


def _segment_quality(curve: CubicBezierSBend, half_width_um: float, segments: int) -> tuple[float, float]:
    max_sag_um = 0.0
    max_chord_um = 0.0
    for side in (1.0, -1.0):
        for index in range(segments):
            t0 = index / segments
            t1 = (index + 1) / segments
            start = curve.normal_offset(t0, half_width_um, side)
            end = curve.normal_offset(t1, half_width_um, side)
            for fraction in (0.25, 0.5, 0.75):
                exact = curve.normal_offset(t0 + fraction * (t1 - t0), half_width_um, side)
                max_sag_um = max(max_sag_um, _distance_to_segment(exact, start, end))
            max_chord_um = max(max_chord_um, math.dist(start, end))
    return max_sag_um, max_chord_um


def _recommended_segments(curve: CubicBezierSBend, design: dict[str, Any]) -> dict[str, Any]:
    segments = 32
    half_width = design["waveguide_width_um"] / 2.0
    while segments <= design["max_segments_per_side"]:
        sag_um, chord_um = _segment_quality(curve, half_width, segments)
        if sag_um * 1000.0 <= design["max_boundary_sag_nm"] and chord_um <= design["max_boundary_chord_um"]:
            return {
                "segments_per_side": segments,
                "max_boundary_sag_nm": sag_um * 1000.0,
                "max_boundary_chord_um": chord_um,
                "criteria": {
                    "max_boundary_sag_nm": design["max_boundary_sag_nm"],
                    "max_boundary_chord_um": design["max_boundary_chord_um"],
                },
            }
        segments *= 2
    raise ValueError(
        "在 max_segments_per_side 内无法满足轮廓离散标准；请放宽标准或提高最大分段数。"
    )


def _geometry_checks(curve: CubicBezierSBend, design: dict[str, Any], rmin_um: float) -> dict[str, Any]:
    samples = max(1001, design["curvature_search_samples"])
    states = [curve.state(index / (samples - 1)) for index in range(samples)]
    minimum_dx = min(state["dx_dt_um"] for state in states)
    minimum_speed = min(state["speed_um"] for state in states)
    x_monotonic = minimum_dx >= -1.0e-10
    tangent_start = math.degrees(math.atan2(states[0]["dy_dt_um"], states[0]["dx_dt_um"]))
    tangent_end = math.degrees(math.atan2(states[-1]["dy_dt_um"], states[-1]["dx_dt_um"]))
    if design["require_monotonic_x"] and not x_monotonic:
        raise ValueError(
            "当前控制柄使 x(t) 非单调；该结构族要求单调横向传播，请调整控制柄比例或关闭检查。"
        )
    half_width = design["waveguide_width_um"] / 2.0
    return {
        "centerline_x_monotonic": x_monotonic,
        "minimum_dx_dt_um": minimum_dx,
        "minimum_speed_um": minimum_speed,
        "input_endpoint_um": [states[0]["x_um"], states[0]["y_um"]],
        "output_endpoint_um": [states[-1]["x_um"], states[-1]["y_um"]],
        "input_tangent_deg": tangent_start,
        "output_tangent_deg": tangent_end,
        "normal_offset_regular_by_rmin": rmin_um > half_width,
        "rmin_minus_half_width_um": rmin_um - half_width,
        "waveguide_width_um": design["waveguide_width_um"],
    }


def _profile_rows(profile: list[dict[str, float]]) -> list[dict[str, str]]:
    fields = [
        "t",
        "x_um",
        "y_um",
        "arc_length_um",
        "dx_dt_um",
        "dy_dt_um",
        "signed_curvature_um_inv",
        "radius_um",
    ]
    return [{field: _float_text(row[field]) for field in fields} for row in profile]


def _outline_rows(curve: CubicBezierSBend, width_um: float, segments: int) -> list[dict[str, str]]:
    half_width = width_um / 2.0
    rows: list[dict[str, str]] = []
    for side_name, side in (("upper", 1.0), ("lower", -1.0)):
        for index in range(segments + 1):
            t = index / segments
            x, y = curve.normal_offset(t, half_width, side)
            rows.append(
                {
                    "side": side_name,
                    "point_index": str(index),
                    "t": _float_text(t),
                    "x_um": _float_text(x),
                    "y_um": _float_text(y),
                }
            )
    return rows


def _curve_for_span(design: dict[str, Any], span_um: float) -> CubicBezierSBend:
    return CubicBezierSBend(
        span_um,
        design["vertical_offset_um"],
        design["input_handle_fraction"],
        design["output_handle_fraction"],
    )


def _round_to_grid(value: float, grid: float) -> float:
    return math.floor(value / grid + 0.5) * grid


def _solve_targets(design: dict[str, Any]) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, Any]]:
    targets = design["target_rmin_um"]
    if not targets:
        return [], [], {"performed": False}
    lower, upper = design["span_search_bounds_um"]
    cache: dict[float, tuple[float, list[dict[str, float]]]] = {}

    def value_at(span_um: float) -> float:
        key = round(span_um, 14)
        if key not in cache:
            cache[key] = _rmin(_curve_for_span(design, span_um), design["curvature_search_samples"])
        return cache[key][0]

    sample_count = design["span_prescan_samples"]
    spans = [lower + (upper - lower) * index / (sample_count - 1) for index in range(sample_count)]
    rmins = [value_at(span) for span in spans]
    differences = [right - left for left, right in zip(rmins, rmins[1:])]
    tolerance = max(1.0e-9, max(rmins) * 1.0e-10)
    nondecreasing = all(delta >= -tolerance for delta in differences)
    nonincreasing = all(delta <= tolerance for delta in differences)
    if not (nondecreasing or nonincreasing):
        raise ValueError(
            "在 span_search_bounds_um 内发现 Rmin(X) 非单调；请缩小区间或保留分支后分别求解。"
        )

    prescan_rows = [
        {"horizontal_span_um": _float_text(span), "rmin_um": _float_text(rmin)}
        for span, rmin in zip(spans, rmins)
    ]
    target_rows: list[dict[str, str]] = []
    for target in targets:
        residuals = [rmin - target for rmin in rmins]
        exact_indices = [index for index, value in enumerate(residuals) if abs(value) <= 1.0e-10]
        brackets = [
            (index, index + 1)
            for index, (left, right) in enumerate(zip(residuals, residuals[1:]))
            if left * right < 0.0
        ]
        if exact_indices:
            solved_span = spans[exact_indices[0]]
        else:
            if len(brackets) != 1:
                raise ValueError(
                    f"目标 Rmin={target:.12g} um 在预扫描区间内没有唯一交叉；实际区间为 "
                    f"[{min(rmins):.12g}, {max(rmins):.12g}] um。"
                )
            left_index, right_index = brackets[0]
            left, right = spans[left_index], spans[right_index]
            left_value = residuals[left_index]
            for _ in range(70):
                middle = 0.5 * (left + right)
                middle_value = value_at(middle) - target
                if abs(middle_value) <= 1.0e-11 or (right - left) <= 1.0e-12:
                    left = right = middle
                    break
                if left_value * middle_value <= 0.0:
                    right = middle
                else:
                    left = middle
                    left_value = middle_value
            solved_span = 0.5 * (left + right)
        rounded_span = _round_to_grid(solved_span, design["span_rounding_um"])
        rounded_rmin = value_at(rounded_span)
        target_rows.append(
            {
                "target_rmin_um": _float_text(target),
                "solved_horizontal_span_um": _float_text(solved_span),
                "span_rounding_um": _float_text(design["span_rounding_um"]),
                "rounded_horizontal_span_um": _float_text(rounded_span),
                "actual_rmin_after_rounding_um": _float_text(rounded_rmin),
                "rounding_error_um": _float_text(rounded_rmin - target),
            }
        )
    return prescan_rows, target_rows, {
        "performed": True,
        "search_bounds_um": [lower, upper],
        "prescan_samples": sample_count,
        "rmin_monotonicity": "nondecreasing" if nondecreasing else "nonincreasing",
        "rmin_range_um": [min(rmins), max(rmins)],
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("design_json", type=Path, help="Bézier S 弯设计 JSON。")
    parser.add_argument("--output-dir", required=True, type=Path, help="输出 CSV/JSON 的目录。")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    design_path = args.design_json.resolve()
    if not design_path.is_file():
        raise ValueError(f"设计文件不存在：{design_path}")
    design = _validated_design(_read_design(design_path))
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    curve = _curve_for_span(design, design["horizontal_span_um"])
    profile = _profile(curve, design["profile_samples"])
    rmin_um, peaks = _rmin(curve, design["curvature_search_samples"])
    checks = _geometry_checks(curve, design, rmin_um)
    discretization = _recommended_segments(curve, design)
    prescan_rows, target_rows, inverse_summary = _solve_targets(design)

    _write_csv(
        output_dir / "centerline_profile.csv",
        [
            "t",
            "x_um",
            "y_um",
            "arc_length_um",
            "dx_dt_um",
            "dy_dt_um",
            "signed_curvature_um_inv",
            "radius_um",
        ],
        _profile_rows(profile),
    )
    _write_csv(
        output_dir / "waveguide_outline.csv",
        ["side", "point_index", "t", "x_um", "y_um"],
        _outline_rows(curve, design["waveguide_width_um"], discretization["segments_per_side"]),
    )
    if prescan_rows:
        _write_csv(output_dir / "rmin_prescan.csv", ["horizontal_span_um", "rmin_um"], prescan_rows)
        _write_csv(
            output_dir / "target_span_sweep.csv",
            [
                "target_rmin_um",
                "solved_horizontal_span_um",
                "span_rounding_um",
                "rounded_horizontal_span_um",
                "actual_rmin_after_rounding_um",
                "rounding_error_um",
            ],
            target_rows,
        )

    summary = {
        "tool": "analyze_cubic_bezier_sbend.py",
        "solver_calls": [],
        "curve_type": "cubic_bezier_s_bend",
        "units": {"geometry": "um", "curvature": "um^-1"},
        "input": {
            "design_json": str(design_path),
            "design_sha256": sha256_file(design_path),
            "parameters": design,
        },
        "control_points_um": {"P0": list(curve.p0), "P1": list(curve.p1), "P2": list(curve.p2), "P3": list(curve.p3)},
        "centerline_length_um": profile[-1]["arc_length_um"],
        "minimum_bend_radius_um": rmin_um,
        "curvature_peaks": peaks,
        "geometry_checks": checks,
        "boundary_discretization": discretization,
        "target_rmin_inverse": inverse_summary,
        "outputs": {
            "centerline_profile_csv": "centerline_profile.csv",
            "waveguide_outline_csv": "waveguide_outline.csv",
            "rmin_prescan_csv": "rmin_prescan.csv" if prescan_rows else None,
            "target_span_sweep_csv": "target_span_sweep.csv" if target_rows else None,
        },
        "limitations": [
            "结果基于调用者提供的 Bézier 参数，不从任意 GDS 反推原始设计意图。",
            "轮廓规则性由曲率半径和采样审计支持，制造 DRC 需按 foundry 规则单独执行。",
            "本工具不启动 FDTD/MODE/EME，也不构成求解器或网格收敛证据。",
        ],
    }
    atomic_write_json(output_dir / "geometry_summary.json", summary)
    print(json.dumps({"output_dir": str(output_dir), "minimum_bend_radius_um": rmin_um}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(2)
