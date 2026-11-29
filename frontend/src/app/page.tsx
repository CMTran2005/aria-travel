"use client";

import { useEffect, useState, useMemo, useRef } from "react";
import Link from "next/link";
import { supabase } from "@/lib/supabase";
import { fetchPOIs, updatePOILocation } from "@/lib/api";
import { User } from "@supabase/supabase-js";
import dynamic from "next/dynamic";
import { BarChart3, Star, Clock, MapPin, Compass, Search, Info, Tag, ChevronLeft, ChevronRight, Globe, CheckCircle2, AlertCircle, X as XIcon } from "lucide-react";
import PoiDetailModal from "@/components/poi/PoiDetailModal";
import { POI } from "@/components/map/MapView";
import CustomSelect, { CustomSelectGroup, CustomSelectOption } from "@/components/ui/CustomSelect";
import HeaderSettings from "@/components/ui/HeaderSettings";
import { useAppSettings } from "@/context/AppSettingsContext";
import { formatCostVi } from "@/lib/formatters";
import { REGIONS_DATA } from "@/lib/planConstants";

const CITY_COORDINATES: Record<string, { lat: number; lon: number; zoom: number }> = {
  // Miền Bắc
  "TP. Hà Nội": { lat: 21.0285, lon: 105.8542, zoom: 13 },
  "Hà Nội": { lat: 21.0285, lon: 105.8542, zoom: 13 },
  "TP. Hải Phòng": { lat: 20.8449, lon: 106.6881, zoom: 13 },
  "Hải Phòng": { lat: 20.8449, lon: 106.6881, zoom: 13 },
  "Quảng Ninh": { lat: 20.9500, lon: 107.0800, zoom: 12 },
  "Lào Cai": { lat: 22.4856, lon: 103.9707, zoom: 13 },
  "Ninh Bình": { lat: 20.2506, lon: 105.9745, zoom: 13 },
  "Tuyên Quang": { lat: 21.8234, lon: 105.2155, zoom: 12 },
  "Phú Thọ": { lat: 21.3228, lon: 105.4019, zoom: 12 },
  "Thái Nguyên": { lat: 21.5942, lon: 105.8482, zoom: 13 },
  "Bắc Ninh": { lat: 21.1861, lon: 106.0763, zoom: 13 },
  "Hưng Yên": { lat: 20.6464, lon: 106.0511, zoom: 13 },
  "Lạng Sơn": { lat: 21.8537, lon: 106.7615, zoom: 13 },
  "Cao Bằng": { lat: 22.6666, lon: 106.2639, zoom: 13 },
  "Lai Châu": { lat: 22.3963, lon: 103.4582, zoom: 13 },
  "Điện Biên": { lat: 21.3860, lon: 103.0230, zoom: 13 },
  "Sơn La": { lat: 21.3256, lon: 103.9188, zoom: 13 },

  // Miền Trung
  "TP. Huế": { lat: 16.4637, lon: 107.5909, zoom: 14 },
  "Huế": { lat: 16.4637, lon: 107.5909, zoom: 14 },
  "TP. Đà Nẵng": { lat: 16.0544, lon: 108.2022, zoom: 13 },
  "Đà Nẵng": { lat: 16.0544, lon: 108.2022, zoom: 13 },
  "Khánh Hòa": { lat: 12.2388, lon: 109.1967, zoom: 13 },
  "Gia Lai": { lat: 13.9833, lon: 108.0000, zoom: 12 },
  "Quảng Trị": { lat: 16.8163, lon: 107.1044, zoom: 12 },
  "Quảng Ngãi": { lat: 15.1205, lon: 108.7923, zoom: 13 },
  "Thanh Hóa": { lat: 19.8067, lon: 105.7852, zoom: 13 },
  "Nghệ An": { lat: 18.6796, lon: 105.6813, zoom: 13 },
  "Hà Tĩnh": { lat: 18.3560, lon: 105.9059, zoom: 13 },

  // Tây Nguyên & Đông Nam Bộ
  "TP. Hồ Chí Minh": { lat: 10.7769, lon: 106.7009, zoom: 13 },
  "Lâm Đồng": { lat: 11.9404, lon: 108.4583, zoom: 13 },
  "Đắk Lắk": { lat: 12.6667, lon: 108.0500, zoom: 13 },
  "Đồng Nai": { lat: 10.9574, lon: 106.8427, zoom: 12 },
  "Tây Ninh": { lat: 11.3100, lon: 106.0983, zoom: 13 },

  // Tây Nam Bộ
  "TP. Cần Thơ": { lat: 10.0452, lon: 105.7469, zoom: 13 },
  "Cần Thơ": { lat: 10.0452, lon: 105.7469, zoom: 13 },
  "An Giang": { lat: 10.3759, lon: 105.4185, zoom: 12 },
  "Cà Mau": { lat: 9.1769, lon: 105.1524, zoom: 13 },
  "Vĩnh Long": { lat: 10.2537, lon: 105.9722, zoom: 13 },
  "Đồng Tháp": { lat: 10.4602, lon: 105.6328, zoom: 13 },

  // Di sản quen thuộc
  "Hội An": { lat: 15.8775, lon: 108.3285, zoom: 15 },
  "Đà Lạt": { lat: 11.9404, lon: 108.4583, zoom: 14 },
  "Nha Trang": { lat: 12.2388, lon: 109.1967, zoom: 14 },
  "Sa Pa": { lat: 22.3364, lon: 103.8438, zoom: 14 },
  "Phú Quốc": { lat: 10.2899, lon: 103.9840, zoom: 12 },
};


const MapView = dynamic(() => import("@/components/map/MapView"), {
  ssr: false,
  loading: () => (
    <div className="w-full h-[520px] bg-slate-100 animate-pulse rounded-2xl flex items-center justify-center text-slate-400">
      Đang tải bản đồ...
    </div>
  ),
});

export default function HomePage() {
  const { theme, t, lang, currency, formatMoney } = useAppSettings();
  const [user, setUser] = useState<User | null>(null);

  // Region and City selection (cascading like in Plan page)
  const [selectedRegionId, setSelectedRegionId] = useState<string>("mien-bac");
  const [selectedCity, setSelectedCity] = useState<string>("TP. Hà Nội");

  const [pois, setPois] = useState<POI[]>([]);
  const [selectedPOI, setSelectedPOI] = useState<POI | null>(null);
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedTag, setSelectedTag] = useState<string>("all");
  const [detailModalPoi, setDetailModalPoi] = useState<POI | null>(null);
  const [coordToast, setCoordToast] = useState<{ type: "success" | "error"; message: string } | null>(null);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Ref for horizontal mouse wheel scrolling on tags container
  const tagScrollRef = useRef<HTMLDivElement>(null);

  // Cascading Region and City groups based on REGIONS_DATA
  const regionSelectGroups: CustomSelectGroup[] = useMemo(() => [
    {
      label: "Trong nước (34 tỉnh/TP)",
      options: REGIONS_DATA.filter((r) => r.scope === "domestic").map((r) => ({
        value: r.id,
        label: r.name,
      })),
    },
    {
      label: "Quốc tế",
      options: REGIONS_DATA.filter((r) => r.scope === "international").map((r) => ({
        value: r.id,
        label: r.name,
      })),
    },
  ].filter((g) => g.options.length > 0), []);

  const currentRegion = useMemo(() => {
    return REGIONS_DATA.find((r) => r.id === selectedRegionId) || REGIONS_DATA[0];
  }, [selectedRegionId]);

  const citySelectOptions: CustomSelectOption[] = useMemo(() => {
    return currentRegion.cities.map((c) => ({
      value: c.name,
      label: c.name,
      desc: c.desc,
    }));
  }, [currentRegion]);

  const handleRegionChange = (newRegionId: string) => {
    setSelectedRegionId(newRegionId);
    const targetRegion = REGIONS_DATA.find((r) => r.id === newRegionId) || REGIONS_DATA[0];
    if (targetRegion.cities.length > 0) {
      const firstCity = targetRegion.cities[0].name;
      handleCityChange(firstCity);
    }
  };


  useEffect(() => {
    supabase.auth.getUser().then(({ data: { user } }) => {
      setUser(user);
    });

    const { data: { subscription } } = supabase.auth.onAuthStateChange((_event, session) => {
      setUser(session?.user ?? null);
    });

    loadPOIs(selectedCity, categoryFilter);

    return () => subscription.unsubscribe();
  }, []);

  // Extract unique popular tags from current POI list
  const availableTags = useMemo(() => {
    const tagCount: Record<string, number> = {};
    pois.forEach((poi) => {
      if (Array.isArray(poi.tags)) {
        poi.tags.forEach((tag) => {
          const clean = tag.trim().toLowerCase();
          if (clean && clean.length > 1) {
            tagCount[clean] = (tagCount[clean] || 0) + 1;
          }
        });
      }
    });
    return Object.entries(tagCount)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 25)
      .map(([tag]) => tag);
  }, [pois]);

  // Filtered POIs by search keyword (name, address, tags, category) and active tag
  const displayedPOIs = useMemo(() => {
    return pois.filter((poi) => {
      // 1. Tag Filter
      if (selectedTag !== "all") {
        const hasTag = Array.isArray(poi.tags) && poi.tags.some(
          (t) => t.toLowerCase() === selectedTag.toLowerCase()
        );
        if (!hasTag) return false;
      }

      // 2. Keyword Search
      if (!searchQuery.trim()) return true;
      const q = searchQuery.toLowerCase().trim();

      const matchName = poi.name?.toLowerCase().includes(q);
      const matchAddress = poi.address?.toLowerCase().includes(q);
      const matchCategory = poi.category?.toLowerCase().includes(q);
      const matchTags = Array.isArray(poi.tags) && poi.tags.some((t) => t.toLowerCase().includes(q));

      return matchName || matchAddress || matchCategory || matchTags;
    });
  }, [pois, searchQuery, selectedTag]);

  const loadPOIs = async (city: string, cat?: string) => {
    try {
      setLoading(true);
      const res = await fetchPOIs(city, cat === "all" ? undefined : cat);
      const data = res.data || [];
      setPois(data);
      if (data.length > 0) {
        setSelectedPOI(data[0]);
      } else {
        setSelectedPOI(null);
      }
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  const handleCityChange = (cityName: string) => {
    setSelectedCity(cityName);
    setSelectedPOI(null);
    setSelectedTag("all");
    setSearchQuery("");
    loadPOIs(cityName, categoryFilter);
  };

  const handleCategoryChange = (cat: string) => {
    setCategoryFilter(cat);
    setSelectedTag("all");
    loadPOIs(selectedCity, cat);
  };

  const showCoordToast = (type: "success" | "error", message: string) => {
    setCoordToast({ type, message });
    if (toastTimerRef.current) {
      clearTimeout(toastTimerRef.current);
    }
    toastTimerRef.current = setTimeout(() => {
      setCoordToast(null);
    }, type === "success" ? 4000 : 5500);
  };

  useEffect(() => {
    return () => {
      if (toastTimerRef.current) {
        clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  const handleUpdateCoordinates = async (poiId: number, lat: number, lng: number) => {
    const targetPoi = pois.find((item) => item.id === poiId);
    try {
      await updatePOILocation(poiId, lat, lng, {
        dataSource: targetPoi?._data_source,
        expectedName: targetPoi?.name,
      });
      // Update local state smoothly
      setPois((prev) =>
        prev.map((item) =>
          item.id === poiId ? { ...item, latitude: lat, longitude: lng } : item
        )
      );
      if (selectedPOI && selectedPOI.id === poiId) {
        setSelectedPOI((prev) => (prev ? { ...prev, latitude: lat, longitude: lng } : null));
      }
      showCoordToast(
        "success",
        t(
          `Đã lưu tọa độ mới cho "${targetPoi?.name || `POI #${poiId}`}".`,
          `Saved new coordinates for "${targetPoi?.name || `POI #${poiId}`}".`
        )
      );
    } catch (err) {
      const message =
        err instanceof Error && err.message
          ? err.message
          : t("Không thể lưu tọa độ mới lên máy chủ.", "Failed to save coordinates to server.");
      showCoordToast("error", message);
      throw err;
    }
  };

  const handleLogout = async () => {
    await supabase.auth.signOut();
    setUser(null);
  };

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 flex flex-col justify-between transition-colors duration-200">
      {/* Top Navbar */}
      <header className="w-full bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-6 py-4 flex items-center justify-between sticky top-0 z-50">
        <div className="flex items-center gap-3">
          <span className="text-2xl font-black text-blue-600 dark:text-blue-400 tracking-tight">ARIA</span>
          <span className="text-xs bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 font-bold px-2.5 py-0.5 rounded-full border border-blue-200 dark:border-blue-800">
            {t("Khám phá & Bản đồ", "Explore & Map")}
          </span>
        </div>

        <div className="flex items-center gap-3">
          <HeaderSettings />

          <Link
            href="/benchmark"
            className="hidden sm:flex items-center gap-1.5 text-xs font-bold px-3 py-2 bg-slate-100 hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 rounded-xl border border-slate-200 dark:border-slate-700 transition shrink-0"
          >
            <BarChart3 className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
            <span>{t("Thực nghiệm", "Benchmark")}</span>
          </Link>

          <Link
            href="/plan"
            className="flex items-center gap-1.5 text-xs font-bold w-36 py-2 bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-700 hover:to-indigo-700 text-white rounded-xl shadow-sm transition active:scale-95 justify-center text-center shrink-0"
          >
            <span>{t("Lập kế hoạch AI", "AI Travel Planner")}</span>
          </Link>

          {user ? (
            <div className="flex items-center gap-3">
              <span className="text-sm font-medium text-slate-700 dark:text-slate-300 hidden sm:inline">
                {user.user_metadata?.display_name || user.email}
              </span>
              <button
                onClick={handleLogout}
                className="text-xs font-semibold w-24 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 transition text-center shrink-0"
              >
                {t("Đăng xuất", "Log out")}
              </button>
            </div>
          ) : (
            <Link
              href="/login"
              className="text-xs font-semibold w-24 py-2 bg-slate-900 hover:bg-slate-800 dark:bg-slate-100 dark:hover:bg-white dark:text-slate-900 text-white rounded-xl transition shadow-sm justify-center text-center shrink-0"
            >
              {t("Đăng nhập", "Log in")}
            </Link>
          )}
        </div>
      </header>

      {/* Main Exploration Section: Split View POI List & Leaflet Map */}
      <main className="flex-1 max-w-7xl w-full mx-auto p-4 sm:p-6 lg:p-8">
        {/* Top Header Row aligned with 12-column grid */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-end mb-6">
          {/* Left: Compact Title & Description (Col 5 - exact match with POI Feed) */}
          <div className="lg:col-span-5 min-w-0 pr-2">
            <div className="flex items-center gap-2 mb-1.5">
              <span className="text-[11px] uppercase font-extrabold tracking-wider text-blue-600 dark:text-blue-400 bg-blue-50 dark:bg-blue-950/60 px-2 py-0.5 rounded border border-blue-200 dark:border-blue-800">
                {t("Khám phá thực địa", "Field Exploration")}
              </span>
              <span className="text-xs text-slate-400">•</span>
              <span className="text-xs font-semibold text-slate-600 dark:text-slate-300">
                {selectedCity}
              </span>
            </div>
            <h1 className="text-2xl font-black text-slate-900 dark:text-white tracking-tight">
              {t("Điểm tham quan thực tế", "Interactive Places")}
            </h1>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 line-clamp-1">
              {t(
                "Dữ liệu du lịch chuẩn xác tối ưu hóa bởi Supabase PostGIS.",
                "Tourism data accurately optimized by PostGIS."
              )}
            </p>
          </div>

          {/* Right: Search Bar & Filter Controls (Col 7 - exact match with Map toolbar) */}
          <div className="lg:col-span-7 flex flex-col gap-2 min-w-0">
            {/* Search Input with Clear Button */}
            <div className="relative w-full">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder={t(`Tìm theo tên, thẻ #tag, địa chỉ tại ${selectedCity}...`, `Search by name, #tag, address in ${selectedCity}...`)}
                className="w-full pl-8 pr-7 py-2 text-xs rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-600 shadow-2xs transition"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="absolute right-2.5 top-2 text-xs text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 transition"
                >
                  ✕
                </button>
              )}
            </div>

            {/* Category Filter Pills (Wheel Scroll) */}
            <div
              onWheel={(e) => {
                if (e.deltaY !== 0) {
                  e.currentTarget.scrollLeft += e.deltaY;
                }
              }}
              className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-0.5 cursor-grab active:cursor-grabbing select-none"
            >
              {[
                { id: "all", labelVi: "Tất cả", labelEn: "All" },
                { id: "tourism", labelVi: "Di tích & Danh thắng", labelEn: "Attractions" },
                { id: "amenity=restaurant", labelVi: "Ẩm thực", labelEn: "Dining" },
                { id: "amenity=cafe", labelVi: "Quán Cafe", labelEn: "Cafes" },
                { id: "leisure", labelVi: "Giải trí", labelEn: "Leisure" },
              ].map((cat) => (
                <button
                  key={cat.id}
                  onClick={() => handleCategoryChange(cat.id)}
                  className={`text-xs font-semibold px-3 py-1.5 rounded-xl shrink-0 transition ${
                    categoryFilter === cat.id
                      ? "bg-slate-900 dark:bg-blue-600 text-white shadow-xs"
                      : "bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700"
                  }`}
                >
                  {t(cat.labelVi, cat.labelEn)}
                </button>
              ))}
            </div>

            {/* Dynamic Tag Pills Row with Mouse Wheel Horizontal Scrolling */}
            {availableTags.length > 0 && (
              <div className="relative flex items-center bg-slate-100/60 dark:bg-slate-800/40 px-2 py-1 rounded-xl border border-slate-200/60 dark:border-slate-800/60">
                {/* Left arrow indicator for scrolling */}
                <button
                  type="button"
                  onClick={() => {
                    if (tagScrollRef.current) {
                      tagScrollRef.current.scrollBy({ left: -140, behavior: "smooth" });
                    }
                  }}
                  title={t("Cuộn sang trái", "Scroll left")}
                  className="p-1 rounded-md text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-white dark:hover:bg-slate-800 transition shrink-0 mr-1"
                >
                  <ChevronLeft className="w-3.5 h-3.5" />
                </button>

                <div
                  ref={tagScrollRef}
                  onWheel={(e) => {
                    if (e.deltaY !== 0) {
                      e.preventDefault();
                      e.currentTarget.scrollLeft += e.deltaY;
                    }
                  }}
                  className="flex items-center gap-1.5 overflow-x-auto no-scrollbar scroll-smooth flex-1 py-0.5 cursor-grab active:cursor-grabbing select-none"
                >
                  <span className="text-[10px] uppercase font-bold text-slate-400 flex items-center gap-1 shrink-0 mr-1">
                    <Tag className="w-3 h-3 text-blue-500" />
                    <span>{t("Thẻ", "Tags")}:</span>
                  </span>
                  <button
                    type="button"
                    onClick={() => setSelectedTag("all")}
                    className={`text-[11px] font-medium px-2 py-0.5 rounded-lg shrink-0 transition ${
                      selectedTag === "all"
                        ? "bg-blue-600 text-white font-bold shadow-2xs"
                        : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                    }`}
                  >
                    #{t("tất cả", "all")}
                  </button>
                  {availableTags.map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => setSelectedTag((prev) => (prev === tag ? "all" : tag))}
                      className={`text-[11px] font-medium px-2 py-0.5 rounded-lg shrink-0 transition border ${
                        selectedTag === tag
                          ? "bg-blue-600 text-white border-blue-600 font-bold shadow-2xs"
                          : "bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-800 hover:border-blue-400 dark:hover:border-blue-600"
                      }`}
                    >
                      #{tag}
                    </button>
                  ))}
                </div>

                {/* Right arrow indicator for scrolling */}
                <button
                  type="button"
                  onClick={() => {
                    if (tagScrollRef.current) {
                      tagScrollRef.current.scrollBy({ left: 140, behavior: "smooth" });
                    }
                  }}
                  title={t("Cuộn sang phải", "Scroll right")}
                  className="p-1 rounded-md text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-white dark:hover:bg-slate-800 transition shrink-0 ml-1"
                >
                  <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Split View Container */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Left Column: POI Feed (Fixed width basis and custom slim scrollbar) */}
          <div className="lg:col-span-5 flex flex-col gap-3 h-[600px] overflow-y-auto pr-1.5 thin-scrollbar">
            {loading ? (
              <div className="p-8 text-center text-sm text-slate-400 dark:text-slate-500">
                {t("Đang tải danh sách địa điểm...", "Loading places...")}
              </div>
            ) : displayedPOIs.length === 0 ? (
              <div className="p-8 bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 text-center text-sm text-slate-500 dark:text-slate-400">
                {t("Không tìm thấy địa điểm nào theo bộ lọc này.", "No places found for this filter.")}
              </div>
            ) : (
              displayedPOIs.map((poi) => (
                <div
                  key={poi.id}
                  onClick={() => setSelectedPOI(poi)}
                  className={`p-4 rounded-xl border transition cursor-pointer text-left ${
                    selectedPOI?.id === poi.id
                      ? "bg-blue-50/80 dark:bg-blue-950/40 border-blue-500 shadow-sm"
                      : "bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="font-bold text-slate-900 dark:text-white text-base">
                      {poi.name}
                    </h3>
                    <div className="flex items-center gap-1 text-xs font-semibold text-slate-700 dark:text-slate-300 bg-slate-100 dark:bg-slate-800 px-2 py-0.5 rounded">
                      <Star className="w-3 h-3 fill-amber-400 text-amber-500" />
                      <span>{poi.rating || 4.5}</span>
                    </div>
                  </div>
                  {/* Address & Tags Preview */}
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 line-clamp-1">
                    {poi.address || `${poi.city || selectedCity}, Việt Nam`}
                  </p>
                  {poi.tags && Array.isArray(poi.tags) && poi.tags.length > 0 && (
                    <div className="flex flex-wrap gap-1 mt-1.5">
                      {poi.tags.slice(0, 3).map((tg, idx) => (
                        <span
                          key={idx}
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedTag(tg);
                          }}
                          className={`text-[10px] px-1.5 py-0.5 rounded transition ${
                            selectedTag === tg
                              ? "bg-blue-600 text-white font-bold"
                              : "bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 hover:text-blue-600 dark:hover:text-blue-400"
                          }`}
                        >
                          #{tg}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="mt-3 flex items-center justify-between text-xs text-slate-600 dark:text-slate-300">
                    <span className="flex items-center gap-1 text-slate-500 dark:text-slate-400">
                      <Clock className="w-3.5 h-3.5 text-slate-400" />
                      <span>{poi.avg_duration_minutes || 45} {t("phút", "mins")}</span>
                    </span>
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-slate-900 dark:text-emerald-400">
                        {formatCostVi(poi.avg_cost_usd, lang, poi.category, currency)}
                      </span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setDetailModalPoi(poi);
                        }}
                        className="p-1 rounded-md text-blue-600 dark:text-blue-400 hover:bg-blue-50 dark:hover:bg-blue-950/40 transition"
                        title={t("Xem chi tiết", "View details")}
                      >
                        <Info className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>

          {/* Right Column: Leaflet Map with integrated City Selector Toolbar */}
          <div className="lg:col-span-7 flex flex-col gap-2.5">
            {/* Map Header Toolbar (Plan A) */}
            <div className="flex items-center justify-between gap-3 bg-white dark:bg-slate-900 p-2.5 px-3.5 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-2xs">
              <div className="flex items-center gap-2 min-w-0">
                <div className="w-7 h-7 rounded-lg bg-blue-600 text-white flex items-center justify-center shrink-0">
                  <Compass className="w-3.5 h-3.5" />
                </div>
                <div className="truncate">
                  <div className="text-[10px] uppercase font-bold text-slate-400 leading-tight">
                    {t("Khu vực bản đồ", "Map Location")}
                  </div>
                  <div className="text-xs font-extrabold text-slate-900 dark:text-white truncate">
                    {selectedCity} • {pois.length} {t("địa điểm", "places")}
                  </div>
                </div>
              </div>

              {/* Cascading Region & City selectors integrated right inside toolbar */}
              <div className="flex items-center gap-2 shrink-0">
                <div className="w-40 sm:w-44">
                  <CustomSelect
                    icon={<Globe className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" />}
                    value={selectedRegionId}
                    onChange={handleRegionChange}
                    groups={regionSelectGroups}
                    placeholder={t("Khu vực...", "Region...")}
                  />
                </div>
                <div className="w-44 sm:w-52">
                  <CustomSelect
                    icon={<MapPin className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" />}
                    value={selectedCity}
                    onChange={handleCityChange}
                    options={citySelectOptions}
                    placeholder={t("Chọn tỉnh/thành...", "Choose province...")}
                  />
                </div>
              </div>
            </div>

            <div className="h-[550px] rounded-2xl overflow-hidden border border-slate-200 dark:border-slate-800 shadow-xs">
              <MapView
                pois={pois}
                selectedPOI={selectedPOI}
                onSelectPOI={(poi) => setSelectedPOI(poi)}
                onUpdateCoordinates={handleUpdateCoordinates}
                center={
                  selectedPOI
                    ? [selectedPOI.latitude, selectedPOI.longitude]
                    : [
                        CITY_COORDINATES[selectedCity]?.lat || 15.8775,
                        CITY_COORDINATES[selectedCity]?.lon || 108.3285,
                      ]
                }
                zoom={
                  selectedPOI
                    ? 16
                    : CITY_COORDINATES[selectedCity]?.zoom || 14
                }
              />
            </div>
          </div>
        </div>
      </main>

      {/* POI Detail Modal */}
      <PoiDetailModal
        poi={detailModalPoi}
        isOpen={!!detailModalPoi}
        onClose={() => setDetailModalPoi(null)}
        onSelectTag={(tag) => setSelectedTag(tag)}
      />

      {/* Coordinate Save Toast */}
      {coordToast && (
        <div
          role="status"
          className={`fixed bottom-5 right-5 z-[1100] max-w-md flex items-center gap-2.5 px-4 py-3 rounded-2xl shadow-xl text-xs font-semibold text-white transition ${
            coordToast.type === "success" ? "bg-emerald-600" : "bg-rose-600"
          }`}
        >
          {coordToast.type === "success" ? (
            <CheckCircle2 className="w-4 h-4 shrink-0" />
          ) : (
            <AlertCircle className="w-4 h-4 shrink-0" />
          )}
          <span className="leading-snug">{coordToast.message}</span>
          <button
            type="button"
            onClick={() => setCoordToast(null)}
            className="ml-1 p-0.5 rounded-md hover:bg-white/20 transition shrink-0"
            aria-label={t("Đóng thông báo", "Dismiss notification")}
          >
            <XIcon className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Footer */}
      <footer className="text-center py-4 text-xs text-slate-400 dark:text-slate-500 border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
        ARIA — Adaptive Route Intelligence Assistant © 2026 • Powered by OpenStreetMap & PostGIS
      </footer>

    </div>
  );
}
