import { useState, useEffect, useRef, useCallback } from "react";

// ──────────────────────────────────────────────────────────────────
//  Constants
// ──────────────────────────────────────────────────────────────────

const SOURCE_LANGS = [
  { value: "en", label: "英文" },
  { value: "zh", label: "中文" },
];

const TARGET_LANGS = {
  en: [
    { value: "zh-tw", label: "繁體中文" },
    { value: "ja", label: "日文" },
  ],
  zh: [
    { value: "en", label: "英文" },
    { value: "ja", label: "日文" },
  ],
};

const STEP_LIST = [
  { key: "transcribing", label: "轉錄" },
  { key: "correcting", label: "AI修正" },
  { key: "translating", label: "翻譯" },
  { key: "notes", label: "筆記" },
];

const VIDEO_EXTS = ["mp4", "mov", "avi", "mkv", "webm", "m4v"];

// ──────────────────────────────────────────────────────────────────
//  Sub-components
// ──────────────────────────────────────────────────────────────────

function StepIndicator({ step }) {
  const idx = STEP_LIST.findIndex((s) => s.key === step);
  return (
    <div className="flex items-start justify-center mb-6">
      {STEP_LIST.map((s, i) => (
        <div key={s.key} className="flex items-center">
          {i > 0 && (
            <div
              className={`w-12 h-px mt-1.5 ${i <= idx ? "bg-blue-500" : "bg-zinc-700"}`}
            />
          )}
          <div className="flex flex-col items-center gap-1.5 px-1">
            <div
              className={`w-3 h-3 rounded-full transition-all ${
                i < idx
                  ? "bg-blue-500"
                  : i === idx
                    ? "bg-blue-400 ring-4 ring-blue-400/20 animate-pulse"
                    : "bg-zinc-700"
              }`}
            />
            <span
              className={`text-xs font-medium ${
                i <= idx ? "text-blue-400" : "text-zinc-600"
              }`}
            >
              {s.label}
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}

function SegBtn({ active, onClick, children }) {
  return (
    <button
      onClick={onClick}
      className={`flex-1 py-2 rounded-lg text-sm font-medium transition-colors cursor-pointer ${
        active
          ? "bg-blue-600 text-white"
          : "bg-zinc-800 text-zinc-400 hover:bg-zinc-700 hover:text-zinc-200"
      }`}
    >
      {children}
    </button>
  );
}

function InfoRow({ label, value }) {
  return (
    <div className="flex justify-between text-sm">
      <span className="text-zinc-500">{label}</span>
      <span className="text-zinc-200 font-medium">{value}</span>
    </div>
  );
}

function fmtSec(s) {
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${sec.toString().padStart(2, "0")} (${s}s)`;
}

// ──────────────────────────────────────────────────────────────────
//  App
// ──────────────────────────────────────────────────────────────────

export default function App() {
  // ── Mode ────────────────────────────────────────────────────────
  const [mode, setMode] = useState("generate"); // 'generate' | 'merge'

  // ── Common state ────────────────────────────────────────────────
  const [status, setStatus] = useState("idle");
  const [jobId, setJobId] = useState(null);
  const [step, setStep] = useState("");
  const [percent, setPercent] = useState(0);
  const [message, setMessage] = useState("");
  const [files, setFiles] = useState({});
  const [videoFile, setVideoFile] = useState(null);
  const [videoName, setVideoName] = useState("");
  const [dragOver, setDragOver] = useState(false);
  const [error, setError] = useState("");

  // ── Generate mode state ─────────────────────────────────────────
  const [sourceLang, setSourceLang] = useState("en");
  const [targetLang, setTargetLang] = useState("zh-tw");
  const [srcSrt, setSrcSrt] = useState("");
  const [translatedSrt, setTranslatedSrt] = useState("");
  const [activeTab, setActiveTab] = useState("translated");
  const [burnType, setBurnType] = useState("translated");
  const [savingMsg, setSavingMsg] = useState("");

  // ── Merge mode state ────────────────────────────────────────────
  const [srtFile, setSrtFile] = useState(null);
  const [srtName, setSrtName] = useState("");
  const [mergeError, setMergeError] = useState(null); // modal error
  const [mergeDetails, setMergeDetails] = useState(null); // validation results

  const fileInputRef = useRef(null);
  const srtInputRef = useRef(null);
  const pollRef = useRef(null);

  // ── Effects ─────────────────────────────────────────────────────

  useEffect(() => {
    const targets = TARGET_LANGS[sourceLang];
    if (!targets.find((t) => t.value === targetLang)) {
      setTargetLang(targets[0].value);
    }
  }, [sourceLang]);

  // SSE: transcription + translation + notes
  useEffect(() => {
    if (status !== "processing" || !jobId) return;
    const es = new EventSource(`/api/progress/${jobId}`);
    es.onmessage = async (e) => {
      const data = JSON.parse(e.data);
      if (data.heartbeat) return;
      setStep(data.step);
      setPercent(data.percent);
      setMessage(data.message);
      if (data.error) {
        setError(data.error);
        setStatus("error");
        es.close();
        return;
      }
      if (data.done) {
        es.close();
        const [sr, tr] = await Promise.all([
          fetch(`/api/subtitle/${jobId}/src`).then((r) => r.text()),
          fetch(`/api/subtitle/${jobId}/translated`).then((r) => r.text()),
        ]);
        setSrcSrt(sr);
        setTranslatedSrt(tr);
        setStatus("done");
      }
    };
    es.onerror = () => {
      setError("SSE 連線中斷，請重新整理頁面");
      setStatus("error");
      es.close();
    };
    return () => es.close();
  }, [status, jobId]);

  // Poll burn status
  useEffect(() => {
    if (status !== "burning" || !jobId) return;
    pollRef.current = setInterval(async () => {
      try {
        const res = await fetch(`/api/status/${jobId}`);
        const data = await res.json();
        if (data.status === "burn_done") {
          clearInterval(pollRef.current);
          setFiles(data.files);
          setStatus("burn_done");
        } else if (data.status === "error") {
          clearInterval(pollRef.current);
          setError(data.message || "燒錄失敗");
          setStatus("error");
        }
      } catch {
        clearInterval(pollRef.current);
        setError("無法取得燒錄狀態");
        setStatus("error");
      }
    }, 2000);
    return () => clearInterval(pollRef.current);
  }, [status, jobId]);

  // ── Handlers ────────────────────────────────────────────────────

  const handleVideoFile = useCallback((file) => {
    if (!file) return;
    const ext = file.name.split(".").pop().toLowerCase();
    if (!VIDEO_EXTS.includes(ext)) {
      setError(`不支援的格式：.${ext}`);
      return;
    }
    setError("");
    setVideoFile(file);
    setVideoName(file.name);
  }, []);

  const handleSrtFile = useCallback((file) => {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".srt")) {
      setMergeError("字幕檔必須是 .srt 格式");
      return;
    }
    setSrtFile(file);
    setSrtName(file.name);
  }, []);

  const handleDrop = useCallback(
    (e) => {
      e.preventDefault();
      setDragOver(false);
      handleVideoFile(e.dataTransfer.files[0]);
    },
    [handleVideoFile],
  );

  // Generate mode: start full pipeline
  const handleStart = async () => {
    if (!videoFile) return;
    setStatus("uploading");
    setError("");
    try {
      const formData = new FormData();
      formData.append("video", videoFile);
      formData.append("source_lang", sourceLang);
      formData.append("target_lang", targetLang);

      const upRes = await fetch("/api/upload", {
        method: "POST",
        body: formData,
      });
      if (!upRes.ok) {
        const b = await upRes.json().catch(() => ({}));
        throw new Error(b.error || "上傳失敗");
      }
      const { job_id } = await upRes.json();
      setJobId(job_id);

      const procRes = await fetch(`/api/process/${job_id}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_lang: sourceLang,
          target_lang: targetLang,
        }),
      });
      if (!procRes.ok) throw new Error("無法啟動處理程序");
      setStatus("processing");
    } catch (e) {
      setError(e.message);
      setStatus("idle");
    }
  };

  // Merge mode: upload + validate
  const handleMergeValidate = async () => {
    if (!videoFile || !srtFile) return;
    setStatus("uploading");
    setMergeError(null);
    setMergeDetails(null);
    try {
      const formData = new FormData();
      formData.append("video", videoFile);
      formData.append("srt", srtFile);

      const res = await fetch("/api/upload-merge", {
        method: "POST",
        body: formData,
      });
      const data = await res.json();

      if (!res.ok) {
        setMergeError(data.error || "驗證失敗");
        setMergeDetails(data.details || null);
        setStatus("idle");
        return;
      }

      setJobId(data.job_id);
      setMergeDetails(data);
      setStatus("merge_ready");
    } catch (e) {
      setMergeError(e.message);
      setStatus("idle");
    }
  };

  // Merge mode: confirmed, start burning
  const handleMergeConfirm = async () => {
    try {
      const res = await fetch(`/api/burn/${jobId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ srt_type: "src" }),
      });
      if (!res.ok) throw new Error("無法啟動燒錄");
      setStatus("burning");
    } catch (e) {
      setMergeError(e.message);
    }
  };

  const handleSave = async () => {
    const body = activeTab === "src" ? srcSrt : translatedSrt;
    setSavingMsg("儲存中...");
    try {
      await fetch(`/api/subtitle/${jobId}/${activeTab}`, {
        method: "PUT",
        headers: { "Content-Type": "text/plain; charset=utf-8" },
        body,
      });
      setSavingMsg("已儲存 ✓");
    } catch {
      setSavingMsg("儲存失敗");
    }
    setTimeout(() => setSavingMsg(""), 2500);
  };

  const handleBurn = async () => {
    try {
      const res = await fetch(`/api/burn/${jobId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ srt_type: burnType }),
      });
      if (!res.ok) throw new Error("無法啟動燒錄");
      setStatus("burning");
    } catch (e) {
      setError(e.message);
    }
  };

  const handleDownload = (type) => {
    const a = document.createElement("a");
    a.href = `/api/download/${jobId}/${type}`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  };

  const switchMode = (m) => {
    setMode(m);
    setVideoFile(null);
    setVideoName("");
    setSrtFile(null);
    setSrtName("");
    setError("");
  };

  const reset = () => {
    clearInterval(pollRef.current);
    setStatus("idle");
    setJobId(null);
    setStep("");
    setPercent(0);
    setMessage("");
    setFiles({});
    setVideoFile(null);
    setVideoName("");
    setSrcSrt("");
    setTranslatedSrt("");
    setError("");
    setSavingMsg("");
    setSrtFile(null);
    setSrtName("");
    setMergeError(null);
    setMergeDetails(null);
  };

  // ── Derived ─────────────────────────────────────────────────────
  const showEditor =
    (status === "done" || status === "burn_done") && mode === "generate";

  // ── Render ──────────────────────────────────────────────────────
  return (
    <div className="min-h-screen bg-zinc-950 text-white">
      {/* Header */}
      <header className="border-b border-zinc-800 px-6 py-4">
        <div className="max-w-2xl mx-auto flex items-center justify-between">
          <h1 className="font-semibold tracking-tight">🎬 字幕生成器</h1>
          {status !== "idle" && (
            <button
              onClick={reset}
              className="text-sm text-zinc-500 hover:text-white transition-colors cursor-pointer"
            >
              ← 重新開始
            </button>
          )}
        </div>
      </header>

      <main className="max-w-2xl mx-auto px-6 py-8 space-y-5">
        {/* ── Mode toggle (idle only) ──────────────────────────── */}
        {status === "idle" && (
          <div className="flex gap-1 bg-zinc-900 border border-zinc-800 p-1 rounded-xl">
            <button
              onClick={() => switchMode("generate")}
              className={`flex-1 py-2.5 rounded-lg text-sm font-medium transition-colors cursor-pointer ${
                mode === "generate"
                  ? "bg-blue-600 text-white"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              🎤 自動生成字幕
            </button>
            <button
              onClick={() => switchMode("merge")}
              className={`flex-1 py-2.5 rounded-lg text-sm font-medium transition-colors cursor-pointer ${
                mode === "merge"
                  ? "bg-blue-600 text-white"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              🔗 直接合併字幕
            </button>
          </div>
        )}

        {/* ── IDLE — Generate mode ─────────────────────────────── */}
        {status === "idle" && mode === "generate" && (
          <>
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={handleDrop}
              onClick={() => fileInputRef.current?.click()}
              className={`cursor-pointer rounded-xl border-2 border-dashed p-14 text-center transition-all select-none ${
                dragOver
                  ? "border-blue-400 bg-blue-500/10"
                  : videoFile
                    ? "border-emerald-500/60 bg-emerald-500/5"
                    : "border-zinc-700 hover:border-zinc-500 hover:bg-zinc-900/60"
              }`}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept="video/*"
                className="hidden"
                onChange={(e) => handleVideoFile(e.target.files[0])}
              />
              {videoFile ? (
                <>
                  <div className="text-3xl mb-3">✅</div>
                  <p className="font-medium text-emerald-400 truncate px-4">
                    {videoName}
                  </p>
                  <p className="text-sm text-zinc-500 mt-1">點擊重新選擇</p>
                </>
              ) : (
                <>
                  <div className="text-3xl mb-3">🎬</div>
                  <p className="font-medium">拖曳影片到這裡</p>
                  <p className="text-sm text-zinc-500 mt-1">或點擊選擇檔案</p>
                  <p className="text-xs text-zinc-600 mt-3">
                    MP4 · MOV · MKV · AVI · WebM
                  </p>
                </>
              )}
            </div>

            <div className="bg-zinc-900 rounded-xl border border-zinc-800 p-5 space-y-4">
              <p className="text-xs font-medium text-zinc-500 uppercase tracking-wider">
                語言設定
              </p>
              <div className="grid grid-cols-2 gap-5">
                <div className="space-y-2">
                  <p className="text-xs text-zinc-600">影片語言</p>
                  <div className="flex gap-2">
                    {SOURCE_LANGS.map((l) => (
                      <SegBtn
                        key={l.value}
                        active={sourceLang === l.value}
                        onClick={() => setSourceLang(l.value)}
                      >
                        {l.label}
                      </SegBtn>
                    ))}
                  </div>
                </div>
                <div className="space-y-2">
                  <p className="text-xs text-zinc-600">翻譯目標</p>
                  <div className="flex gap-2">
                    {TARGET_LANGS[sourceLang].map((l) => (
                      <SegBtn
                        key={l.value}
                        active={targetLang === l.value}
                        onClick={() => setTargetLang(l.value)}
                      >
                        {l.label}
                      </SegBtn>
                    ))}
                  </div>
                </div>
              </div>
            </div>

            {error && (
              <p className="text-red-400 text-sm bg-red-500/10 border border-red-500/20 rounded-xl px-4 py-3">
                {error}
              </p>
            )}

            <button
              onClick={handleStart}
              disabled={!videoFile}
              className="w-full py-3.5 rounded-xl bg-blue-600 hover:bg-blue-500 disabled:bg-zinc-800 disabled:text-zinc-600 font-medium transition-colors cursor-pointer disabled:cursor-not-allowed"
            >
              開始生成字幕
            </button>
          </>
        )}

        {/* ── IDLE — Merge mode ─────────────────────────────────── */}
        {status === "idle" && mode === "merge" && (
          <>
            {/* Video */}
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={handleDrop}
              onClick={() => fileInputRef.current?.click()}
              className={`cursor-pointer rounded-xl border-2 border-dashed p-10 text-center transition-all select-none ${
                dragOver
                  ? "border-blue-400 bg-blue-500/10"
                  : videoFile
                    ? "border-emerald-500/60 bg-emerald-500/5"
                    : "border-zinc-700 hover:border-zinc-500 hover:bg-zinc-900/60"
              }`}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept="video/*"
                className="hidden"
                onChange={(e) => handleVideoFile(e.target.files[0])}
              />
              {videoFile ? (
                <>
                  <div className="text-2xl mb-2">🎬</div>
                  <p className="font-medium text-emerald-400 truncate px-4 text-sm">
                    {videoName}
                  </p>
                  <p className="text-xs text-zinc-500 mt-1">點擊重新選擇</p>
                </>
              ) : (
                <>
                  <div className="text-2xl mb-2">🎬</div>
                  <p className="font-medium text-sm">選擇影片檔案</p>
                  <p className="text-xs text-zinc-500 mt-1">
                    MP4 · MOV · MKV · AVI · WebM
                  </p>
                </>
              )}
            </div>

            {/* SRT */}
            <div
              onClick={() => srtInputRef.current?.click()}
              className={`cursor-pointer rounded-xl border-2 border-dashed p-10 text-center transition-all select-none ${
                srtFile
                  ? "border-emerald-500/60 bg-emerald-500/5"
                  : "border-zinc-700 hover:border-zinc-500 hover:bg-zinc-900/60"
              }`}
            >
              <input
                ref={srtInputRef}
                type="file"
                accept=".srt"
                className="hidden"
                onChange={(e) => handleSrtFile(e.target.files[0])}
              />
              {srtFile ? (
                <>
                  <div className="text-2xl mb-2">📄</div>
                  <p className="font-medium text-emerald-400 truncate px-4 text-sm">
                    {srtName}
                  </p>
                  <p className="text-xs text-zinc-500 mt-1">點擊重新選擇</p>
                </>
              ) : (
                <>
                  <div className="text-2xl mb-2">📄</div>
                  <p className="font-medium text-sm">選擇 SRT 字幕檔</p>
                  <p className="text-xs text-zinc-500 mt-1">僅支援 .srt 格式</p>
                </>
              )}
            </div>

            <button
              onClick={handleMergeValidate}
              disabled={!videoFile || !srtFile}
              className="w-full py-3.5 rounded-xl bg-blue-600 hover:bg-blue-500 disabled:bg-zinc-800 disabled:text-zinc-600 font-medium transition-colors cursor-pointer disabled:cursor-not-allowed"
            >
              驗證相容性
            </button>
          </>
        )}

        {/* ── UPLOADING ────────────────────────────────────────── */}
        {status === "uploading" && (
          <div className="text-center py-24 space-y-4">
            <div className="text-4xl animate-bounce">
              {mode === "merge" ? "🔍" : "📤"}
            </div>
            <p className="text-zinc-400">
              {mode === "merge" ? "上傳中，驗證相容性..." : "上傳影片中..."}
            </p>
            <p className="text-xs text-zinc-600">{videoName}</p>
          </div>
        )}

        {/* ── MERGE READY: show validation results ─────────────── */}
        {status === "merge_ready" && mergeDetails && (
          <div className="bg-zinc-900 rounded-xl border border-zinc-800 p-6 space-y-5">
            <div className="flex items-center gap-3">
              <span className="text-2xl">✅</span>
              <div>
                <p className="font-semibold text-emerald-400">
                  驗證通過，字幕與影片相符
                </p>
                <p className="text-xs text-zinc-500 mt-0.5">確認後開始燒錄</p>
              </div>
            </div>

            <div className="bg-zinc-800 rounded-lg p-4 space-y-2.5">
              <InfoRow
                label="影片時長"
                value={fmtSec(mergeDetails.video_duration)}
              />
              <InfoRow
                label="字幕結束時間"
                value={fmtSec(mergeDetails.srt_end)}
              />
              <InfoRow
                label="字幕段落數"
                value={`${mergeDetails.segment_count} 段`}
              />
              <InfoRow label="影片檔案" value={videoName} />
              <InfoRow label="字幕檔案" value={srtName} />
            </div>

            <div className="flex gap-3">
              <button
                onClick={reset}
                className="flex-1 py-3 rounded-xl bg-zinc-800 hover:bg-zinc-700 text-sm font-medium transition-colors cursor-pointer"
              >
                取消
              </button>
              <button
                onClick={handleMergeConfirm}
                className="flex-2 flex-grow py-3 rounded-xl bg-emerald-700 hover:bg-emerald-600 font-medium transition-colors cursor-pointer"
              >
                🔥 開始燒錄
              </button>
            </div>
          </div>
        )}

        {/* ── PROCESSING (generate mode) ───────────────────────── */}
        {status === "processing" && (
          <div className="bg-zinc-900 rounded-xl border border-zinc-800 p-8 space-y-6">
            <p className="text-xs text-zinc-600 text-center truncate">
              {videoName}
            </p>
            <StepIndicator step={step} />
            <div>
              <div className="h-1.5 bg-zinc-800 rounded-full overflow-hidden">
                <div
                  className="h-full bg-blue-500 rounded-full transition-all duration-700"
                  style={{ width: `${percent}%` }}
                />
              </div>
              <div className="flex justify-between text-xs text-zinc-500 mt-2">
                <span className="truncate pr-4">{message}</span>
                <span className="shrink-0">{percent}%</span>
              </div>
            </div>
          </div>
        )}

        {/* ── DONE / BURN_DONE — Generate mode SRT editor ─────── */}
        {showEditor && (
          <>
            <div className="bg-zinc-900 rounded-xl border border-zinc-800 overflow-hidden">
              <div className="flex border-b border-zinc-800">
                {[
                  { key: "translated", label: "譯文字幕" },
                  { key: "src", label: "原文字幕" },
                ].map((tab) => (
                  <button
                    key={tab.key}
                    onClick={() => setActiveTab(tab.key)}
                    className={`flex-1 py-3 text-sm font-medium transition-colors cursor-pointer ${
                      activeTab === tab.key
                        ? "text-white border-b-2 border-blue-500"
                        : "text-zinc-500 hover:text-zinc-300"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
              <textarea
                value={activeTab === "src" ? srcSrt : translatedSrt}
                onChange={(e) =>
                  activeTab === "src"
                    ? setSrcSrt(e.target.value)
                    : setTranslatedSrt(e.target.value)
                }
                className="w-full h-72 bg-transparent p-4 text-xs font-mono text-zinc-300 resize-none focus:outline-none"
                spellCheck={false}
              />
              <div className="border-t border-zinc-800 px-4 py-3 flex justify-between items-center">
                <span className="text-xs text-zinc-600 min-h-4">
                  {savingMsg}
                </span>
                <button
                  onClick={handleSave}
                  className="text-xs px-3 py-1.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-300 transition-colors cursor-pointer"
                >
                  儲存修改
                </button>
              </div>
            </div>

            <div className="bg-zinc-900 rounded-xl border border-zinc-800 p-5 space-y-3">
              <p className="text-xs font-medium text-zinc-500 uppercase tracking-wider">
                下載字幕
              </p>
              <div className="grid grid-cols-2 gap-3">
                <button
                  onClick={() => handleDownload("translated_srt")}
                  className="py-2.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-sm transition-colors cursor-pointer"
                >
                  📄 譯文 SRT
                </button>
                <button
                  onClick={() => handleDownload("src_srt")}
                  className="py-2.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-sm transition-colors cursor-pointer"
                >
                  📄 原文 SRT
                </button>
              </div>
              <button
                onClick={() => handleDownload("notes")}
                className="w-full py-2.5 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-sm transition-colors cursor-pointer"
              >
                📝 筆記 Markdown
              </button>
            </div>

            {status === "done" && (
              <div className="bg-zinc-900 rounded-xl border border-zinc-800 p-5 space-y-4">
                <p className="text-xs font-medium text-zinc-500 uppercase tracking-wider">
                  燒錄字幕至影片
                </p>
                <div className="flex gap-2">
                  <SegBtn
                    active={burnType === "translated"}
                    onClick={() => setBurnType("translated")}
                  >
                    燒譯文字幕
                  </SegBtn>
                  <SegBtn
                    active={burnType === "src"}
                    onClick={() => setBurnType("src")}
                  >
                    燒原文字幕
                  </SegBtn>
                </div>
                <button
                  onClick={handleBurn}
                  className="w-full py-3 rounded-xl bg-emerald-700 hover:bg-emerald-600 font-medium text-sm transition-colors cursor-pointer"
                >
                  🔥 開始燒錄
                </button>
              </div>
            )}

            {status === "burn_done" && (
              <button
                onClick={() => handleDownload("final_video")}
                className="w-full py-4 rounded-xl bg-emerald-600 hover:bg-emerald-500 font-semibold transition-colors cursor-pointer"
              >
                ⬇️ 下載帶字幕影片
              </button>
            )}
          </>
        )}

        {/* ── BURN_DONE — Merge mode (no editor) ──────────────── */}
        {status === "burn_done" && mode === "merge" && (
          <div className="space-y-4">
            <div className="bg-zinc-900 rounded-xl border border-zinc-800 p-6 text-center space-y-2">
              <div className="text-3xl">🎉</div>
              <p className="font-medium text-emerald-400">燒錄完成</p>
              <p className="text-xs text-zinc-500">{videoName}</p>
            </div>
            <button
              onClick={() => handleDownload("final_video")}
              className="w-full py-4 rounded-xl bg-emerald-600 hover:bg-emerald-500 font-semibold transition-colors cursor-pointer"
            >
              ⬇️ 下載帶字幕影片
            </button>
          </div>
        )}

        {/* ── BURNING ──────────────────────────────────────────── */}
        {status === "burning" && (
          <div className="bg-zinc-900 rounded-xl border border-zinc-800 p-14 text-center space-y-4">
            <div className="text-4xl animate-pulse">🔥</div>
            <p className="font-medium">燒錄字幕中</p>
            <p className="text-sm text-zinc-500">
              ffmpeg 處理中，時間依影片長度而定...
            </p>
          </div>
        )}

        {/* ── ERROR ────────────────────────────────────────────── */}
        {status === "error" && (
          <div className="space-y-4">
            <div className="bg-red-950/50 border border-red-800/50 rounded-xl p-8 text-center space-y-3">
              <div className="text-3xl">❌</div>
              <p className="text-red-300 text-sm break-all">{error}</p>
            </div>
            <button
              onClick={reset}
              className="w-full py-3 rounded-xl bg-zinc-800 hover:bg-zinc-700 font-medium transition-colors cursor-pointer"
            >
              重新開始
            </button>
          </div>
        )}
      </main>

      {/* ── ERROR MODAL (merge validation failed) ──────────────── */}
      {mergeError && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center z-50 p-6">
          <div className="bg-zinc-900 border border-red-800/60 rounded-2xl p-6 w-full max-w-sm space-y-5 shadow-2xl">
            <div className="flex items-start gap-3">
              <span className="text-2xl mt-0.5">⚠️</span>
              <div>
                <h3 className="font-semibold text-red-400">
                  驗證失敗，無法合併
                </h3>
                <p className="text-xs text-zinc-500 mt-0.5">
                  請確認字幕檔是否對應此影片
                </p>
              </div>
            </div>

            <p className="text-sm text-zinc-300 whitespace-pre-line leading-relaxed">
              {mergeError}
            </p>

            {mergeDetails &&
              (mergeDetails.video_duration || mergeDetails.srt_end) && (
                <div className="bg-zinc-800 rounded-lg p-4 space-y-2">
                  {mergeDetails.video_duration != null && (
                    <InfoRow
                      label="影片時長"
                      value={fmtSec(mergeDetails.video_duration)}
                    />
                  )}
                  {mergeDetails.srt_end != null && (
                    <InfoRow
                      label="字幕結束時間"
                      value={fmtSec(mergeDetails.srt_end)}
                    />
                  )}
                  {mergeDetails.segment_count != null && (
                    <InfoRow
                      label="字幕段落數"
                      value={`${mergeDetails.segment_count} 段`}
                    />
                  )}
                </div>
              )}

            <button
              onClick={() => {
                setMergeError(null);
                setMergeDetails(null);
              }}
              className="w-full py-3 rounded-xl bg-zinc-800 hover:bg-zinc-700 font-medium text-sm transition-colors cursor-pointer"
            >
              確認
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
