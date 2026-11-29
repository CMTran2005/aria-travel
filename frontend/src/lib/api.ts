export const BACKEND_URL =
  process.env.NEXT_PUBLIC_API_URL ||
  process.env.NEXT_PUBLIC_BACKEND_URL ||
  "http://localhost:8000";

export interface ObjectiveWeights {
  experience: number;
  travel: number;
  cost: number;
  comfort: number;
}

export interface ParetoMetrics {
  total_pois: number;
  total_distance_km: number;
  total_travel_minutes: number;
  total_cost_usd: number;
  poi_cost_usd?: number;
  transit_cost_usd?: number;
  budget_usd?: number;
  budget_feasible?: boolean;
  utility_score: number;
  diversity_entropy?: number;
  consecutive_same_cat?: number;
  weather_risk: number;
  fatigue_score?: number;
  load_stddev?: number;
}

export interface ParetoNormalizedScores {
  experience: number;
  travel: number;
  cost: number;
  comfort: number;
}

export interface ParetoSolution {
  solution_id: string;
  label: string;
  tag: string;
  explanation: string;
  objectives: {
    f1_utility: number;
    f2_travel_score: number;
    f3_cost_score: number;
    f4_risk_fatigue: number;
  };
  metrics: ParetoMetrics;
  normalized_scores: ParetoNormalizedScores;
  days: any[];
}

export interface SelectParetoPayload {
  solution_id?: string;
  weights?: ObjectiveWeights;
}

export interface PlanTripPayload {
  user_prompt?: string;
  city?: string;
  sub_area?: string;
  num_days?: number;
  budget_usd?: number;
  budget_vnd?: number;
  group_type?: string;
  travel_style?: string[];
  pace?: "relaxed" | "balanced" | "packed";
  must_visit?: string[];
  avoid?: string[];
  objective_weights?: ObjectiveWeights;
  user_id?: string;
}

export async function fetchHealth() {
  const res = await fetch(`${BACKEND_URL}/health`, { cache: "no-store" });
  return res.json();
}

export async function fetchProvinces(q?: string, region?: string) {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (region) params.set("region", region);
  const qs = params.toString();
  const res = await fetch(`${BACKEND_URL}/api/pois/provinces${qs ? `?${qs}` : ""}`, {
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Failed to fetch provinces: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchPOIs(city: string = "TP. Đà Nẵng", category?: string, subArea?: string) {
  const params = new URLSearchParams();
  if (city) params.set("city", city);
  if (category) params.set("category", category);
  if (subArea) params.set("sub_area", subArea);
  const url = `${BACKEND_URL}/api/pois/?${params.toString()}`;
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`Failed to fetch POIs: ${res.statusText}`);
  }
  return res.json();
}

export async function updatePOILocation(
  poiId: number,
  latitude: number,
  longitude: number,
  options?: { dataSource?: "supabase" | "local"; expectedName?: string }
) {
  const payload: Record<string, unknown> = { latitude, longitude };
  if (options?.dataSource) payload.data_source = options.dataSource;
  if (options?.expectedName) payload.expected_name = options.expectedName;

  const res = await fetch(`${BACKEND_URL}/api/pois/${poiId}/location`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Không thể cập nhật tọa độ (${res.status}): ${res.statusText}`);
  }
  return res.json();
}

export async function planTripWithAI(
  payloadOrPrompt: PlanTripPayload | string,
  city?: string,
  userId?: string
) {
  const body: PlanTripPayload =
    typeof payloadOrPrompt === "string"
      ? { user_prompt: payloadOrPrompt, city: city || "TP. Đà Nẵng", user_id: userId }
      : payloadOrPrompt;

  const res = await fetch(`${BACKEND_URL}/api/trips/plan`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to plan trip: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchTripDetail(tripId: string) {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}`, { cache: "no-store" });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to fetch trip: ${res.statusText}`);
  }
  return res.json();
}

export async function selectParetoSolution(
  tripId: string,
  payload: SelectParetoPayload
) {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/select-pareto`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to select Pareto solution: ${res.statusText}`);
  }
  return res.json();
}

export async function updateTripDays(tripId: string, days: any[]) {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/days`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to update trip days: ${res.statusText}`);
  }
  return res.json();
}

export async function patchItineraryItem(
  tripId: string,
  itemId: number,
  updates: {
    status?: "planned" | "visited" | "skipped";
    is_locked?: boolean;
    actual_start?: string;
    actual_end?: string;
    planned_start?: string;
    planned_end?: string;
    visit_order?: number;
  }
) {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/items/${itemId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(updates),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to update item: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchWeather(city: string = "TP. Đà Nẵng") {
  const res = await fetch(`${BACKEND_URL}/api/weather/${encodeURIComponent(city)}`, {
    cache: "no-store",
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to fetch weather: ${res.statusText}`);
  }
  return res.json();
}

export interface WeatherForecastSlot {
  day_offset: number;
  date: string;
  dt_txt: string;
  hour: number;
  start_minute: number;
  end_minute: number;
  pop: number;
  rain_3h_mm: number;
  temperature_c: number;
  condition: string;
  description: string;
  risk_score: number;
}

export interface WeatherForecastResponse {
  city: string;
  canonical_city: string;
  current?: any;
  slots: WeatherForecastSlot[];
  slot_risks: Record<string, Record<string, number>>;
  daily_summary: {
    day_offset: number;
    date: string;
    avg_temp_c: number;
    max_pop: number;
    max_risk: number;
    is_rainy: boolean;
    condition: string;
    description: string;
  }[];
  source: string;
}

export async function fetchWeatherForecast(city: string = "TP. Đà Nẵng"): Promise<WeatherForecastResponse> {
  const res = await fetch(`${BACKEND_URL}/api/weather/${encodeURIComponent(city)}/forecast`, {
    cache: "no-store",
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to fetch weather forecast: ${res.statusText}`);
  }
  return res.json();
}

// ---------------------------------------------------------------------------
// P2: Hybrid Intelligent Recommender & User Feedback Interactions
// ---------------------------------------------------------------------------

export async function recordPoiInteraction(payload: {
  user_id: string;
  poi_id: number;
  action: "liked" | "visited" | "skipped" | "removed" | "added" | "locked";
  trip_id?: string;
  poi?: any;
}) {
  const res = await fetch(`${BACKEND_URL}/api/pois/interactions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to record interaction: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchUserInteractions(userId: string, limit: number = 50) {
  const params = new URLSearchParams({ user_id: userId, limit: String(limit) });
  const res = await fetch(`${BACKEND_URL}/api/pois/interactions?${params.toString()}`, {
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Failed to fetch interactions: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchRecommendedPOIs(options: {
  city: string;
  q?: string;
  sub_area?: string;
  user_id?: string;
  travel_style?: string[];
  group_type?: string;
  budget_usd?: number;
  num_days?: number;
  indoor_only?: boolean;
  max_cost_usd?: number;
  category?: string;
  exclude_ids?: number[];
  use_llm_rerank?: boolean;
  limit?: number;
}) {
  const params = new URLSearchParams();
  params.set("city", options.city);
  if (options.q) params.set("q", options.q);
  if (options.sub_area) params.set("sub_area", options.sub_area);
  if (options.user_id) params.set("user_id", options.user_id);
  if (options.travel_style && options.travel_style.length > 0) {
    params.set("travel_style", options.travel_style.join(","));
  }
  if (options.group_type) params.set("group_type", options.group_type);
  if (options.budget_usd !== undefined) params.set("budget_usd", String(options.budget_usd));
  if (options.num_days !== undefined) params.set("num_days", String(options.num_days));
  if (options.indoor_only) params.set("indoor_only", "true");
  if (options.max_cost_usd !== undefined) params.set("max_cost_usd", String(options.max_cost_usd));
  if (options.category) params.set("category", options.category);
  if (options.exclude_ids && options.exclude_ids.length > 0) {
    params.set("exclude_ids", options.exclude_ids.join(","));
  }
  if (options.use_llm_rerank) params.set("use_llm_rerank", "true");
  params.set("limit", String(options.limit ?? 15));

  const res = await fetch(`${BACKEND_URL}/api/pois/recommendations?${params.toString()}`, {
    cache: "no-store",
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to fetch recommendations: ${res.statusText}`);
  }
  return res.json();
}

// ---------------------------------------------------------------------------
// P3: Adaptive MO Replanner (Preview / Apply / Undo) & SSE Live Monitor
// ---------------------------------------------------------------------------

export interface CrossDaySwap {
  from_day: number;
  to_day: number;
  outdoor_poi: { id: number; name: string };
  indoor_poi: { id: number; name: string };
}

export interface ReplanDiffSummary {
  delta_km: number;
  delta_minutes: number;
  delta_cost_usd: number;
  delta_utility: number;
  stability_pct: number;
  poi_retention_pct?: number;
  weather_risk_before?: number;
  weather_risk_after?: number;
  risk_reduction_pct?: number;
  metrics_before?: Record<string, number>;
  metrics_after?: Record<string, number>;
  added_pois: { id: number; name: string; day_number: number }[];
  removed_pois: { id: number; name: string; day_number: number }[];
  swapped_cross_day: CrossDaySwap[];
  frozen_count: number;
  xai_explanation: string;
}

export interface ReplanRequestPayload {
  trigger_type: "weather_rain" | "poi_closed" | "traffic_delay" | "manual";
  day_number?: number;
  closed_poi_id?: number;
  delay_minutes?: number;
  mode?: "preview" | "apply";
  current_time_minutes?: number;
  current_gps?: [number, number];
  visited_item_ids?: number[];
  locked_item_ids?: number[];
  simulation_overrides?: Record<string, any>;
}

export interface ReplanPreviewResponse {
  status: string;
  mode: "preview" | "apply";
  proposal_id: string;
  trip_id: string;
  trigger_type: string;
  target_day_number?: number;
  old_itinerary: any[];
  new_itinerary: any[];
  days: any[];
  diff_summary: ReplanDiffSummary;
  explanation: string;
  affected_pois: string[];
  replan_latency_ms?: number;
}

export interface ProactiveAlert {
  alert_id: string;
  trip_id: string;
  source: string;
  trigger_type: "weather_rain" | "poi_closed" | "traffic_delay";
  severity: "high" | "medium" | "low";
  day_number: number;
  title: string;
  message: string;
  recommended_replan_payload: ReplanRequestPayload;
  created_at: string;
}

export async function replanTrip(
  tripId: string,
  triggerType: "weather_rain" | "poi_closed" | "traffic_delay" | "manual",
  dayNumber: number = 1,
  closedPoiId?: number,
  delayMinutes?: number,
  extra?: Partial<ReplanRequestPayload>
): Promise<ReplanPreviewResponse> {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/replan`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      trigger_type: triggerType,
      day_number: dayNumber,
      closed_poi_id: closedPoiId,
      delay_minutes: delayMinutes,
      ...extra,
    }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to replan trip: ${res.statusText}`);
  }
  return res.json();
}

export async function previewReplanTrip(
  tripId: string,
  payload: ReplanRequestPayload
): Promise<ReplanPreviewResponse> {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/replan`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, mode: "preview" }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to preview replan: ${res.statusText}`);
  }
  return res.json();
}

export async function applyReplanProposal(tripId: string, proposalId: string) {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/replan/apply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ proposal_id: proposalId }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to apply replan: ${res.statusText}`);
  }
  return res.json();
}

export async function undoLastReplan(tripId: string, eventId?: string) {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/replan/undo`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(eventId ? { event_id: eventId } : {}),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to undo replan: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchReplanHistory(tripId: string) {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/replan/history`, {
    cache: "no-store",
  });
  if (!res.ok) {
    return { events: [], can_undo: false, undoable_count: 0 };
  }
  return res.json();
}

export async function simulateTripEvent(
  tripId: string,
  payload: {
    trigger_type: "weather_rain" | "poi_closed" | "traffic_delay";
    day_number: number;
    closed_poi_id?: number;
    closed_poi_name?: string;
    delay_minutes?: number;
    current_time_minutes?: number;
    current_gps?: [number, number];
    rain_slot?: string;
    rain_prob?: number;
  }
) {
  const res = await fetch(`${BACKEND_URL}/api/trips/${tripId}/simulate-event`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to simulate event: ${res.statusText}`);
  }
  return res.json();
}

export function getTripStreamUrl(
  tripId: string,
  dayNumber: number = 1,
  currentTimeMinutes?: number
): string {
  const params = new URLSearchParams({ day_number: String(dayNumber) });
  if (currentTimeMinutes !== undefined) {
    params.set("current_time_minutes", String(currentTimeMinutes));
  }
  return `${BACKEND_URL}/api/trips/${tripId}/stream?${params.toString()}`;
}

// ---------------------------------------------------------------------------
// P4: AI Travel Copilot (Agentic Tool Calling + RAG + Quantitative XAI)
// ---------------------------------------------------------------------------

export interface CopilotToolCall {
  name: string;
  args?: Record<string, any>;
  status?: string;
  summary?: string;
}

export interface CopilotRagSource {
  id: number;
  name: string;
  category?: string;
  city?: string;
  sub_area?: string;
  address?: string;
  opening_hours?: Record<string, any>;
  avg_cost_usd: number;
  avg_cost_vnd: number;
  avg_duration_minutes?: number;
  indoor_outdoor?: string;
  rating: number;
  ai_score?: number;
  description_vi?: string;
}

export interface CopilotProposedDiff {
  proposal_id: string;
  action_type: string;
  trigger_type?: string;
  target_day_number?: number;
  title?: string;
  diff_summary: ReplanDiffSummary;
  affected_pois?: string[];
  old_itinerary?: any[];
  new_itinerary?: any[];
  preference_focus?: string;
  target_solution_id?: string;
  target_solution_label?: string;
}

export interface CopilotMessage {
  id?: number | string;
  trip_id?: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  tool_calls?: CopilotToolCall[];
  proposed_diff?: CopilotProposedDiff | null;
  proposal_id?: string | null;
  rag_sources?: CopilotRagSource[];
  status?: "pending" | "applied" | "rejected" | "info";
  created_at?: string;
}

export interface CopilotChatResponse {
  trip_id: string;
  message_id?: number | string;
  assistant_message: string;
  tool_calls: CopilotToolCall[];
  proposed_diff?: CopilotProposedDiff | null;
  proposal_id?: string | null;
  rag_sources: CopilotRagSource[];
  status: "pending" | "applied" | "rejected" | "info";
  created_at?: string;
}

export async function sendCopilotChat(payload: {
  trip_id: string;
  message: string;
  day_number?: number;
  current_time_minutes?: number;
  use_llm?: boolean;
}): Promise<CopilotChatResponse> {
  const res = await fetch(`${BACKEND_URL}/api/copilot/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to send copilot message: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchCopilotHistory(tripId: string, limit: number = 50): Promise<{
  trip_id: string;
  count: number;
  messages: CopilotMessage[];
}> {
  const res = await fetch(`${BACKEND_URL}/api/copilot/history/${tripId}?limit=${limit}`, {
    cache: "no-store",
  });
  if (!res.ok) {
    return { trip_id: tripId, count: 0, messages: [] };
  }
  return res.json();
}

export async function applyCopilotProposal(proposalId: string) {
  const res = await fetch(`${BACKEND_URL}/api/copilot/apply/${proposalId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to apply copilot proposal: ${res.statusText}`);
  }
  return res.json();
}

export async function rejectCopilotProposal(proposalId: string) {
  const res = await fetch(`${BACKEND_URL}/api/copilot/reject/${proposalId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to reject copilot proposal: ${res.statusText}`);
  }
  return res.json();
}

// ---------------------------------------------------------------------------
// P5: Multi-Algorithm & Adaptive Replanning Benchmark Engine
// ---------------------------------------------------------------------------

export interface BenchmarkParetoPoint {
  algorithm_id: string;
  algorithm_name: string;
  label: string;
  distance_km: number;
  cost_usd: number;
  utility_diversity: number;
  weather_risk: number;
  total_pois: number;
  budget_feasible: boolean;
}

export interface BenchmarkAlgorithmRow {
  algorithm_id: string;
  name: string;
  short_name: string;
  is_proposed: boolean;
  hypervolume: number;
  pareto_size: number;
  utility_diversity: number;
  diversity_entropy: number;
  total_distance_km: number;
  total_travel_minutes: number;
  total_cost_usd: number;
  budget_feasible: boolean;
  time_window_feasible_pct: number;
  weather_risk: number;
  total_pois: number;
  runtime_ms: number;
  pareto_points: BenchmarkParetoPoint[];
}

export interface BenchmarkReplanScenario {
  scenario_id: string;
  scenario_name: string;
  trigger_type: string;
  replan_latency_ms: number;
  stability_pct: number;
  poi_retention_pct: number;
  risk_reduction_pct: number;
  delta_distance_km: number;
  delta_minutes: number;
  delta_cost_usd: number;
  swapped_cross_day_count: number;
  added_count: number;
  removed_count: number;
  xai_explanation: string;
}

export interface BenchmarkRunResponse {
  status: string;
  config: {
    city: string;
    sub_area?: string | null;
    num_days: number;
    budget_usd: number;
    pace: string;
    candidate_pois_count: number;
    matrix_source: string;
  };
  algorithms: BenchmarkAlgorithmRow[];
  pareto_scatter: BenchmarkParetoPoint[];
  replanning_benchmark: BenchmarkReplanScenario[];
  summary_highlights: {
    best_hypervolume_algorithm: string;
    nsga2_hypervolume: number;
    nsga2_pareto_size: number;
    distance_reduction_vs_greedy_pct: number;
    avg_replan_latency_ms: number;
    avg_replan_stability_pct: number;
  };
  markdown_report: string;
}

export async function runBenchmark(payload: {
  city: string;
  num_days: number;
  budget_usd: number;
  pace?: "relaxed" | "balanced" | "packed";
  sub_area?: string;
  use_osrm?: boolean;
}): Promise<BenchmarkRunResponse> {
  const res = await fetch(`${BACKEND_URL}/api/benchmark/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `Failed to run benchmark: ${res.statusText}`);
  }
  return res.json();
}
