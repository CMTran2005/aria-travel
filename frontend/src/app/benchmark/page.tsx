"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ResponsiveContainer,
  ScatterChart,
  Scatter,
  XAxis,
  YAxis,
  ZAxis,
  CartesianGrid,
  Tooltip as RechartsTooltip,
  Legend,
  BarChart,
  Bar,
  Cell,
} from "recharts";
import {
  Activity,
  Award,
  BarChart3,
  Check,
  CheckCircle2,
  ChevronLeft,
  Clock,
  Copy,
  Download,
  FileSpreadsheet,
  FileText,
  Gauge,
  Loader2,
  Play,
  ShieldCheck,
  Sparkles,
  Zap,
} from "lucide-react";
import {
  BenchmarkAlgorithmRow,
  BenchmarkRunResponse,
  runBenchmark,
} from "@/lib/api";
import { ALL_PROVINCES_2025, REGIONS_DATA } from "@/lib/planConstants";
import HeaderSettings from "@/components/ui/HeaderSettings";
import { useAppSettings } from "@/context/AppSettingsContext";
import { useToast } from "@/components/ui/Toast";

const ALGO_COLORS: Record<string, string> = {
  greedy_nn: "#94a3b8", // slate-400
  ortools_tsptw: "#f59e0b", // amber-500
  weighted_sum_ortools: "#8b5cf6", // violet-500
  hybrid_nsga2: "#2563eb", // blue-600
};

type BarMetricKey =
  | "hypervolume"
  | "utility_diversity"
  | "total_distance_km"
  | "total_cost_usd"
  | "runtime_ms";

const BAR_METRIC_META: Record<
  BarMetricKey,
  { labelVi: string; labelEn: string; unit: string; better: "higher" | "lower" }
> = {
  hypervolume: {
    labelVi: "Hypervolume (HV)",
    labelEn: "Hypervolume (HV)",
    unit: "",
    better: "higher",
  },
  utility_diversity: {
    labelVi: "Utility & Diversity",
    labelEn: "Utility & Diversity",
    unit: " pts",
    better: "higher",
  },
  total_distance_km: {
    labelVi: "Quãng đường (km)",
    labelEn: "Distance (km)",
    unit: " km",
    better: "lower",
  },
  total_cost_usd: {
    labelVi: "Chi phí (USD)",
    labelEn: "Cost (USD)",
    unit: " $",
    better: "lower",
  },
  runtime_ms: {
    labelVi: "Thời gian chạy (ms)",
    labelEn: "Runtime (ms)",
    unit: " ms",
    better: "lower",
  },
};

function downloadTextFile(filename: string, content: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function buildCsvReport(data: BenchmarkRunResponse): string {
  const lines: string[] = [];
  lines.push("SECTION,Algorithm/Scenario,Hypervolume,ParetoSize,UtilityDiversity,DistanceKm,TravelMin,CostUSD,BudgetFeasible,TWFeasiblePct,WeatherRisk,RuntimeMs,StabilityPct,RiskReductionPct");
  for (const a of data.algorithms) {
    lines.push(
      [
        "ALGORITHM",
        `"${a.name.replace(/"/g, '""')}"`,
        a.hypervolume.toFixed(4),
        a.pareto_size,
        a.utility_diversity.toFixed(2),
        a.total_distance_km.toFixed(2),
        a.total_travel_minutes,
        a.total_cost_usd.toFixed(2),
        a.budget_feasible ? "YES" : "NO",
        a.time_window_feasible_pct.toFixed(1),
        a.weather_risk.toFixed(3),
        a.runtime_ms.toFixed(2),
        "",
        "",
      ].join(",")
    );
  }
  for (const r of data.replanning_benchmark) {
    lines.push(
      [
        "REPLANNING",
        `"${r.scenario_name.replace(/"/g, '""')}"`,
        "",
        "",
        "",
        r.delta_distance_km.toFixed(2),
        r.delta_minutes,
        r.delta_cost_usd.toFixed(2),
        "",
        "",
        "",
        r.replan_latency_ms.toFixed(2),
        r.stability_pct.toFixed(1),
        r.risk_reduction_pct.toFixed(1),
      ].join(",")
    );
  }
  return "\uFEFF" + lines.join("\n");
}

export default function BenchmarkPage() {
  const { t, formatMoney } = useAppSettings();
  const { success, error: toastError } = useToast();

  const [city, setCity] = useState<string>("TP. Đà Nẵng");
  const [numDays, setNumDays] = useState<number>(3);
  const [budgetUsd, setBudgetUsd] = useState<number>(150);
  const [budgetInput, setBudgetInput] = useState<string>("150");
  const [pace, setPace] = useState<"relaxed" | "balanced" | "packed">("balanced");

  const [loading, setLoading] = useState<boolean>(false);
  const [result, setResult] = useState<BenchmarkRunResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [scatterXAxis, setScatterXAxis] = useState<"distance_km" | "cost_usd">("distance_km");
  const [barMetric, setBarMetric] = useState<BarMetricKey>("hypervolume");
  const [copiedMd, setCopiedMd] = useState<boolean>(false);

  const handleRunBenchmark = useCallback(
    async (opts?: { city?: string; numDays?: number; budgetUsd?: number; pace?: "relaxed" | "balanced" | "packed" }) => {
      const effCity = opts?.city ?? city;
      const effDays = opts?.numDays ?? numDays;
      const effBudget = opts?.budgetUsd ?? budgetUsd;
      const effPace = opts?.pace ?? pace;

      setLoading(true);
      setErrorMsg(null);
      try {
        const res = await runBenchmark({
          city: effCity,
          num_days: effDays,
          budget_usd: effBudget,
          pace: effPace,
          use_osrm: false,
        });
        setResult(res);
      } catch (err: any) {
        const msg = err.message || "Không thể chạy thực nghiệm benchmark.";
        setErrorMsg(msg);
        toastError(t("Lỗi chạy Benchmark", "Benchmark error"), msg);
      } finally {
        setLoading(false);
      }
    },
    [city, numDays, budgetUsd, pace, toastError, t]
  );

  // Auto-run default benchmark once on initial mount
  useEffect(() => {
    handleRunBenchmark({ city: "TP. Đà Nẵng", numDays: 3, budgetUsd: 150, pace: "balanced" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const barData = useMemo(() => {
    if (!result) return [];
    return result.algorithms.map((a) => ({
      name: a.short_name,
      fullName: a.name,
      algorithm_id: a.algorithm_id,
      value: Number(a[barMetric]),
      hypervolume: a.hypervolume,
      utility_diversity: a.utility_diversity,
      total_distance_km: a.total_distance_km,
      total_cost_usd: a.total_cost_usd,
      runtime_ms: a.runtime_ms,
    }));
  }, [result, barMetric]);

  const handleExportCsv = () => {
    if (!result) return;
    const csv = buildCsvReport(result);
    const safeCity = result.config.city.replace(/\s+/g, "_").replace(/[^a-zA-Z0-9_\u00C0-\u024F\u1E00-\u1EFF]/g, "");
    downloadTextFile(`aria_benchmark_${safeCity}_${result.config.num_days}d.csv`, csv, "text/csv;charset=utf-8");
    success(t("Đã tải xuống báo cáo CSV", "CSV report downloaded"), "Sẵn sàng mở bằng Excel / Pandas.");
  };

  const handleExportMarkdown = () => {
    if (!result) return;
    const safeCity = result.config.city.replace(/\s+/g, "_").replace(/[^a-zA-Z0-9_\u00C0-\u024F\u1E00-\u1EFF]/g, "");
    downloadTextFile(
      `aria_benchmark_${safeCity}_${result.config.num_days}d.md`,
      result.markdown_report,
      "text/markdown;charset=utf-8"
    );
    success(t("Đã tải xuống báo cáo Markdown", "Markdown report downloaded"), "Dán trực tiếp vào báo cáo đồ án.");
  };

  const handleCopyMarkdown = async () => {
    if (!result) return;
    try {
      await navigator.clipboard.writeText(result.markdown_report);
      setCopiedMd(true);
      success(t("Đã sao chép bảng Markdown", "Markdown copied"), "Bạn có thể dán thẳng vào tài liệu báo cáo.");
      setTimeout(() => setCopiedMd(false), 2000);
    } catch {
      toastError(t("Không thể sao chép", "Copy failed"), "Trình duyệt không hỗ trợ Clipboard API.");
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 flex flex-col justify-between transition-colors duration-200">
      {/* Top Navbar */}
      <header className="w-full bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-6 py-4 flex items-center justify-between sticky top-0 z-50">
        <div className="flex items-center gap-3">
          <Link
            href="/"
            className="text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white transition flex items-center gap-1 text-xs font-semibold"
          >
            <ChevronLeft className="w-4 h-4" />
            <span>{t("Trang chủ", "Home")}</span>
          </Link>
          <span className="text-slate-300 dark:text-slate-700">|</span>
          <span className="text-xl font-black text-blue-600 dark:text-blue-400 tracking-tight">ARIA</span>
          <span className="text-xs bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 font-bold px-2.5 py-0.5 rounded-full flex items-center gap-1.5 border border-indigo-200 dark:border-indigo-800">
            <BarChart3 className="w-3.5 h-3.5" />
            <span>{t("Đánh giá Thực nghiệm (Benchmark)", "Academic Benchmark")}</span>
          </span>
        </div>

        <div className="flex items-center gap-2.5">
          <Link
            href="/plan"
            className="text-xs font-bold px-3.5 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white transition shadow-xs"
          >
            {t("Lập kế hoạch AI", "AI Planner")}
          </Link>
          <HeaderSettings />
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto p-4 sm:p-6 lg:p-8 space-y-6">
        {/* Hero Banner */}
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-6 shadow-xs flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="inline-flex items-center gap-1.5 text-[11px] font-extrabold uppercase tracking-wider text-indigo-600 dark:text-indigo-400 bg-indigo-50 dark:bg-indigo-950/50 px-2.5 py-0.5 rounded border border-indigo-200 dark:border-indigo-800">
              <Award className="w-3.5 h-3.5" />
              <span>MO-TOPTW &amp; Real-Time Adaptive Replanning Evaluation</span>
            </div>
            <h1 className="text-2xl sm:text-3xl font-black tracking-tight text-slate-900 dark:text-white">
              {t("Bảng Thực nghiệm So sánh 4 Thuật toán", "4-Algorithm Quantitative Benchmark Dashboard")}
            </h1>
            <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 max-w-3xl">
              {t(
                "So sánh trực tiếp Greedy Nearest-Neighbor, OR-Tools TSPTW đơn mục tiêu, Weighted-Sum OR-Tools và thuật toán đề xuất Hybrid NSGA-II (MO-TOPTW) trên cùng tập dữ liệu 34 tỉnh/thành (2025) kèm thực nghiệm tái lập thích ứng 3 kịch bản.",
                "Direct empirical comparison of Greedy NN, Single-Objective OR-Tools TSPTW, Weighted-Sum OR-Tools, and Hybrid NSGA-II (MO-TOPTW) on Vietnam's 34-province dataset plus 3 real-time replanning scenarios."
              )}
            </p>
          </div>

          {result && (
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={handleExportCsv}
                className="px-3.5 py-2 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 text-white flex items-center gap-1.5 transition shadow-xs"
              >
                <FileSpreadsheet className="w-3.5 h-3.5" />
                <span>{t("Xuất CSV", "Export CSV")}</span>
              </button>
              <button
                type="button"
                onClick={handleExportMarkdown}
                className="px-3.5 py-2 rounded-xl text-xs font-bold bg-slate-900 hover:bg-slate-800 dark:bg-slate-100 dark:hover:bg-white dark:text-slate-900 text-white flex items-center gap-1.5 transition shadow-xs"
              >
                <Download className="w-3.5 h-3.5" />
                <span>{t("Xuất Markdown", "Export MD")}</span>
              </button>
              <button
                type="button"
                onClick={handleCopyMarkdown}
                className="px-3 py-2 rounded-xl text-xs font-bold bg-white dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700 flex items-center gap-1.5 transition"
              >
                {copiedMd ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
                <span>{copiedMd ? t("Đã chép", "Copied") : t("Copy bảng MD", "Copy MD")}</span>
              </button>
            </div>
          )}
        </div>

        {/* Experiment Controls */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const parsed = Number(budgetInput);
            const clamped = Number.isFinite(parsed) ? Math.min(5000, Math.max(20, Math.round(parsed))) : 150;
            setBudgetUsd(clamped);
            setBudgetInput(String(clamped));
            handleRunBenchmark({ budgetUsd: clamped });
          }}
          className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-xs grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-12 gap-4 items-end"
        >
          <div className="lg:col-span-4 space-y-1.5">
            <label className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              {t(`Tỉnh / Thành phố (${ALL_PROVINCES_2025.length} tỉnh 2025)`, `Province (${ALL_PROVINCES_2025.length} Provinces)`)}
            </label>
            <select
              value={city}
              onChange={(e) => setCity(e.target.value)}
              className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-xs font-semibold text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-600"
            >
              {REGIONS_DATA.map((reg) => (
                <optgroup key={reg.id} label={reg.name}>
                  {reg.cities.map((c) => (
                    <option key={c.name} value={c.name}>
                      {c.name}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </div>

          <div className="lg:col-span-2 space-y-1.5">
            <label className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              {t("Số ngày (2–5)", "Duration (2–5d)")}
            </label>
            <div className="grid grid-cols-4 gap-1.5">
              {[2, 3, 4, 5].map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setNumDays(d)}
                  className={`py-2 rounded-xl text-xs font-bold border transition ${
                    numDays === d
                      ? "bg-blue-600 text-white border-blue-600 shadow-xs"
                      : "bg-slate-50 dark:bg-slate-800 text-slate-700 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-blue-400"
                  }`}
                >
                  {d}N
                </button>
              ))}
            </div>
          </div>

          <div className="lg:col-span-2 space-y-1.5">
            <label className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              {t("Ngân sách (USD)", "Budget (USD)")}
            </label>
            <input
              type="number"
              min={20}
              max={5000}
              step={10}
              value={budgetInput}
              onChange={(e) => setBudgetInput(e.target.value)}
              onBlur={() => {
                const parsed = Number(budgetInput);
                const clamped = Number.isFinite(parsed) && budgetInput.trim() !== ""
                  ? Math.min(5000, Math.max(20, Math.round(parsed)))
                  : 150;
                setBudgetUsd(clamped);
                setBudgetInput(String(clamped));
              }}
              className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-xs font-bold text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-600"
            />
          </div>

          <div className="lg:col-span-2 space-y-1.5">
            <label className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              {t("Nhịp độ (Pace)", "Travel Pace")}
            </label>
            <select
              value={pace}
              onChange={(e) => setPace(e.target.value as "relaxed" | "balanced" | "packed")}
              className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-xs font-semibold text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-600"
            >
              <option value="relaxed">{t("Thư giãn (Relaxed)", "Relaxed")}</option>
              <option value="balanced">{t("Cân bằng (Balanced)", "Balanced")}</option>
              <option value="packed">{t("Dày đặc (Packed)", "Packed")}</option>
            </select>
          </div>

          <div className="lg:col-span-2">
            <button
              type="submit"
              disabled={loading}
              className="w-full py-2.5 px-4 rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-700 hover:to-indigo-700 text-white text-xs font-extrabold flex items-center justify-center gap-2 shadow-sm transition active:scale-95 disabled:opacity-60"
            >
              {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
              <span>{loading ? t("Đang chạy...", "Running...") : t("Chạy Thực Nghiệm", "Run Benchmark")}</span>
            </button>
          </div>
        </form>

        {errorMsg && (
          <div className="p-4 rounded-2xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 text-xs text-rose-700 dark:text-rose-300 font-semibold">
            {errorMsg}
          </div>
        )}

        {loading && !result && (
          <div className="py-20 text-center bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 space-y-3">
            <Loader2 className="w-8 h-8 animate-spin text-blue-600 mx-auto" />
            <div className="text-sm font-extrabold text-slate-800 dark:text-slate-100">
              {t("Đang thực thi 4 thuật toán & 3 kịch bản tái lập...", "Executing 4 algorithms & 3 replanning scenarios...")}
            </div>
            <p className="text-xs text-slate-500">
              Greedy NN • OR-Tools TSPTW • Weighted-Sum OR-Tools • Hybrid NSGA-II (MO-TOPTW)
            </p>
          </div>
        )}

        {result && (
          <>
            {/* Top 4 KPI Summary Cards */}
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              <div className="bg-white dark:bg-slate-900 rounded-2xl border border-blue-200 dark:border-blue-800/70 p-4 shadow-xs">
                <div className="flex items-center justify-between text-[11px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                  <span>Hybrid NSGA-II Hypervolume</span>
                  <Sparkles className="w-4 h-4 text-blue-600" />
                </div>
                <div className="text-2xl font-black text-blue-600 dark:text-blue-400 mt-1.5 tabular-nums">
                  {result.summary_highlights.nsga2_hypervolume.toFixed(4)}
                </div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-1">
                  Pareto Size: <strong>{result.summary_highlights.nsga2_pareto_size}</strong> nghiệm không bị trội
                </div>
              </div>

              <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-xs">
                <div className="flex items-center justify-between text-[11px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                  <span>{t("Thuật toán HV cao nhất", "Top Hypervolume")}</span>
                  <Award className="w-4 h-4 text-violet-600" />
                </div>
                <div className="text-sm font-black text-slate-900 dark:text-white mt-2 line-clamp-1">
                  {result.summary_highlights.best_hypervolume_algorithm}
                </div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-1.5">
                  {result.config.city} • {result.config.num_days}N • {result.config.candidate_pois_count} POIs
                </div>
              </div>

              <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-xs">
                <div className="flex items-center justify-between text-[11px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                  <span>{t("Độ ổn định tái lập TB", "Avg Replan Stability")}</span>
                  <ShieldCheck className="w-4 h-4 text-teal-600" />
                </div>
                <div className="text-2xl font-black text-teal-600 dark:text-teal-400 mt-1.5 tabular-nums">
                  {result.summary_highlights.avg_replan_stability_pct.toFixed(1)}%
                </div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-1">
                  Jaccard Minimal Perturbation (3 kịch bản)
                </div>
              </div>

              <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-4 shadow-xs">
                <div className="flex items-center justify-between text-[11px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                  <span>{t("Độ trễ tái lập TB", "Avg Replan Latency")}</span>
                  <Zap className="w-4 h-4 text-amber-500" />
                </div>
                <div className="text-2xl font-black text-amber-600 dark:text-amber-400 mt-1.5 tabular-nums">
                  {result.summary_highlights.avg_replan_latency_ms.toFixed(1)} ms
                </div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-1">
                  Đáp ứng thời gian thực (&lt; 500 ms)
                </div>
              </div>
            </div>

            {/* Charts Row: Pareto Front Scatter + Multi-Metric Bar Chart */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
              {/* Pareto Front Scatter Chart */}
              <div className="lg:col-span-6 bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-xs space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-extrabold text-slate-900 dark:text-white flex items-center gap-1.5">
                      <Activity className="w-4 h-4 text-blue-600" />
                      <span>{t("Biểu đồ Biên Pareto 4 Thuật toán", "4-Algorithm Pareto Front Scatter")}</span>
                    </h2>
                    <p className="text-[11px] text-slate-500 dark:text-slate-400">
                      {t("Góc trên bên trái = Trải nghiệm cao hơn & Di chuyển/Chi phí thấp hơn", "Top-left = Higher Utility & Lower Distance/Cost")}
                    </p>
                  </div>
                  <div className="inline-flex rounded-lg border border-slate-200 dark:border-slate-700 p-0.5 bg-slate-50 dark:bg-slate-800 text-[11px] font-bold">
                    <button
                      type="button"
                      onClick={() => setScatterXAxis("distance_km")}
                      className={`px-2.5 py-1 rounded-md transition ${
                        scatterXAxis === "distance_km"
                          ? "bg-white dark:bg-slate-700 text-blue-600 dark:text-blue-300 shadow-2xs"
                          : "text-slate-500"
                      }`}
                    >
                      Quãng đường (km)
                    </button>
                    <button
                      type="button"
                      onClick={() => setScatterXAxis("cost_usd")}
                      className={`px-2.5 py-1 rounded-md transition ${
                        scatterXAxis === "cost_usd"
                          ? "bg-white dark:bg-slate-700 text-blue-600 dark:text-blue-300 shadow-2xs"
                          : "text-slate-500"
                      }`}
                    >
                      Chi phí ($)
                    </button>
                  </div>
                </div>

                <div className="h-[320px] w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <ScatterChart margin={{ top: 12, right: 16, bottom: 20, left: 4 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" opacity={0.6} />
                      <XAxis
                        type="number"
                        dataKey={scatterXAxis}
                        name={scatterXAxis === "distance_km" ? t("Quãng đường (km)", "Distance (km)") : t("Chi phí (USD)", "Cost (USD)")}
                        unit={scatterXAxis === "distance_km" ? " km" : " $"}
                        tick={{ fontSize: 11 }}
                      />
                      <YAxis
                        type="number"
                        dataKey="utility_diversity"
                        name="Utility + Diversity"
                        tick={{ fontSize: 11 }}
                        domain={["auto", "auto"]}
                      />
                      <ZAxis type="number" dataKey="total_pois" range={[70, 220]} name="Số điểm" />
                      <RechartsTooltip
                        cursor={{ strokeDasharray: "3 3" }}
                        content={({ active, payload }) => {
                          if (!active || !payload || payload.length === 0) return null;
                          const pt = payload[0]?.payload;
                          if (!pt) return null;
                          return (
                            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl p-2.5 shadow-lg text-[11px] space-y-1">
                              <div className="font-extrabold text-slate-900 dark:text-white">
                                {pt.algorithm_name} — {pt.label}
                              </div>
                              <div>Utility + Diversity: <strong>{pt.utility_diversity}</strong></div>
                              <div>Quãng đường: <strong>{pt.distance_km} km</strong></div>
                              <div>{t("Chi phí", "Cost")}: <strong>${pt.cost_usd}</strong> ({formatMoney(pt.cost_usd * 25000)})</div>
                              <div>Rủi ro thời tiết: <strong>{pt.weather_risk}</strong> • {pt.total_pois} POIs</div>
                            </div>
                          );
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      {result.algorithms.map((algo: BenchmarkAlgorithmRow) => (
                        <Scatter
                          key={algo.algorithm_id}
                          name={algo.short_name}
                          data={algo.pareto_points}
                          fill={ALGO_COLORS[algo.algorithm_id] || "#3b82f6"}
                        />
                      ))}
                    </ScatterChart>
                  </ResponsiveContainer>
                </div>
              </div>

              {/* Comparison Bar Chart */}
              <div className="lg:col-span-6 bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-5 shadow-xs space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-extrabold text-slate-900 dark:text-white flex items-center gap-1.5">
                      <Gauge className="w-4 h-4 text-indigo-600" />
                      <span>{t("So sánh Chỉ số Định lượng", "Metric Comparison Bar Chart")}</span>
                    </h2>
                    <p className="text-[11px] text-slate-500 dark:text-slate-400">
                      {BAR_METRIC_META[barMetric].labelVi} (
                      {BAR_METRIC_META[barMetric].better === "higher"
                        ? t("Càng cao càng tốt", "Higher is better")
                        : t("Càng thấp càng tốt", "Lower is better")}
                      )
                    </p>
                  </div>
                </div>

                {/* Metric Selector Pills */}
                <div className="flex flex-wrap gap-1.5">
                  {(Object.keys(BAR_METRIC_META) as BarMetricKey[]).map((key) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setBarMetric(key)}
                      className={`px-2.5 py-1 rounded-lg text-[11px] font-bold border transition ${
                        barMetric === key
                          ? "bg-indigo-600 text-white border-indigo-600"
                          : "bg-slate-50 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-indigo-400"
                      }`}
                    >
                      {BAR_METRIC_META[key].labelVi}
                    </button>
                  ))}
                </div>

                <div className="h-[275px] w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={barData} margin={{ top: 10, right: 16, bottom: 8, left: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" opacity={0.6} />
                      <XAxis dataKey="name" tick={{ fontSize: 11, fontWeight: 600 }} />
                      <YAxis tick={{ fontSize: 11 }} />
                      <RechartsTooltip
                        content={({ active, payload }) => {
                          if (!active || !payload || payload.length === 0) return null;
                          const row = payload[0]?.payload;
                          if (!row) return null;
                          return (
                            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl p-2.5 shadow-lg text-[11px]">
                              <div className="font-extrabold text-slate-900 dark:text-white">{row.fullName}</div>
                              <div className="mt-1">
                                {BAR_METRIC_META[barMetric].labelVi}:{" "}
                                <strong className="text-blue-600 dark:text-blue-400">
                                  {barMetric === "hypervolume" ? row.value.toFixed(4) : row.value}
                                  {BAR_METRIC_META[barMetric].unit}
                                </strong>
                              </div>
                            </div>
                          );
                        }}
                      />
                      <Bar dataKey="value" radius={[8, 8, 0, 0]} maxBarSize={64}>
                        {barData.map((entry) => (
                          <Cell
                            key={entry.algorithm_id}
                            fill={ALGO_COLORS[entry.algorithm_id] || "#3b82f6"}
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </div>

            {/* Table 1: Full 4-Algorithm Academic Table */}
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 overflow-hidden shadow-xs">
              <div className="px-5 py-4 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between">
                <h2 className="text-sm font-extrabold text-slate-900 dark:text-white flex items-center gap-2">
                  <FileText className="w-4 h-4 text-blue-600" />
                  <span>{t("Bảng 1 — So sánh Chi tiết 4 Thuật toán Tối ưu Lịch trình", "Table 1 — Detailed 4-Algorithm Comparison")}</span>
                </h2>
                <span className="text-[11px] font-semibold text-slate-400">
                  Shared-Reference 4D Hypervolume • Open-Path TW Evaluator
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-slate-50 dark:bg-slate-800/70 text-[11px] uppercase tracking-wider text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800">
                      <th className="py-3 px-4 font-bold">Thuật toán</th>
                      <th className="py-3 px-3 font-bold text-right">Hypervolume (HV)</th>
                      <th className="py-3 px-3 font-bold text-right">Pareto Size</th>
                      <th className="py-3 px-3 font-bold text-right">Utility + Div</th>
                      <th className="py-3 px-3 font-bold text-right">Quãng đường</th>
                      <th className="py-3 px-3 font-bold text-right">Chi phí</th>
                      <th className="py-3 px-3 font-bold text-center">Ngân sách</th>
                      <th className="py-3 px-3 font-bold text-right">TW Feasible</th>
                      <th className="py-3 px-3 font-bold text-right">Weather Risk</th>
                      <th className="py-3 px-4 font-bold text-right">Runtime</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {result.algorithms.map((a) => (
                      <tr
                        key={a.algorithm_id}
                        className={
                          a.is_proposed
                            ? "bg-blue-50/60 dark:bg-blue-950/30 font-semibold"
                            : "hover:bg-slate-50/70 dark:hover:bg-slate-800/30"
                        }
                      >
                        <td className="py-3 px-4">
                          <div className="flex items-center gap-2">
                            <span
                              className="w-2.5 h-2.5 rounded-full shrink-0"
                              style={{ backgroundColor: ALGO_COLORS[a.algorithm_id] }}
                            />
                            <span className="font-bold text-slate-900 dark:text-white">{a.name}</span>
                            {a.is_proposed && (
                              <span className="text-[10px] font-black px-1.5 py-0.5 rounded bg-blue-600 text-white">
                                Đề xuất
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="py-3 px-3 text-right font-black text-blue-600 dark:text-blue-400 tabular-nums">
                          {a.hypervolume.toFixed(4)}
                        </td>
                        <td className="py-3 px-3 text-right tabular-nums font-bold">{a.pareto_size}</td>
                        <td className="py-3 px-3 text-right tabular-nums">{a.utility_diversity.toFixed(2)}</td>
                        <td className="py-3 px-3 text-right tabular-nums">{a.total_distance_km.toFixed(2)} km</td>
                        <td className="py-3 px-3 text-right tabular-nums">${a.total_cost_usd.toFixed(2)}</td>
                        <td className="py-3 px-3 text-center">
                          {a.budget_feasible ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300">
                              <CheckCircle2 className="w-3 h-3" />
                              Đạt
                            </span>
                          ) : (
                            <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-100 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300">
                              Vượt
                            </span>
                          )}
                        </td>
                        <td className="py-3 px-3 text-right tabular-nums font-bold text-emerald-600 dark:text-emerald-400">
                          {a.time_window_feasible_pct.toFixed(1)}%
                        </td>
                        <td className="py-3 px-3 text-right tabular-nums">{a.weather_risk.toFixed(3)}</td>
                        <td className="py-3 px-4 text-right tabular-nums text-slate-500 dark:text-slate-400">
                          {a.runtime_ms.toFixed(1)} ms
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Table 2: 3-Scenario Adaptive Replanning Benchmark */}
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 overflow-hidden shadow-xs">
              <div className="px-5 py-4 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between">
                <h2 className="text-sm font-extrabold text-slate-900 dark:text-white flex items-center gap-2">
                  <Clock className="w-4 h-4 text-teal-600" />
                  <span>{t("Bảng 2 — Thực nghiệm Tái lập Thích ứng Thời gian thực (3 Kịch bản)", "Table 2 — Real-Time Adaptive Replanning Benchmark")}</span>
                </h2>
                <span className="text-[11px] font-semibold text-slate-400">
                  Adaptive MO-Replanner • Cross-Day Swap &amp; Jaccard Stability
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-slate-50 dark:bg-slate-800/70 text-[11px] uppercase tracking-wider text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800">
                      <th className="py-3 px-4 font-bold">Kịch bản sự cố</th>
                      <th className="py-3 px-3 font-bold text-right">Replan Latency</th>
                      <th className="py-3 px-3 font-bold text-right">Stability (Jaccard)</th>
                      <th className="py-3 px-3 font-bold text-right">Giảm rủi ro</th>
                      <th className="py-3 px-3 font-bold text-right">Δ Quãng đường</th>
                      <th className="py-3 px-3 font-bold text-right">Δ Chi phí</th>
                      <th className="py-3 px-4 font-bold">Giải thích XAI</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {result.replanning_benchmark.map((sc) => (
                      <tr key={sc.scenario_id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/30">
                        <td className="py-3 px-4 font-bold text-slate-900 dark:text-white whitespace-nowrap">
                          {sc.scenario_name}
                          {sc.swapped_cross_day_count > 0 && (
                            <span className="ml-2 text-[10px] font-bold px-1.5 py-0.5 rounded bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300">
                              {sc.swapped_cross_day_count} Cross-Day Swap
                            </span>
                          )}
                        </td>
                        <td className="py-3 px-3 text-right font-bold text-amber-600 dark:text-amber-400 tabular-nums">
                          {sc.replan_latency_ms.toFixed(2)} ms
                        </td>
                        <td className="py-3 px-3 text-right font-black text-teal-600 dark:text-teal-400 tabular-nums">
                          {sc.stability_pct.toFixed(1)}%
                        </td>
                        <td className="py-3 px-3 text-right font-bold text-sky-600 dark:text-sky-400 tabular-nums">
                          {sc.risk_reduction_pct.toFixed(1)}%
                        </td>
                        <td className="py-3 px-3 text-right tabular-nums">
                          {sc.delta_distance_km > 0 ? "+" : ""}
                          {sc.delta_distance_km.toFixed(2)} km
                        </td>
                        <td className="py-3 px-3 text-right tabular-nums">
                          {sc.delta_cost_usd > 0 ? "+" : ""}${sc.delta_cost_usd.toFixed(2)}
                        </td>
                        <td className="py-3 px-4 text-[11px] text-slate-600 dark:text-slate-300 max-w-md">
                          {sc.xai_explanation}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        )}
      </main>

      <footer className="text-center py-4 text-xs text-slate-400 border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
        ARIA Benchmark Suite © 2026 • Hybrid NSGA-II (MO-TOPTW) vs OR-Tools TSPTW vs Weighted-Sum vs Greedy NN
      </footer>
    </div>
  );
}
