"use client";

import { useState, useMemo } from "react";
import Link from "next/link";
import { planTripWithAI, fetchPOIs, selectParetoSolution, ObjectiveWeights } from "@/lib/api";
import ParetoExplorer from "@/components/trip/ParetoExplorer";
import { getCategoryLabel, formatCostVi, formatVnd } from "@/lib/formatters";
import CustomSelect, { CustomSelectGroup, CustomSelectOption } from "@/components/ui/CustomSelect";
import DualThumbRangeSlider from "@/components/ui/DualThumbRangeSlider";
import { useToast } from "@/components/ui/Toast";
import HeaderSettings from "@/components/ui/HeaderSettings";
import { useAppSettings } from "@/context/AppSettingsContext";
import { saveTripToHistory } from "@/lib/tripsHistory";
import { supabase } from "@/lib/supabase";
import {
  Sparkles,
  ArrowRight,
  BarChart3,
  Compass,
  Calendar,
  DollarSign,
  Users,
  CheckCircle2,
  ChevronLeft,
  PenLine,
  SlidersHorizontal,
  MapPin,
  Clock,
  Star,
  Check,
  Globe,
  Plus,
  Minus,
  Layers,
  Trash2,
  RotateCcw,
  Search,
  X,
} from "lucide-react";

import {
  REGIONS_DATA,
  ALL_PROVINCES_2025,
  CATEGORIZED_STYLES,
  GROUP_TYPES,
  normalizeVietnamese,
  RegionCity,
} from "@/lib/planConstants";

const QUICK_ALIAS_CHIPS: { label: string; provinceName: string; subArea?: string }[] = [
  { label: "Hội An (TP. Đà Nẵng)", provinceName: "TP. Đà Nẵng", subArea: "Hội An" },
  { label: "Đà Lạt (Lâm Đồng)", provinceName: "Lâm Đồng", subArea: "Đà Lạt" },
  { label: "Mũi Né (Lâm Đồng)", provinceName: "Lâm Đồng", subArea: "Mũi Né - Phan Thiết" },
  { label: "Phú Quốc (An Giang)", provinceName: "An Giang", subArea: "Phú Quốc" },
  { label: "Sa Pa (Lào Cai)", provinceName: "Lào Cai", subArea: "Sa Pa" },
  { label: "Vũng Tàu (TP. HCM)", provinceName: "TP. Hồ Chí Minh", subArea: "Vũng Tàu" },
  { label: "Quy Nhơn (Gia Lai)", provinceName: "Gia Lai", subArea: "Quy Nhơn" },
  { label: "Hà Giang (Tuyên Quang)", provinceName: "Tuyên Quang", subArea: "Đồng Văn" },
];

export default function PlanPage() {
  const { t, lang, currency, formatMoney } = useAppSettings();
  const { success, error: toastError } = useToast();
  const [inputMode, setInputMode] = useState<"builder" | "freetext">("builder");

  // Destination selection across 34 Vietnam provinces (2025 Resolution 202/2025/QH15)
  const [selectedRegionId, setSelectedRegionId] = useState("mien-trung");
  const [selectedCity, setSelectedCity] = useState("TP. Đà Nẵng");
  const [selectedSubArea, setSelectedSubArea] = useState<string>("");
  const [provinceSearchQuery, setProvinceSearchQuery] = useState("");

  // Synchronized duration: strictly 1 - 7 days
  const [numDays, setNumDays] = useState<number>(3);

  // Dual thumb budget range in VND: [minBudget, maxBudget]
  const [budgetRange, setBudgetRange] = useState<[number, number]>([0, 10_000_000]);

  // Group & Travel Styles
  const [selectedGroup, setSelectedGroup] = useState("couple");
  const [selectedStyles, setSelectedStyles] = useState<string[]>([
    "street_food",
    "heritage",
    "photography",
  ]);
  const [customNotes, setCustomNotes] = useState("");

  // Free text mode prompt & optional province lock (unchecked by default so dropdown never overrides free-text)
  const [freeTextPrompt, setFreeTextPrompt] = useState("");
  const [lockProvinceInFreeText, setLockProvinceInFreeText] = useState(false);

  // Travel pace for MO-TOPTW
  const [selectedPace, setSelectedPace] = useState<"relaxed" | "balanced" | "packed">("balanced");

  // Loading & Result states
  const [loading, setLoading] = useState(false);
  const [selectingPareto, setSelectingPareto] = useState(false);
  const [result, setResult] = useState<any | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // User POI customization states on recommended list
  const [excludedPoiIds, setExcludedPoiIds] = useState<number[]>([]);
  const [extraPois, setExtraPois] = useState<any[]>([]);
  const [isAddPoiModalOpen, setIsAddPoiModalOpen] = useState(false);
  const [cityCandidatePois, setCityCandidatePois] = useState<any[]>([]);
  const [loadingCandidatePois, setLoadingCandidatePois] = useState(false);
  const [candidateSearchText, setCandidateSearchText] = useState("");

  // Current region object & selected province object
  const currentRegion = useMemo(() => {
    return REGIONS_DATA.find((r) => r.id === selectedRegionId) || REGIONS_DATA[0];
  }, [selectedRegionId]);

  const selectedProvinceObj: RegionCity | undefined = useMemo(() => {
    return ALL_PROVINCES_2025.find((c) => c.name === selectedCity);
  }, [selectedCity]);

  // Instant search results matching new 2025 province name, old merged provinces, or tourist aliases
  const searchMatchedProvinces = useMemo(() => {
    const q = normalizeVietnamese(provinceSearchQuery);
    if (!q) return [];
    return ALL_PROVINCES_2025.map((prov) => {
      const matchedAlias =
        prov.aliases.find((a) => normalizeVietnamese(a).includes(q)) ||
        prov.mergedFrom.find((m) => normalizeVietnamese(m).includes(q));
      const matchedName = normalizeVietnamese(prov.name).includes(q);
      if (!matchedName && !matchedAlias) return null;
      return { prov, matchedAlias };
    }).filter(Boolean) as { prov: RegionCity; matchedAlias?: string }[];
  }, [provinceSearchQuery]);

  // Formatted Region Select Groups
  const regionSelectGroups: CustomSelectGroup[] = useMemo(() => {
    return [
      {
        label: "Việt Nam — 34 Tỉnh/Thành (Nghị quyết 202/2025/QH15)",
        options: REGIONS_DATA.map((r) => ({
          value: r.id,
          label: r.name,
          badge: `${r.cities.length} tỉnh/TP`,
        })),
      },
    ];
  }, []);

  // Formatted City Select Options within current region
  const citySelectOptions: CustomSelectOption[] = useMemo(() => {
    return currentRegion.cities.map((c) => ({
      value: c.name,
      label: c.name,
      badge: c.mergedFrom.length > 1 ? `Gộp ${c.mergedFrom.length} tỉnh` : undefined,
      desc:
        c.mergedFrom.length > 1
          ? `Gồm: ${c.mergedFrom.join(", ")} — ${c.desc}`
          : c.desc,
    }));
  }, [currentRegion]);

  const selectProvinceWithRegion = (provinceName: string, subArea?: string) => {
    const region = REGIONS_DATA.find((r) => r.cities.some((c) => c.name === provinceName));
    if (region) {
      setSelectedRegionId(region.id);
    }
    setSelectedCity(provinceName);
    setSelectedSubArea(subArea || "");
    setProvinceSearchQuery("");
    setCityCandidatePois([]);
  };

  const handleRegionChange = (newRegionId: string) => {
    setSelectedRegionId(newRegionId);
    const region = REGIONS_DATA.find((r) => r.id === newRegionId);
    if (region && region.cities.length > 0) {
      setSelectedCity(region.cities[0].name);
      setSelectedSubArea("");
      setCityCandidatePois([]);
    }
  };

  const toggleStyle = (id: string) => {
    setSelectedStyles((prev) =>
      prev.includes(id) ? prev.filter((s) => s !== id) : [...prev, id]
    );
  };

  // Helper text for budget
  const budgetDisplayText = useMemo(() => {
    const [minB, maxB] = budgetRange;
    if (minB === 0 && maxB >= 50_000_000) {
      return "Không giới hạn";
    }
    if (minB === 0) {
      return `Dưới ${formatVnd(maxB)}`;
    }
    if (maxB >= 50_000_000) {
      return `Từ ${formatVnd(minB)} trở lên`;
    }
    return `Từ ${formatVnd(minB)} đến ${formatVnd(maxB)}`;
  }, [budgetRange]);

  // Merged POI list with user customizations
  const allDisplayPois = useMemo(() => {
    if (!result || !result.recommended_pois) return [];
    return [...result.recommended_pois, ...extraPois];
  }, [result, extraPois]);

  const activePoisCount = useMemo(() => {
    return allDisplayPois.filter((p) => !excludedPoiIds.includes(p.id)).length;
  }, [allDisplayPois, excludedPoiIds]);

  const toggleExcludePoi = (id: number) => {
    setExcludedPoiIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const handleOpenAddPoiModal = async () => {
    setIsAddPoiModalOpen(true);
    setCandidateSearchText("");
    if (cityCandidatePois.length === 0 && (result?.city || selectedCity)) {
      setLoadingCandidatePois(true);
      try {
        const res = await fetchPOIs(result?.city || selectedCity);
        if (res && res.data) {
          setCityCandidatePois(res.data);
        }
      } catch (err) {
        console.error("Failed to load candidate POIs", err);
      } finally {
        setLoadingCandidatePois(false);
      }
    }
  };

  const handleAddCandidatePoi = (poi: any) => {
    if (allDisplayPois.some((p) => p.id === poi.id)) {
      if (excludedPoiIds.includes(poi.id)) {
        setExcludedPoiIds((prev) => prev.filter((id) => id !== poi.id));
      }
      setIsAddPoiModalOpen(false);
      return;
    }
    const newPoi = {
      ...poi,
      ai_score: 9.0,
      ai_reason: t("Địa điểm do bạn thêm vào lộ trình", "Custom stop added by you"),
    };
    setExtraPois((prev) => [...prev, newPoi]);
    setIsAddPoiModalOpen(false);
    success(
      t("Đã thêm địa điểm", "Stop added"),
      t(`Đã thêm ${poi.name} vào danh sách đề xuất.`, `Added ${poi.name}.`)
    );
  };

  const promptMentionsDifferentProvince = (promptText: string, currentProvinceName: string): boolean => {
    const normPrompt = normalizeVietnamese(promptText);
    if (!normPrompt) return false;
    for (const prov of ALL_PROVINCES_2025) {
      if (prov.name === currentProvinceName) continue;
      const terms = [prov.name, prov.shortName, ...prov.mergedFrom, ...prov.aliases];
      for (const term of terms) {
        const normTerm = normalizeVietnamese(term);
        if (normTerm.length < 3) continue;
        // Word-boundary check ensures short province names like "hue" (Huế) match accurately
        const escaped = normTerm.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const boundaryRegex = new RegExp(`(^|[^a-z0-9])${escaped}([^a-z0-9]|$)`);
        if (boundaryRegex.test(normPrompt)) {
          return true;
        }
      }
    }
    return false;
  };

  const handlePlan = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setErrorMsg(null);

    const validDays = Math.max(1, Math.min(Number(numDays) || 1, 7));

    try {
      const {
        data: { user },
      } = await supabase.auth.getUser();

      let data: any;
      if (inputMode === "builder") {
        const effectiveBudgetVnd =
          budgetRange[1] >= 50_000_000 ? 20_000_000 : Math.max(500_000, budgetRange[1]);

        data = await planTripWithAI({
          city: selectedCity,
          sub_area: selectedSubArea || undefined,
          num_days: validDays,
          budget_vnd: effectiveBudgetVnd,
          group_type: selectedGroup,
          travel_style: selectedStyles,
          pace: selectedPace,
          user_prompt: customNotes.trim() || undefined,
          user_id: user?.id,
        });
      } else {
        const trimmedPrompt = freeTextPrompt.trim();
        if (!trimmedPrompt) {
          setErrorMsg("Vui lòng nhập nội dung yêu cầu chuyến đi.");
          setLoading(false);
          return;
        }
        const shouldUseLockedProvince =
          lockProvinceInFreeText &&
          !promptMentionsDifferentProvince(trimmedPrompt, selectedCity);

        data = await planTripWithAI({
          user_prompt: trimmedPrompt,
          city: shouldUseLockedProvince ? selectedCity : undefined,
          sub_area: shouldUseLockedProvince ? selectedSubArea || undefined : undefined,
          pace: selectedPace,
          user_id: user?.id,
        });
      }

      setExcludedPoiIds([]);
      setExtraPois([]);
      setCityCandidatePois([]);
      setResult(data);
      const resolvedCityName = data?.city || selectedCity;
      const resolvedDays = data?.num_days || validDays;
      if (data && data.trip_id) {
        saveTripToHistory({
          id: data.trip_id,
          title: `Chuyến đi ${resolvedCityName} (${resolvedDays} ngày)`,
          city: resolvedCityName,
          num_days: resolvedDays,
          data: data,
        });
      }
      success(
        "Tạo lịch trình thành công",
        `Đã tối ưu ${data?.pareto_solutions?.length || 1} phương án Pareto (${resolvedDays} ngày tại ${resolvedCityName})`
      );
    } catch (err: any) {
      const msg = err.message || "Đã xảy ra lỗi khi tạo lịch trình với AI.";
      setErrorMsg(msg);
      toastError("Lỗi tạo lịch trình", msg);
    } finally {
      setLoading(false);
    }
  };

  const applyParetoUpdate = async (payload: { solution_id?: string; weights?: ObjectiveWeights }) => {
    if (!result?.trip_id) return;
    setSelectingPareto(true);
    try {
      const res = await selectParetoSolution(result.trip_id, payload);
      const updated = {
        ...result,
        days: res.days,
        selected_solution_id: res.selected_solution_id,
        objective_weights: res.objective_weights,
        objective_metrics: res.objective_metrics,
        hypervolume: res.hypervolume ?? result.hypervolume,
      };
      setResult(updated);
      saveTripToHistory({
        id: result.trip_id,
        title: `Chuyến đi ${result.city} (${result.num_days} ngày)`,
        city: result.city,
        num_days: result.num_days,
        data: updated,
      });
      success(
        t("Đã đổi phương án Pareto", "Switched Pareto Plan"),
        res.selected_solution?.label || t("Đã cập nhật lịch trình tối ưu.", "Itinerary updated.")
      );
    } catch (err: any) {
      toastError(t("Lỗi chọn phương án", "Pareto selection failed"), err.message || "Không thể chuyển phương án.");
    } finally {
      setSelectingPareto(false);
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
          <span className="text-xs bg-slate-100 dark:bg-slate-800 text-slate-800 dark:text-slate-200 font-bold px-2.5 py-0.5 rounded-full flex items-center gap-1.5 border border-slate-200 dark:border-slate-700">
            <Sparkles className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" />
            <span>{t("Lập kế hoạch lộ trình thông minh", "Smart Route Planner")}</span>
          </span>
        </div>

        <div className="flex items-center gap-2">
          <Link
            href="/benchmark"
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold bg-slate-100 hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700 transition"
          >
            <BarChart3 className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
            <span>{t("Thực nghiệm", "Benchmark")}</span>
          </Link>
          <HeaderSettings />
        </div>
      </header>

      {/* Main Container */}
      <main className="flex-1 max-w-7xl w-full mx-auto p-4 sm:p-6 lg:p-8">
        {!result ? (
          <div>
            {/* Header Title Banner */}
            <div className="text-center mb-8">
              <span className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-slate-600 dark:text-slate-400 bg-slate-100 dark:bg-slate-800 px-3 py-1 rounded-full mb-3 border border-slate-200 dark:border-slate-700">
                <Compass className="w-3.5 h-3.5 text-blue-600" />
                <span>34 Tỉnh/Thành Việt Nam (2025) • 1.020 Địa điểm chuẩn hóa</span>
              </span>
              <h1 className="text-3xl sm:text-4xl font-extrabold text-slate-900 dark:text-slate-100 tracking-tight">
                Thiết lập chuyến đi của bạn
              </h1>
              <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">
                Chọn trực tiếp 34 tỉnh/thành sau sáp nhập 2025 hoặc tìm theo địa danh quen thuộc (Hội An, Đà Lạt, Phú Quốc, Sa Pa...) để AI tối ưu hóa lịch trình.
              </p>
            </div>

            {errorMsg && (
              <div className="mb-6 p-4 rounded-xl bg-rose-50 text-rose-700 text-sm border border-rose-200 flex items-center gap-2 max-w-3xl mx-auto">
                <span className="w-2 h-2 rounded-full bg-rose-600 shrink-0" />
                <span>{errorMsg}</span>
              </div>
            )}

            <form
              onSubmit={handlePlan}
              className="bg-white dark:bg-slate-900 p-6 sm:p-8 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-sm space-y-7"
            >
              {/* Row 1: Destination (34 Provinces 2025 Search + Cascading Dropdowns) */}
              <div className="space-y-4">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <label className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-slate-700 dark:text-slate-300">
                    <MapPin className="w-4 h-4 text-blue-600" />
                    <span>Điểm đến du lịch (34 tỉnh/thành phố 2025)</span>
                  </label>
                  <span className="text-[11px] font-semibold text-blue-600 dark:text-blue-400">
                    Hỗ trợ tìm theo cả tỉnh mới & địa danh cũ
                  </span>
                </div>

                {/* Quick Search Bar across all 34 provinces & aliases */}
                <div className="relative">
                  <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-3" />
                  <input
                    type="text"
                    value={provinceSearchQuery}
                    onChange={(e) => setProvinceSearchQuery(e.target.value)}
                    placeholder="Tìm nhanh: Hội An, Đà Lạt, Phú Quốc, Mũi Né, Sa Pa, Vũng Tàu, Quy Nhơn, Hà Giang, Quảng Bình..."
                    className="w-full pl-10 pr-9 py-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50/80 dark:bg-slate-800/70 text-xs text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-600"
                  />
                  {provinceSearchQuery && (
                    <button
                      type="button"
                      onClick={() => setProvinceSearchQuery("")}
                      className="absolute right-2.5 top-2.5 p-0.5 text-slate-400 hover:text-slate-600"
                    >
                      <X className="w-4 h-4" />
                    </button>
                  )}

                  {provinceSearchQuery.trim() && (
                    <div className="absolute left-0 right-0 mt-1.5 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl shadow-xl z-[9999] max-h-64 overflow-y-auto divide-y divide-slate-100 dark:divide-slate-800">
                      {searchMatchedProvinces.length === 0 ? (
                        <div className="p-3.5 text-xs text-slate-400 text-center">
                          Không tìm thấy tỉnh/địa danh phù hợp.
                        </div>
                      ) : (
                        searchMatchedProvinces.map(({ prov, matchedAlias }) => (
                          <button
                            key={prov.code}
                            type="button"
                            onClick={() => {
                              const matchedSub = prov.featuredSubAreas?.find((sa) =>
                                normalizeVietnamese(sa).includes(normalizeVietnamese(provinceSearchQuery))
                              );
                              selectProvinceWithRegion(prov.name, matchedSub);
                            }}
                            className="w-full px-4 py-2.5 text-left hover:bg-blue-50 dark:hover:bg-blue-950/40 transition flex items-center justify-between gap-2"
                          >
                            <div className="min-w-0">
                              <div className="flex items-center gap-2">
                                <span className="text-xs font-bold text-slate-900 dark:text-slate-100">
                                  {prov.name}
                                </span>
                                {matchedAlias && (
                                  <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 border border-blue-100 dark:border-blue-800">
                                    Khớp: {matchedAlias}
                                  </span>
                                )}
                              </div>
                              <p className="text-[11px] text-slate-500 dark:text-slate-400 truncate mt-0.5">
                                {prov.mergedFrom.length > 1
                                  ? `Sáp nhập từ: ${prov.mergedFrom.join(", ")}`
                                  : prov.desc}
                              </p>
                            </div>
                            <ArrowRight className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                          </button>
                        ))
                      )}
                    </div>
                  )}
                </div>

                {/* Popular alias chips */}
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] font-semibold text-slate-400 mr-1">Gợi ý nhanh:</span>
                  {QUICK_ALIAS_CHIPS.map((chip) => {
                    const isActive =
                      selectedCity === chip.provinceName &&
                      (chip.subArea ? selectedSubArea === chip.subArea : !selectedSubArea);
                    return (
                      <button
                        key={chip.label}
                        type="button"
                        onClick={() => selectProvinceWithRegion(chip.provinceName, chip.subArea)}
                        className={`text-[11px] font-semibold px-2.5 py-1 rounded-full border transition ${
                          isActive
                            ? "bg-blue-600 text-white border-blue-600"
                            : "bg-slate-50 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-blue-400"
                        }`}
                      >
                        {chip.label}
                      </button>
                    );
                  })}
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <CustomSelect
                    label="Vùng / Miền"
                    icon={<Globe className="w-4 h-4" />}
                    value={selectedRegionId}
                    onChange={handleRegionChange}
                    groups={regionSelectGroups}
                  />

                  <CustomSelect
                    label="Tỉnh / Thành phố (Chuẩn 2025)"
                    icon={<MapPin className="w-4 h-4" />}
                    value={selectedCity}
                    onChange={(val) => {
                      setSelectedCity(val);
                      setSelectedSubArea("");
                      setCityCandidatePois([]);
                    }}
                    options={citySelectOptions}
                  />
                </div>

                {/* Selected Province info & optional Sub-Area focus */}
                {selectedProvinceObj && (
                  <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/50 border border-slate-200/80 dark:border-slate-700/80 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-xs text-slate-600 dark:text-slate-300 flex items-center gap-1.5">
                        <span className="w-1.5 h-1.5 rounded-full bg-blue-600 inline-block shrink-0" />
                        <span>{selectedProvinceObj.desc}</span>
                      </p>
                      {selectedProvinceObj.mergedFrom.length > 1 && (
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300 border border-amber-200 dark:border-amber-800">
                          Sáp nhập 2025: {selectedProvinceObj.mergedFrom.join(" + ")}
                        </span>
                      )}
                    </div>

                    {selectedProvinceObj.featuredSubAreas && selectedProvinceObj.featuredSubAreas.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 pt-1">
                        <span className="text-[11px] font-semibold text-slate-500">Ưu tiên khu vực:</span>
                        <button
                          type="button"
                          onClick={() => setSelectedSubArea("")}
                          className={`text-[11px] font-semibold px-2.5 py-0.5 rounded-lg border transition ${
                            !selectedSubArea
                              ? "bg-slate-900 dark:bg-blue-600 text-white border-slate-900 dark:border-blue-600"
                              : "bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700"
                          }`}
                        >
                          Toàn tỉnh
                        </button>
                        {selectedProvinceObj.featuredSubAreas.map((sub) => (
                          <button
                            key={sub}
                            type="button"
                            onClick={() => setSelectedSubArea(sub)}
                            className={`text-[11px] font-semibold px-2.5 py-0.5 rounded-lg border transition ${
                              selectedSubArea === sub
                                ? "bg-slate-900 dark:bg-blue-600 text-white border-slate-900 dark:border-blue-600"
                                : "bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-blue-400"
                            }`}
                          >
                            {sub}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Mode Switcher Tabs */}
              <div className="border-t border-slate-100 dark:border-slate-800 pt-6">
                <div className="flex items-center justify-between mb-4">
                  <span className="text-xs font-bold uppercase tracking-wider text-slate-700 dark:text-slate-300">
                    Phương thức nhập yêu cầu
                  </span>
                  <div className="flex items-center bg-slate-100 dark:bg-slate-800 p-1 rounded-xl border border-slate-200 dark:border-slate-700">
                    <button
                      type="button"
                      onClick={() => setInputMode("builder")}
                      className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold transition ${
                        inputMode === "builder"
                          ? "bg-white dark:bg-slate-700 text-slate-900 dark:text-slate-100 shadow-sm"
                          : "text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100"
                      }`}
                    >
                      <SlidersHorizontal className="w-3.5 h-3.5" />
                      <span>Chọn tiêu chí</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setInputMode("freetext")}
                      className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold transition ${
                        inputMode === "freetext"
                          ? "bg-white dark:bg-slate-700 text-slate-900 dark:text-slate-100 shadow-sm"
                          : "text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100"
                      }`}
                    >
                      <PenLine className="w-3.5 h-3.5" />
                      <span>Viết tự do</span>
                    </button>
                  </div>
                </div>

                {/* Mode 1: Structured Builder Mode */}
                {inputMode === "builder" ? (
                  <div className="space-y-6">
                    {/* Row 2: Duration (1-7 days), Budget & Group Type */}
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                      {/* 1. Compact Days Stepper (strictly 1 - 7 days) */}
                      <div className="p-4 rounded-2xl bg-slate-50/70 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 flex flex-col justify-between">
                        <div className="flex items-center justify-between mb-2">
                          <label className="flex items-center gap-1.5 text-xs font-bold text-slate-700 dark:text-slate-200">
                            <Calendar className="w-3.5 h-3.5 text-blue-600" />
                            <span>Số ngày</span>
                          </label>
                          <span className="text-[11px] font-semibold text-slate-400">1 – 7 ngày</span>
                        </div>

                        <div className="flex items-center justify-between bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl p-1.5 shadow-2xs">
                          <button
                            type="button"
                            onClick={() => setNumDays((prev) => Math.max(1, prev - 1))}
                            disabled={numDays <= 1}
                            className="w-8 h-8 rounded-lg flex items-center justify-center text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-30 disabled:cursor-not-allowed transition"
                            title="Giảm 1 ngày"
                          >
                            <Minus className="w-4 h-4" />
                          </button>

                          <div className="flex items-baseline gap-1">
                            <input
                              type="number"
                              min={1}
                              max={7}
                              value={numDays}
                              onChange={(e) => {
                                const val = parseInt(e.target.value, 10);
                                setNumDays(isNaN(val) ? 1 : Math.max(1, Math.min(val, 7)));
                              }}
                              className="w-12 text-center text-lg font-black text-slate-900 dark:text-slate-100 bg-transparent focus:outline-none"
                            />
                            <span className="text-xs font-bold text-slate-500">ngày</span>
                          </div>

                          <button
                            type="button"
                            onClick={() => setNumDays((prev) => Math.min(7, prev + 1))}
                            disabled={numDays >= 7}
                            className="w-8 h-8 rounded-lg flex items-center justify-center text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-30 disabled:cursor-not-allowed transition"
                            title="Tăng 1 ngày"
                          >
                            <Plus className="w-4 h-4" />
                          </button>
                        </div>

                        <div className="flex items-center gap-1.5 mt-2.5">
                          {[1, 2, 3, 5, 7].map((preset) => (
                            <button
                              key={preset}
                              type="button"
                              onClick={() => setNumDays(preset)}
                              className={`flex-1 py-1 rounded-md text-[11px] font-bold transition border ${
                                numDays === preset
                                  ? "bg-blue-600 text-white border-blue-600 shadow-2xs"
                                  : "bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-100"
                              }`}
                            >
                              {preset}N
                            </button>
                          ))}
                        </div>
                      </div>

                      {/* 2. Budget Range Slider */}
                      <div className="p-4 rounded-2xl bg-slate-50/70 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 flex flex-col justify-between">
                        <div className="flex items-center justify-between mb-1">
                          <label className="flex items-center gap-1.5 text-xs font-bold text-slate-700 dark:text-slate-200">
                            <DollarSign className="w-3.5 h-3.5 text-emerald-600" />
                            <span>Khoảng ngân sách</span>
                          </label>
                          <span className="text-xs font-bold text-blue-700 bg-blue-50 px-2 py-0.5 rounded border border-blue-200">
                            {budgetDisplayText}
                          </span>
                        </div>

                        <div className="mt-1">
                          <DualThumbRangeSlider
                            min={0}
                            max={50_000_000}
                            step={1_000_000}
                            minValue={budgetRange[0]}
                            maxValue={budgetRange[1]}
                            onChange={(min, max) => setBudgetRange([min, max])}
                          />
                        </div>

                        <p className="text-[10px] text-slate-400 dark:text-slate-500 mt-2">
                          Kéo 2 chấm để chọn sàn & trần (Mốc 0 ₫ tương đương không giới hạn).
                        </p>
                      </div>

                      {/* 3. Group Type */}
                      <div className="p-4 rounded-2xl bg-slate-50/70 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 flex flex-col justify-between">
                        <div className="flex items-center justify-between mb-2">
                          <label className="flex items-center gap-1.5 text-xs font-bold text-slate-700 dark:text-slate-200">
                            <Users className="w-3.5 h-3.5 text-purple-600" />
                            <span>Đối tượng đi cùng</span>
                          </label>
                          <span className="text-[11px] font-semibold text-slate-400">Tùy chọn</span>
                        </div>

                        <div className="grid grid-cols-2 gap-2 my-auto">
                          {GROUP_TYPES.map((g) => (
                            <button
                              key={g.id}
                              type="button"
                              onClick={() => setSelectedGroup(g.id)}
                              className={`p-2 rounded-xl border text-xs font-semibold transition text-center ${
                                selectedGroup === g.id
                                  ? "bg-slate-900 dark:bg-blue-600 border-slate-900 dark:border-blue-600 text-white font-bold"
                                  : "bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:border-slate-300"
                              }`}
                            >
                              {g.label}
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>

                    {/* Row 3: Travel Styles */}
                    <div>
                      <div className="flex items-center justify-between mb-3">
                        <label className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-slate-700 dark:text-slate-300">
                          <Compass className="w-3.5 h-3.5 text-blue-600" />
                          <span>Sở thích & Phong cách trải nghiệm</span>
                        </label>
                        <span className="text-[11px] text-blue-600 font-bold bg-blue-50 px-2.5 py-0.5 rounded border border-blue-100">
                          Đã chọn {selectedStyles.length} mục
                        </span>
                      </div>

                      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3.5">
                        {CATEGORIZED_STYLES.map((group) => {
                          const IconComp = group.icon;
                          return (
                            <div
                              key={group.id}
                              className="p-3.5 bg-slate-50/60 dark:bg-slate-800/50 rounded-2xl border border-slate-200 dark:border-slate-700 flex flex-col justify-between"
                            >
                              <div className="flex items-center gap-2 mb-2.5">
                                <span className="p-1.5 bg-white dark:bg-slate-700 rounded-lg border border-slate-200 dark:border-slate-600 text-blue-600 dark:text-blue-400">
                                  <IconComp className="w-3.5 h-3.5" />
                                </span>
                                <span className="text-xs font-extrabold text-slate-800 dark:text-slate-200">
                                  {group.name}
                                </span>
                              </div>

                              <div className="space-y-2">
                                {group.items.map((item) => {
                                  const active = selectedStyles.includes(item.id);
                                  return (
                                    <button
                                      key={item.id}
                                      type="button"
                                      onClick={() => toggleStyle(item.id)}
                                      className={`w-full p-2.5 rounded-xl border text-left transition flex flex-col justify-between ${
                                        active
                                          ? "bg-white dark:bg-blue-950/20 border-blue-600 dark:border-blue-500 ring-1 ring-blue-600 dark:ring-blue-500 text-blue-950 dark:text-blue-300 shadow-xs"
                                          : "bg-white dark:bg-slate-800 border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:border-slate-300 dark:hover:border-slate-600"
                                      }`}
                                    >
                                      <div className="flex items-start justify-between gap-1 mb-0.5">
                                        <span
                                          className={`text-xs font-bold ${
                                            active
                                              ? "text-blue-900 dark:text-blue-200"
                                              : "text-slate-900 dark:text-slate-100"
                                          }`}
                                        >
                                          {item.label}
                                        </span>
                                        <div
                                          className={`w-3.5 h-3.5 rounded-md border flex items-center justify-center transition shrink-0 ml-1.5 ${
                                            active
                                              ? "bg-blue-600 border-blue-600 text-white"
                                              : "border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-700"
                                          }`}
                                        >
                                          {active && <Check className="w-2.5 h-2.5 stroke-[3]" />}
                                        </div>
                                      </div>
                                      <p className="text-[10px] text-slate-400 dark:text-slate-500 line-clamp-2 leading-tight">
                                        {item.desc}
                                      </p>
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>

                    {/* Pace selector + Optional extra note */}
                    <div className="grid grid-cols-1 md:grid-cols-12 gap-4">
                      <div className="md:col-span-5">
                        <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1.5">
                          Nhịp độ lịch trình (Pacing)
                        </label>
                        <div className="grid grid-cols-3 gap-1.5">
                          {(
                            [
                              { id: "relaxed", label: "Thư thả (≤7h)" },
                              { id: "balanced", label: "Cân bằng (≤9h)" },
                              { id: "packed", label: "Khám phá (≤11h)" },
                            ] as const
                          ).map((p) => (
                            <button
                              key={p.id}
                              type="button"
                              onClick={() => setSelectedPace(p.id)}
                              className={`py-2 px-2 rounded-xl border text-[11px] font-bold transition ${
                                selectedPace === p.id
                                  ? "bg-slate-900 dark:bg-blue-600 text-white border-slate-900 dark:border-blue-600"
                                  : "bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-blue-400"
                              }`}
                            >
                              {p.label}
                            </button>
                          ))}
                        </div>
                      </div>
                      <div className="md:col-span-7">
                        <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1.5">
                          Yêu cầu đặc biệt khác (tùy chọn)
                        </label>
                        <input
                          type="text"
                          value={customNotes}
                          onChange={(e) => setCustomNotes(e.target.value)}
                          placeholder="Ví dụ: Thích quán cafe view hoàng hôn, hạn chế đi bộ trưa nắng, ưu tiên đồ ăn chay..."
                          className="w-full px-4 py-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-xs text-slate-800 dark:text-slate-200 placeholder:text-slate-400 dark:placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-600"
                        />
                      </div>
                    </div>
                  </div>
                ) : (
                  /* Mode 2: Free Text Prompt Mode */
                  <div className="space-y-3">
                    <label className="block text-xs font-bold text-slate-700 dark:text-slate-300">
                      Nhập tự do yêu cầu & sở thích của bạn
                    </label>
                    <textarea
                      rows={5}
                      required={inputMode === "freetext"}
                      value={freeTextPrompt}
                      onChange={(e) => setFreeTextPrompt(e.target.value)}
                      placeholder={t(
                        "Ví dụ: Tôi muốn đi Đà Lạt 3 ngày với ngân sách tầm 6 triệu VND, thích ẩm thực đường phố, chụp ảnh ở quán cafe đẹp, đi cùng người yêu...",
                        "Example: I want a 3-day trip to Da Lat with a budget around \$250, interested in street food, scenic cafes, and romantic spots..."
                      )}
                      className="w-full p-4 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-600 text-sm text-slate-800 dark:text-slate-200 placeholder:text-slate-400 dark:placeholder:text-slate-500"
                    />
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200/80 dark:border-slate-700/80">
                      <label className="flex items-center gap-2 text-xs font-semibold text-slate-700 dark:text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={lockProvinceInFreeText}
                          onChange={(e) => setLockProvinceInFreeText(e.target.checked)}
                          className="rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                        />
                        <span>
                          Khóa tỉnh/thành đã chọn ở trên (<strong>{selectedCity}</strong>)
                        </span>
                      </label>
                      <span className="text-[11px] text-slate-500 dark:text-slate-400">
                        {lockProvinceInFreeText
                          ? "Sẽ ưu tiên tỉnh đã chọn nếu mô tả không nhắc tỉnh khác."
                          : "AI tự động nhận diện tỉnh/thành từ mô tả tự do của bạn."}
                      </span>
                    </div>
                  </div>
                )}
              </div>

              {/* Submit Button */}
              <button
                type="submit"
                disabled={loading}
                className="w-full py-3.5 px-6 bg-slate-900 hover:bg-slate-800 text-white font-bold text-sm rounded-xl shadow-md transition flex items-center justify-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {loading ? (
                  <>
                    <span className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin"></span>
                    <span>AI đang phân tích sở thích & tối ưu lộ trình...</span>
                  </>
                ) : (
                  <>
                    <Sparkles className="w-4 h-4 text-amber-400" />
                    <span>Tạo kế hoạch thông minh với AI</span>
                    <ArrowRight className="w-4 h-4 ml-1" />
                  </>
                )}
              </button>
            </form>
          </div>
        ) : (
          /* Results View */
          <div className="space-y-6">
            {/* Header Banner */}
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 bg-white dark:bg-slate-900 p-6 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs">
              <div className="flex items-center gap-4">
                <div className="w-12 h-12 rounded-2xl bg-emerald-50 border border-emerald-200 flex items-center justify-center shrink-0">
                  <CheckCircle2 className="w-6 h-6 text-emerald-600" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] font-extrabold uppercase tracking-wider text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200">
                      Đã tối ưu lộ trình
                    </span>
                    <span className="text-xs text-slate-400">•</span>
                    <span className="text-xs font-semibold text-slate-500 dark:text-slate-400">
                      Mã chuyến đi #{result.trip_id?.slice(0, 8) || "draft"}
                    </span>
                  </div>
                  <h2 className="text-2xl font-black text-slate-900 dark:text-slate-100 mt-1">
                    Kế hoạch khám phá: {result.sub_area ? `${result.sub_area} — ` : ""}
                    {result.city} ({result.num_days} ngày)
                  </h2>
                </div>
              </div>

              <div className="flex items-center gap-2.5">
                {result.trip_id && (
                  <Link
                    href={`/trips/${result.trip_id}`}
                    className="text-xs font-bold px-5 py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-xl shadow-sm transition flex items-center gap-2"
                  >
                    <Compass className="w-4 h-4" />
                    <span>Xem bản đồ lộ trình & Timeline</span>
                    <ArrowRight className="w-3.5 h-3.5" />
                  </Link>
                )}
                <button
                  onClick={() => {
                    setResult(null);
                    setExcludedPoiIds([]);
                    setExtraPois([]);
                    setCityCandidatePois([]);
                  }}
                  className="text-xs font-bold px-4 py-2.5 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 rounded-xl transition"
                >
                  Thiết lập lại
                </button>
              </div>
            </div>

            {/* Extracted Intent Badges */}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="bg-white dark:bg-slate-900 p-4 rounded-xl border border-slate-200 dark:border-slate-800 shadow-xs flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-blue-50 border border-blue-100 flex items-center justify-center shrink-0">
                  <Calendar className="w-5 h-5 text-blue-600" />
                </div>
                <div>
                  <span className="text-[11px] font-semibold text-slate-400 dark:text-slate-500 uppercase block">
                    Thời gian
                  </span>
                  <p className="text-sm font-bold text-slate-900 dark:text-slate-100 mt-0.5">
                    {result.intent?.num_days || result.num_days} Ngày trải nghiệm
                  </p>
                </div>
              </div>

              <div className="bg-white dark:bg-slate-900 p-4 rounded-xl border border-slate-200 dark:border-slate-800 shadow-xs flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-emerald-50 border border-emerald-100 flex items-center justify-center shrink-0">
                  <DollarSign className="w-5 h-5 text-emerald-600" />
                </div>
                <div>
                  <span className="text-[11px] font-semibold text-slate-400 dark:text-slate-500 uppercase block">
                    Ngân sách
                  </span>
                  <p className="text-sm font-bold text-slate-900 dark:text-slate-100 mt-0.5 truncate">
                    {inputMode === "freetext" && result.intent?.budget_usd
                      ? formatMoney(Math.round(Number(result.intent.budget_usd) * 25000))
                      : budgetDisplayText}
                  </p>
                </div>
              </div>

              <div className="bg-white dark:bg-slate-900 p-4 rounded-xl border border-slate-200 dark:border-slate-800 shadow-xs flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-purple-50 border border-purple-100 flex items-center justify-center shrink-0">
                  <Users className="w-5 h-5 text-purple-600" />
                </div>
                <div>
                  <span className="text-[11px] font-semibold text-slate-400 dark:text-slate-500 uppercase block">
                    Nhóm đi
                  </span>
                  <p className="text-sm font-bold text-slate-900 dark:text-slate-100 mt-0.5 capitalize truncate">
                    {GROUP_TYPES.find((g) => g.id === result.intent?.group_type)?.label ||
                      result.intent?.group_type ||
                      "Cặp đôi"}
                  </p>
                </div>
              </div>

              <div className="bg-white dark:bg-slate-900 p-4 rounded-xl border border-slate-200 dark:border-slate-800 shadow-xs flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-amber-50 border border-amber-100 flex items-center justify-center shrink-0">
                  <Compass className="w-5 h-5 text-amber-600" />
                </div>
                <div className="min-w-0">
                  <span className="text-[11px] font-semibold text-slate-400 dark:text-slate-500 uppercase block">
                    Phong cách
                  </span>
                  <p className="text-sm font-bold text-slate-900 dark:text-slate-100 mt-0.5 truncate">
                    {Array.isArray(result.intent?.travel_style)
                      ? result.intent.travel_style.join(", ")
                      : "Tổng hợp hài hòa"}
                  </p>
                </div>
              </div>
            </div>

            {/* Multi-Objective Pareto Front Explorer */}
            {Array.isArray(result.pareto_solutions) && result.pareto_solutions.length > 0 && (
              <ParetoExplorer
                paretoSolutions={result.pareto_solutions}
                selectedSolutionId={result.selected_solution_id}
                initialWeights={result.objective_weights}
                hypervolume={result.hypervolume || result.objective_metrics?.hypervolume || 0}
                selecting={selectingPareto}
                onSelectSolution={(sid) => applyParetoUpdate({ solution_id: sid })}
                onSelectByWeights={(weights) => applyParetoUpdate({ weights })}
              />
            )}

            {/* Quick Day-by-Day Preview of Currently Active Pareto Itinerary */}
            {Array.isArray(result.days) && result.days.length > 0 && (
              <div className="bg-white dark:bg-slate-900 p-5 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-extrabold text-slate-900 dark:text-white flex items-center gap-2">
                    <Calendar className="w-4 h-4 text-blue-600" />
                    <span>
                      {t("Xem nhanh lịch trình phương án đang chọn", "Active Pareto Schedule Preview")}
                    </span>
                  </h3>
                  {result.trip_id && (
                    <Link
                      href={`/trips/${result.trip_id}`}
                      className="text-xs font-bold text-blue-600 dark:text-blue-400 hover:underline flex items-center gap-1"
                    >
                      <span>{t("Mở bản đồ & Timeline chi tiết", "Open Full Map & Timeline")}</span>
                      <ArrowRight className="w-3.5 h-3.5" />
                    </Link>
                  )}
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  {result.days.map((day: any) => (
                    <div
                      key={day.day_number}
                      className="p-3.5 rounded-xl bg-slate-50/80 dark:bg-slate-800/50 border border-slate-200/80 dark:border-slate-700/80 space-y-2"
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-extrabold text-slate-900 dark:text-white">
                          {t("Ngày", "Day")} {day.day_number}
                        </span>
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300">
                          {day.items?.length || 0} {t("điểm", "stops")}
                        </span>
                      </div>
                      <ul className="space-y-1.5">
                        {(day.items || []).map((it: any, idx: number) => (
                          <li
                            key={it.id || `${day.day_number}-${idx}`}
                            className="text-[11px] text-slate-700 dark:text-slate-300 flex items-start gap-2"
                          >
                            <span className="font-mono text-[10px] font-bold text-blue-600 dark:text-blue-400 shrink-0 mt-0.5">
                              {it.planned_start}
                            </span>
                            <span className="truncate font-medium">
                              {it.poi?.name || `POI #${it.poi_id}`}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Top Recommended POIs */}
            <div>
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-4">
                <div className="flex items-center gap-2">
                  <Layers className="w-4 h-4 text-blue-600 dark:text-blue-400" />
                  <h3 className="text-base font-extrabold text-slate-900 dark:text-slate-100">
                    {t("Địa điểm được AI chọn lọc & người dùng tùy chỉnh", "AI Curated & Customizable Stops")}
                  </h3>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-slate-600 dark:text-slate-300 font-semibold bg-white dark:bg-slate-800 px-3 py-1 rounded-full border border-slate-200 dark:border-slate-700 shadow-2xs">
                    {t("Đã chọn", "Selected")}:{" "}
                    <strong className="text-blue-600 dark:text-blue-400">{activePoisCount}</strong> /{" "}
                    {allDisplayPois.length}
                  </span>
                  <button
                    type="button"
                    onClick={handleOpenAddPoiModal}
                    className="text-xs font-bold px-3 py-1 bg-blue-50 dark:bg-blue-950/60 hover:bg-blue-100 dark:hover:bg-blue-900/60 text-blue-700 dark:text-blue-300 rounded-full border border-blue-200 dark:border-blue-800 transition flex items-center gap-1 shadow-2xs"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>{t("Thêm điểm khác", "Add other stop")}</span>
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {allDisplayPois.map((poi: any, idx: number) => {
                  const isExcluded = excludedPoiIds.includes(poi.id);
                  return (
                    <div
                      key={poi.id || idx}
                      className={`p-4 rounded-2xl border transition space-y-2.5 shadow-xs flex flex-col justify-between ${
                        isExcluded
                          ? "bg-slate-50/60 dark:bg-slate-900/40 border-dashed border-slate-300 dark:border-slate-800 opacity-60"
                          : "bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700"
                      }`}
                    >
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <h4
                              className={`font-bold text-sm truncate ${
                                isExcluded
                                  ? "line-through text-slate-500"
                                  : "text-slate-900 dark:text-slate-100"
                              }`}
                            >
                              {poi.name}
                            </h4>
                            <div className="flex items-center gap-1.5 mt-1 flex-wrap">
                              <span className="text-[10px] uppercase font-bold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/60 px-2 py-0.5 rounded border border-blue-100 dark:border-blue-900 inline-block">
                                {getCategoryLabel(poi.category, lang)}
                              </span>
                              {poi.sub_area && (
                                <span className="text-[10px] font-semibold text-slate-600 dark:text-slate-300 bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 rounded">
                                  {poi.sub_area}
                                </span>
                              )}
                              {isExcluded && (
                                <span className="text-[10px] font-bold text-rose-600 dark:text-rose-400 bg-rose-50 dark:bg-rose-950/40 px-1.5 py-0.2 rounded border border-rose-200 dark:border-rose-900">
                                  {t("Đã bỏ qua", "Excluded")}
                                </span>
                              )}
                            </div>
                          </div>

                          <div className="flex items-center gap-1.5 shrink-0">
                            {poi.ai_score && (
                              <div className="flex items-center gap-1 bg-slate-900 text-white px-2 py-0.5 rounded-lg text-xs font-bold">
                                <Star className="w-3 h-3 fill-amber-400 text-amber-400" />
                                <span>{poi.ai_score}</span>
                              </div>
                            )}

                            {isExcluded ? (
                              <button
                                type="button"
                                onClick={() => toggleExcludePoi(poi.id)}
                                title={t("Khôi phục địa điểm này", "Restore this location")}
                                className="px-2 py-1 rounded-lg text-xs font-bold bg-emerald-50 dark:bg-emerald-950/50 hover:bg-emerald-100 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800 flex items-center gap-1 transition"
                              >
                                <RotateCcw className="w-3 h-3" />
                                <span>{t("Chọn lại", "Restore")}</span>
                              </button>
                            ) : (
                              <button
                                type="button"
                                onClick={() => toggleExcludePoi(poi.id)}
                                title={t("Bỏ chọn địa điểm này", "Exclude from itinerary")}
                                className="p-1 rounded-lg text-slate-400 hover:text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950/40 transition"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            )}
                          </div>
                        </div>

                        <p className="text-[11px] text-slate-400 truncate mt-1">
                          {poi.address || poi.city || result?.city || selectedCity}
                        </p>

                        <div className="mt-2.5 p-2.5 bg-slate-50 dark:bg-slate-800/60 rounded-xl border border-slate-100 dark:border-slate-700 text-xs text-slate-600 dark:text-slate-400 flex items-start gap-2">
                          <CheckCircle2
                            className={`w-3.5 h-3.5 shrink-0 mt-0.5 ${
                              isExcluded ? "text-slate-400" : "text-emerald-600"
                            }`}
                          />
                          <span className="line-clamp-2 leading-relaxed text-[11px] text-slate-600 dark:text-slate-400">
                            {poi.ai_reason || poi.description_vi}
                          </span>
                        </div>
                      </div>

                      <div className="pt-2 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                        <span className="flex items-center gap-1 text-[11px]">
                          <Clock className="w-3 h-3 text-slate-400" />
                          <span>
                            {poi.avg_duration_minutes || 45} {t("phút", "min")}
                          </span>
                        </span>
                        <span className="font-bold text-slate-800 dark:text-slate-200 text-[11px]">
                          {formatCostVi(poi.avg_cost_usd, lang, poi.category, currency)}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        )}
      </main>

      {/* Modal: Add Other Location */}
      {isAddPoiModalOpen && (
        <div className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/50 backdrop-blur-xs p-4 animate-in fade-in duration-150">
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-2xl max-w-lg w-full p-5 space-y-4 max-h-[85vh] flex flex-col">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
              <div>
                <h3 className="text-base font-extrabold text-slate-900 dark:text-white">
                  {t("Thêm địa điểm vào danh sách đề xuất", "Add Location to Recommendations")}
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  {t("Điểm đến tại", "Destinations in")} {result?.city || selectedCity}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setIsAddPoiModalOpen(false)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="relative">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
              <input
                type="text"
                value={candidateSearchText}
                onChange={(e) => setCandidateSearchText(e.target.value)}
                placeholder={t(
                  "Tìm kiếm quán ăn, cà phê, di tích...",
                  "Search restaurant, cafe, heritage..."
                )}
                className="w-full pl-9 pr-3 py-2 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/80 text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-600"
              />
            </div>

            <div className="flex-1 overflow-y-auto space-y-2 pr-1 min-h-[220px] max-h-[360px]">
              {loadingCandidatePois ? (
                <div className="py-12 text-center text-xs text-slate-400">
                  <div className="w-6 h-6 border-2 border-blue-600 border-t-transparent rounded-full animate-spin mx-auto mb-2" />
                  <span>{t("Đang tải danh sách địa điểm...", "Loading locations...")}</span>
                </div>
              ) : (
                (() => {
                  const existingIds = new Set(allDisplayPois.map((p) => p.id));
                  const filtered = cityCandidatePois.filter((p) => {
                    if (existingIds.has(p.id)) return false;
                    if (!candidateSearchText.trim()) return true;
                    const q = normalizeVietnamese(candidateSearchText);
                    return (
                      normalizeVietnamese(p.name || "").includes(q) ||
                      normalizeVietnamese(p.address || "").includes(q) ||
                      normalizeVietnamese(p.sub_area || "").includes(q)
                    );
                  });

                  if (filtered.length === 0) {
                    return (
                      <div className="py-10 text-center text-xs text-slate-400">
                        {t(
                          "Không tìm thấy địa điểm phù hợp hoặc tất cả đã có trong danh sách.",
                          "No matching locations or all already added."
                        )}
                      </div>
                    );
                  }

                  return filtered.map((poi) => (
                    <div
                      key={poi.id}
                      className="p-3 rounded-xl border border-slate-200 dark:border-slate-800 hover:border-blue-400 dark:hover:border-blue-600 transition flex items-center justify-between gap-3 bg-slate-50/50 dark:bg-slate-800/40"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 mb-0.5">
                          <span className="text-[10px] font-bold px-1.5 py-0.2 rounded bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300">
                            {getCategoryLabel(poi.category, lang)}
                          </span>
                          {poi.rating && (
                            <span className="text-[10px] font-bold text-amber-600 flex items-center gap-0.5">
                              ★ {poi.rating}
                            </span>
                          )}
                        </div>
                        <h5 className="text-xs font-bold text-slate-900 dark:text-slate-100 truncate">
                          {poi.name}
                        </h5>
                        <p className="text-[11px] text-slate-400 truncate mt-0.5">
                          {poi.address || poi.city}
                        </p>
                      </div>

                      <button
                        type="button"
                        onClick={() => handleAddCandidatePoi(poi)}
                        className="px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-bold transition flex items-center gap-1 shrink-0"
                      >
                        <Plus className="w-3.5 h-3.5" />
                        <span>{t("Thêm", "Add")}</span>
                      </button>
                    </div>
                  ));
                })()
              )}
            </div>
          </div>
        </div>
      )}

      {/* Footer */}
      <footer className="text-center py-4 text-xs text-slate-400 border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
        ARIA — Adaptive Route Intelligence Assistant © 2026 • AI Engine Powered by Groq &amp; Multi-Objective Optimization
      </footer>
    </div>
  );
}
