"use client";

import React from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  CloudRain,
  Heart,
  Info,
  Lock,
  MapPin,
  Navigation,
  Plus,
  SkipForward,
  Sun,
  Trash2,
  Unlock,
} from "lucide-react";
import { POI } from "@/components/map/MapView";
import { WeatherForecastSlot } from "@/lib/api";
import { getCategoryLabel, formatCostVi, calculateRoadDistanceKm } from "@/lib/formatters";
import { useAppSettings } from "@/context/AppSettingsContext";

export interface ItineraryItem {
  id?: number;
  poi_id: number;
  poi: POI & { ai_reason?: string; ai_score?: number; indoor_outdoor?: string };
  visit_order: number;
  planned_start: string;
  planned_end: string;
  travel_time_to_prev_minutes: number;
  travel_distance_meters?: number;
  status: string;
  is_locked?: boolean;
  actual_start?: string;
  actual_end?: string;
  ai_score?: number;
  ai_reason?: string;
}

export interface ItineraryDay {
  id?: number;
  day_number: number;
  items: ItineraryItem[];
  route_geometry?: [number, number][];
}

interface DayTimelineProps {
  day: ItineraryDay;
  selectedPOI: POI | null;
  onSelectPOI: (poi: POI) => void;
  onInspectPOI?: (poi: POI) => void;
  onMoveItem?: (fromIdx: number, toIdx: number) => void;
  onDeleteItem?: (itemIdx: number) => void;
  onOpenAddModal?: () => void;
  likedPoiIds?: Set<number>;
  onToggleLike?: (poi: POI) => void;
  onCheckInStatus?: (itemIdx: number, status: "planned" | "visited" | "skipped") => void;
  onToggleLock?: (itemIdx: number) => void;
  onReportClosed?: (itemIdx: number) => void;
  weatherSlots?: WeatherForecastSlot[];
  dayOffset?: number;
}

function parseHHMM(timeStr: string | undefined, fallback: number): number {
  if (!timeStr) return fallback;
  const parts = timeStr.split(":");
  if (parts.length < 2) return fallback;
  const h = Number(parts[0]);
  const m = Number(parts[1]);
  if (Number.isNaN(h) || Number.isNaN(m)) return fallback;
  return h * 60 + m;
}

function getSlotWeatherBadge(
  slots: WeatherForecastSlot[] | undefined,
  dayOffset: number,
  plannedStart: string,
  plannedEnd: string
): WeatherForecastSlot | null {
  if (!slots || slots.length === 0) return null;
  const sMin = parseHHMM(plannedStart, 540);
  const eMin = parseHHMM(plannedEnd, sMin + 60);
  const mid = (sMin + eMin) / 2;

  let daySlots = slots.filter((s) => s.day_offset === dayOffset);
  if (daySlots.length === 0) {
    const avail = Array.from(new Set(slots.map((s) => s.day_offset))).sort((a, b) => a - b);
    if (avail.length === 0) return null;
    const nearestDay = avail.reduce((best, cur) =>
      Math.abs(cur - dayOffset) < Math.abs(best - dayOffset) ? cur : best
    );
    daySlots = slots.filter((s) => s.day_offset === nearestDay);
  }

  const overlapping = daySlots.filter((s) => s.start_minute < eMin && s.end_minute > sMin);
  if (overlapping.length > 0) {
    return overlapping.reduce((worst, cur) => (cur.risk_score > worst.risk_score ? cur : worst));
  }
  return daySlots.reduce((best, cur) => {
    const bestMid = (best.start_minute + best.end_minute) / 2;
    const curMid = (cur.start_minute + cur.end_minute) / 2;
    return Math.abs(curMid - mid) < Math.abs(bestMid - mid) ? cur : best;
  });
}

export default function DayTimeline({
  day,
  selectedPOI,
  onSelectPOI,
  onInspectPOI,
  onMoveItem,
  onDeleteItem,
  onOpenAddModal,
  likedPoiIds,
  onToggleLike,
  onCheckInStatus,
  onToggleLock,
  onReportClosed,
  weatherSlots,
  dayOffset,
}: DayTimelineProps) {
  const { t, lang, currency } = useAppSettings();

  if (!day || !day.items || day.items.length === 0) {
    return (
      <div className="p-8 text-center bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 text-slate-400 text-sm space-y-3">
        <p>{t("Chưa có địa điểm nào được lên lịch cho ngày này.", "No locations scheduled for this day.")}</p>
        {onOpenAddModal && (
          <button
            type="button"
            onClick={onOpenAddModal}
            className="inline-flex items-center gap-1.5 px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold rounded-xl shadow-xs transition"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>{t("Thêm địa điểm đầu tiên", "Add first location")}</span>
          </button>
        )}
      </div>
    );
  }

  const effectiveDayOffset = dayOffset !== undefined ? dayOffset : Math.max(0, (day.day_number || 1) - 1);

  return (
    <div className="space-y-3">
      {day.items.map((item, index) => {
        const isSelected = selectedPOI?.id === item.poi.id;
        const isVisited = item.status === "visited";
        const isSkipped = item.status === "skipped";
        const isLocked = Boolean(item.is_locked);
        const isLiked = likedPoiIds ? likedPoiIds.has(item.poi_id) : false;
        const reasonText = item.ai_reason || item.poi.ai_reason;
        const slotWeather = getSlotWeatherBadge(
          weatherSlots,
          effectiveDayOffset,
          item.planned_start,
          item.planned_end
        );
        const isRainRisk = slotWeather ? slotWeather.risk_score >= 0.5 || slotWeather.pop >= 0.55 : false;
        const isOutdoor = (item.poi.indoor_outdoor || "").toLowerCase() === "outdoor";

        return (
          <React.Fragment key={item.id || `${item.poi_id}-${index}`}>
            {/* Travel segment connector from previous POI */}
            {index > 0 &&
              (() => {
                const prevPOI = day.items[index - 1]?.poi;
                const distKm = item.travel_distance_meters
                  ? item.travel_distance_meters / 1000
                  : prevPOI?.latitude && prevPOI?.longitude && item.poi?.latitude && item.poi?.longitude
                  ? calculateRoadDistanceKm(prevPOI.latitude, prevPOI.longitude, item.poi.latitude, item.poi.longitude)
                  : item.travel_time_to_prev_minutes
                  ? item.travel_time_to_prev_minutes * 0.4
                  : 0;

                return (
                  <div className="flex items-center gap-3 py-1 px-4 text-xs font-medium text-slate-500">
                    <div className="w-8 flex justify-center">
                      <div className="h-6 w-0.5 bg-slate-200 dark:bg-slate-700" />
                    </div>
                    <div className="flex items-center gap-2 bg-slate-100 dark:bg-slate-800 px-3 py-1 rounded-full border border-slate-200 dark:border-slate-700 text-[11px] text-slate-600 dark:text-slate-400">
                      <Navigation className="w-3 h-3 text-blue-600 dark:text-blue-400" />
                      <span>
                        {t("Di chuyển", "Travel")} ~{item.travel_time_to_prev_minutes || Math.round(distKm / 0.4) || 10}{" "}
                        {t("phút", "min")}
                        {distKm > 0 ? ` (~${distKm.toFixed(1)} km)` : ""}
                      </span>
                    </div>
                  </div>
                );
              })()}

            {/* POI Schedule Card */}
            <div
              onClick={() => onSelectPOI(item.poi)}
              className={`p-4 rounded-2xl border transition cursor-pointer ${
                isVisited
                  ? "bg-emerald-50/40 dark:bg-emerald-950/20 border-emerald-300 dark:border-emerald-800 shadow-xs"
                  : isSkipped
                  ? "bg-slate-50 dark:bg-slate-900/50 border-slate-200 dark:border-slate-800 opacity-65"
                  : isSelected
                  ? "bg-blue-50/50 dark:bg-blue-950/30 border-blue-600 dark:border-blue-500 shadow-sm ring-1 ring-blue-600 dark:ring-blue-500"
                  : "bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700 shadow-xs"
              }`}
            >
              <div className="flex items-start gap-3">
                {/* Number Badge */}
                <div
                  className={`w-8 h-8 rounded-xl font-bold flex items-center justify-center shrink-0 text-sm ${
                    isVisited
                      ? "bg-emerald-600 text-white"
                      : isSelected
                      ? "bg-blue-600 text-white shadow-sm"
                      : "bg-slate-900 dark:bg-slate-700 text-white"
                  }`}
                >
                  {isVisited ? <CheckCircle2 className="w-4 h-4" /> : item.visit_order}
                </div>

                {/* Details */}
                <div className="flex-1 min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <h4
                        className={`text-sm font-bold truncate ${
                          isSkipped
                            ? "line-through text-slate-400 dark:text-slate-500"
                            : "text-slate-900 dark:text-slate-100"
                        }`}
                      >
                        {item.poi.name}
                      </h4>
                      {isLocked && (
                        <span
                          title={t("Đã ghim cố định (không bị thay đổi khi tái lập)", "Pinned (frozen during replan)")}
                          className="inline-flex items-center gap-0.5 text-[10px] font-bold px-1.5 py-0.5 rounded bg-amber-100 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300 border border-amber-200 dark:border-amber-800 shrink-0"
                        >
                          <Lock className="w-2.5 h-2.5" />
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="text-[11px] font-bold px-2 py-0.5 rounded bg-blue-50 dark:bg-blue-950/40 text-blue-700 dark:text-blue-300 border border-blue-100 dark:border-blue-900">
                        {getCategoryLabel(item.poi.category, lang)}
                      </span>

                      {/* Reorder / Inspect / Delete Actions */}
                      <div
                        className="flex items-center gap-0.5 ml-1 pl-1 border-l border-slate-200 dark:border-slate-700"
                        onClick={(e) => e.stopPropagation()}
                      >
                        {onMoveItem && (
                          <>
                            <button
                              type="button"
                              disabled={index === 0}
                              onClick={() => onMoveItem(index, index - 1)}
                              title={t("Di chuyển lên trước", "Move up")}
                              className="p-1 rounded-md text-slate-400 hover:text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-950/40 disabled:opacity-20 disabled:hover:bg-transparent disabled:hover:text-slate-400 transition"
                            >
                              <ChevronUp className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              disabled={index === day.items.length - 1}
                              onClick={() => onMoveItem(index, index + 1)}
                              title={t("Di chuyển xuống sau", "Move down")}
                              className="p-1 rounded-md text-slate-400 hover:text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-950/40 disabled:opacity-20 disabled:hover:bg-transparent disabled:hover:text-slate-400 transition"
                            >
                              <ChevronDown className="w-3.5 h-3.5" />
                            </button>
                          </>
                        )}
                        {onInspectPOI && (
                          <button
                            type="button"
                            onClick={() => onInspectPOI(item.poi)}
                            title={t("Xem chi tiết", "View details")}
                            className="p-1 rounded-md text-slate-400 hover:text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-950/40 transition"
                          >
                            <Info className="w-3.5 h-3.5" />
                          </button>
                        )}
                        {onDeleteItem && (
                          <button
                            type="button"
                            onClick={() => onDeleteItem(index)}
                            title={t("Xóa khỏi ngày", "Remove stop")}
                            className="p-1 rounded-md text-slate-400 hover:text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950/40 transition"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Time Window + 3-Hour Weather Badge */}
                  <div className="flex flex-wrap items-center gap-2 mt-1.5 text-xs text-slate-600 dark:text-slate-400">
                    <span className="flex items-center gap-1 font-semibold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/40 px-2 py-0.5 rounded-md border border-blue-100 dark:border-blue-900">
                      <Clock className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" />
                      <span>
                        {item.planned_start} – {item.planned_end}
                      </span>
                    </span>
                    <span className="text-[11px]">
                      {item.poi.avg_duration_minutes || 60} {t("phút", "min")}
                    </span>

                    {slotWeather && (
                      <span
                        title={`${slotWeather.description} (${slotWeather.temperature_c}°C, ${Math.round(
                          slotWeather.pop * 100
                        )}% mưa)`}
                        className={`inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-md border ${
                          isRainRisk && isOutdoor
                            ? "bg-rose-50 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300 border-rose-200 dark:border-rose-800"
                            : isRainRisk
                            ? "bg-sky-50 dark:bg-sky-950/60 text-sky-700 dark:text-sky-300 border-sky-200 dark:border-sky-800"
                            : "bg-slate-50 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700"
                        }`}
                      >
                        {isRainRisk ? (
                          <CloudRain className="w-3 h-3" />
                        ) : (
                          <Sun className="w-3 h-3 text-amber-500" />
                        )}
                        <span>
                          {Math.round(slotWeather.temperature_c)}°C · {Math.round(slotWeather.pop * 100)}%
                          {isRainRisk && isOutdoor ? ` ${t("mưa (Ngoài trời)", "rain (Outdoor)")}` : ""}
                        </span>
                      </span>
                    )}
                  </div>

                  {/* AI Reason / Note if any */}
                  {reasonText && (
                    <p className="mt-2 text-xs text-slate-600 dark:text-slate-400 bg-slate-50 dark:bg-slate-800/60 p-2.5 rounded-xl border border-slate-100 dark:border-slate-700 line-clamp-2 leading-relaxed">
                      {reasonText}
                    </p>
                  )}

                  {/* Interactive Check-in, Lock, Like & Closure Bar */}
                  {(onCheckInStatus || onToggleLock || onToggleLike || onReportClosed) && (
                    <div
                      className="mt-2.5 flex flex-wrap items-center gap-1.5"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {onCheckInStatus && (
                        <>
                          <button
                            type="button"
                            onClick={() => onCheckInStatus(index, isVisited ? "planned" : "visited")}
                            className={`px-2 py-1 rounded-lg text-[10px] font-bold flex items-center gap-1 border transition ${
                              isVisited
                                ? "bg-emerald-600 text-white border-emerald-600"
                                : "bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-emerald-400 hover:text-emerald-700"
                            }`}
                          >
                            <CheckCircle2 className="w-3 h-3" />
                            <span>{t("Đã đi", "Visited")}</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => onCheckInStatus(index, isSkipped ? "planned" : "skipped")}
                            className={`px-2 py-1 rounded-lg text-[10px] font-bold flex items-center gap-1 border transition ${
                              isSkipped
                                ? "bg-slate-700 text-white border-slate-700"
                                : "bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-slate-400"
                            }`}
                          >
                            <SkipForward className="w-3 h-3" />
                            <span>{t("Bỏ qua", "Skip")}</span>
                          </button>
                        </>
                      )}

                      {onToggleLock && (
                        <button
                          type="button"
                          onClick={() => onToggleLock(index)}
                          className={`px-2 py-1 rounded-lg text-[10px] font-bold flex items-center gap-1 border transition ${
                            isLocked
                              ? "bg-amber-500 text-white border-amber-500"
                              : "bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-amber-400 hover:text-amber-700"
                          }`}
                        >
                          {isLocked ? <Lock className="w-3 h-3" /> : <Unlock className="w-3 h-3" />}
                          <span>{isLocked ? t("Đã ghim", "Pinned") : t("Ghim", "Pin")}</span>
                        </button>
                      )}

                      {onToggleLike && (
                        <button
                          type="button"
                          onClick={() => onToggleLike(item.poi)}
                          className={`px-2 py-1 rounded-lg text-[10px] font-bold flex items-center gap-1 border transition ${
                            isLiked
                              ? "bg-rose-500 text-white border-rose-500"
                              : "bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-rose-400 hover:text-rose-600"
                          }`}
                        >
                          <Heart className={`w-3 h-3 ${isLiked ? "fill-current" : ""}`} />
                          <span>{t("Thích", "Like")}</span>
                        </button>
                      )}

                      {onReportClosed && !isVisited && !isLocked && (
                        <button
                          type="button"
                          onClick={() => onReportClosed(index)}
                          className="px-2 py-1 rounded-lg text-[10px] font-bold flex items-center gap-1 border bg-white dark:bg-slate-800 text-amber-700 dark:text-amber-300 border-amber-200 dark:border-amber-800 hover:bg-amber-50 dark:hover:bg-amber-950/50 transition"
                        >
                          <AlertTriangle className="w-3 h-3" />
                          <span>{t("Đóng cửa", "Closed")}</span>
                        </button>
                      )}
                    </div>
                  )}

                  {/* Footer details */}
                  <div className="mt-2.5 pt-2 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
                    <span className="flex items-center gap-1 truncate max-w-[220px]">
                      <MapPin className="w-3 h-3 text-slate-400 dark:text-slate-500 shrink-0" />
                      <span className="truncate">
                        {item.poi.address || item.poi.city || t("Việt Nam", "Vietnam")}
                      </span>
                    </span>
                    <span className="font-bold text-slate-900 dark:text-slate-200">
                      {formatCostVi(item.poi.avg_cost_usd, lang, item.poi.category, currency)}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </React.Fragment>
        );
      })}

      {/* Add POI to this day Button */}
      {onOpenAddModal && (
        <button
          type="button"
          onClick={onOpenAddModal}
          className="w-full py-3 px-4 rounded-2xl border-2 border-dashed border-slate-200 dark:border-slate-800 hover:border-blue-500 dark:hover:border-blue-500 text-slate-500 dark:text-slate-400 hover:text-blue-600 dark:text-blue-400 bg-white/40 dark:bg-slate-900/40 hover:bg-blue-50/40 dark:hover:bg-blue-950/20 transition flex items-center justify-center gap-2 text-xs font-bold"
        >
          <Plus className="w-4 h-4 text-blue-600 dark:text-blue-400" />
          <span>{t("Thêm địa điểm gợi ý thông minh vào ngày này", "Add smart recommended stop to this day")}</span>
        </button>
      )}
    </div>
  );
}
