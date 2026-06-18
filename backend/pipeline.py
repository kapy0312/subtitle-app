# -*- coding: utf-8 -*-
"""
Subtitle Pipeline — importable module for Flask backend.
Functions: transcribe_video, save_src_srt, correct_zh_srt,
           translate_srt, generate_notes, burn_subtitles,
           validate_srt_for_video
"""

import json
import os
import re
import subprocess
from pathlib import Path

import requests

try:
    import opencc
    _converter = opencc.OpenCC('s2twp')

    def to_traditional(text):
        return _converter.convert(text)
except ImportError:
    def to_traditional(text):
        return text


# ══════════════════════════════════════════════════════════════════════════════
#  GENERAL CORRECTIONS (English ASR common misrecognitions)
# ══════════════════════════════════════════════════════════════════════════════

VIDEO_CORRECTIONS = {
    "Quad Code":     "Claude Code",
    "Cloud Code":    "Claude Code",
    "QuadCode":      "Claude Code",
    "Quadcode":      "Claude Code",
    "quad code":     "Claude Code",
    "quadcode":      "Claude Code",
    "cloud code":    "Claude Code",
    "QUAD code":     "Claude Code",
    "VOD code":      "Claude Code",
    "claw dash p":   "claude -p",
    "Quad.md":       "CLAUDE.md",
    "quad.md":       "CLAUDE.md",
    "Quad MD":       "CLAUDE.md",
    "QuadMD":        "CLAUDE.md",
    "quadMD":        "CLAUDE.md",
    "quadmd":        "CLAUDE.md",
    "CloudMD":       "CLAUDE.md",
    "cloudMD":       "CLAUDE.md",
    ".cloud":        ".claude",
    "Quad's":        "Claude's",
    "quad's":        "Claude's",
    "Quad.":         "Claude.",
    "Quad,":         "Claude,",
    "Quad!":         "Claude!",
    "Quad?":         "Claude?",
    "Quad ":         "Claude ",
    "quad ":         "Claude ",
    "Cloud.":        "Claude.",
    "Cloud,":        "Claude,",
    "Cloud ":        "Claude ",
    "batch tools":   "bash tools",
    "batch commands": "bash commands",
    "safe sessions": "SSH sessions",
    "this fight":    "this slide",
}

ZH_CORRECTIONS = {
    "Skanda":  "SCADA",
    "斯坎达":  "SCADA",
    "斯坎達":  "SCADA",
    "斯堪达":  "SCADA",
    "斯堪達":  "SCADA",
}


# ══════════════════════════════════════════════════════════════════════════════
#  CONFIG
# ══════════════════════════════════════════════════════════════════════════════

OLLAMA_MODEL = "qwen3:14b"
OLLAMA_URL = "http://localhost:11434/api/generate"
BATCH_SIZE = 10

MAX_CHARS_ZH = 20
MAX_CHARS_EN = 80
MAX_DURATION = 6.0

LANG_DISPLAY = {
    "en":    "English",
    "zh":    "Traditional Chinese (繁體中文)",
    "zh-tw": "Traditional Chinese (繁體中文)",
    "zh-cn": "Simplified Chinese (简体中文)",
    "ja":    "Japanese",
}

FILLER_RE = re.compile(
    r'^[\s\.\,\!\?]*(yeah|uh|um|okay|ok|right|so|and|but|the|'
    r'mmm|hmm|ah|oh|er|well)[\s\.\,\!\?]*$',
    re.IGNORECASE
)

SIMPLIFIED_RE = re.compile(
    r'[们这说来时为国长东产动实发对还从应义权优质则练总结种样'
    r'单设联读写认观纸级贵类习务汉语请问题运门没车还问头爱]'
)

SRT_TIMESTAMP_RE = re.compile(
    r'(\d{1,2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2},\d{3})'
)


# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def format_time(s):
    h, rem = divmod(int(s), 3600)
    m, sec = divmod(rem, 60)
    ms = int((s - int(s)) * 1000)
    return f"{h:02}:{m:02}:{sec:02},{ms:03}"


def srt_ts_to_sec(ts: str) -> float:
    """Convert SRT timestamp '00:01:23,456' to seconds."""
    h, m, rest = ts.strip().split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def apply_corrections(text):
    for wrong, right in VIDEO_CORRECTIONS.items():
        text = text.replace(wrong, right)
    return text


def apply_zh_corrections(text):
    for wrong, right in ZH_CORRECTIONS.items():
        text = text.replace(wrong, right)
    return text


def is_hallucination(text, duration, source_lang="en"):
    t = text.strip()
    if FILLER_RE.match(t):
        return True
    if source_lang == "en":
        if len(t.split()) <= 2 and duration < 0.25:
            return True
    else:
        if len(t) <= 2 and duration < 0.25:
            return True
    return False


def clean_llm_output(text):
    text = re.sub(r'</?think>', '', text)
    text = re.sub(r'/think', '', text)
    text = re.sub(r'<[^>]+>', '', text)
    return text.strip()


def is_mostly_simplified(text):
    matches = SIMPLIFIED_RE.findall(text)
    chinese_chars = re.findall(r'[\u4e00-\u9fff]', text)
    if not chinese_chars:
        return False
    return len(matches) / len(chinese_chars) > 0.08


def _noop(*args, **kwargs):
    pass


def split_long_segment(seg, source_lang="en"):
    text = seg.get("text", "").strip()
    start = seg.get("start", 0)
    end = seg.get("end",   0)
    duration = end - start
    words = seg.get("words", [])
    max_c = MAX_CHARS_ZH if source_lang == "zh" else MAX_CHARS_EN

    if len(text) <= max_c and duration <= MAX_DURATION:
        return [seg]

    if words:
        results, cur_words, cur_text = [], [], ""
        sep = "" if source_lang == "zh" else " "

        for w in words:
            w_text = w.get("word", "").strip()
            if not w_text:
                continue
            candidate = (cur_text + sep + w_text).strip()

            if cur_words and len(candidate) > max_c:
                results.append({
                    "start": cur_words[0].get("start", start),
                    "end":   cur_words[-1].get("end",   end),
                    "text":  cur_text,
                })
                cur_words, cur_text = [w], w_text
            else:
                cur_words.append(w)
                cur_text = candidate

        if cur_words:
            results.append({
                "start": cur_words[0].get("start", start),
                "end":   cur_words[-1].get("end",   end),
                "text":  cur_text,
            })
        return results or [seg]

    if not text:
        return [seg]

    results, total = [], len(text)
    for i in range(0, total, max_c):
        chunk = text[i:i + max_c]
        t0 = start + (i / total) * duration
        t1 = start + (min(i + max_c, total) / total) * duration
        results.append({"start": t0, "end": t1, "text": chunk})
    return results or [seg]


# ══════════════════════════════════════════════════════════════════════════════
#  VALIDATE SRT ↔ VIDEO COMPATIBILITY
# ══════════════════════════════════════════════════════════════════════════════

def validate_srt_for_video(video_path: str, srt_path: str):
    """
    驗證 SRT 字幕與影片是否相容。
    Returns (is_valid: bool, error_message: str|None, details: dict)

    details 包含:
      video_duration  — 影片時長（秒）
      srt_end         — SRT 最後結束時間（秒）
      segment_count   — SRT 段落數
    """
    # ── 1. 讀取並解析 SRT ──────────────────────────────────────────────────
    try:
        with open(srt_path, encoding="utf-8", errors="replace") as f:
            srt_content = f.read()
    except Exception as e:
        return False, f"無法讀取字幕檔：{e}", {}

    timestamps = SRT_TIMESTAMP_RE.findall(srt_content)
    if not timestamps:
        return False, "字幕檔格式無效：找不到任何時間戳，請確認是否為標準 SRT 格式。", {}

    segment_count = len(timestamps)
    srt_end_sec = srt_ts_to_sec(timestamps[-1][1])

    # ── 2. ffprobe 取影片時長 ──────────────────────────────────────────────
    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "quiet",
                "-print_format", "json",
                "-show_format", "-show_streams",
                str(video_path),
            ],
            capture_output=True, text=True, timeout=30,
        )
        data = json.loads(probe.stdout)
    except subprocess.TimeoutExpired:
        return False, "ffprobe 逾時，無法讀取影片資訊。", {}
    except Exception as e:
        return False, f"無法執行 ffprobe：{e}（請確認 ffmpeg 已安裝並在 PATH 中）", {}

    # 優先使用 video stream duration，其次 format duration
    video_duration = 0.0
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video":
            try:
                video_duration = float(stream["duration"])
            except (KeyError, ValueError):
                pass
            break

    if video_duration == 0.0:
        try:
            video_duration = float(data.get("format", {}).get("duration", 0))
        except (ValueError, TypeError):
            pass

    if video_duration == 0.0:
        return False, "無法偵測影片時長，請確認影片檔案是否完整且格式正確。", {}

    # ── 3. 時間吻合性檢查（允許 2 秒誤差）────────────────────────────────
    details = {
        "video_duration": round(video_duration, 2),
        "srt_end":        round(srt_end_sec,    2),
        "segment_count":  segment_count,
    }

    TOLERANCE = 2.0
    if srt_end_sec > video_duration + TOLERANCE:
        diff = round(srt_end_sec - video_duration, 1)
        return False, (
            f"字幕時間超出影片長度 {diff} 秒。\n"
            f"影片時長：{round(video_duration, 1)}s，"
            f"字幕結束：{round(srt_end_sec, 1)}s\n"
            f"請確認字幕檔是否對應此影片。"
        ), details

    return True, None, details


# ══════════════════════════════════════════════════════════════════════════════
#  STEP 1: TRANSCRIPTION
# ══════════════════════════════════════════════════════════════════════════════

def transcribe_video(video_path, source_lang="en", progress_callback=None):
    cb = progress_callback or _noop
    import whisperx

    cb("transcribing", 5, "載入 WhisperX large-v3 (CUDA int8)...")
    model = whisperx.load_model(
        "large-v3", device="cuda", compute_type="int8", language=source_lang,
    )

    cb("transcribing", 15, "載入音訊...")
    audio = whisperx.load_audio(video_path)

    cb("transcribing", 25, "轉錄中（批次推理）...")
    result = model.transcribe(audio, batch_size=16, language=source_lang)

    cb("transcribing", 70, f"對齊時間戳（共 {len(result['segments'])} 段）...")
    try:
        model_a, metadata = whisperx.load_align_model(
            language_code=source_lang, device="cuda"
        )
        result = whisperx.align(
            result["segments"], model_a, metadata, audio,
            device="cuda", return_char_alignments=False,
        )
        cb("transcribing", 95, "對齊完成（CUDA）")
    except Exception:
        try:
            model_a, metadata = whisperx.load_align_model(
                language_code=source_lang, device="cpu"
            )
            result = whisperx.align(
                result["segments"], model_a, metadata, audio,
                device="cpu", return_char_alignments=False,
            )
            cb("transcribing", 95, "對齊完成（CPU fallback）")
        except Exception as e2:
            cb("transcribing", 95, f"對齊跳過：{e2}")

    return result["segments"]


def save_src_srt(segments, path, source_lang="en"):
    kept, skipped, prev_text = [], 0, ""

    expanded = []
    for seg in segments:
        expanded.extend(split_long_segment(seg, source_lang))

    for seg in expanded:
        start = seg.get("start", 0)
        end = seg.get("end",   0)
        duration = end - start
        text = seg.get("text", "").strip()

        if source_lang == "en":
            text = apply_corrections(text)
        elif source_lang == "zh":
            text = to_traditional(text)
            text = apply_zh_corrections(text)

        if not text:
            skipped += 1
            continue
        if is_hallucination(text, duration, source_lang):
            skipped += 1
            continue
        if text == prev_text:
            skipped += 1
            continue

        kept.append((start, end, text))
        prev_text = text

    print(f"      Filtered {skipped} bad segments → kept {len(kept)}")

    with open(path, "w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(kept, 1):
            f.write(
                f"{i}\n{format_time(start)} --> {format_time(end)}\n{text}\n\n")

    return len(kept)


# ══════════════════════════════════════════════════════════════════════════════
#  STEP 1.5: AI CORRECTION (Chinese only)
# ══════════════════════════════════════════════════════════════════════════════

def correct_zh_srt(srt_path, out_path, progress_callback=None):
    """
    用 Ollama 修正中文語音辨識錯誤：
    1. 同音異字（紙→值、機械學習→機器學習、後團→後端...）
    2. 英文詞被切斷的假斷行（合併用 N-M. 格式，時間戳自動取首尾）
    """
    cb = progress_callback or _noop
    cb("correcting", 0, "讀取字幕...")

    with open(srt_path, encoding="utf-8") as f:
        raw_content = f.read().strip()

    blocks = raw_content.split("\n\n")
    parsed = []
    for block in blocks:
        lines = block.split("\n")
        if len(lines) >= 3:
            ts_parts = lines[1].split(" --> ")
            parsed.append({
                "start": ts_parts[0],
                "end":   ts_parts[1] if len(ts_parts) > 1 else ts_parts[0],
                "text":  " ".join(lines[2:]),
            })

    if not parsed:
        return

    total = len(parsed)
    total_calls = (total + BATCH_SIZE - 1) // BATCH_SIZE
    all_results = []

    for i in range(0, total, BATCH_SIZE):
        batch = parsed[i:i + BATCH_SIZE]
        call_num = i // BATCH_SIZE + 1
        percent = int((call_num / total_calls) * 100)

        numbered = "\n".join(
            f"{j+1}. {item['text']}" for j, item in enumerate(batch)
        )

        cb("correcting", percent, f"AI 修正批次 {call_num}/{total_calls}...")

        prompt = (
            "You are correcting Chinese ASR (speech recognition) subtitles. "
            "Fix phonetic errors where similar-sounding characters were misrecognized.\n\n"
            "Common corrections:\n"
            "- 紙 → 值 (when context is about numerical values/data)\n"
            "- 機械學習 → 機器學習 (machine learning)\n"
            "- 後團 → 後端 (backend)\n"
            "- 大成 → 達成 (achieve/simulate)\n"
            "- 官方手 → 官方所 (provided by official)\n\n"
            "STRICT RULES:\n"
            "- Output EXACTLY the same number of lines as input, no more, no less\n"
            "- Do NOT merge lines under any circumstance\n"
            "- Do NOT delete or skip any line\n"
            "- Keep ALL English terms as-is: OPC UA, FastAPI, Docker, PLC, SCADA, "
            "Tailscale, Python, WebSocket, WS, DB, AI, TIA, Gate, Port, SET, "
            "Enable, On, Off, Function Block, SFB, ITO, Grafana\n"
            "- Traditional Chinese ONLY\n"
            "- Only fix obvious phonetic errors, do NOT rewrite content\n"
            "- Output format: '1. text' (single number only, never ranges)\n"
            "- Output ONLY numbered lines, nothing else\n\n"
            "Lines to correct:\n" + numbered
        )

        resp = requests.post(OLLAMA_URL, json={
            "model":   OLLAMA_MODEL,
            "prompt":  prompt,
            "stream":  False,
            "options": {"temperature": 0},
        })
        raw = clean_llm_output(resp.json().get("response", ""))

        entries = []
        for line in raw.split("\n"):
            line = line.strip()
            m = re.match(r'^(\d+)(?:-(\d+))?\.\s+(.+)', line)
            if m:
                start_n = int(m.group(1))
                end_n = int(m.group(2)) if m.group(2) else start_n
                text = to_traditional(m.group(3).strip())
                entries.append((start_n, end_n, text))

        if entries:
            entries.sort(key=lambda x: x[0])
            covered_up_to = 0
            sorted_results = []

            for start_n, end_n, text in entries:
                # 補回 AI 沒處理的 gap（直接用原文）
                for gap_i in range(covered_up_to, start_n - 1):
                    item = batch[gap_i]
                    sorted_results.append((item["start"], item["end"], item["text"]))
                # 加入 AI 修正（含合併）的段落
                s_idx = max(0, start_n - 1)
                e_idx = min(len(batch) - 1, end_n - 1)
                sorted_results.append((
                    batch[s_idx]["start"],
                    batch[e_idx]["end"],
                    text,
                ))
                covered_up_to = end_n

            # 補回 batch 末尾 AI 沒處理的段落
            for gap_i in range(covered_up_to, len(batch)):
                item = batch[gap_i]
                sorted_results.append((item["start"], item["end"], item["text"]))

            all_results.extend(sorted_results)
        else:
            for item in batch:
                all_results.append((item["start"], item["end"], item["text"]))

    with open(out_path, "w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(all_results, 1):
            f.write(f"{i}\n{start} --> {end}\n{text}\n\n")

    cb("correcting", 100, f"修正完成，共 {len(all_results)} 段")


# ══════════════════════════════════════════════════════════════════════════════
#  STEP 2: TRANSLATION
# ══════════════════════════════════════════════════════════════════════════════

def _build_translate_prompt(numbered_text, source_lang, target_lang, strict=False):
    target_name = LANG_DISPLAY.get(target_lang, target_lang)
    strictness = (
        f"CRITICAL: Output MUST be in {target_name} ONLY. "
        if strict else f"Use {target_name} only. "
    )
    proper_nouns = (
        "- Keep proper nouns as-is: Claude Code, MCP, GitHub, API, SDK, "
        "Puppeteer, CLAUDE.md, Anthropic, etc.\n"
        if source_lang == "en" else ""
    )
    trad_note = (
        "- Simplified Chinese (简体字) is strictly forbidden.\n"
        if target_lang in ("zh", "zh-tw") else ""
    )
    return (
        f"{strictness}"
        f"Translate each numbered subtitle line to {target_name}.\n"
        "Rules:\n"
        "- Output ONLY numbered translations in the same format\n"
        "- No notes, no explanations, no original text in output\n"
        + proper_nouns + trad_note +
        "- Format exactly: 1. 翻譯文字\n\n"
        "Lines to translate:\n" + numbered_text
    )


def _call_translate(numbered_text, source_lang, target_lang, strict=False):
    prompt = _build_translate_prompt(
        numbered_text, source_lang, target_lang, strict)
    resp = requests.post(OLLAMA_URL, json={
        "model":   OLLAMA_MODEL,
        "prompt":  prompt,
        "stream":  False,
        "options": {"temperature": 0},
    })
    raw = clean_llm_output(resp.json().get("response", ""))

    result = {}
    for line in raw.split("\n"):
        line = line.strip()
        m = re.match(r'^(\d+)\.\s+(.+)', line)
        if m:
            result[int(m.group(1))] = m.group(2).strip()
    return result


def translate_srt(src_path, out_path, source_lang="en", target_lang="zh-tw",
                  progress_callback=None):
    cb = progress_callback or _noop

    with open(src_path, encoding="utf-8") as f:
        blocks = f.read().strip().split("\n\n")

    parsed = []
    for block in blocks:
        lines = block.split("\n")
        if len(lines) >= 3:
            parsed.append({
                "idx":       lines[0],
                "timestamp": lines[1],
                "en":        " ".join(lines[2:]),
            })

    total = len(parsed)
    total_calls = (total + BATCH_SIZE - 1) // BATCH_SIZE
    results = []
    need_trad = target_lang in ("zh", "zh-tw")

    for i in range(0, total, BATCH_SIZE):
        batch = parsed[i:i + BATCH_SIZE]
        call_num = i // BATCH_SIZE + 1
        percent = int((call_num / total_calls) * 100)
        numbered = "\n".join(
            f"{j+1}. {item['en']}" for j, item in enumerate(batch))

        cb("translating", percent, f"翻譯批次 {call_num}/{total_calls}...")
        zh_map = _call_translate(numbered, source_lang, target_lang)

        combined = " ".join(zh_map.values())
        if len(zh_map) < len(batch) or (need_trad and is_mostly_simplified(combined)):
            cb("translating", percent, f"批次 {call_num} 重試（嚴格模式）...")
            zh_map2 = _call_translate(
                numbered, source_lang, target_lang, strict=True)
            zh_map.update(
                {k: v for k, v in zh_map2.items() if k not in zh_map})

        for j, item in enumerate(batch):
            zh = zh_map.get(j + 1, item["en"])
            if need_trad:
                zh = to_traditional(zh)
            results.append(f"{item['idx']}\n{item['timestamp']}\n{zh}")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(results))


# ══════════════════════════════════════════════════════════════════════════════
#  STEP 3: NOTES
# ══════════════════════════════════════════════════════════════════════════════

def generate_notes(src_path, notes_path, source_lang="en", progress_callback=None):
    cb = progress_callback or _noop
    cb("notes", 10, "整理逐字稿...")

    with open(src_path, encoding="utf-8") as f:
        content = f.read()

    lines = [
        l.strip() for l in content.split("\n")
        if l.strip() and not l.strip().isdigit() and "-->" not in l
    ]
    transcript = " ".join(lines)

    prompt = (
        "You are a professional content organizer. "
        "Organize the following lecture transcript into Traditional Chinese (繁體中文) notes. "
        "Never use Simplified Chinese.\n\n"
        "Format:\n## [Topic in Traditional Chinese]\n- key point\n\n"
        "End with:\n## 核心摘要\n3-5 sentence summary in Traditional Chinese.\n\n"
        f"Transcript:\n{transcript[:10000]}"
    )

    cb("notes", 30, "生成筆記（Ollama）...")
    resp = requests.post(OLLAMA_URL, json={
        "model":   OLLAMA_MODEL,
        "prompt":  prompt,
        "stream":  False,
        "options": {"temperature": 0},
    })
    notes = to_traditional(clean_llm_output(resp.json().get("response", "")))

    with open(notes_path, "w", encoding="utf-8") as f:
        f.write(notes)

    cb("notes", 100, "筆記完成")


# ══════════════════════════════════════════════════════════════════════════════
#  STEP 4: BURN SUBTITLES (ffmpeg)
# ══════════════════════════════════════════════════════════════════════════════

def burn_subtitles(video_path, srt_path, output_path):
    video_path = Path(video_path)
    srt_path = Path(srt_path)
    output_path = Path(output_path)

    cwd = video_path.parent

    style = (
        "FontName=Microsoft JhengHei,"
        "FontSize=20,Bold=0,"
        "PrimaryColour=&H00FFFFFF,"
        "OutlineColour=&H00000000,"
        "Outline=2,Shadow=1,"
        "MarginV=35,Alignment=2"
    )

    cmd = [
        "ffmpeg", "-y",
        "-hwaccel", "cuda",
        "-i", video_path.name,
        "-vf", f"subtitles={srt_path.name}:force_style='{style}'",
        "-c:v", "h264_nvenc",
        "-preset", "p4",
        "-c:a", "copy",
        output_path.name,
    ]

    result = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)

    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg 失敗:\n{result.stderr[-2000:]}")
