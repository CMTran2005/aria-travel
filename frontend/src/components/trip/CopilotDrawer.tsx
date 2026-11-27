"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  ArrowLeftRight,
  Bot,
  Check,
  CheckCircle2,
  Clock,
  Database,
  DollarSign,
  Loader2,
  MessageSquareText,
  Navigation,
  Send,
  ShieldCheck,
  Sparkles,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import {
  applyCopilotProposal,
  CopilotMessage,
  fetchCopilotHistory,
  rejectCopilotProposal,
  sendCopilotChat,
} from "@/lib/api";
import { useAppSettings } from "@/context/AppSettingsContext";
import { useToast } from "@/components/ui/Toast";

interface CopilotDrawerProps {
  tripId: string;
  city?: string;
  dayNumber: number;
  currentTimeMinutes?: number;
  onProposalApplied: (appliedPayload: any) => void;
}

const QUICK_CHIPS = [
  "Trời mưa rồi, đổi điểm ngoài trời giúp mình",
  "Hôm nay hơi mệt, tối ưu ít di chuyển hơn",
  "Đổi quán ăn trưa rẻ hơn dưới 150k",
  "Giải thích vì sao chọn lộ trình này",
];

const TOOL_LABELS: Record<string, string> = {
  search_pois_rag: "RAG Tìm địa điểm",
  get_trip_weather_forecast: "Dự báo thời tiết 3h",
  propose_replan_tool: "Tái lập thích ứng (Preview)",
  reoptimize_pareto_tool: "Tái tối ưu Pareto (NSGA-II)",
  swap_or_modify_poi_tool: "Đổi địa điểm (RAG + OSRM)",
  explain_pareto_tradeoffs_tool: "XAI Biên Pareto",
};

function formatSigned(val: number, suffix: string = "") {
  const rounded = Number(val.toFixed(1));
  return `${rounded > 0 ? "+" : ""}${rounded}${suffix}`;
}

function renderInlineMarkdown(line: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const tokenRegex = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = tokenRegex.exec(line)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(line.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      nodes.push(
        <strong key={key++} className="font-bold">
          {token.slice(2, -2)}
        </strong>
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code
          key={key++}
          className="px-1 py-0.5 rounded bg-slate-200/80 dark:bg-slate-700/80 text-[11px] font-mono"
        >
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      nodes.push(
        <em key={key++} className="italic">
          {token.slice(1, -1)}
        </em>
      );
    }
    lastIndex = match.index + token.length;
  }
  if (lastIndex < line.length) {
    nodes.push(line.slice(lastIndex));
  }
  return nodes;
}

function renderFormattedMessage(content: string): React.ReactNode {
  const lines = (content || "").split("\n");
  return (
    <div className="space-y-1">
      {lines.map((rawLine, idx) => {
        const trimmed = rawLine.trim();
        if (!trimmed) {
          return <div key={idx} className="h-1" />;
        }
        if (trimmed.startsWith("- ") || trimmed.startsWith("• ")) {
          return (
            <div key={idx} className="flex items-start gap-1.5 pl-1">
              <span className="text-blue-500 dark:text-blue-400 font-bold leading-relaxed">•</span>
              <span className="flex-1">{renderInlineMarkdown(trimmed.slice(2))}</span>
            </div>
          );
        }
        return <p key={idx}>{renderInlineMarkdown(rawLine)}</p>;
      })}
    </div>
  );
}

export default function CopilotDrawer({
  tripId,
  city,
  dayNumber,
  currentTimeMinutes,
  onProposalApplied,
}: CopilotDrawerProps) {
  const { t, formatMoney } = useAppSettings();
  const { success, error: toastError, info } = useToast();

  const [isOpen, setIsOpen] = useState(false);
  const [messages, setMessages] = useState<CopilotMessage[]>([]);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const [inputValue, setInputValue] = useState("");
  const [sending, setSending] = useState(false);
  const [processingProposalId, setProcessingProposalId] = useState<string | null>(null);

  const endRef = useRef<HTMLDivElement>(null);

  // Reset conversation state whenever navigating to a different trip
  useEffect(() => {
    setMessages([]);
    setHistoryLoaded(false);
    setProcessingProposalId(null);
  }, [tripId]);

  useEffect(() => {
    if (!isOpen || !tripId || historyLoaded) return;
    fetchCopilotHistory(tripId, 50)
      .then((res) => {
        if (Array.isArray(res?.messages)) {
          setMessages(res.messages);
        }
      })
      .catch(() => {})
      .finally(() => setHistoryLoaded(true));
  }, [isOpen, tripId, historyLoaded]);

  useEffect(() => {
    if (isOpen) {
      endRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, isOpen, sending]);

  const handleSend = async (rawText?: string) => {
    const text = (rawText ?? inputValue).trim();
    if (!text || sending || !tripId) return;

    setInputValue("");
    const optimisticUser: CopilotMessage = {
      id: `local-u-${Date.now()}`,
      role: "user",
      content: text,
      status: "info",
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUser]);
    setSending(true);

    try {
      const res = await sendCopilotChat({
        trip_id: tripId,
        message: text,
        day_number: dayNumber,
        current_time_minutes: currentTimeMinutes,
      });

      const assistantMsg: CopilotMessage = {
        id: res.message_id ?? `local-a-${Date.now()}`,
        trip_id: res.trip_id,
        role: "assistant",
        content: res.assistant_message,
        tool_calls: res.tool_calls || [],
        proposed_diff: res.proposed_diff || null,
        proposal_id: res.proposal_id || res.proposed_diff?.proposal_id || null,
        rag_sources: res.rag_sources || [],
        status: res.status || (res.proposal_id ? "pending" : "info"),
        created_at: res.created_at || new Date().toISOString(),
      };
      setMessages((prev) => [...prev, assistantMsg]);
    } catch (err: any) {
      toastError(t("Lỗi AI Copilot", "AI Copilot error"), err.message || "Không thể kết nối AI Copilot.");
      setMessages((prev) => [
        ...prev,
        {
          id: `local-err-${Date.now()}`,
          role: "assistant",
          content: `Xin lỗi, hiện không thể xử lý yêu cầu: ${err.message || "Lỗi kết nối máy chủ."}`,
          status: "info",
        },
      ]);
    } finally {
      setSending(false);
    }
  };

  const handleApplyProposal = async (proposalId: string) => {
    if (!proposalId || processingProposalId) return;
    setProcessingProposalId(proposalId);
    try {
      const res = await applyCopilotProposal(proposalId);
      setMessages((prev) =>
        prev.map((m) => {
          const pid = m.proposal_id || m.proposed_diff?.proposal_id;
          return pid === proposalId ? { ...m, status: "applied" } : m;
        })
      );
      onProposalApplied(res);
      success(
        t("Đã áp dụng đề xuất AI Copilot!", "Copilot proposal applied!"),
        t("Bản đồ, lịch trình và lịch sử Hoàn tác (Undo) đã được đồng bộ.", "Map, timeline, and Undo history synced.")
      );
    } catch (err: any) {
      const msg = err.message || "Đề xuất có thể đã hết hạn.";
      if (msg.includes("không tồn tại") || msg.includes("hết hạn") || msg.includes("đã được xử lý")) {
        setMessages((prev) =>
          prev.map((m) => {
            const pid = m.proposal_id || m.proposed_diff?.proposal_id;
            return pid === proposalId ? { ...m, status: "rejected" } : m;
          })
        );
      }
      toastError(t("Không thể áp dụng đề xuất", "Apply failed"), msg);
    } finally {
      setProcessingProposalId(null);
    }
  };

  const handleRejectProposal = async (proposalId: string) => {
    if (!proposalId || processingProposalId) return;
    setProcessingProposalId(proposalId);
    try {
      await rejectCopilotProposal(proposalId);
      setMessages((prev) =>
        prev.map((m) => {
          const pid = m.proposal_id || m.proposed_diff?.proposal_id;
          return pid === proposalId ? { ...m, status: "rejected" } : m;
        })
      );
      info(
        t("Đã giữ nguyên lịch trình gốc", "Original itinerary kept"),
        t("Đề xuất thay đổi từ Copilot đã được hủy.", "Copilot proposal discarded.")
      );
    } catch (err: any) {
      toastError(t("Lỗi hủy đề xuất", "Reject failed"), err.message || "Không thể hủy đề xuất.");
    } finally {
      setProcessingProposalId(null);
    }
  };

  const pendingCount = messages.filter((m) => m.status === "pending" && (m.proposal_id || m.proposed_diff?.proposal_id)).length;

  return (
    <>
      {/* Floating Trigger Button */}
      <button
        type="button"
        onClick={() => setIsOpen(true)}
        className="fixed bottom-6 right-6 z-[900] flex items-center gap-2.5 px-4 py-3 rounded-2xl bg-gradient-to-r from-blue-600 via-indigo-600 to-violet-600 hover:from-blue-700 hover:via-indigo-700 hover:to-violet-700 text-white shadow-xl shadow-blue-600/30 font-bold text-xs transition active:scale-95"
      >
        <div className="w-7 h-7 rounded-xl bg-white/15 flex items-center justify-center">
          <Sparkles className="w-4 h-4" />
        </div>
        <div className="text-left leading-tight">
          <div className="text-[11px] font-black tracking-wide">AI Travel Copilot</div>
          <div className="text-[10px] text-blue-100 font-medium">
            {t("Tool Calling • RAG • XAI", "Tool Calling • RAG • XAI")}
          </div>
        </div>
        {pendingCount > 0 && (
          <span className="ml-1 w-5 h-5 rounded-full bg-amber-400 text-slate-900 text-[10px] font-black flex items-center justify-center">
            {pendingCount}
          </span>
        )}
      </button>

      {/* Backdrop */}
      {isOpen && (
        <div
          onClick={() => setIsOpen(false)}
          className="fixed inset-0 z-[950] bg-slate-950/35 backdrop-blur-[1px] transition-opacity"
        />
      )}

      {/* Slide-over Sidebar Drawer */}
      <aside
        className={`fixed top-0 right-0 z-[960] h-full w-full sm:w-[460px] bg-white dark:bg-slate-900 border-l border-slate-200 dark:border-slate-800 shadow-2xl flex flex-col transform transition-transform duration-200 ease-out ${
          isOpen ? "translate-x-0" : "translate-x-full pointer-events-none"
        }`}
      >
        {/* Drawer Header */}
        <div className="px-4 py-3.5 border-b border-slate-200 dark:border-slate-800 bg-gradient-to-r from-blue-600 to-indigo-600 text-white flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-white/15 flex items-center justify-center shrink-0">
              <Bot className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <h3 className="text-sm font-black truncate">ARIA AI Travel Copilot</h3>
              <p className="text-[11px] text-blue-100 truncate">
                {city || "Việt Nam"} • {t("Ngày", "Day")} {dayNumber} • Agentic RAG &amp; XAI
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setIsOpen(false)}
            className="p-1.5 rounded-lg hover:bg-white/15 transition"
            aria-label="Đóng Copilot"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Quick Suggestion Chips */}
        <div className="px-3.5 py-2.5 border-b border-slate-100 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-950/40">
          <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1.5 flex items-center gap-1">
            <MessageSquareText className="w-3 h-3 text-blue-500" />
            <span>{t("Gợi ý thao tác nhanh", "Quick Actions")}</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {QUICK_CHIPS.map((chip) => (
              <button
                key={chip}
                type="button"
                disabled={sending}
                onClick={() => handleSend(chip)}
                className="text-[11px] font-semibold px-2.5 py-1 rounded-full bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:border-blue-400 hover:text-blue-600 dark:hover:text-blue-400 transition text-left disabled:opacity-50"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>

        {/* Chat Messages Feed */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {messages.length === 0 && (
            <div className="p-4 rounded-2xl bg-blue-50/70 dark:bg-blue-950/30 border border-blue-100 dark:border-blue-900/60 text-xs text-slate-700 dark:text-slate-300 space-y-2">
              <div className="font-extrabold text-blue-700 dark:text-blue-300 flex items-center gap-1.5">
                <Sparkles className="w-4 h-4" />
                <span>Xin chào! Mình là ARIA Travel Copilot</span>
              </div>
              <p className="leading-relaxed">
                Mình có thể truy hồi địa điểm thật (RAG), đọc dự báo thời tiết 3h, đổi quán ăn theo ngân sách,
                tái tối ưu Biên Pareto hoặc giải thích định lượng lộ trình của bạn. Mọi thay đổi đều ở chế độ
                <strong> Xem trước (Preview Diff)</strong> để bạn duyệt trước khi áp dụng!
              </p>
            </div>
          )}

          {messages.map((msg, idx) => {
            const isUser = msg.role === "user";
            const pid = msg.proposal_id || msg.proposed_diff?.proposal_id || null;
            const diff = msg.proposed_diff?.diff_summary;
            const isPending = Boolean(pid && msg.status === "pending");
            const isApplied = msg.status === "applied";
            const isRejected = msg.status === "rejected";

            return (
              <div key={msg.id ?? idx} className={`flex flex-col ${isUser ? "items-end" : "items-start"} gap-2`}>
                {/* Bubble */}
                <div
                  className={`max-w-[92%] rounded-2xl px-3.5 py-2.5 text-xs leading-relaxed whitespace-pre-line ${
                    isUser
                      ? "bg-blue-600 text-white rounded-br-sm font-medium shadow-xs"
                      : "bg-slate-100 dark:bg-slate-800/90 text-slate-800 dark:text-slate-100 rounded-bl-sm border border-slate-200/80 dark:border-slate-700"
                  }`}
                >
                  {/* Tool Calls Pills */}
                  {!isUser && Array.isArray(msg.tool_calls) && msg.tool_calls.length > 0 && (
                    <div className="flex flex-wrap gap-1 mb-2 pb-2 border-b border-slate-200/80 dark:border-slate-700/80">
                      {msg.tool_calls.map((tc, tIdx) => (
                        <span
                          key={`${tc.name}-${tIdx}`}
                          title={tc.summary || tc.name}
                          className="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-md bg-indigo-50 dark:bg-indigo-950/70 text-indigo-700 dark:text-indigo-300 border border-indigo-200/80 dark:border-indigo-800"
                        >
                          <Wrench className="w-2.5 h-2.5" />
                          <span>{TOOL_LABELS[tc.name] || tc.name}</span>
                        </span>
                      ))}
                    </div>
                  )}

                  {isUser ? <div>{msg.content}</div> : renderFormattedMessage(msg.content)}
                </div>

                {/* Grounded RAG Sources */}
                {!isUser && Array.isArray(msg.rag_sources) && msg.rag_sources.length > 0 && (
                  <div className="w-[95%] rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900/80 p-2.5 space-y-1.5">
                    <div className="text-[10px] font-extrabold uppercase tracking-wider text-slate-500 dark:text-slate-400 flex items-center gap-1">
                      <Database className="w-3 h-3 text-emerald-500" />
                      <span>Nguồn RAG đã xác thực ({msg.rag_sources.length})</span>
                    </div>
                    <div className="space-y-1">
                      {msg.rag_sources.slice(0, 3).map((src) => (
                        <div
                          key={src.id}
                          className="text-[11px] flex items-center justify-between gap-2 px-2 py-1 rounded-lg bg-slate-50 dark:bg-slate-800/60"
                        >
                          <div className="min-w-0">
                            <span className="font-bold text-slate-800 dark:text-slate-100 truncate block">
                              {src.name}
                            </span>
                            <span className="text-[10px] text-slate-500 dark:text-slate-400">
                              ★ {src.rating} •{" "}
                              {src.indoor_outdoor === "indoor"
                                ? "Trong nhà"
                                : src.indoor_outdoor === "outdoor"
                                ? "Ngoài trời"
                                : "Linh hoạt"}
                            </span>
                          </div>
                          <span className="text-[10px] font-extrabold text-emerald-700 dark:text-emerald-400 shrink-0">
                            {src.avg_cost_vnd > 0 ? formatMoney(src.avg_cost_vnd) : "Miễn phí"}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Human-in-the-loop Preview Diff Action Card */}
                {!isUser && diff && pid && (
                  <div className="w-[96%] rounded-2xl border-2 border-blue-200 dark:border-blue-800 bg-gradient-to-b from-blue-50/70 to-white dark:from-blue-950/30 dark:to-slate-900 p-3.5 space-y-3 shadow-sm">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-extrabold text-blue-900 dark:text-blue-200 flex items-center gap-1.5">
                        <Sparkles className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" />
                        <span>{msg.proposed_diff?.title || "Đề xuất cập nhật lịch trình"}</span>
                      </span>
                      {isApplied && (
                        <span className="inline-flex items-center gap-1 text-[10px] font-black px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-900/60 text-emerald-700 dark:text-emerald-300">
                          <CheckCircle2 className="w-3 h-3" />
                          <span>Đã áp dụng</span>
                        </span>
                      )}
                      {isRejected && (
                        <span className="inline-flex items-center gap-1 text-[10px] font-black px-2 py-0.5 rounded-full bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-400">
                          <XCircle className="w-3 h-3" />
                          <span>Đã giữ nguyên</span>
                        </span>
                      )}
                    </div>

                    {/* 4 Quantitative Delta Pills */}
                    <div className="grid grid-cols-2 gap-2 text-[11px]">
                      <div className="p-2 rounded-xl bg-white dark:bg-slate-800/80 border border-slate-200/80 dark:border-slate-700">
                        <div className="text-[10px] text-slate-400 font-bold flex items-center gap-1">
                          <Navigation className="w-3 h-3 text-blue-500" />
                          <span>Δ Quãng đường</span>
                        </div>
                        <div
                          className={`font-black mt-0.5 ${
                            diff.delta_km <= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600"
                          }`}
                        >
                          {formatSigned(diff.delta_km, " km")}
                        </div>
                      </div>

                      <div className="p-2 rounded-xl bg-white dark:bg-slate-800/80 border border-slate-200/80 dark:border-slate-700">
                        <div className="text-[10px] text-slate-400 font-bold flex items-center gap-1">
                          <Clock className="w-3 h-3 text-indigo-500" />
                          <span>Δ Di chuyển</span>
                        </div>
                        <div
                          className={`font-black mt-0.5 ${
                            diff.delta_minutes <= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600"
                          }`}
                        >
                          {diff.delta_minutes > 0 ? "+" : ""}
                          {diff.delta_minutes} phút
                        </div>
                      </div>

                      <div className="p-2 rounded-xl bg-white dark:bg-slate-800/80 border border-slate-200/80 dark:border-slate-700">
                        <div className="text-[10px] text-slate-400 font-bold flex items-center gap-1">
                          <DollarSign className="w-3 h-3 text-emerald-500" />
                          <span>Δ Chi phí</span>
                        </div>
                        <div
                          className={`font-black mt-0.5 ${
                            diff.delta_cost_usd <= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600"
                          }`}
                        >
                          {diff.delta_cost_usd > 0 ? "+" : diff.delta_cost_usd < 0 ? "-" : ""}
                          {formatMoney(Math.abs(diff.delta_cost_usd) * 25000)}
                        </div>
                      </div>

                      <div className="p-2 rounded-xl bg-white dark:bg-slate-800/80 border border-slate-200/80 dark:border-slate-700">
                        <div className="text-[10px] text-slate-400 font-bold flex items-center gap-1">
                          <ShieldCheck className="w-3 h-3 text-teal-500" />
                          <span>Độ ổn định</span>
                        </div>
                        <div className="font-black mt-0.5 text-teal-600 dark:text-teal-400">
                          {Number(diff.stability_pct ?? 100).toFixed(1)}%
                        </div>
                      </div>
                    </div>

                    {/* Swaps / Added / Removed Badges */}
                    {((diff.swapped_cross_day && diff.swapped_cross_day.length > 0) ||
                      (diff.added_pois && diff.added_pois.length > 0) ||
                      (diff.removed_pois && diff.removed_pois.length > 0)) && (
                      <div className="flex flex-wrap gap-1.5 text-[10px]">
                        {(diff.swapped_cross_day || []).map((sw, sIdx) => (
                          <span
                            key={`sw-${sIdx}`}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emerald-50 dark:bg-emerald-950/60 text-emerald-800 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800 font-bold"
                          >
                            <ArrowLeftRight className="w-2.5 h-2.5" />
                            <span>
                              {sw.outdoor_poi.name} (N{sw.from_day}) ⇄ {sw.indoor_poi.name} (N{sw.to_day})
                            </span>
                          </span>
                        ))}
                        {(diff.added_pois || []).slice(0, 4).map((p) => (
                          <span
                            key={`add-${p.id}`}
                            className="px-2 py-0.5 rounded-md bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800 font-bold"
                          >
                            + {p.name} (N{p.day_number})
                          </span>
                        ))}
                        {(diff.removed_pois || []).slice(0, 4).map((p) => (
                          <span
                            key={`rem-${p.id}`}
                            className="px-2 py-0.5 rounded-md bg-rose-50 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-800 font-bold line-through"
                          >
                            − {p.name} (N{p.day_number})
                          </span>
                        ))}
                      </div>
                    )}

                    {/* Action Buttons */}
                    {isPending && (
                      <div className="flex items-center gap-2 pt-1">
                        <button
                          type="button"
                          disabled={processingProposalId === pid}
                          onClick={() => handleApplyProposal(pid)}
                          className="flex-1 py-2 px-3 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold flex items-center justify-center gap-1.5 transition disabled:opacity-50 shadow-xs"
                        >
                          {processingProposalId === pid ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <Check className="w-3.5 h-3.5" />
                          )}
                          <span>{t("Áp dụng thay đổi", "Apply Changes")}</span>
                        </button>
                        <button
                          type="button"
                          disabled={processingProposalId === pid}
                          onClick={() => handleRejectProposal(pid)}
                          className="py-2 px-3 rounded-xl bg-white dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700 text-xs font-bold transition disabled:opacity-50"
                        >
                          {t("Giữ nguyên", "Keep Current")}
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}

          {sending && (
            <div className="flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400 px-3 py-2 rounded-xl bg-slate-50 dark:bg-slate-800/60 w-fit">
              <Loader2 className="w-3.5 h-3.5 animate-spin text-blue-600" />
              <span>{t("AI Copilot đang gọi công cụ & tính toán lộ trình...", "Copilot is running tools...")}</span>
            </div>
          )}
          <div ref={endRef} />
        </div>

        {/* Input Form */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            handleSend();
          }}
          className="p-3 border-t border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 flex items-center gap-2"
        >
          <input
            type="text"
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            disabled={sending}
            placeholder={t("Nhắn cho AI Travel Copilot...", "Ask AI Travel Copilot...")}
            className="flex-1 px-3.5 py-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-xs text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-600"
          />
          <button
            type="submit"
            disabled={sending || !inputValue.trim()}
            className="p-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white transition disabled:opacity-50 shrink-0"
            aria-label="Gửi tin nhắn"
          >
            <Send className="w-4 h-4" />
          </button>
        </form>
      </aside>
    </>
  );
}
