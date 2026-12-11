#!/usr/bin/env python3
"""合并已导出的三次 Bézier S 弯宽谱线性功率 CSV，生成审计摘要。

该工具不运行 Lumerical，也不把任一原始 port T 自动命名为 S21/S11。调用者必须在
配置中的 columns/provenance 明确数据的物理语义和端口/模式定义。输出同时保留线性
功率、10*log10(power) 负 dB 和 -10*log10(power) 正插损；零值分别保持 -inf/+inf，
负值标记为无效而非施加 dB 地板。
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _artifact_utils import atomic_write_json, file_record  # noqa: E402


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


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} 必须是非空字符串。")
    return value


def _write_csv(path: Path, fields: list[str], rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with temporary.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temporary, path)


def _text(value: float | None) -> str:
    if value is None:
        return ""
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return f"{value:.15g}"


def _json_number(value: Any) -> float | int | str | None:
    if value is None or isinstance(value, str):
        return value
    numeric = float(value)
    if math.isnan(numeric):
        return "nan"
    if math.isinf(numeric):
        return "inf" if numeric > 0 else "-inf"
    return value


def _negative_db(power: float) -> float:
    if not math.isfinite(power):
        return math.nan
    if power < 0.0:
        return math.nan
    if power == 0.0:
        return -math.inf
    return 10.0 * math.log10(power)


def _insertion_loss_db(power: float) -> float:
    if not math.isfinite(power):
        return math.nan
    if power < 0.0:
        return math.nan
    if power == 0.0:
        return math.inf
    return -10.0 * math.log10(power)


def _read_config(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("扫描 JSON 顶层必须是对象。")
    return raw


def _validate_config(raw: dict[str, Any], config_path: Path) -> dict[str, Any]:
    center = _positive_number(raw.get("center_wavelength_nm"), "center_wavelength_nm")
    threshold = _positive_number(raw.get("loss_threshold_dB", 0.1), "loss_threshold_dB")
    tolerance = _positive_number(raw.get("wavelength_tolerance_nm", 1.0e-9), "wavelength_tolerance_nm")
    columns = raw.get("columns")
    if not isinstance(columns, dict):
        raise ValueError("columns 必须是对象。")
    wavelength_column = _string(columns.get("wavelength_nm"), "columns.wavelength_nm")
    transmission_column = _string(columns.get("transmission"), "columns.transmission")
    reflection_value = columns.get("reflection")
    reflection_column = None if reflection_value is None else _string(reflection_value, "columns.reflection")
    points = raw.get("points")
    if not isinstance(points, list) or not points:
        raise ValueError("points 必须是至少含一个扫描点的列表。")

    validated_points: list[dict[str, Any]] = []
    for index, point in enumerate(points):
        if not isinstance(point, dict):
            raise ValueError(f"points[{index}] 必须是对象。")
        rmin = _positive_number(point.get("rmin_um"), f"points[{index}].rmin_um")
        span = _positive_number(point.get("horizontal_span_um"), f"points[{index}].horizontal_span_um")
        csv_text = _string(point.get("csv"), f"points[{index}].csv")
        csv_path = Path(csv_text)
        if not csv_path.is_absolute():
            csv_path = config_path.parent / csv_path
        csv_path = csv_path.resolve()
        label = point.get("label", f"Rmin={rmin:g} um")
        label = _string(label, f"points[{index}].label")
        provenance = point.get("provenance", {})
        if not isinstance(provenance, dict):
            raise ValueError(f"points[{index}].provenance 必须是对象。")
        validated_points.append(
            {
                "rmin_um": rmin,
                "horizontal_span_um": span,
                "csv": csv_path,
                "label": label,
                "provenance": provenance,
            }
        )

    semantic = raw.get("transmission_semantic", "caller-defined linear power; not automatically S21")
    semantic = _string(semantic, "transmission_semantic")
    reflection_semantic = raw.get("reflection_semantic", "caller-defined linear reflected power; not automatically S11")
    reflection_semantic = _string(reflection_semantic, "reflection_semantic")
    return {
        "center_wavelength_nm": center,
        "loss_threshold_dB": threshold,
        "wavelength_tolerance_nm": tolerance,
        "columns": {
            "wavelength_nm": wavelength_column,
            "transmission": transmission_column,
            "reflection": reflection_column,
        },
        "points": validated_points,
        "transmission_semantic": semantic,
        "reflection_semantic": reflection_semantic,
    }


def _parse_value(text: str, context: str) -> float:
    try:
        value = float(text)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{context} 不是数值：{text!r}") from error
    if not math.isfinite(value):
        raise ValueError(f"{context} 必须是有限数值：{text!r}")
    return value


def _read_point(point: dict[str, Any], columns: dict[str, str | None]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    source = point["csv"]
    if not source.is_file():
        raise ValueError(f"光谱 CSV 不存在：{source}")
    rows: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    with source.open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        required = [columns["wavelength_nm"], columns["transmission"]]
        if columns["reflection"] is not None:
            required.append(columns["reflection"])
        if reader.fieldnames is None or any(name not in reader.fieldnames for name in required):
            raise ValueError(f"{source} 缺少所需列；期望 {required}，实际 {reader.fieldnames}。")
        for row_number, raw in enumerate(reader, start=2):
            wavelength = _parse_value(raw[columns["wavelength_nm"]], f"{source}:{row_number} wavelength")
            transmission = _parse_value(raw[columns["transmission"]], f"{source}:{row_number} transmission")
            reflection: float | None = None
            if columns["reflection"] is not None:
                reflection = _parse_value(raw[columns["reflection"]], f"{source}:{row_number} reflection")
            if transmission < 0.0:
                invalid.append({"row": row_number, "quantity": "transmission", "value": transmission})
                transmission = math.nan
            if reflection is not None and reflection < 0.0:
                invalid.append({"row": row_number, "quantity": "reflection", "value": reflection})
                reflection = math.nan
            rows.append({"wavelength_nm": wavelength, "transmission": transmission, "reflection": reflection})
    if len(rows) < 2:
        raise ValueError(f"{source} 至少需要两个波长样本。")
    wavelengths = [row["wavelength_nm"] for row in rows]
    if any(right <= left for left, right in zip(wavelengths, wavelengths[1:])):
        raise ValueError(f"{source} 的波长必须严格递增。")
    loaded = dict(point)
    loaded["rows"] = rows
    loaded["source_record"] = file_record(source, source.parent)
    return loaded, invalid


def _assert_matching_grid(points: list[dict[str, Any]], tolerance_nm: float) -> list[float]:
    reference = [row["wavelength_nm"] for row in points[0]["rows"]]
    for point in points[1:]:
        candidate = [row["wavelength_nm"] for row in point["rows"]]
        if len(candidate) != len(reference):
            raise ValueError(f"{point['label']} 的波长点数与第一个扫描点不同。")
        for index, (expected, actual) in enumerate(zip(reference, candidate)):
            if abs(expected - actual) > tolerance_nm:
                raise ValueError(
                    f"{point['label']} 在第 {index} 个样本的波长 {actual:.15g} nm 与参考 {expected:.15g} nm 不一致；"
                    "请使用同一原始波长网格，或在外部明确插值规则后再汇总。"
                )
    return reference


def _interpolate(wavelengths: list[float], values: list[float], target: float) -> float | None:
    if target < wavelengths[0] or target > wavelengths[-1]:
        return None
    index = bisect.bisect_left(wavelengths, target)
    if index < len(wavelengths) and abs(wavelengths[index] - target) <= 1.0e-12:
        return values[index]
    if index == 0 or index == len(wavelengths):
        return None
    left_wavelength, right_wavelength = wavelengths[index - 1], wavelengths[index]
    left_value, right_value = values[index - 1], values[index]
    if not math.isfinite(left_value) or not math.isfinite(right_value):
        return math.nan
    fraction = (target - left_wavelength) / (right_wavelength - left_wavelength)
    return left_value + fraction * (right_value - left_value)


def _safe_column_id(label: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_").lower() or "point"
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _summarize_point(point: dict[str, Any], wavelengths: list[float], center_nm: float, threshold_db: float) -> dict[str, Any]:
    transmissions = [row["transmission"] for row in point["rows"]]
    reflections = [row["reflection"] for row in point["rows"]]
    losses = [_insertion_loss_db(value) for value in transmissions]
    center_transmission = _interpolate(wavelengths, transmissions, center_nm)
    center_reflection = _interpolate(wavelengths, reflections, center_nm) if reflections[0] is not None else None
    valid_indices = [index for index, loss in enumerate(losses) if not math.isnan(loss)]
    if not valid_indices:
        maximum_loss = math.nan
        maximum_loss_wavelength = math.nan
    else:
        index = max(valid_indices, key=lambda item: losses[item])
        maximum_loss = losses[index]
        maximum_loss_wavelength = wavelengths[index]
    threshold_count = sum(1 for loss in losses if not math.isnan(loss) and loss > threshold_db)
    return {
        "rmin_um": point["rmin_um"],
        "horizontal_span_um": point["horizontal_span_um"],
        "label": point["label"],
        "samples": len(wavelengths),
        "wavelength_start_nm": wavelengths[0],
        "wavelength_stop_nm": wavelengths[-1],
        "center_wavelength_nm": center_nm,
        "center_transmission": center_transmission,
        "center_transmission_negative_db": None if center_transmission is None else _negative_db(center_transmission),
        "center_insertion_loss_db": None if center_transmission is None else _insertion_loss_db(center_transmission),
        "center_reflection": center_reflection,
        "center_reflection_negative_db": None if center_reflection is None else _negative_db(center_reflection),
        "max_sampled_insertion_loss_db": maximum_loss,
        "wavelength_of_max_sampled_insertion_loss_nm": maximum_loss_wavelength,
        "loss_threshold_dB": threshold_db,
        "sample_count_above_loss_threshold": threshold_count,
    }


def _summary_rows(summaries: list[dict[str, Any]]) -> list[dict[str, str]]:
    fields = [
        "rmin_um",
        "horizontal_span_um",
        "label",
        "samples",
        "wavelength_start_nm",
        "wavelength_stop_nm",
        "center_wavelength_nm",
        "center_transmission",
        "center_transmission_negative_db",
        "center_insertion_loss_db",
        "center_reflection",
        "center_reflection_negative_db",
        "max_sampled_insertion_loss_db",
        "wavelength_of_max_sampled_insertion_loss_nm",
        "loss_threshold_dB",
        "sample_count_above_loss_threshold",
    ]
    rows: list[dict[str, str]] = []
    for summary in summaries:
        row: dict[str, str] = {}
        for field in fields:
            value = summary[field]
            if value is None:
                row[field] = ""
            elif isinstance(value, str):
                row[field] = value
            else:
                row[field] = _text(float(value))
        rows.append(row)
    return rows


def _combined_rows(points: list[dict[str, Any]], wavelengths: list[float]) -> tuple[list[str], list[dict[str, str]]]:
    fields = ["wavelength_nm"]
    used: set[str] = set()
    for point in points:
        point["column_id"] = _safe_column_id(point["label"], used)
        prefix = point["column_id"]
        fields.extend(
            [
                f"{prefix}__transmission",
                f"{prefix}__transmission_negative_db",
                f"{prefix}__insertion_loss_db",
            ]
        )
        if point["rows"][0]["reflection"] is not None:
            fields.extend([f"{prefix}__reflection", f"{prefix}__reflection_negative_db"])
    rows: list[dict[str, str]] = []
    for index, wavelength in enumerate(wavelengths):
        row = {"wavelength_nm": _text(wavelength)}
        for point in points:
            prefix = point["column_id"]
            source = point["rows"][index]
            transmission = source["transmission"]
            row[f"{prefix}__transmission"] = _text(transmission)
            row[f"{prefix}__transmission_negative_db"] = _text(_negative_db(transmission))
            row[f"{prefix}__insertion_loss_db"] = _text(_insertion_loss_db(transmission))
            if source["reflection"] is not None:
                reflection = source["reflection"]
                row[f"{prefix}__reflection"] = _text(reflection)
                row[f"{prefix}__reflection_negative_db"] = _text(_negative_db(reflection))
        rows.append(row)
    return fields, rows


def _best_rows(points: list[dict[str, Any]], wavelengths: list[float]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for index, wavelength in enumerate(wavelengths):
        candidates: list[tuple[float, dict[str, Any]]] = []
        for point in points:
            loss = _insertion_loss_db(point["rows"][index]["transmission"])
            if not math.isnan(loss):
                candidates.append((loss, point))
        if candidates:
            loss, best = min(candidates, key=lambda item: item[0])
            rows.append(
                {
                    "wavelength_nm": _text(wavelength),
                    "best_label": best["label"],
                    "best_rmin_um": _text(best["rmin_um"]),
                    "best_horizontal_span_um": _text(best["horizontal_span_um"]),
                    "best_transmission": _text(best["rows"][index]["transmission"]),
                    "best_insertion_loss_db": _text(loss),
                }
            )
        else:
            rows.append(
                {
                    "wavelength_nm": _text(wavelength),
                    "best_label": "",
                    "best_rmin_um": "nan",
                    "best_horizontal_span_um": "nan",
                    "best_transmission": "nan",
                    "best_insertion_loss_db": "nan",
                }
            )
    return rows


def _manifest(config_path: Path, config: dict[str, Any], points: list[dict[str, Any]], summaries: list[dict[str, Any]], invalid: list[dict[str, Any]]) -> dict[str, Any]:
    point_entries = []
    for point, summary in zip(points, summaries):
        point_entries.append(
            {
                "label": point["label"],
                "rmin_um": point["rmin_um"],
                "horizontal_span_um": point["horizontal_span_um"],
                "source_csv": point["source_record"],
                "provenance": point["provenance"],
                "summary": {key: _json_number(value) for key, value in summary.items()},
            }
        )
    return {
        "tool": "summarize_sbend_spectra.py",
        "solver_calls": [],
        "source_config": file_record(config_path, config_path.parent),
        "data_semantics": {
            "transmission": config["transmission_semantic"],
            "reflection": config["reflection_semantic"],
            "warning": "该工具不从 port T 自动推断 S21 或 S11；端口/模式映射必须由 provenance 明确。",
        },
        "dB_definitions": {
            "negative_transmission_dB": "10*log10(power) for power>0; zero=-inf; negative=invalid",
            "insertion_loss_dB": "-10*log10(power) for power>0; zero=inf; negative=invalid",
            "numerical_floor_used": False,
        },
        "wavelength_grid_nm": {
            "center": config["center_wavelength_nm"],
            "tolerance": config["wavelength_tolerance_nm"],
            "samples": summaries[0]["samples"],
            "start": summaries[0]["wavelength_start_nm"],
            "stop": summaries[0]["wavelength_stop_nm"],
        },
        "loss_threshold_dB": config["loss_threshold_dB"],
        "points": point_entries,
        "invalid_negative_power_values": invalid,
        "result_status": "invalid_input_power" if invalid else "ok",
        "outputs": {
            "combined_spectra_csv": "combined_spectra.csv",
            "sweep_summary_csv": "sweep_summary.csv",
            "best_by_wavelength_csv": "best_by_wavelength.csv",
        },
        "limitations": [
            "该脚本是离线汇总，不构成 solver 已运行、端口设置正确、mesh 收敛或模式收敛的证据。",
            "输入必须来自原始逐点线性功率 CSV；不要从截图、固定 dB 地板或四舍五入 dB 曲线反推。",
        ],
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sweep_json", type=Path, help="宽谱扫描 CSV 清单 JSON。")
    parser.add_argument("--output-dir", required=True, type=Path, help="输出汇总文件的目录。")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    config_path = args.sweep_json.resolve()
    if not config_path.is_file():
        raise ValueError(f"扫描配置不存在：{config_path}")
    config = _validate_config(_read_config(config_path), config_path)
    points: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    for point in config["points"]:
        loaded, point_invalid = _read_point(point, config["columns"])
        points.append(loaded)
        for issue in point_invalid:
            invalid.append({"label": point["label"], "source_csv": str(point["csv"]), **issue})
    wavelengths = _assert_matching_grid(points, config["wavelength_tolerance_nm"])
    summaries = [
        _summarize_point(point, wavelengths, config["center_wavelength_nm"], config["loss_threshold_dB"])
        for point in points
    ]

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    combined_fields, combined_rows = _combined_rows(points, wavelengths)
    _write_csv(output_dir / "combined_spectra.csv", combined_fields, combined_rows)
    summary_fields = [
        "rmin_um",
        "horizontal_span_um",
        "label",
        "samples",
        "wavelength_start_nm",
        "wavelength_stop_nm",
        "center_wavelength_nm",
        "center_transmission",
        "center_transmission_negative_db",
        "center_insertion_loss_db",
        "center_reflection",
        "center_reflection_negative_db",
        "max_sampled_insertion_loss_db",
        "wavelength_of_max_sampled_insertion_loss_nm",
        "loss_threshold_dB",
        "sample_count_above_loss_threshold",
    ]
    _write_csv(output_dir / "sweep_summary.csv", summary_fields, _summary_rows(summaries))
    _write_csv(
        output_dir / "best_by_wavelength.csv",
        [
            "wavelength_nm",
            "best_label",
            "best_rmin_um",
            "best_horizontal_span_um",
            "best_transmission",
            "best_insertion_loss_db",
        ],
        _best_rows(points, wavelengths),
    )
    atomic_write_json(output_dir / "spectra_summary.json", _manifest(config_path, config, points, summaries, invalid))
    status = "invalid_input_power" if invalid else "ok"
    print(json.dumps({"output_dir": str(output_dir), "status": status, "points": len(points)}, ensure_ascii=False))
    return 2 if invalid else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(2)
