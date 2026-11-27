"use client";

import React, { useState } from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  CloudRain,
  Compass,
  LocateFixed,
  Radio,
  RotateCcw,
  Sparkles,
} from "lucide-react";
import { ItineraryDay } from "@/components/timeline/DayTimeline";
import { ReplanRequestPayload } from "@/lib/api";
import { useAppSettings } from "@/context/AppSettingsContext";

interface LiveSimulatorBarProps {
  currentDay: ItineraryDay | null;
  dayNumber: number;
  currentTimeMinutes: number;
  onChangeTimeMinutes: (mins: number) => void;
  gpsMode: "simulated" | "real";
  currentGps: [number, number] | null;
  onChangeGpsMode: (mode: "simulated" | "real") => void;
  onLocateRealGps: () => void;
  sseConnected: boolean;
  replanning: boolean;
  canUndo: boolean;
  undoCount: number;
  undoing: boolean;
  onPreviewReplan: (payload: ReplanRequestPayload) => void;
  onSimulateAlert: (payload: {
    trigger_type: "weather_rain" | "poi_closed" | "traffic_delay";
    day_number: number;
    closed_poi_id?: number;
    closed_poi_name?: string;
    delay_minutes?: number;
    current_time_minutes?: number;
    current_gps?: [number, number];
    rain_slot?: string;
    rain_prob?: number;
  }) => void;
  onUndoReplan: () => void;
}

function formatMins(total: number): string {
  const h = Math.floor(total / 60);
  const m = total % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

export default function LiveSimulatorBar({
  currentDay,
  dayNumber,
  currentTimeMinutes,
  onChangeTimeMinutes,
  gpsMode,
  currentGps,
  onChangeGpsMode,
  onLocateRealGps,
  sseConnected,
  replanning,
  canUndo,
  undoCount,
  undoing,
  onPreviewReplan,
  onSimulateAlert,
  onUndoReplan,
}: LiveSimulatorBarProps) {
  const { t } = useAppSettings();

  const [rainSlot, setRainSlot] = useState<string>("afternoon");
  const [delayMinutes, setDelayMinutes] = useState<number>(45);
  const [selectedClosedPoiId, setSelectedClosedPoiId] = useState<string>("");

  const dayItems = currentDay?.items || [];
  const effectiveClosedItem =
    dayItems.find((it) => String(it.poi_id) === selectedClosedPoiId) ||
    dayItems.find((it) => it.status !== "visited" && !it.is_locked) ||
    dayItems[0];

  const frozenCount = dayItems.filter((it) => it.status === "visited" || it.is_locked).length;

  const buildRainPayload = (): ReplanRequestPayload => ({
    trigger_type: "weather_rain",
    day_number: dayNumber,
    mode: "preview",
    current_time_minutes: currentTimeMinutes,
    current_gps: currentGps || undefined,
    simulation_overrides: {
      rain_slot: rainSlot,
      rain_prob: 0.92,
    },
  });

  const buildClosedPayload = (): ReplanRequestPayload => ({
    trigger_type: "poi_closed",
    day_number: dayNumber,
    closed_poi_id: effectiveClosedItem?.poi_id,
    mode: "preview",
    current_time_minutes: currentTimeMinutes,
    current_gps: currentGps || undefined,
  });

  const buildDelayPayload = (): ReplanRequestPayload => ({
    trigger_type: "traffic_delay",
    day_number: dayNumber,
    delay_minutes: delayMinutes,
    mode: "preview",
    current_time_minutes: currentTimeMinutes,
    current_gps: currentGps || undefined,
  });

  return (
    <div className="bg-gradient-to-br from-blue-50/90 via-indigo-50/70 to-slate-50 dark:from-slate-900 dark:via-blue-950/35 dark:to-slate-900 p-4 sm:p-5 rounded-2xl border border-blue-200/80 dark:border-blue-900/60 shadow-2xs space-y-4">
      {/* Header Row: Live Status + GPS + Undo */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex items-start gap-3">
          <div className="w-9 h-9 rounded-xl bg-blue-600 text-white flex items-center justify-center shrink-0 shadow-xs">
            <Sparkles className="w-4 h-4" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h4 className="text-xs sm:text-sm font-extrabold text-slate-900 dark:text-white">
                {t(
                  "Chế độ Live Trip & Tái lập Thích ứng Thời gian thực",
                  "Live Trip Mode & Real-time Adaptive Replanner"
                )}
              </h4>
              <span
                className={`inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full border ${
                  sseConnected
                    ? "bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border-emerald-200 dark:border-emerald-800"
                    : "bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 border-slate-200 dark:border-slate-700"
                }`}
              >
                <Radio className={`w-3 h-3 ${sseConnected ? "animate-pulse" : ""}`} />
                <span>{sseConnected ? "SSE Live" : t("Đang kết nối SSE", "Connecting SSE")}</span>
              </span>
              {frozenCount > 0 && (
                <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-50 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 border border-amber-200 dark:border-amber-800">
                  {t(`Đóng băng ${frozenCount} điểm đã đi/ghim`, `${frozenCount} frozen stops`)}
                </span>
              )}
            </div>
            <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">
              {t(
                `Chỉnh đồng hồ giả lập, GPS và kích hoạt sự cố cho Ngày ${dayNumber} — mọi đề xuất đều hiển thị Preview Diff Trước/Sau trước khi áp dụng.`,
                `Adjust live clock, GPS, and simulate disruptions for Day ${dayNumber} — every proposal shows Before/After Preview Diff first.`
              )}
            </p>
          </div>
        </div>

        {/* GPS Mode & Undo Controls */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center rounded-xl bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 p-0.5 text-[11px] font-bold">
            <button
              type="button"
              onClick={() => onChangeGpsMode("simulated")}
              className={`px-2.5 py-1 rounded-lg flex items-center gap-1 transition ${
                gpsMode === "simulated"
                  ? "bg-blue-600 text-white shadow-2xs"
                  : "text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-700"
              }`}
            >
              <Compass className="w-3 h-3" />
              <span>{t("GPS Giả lập", "Sim GPS")}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                onChangeGpsMode("real");
                onLocateRealGps();
              }}
              className={`px-2.5 py-1 rounded-lg flex items-center gap-1 transition ${
                gpsMode === "real"
                  ? "bg-emerald-600 text-white shadow-2xs"
                  : "text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-700"
              }`}
            >
              <LocateFixed className="w-3 h-3" />
              <span>{t("GPS Thực", "Real GPS")}</span>
            </button>
          </div>

          {canUndo && (
            <button
              type="button"
              onClick={onUndoReplan}
              disabled={undoing}
              className="px-3 py-1.5 rounded-xl text-xs font-bold bg-amber-500 hover:bg-amber-600 text-white shadow-2xs flex items-center gap-1.5 transition disabled:opacity-50"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>
                {undoing
                  ? t("Đang hoàn tác...", "Undoing...")
                  : t(`Hoàn tác (${undoCount})`, `Undo (${undoCount})`)}
              </span>
            </button>
          )}
        </div>
      </div>

      {/* Live Clock Slider */}
      <div className="bg-white/80 dark:bg-slate-900/70 rounded-xl p-3 border border-slate-200/80 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center gap-3">
        <div className="flex items-center gap-2 shrink-0">
          <Clock className="w-4 h-4 text-blue-600 dark:text-blue-400" />
          <span className="text-xs font-bold text-slate-700 dark:text-slate-200">
            {t("Đồng hồ hiện tại", "Live Clock")}:
          </span>
          <span className="text-xs font-black px-2 py-0.5 rounded-md bg-blue-600 text-white tabular-nums">
            {formatMins(currentTimeMinutes)}
          </span>
        </div>
        <input
          type="range"
          min={450}
          max={1320}
          step={15}
          value={currentTimeMinutes}
          onChange={(e) => onChangeTimeMinutes(Number(e.target.value))}
          className="flex-1 accent-blue-600 cursor-pointer"
        />
        <div className="flex items-center gap-2 text-[10px] font-semibold text-slate-500 dark:text-slate-400 shrink-0">
          {currentGps ? (
            <span className="tabular-nums">
              GPS: {currentGps[0].toFixed(4)}, {currentGps[1].toFixed(4)}
            </span>
          ) : (
            <span>{t("GPS: theo điểm gần nhất", "GPS: nearest stop")}</span>
          )}
        </div>
      </div>

      {/* 3 Event Simulator Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {/* Card 1: Weather Rain (with time slot selector) */}
        <div className="bg-white dark:bg-slate-900 rounded-xl p-3 border border-blue-200/70 dark:border-blue-900/50 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-extrabold text-blue-800 dark:text-blue-300 flex items-center gap-1.5">
              <CloudRain className="w-3.5 h-3.5" />
              <span>{t("Mưa lớn theo khung giờ", "Slot Rain Forecast")}</span>
            </span>
            <select
              value={rainSlot}
              onChange={(e) => setRainSlot(e.target.value)}
              className="text-[11px] font-semibold px-2 py-1 rounded-lg bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200"
            >
              <option value="morning">{t("Buổi sáng", "Morning")}</option>
              <option value="noon">{t("Buổi trưa", "Noon")}</option>
              <option value="afternoon">{t("Buổi chiều", "Afternoon")}</option>
              <option value="evening">{t("Buổi tối", "Evening")}</option>
              <option value="all_day">{t("Cả ngày", "All day")}</option>
            </select>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={replanning}
              onClick={() => onPreviewReplan(buildRainPayload())}
              className="flex-1 px-2.5 py-1.5 rounded-lg text-[11px] font-bold bg-blue-600 hover:bg-blue-700 text-white transition disabled:opacity-50"
            >
              {t("Xem Diff Tái lập", "Preview Diff")}
            </button>
            <button
              type="button"
              disabled={replanning}
              onClick={() =>
                onSimulateAlert({
                  trigger_type: "weather_rain",
                  day_number: dayNumber,
                  rain_slot: rainSlot,
                  rain_prob: 0.92,
                  current_time_minutes: currentTimeMinutes,
                  current_gps: currentGps || undefined,
                })
              }
              title={t("Đẩy cảnh báo chủ động qua SSE", "Push proactive SSE alert")}
              className="px-2.5 py-1.5 rounded-lg text-[11px] font-bold bg-blue-50 dark:bg-blue-950/60 hover:bg-blue-100 dark:hover:bg-blue-900/60 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800 transition flex items-center gap-1"
            >
              <Activity className="w-3 h-3" />
              <span>SSE</span>
            </button>
          </div>
        </div>

        {/* Card 2: Venue Closed (specific POI dropdown) */}
        <div className="bg-white dark:bg-slate-900 rounded-xl p-3 border border-amber-200/70 dark:border-amber-900/50 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-extrabold text-amber-800 dark:text-amber-300 flex items-center gap-1.5 shrink-0">
              <AlertTriangle className="w-3.5 h-3.5" />
              <span>{t("Đóng cửa POI", "Venue Closed")}</span>
            </span>
            <select
              value={effectiveClosedItem ? String(effectiveClosedItem.poi_id) : ""}
              onChange={(e) => setSelectedClosedPoiId(e.target.value)}
              className="min-w-0 flex-1 max-w-[165px] text-[11px] font-semibold px-2 py-1 rounded-lg bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 truncate"
            >
              {dayItems.map((it) => {
                const suffix =
                  it.status === "visited"
                    ? ` (${t("Đã đi", "Visited")})`
                    : it.is_locked
                    ? ` (${t("Đã ghim", "Pinned")})`
                    : "";
                return (
                  <option key={it.id || it.poi_id} value={String(it.poi_id)}>
                    #{it.visit_order} {it.poi.name}{suffix}
                  </option>
                );
              })}
            </select>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={replanning || !effectiveClosedItem}
              onClick={() => onPreviewReplan(buildClosedPayload())}
              className="flex-1 px-2.5 py-1.5 rounded-lg text-[11px] font-bold bg-amber-600 hover:bg-amber-700 text-white transition disabled:opacity-50"
            >
              {t("Xem Diff Tái lập", "Preview Diff")}
            </button>
            <button
              type="button"
              disabled={replanning || !effectiveClosedItem}
              onClick={() =>
                onSimulateAlert({
                  trigger_type: "poi_closed",
                  day_number: dayNumber,
                  closed_poi_id: effectiveClosedItem?.poi_id,
                  closed_poi_name: effectiveClosedItem?.poi?.name,
                  current_time_minutes: currentTimeMinutes,
                  current_gps: currentGps || undefined,
                })
              }
              title={t("Đẩy cảnh báo chủ động qua SSE", "Push proactive SSE alert")}
              className="px-2.5 py-1.5 rounded-lg text-[11px] font-bold bg-amber-50 dark:bg-amber-950/60 hover:bg-amber-100 dark:hover:bg-amber-900/60 text-amber-800 dark:text-amber-300 border border-amber-200 dark:border-amber-800 transition flex items-center gap-1"
            >
              <Activity className="w-3 h-3" />
              <span>SSE</span>
            </button>
          </div>
        </div>

        {/* Card 3: Traffic Delay (+minutes selector) */}
        <div className="bg-white dark:bg-slate-900 rounded-xl p-3 border border-purple-200/70 dark:border-purple-900/50 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-extrabold text-purple-800 dark:text-purple-300 flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5" />
              <span>{t("Kẹt xe / Trễ giờ", "Traffic Delay")}</span>
            </span>
            <select
              value={delayMinutes}
              onChange={(e) => setDelayMinutes(Number(e.target.value))}
              className="text-[11px] font-semibold px-2 py-1 rounded-lg bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200"
            >
              <option value={30}>+30 {t("phút", "min")}</option>
              <option value={45}>+45 {t("phút", "min")}</option>
              <option value={60}>+60 {t("phút", "min")}</option>
              <option value={90}>+90 {t("phút", "min")}</option>
            </select>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={replanning}
              onClick={() => onPreviewReplan(buildDelayPayload())}
              className="flex-1 px-2.5 py-1.5 rounded-lg text-[11px] font-bold bg-purple-600 hover:bg-purple-700 text-white transition disabled:opacity-50"
            >
              {t("Xem Diff Tái lập", "Preview Diff")}
            </button>
            <button
              type="button"
              disabled={replanning}
              onClick={() =>
                onSimulateAlert({
                  trigger_type: "traffic_delay",
                  day_number: dayNumber,
                  delay_minutes: delayMinutes,
                  current_time_minutes: currentTimeMinutes,
                  current_gps: currentGps || undefined,
                })
              }
              title={t("Đẩy cảnh báo chủ động qua SSE", "Push proactive SSE alert")}
              className="px-2.5 py-1.5 rounded-lg text-[11px] font-bold bg-purple-50 dark:bg-purple-950/60 hover:bg-purple-100 dark:hover:bg-purple-900/60 text-purple-800 dark:text-purple-300 border border-purple-200 dark:border-purple-800 transition flex items-center gap-1"
            >
              <Activity className="w-3 h-3" />
              <span>SSE</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
