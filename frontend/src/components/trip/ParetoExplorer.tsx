"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  ResponsiveContainer,
  ScatterChart,
  Scatter,
  XAxis,
  YAxis,
  ZAxis,
  CartesianGrid,
  Tooltip as RechartsTooltip,
  Cell,
  RadarChart,
  PolarGrid,
  PolarAngleAxis,
  PolarRadiusAxis,
  Radar,
  Legend,
} from "recharts";
import {
  Sparkles,
  SlidersHorizontal,
  Route,
  Wallet,
  ShieldCheck,
  CheckCircle2,
  Compass,
  Gauge,
  RefreshCw,
} from "lucide-react";
import { ObjectiveWeights, ParetoSolution } from "@/lib/api";
import { useAppSettings } from "@/context/AppSettingsContext";

interface ParetoExplorerProps {
  paretoSolutions: ParetoSolution[];
  selectedSolutionId?: string | null;
  initialWeights?: ObjectiveWeights | null;
  hypervolume?: number;
  selecting?: boolean;
  onSelectSolution: (solutionId: string) => void | Promise<void>;
  onSelectByWeights: (weights: ObjectiveWeights) => void | Promise<void>;
}

const DEFAULT_W: ObjectiveWeights = {
  experience: 0.35,
  travel: 0.25,
  cost: 0.2,
  comfort: 0.2,
};

const SOLUTION_COLORS: Record<string, string> = {
  knee_balanced: "#2563eb", // blue-600
  max_experience: "#7c3aed", // violet-600
  min_cost: "#059669", // emerald-600
  min_travel: "#d97706", // amber-600
  weather_safe: "#0891b2", // cyan-600
};

const WEIGHT_SLIDER_CONFIG: {
  key: keyof ObjectiveWeights;
  labelVi: string;
  labelEn: string;
  accent: string;
  dotColor: string;
}[] = [
  {
    key: "experience",
    labelVi: "Trải nghiệm & Đa dạng",
    labelEn: "Experience & Diversity",
    accent: "accent-blue-600",
    dotColor: "bg-blue-600",
  },
  {
    key: "travel",
    labelVi: "Ít di chuyển",
    labelEn: "Less Travel",
    accent: "accent-amber-600",
    dotColor: "bg-amber-600",
  },
  {
    key: "cost",
    labelVi: "Tiết kiệm chi phí",
    labelEn: "Budget Saving",
    accent: "accent-emerald-600",
    dotColor: "bg-emerald-600",
  },
  {
    key: "comfort",
    labelVi: "Thoải mái & Thời tiết",
    labelEn: "Weather & Comfort",
    accent: "accent-cyan-600",
    dotColor: "bg-cyan-600",
  },
];

function computeLocalTopsisBestId(
  solutions: ParetoSolution[],
  weights: ObjectiveWeights
): string | null {
  if (!solutions.length) return null;
  if (solutions.length === 1) return solutions[0].solution_id;

  const keys: (keyof ObjectiveWeights)[] = ["experience", "travel", "cost", "comfort"];
  const raw = keys.map((k) => Math.max(0, Number(weights[k] ?? 0)));
  const sum = raw.reduce((a, b) => a + b, 0);
  const w = sum > 1e-6 ? raw.map((v) => v / sum) : [0.35, 0.25, 0.2, 0.2];

  const rawScores = solutions.map((s) =>
    keys.map((k) => Number(s.normalized_scores?.[k] ?? 50))
  );
  const usePctScale = rawScores.some((row) => row.some((v) => v > 1));
  const scores = rawScores.map((row) =>
    row.map((v) => Math.max(0, Math.min(1, usePctScale ? v / 100 : v)))
  );

  const weighted = scores.map((row) => row.map((v, j) => v * w[j]));
  const idealBest = keys.map((_, j) => Math.max(...weighted.map((r) => r[j])));
  const idealWorst = keys.map((_, j) => Math.min(...weighted.map((r) => r[j])));

  let bestId = solutions[0].solution_id;
  let bestScore = -1e9;

  for (let i = 0; i < solutions.length; i++) {
    let dPos = 0;
    let dNeg = 0;
    let cheb = 0;
    let wSum = 0;
    for (let j = 0; j < 4; j++) {
      dPos += (weighted[i][j] - idealBest[j]) ** 2;
      dNeg += (weighted[i][j] - idealWorst[j]) ** 2;
      cheb = Math.max(cheb, w[j] * (1 - scores[i][j]));
      wSum += w[j] * scores[i][j];
    }
    const topsis = Math.sqrt(dNeg) / (Math.sqrt(dPos) + Math.sqrt(dNeg) + 1e-9);
    const combined = 0.55 * topsis + 0.3 * wSum - 0.15 * cheb;
    if (combined > bestScore) {
      bestScore = combined;
      bestId = solutions[i].solution_id;
    }
  }
  return bestId;
}

export default function ParetoExplorer({
  paretoSolutions,
  selectedSolutionId,
  initialWeights,
  hypervolume = 0,
  selecting = false,
  onSelectSolution,
  onSelectByWeights,
}: ParetoExplorerProps) {
  const { t, formatMoney } = useAppSettings();
  const [weights, setWeights] = useState<ObjectiveWeights>(initialWeights || DEFAULT_W);
  const [scatterXAxis, setScatterXAxis] = useState<"distance" | "cost">("distance");
  const [compareId, setCompareId] = useState<string>("knee_balanced");

  useEffect(() => {
    if (initialWeights) {
      setWeights({
        experience: Number(initialWeights.experience ?? 0.35),
        travel: Number(initialWeights.travel ?? 0.25),
        cost: Number(initialWeights.cost ?? 0.2),
        comfort: Number(initialWeights.comfort ?? 0.2),
      });
    }
  }, [initialWeights]);

  const activeSolution = useMemo(() => {
    if (!paretoSolutions?.length) return null;
    return (
      paretoSolutions.find((s) => s.solution_id === selectedSolutionId) ||
      paretoSolutions[0]
    );
  }, [paretoSolutions, selectedSolutionId]);

  const compareSolution = useMemo(() => {
    if (!paretoSolutions?.length) return null;
    if (compareId && compareId !== activeSolution?.solution_id) {
      const found = paretoSolutions.find((s) => s.solution_id === compareId);
      if (found) return found;
    }
    return (
      paretoSolutions.find((s) => s.solution_id !== activeSolution?.solution_id) ||
      null
    );
  }, [paretoSolutions, compareId, activeSolution]);

  const normalizedWeightPct = useMemo(() => {
    const total =
      weights.experience + weights.travel + weights.cost + weights.comfort;
    if (total <= 1e-6) {
      return { experience: 35, travel: 25, cost: 20, comfort: 20 };
    }
    return {
      experience: Math.round((weights.experience / total) * 100),
      travel: Math.round((weights.travel / total) * 100),
      cost: Math.round((weights.cost / total) * 100),
      comfort: Math.round((weights.comfort / total) * 100),
    };
  }, [weights]);

  const recommendedBySlidersId = useMemo(
    () => computeLocalTopsisBestId(paretoSolutions, weights),
    [paretoSolutions, weights]
  );

  const recommendedBySliders = useMemo(
    () =>
      paretoSolutions.find((s) => s.solution_id === recommendedBySlidersId) ||
      null,
    [paretoSolutions, recommendedBySlidersId]
  );

  const scatterData = useMemo(() => {
    return (paretoSolutions || []).map((sol) => ({
      solution_id: sol.solution_id,
      label: sol.label,
      tag: sol.tag,
      x:
        scatterXAxis === "distance"
          ? sol.metrics.total_distance_km
          : sol.metrics.total_cost_usd,
      y: sol.metrics.utility_score,
      z: Math.max(80, Math.round((sol.normalized_scores?.comfort ?? 60) * 2.2)),
      distance_km: sol.metrics.total_distance_km,
      travel_minutes: sol.metrics.total_travel_minutes,
      cost_usd: sol.metrics.total_cost_usd,
      total_pois: sol.metrics.total_pois,
      weather_risk: sol.metrics.weather_risk,
      isSelected: sol.solution_id === activeSolution?.solution_id,
      color: SOLUTION_COLORS[sol.solution_id] || "#2563eb",
    }));
  }, [paretoSolutions, scatterXAxis, activeSolution]);

  const radarData = useMemo(() => {
    if (!activeSolution) return [];
    const axes: { key: keyof ObjectiveWeights; subject: string }[] = [
      { key: "experience", subject: t("Trải nghiệm", "Experience") },
      { key: "travel", subject: t("Ít di chuyển", "Low Travel") },
      { key: "cost", subject: t("Tiết kiệm", "Low Cost") },
      { key: "comfort", subject: t("Thời tiết & Nhịp độ", "Comfort") },
    ];
    return axes.map((ax) => ({
      subject: ax.subject,
      active: Math.round(activeSolution.normalized_scores?.[ax.key] ?? 50),
      compare: compareSolution
        ? Math.round(compareSolution.normalized_scores?.[ax.key] ?? 50)
        : undefined,
    }));
  }, [activeSolution, compareSolution, t]);

  if (!paretoSolutions || paretoSolutions.length === 0) {
    return null;
  }

  const handleSliderChange = (key: keyof ObjectiveWeights, val: number) => {
    setWeights((prev) => ({ ...prev, [key]: val }));
  };

  const handleApplyWeights = () => {
    const total =
      weights.experience + weights.travel + weights.cost + weights.comfort;
    const normalized: ObjectiveWeights =
      total > 1e-6
        ? {
            experience: Number((weights.experience / total).toFixed(4)),
            travel: Number((weights.travel / total).toFixed(4)),
            cost: Number((weights.cost / total).toFixed(4)),
            comfort: Number((weights.comfort / total).toFixed(4)),
          }
        : DEFAULT_W;
    onSelectByWeights(normalized);
  };

  return (
    <section className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs overflow-hidden">
      {/* Header */}
      <div className="p-5 border-b border-slate-100 dark:border-slate-800 flex flex-col md:flex-row md:items-center justify-between gap-3 bg-gradient-to-r from-blue-50/70 via-indigo-50/40 to-white dark:from-slate-900 dark:via-blue-950/30 dark:to-slate-900">
        <div className="flex items-start gap-3">
          <div className="w-10 h-10 rounded-xl bg-blue-600 text-white flex items-center justify-center shrink-0 shadow-xs">
            <Gauge className="w-5 h-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm sm:text-base font-extrabold text-slate-900 dark:text-white">
                {t(
                  "Khám phá Biên Pareto — Tối ưu hóa Đa mục tiêu (Hybrid NSGA-II)",
                  "Pareto Front Explorer — Multi-Objective Optimization (Hybrid NSGA-II)"
                )}
              </h3>
              <span className="text-[10px] font-extrabold uppercase tracking-wider px-2 py-0.5 rounded-full bg-blue-100 dark:bg-blue-950/70 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800">
                {paretoSolutions.length} {t("phương án tối ưu", "Pareto plans")}
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
              {t(
                "Kéo 4 thanh trượt ưu tiên hoặc bấm trực tiếp vào điểm trên biểu đồ Pareto để đổi lịch trình & bản đồ tức thì.",
                "Adjust the 4 objective sliders or click any point on the Pareto scatter chart to switch itineraries live."
              )}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <div className="px-3 py-1.5 rounded-xl bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-xs flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-amber-500" />
            <span className="text-slate-500 dark:text-slate-400 font-semibold">
              Hypervolume:
            </span>
            <strong className="text-slate-900 dark:text-white font-black">
              {hypervolume.toFixed(4)}
            </strong>
          </div>
          {selecting && (
            <span className="text-xs font-bold text-blue-600 dark:text-blue-400 flex items-center gap-1">
              <RefreshCw className="w-3.5 h-3.5 animate-spin" />
              {t("Đang cập nhật...", "Updating...")}
            </span>
          )}
        </div>
      </div>

      <div className="p-5 space-y-6">
        {/* 1. Interactive 4-Objective Weight Sliders */}
        <div className="p-4 rounded-2xl bg-slate-50/80 dark:bg-slate-800/50 border border-slate-200/80 dark:border-slate-700/80 space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="w-4 h-4 text-blue-600 dark:text-blue-400" />
              <h4 className="text-xs font-extrabold uppercase tracking-wider text-slate-800 dark:text-slate-200">
                {t(
                  "Trọng số ưu tiên của bạn (TOPSIS / Weighted Chebyshev)",
                  "Your Objective Weights (TOPSIS / Weighted Chebyshev)"
                )}
              </h4>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {recommendedBySliders && (
                <span className="text-[11px] font-semibold text-slate-600 dark:text-slate-300 bg-white dark:bg-slate-900 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700">
                  {t("Khớp nhất:", "Best match:")}{" "}
                  <strong className="text-blue-600 dark:text-blue-400">
                    {recommendedBySliders.tag}
                  </strong>
                </span>
              )}
              <button
                type="button"
                disabled={selecting}
                onClick={handleApplyWeights}
                className="px-3.5 py-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold transition shadow-2xs disabled:opacity-50 flex items-center gap-1.5"
              >
                <CheckCircle2 className="w-3.5 h-3.5" />
                <span>{t("Áp dụng trọng số", "Apply Weights")}</span>
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {WEIGHT_SLIDER_CONFIG.map((cfg) => (
              <div
                key={cfg.key}
                className="bg-white dark:bg-slate-900 p-3 rounded-xl border border-slate-200/80 dark:border-slate-700/80"
              >
                <div className="flex items-center justify-between gap-2 mb-2">
                  <span className="text-xs font-bold text-slate-700 dark:text-slate-200 flex items-center gap-1.5">
                    <span className={`w-2 h-2 rounded-full ${cfg.dotColor}`} />
                    {t(cfg.labelVi, cfg.labelEn)}
                  </span>
                  <span className="text-xs font-black text-slate-900 dark:text-white bg-slate-100 dark:bg-slate-800 px-2 py-0.5 rounded-md">
                    {normalizedWeightPct[cfg.key]}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={100}
                  step={5}
                  value={Math.round(weights[cfg.key] * 100)}
                  onChange={(e) =>
                    handleSliderChange(cfg.key, Number(e.target.value) / 100)
                  }
                  aria-label={cfg.labelVi}
                  className={`w-full h-1.5 rounded-lg cursor-pointer ${cfg.accent}`}
                />
              </div>
            ))}
          </div>
        </div>

        {/* 2. Dual Interactive Charts: Pareto Scatter Plot + 4-Axis Radar Chart */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Left: Pareto Front Scatter Plot */}
          <div className="lg:col-span-7 p-4 rounded-2xl border border-slate-200 dark:border-slate-800 bg-slate-50/40 dark:bg-slate-950/30 flex flex-col">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <div>
                <h4 className="text-xs font-extrabold text-slate-800 dark:text-slate-100 flex items-center gap-1.5">
                  <Compass className="w-3.5 h-3.5 text-blue-600" />
                  <span>{t("Biểu đồ Biên Pareto (Bấm điểm để chọn)", "Pareto Front Scatter (Click to select)")}</span>
                </h4>
                <p className="text-[11px] text-slate-500 dark:text-slate-400">
                  {t(
                    "Góc trên-trái = Trải nghiệm cao hơn với quãng đường/chi phí thấp hơn",
                    "Top-left = Higher experience with lower travel/cost"
                  )}
                </p>
              </div>

              <div className="flex items-center bg-white dark:bg-slate-900 p-0.5 rounded-lg border border-slate-200 dark:border-slate-700 text-[11px] font-bold">
                <button
                  type="button"
                  onClick={() => setScatterXAxis("distance")}
                  className={`px-2.5 py-1 rounded-md transition ${
                    scatterXAxis === "distance"
                      ? "bg-slate-900 dark:bg-blue-600 text-white"
                      : "text-slate-500 hover:text-slate-900 dark:text-slate-400"
                  }`}
                >
                  {t("Quãng đường (km)", "Distance (km)")}
                </button>
                <button
                  type="button"
                  onClick={() => setScatterXAxis("cost")}
                  className={`px-2.5 py-1 rounded-md transition ${
                    scatterXAxis === "cost"
                      ? "bg-slate-900 dark:bg-blue-600 text-white"
                      : "text-slate-500 hover:text-slate-900 dark:text-slate-400"
                  }`}
                >
                  {t("Chi phí ($)", "Cost ($)")}
                </button>
              </div>
            </div>

            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 12, right: 18, bottom: 18, left: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#cbd5e1" opacity={0.45} />
                  <XAxis
                    type="number"
                    dataKey="x"
                    name={scatterXAxis === "distance" ? "Quãng đường" : "Chi phí"}
                    unit={scatterXAxis === "distance" ? " km" : " $"}
                    tick={{ fontSize: 11, fill: "#64748b" }}
                  />
                  <YAxis
                    type="number"
                    dataKey="y"
                    name="Điểm trải nghiệm"
                    tick={{ fontSize: 11, fill: "#64748b" }}
                    domain={["auto", "auto"]}
                  />
                  <ZAxis type="number" dataKey="z" range={[110, 260]} />
                  <RechartsTooltip
                    cursor={{ strokeDasharray: "3 3" }}
                    content={({ active, payload }) => {
                      if (!active || !payload || !payload.length) return null;
                      const pt = payload[0].payload;
                      return (
                        <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl shadow-lg p-3 text-xs space-y-1 max-w-[230px]">
                          <p className="font-extrabold text-slate-900 dark:text-white">
                            {pt.label}
                          </p>
                          <div className="text-[11px] text-slate-600 dark:text-slate-300 space-y-0.5">
                            <p>
                              • {t("Trải nghiệm:", "Utility:")}{" "}
                              <strong>{pt.y}</strong> ({pt.total_pois}{" "}
                              {t("điểm", "stops")})
                            </p>
                            <p>
                              • {t("Di chuyển:", "Travel:")}{" "}
                              <strong>{pt.distance_km} km</strong> ({pt.travel_minutes}p)
                            </p>
                            <p>
                              • {t("Chi phí ước tính:", "Est. Cost:")}{" "}
                              <strong>{formatMoney(pt.cost_usd * 25000)}</strong>
                            </p>
                            <p>
                              • {t("Rủi ro thời tiết:", "Weather risk:")}{" "}
                              <strong>{pt.weather_risk}</strong>
                            </p>
                          </div>
                          <p className="text-[10px] font-bold text-blue-600 dark:text-blue-400 pt-1">
                            {t("Bấm để chọn phương án này", "Click to activate")}
                          </p>
                        </div>
                      );
                    }}
                  />
                  <Scatter
                    name={t("Phương án Pareto", "Pareto Solutions")}
                    data={scatterData}
                    onClick={(point: any, idx?: number) => {
                      const sid =
                        point?.payload?.solution_id ||
                        point?.solution_id ||
                        (typeof idx === "number" ? scatterData[idx]?.solution_id : undefined);
                      if (sid && !selecting) {
                        onSelectSolution(sid);
                      }
                    }}
                    className="cursor-pointer"
                  >
                    {scatterData.map((entry) => (
                      <Cell
                        key={entry.solution_id}
                        fill={entry.color}
                        stroke={entry.isSelected ? "#0f172a" : "#ffffff"}
                        strokeWidth={entry.isSelected ? 3 : 1.5}
                        fillOpacity={entry.isSelected ? 1 : 0.78}
                      />
                    ))}
                  </Scatter>
                </ScatterChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Right: 4-Axis Radar Comparison Chart */}
          <div className="lg:col-span-5 p-4 rounded-2xl border border-slate-200 dark:border-slate-800 bg-slate-50/40 dark:bg-slate-950/30 flex flex-col">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <div>
                <h4 className="text-xs font-extrabold text-slate-800 dark:text-slate-100">
                  {t("So sánh Radar 4 Trục Mục tiêu", "4-Objective Radar Comparison")}
                </h4>
                <p className="text-[11px] text-slate-500 dark:text-slate-400">
                  {t("Điểm chuẩn hóa 0–100 (càng rộng càng tốt)", "Normalized 0–100 (wider is better)")}
                </p>
              </div>

              {paretoSolutions.length > 1 && (
                <select
                  value={compareSolution?.solution_id || ""}
                  onChange={(e) => setCompareId(e.target.value)}
                  className="text-[11px] font-semibold bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg px-2 py-1 text-slate-700 dark:text-slate-300"
                >
                  {paretoSolutions
                    .filter((s) => s.solution_id !== activeSolution?.solution_id)
                    .map((s) => (
                      <option key={s.solution_id} value={s.solution_id}>
                        vs {s.tag}
                      </option>
                    ))}
                </select>
              )}
            </div>

            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <RadarChart cx="50%" cy="50%" outerRadius="72%" data={radarData}>
                  <PolarGrid stroke="#cbd5e1" opacity={0.6} />
                  <PolarAngleAxis
                    dataKey="subject"
                    tick={{ fontSize: 11, fill: "#475569", fontWeight: 600 }}
                  />
                  <PolarRadiusAxis
                    angle={30}
                    domain={[0, 100]}
                    tick={{ fontSize: 9, fill: "#94a3b8" }}
                  />
                  {compareSolution && (
                    <Radar
                      name={compareSolution.tag}
                      dataKey="compare"
                      stroke="#94a3b8"
                      fill="#94a3b8"
                      fillOpacity={0.18}
                      strokeDasharray="4 3"
                    />
                  )}
                  <Radar
                    name={activeSolution?.tag || t("Đang chọn", "Selected")}
                    dataKey="active"
                    stroke={
                      SOLUTION_COLORS[activeSolution?.solution_id || "knee_balanced"] ||
                      "#2563eb"
                    }
                    fill={
                      SOLUTION_COLORS[activeSolution?.solution_id || "knee_balanced"] ||
                      "#2563eb"
                    }
                    fillOpacity={0.32}
                    strokeWidth={2}
                  />
                  <Legend wrapperStyle={{ fontSize: "11px" }} />
                </RadarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>

        {/* 3. Pareto Representative Cards */}
        <div
          className={`grid grid-cols-1 sm:grid-cols-2 gap-3 ${
            paretoSolutions.length <= 3
              ? "lg:grid-cols-3"
              : paretoSolutions.length === 4
              ? "lg:grid-cols-4"
              : "lg:grid-cols-5"
          }`}
        >
          {paretoSolutions.map((sol) => {
            const isSelected = sol.solution_id === activeSolution?.solution_id;
            const color = SOLUTION_COLORS[sol.solution_id] || "#2563eb";
            return (
              <button
                key={sol.solution_id}
                type="button"
                disabled={selecting}
                onClick={() => onSelectSolution(sol.solution_id)}
                className={`text-left p-3.5 rounded-2xl border transition flex flex-col justify-between gap-2.5 ${
                  isSelected
                    ? "bg-blue-50/70 dark:bg-blue-950/30 border-blue-600 dark:border-blue-500 ring-1 ring-blue-600 dark:ring-blue-500 shadow-xs"
                    : "bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-800 hover:border-blue-400 dark:hover:border-blue-600"
                }`}
              >
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-1.5">
                    <span
                      className="text-[10px] font-extrabold uppercase tracking-wide px-2 py-0.5 rounded-full text-white"
                      style={{ backgroundColor: color }}
                    >
                      {sol.tag}
                    </span>
                    {isSelected && (
                      <CheckCircle2 className="w-4 h-4 text-blue-600 dark:text-blue-400 shrink-0" />
                    )}
                  </div>
                  <h5 className="text-xs font-extrabold text-slate-900 dark:text-white leading-snug">
                    {sol.label}
                  </h5>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400 line-clamp-2 leading-relaxed">
                    {sol.explanation}
                  </p>
                </div>

                <div className="pt-2 border-t border-slate-100 dark:border-slate-800 grid grid-cols-2 gap-1.5 text-[10px] font-semibold text-slate-600 dark:text-slate-300">
                  <span className="flex items-center gap-1 truncate">
                    <Route className="w-3 h-3 text-amber-600 shrink-0" />
                    {sol.metrics.total_distance_km} km
                  </span>
                  <span className="flex items-center gap-1 truncate">
                    <Wallet className="w-3 h-3 text-emerald-600 shrink-0" />
                    {formatMoney(sol.metrics.total_cost_usd * 25000)}
                  </span>
                  <span className="flex items-center gap-1 truncate">
                    <Sparkles className="w-3 h-3 text-blue-600 shrink-0" />
                    {sol.metrics.utility_score}đ ({sol.metrics.total_pois})
                  </span>
                  <span className="flex items-center gap-1 truncate">
                    <ShieldCheck className="w-3 h-3 text-cyan-600 shrink-0" />
                    {t("Rủi ro", "Risk")} {sol.metrics.weather_risk}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
}
