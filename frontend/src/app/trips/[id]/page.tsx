"use client";

import { useEffect, useState, useMemo, useCallback, useRef } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  AlertTriangle,
  BarChart3,
  Calendar,
  CheckCircle2,
  ChevronLeft,
  Clock,
  CloudRain,
  Compass,
  DollarSign,
  Heart,
  MapPin,
  Plus,
  Radio,
  RotateCcw,
  Search,
  Share2,
  Sparkles,
  Sun,
  Users,
  X,
} from "lucide-react";
import MapView, { POI } from "@/components/map/MapView";
import DayTimeline, { ItineraryDay } from "@/components/timeline/DayTimeline";
import PoiDetailModal from "@/components/poi/PoiDetailModal";
import ShareTripModal from "@/components/trip/ShareTripModal";
import DayBudgetWidget from "@/components/trip/DayBudgetWidget";
import ParetoExplorer from "@/components/trip/ParetoExplorer";
import LiveSimulatorBar from "@/components/trip/LiveSimulatorBar";
import ReplanDiffModal from "@/components/trip/ReplanDiffModal";
import CopilotDrawer from "@/components/trip/CopilotDrawer";
import {
  applyReplanProposal,
  fetchPOIs,
  fetchRecommendedPOIs,
  fetchReplanHistory,
  fetchTripDetail,
  fetchUserInteractions,
  fetchWeather,
  fetchWeatherForecast,
  getTripStreamUrl,
  ObjectiveWeights,
  patchItineraryItem,
  previewReplanTrip,
  ProactiveAlert,
  recordPoiInteraction,
  ReplanPreviewResponse,
  ReplanRequestPayload,
  selectParetoSolution,
  simulateTripEvent,
  undoLastReplan,
  updateTripDays,
  WeatherForecastResponse,
} from "@/lib/api";
import { calculateDayCostSummary } from "@/lib/budgetCalculator";
import { supabase } from "@/lib/supabase";
import { useToast } from "@/components/ui/Toast";
import HeaderSettings from "@/components/ui/HeaderSettings";
import { useAppSettings } from "@/context/AppSettingsContext";
import { saveTripToHistory, getCachedTripData, saveCachedTripData } from "@/lib/tripsHistory";

function getOrCreateGuestUserId(): string {
  if (typeof window === "undefined") return "guest-aria-local";
  const key = "aria_guest_uid";
  let existing = window.localStorage.getItem(key);
  if (!existing) {
    existing = `guest-${Math.random().toString(36).slice(2, 10)}-${Date.now().toString(36)}`;
    window.localStorage.setItem(key, existing);
  }
  return existing;
}

export default function TripDetailPage() {
  const params = useParams();
  const tripId = params.id as string;
  const { t, formatMoney } = useAppSettings();
  const { success, error: toastError, info } = useToast();

  const [trip, setTrip] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState("");
  const [selectedDayIdx, setSelectedDayIdx] = useState(0);
  const [selectedPOI, setSelectedPOI] = useState<POI | null>(null);
  const [inspectPOI, setInspectPOI] = useState<POI | null>(null);
  const [isShareModalOpen, setIsShareModalOpen] = useState(false);

  // User ID & P2 Personalization (Liked POIs + Semantic Add Modal)
  const [activeUserId, setActiveUserId] = useState<string>("guest-aria-local");
  const [likedPoiIds, setLikedPoiIds] = useState<Set<number>>(new Set());
  const [isAddModalOpen, setIsAddModalOpen] = useState(false);
  const [availablePOIs, setAvailablePOIs] = useState<any[]>([]);
  const [loadingPOIs, setLoadingPOIs] = useState(false);
  const [addPoiSearch, setAddPoiSearch] = useState("");
  const [addIndoorOnly, setAddIndoorOnly] = useState(false);
  const [recommendationSource, setRecommendationSource] = useState<string>("");

  // P1 Pareto State
  const [selectingPareto, setSelectingPareto] = useState(false);
  const [showParetoPanel, setShowParetoPanel] = useState(true);

  // P3 Weather 3h Forecast, Live Trip Mode, SSE Alerts, Preview Diff & Undo
  const [weather, setWeather] = useState<any>(null);
  const [weatherForecast, setWeatherForecast] = useState<WeatherForecastResponse | null>(null);
  const [currentTimeMinutes, setCurrentTimeMinutes] = useState<number>(540); // 09:00
  const [debouncedStreamTime, setDebouncedStreamTime] = useState<number>(540);
  const [gpsMode, setGpsMode] = useState<"simulated" | "real">("simulated");
  const [currentGps, setCurrentGps] = useState<[number, number] | null>(null);
  const [sseConnected, setSseConnected] = useState(false);
  const [proactiveAlert, setProactiveAlert] = useState<ProactiveAlert | null>(null);
  const dismissedAlertIdsRef = useRef<Set<string>>(new Set());

  const [replanning, setReplanning] = useState(false);
  const [applyingReplan, setApplyingReplan] = useState(false);
  const [undoingReplan, setUndoingReplan] = useState(false);
  const [pendingProposal, setPendingProposal] = useState<ReplanPreviewResponse | null>(null);
  const [canUndo, setCanUndo] = useState(false);
  const [undoCount, setUndoCount] = useState(0);
  const [replanNotice, setReplanNotice] = useState<{
    explanation: string;
    affected: string[];
    trigger: string;
  } | null>(null);

  // Resolve active user ID (Supabase auth user or persistent guest ID) & load liked POIs
  useEffect(() => {
    let active = true;
    const initUser = async () => {
      let uid = getOrCreateGuestUserId();
      try {
        const { data } = await supabase.auth.getUser();
        if (data?.user?.id) {
          uid = data.user.id;
        }
      } catch {
        // Offline / unconfigured Supabase -> keep guest ID
      }
      if (!active) return;
      setActiveUserId(uid);

      try {
        const interRes = await fetchUserInteractions(uid, 100);
        const likedIds: number[] = interRes?.preferences?.liked_poi_ids || [];
        if (active && likedIds.length > 0) {
          setLikedPoiIds(new Set(likedIds.map((x) => Number(x))));
        }
      } catch {
        // Ignore if backend unavailable
      }
    };
    initUser();
    return () => {
      active = false;
    };
  }, []);

  const refreshReplanHistory = useCallback(async () => {
    if (!tripId) return;
    try {
      const hist = await fetchReplanHistory(tripId);
      setCanUndo(Boolean(hist?.can_undo));
      setUndoCount(Number(hist?.undoable_count || 0));
    } catch {
      // Ignore
    }
  }, [tripId]);

  useEffect(() => {
    if (!tripId) return;

    setLoading(true);
    fetchTripDetail(tripId)
      .then((data) => {
        setTrip(data);
        if (data && data.id) {
          saveTripToHistory({
            id: data.id,
            title: data.title || `Chuyến đi ${data.city || "Việt Nam"}`,
            city: data.city || "Việt Nam",
            num_days: data.days?.length || 1,
            data: data,
          });
        }
        if (data.days && data.days.length > 0 && data.days[0].items.length > 0) {
          const firstPoi = data.days[0].items[0].poi;
          setSelectedPOI(firstPoi);
          if (firstPoi?.latitude && firstPoi?.longitude) {
            setCurrentGps([firstPoi.latitude, firstPoi.longitude]);
          }
        }
        if (data.city) {
          fetchWeather(data.city)
            .then((w) => setWeather(w))
            .catch(() => {});
          fetchWeatherForecast(data.city)
            .then((fc) => setWeatherForecast(fc))
            .catch(() => {});
        }
      })
      .catch((err) => {
        const cached = getCachedTripData(tripId);
        if (cached) {
          setTrip(cached);
          if (cached.days && cached.days.length > 0 && cached.days[0].items.length > 0) {
            setSelectedPOI(cached.days[0].items[0].poi);
          }
          if (cached.city) {
            fetchWeather(cached.city).then((w) => setWeather(w)).catch(() => {});
            fetchWeatherForecast(cached.city).then((fc) => setWeatherForecast(fc)).catch(() => {});
          }
        } else {
          setErrorMsg(err.message || "Không thể tải thông tin chuyến đi.");
        }
      })
      .finally(() => {
        setLoading(false);
      });

    refreshReplanHistory();

    // Supabase Realtime listener for multi-device / background trip updates
    const channel = supabase
      .channel(`trip-${tripId}`)
      .on(
        "postgres_changes",
        {
          event: "UPDATE",
          schema: "public",
          table: "trips",
          filter: `id=eq.${tripId}`,
        },
        () => {
          fetchTripDetail(tripId)
            .then((data) => {
              if (data) setTrip(data);
            })
            .catch(() => {});
        }
      )
      .subscribe();

    return () => {
      supabase.removeChannel(channel);
    };
  }, [tripId, refreshReplanHistory]);

  // Debounce Live Clock slider updates before reconnecting SSE monitor
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedStreamTime(currentTimeMinutes);
    }, 500);
    return () => clearTimeout(timer);
  }, [currentTimeMinutes]);

  // SSE Proactive Context Monitor Stream
  useEffect(() => {
    if (!tripId || typeof EventSource === "undefined") return;

    const url = getTripStreamUrl(tripId, selectedDayIdx + 1, debouncedStreamTime);
    const es = new EventSource(url);

    es.addEventListener("connected", () => {
      setSseConnected(true);
    });

    es.addEventListener("proactive_alert", (ev: MessageEvent) => {
      try {
        const parsed: ProactiveAlert = JSON.parse(ev.data);
        if (parsed?.alert_id && dismissedAlertIdsRef.current.has(parsed.alert_id)) {
          return;
        }
        setProactiveAlert(parsed);
      } catch {
        // Ignore malformed payloads
      }
    });

    es.onerror = () => {
      setSseConnected(false);
    };

    return () => {
      es.close();
      setSseConnected(false);
    };
  }, [tripId, selectedDayIdx, debouncedStreamTime]);

  // Persist manual itinerary edits to backend (Supabase + fallback store) & local cache
  const persistManualDays = (newDays: any[]) => {
    const optimisticTrip = { ...trip, days: newDays };
    setTrip(optimisticTrip);
    if (tripId) {
      saveCachedTripData(tripId, optimisticTrip);
      updateTripDays(tripId, newDays)
        .then((res) => {
          if (res?.days) {
            setTrip((prev: any) => {
              const synced = prev ? { ...prev, days: res.days, updated_at: res.updated_at } : prev;
              if (synced) saveCachedTripData(tripId, synced);
              return synced;
            });
          }
        })
        .catch(() => {});
    }
  };

  // Customizing Itinerary Handlers
  const handleMoveItem = (dayIdx: number, fromIdx: number, toIdx: number) => {
    if (!trip || !trip.days) return;
    const newDays = [...trip.days];
    const targetDay = { ...newDays[dayIdx] };
    const items = [...targetDay.items];

    if (fromIdx < 0 || fromIdx >= items.length || toIdx < 0 || toIdx >= items.length) return;

    const [moved] = items.splice(fromIdx, 1);
    items.splice(toIdx, 0, moved);
    items.forEach((it, idx) => {
      it.visit_order = idx + 1;
    });

    targetDay.items = items;
    targetDay.route_geometry = items.map((it) => [it.poi.latitude, it.poi.longitude]);
    newDays[dayIdx] = targetDay;

    persistManualDays(newDays);
    success(t("Đã đổi thứ tự", "Order updated"), t("Đã cập nhật và lưu thứ tự điểm tham quan.", "Stop sequence saved."));
  };

  const handleDeleteItem = (dayIdx: number, itemIdx: number) => {
    if (!trip || !trip.days) return;
    const newDays = [...trip.days];
    const targetDay = { ...newDays[dayIdx] };
    const items = [...targetDay.items];

    const [removed] = items.splice(itemIdx, 1);
    items.forEach((it, idx) => {
      it.visit_order = idx + 1;
    });

    targetDay.items = items;
    targetDay.route_geometry = items.map((it) => [it.poi.latitude, it.poi.longitude]);
    newDays[dayIdx] = targetDay;

    persistManualDays(newDays);
    if (removed?.poi_id) {
      recordPoiInteraction({
        user_id: activeUserId,
        poi_id: removed.poi_id,
        action: "removed",
        trip_id: tripId,
        poi: removed.poi,
      }).catch(() => {});
    }
    if (selectedPOI && removed && selectedPOI.id === removed.poi_id) {
      setSelectedPOI(items[0]?.poi || null);
    }
    info(
      t("Đã xóa địa điểm", "Location removed"),
      t(`Đã xóa ${removed?.poi?.name || "điểm"} khỏi ngày.`, "Removed from day.")
    );
  };

  // P3 Check-in (`visited` | `skipped` | `planned`) & Pin/Lock (`is_locked`)
  const handleCheckInStatus = async (
    dayIdx: number,
    itemIdx: number,
    nextStatus: "planned" | "visited" | "skipped"
  ) => {
    if (!trip || !trip.days) return;
    const newDays = [...trip.days];
    const targetDay = { ...newDays[dayIdx] };
    const items = [...targetDay.items];
    const targetItem = { ...items[itemIdx], status: nextStatus };
    items[itemIdx] = targetItem;
    targetDay.items = items;
    newDays[dayIdx] = targetDay;

    const updatedTrip = { ...trip, days: newDays };
    setTrip(updatedTrip);
    saveCachedTripData(tripId, updatedTrip);

    if (nextStatus === "visited" && targetItem.poi?.latitude && targetItem.poi?.longitude && gpsMode === "simulated") {
      setCurrentGps([targetItem.poi.latitude, targetItem.poi.longitude]);
    }

    if (targetItem.id) {
      patchItineraryItem(tripId, targetItem.id, { status: nextStatus }).catch(() => {
        updateTripDays(tripId, newDays).catch(() => {});
      });
    } else {
      updateTripDays(tripId, newDays).catch(() => {});
    }

    if (nextStatus === "visited" || nextStatus === "skipped") {
      recordPoiInteraction({
        user_id: activeUserId,
        poi_id: targetItem.poi_id,
        action: nextStatus,
        trip_id: tripId,
        poi: targetItem.poi,
      }).catch(() => {});
    }

    success(
      nextStatus === "visited"
        ? t("Đã check-in hoàn thành", "Checked in as visited")
        : nextStatus === "skipped"
        ? t("Đã đánh dấu bỏ qua", "Marked as skipped")
        : t("Đã đặt lại kế hoạch", "Reset to planned"),
      targetItem.poi?.name || ""
    );
  };

  const handleToggleLock = async (dayIdx: number, itemIdx: number) => {
    if (!trip || !trip.days) return;
    const newDays = [...trip.days];
    const targetDay = { ...newDays[dayIdx] };
    const items = [...targetDay.items];
    const nextLocked = !items[itemIdx].is_locked;
    const targetItem = { ...items[itemIdx], is_locked: nextLocked };
    items[itemIdx] = targetItem;
    targetDay.items = items;
    newDays[dayIdx] = targetDay;

    const updatedTrip = { ...trip, days: newDays };
    setTrip(updatedTrip);
    saveCachedTripData(tripId, updatedTrip);

    if (targetItem.id) {
      patchItineraryItem(tripId, targetItem.id, { is_locked: nextLocked }).catch(() => {
        updateTripDays(tripId, newDays).catch(() => {});
      });
    } else {
      updateTripDays(tripId, newDays).catch(() => {});
    }

    if (nextLocked) {
      recordPoiInteraction({
        user_id: activeUserId,
        poi_id: targetItem.poi_id,
        action: "locked",
        trip_id: tripId,
        poi: targetItem.poi,
      }).catch(() => {});
    }

    info(
      nextLocked ? t("Đã ghim cố định điểm dừng", "Stop pinned") : t("Đã bỏ ghim điểm dừng", "Stop unpinned"),
      nextLocked
        ? t("Điểm này sẽ được đóng băng tuyệt đối khi tái lập lịch trình.", "Frozen during adaptive replanning.")
        : targetItem.poi?.name || ""
    );
  };

  // P2 Like / Feedback toggle
  const handleToggleLike = async (poi: POI) => {
    const alreadyLiked = likedPoiIds.has(poi.id);
    const nextSet = new Set(likedPoiIds);
    if (alreadyLiked) {
      nextSet.delete(poi.id);
    } else {
      nextSet.add(poi.id);
    }
    setLikedPoiIds(nextSet);

    try {
      await recordPoiInteraction({
        user_id: activeUserId,
        poi_id: poi.id,
        action: alreadyLiked ? "removed" : "liked",
        trip_id: tripId,
        poi,
      });
      if (!alreadyLiked) {
        success(
          t("Đã lưu sở thích (AI Recommender)", "Preference saved"),
          t(`ARIA sẽ ưu tiên gợi ý thêm các điểm giống "${poi.name}".`, `ARIA will boost POIs similar to "${poi.name}".`)
        );
      }
    } catch {
      // Revert only if needed; keep smooth UX
    }
  };

  // P2 Semantic Recommendations Search inside Add POI Modal
  const loadSemanticRecommendations = useCallback(
    async (queryText: string, indoorFlag: boolean) => {
      if (!trip?.city) return;
      setLoadingPOIs(true);
      const allTripPoiIds = (trip.days || []).flatMap((d: any) => (d.items || []).map((it: any) => Number(it.poi_id)));

      try {
        const res = await fetchRecommendedPOIs({
          city: trip.city,
          q: queryText.trim() || undefined,
          sub_area: trip.sub_area || undefined,
          user_id: activeUserId,
          travel_style: trip.preferences?.travel_style,
          group_type: trip.preferences?.group_type,
          budget_usd: trip.budget_usd,
          num_days: trip.days?.length || 2,
          indoor_only: indoorFlag,
          exclude_ids: allTripPoiIds,
          limit: 18,
        });
        if (res && Array.isArray(res.data)) {
          setAvailablePOIs(res.data);
          setRecommendationSource(res.retrieval_source || "hybrid");
          return;
        }
      } catch {
        // Fallback to plain fetchPOIs
      }

      try {
        const fallbackRes = await fetchPOIs(trip.city);
        if (fallbackRes && Array.isArray(fallbackRes.data)) {
          setAvailablePOIs(fallbackRes.data);
          setRecommendationSource("catalog");
        }
      } catch (e) {
        console.error("Failed to load POIs for city", e);
      } finally {
        setLoadingPOIs(false);
      }
    },
    [trip, activeUserId]
  );

  // Ensure loadingPOIs clears cleanly when semantic fetch succeeds
  const runSemanticSearch = async (queryText: string, indoorFlag: boolean) => {
    try {
      await loadSemanticRecommendations(queryText, indoorFlag);
    } finally {
      setLoadingPOIs(false);
    }
  };

  const handleOpenAddModal = async () => {
    setIsAddModalOpen(true);
    setAddPoiSearch("");
    setAddIndoorOnly(false);
    await runSemanticSearch("", false);
  };

  const handleAddPOIToCurrentDay = (poi: any) => {
    if (!trip || !trip.days) return;
    const newDays = [...trip.days];
    const targetDay = { ...newDays[selectedDayIdx] };
    const items = [...(targetDay.items || [])];

    if (items.some((it) => it.poi_id === poi.id)) {
      info(t("Đã có trong lịch trình", "Already added"), t("Địa điểm này đã có trong ngày.", "Location is already in this day."));
      return;
    }

    const newItem = {
      poi_id: poi.id,
      poi: poi,
      visit_order: items.length + 1,
      planned_start: "14:30",
      planned_end: "16:00",
      travel_time_to_prev_minutes: 15,
      status: "planned",
      is_locked: false,
      ai_score: poi.ai_score,
      ai_reason: poi.ai_reason,
    };

    items.push(newItem);
    targetDay.items = items;
    targetDay.route_geometry = items.map((it) => [it.poi.latitude, it.poi.longitude]);
    newDays[selectedDayIdx] = targetDay;

    persistManualDays(newDays);
    recordPoiInteraction({
      user_id: activeUserId,
      poi_id: poi.id,
      action: "added",
      trip_id: tripId,
      poi,
    }).catch(() => {});
    setSelectedPOI(poi);
    setIsAddModalOpen(false);
    success(t("Đã thêm địa điểm", "Location added"), t(`Đã thêm ${poi.name} vào ngày ${targetDay.day_number}.`, `Added ${poi.name}.`));
  };

  // Handle Multi-Objective Pareto Solution Switching
  const handleSelectPareto = async (payload: { solution_id?: string; weights?: ObjectiveWeights }) => {
    if (!tripId || !trip) return;
    setSelectingPareto(true);
    try {
      const res = await selectParetoSolution(tripId, payload);
      if (res && res.days) {
        const updatedTrip = {
          ...trip,
          days: res.days,
          selected_solution_id: res.selected_solution_id,
          objective_weights: res.objective_weights,
          objective_metrics: res.objective_metrics,
          hypervolume: res.hypervolume ?? trip.hypervolume,
          updated_at: res.updated_at,
        };
        setTrip(updatedTrip);
        saveCachedTripData(tripId, updatedTrip);

        const nextDayIdx = Math.min(selectedDayIdx, Math.max(0, res.days.length - 1));
        setSelectedDayIdx(nextDayIdx);
        const activeDay = res.days[nextDayIdx];
        if (activeDay && activeDay.items && activeDay.items.length > 0) {
          setSelectedPOI(activeDay.items[0].poi);
        }
        success(
          t("Đã chuyển phương án Pareto", "Pareto Plan Applied"),
          res.selected_solution?.label || t("Đã cập nhật bản đồ và lịch trình.", "Map & timeline updated.")
        );
      }
    } catch (err: any) {
      toastError(t("Lỗi đổi phương án Pareto", "Pareto switch failed"), err.message || "Không thể chuyển phương án.");
    } finally {
      setSelectingPareto(false);
    }
  };

  // P3 Real GPS Locator
  const handleLocateRealGps = () => {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      info(t("Không hỗ trợ GPS", "GPS unavailable"), t("Trình duyệt không hỗ trợ định vị, dùng GPS giả lập.", "Falling back to simulated GPS."));
      setGpsMode("simulated");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setCurrentGps([pos.coords.latitude, pos.coords.longitude]);
        success(t("Đã lấy vị trí GPS thực", "Real GPS acquired"), `${pos.coords.latitude.toFixed(4)}, ${pos.coords.longitude.toFixed(4)}`);
      },
      () => {
        info(t("Không thể lấy GPS thực", "GPS permission denied"), t("Chuyển về GPS giả lập theo lịch trình.", "Using simulated GPS."));
        setGpsMode("simulated");
      },
      { timeout: 6000 }
    );
  };

  // P3 Preview Replan -> opens ReplanDiffModal (does NOT overwrite DB yet)
  const handlePreviewReplan = async (payload: ReplanRequestPayload) => {
    if (!tripId || !trip) return;
    setReplanning(true);

    // Gather currently visited & locked IDs across the trip so live UI state is always honored
    const visitedIds: number[] = [];
    const lockedIds: number[] = [];
    for (const d of trip.days || []) {
      for (const it of d.items || []) {
        if (it.status === "visited") {
          visitedIds.push(it.id ?? it.poi_id);
        }
        if (it.is_locked) {
          lockedIds.push(it.id ?? it.poi_id);
        }
      }
    }

    try {
      const res = await previewReplanTrip(tripId, {
        ...payload,
        mode: "preview",
        current_time_minutes: payload.current_time_minutes ?? currentTimeMinutes,
        current_gps: payload.current_gps ?? (currentGps || undefined),
        visited_item_ids: visitedIds,
        locked_item_ids: lockedIds,
      });
      setPendingProposal(res);
    } catch (err: any) {
      toastError(t("Lỗi tính toán đề xuất tái lập", "Replan preview failed"), err.message || "Không thể tính toán đề xuất.");
    } finally {
      setReplanning(false);
    }
  };

  // P3 Apply Preview Proposal -> persists to DB & enables Undo
  const handleApplyProposal = async (proposalId: string) => {
    if (!tripId || !trip) return;
    setApplyingReplan(true);
    try {
      const res = await applyReplanProposal(tripId, proposalId);
      if (res && res.days) {
        const updatedTrip = { ...trip, days: res.days, updated_at: res.updated_at };
        setTrip(updatedTrip);
        saveCachedTripData(tripId, updatedTrip);
        setPendingProposal(null);
        setProactiveAlert(null);
        setReplanNotice({
          explanation: res.explanation,
          affected: res.affected_pois || [],
          trigger: res.trigger_type || "manual",
        });

        const dayNumber = (selectedDayIdx || 0) + 1;
        const currentUpdatedDay = res.days.find((d: any) => d.day_number === dayNumber);
        if (currentUpdatedDay && currentUpdatedDay.items.length > 0) {
          setSelectedPOI(currentUpdatedDay.items[0].poi);
        }
        await refreshReplanHistory();
        success(t("Đã áp dụng tái lập lịch trình", "Re-plan applied"), res.explanation || "Đã cập nhật lịch trình.");
      }
    } catch (err: any) {
      toastError(t("Lỗi áp dụng tái lập", "Apply failed"), err.message || "Không thể áp dụng thay đổi.");
    } finally {
      setApplyingReplan(false);
    }
  };

  // P3 Undo Last Replan -> restores old_itinerary from replanning_events
  const handleUndoReplan = async () => {
    if (!tripId || !trip) return;
    setUndoingReplan(true);
    try {
      const res = await undoLastReplan(tripId);
      if (res && res.days) {
        const restoredTrip = { ...trip, days: res.days, updated_at: res.updated_at };
        setTrip(restoredTrip);
        saveCachedTripData(tripId, restoredTrip);
        setReplanNotice(null);
        await refreshReplanHistory();
        success(
          t("Đã hoàn tác lịch trình gốc", "Schedule restored"),
          t("Lịch trình trước khi tái lập đã được khôi phục và lưu.", "Previous schedule has been restored.")
        );
      }
    } catch (err: any) {
      toastError(t("Không thể hoàn tác", "Undo failed"), err.message || "Không có lịch sử tái lập để hoàn tác.");
    } finally {
      setUndoingReplan(false);
    }
  };

  // P3 Simulate Proactive SSE Event
  const handleSimulateAlert = async (payload: {
    trigger_type: "weather_rain" | "poi_closed" | "traffic_delay";
    day_number: number;
    closed_poi_id?: number;
    closed_poi_name?: string;
    delay_minutes?: number;
    current_time_minutes?: number;
    current_gps?: [number, number];
    rain_slot?: string;
    rain_prob?: number;
  }) => {
    if (!tripId) return;
    try {
      const res = await simulateTripEvent(tripId, payload);
      if (res?.alert) {
        setProactiveAlert(res.alert);
        info(t("Đã phát cảnh báo SSE chủ động", "Proactive SSE alert sent"), res.alert.title);
      }
    } catch (err: any) {
      toastError(t("Lỗi gửi cảnh báo mô phỏng", "Simulation failed"), err.message || "Không thể mô phỏng sự cố.");
    }
  };

  // P4 AI Travel Copilot Proposal Applied -> Sync Map, Timeline, Pareto & Undo History
  const handleCopilotProposalApplied = useCallback(
    async (res: any) => {
      if (!res || !res.days || !trip) return;
      const updatedTrip = {
        ...trip,
        days: res.days,
        updated_at: res.updated_at || trip.updated_at,
        ...(res.selected_solution_id ? { selected_solution_id: res.selected_solution_id } : {}),
        ...(res.objective_weights ? { objective_weights: res.objective_weights } : {}),
        ...(res.pareto_solutions ? { pareto_solutions: res.pareto_solutions } : {}),
        ...(res.objective_metrics ? { objective_metrics: res.objective_metrics } : {}),
        ...(res.hypervolume !== undefined ? { hypervolume: res.hypervolume } : {}),
      };
      setTrip(updatedTrip);
      saveCachedTripData(tripId, updatedTrip);
      setProactiveAlert(null);
      setReplanNotice({
        explanation: res.explanation || "AI Travel Copilot đã cập nhật lộ trình thành công.",
        affected: res.affected_pois || [],
        trigger: res.trigger_type || "copilot",
      });
      const activeDay = res.days[selectedDayIdx] || res.days[0];
      if (activeDay?.items?.length > 0) {
        setSelectedPOI(activeDay.items[0].poi);
      }
      await refreshReplanHistory();
    },
    [trip, tripId, selectedDayIdx, refreshReplanHistory]
  );

  const days: ItineraryDay[] = trip?.days || [];
  const currentDay = days[selectedDayIdx] || null;

  const dayCostSummary = useMemo(() => {
    return calculateDayCostSummary(currentDay);
  }, [currentDay]);

  if (loading) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-6 text-center">
        <div className="w-10 h-10 border-4 border-blue-600 border-t-transparent rounded-full animate-spin mb-4" />
        <h2 className="text-lg font-bold text-slate-800">{t("Đang tải lịch trình chi tiết...", "Loading itinerary details...")}</h2>
        <p className="text-xs text-slate-500 mt-1">ARIA đang đồng bộ dữ liệu lộ trình và bản đồ.</p>
      </div>
    );
  }

  if (errorMsg || !trip) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-6 text-center">
        <div className="p-4 rounded-full bg-rose-50 text-rose-600 mb-3 border border-rose-200">
          <ChevronLeft className="w-6 h-6" />
        </div>
        <h2 className="text-lg font-bold text-slate-900">Không tìm thấy chuyến đi</h2>
        <p className="text-xs text-slate-500 mt-1 max-w-sm mb-4">
          {errorMsg || "Chuyến đi này có thể đã bị xóa hoặc không hợp lệ."}
        </p>
        <Link
          href="/plan"
          className="text-xs font-bold px-4 py-2 bg-slate-900 text-white rounded-xl shadow-sm"
        >
          Quay lại Lập kế hoạch
        </Link>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 flex flex-col justify-between transition-colors duration-200">
      {/* Top Navbar */}
      <header className="w-full bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-6 py-4 flex items-center justify-between sticky top-0 z-50">
        <div className="flex items-center gap-3">
          <Link
            href="/plan"
            className="text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white transition flex items-center gap-1 text-xs font-semibold"
          >
            <ChevronLeft className="w-4 h-4" />
            <span>{t("Kế hoạch mới", "New Plan")}</span>
          </Link>
          <span className="text-slate-300 dark:text-slate-700">|</span>
          <span className="text-xl font-black text-blue-600 dark:text-blue-400 tracking-tight">ARIA</span>
          <span className="text-xs bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200 font-bold px-2.5 py-0.5 rounded-full flex items-center gap-1.5 border border-slate-200 dark:border-slate-700">
            <Compass className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" />
            <span>{t("Lộ trình thông minh thích ứng", "Adaptive Route")}</span>
          </span>
        </div>

        <div className="flex items-center gap-2">
          {/* Weather Widget Header */}
          {weather && (
            <div className="hidden sm:flex items-center gap-2 px-3 py-1.5 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl text-xs font-semibold text-slate-700 dark:text-slate-300">
              {weather.is_bad_weather ? (
                <CloudRain className="w-4 h-4 text-blue-600 dark:text-blue-400 animate-pulse" />
              ) : (
                <Sun className="w-4 h-4 text-amber-500" />
              )}
              <span>
                {weather.city}: {weather.temperature_c}°C, {weather.description}
              </span>
            </div>
          )}

          <HeaderSettings />

          <Link
            href="/benchmark"
            className="hidden md:flex items-center gap-1.5 px-3 py-1.5 text-xs font-bold text-slate-700 dark:text-slate-200 bg-slate-100 hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700 border border-slate-200 dark:border-slate-700 rounded-lg transition"
          >
            <BarChart3 className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
            <span>{t("Thực nghiệm", "Benchmark")}</span>
          </Link>

          <button
            onClick={() => setIsShareModalOpen(true)}
            className="px-3 py-1.5 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 dark:bg-blue-600 dark:hover:bg-blue-500 rounded-lg flex items-center gap-1.5 transition active:scale-95 shadow-2xs"
          >
            <Share2 className="w-3.5 h-3.5" />
            <span>{t("Chia sẻ", "Share")}</span>
          </button>
        </div>
      </header>

      {/* Main Content Split Screen */}
      <main className="flex-1 max-w-7xl w-full mx-auto p-4 sm:p-6 lg:p-8 flex flex-col gap-6">
        {/* Trip Header Banner */}
        <div className="bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2 mb-1.5">
              <span className="text-[11px] uppercase tracking-wider font-extrabold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/60 px-2.5 py-0.5 rounded border border-blue-200 dark:border-blue-800">
                {trip.city || t("Việt Nam", "Vietnam")}
              </span>
              <span className="text-xs text-slate-400 font-medium">•</span>
              <span className="text-xs text-slate-500 dark:text-slate-400 font-medium">
                {days.length} {t("Ngày khám phá", "Days Exploration")}
              </span>
              <span className="text-xs text-slate-400 font-medium">•</span>
              <span className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/60 px-2 py-0.5 rounded border border-emerald-200 dark:border-emerald-800">
                {Array.isArray(trip.pareto_solutions) && trip.pareto_solutions.length > 0
                  ? `Hybrid NSGA-II • ${t("Biên Pareto", "Pareto Front")}`
                  : `OR-Tools TSPTW ${t("Tối ưu", "Optimized")}`}
              </span>
              {Array.isArray(trip.pareto_solutions) && trip.pareto_solutions.length > 0 && (
                <button
                  type="button"
                  onClick={() => setShowParetoPanel((prev) => !prev)}
                  className="text-[11px] font-bold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/50 hover:bg-blue-100 dark:hover:bg-blue-900/50 px-2.5 py-0.5 rounded border border-blue-200 dark:border-blue-800 transition"
                >
                  {showParetoPanel ? t("Ẩn Biên Pareto", "Hide Pareto") : t("Mở Biên Pareto", "Show Pareto")}
                </button>
              )}
            </div>
            <h1 className="text-2xl sm:text-3xl font-black text-slate-900 dark:text-white tracking-tight">
              {trip.title || `Lịch trình du lịch ${trip.city}`}
            </h1>
          </div>

          <div className="flex flex-wrap items-center gap-3 text-xs font-semibold text-slate-700 dark:text-slate-300">
            <div className="flex items-center gap-1.5 bg-slate-50 dark:bg-slate-800 px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700">
              <DollarSign className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
              <span>
                {t("Ngân sách", "Budget")}: {formatMoney((trip.budget_usd || 0) * 25000)}
              </span>
            </div>
            <div className="flex items-center gap-1.5 bg-slate-50 dark:bg-slate-800 px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700">
              <Users className="w-4 h-4 text-blue-600 dark:text-blue-400" />
              <span className="capitalize">{trip.preferences?.group_type || "Cặp đôi"}</span>
            </div>
          </div>
        </div>

        {/* Multi-Objective Pareto Explorer (P1) */}
        {showParetoPanel && Array.isArray(trip.pareto_solutions) && trip.pareto_solutions.length > 0 && (
          <ParetoExplorer
            paretoSolutions={trip.pareto_solutions}
            selectedSolutionId={trip.selected_solution_id}
            initialWeights={trip.objective_weights}
            hypervolume={trip.hypervolume || trip.objective_metrics?.hypervolume || 0}
            selecting={selectingPareto}
            onSelectSolution={(sid) => handleSelectPareto({ solution_id: sid })}
            onSelectByWeights={(weights) => handleSelectPareto({ weights })}
          />
        )}

        {/* SSE Proactive Alert Banner (P3) */}
        {proactiveAlert && (
          <div className="p-4 rounded-2xl bg-gradient-to-r from-amber-50 via-orange-50 to-rose-50 dark:from-amber-950/50 dark:via-orange-950/40 dark:to-rose-950/40 border border-amber-300 dark:border-amber-700 shadow-sm flex flex-col sm:flex-row sm:items-center justify-between gap-3 animate-in fade-in duration-200">
            <div className="flex items-start gap-3">
              <div className="w-9 h-9 rounded-xl bg-amber-500 text-white flex items-center justify-center shrink-0">
                <Radio className="w-4 h-4 animate-pulse" />
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-[10px] font-black uppercase tracking-wider px-2 py-0.5 rounded bg-amber-200/80 dark:bg-amber-900 text-amber-900 dark:text-amber-200">
                    SSE Proactive Alert
                  </span>
                  <h5 className="text-xs sm:text-sm font-extrabold text-slate-900 dark:text-white">
                    {proactiveAlert.title}
                  </h5>
                </div>
                <p className="text-xs text-slate-700 dark:text-slate-300 mt-1 leading-relaxed">
                  {proactiveAlert.message}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                disabled={replanning}
                onClick={() => handlePreviewReplan(proactiveAlert.recommended_replan_payload)}
                className="px-3.5 py-2 rounded-xl text-xs font-bold bg-blue-600 hover:bg-blue-700 text-white shadow-xs flex items-center gap-1.5 transition disabled:opacity-50"
              >
                <Sparkles className="w-3.5 h-3.5" />
                <span>{t("Xem đề xuất Tái lập (Preview Diff)", "Review Replan Diff")}</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  if (proactiveAlert?.alert_id) {
                    dismissedAlertIdsRef.current.add(proactiveAlert.alert_id);
                  }
                  setProactiveAlert(null);
                }}
                className="p-1.5 rounded-lg text-slate-500 hover:text-slate-900 dark:hover:text-white transition"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>
        )}

        {/* Live Simulator Bar (P3) */}
        <LiveSimulatorBar
          currentDay={currentDay}
          dayNumber={(selectedDayIdx || 0) + 1}
          currentTimeMinutes={currentTimeMinutes}
          onChangeTimeMinutes={setCurrentTimeMinutes}
          gpsMode={gpsMode}
          currentGps={currentGps}
          onChangeGpsMode={setGpsMode}
          onLocateRealGps={handleLocateRealGps}
          sseConnected={sseConnected}
          replanning={replanning}
          canUndo={canUndo}
          undoCount={undoCount}
          undoing={undoingReplan}
          onPreviewReplan={handlePreviewReplan}
          onSimulateAlert={handleSimulateAlert}
          onUndoReplan={handleUndoReplan}
        />

        {/* Applied Replan Notice Banner with Quick Undo */}
        {replanNotice && (
          <div className="p-4 rounded-2xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 text-emerald-900 dark:text-emerald-200 flex items-start justify-between gap-3 animate-in fade-in duration-200 shadow-xs">
            <div className="flex items-start gap-2.5">
              <CheckCircle2 className="w-5 h-5 text-emerald-600 dark:text-emerald-400 shrink-0 mt-0.5" />
              <div>
                <h5 className="text-xs font-extrabold uppercase tracking-wide text-emerald-800 dark:text-emerald-300">
                  {t("Lộ trình đã được tự động tái lập thành công!", "Itinerary adaptively re-planned!")}
                </h5>
                <p className="text-xs text-emerald-700 dark:text-emerald-200 mt-1 leading-relaxed">
                  {replanNotice.explanation}
                </p>
                {replanNotice.affected.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 mt-2">
                    {replanNotice.affected.map((item, idx) => (
                      <span
                        key={idx}
                        className="text-[10px] font-bold bg-white/80 dark:bg-slate-900 px-2 py-0.5 rounded border border-emerald-300 dark:border-emerald-700 text-emerald-800 dark:text-emerald-300"
                      >
                        {item}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              {canUndo && (
                <button
                  type="button"
                  disabled={undoingReplan}
                  onClick={handleUndoReplan}
                  className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-amber-500 hover:bg-amber-600 text-white flex items-center gap-1 transition"
                >
                  <RotateCcw className="w-3 h-3" />
                  <span>{t("Hoàn tác", "Undo")}</span>
                </button>
              )}
              <button
                onClick={() => setReplanNotice(null)}
                className="p-1 text-emerald-600 hover:text-emerald-900 dark:text-emerald-400 transition"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>
        )}

        {/* Day Selector Pills */}
        <div className="flex items-center gap-2 overflow-x-auto pb-1">
          {days.map((d, idx) => {
            const daySum = weatherForecast?.daily_summary?.[idx];
            return (
              <button
                key={d.id || idx}
                onClick={() => {
                  setSelectedDayIdx(idx);
                  if (d.items && d.items.length > 0) {
                    setSelectedPOI(d.items[0].poi);
                  }
                }}
                className={`px-4 py-2.5 rounded-xl text-xs font-bold transition flex items-center gap-2 shrink-0 ${
                  selectedDayIdx === idx
                    ? "bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 shadow-sm"
                    : "bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-300 border border-slate-200 dark:border-slate-700 hover:border-slate-300 dark:hover:border-slate-600"
                }`}
              >
                <Calendar className="w-3.5 h-3.5" />
                <span>
                  {t("Ngày", "Day")} {d.day_number}
                </span>
                <span
                  className={`text-[10px] px-2 py-0.5 rounded-full ${
                    selectedDayIdx === idx
                      ? "bg-slate-800 dark:bg-slate-200 text-slate-300 dark:text-slate-700"
                      : "bg-slate-100 dark:bg-slate-700 text-slate-500 dark:text-slate-400"
                  }`}
                >
                  {d.items?.length || 0} {t("điểm", "stops")}
                </span>
                {daySum && (
                  <span className="inline-flex items-center gap-0.5 text-[10px] opacity-80">
                    {daySum.is_rainy ? <CloudRain className="w-3 h-3 text-sky-400" /> : <Sun className="w-3 h-3 text-amber-400" />}
                    <span>{Math.round(daySum.avg_temp_c)}°</span>
                  </span>
                )}
              </button>
            );
          })}
        </div>

        {/* Day Budget Breakdown Widget */}
        <DayBudgetWidget dayNumber={currentDay?.day_number || 1} summary={dayCostSummary} />

        {/* Split Screen Grid: Left = Timeline, Right = Map */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Left Column: Day Itinerary Timeline */}
          <div className="lg:col-span-5 space-y-4">
            <div className="flex items-center justify-between bg-white dark:bg-slate-900 p-4 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs">
              <h3 className="font-bold text-slate-900 dark:text-slate-100 text-sm flex items-center gap-2">
                <Clock className="w-4 h-4 text-blue-600" />
                <span>
                  {t("Lịch trình chi tiết", "Detailed Schedule")} — {t("Ngày", "Day")} {currentDay?.day_number || 1}
                </span>
              </h3>
              <span className="text-xs text-slate-500 dark:text-slate-400 font-semibold">
                {currentDay?.items?.length || 0} {t("địa điểm", "locations")}
              </span>
            </div>

            {currentDay ? (
              <DayTimeline
                day={currentDay}
                selectedPOI={selectedPOI}
                onSelectPOI={(poi) => setSelectedPOI(poi)}
                onMoveItem={(fromIdx, toIdx) => handleMoveItem(selectedDayIdx, fromIdx, toIdx)}
                onDeleteItem={(itemIdx) => handleDeleteItem(selectedDayIdx, itemIdx)}
                onOpenAddModal={handleOpenAddModal}
                onInspectPOI={(poi) => setInspectPOI(poi)}
                likedPoiIds={likedPoiIds}
                onToggleLike={handleToggleLike}
                onCheckInStatus={(itemIdx, status) => handleCheckInStatus(selectedDayIdx, itemIdx, status)}
                onToggleLock={(itemIdx) => handleToggleLock(selectedDayIdx, itemIdx)}
                onReportClosed={(itemIdx) => {
                  const target = currentDay.items[itemIdx];
                  if (target) {
                    handlePreviewReplan({
                      trigger_type: "poi_closed",
                      day_number: currentDay.day_number,
                      closed_poi_id: target.poi_id,
                      mode: "preview",
                    });
                  }
                }}
                weatherSlots={weatherForecast?.slots}
                dayOffset={selectedDayIdx}
              />
            ) : (
              <div className="p-8 text-center bg-white rounded-2xl border border-slate-200 text-slate-400 text-sm">
                Chưa có dữ liệu cho ngày này.
              </div>
            )}
          </div>

          {/* Right Column: Interactive Map View with Routing */}
          <div className="lg:col-span-7 sticky top-24">
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 overflow-hidden shadow-xs">
              <div className="p-3.5 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between text-xs text-slate-600 dark:text-slate-400 bg-white dark:bg-slate-900">
                <span className="font-bold text-slate-800 dark:text-slate-200 flex items-center gap-1.5">
                  <MapPin className="w-4 h-4 text-blue-600" />
                  <span>Bản đồ hành trình tối ưu (OSRM Routing)</span>
                </span>
                <span className="text-[11px] text-slate-400 dark:text-slate-500">
                  Click vào điểm để xem thông tin
                </span>
              </div>

              <div className="h-[560px] w-full">
                {currentDay && (
                  <MapView
                    pois={currentDay.items.map((it) => ({
                      ...it.poi,
                      visit_order: it.visit_order,
                    }))}
                    selectedPOI={selectedPOI}
                    onSelectPOI={(poi) => setSelectedPOI(poi)}
                    center={
                      selectedPOI
                        ? [selectedPOI.latitude, selectedPOI.longitude]
                        : currentDay.items.length > 0
                        ? [currentDay.items[0].poi.latitude, currentDay.items[0].poi.longitude]
                        : [16.0544, 108.2022]
                    }
                    zoom={14}
                    routeGeometry={currentDay.route_geometry}
                  />
                )}
              </div>
            </div>
          </div>
        </div>
      </main>

      {/* Modal: P2 Semantic Search & Personalized POI Recommendations */}
      {isAddModalOpen && (
        <div className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/50 backdrop-blur-xs p-4 animate-in fade-in duration-150">
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-2xl max-w-xl w-full p-5 space-y-4 max-h-[85vh] flex flex-col">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
              <div>
                <h3 className="text-base font-extrabold text-slate-900 dark:text-white flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-blue-600" />
                  <span>
                    {t("Gợi ý ngữ nghĩa & Thêm vào Ngày", "Smart Semantic Search — Day")}{" "}
                    {currentDay?.day_number || 1}
                  </span>
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  {t(
                    `Hệ gợi ý lai 3 tầng tại ${trip.city || "Việt Nam"} (học từ sở thích & điểm bạn đã Thích)`,
                    `3-Stage Hybrid Recommender for ${trip.city || "Vietnam"}`
                  )}
                  {recommendationSource ? ` · ${recommendationSource}` : ""}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setIsAddModalOpen(false)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Semantic Search Bar + Indoor Filter */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                runSemanticSearch(addPoiSearch, addIndoorOnly);
              }}
              className="space-y-2"
            >
              <div className="flex items-center gap-2">
                <div className="relative flex-1">
                  <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
                  <input
                    type="text"
                    value={addPoiSearch}
                    onChange={(e) => setAddPoiSearch(e.target.value)}
                    placeholder={t(
                      "VD: quán cà phê yên tĩnh view đẹp, bảo tàng tránh mưa, ăn đặc sản...",
                      "e.g. quiet coffee shop, indoor museum, local seafood..."
                    )}
                    className="w-full pl-9 pr-3 py-2 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/80 text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-600"
                  />
                </div>
                <button
                  type="submit"
                  disabled={loadingPOIs}
                  className="px-3.5 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-bold transition shrink-0 disabled:opacity-50"
                >
                  {t("Tìm AI", "AI Search")}
                </button>
              </div>
              <div className="flex items-center justify-between text-[11px]">
                <label className="inline-flex items-center gap-1.5 font-semibold text-slate-600 dark:text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={addIndoorOnly}
                    onChange={(e) => {
                      const next = e.target.checked;
                      setAddIndoorOnly(next);
                      runSemanticSearch(addPoiSearch, next);
                    }}
                    className="rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                  />
                  <span>{t("Chỉ lọc điểm trong nhà / tránh mưa", "Indoor / rain-safe only")}</span>
                </label>
                <span className="text-slate-400">
                  {t(`${availablePOIs.length} gợi ý phù hợp`, `${availablePOIs.length} matches`)}
                </span>
              </div>
            </form>

            {/* POI List */}
            <div className="flex-1 overflow-y-auto space-y-2 pr-1 min-h-[220px] max-h-[380px]">
              {loadingPOIs ? (
                <div className="py-12 text-center text-xs text-slate-400">
                  <div className="w-6 h-6 border-2 border-blue-600 border-t-transparent rounded-full animate-spin mx-auto mb-2" />
                  <span>{t("Đang truy hồi ngữ nghĩa & xếp hạng gợi ý...", "Ranking semantic recommendations...")}</span>
                </div>
              ) : (() => {
                const dayPoiIds = new Set((currentDay?.items || []).map((it: any) => it.poi_id));
                const filtered = availablePOIs.filter((p) => !dayPoiIds.has(p.id));

                if (filtered.length === 0) {
                  return (
                    <div className="py-10 text-center text-xs text-slate-400">
                      {t(
                        "Không tìm thấy địa điểm phù hợp hoặc tất cả đã có trong ngày.",
                        "No matching locations or all are already added."
                      )}
                    </div>
                  );
                }

                return filtered.map((poi) => {
                  const isLiked = likedPoiIds.has(poi.id);
                  return (
                    <div
                      key={poi.id}
                      className="p-3 rounded-xl border border-slate-200 dark:border-slate-800 hover:border-blue-400 dark:hover:border-blue-600 transition flex items-start justify-between gap-3 bg-slate-50/50 dark:bg-slate-800/40"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5 mb-0.5">
                          <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300">
                            {poi.category || "Địa điểm"}
                          </span>
                          {poi.ai_score !== undefined && (
                            <span className="text-[10px] font-extrabold px-1.5 py-0.5 rounded bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300">
                              AI {Number(poi.ai_score).toFixed(1)}/10
                            </span>
                          )}
                          {poi.indoor_outdoor && (
                            <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                              {poi.indoor_outdoor === "indoor"
                                ? t("Trong nhà", "Indoor")
                                : poi.indoor_outdoor === "outdoor"
                                ? t("Ngoài trời", "Outdoor")
                                : t("Linh hoạt", "Both")}
                            </span>
                          )}
                          {poi.rating && (
                            <span className="text-[10px] font-bold text-amber-600 flex items-center gap-0.5">
                              ★ {poi.rating}
                            </span>
                          )}
                        </div>
                        <h5 className="text-xs font-bold text-slate-900 dark:text-slate-100 truncate">
                          {poi.name}
                        </h5>
                        {poi.ai_reason ? (
                          <p className="text-[11px] text-slate-500 dark:text-slate-400 line-clamp-2 mt-0.5">
                            {poi.ai_reason}
                          </p>
                        ) : (
                          <p className="text-[11px] text-slate-400 truncate mt-0.5">
                            {poi.address || poi.city}
                          </p>
                        )}
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        <button
                          type="button"
                          onClick={() => handleToggleLike(poi)}
                          title={t("Thích để cải thiện gợi ý", "Like to improve recommendations")}
                          className={`p-1.5 rounded-lg border transition ${
                            isLiked
                              ? "bg-rose-500 text-white border-rose-500"
                              : "bg-white dark:bg-slate-800 text-slate-400 hover:text-rose-500 border-slate-200 dark:border-slate-700"
                          }`}
                        >
                          <Heart className={`w-3.5 h-3.5 ${isLiked ? "fill-current" : ""}`} />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleAddPOIToCurrentDay(poi)}
                          className="px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold transition flex items-center gap-1"
                        >
                          <Plus className="w-3.5 h-3.5" />
                          <span>{t("Thêm", "Add")}</span>
                        </button>
                      </div>
                    </div>
                  );
                });
              })()}
            </div>
          </div>
        </div>
      )}

      {/* P3 Replan Preview Diff Modal */}
      <ReplanDiffModal
        proposal={pendingProposal}
        applying={applyingReplan}
        onApply={handleApplyProposal}
        onClose={() => setPendingProposal(null)}
      />

      {/* POI Detail Inspection Modal */}
      <PoiDetailModal poi={inspectPOI} isOpen={!!inspectPOI} onClose={() => setInspectPOI(null)} />

      {/* Share Trip Modal */}
      <ShareTripModal
        isOpen={isShareModalOpen}
        onClose={() => setIsShareModalOpen(false)}
        tripId={tripId}
        tripTitle={trip?.title}
        city={trip?.city}
      />

      {/* P4 AI Travel Copilot Floating Sidebar */}
      <CopilotDrawer
        tripId={tripId}
        city={trip?.city}
        dayNumber={currentDay?.day_number || 1}
        currentTimeMinutes={currentTimeMinutes}
        onProposalApplied={handleCopilotProposalApplied}
      />

      {/* Footer */}
      <footer className="text-center py-4 text-xs text-slate-400 border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
        ARIA — Adaptive Route Intelligence Assistant © 2026 • AI Engine Powered by Groq & LangChain
      </footer>
    </div>
  );
}
