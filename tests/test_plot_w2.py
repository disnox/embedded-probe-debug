"""Tests for Style B-Blueprint (pure W2) waveform plotting upgrades."""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import plot_waveforms  # noqa: E402


@unittest.skipUnless(importlib.util.find_spec("matplotlib"), "matplotlib required")
class PlotWaveformsW2Tests(unittest.TestCase):
    def test_w2_header_auto_stats_gap_and_shared_legend(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            csv_path = root / "cap.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time_s", "ref", "pi", "dob", "leso"])
                # Include a deliberate 0.05 s gap between t=0.04 and t=0.09
                times = [0.00, 0.01, 0.02, 0.03, 0.04, 0.09, 0.10, 0.11]
                for i, t in enumerate(times):
                    w.writerow([t, 40.0, 38.0 + 0.5 * i, 39.2 + 0.2 * i, 35.0 + 1.1 * i])

            # Mode 1: per-panel frameless top-row legend + header + auto_stats + gap tint
            cfg1 = {
                "title": "实板对比测试",
                "meta": "HC32F448 · 100 Hz · 1 gap",
                "auto_stats": True,
                "time": {"column": "time_s", "unit": "s", "label": "时间", "max_gap_s": 0.025},
                "panels": [
                    {"title": "基准响应", "label": "角速度", "unit": "rad/s", "series": [{"column": "pi", "label": "PI"}]},
                    {"title": "扰动观测", "label": "角速度", "unit": "rad/s", "series": [{"column": "dob", "label": "PI+DOB"}]},
                ],
            }
            out1 = root / "per_panel"
            plot_waveforms.render(cfg1, csv_path, out1, None, None)
            for ext in (".png", ".svg", ".csv"):
                self.assertTrue((root / f"per_panel{ext}").exists())

            # Mode 2: shared figure-level top frameless legend across 2x2 panels
            cfg2 = {
                "shared_legend": True,
                "time": {"column": "time_s", "unit": "s", "label": "时间", "max_gap_s": 0.025},
                "panels": [
                    {
                        "title": "工况 A", "label": "角速度", "unit": "rad/s",
                        "series": [
                            {"column": "ref", "label": "速度给定", "role": "reference"},
                            {"column": "pi", "label": "基础 PI", "role": "secondary"},
                            {"column": "dob", "label": "PI+DOB", "role": "comparison"},
                            {"column": "leso", "label": "基准 LESO", "role": "auxiliary"},
                        ],
                    },
                    {
                        "title": "工况 B", "label": "角速度", "unit": "rad/s",
                        "series": [
                            {"column": "ref", "label": "速度给定", "role": "reference"},
                            {"column": "pi", "label": "基础 PI", "role": "secondary"},
                            {"column": "dob", "label": "PI+DOB", "role": "comparison"},
                        ],
                    },
                    {
                        "title": "稳态窗口", "label": "角速度", "unit": "rad/s",
                        "series": [
                            {"column": "pi", "label": "基础 PI", "role": "secondary"},
                            {"column": "dob", "label": "PI+DOB", "role": "comparison"},
                        ],
                    },
                    {
                        "title": "谐波对照", "label": "角速度", "unit": "rad/s",
                        "series": [
                            {"column": "pi", "label": "基础 PI", "role": "secondary"},
                            {"column": "dob", "label": "PI+DOB", "role": "comparison"},
                        ],
                    },
                ],
            }
            out2 = root / "shared_2x2"
            plot_waveforms.render(cfg2, csv_path, out2, None, None)
            for ext in (".png", ".svg", ".csv"):
                self.assertTrue((root / f"shared_2x2{ext}").exists())

            # Mode 3: Fused mixed 2x2 (multi-series row + single-series row + explicit show_legend)
            cfg3 = {
                "time": {"column": "time_s", "unit": "s", "label": "时间", "max_gap_s": 0.025},
                "panels": [
                    {
                        "title": "跟踪对比", "label": "角速度", "unit": "rad/s",
                        "series": [
                            {"column": "ref", "label": "给定", "role": "reference"},
                            {"column": "pi", "label": "实测", "role": "primary"},
                        ],
                    },
                    {"title": "单通道同行", "label": "角速度", "unit": "rad/s", "series": [{"column": "dob", "label": "dob"}]},
                    {"title": "单通道去冗余", "label": "角速度", "unit": "rad/s", "series": [{"column": "leso", "label": "leso"}]},
                    {
                        "title": "显式图例", "label": "角速度", "unit": "rad/s",
                        "show_legend": True,
                        "series": [{"column": "pi", "label": "PI"}],
                    },
                ],
            }
            out3 = root / "fused_mixed"
            plot_waveforms.render(cfg3, csv_path, out3, None, None)
            for ext in (".png", ".svg", ".csv"):
                self.assertTrue((root / f"fused_mixed{ext}").exists())

            # Mode 4: Wrapped angle defaults to vertical 0-2pi connection line
            ang_csv = root / "ang.csv"
            with ang_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time_s", "ang"])
                for i in range(12):
                    w.writerow([f"{i * 0.01:.3f}", f"{(0.5 + i * 1.1) % 6.283185307179586:.6f}"])
            cfg4 = {
                "time": {"column": "time_s", "unit": "s", "label": "时间", "max_gap_s": 0.025},
                "panels": [
                    {
                        "title": "电角度回绕", "label": "电角度", "unit": "rad",
                        "kind": "wrapped", "period": 6.283185307179586,
                        "series": [{"column": "ang"}],
                    },
                ],
            }
            out4 = root / "wrapped_vertical"
            plot_waveforms.render(cfg4, ang_csv, out4, None, None)
            for ext in (".png", ".svg", ".csv"):
                self.assertTrue((root / f"wrapped_vertical{ext}").exists())

    def test_shared_legend_ncol_balances_single_and_multi_row(self):
        self.assertEqual(
            plot_waveforms._shared_legend_ncol(["速度给定", "基准 LESO", "仅基础 PI", "基础 PI+DOB", "完整补偿方案"]),
            5,
        )
        self.assertEqual(
            plot_waveforms._shared_legend_ncol([f"Controller Scheme {i}" for i in range(6)]),
            3,
        )

    def test_panel_legend_ncol_wraps_cleanly_within_subplot(self):
        self.assertEqual(plot_waveforms._panel_legend_ncol(["MOS 0", "MOS 1"], 2), 2)
        self.assertEqual(plot_waveforms._panel_legend_ncol(["仅基础 PI", "基础 PI+DOB", "完整补偿方案"], 2), 3)
        self.assertEqual(
            plot_waveforms._panel_legend_ncol(["速度给定", "基准 LESO", "仅基础 PI", "基础 PI+DOB", "完整补偿方案"], 2),
            3,
        )


if __name__ == "__main__":
    unittest.main()
