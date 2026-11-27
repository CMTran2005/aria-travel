"use client";

import React from "react";
import {
  ArrowLeftRight,
  Check,
  Clock,
  DollarSign,
  Lock,
  Navigation,
  ShieldCheck,
  Sparkles,
  Umbrella,
  X,
} from "lucide-react";
import { ReplanPreviewResponse } from "@/lib/api";
import { useAppSettings } from "@/context/AppSettingsContext";

interface ReplanDiffModalProps {
  proposal: ReplanPreviewResponse | null;
  applying: boolean;
  onApply: (proposalId: string) => void;
  onClose: () => void;
}

export default function ReplanDiffModal({
  proposal,
  applying,
  onApply,
  onClose,
}: ReplanDiffModalProps) {
  const { t, formatMoney } = useAppSettings();

  if (!proposal) return null;

  const diff = proposal.diff_summary;
  const oldDays = proposal.old_itinerary || [];
  const newDays = proposal.new_itinerary || proposal.days || [];

  const signed = (val: number, unit: string = "") => {
    const prefix = val > 0 ? "+" : "";
    return `${prefix}${val}${unit}`;
  };

  return (
    <div className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/55 backdrop-blur-xs p-4 animate-in fade-in duration-150">
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-2xl max-w-4xl w-full max-h-[90vh] flex flex-col overflow-hidden">
        {/* Header */}
        <div className="px-5 py-4 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between gap-3 bg-gradient-to-r from-blue-50 to-indigo-50 dark:from-slate-900 dark:to-blue-950/40">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-blue-600 text-white flex items-center justify-center shrink-0">
              <Sparkles className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-base font-extrabold text-slate-900 dark:text-white">
                {t("Xem trước Đề xuất Tái lập (Preview Diff)", "Re-planning Preview Diff")}
              </h3>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                {t(
                  "So sánh Trước / Sau & Chỉ số định lượng — lịch trình gốc chưa bị thay đổi cho đến khi bạn xác nhận.",
                  "Compare Before / After metrics — your itinerary is unchanged until you click Apply."
                )}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {/* Quantitative XAI Banner */}
          <div className="p-3.5 rounded-xl bg-blue-50/70 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-800 text-xs text-blue-900 dark:text-blue-200 leading-relaxed">
            <div className="font-extrabold uppercase tracking-wider text-[10px] text-blue-700 dark:text-blue-300 mb-1">
              {t("Giải thích XAI định lượng", "Quantitative XAI Explanation")}
            </div>
            <p>{diff.xai_explanation || proposal.explanation}</p>
          </div>

          {/* 5 KPI Delta Cards */}
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700">
              <div className="flex items-center gap-1 text-[10px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                <Navigation className="w-3 h-3 text-blue-500" />
                <span>Δ {t("Quãng đường", "Distance")}</span>
              </div>
              <div
                className={`text-sm font-black mt-1 ${
                  diff.delta_km <= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600 dark:text-amber-400"
                }`}
              >
                {signed(Number(diff.delta_km.toFixed(1)), " km")}
              </div>
            </div>

            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700">
              <div className="flex items-center gap-1 text-[10px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                <Clock className="w-3 h-3 text-indigo-500" />
                <span>Δ {t("Di chuyển", "Travel")}</span>
              </div>
              <div
                className={`text-sm font-black mt-1 ${
                  diff.delta_minutes <= 0
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-amber-600 dark:text-amber-400"
                }`}
              >
                {signed(diff.delta_minutes, t(" phút", " min"))}
              </div>
            </div>

            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700">
              <div className="flex items-center gap-1 text-[10px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                <DollarSign className="w-3 h-3 text-emerald-500" />
                <span>Δ {t("Chi phí", "Cost")}</span>
              </div>
              <div
                className={`text-sm font-black mt-1 ${
                  diff.delta_cost_usd <= 0
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-amber-600 dark:text-amber-400"
                }`}
              >
                {diff.delta_cost_usd > 0 ? "+" : diff.delta_cost_usd < 0 ? "-" : ""}
                {formatMoney(Math.abs(diff.delta_cost_usd) * 25000)}
              </div>
            </div>

            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700">
              <div className="flex items-center gap-1 text-[10px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                <ShieldCheck className="w-3 h-3 text-teal-500" />
                <span>{t("Độ ổn định", "Stability")}</span>
              </div>
              <div className="text-sm font-black mt-1 text-teal-600 dark:text-teal-400">
                {diff.stability_pct.toFixed(1)}%
              </div>
            </div>

            <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/70 border border-slate-200 dark:border-slate-700">
              <div className="flex items-center gap-1 text-[10px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                <Umbrella className="w-3 h-3 text-sky-500" />
                <span>{t("Giảm rủi ro", "Risk Cut")}</span>
              </div>
              <div className="text-sm font-black mt-1 text-sky-600 dark:text-sky-400">
                {(diff.risk_reduction_pct ?? 0).toFixed(1)}%
              </div>
            </div>
          </div>

          {/* Cross-Day Swaps Highlight */}
          {diff.swapped_cross_day && diff.swapped_cross_day.length > 0 && (
            <div className="p-3.5 rounded-xl bg-emerald-50/80 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 space-y-2">
              <div className="flex items-center gap-1.5 text-xs font-extrabold text-emerald-800 dark:text-emerald-300">
                <ArrowLeftRight className="w-4 h-4" />
                <span>{t("Hoán đổi chéo ngày thông minh (Cross-Day Swap)", "Smart Cross-Day Swaps")}</span>
              </div>
              <div className="flex flex-wrap gap-2">
                {diff.swapped_cross_day.map((sw, idx) => (
                  <div
                    key={idx}
                    className="text-[11px] font-semibold bg-white dark:bg-slate-900 px-3 py-1.5 rounded-lg border border-emerald-200 dark:border-emerald-800 text-slate-800 dark:text-slate-200"
                  >
                    <span className="font-bold text-blue-600 dark:text-blue-400">{sw.outdoor_poi.name}</span>{" "}
                    <span className="text-slate-400">(N{sw.from_day} → N{sw.to_day})</span> ⇄{" "}
                    <span className="font-bold text-emerald-600 dark:text-emerald-400">{sw.indoor_poi.name}</span>{" "}
                    <span className="text-slate-400">(N{sw.to_day} → N{sw.from_day})</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Added / Removed / Frozen Badges */}
          {(diff.added_pois.length > 0 || diff.removed_pois.length > 0 || diff.frozen_count > 0) && (
            <div className="flex flex-wrap gap-2 text-[11px]">
              {diff.frozen_count > 0 && (
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-300 border border-amber-200 dark:border-amber-800 font-bold">
                  <Lock className="w-3 h-3" />
                  <span>{t(`Giữ cứng ${diff.frozen_count} điểm đã đi/ghim`, `${diff.frozen_count} frozen stops kept`)}</span>
                </span>
              )}
              {diff.added_pois.map((p) => (
                <span
                  key={`add-${p.id}`}
                  className="px-2.5 py-1 rounded-lg bg-emerald-50 dark:bg-emerald-950/50 text-emerald-800 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800 font-bold"
                >
                  + {p.name} (N{p.day_number})
                </span>
              ))}
              {diff.removed_pois.map((p) => (
                <span
                  key={`rem-${p.id}`}
                  className="px-2.5 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/50 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-800 font-bold line-through"
                >
                  − {p.name} (N{p.day_number})
                </span>
              ))}
            </div>
          )}

          {/* Side-by-side Before vs After Schedule Comparison */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Before */}
            <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 bg-slate-50/60 dark:bg-slate-800/30 space-y-3">
              <h4 className="text-xs font-extrabold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                {t("Trước khi tái lập", "Before Re-plan")}
              </h4>
              {oldDays.map((d: any) => (
                <div key={`old-${d.day_number}`} className="space-y-1.5">
                  <div className="text-[11px] font-bold text-slate-700 dark:text-slate-300">
                    {t("Ngày", "Day")} {d.day_number}
                  </div>
                  {(d.items || []).map((it: any, idx: number) => (
                    <div
                      key={`old-it-${d.day_number}-${it.poi_id}-${idx}`}
                      className="flex items-center justify-between gap-2 text-xs px-2.5 py-1.5 rounded-lg bg-white dark:bg-slate-900 border border-slate-200/80 dark:border-slate-700"
                    >
                      <span className="truncate font-medium text-slate-700 dark:text-slate-200">
                        {it.visit_order}. {it.poi?.name}
                      </span>
                      <span className="text-[10px] font-semibold text-slate-400 shrink-0 tabular-nums">
                        {it.planned_start}–{it.planned_end}
                      </span>
                    </div>
                  ))}
                </div>
              ))}
            </div>

            {/* After */}
            <div className="rounded-xl border border-blue-200 dark:border-blue-800/70 p-3.5 bg-blue-50/30 dark:bg-blue-950/20 space-y-3">
              <h4 className="text-xs font-extrabold uppercase tracking-wider text-blue-700 dark:text-blue-300">
                {t("Sau khi tái lập (Đề xuất)", "After Re-plan (Proposed)")}
              </h4>
              {newDays.map((d: any) => {
                const oldDay = oldDays.find((od: any) => od.day_number === d.day_number);
                const oldIdsInDay = new Set((oldDay?.items || []).map((x: any) => x.poi_id));
                return (
                  <div key={`new-${d.day_number}`} className="space-y-1.5">
                    <div className="text-[11px] font-bold text-blue-800 dark:text-blue-300">
                      {t("Ngày", "Day")} {d.day_number}
                    </div>
                    {(d.items || []).map((it: any, idx: number) => {
                      const isNewInDay = !oldIdsInDay.has(it.poi_id);
                      const isFrozen = it.status === "visited" || it.is_locked;
                      return (
                        <div
                          key={`new-it-${d.day_number}-${it.poi_id}-${idx}`}
                          className={`flex items-center justify-between gap-2 text-xs px-2.5 py-1.5 rounded-lg border ${
                            isNewInDay
                              ? "bg-emerald-50 dark:bg-emerald-950/50 border-emerald-300 dark:border-emerald-700"
                              : "bg-white dark:bg-slate-900 border-slate-200/80 dark:border-slate-700"
                          }`}
                        >
                          <span className="truncate font-semibold text-slate-900 dark:text-slate-100 flex items-center gap-1">
                            {isFrozen && <Lock className="w-3 h-3 text-amber-500 shrink-0" />}
                            <span className="truncate">
                              {it.visit_order}. {it.poi?.name}
                            </span>
                          </span>
                          <span className="text-[10px] font-bold text-blue-600 dark:text-blue-400 shrink-0 tabular-nums">
                            {it.planned_start}–{it.planned_end}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* Footer Actions */}
        <div className="px-5 py-3.5 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between gap-3 bg-slate-50/70 dark:bg-slate-900">
          <span className="text-[11px] text-slate-500 dark:text-slate-400">
            {proposal.replan_latency_ms
              ? `${t("Thời gian tính toán", "Computed in")}: ${proposal.replan_latency_ms.toFixed(0)} ms`
              : ""}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={applying}
              className="px-4 py-2 rounded-xl text-xs font-bold text-slate-700 dark:text-slate-200 bg-white dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 border border-slate-200 dark:border-slate-700 transition"
            >
              {t("Hủy bỏ", "Cancel")}
            </button>
            <button
              type="button"
              onClick={() => onApply(proposal.proposal_id)}
              disabled={applying}
              className="px-4 py-2 rounded-xl text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 shadow-xs flex items-center gap-1.5 transition disabled:opacity-50"
            >
              <Check className="w-4 h-4" />
              <span>
                {applying
                  ? t("Đang áp dụng...", "Applying...")
                  : t("Áp dụng thay đổi", "Apply Changes")}
              </span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
