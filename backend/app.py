# -*- coding: utf-8 -*-
"""
Subtitle App — Flask Backend
Run: python app.py
"""

import json
import queue
import shutil
import re
import threading
import uuid
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_file, send_from_directory, stream_with_context
from flask_cors import CORS
from werkzeug.utils import secure_filename

import pipeline

# ══════════════════════════════════════════════════════════════════════════════
#  INIT
# ══════════════════════════════════════════════════════════════════════════════

BASE_DIR = Path(__file__).parent.parent
UPLOAD_DIR = BASE_DIR / "uploads"
FRONTEND_DIST = BASE_DIR / "frontend" / "dist"
UPLOAD_DIR.mkdir(exist_ok=True)

app = Flask(__name__,
            static_folder=str(
                FRONTEND_DIST) if FRONTEND_DIST.exists() else None,
            static_url_path='')
CORS(app)

ALLOWED_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}

# in-memory job store  {job_id: job_dict}
jobs: dict = {}


# ══════════════════════════════════════════════════════════════════════════════
#  JOB HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def new_job(video_filename: str, source_lang: str, target_lang: str) -> dict:
    return {
        "status":      "pending",   # pending | processing | done | burning | burn_done | error
        "step":        "",
        "percent":     0,
        "message":     "",
        "source_lang": source_lang,
        "target_lang": target_lang,
        "files":       {"video": video_filename},
        "error":       None,
        "sse_queue":   queue.Queue(),  # for SSE stream (transcribe+translate+notes)
    }


def push(job_id: str, step: str, percent: int, message: str,
         done: bool = False, error: str = None):
    """Update job state AND enqueue SSE event."""
    j = jobs[job_id]
    j["step"] = step
    j["percent"] = percent
    j["message"] = message
    if error:
        j["status"] = "error"
        j["error"] = error
    elif done:
        j["status"] = "done"
    else:
        j["status"] = "processing"

    event = {
        "step":    step,
        "percent": percent,
        "message": message,
        "done":    done,
        "error":   error,
    }
    j["sse_queue"].put(event)


def update(job_id: str, **kwargs):
    """Update job state dict directly (used for burn, no SSE needed)."""
    jobs[job_id].update(kwargs)


# ══════════════════════════════════════════════════════════════════════════════
#  PIPELINE THREAD
# ══════════════════════════════════════════════════════════════════════════════

def run_pipeline(job_id: str):
    j = jobs[job_id]
    job_dir = UPLOAD_DIR / job_id
    src = j["source_lang"]
    tgt = j["target_lang"]
    is_zh = (src == "zh")

    video_path = str(job_dir / j["files"]["video"])
    stem = Path(j["files"]["video"]).stem
    src_srt_path = str(job_dir / f"{stem}_{src}.srt")
    trans_srt_path = str(job_dir / f"{stem}_{tgt}.srt")
    notes_path = str(job_dir / f"{stem}_notes.md")

    try:
        # ── Step 1: Transcribe ──────────────────────────────────────────────
        # 中文多一個修正步驟，百分比分配不同
        pct_t_end = 35 if is_zh else 40

        def cb_transcribe(step, pct, msg):
            push(job_id, "transcribing", int(pct * pct_t_end / 100), msg)

        push(job_id, "transcribing", 0, "開始轉錄...")
        segments = pipeline.transcribe_video(video_path, src, cb_transcribe)
        count = pipeline.save_src_srt(segments, src_srt_path, src)
        j["files"]["src_srt"] = f"{stem}_{src}.srt"
        push(job_id, "transcribing", pct_t_end, f"轉錄完成，共 {count} 段")

        # ── Step 2: AI 修正（僅中文）───────────────────────────────────────
        if is_zh:
            def cb_correct(step, pct, msg):
                push(job_id, "correcting", 35 + int(pct * 0.20), msg)

            push(job_id, "correcting", 35, "AI 修正語音辨識錯字...")
            pipeline.correct_zh_srt(src_srt_path, src_srt_path, cb_correct)
            push(job_id, "correcting", 55, "修正完成")

        # ── Step 3: Translate ───────────────────────────────────────────────
        pct_tr_start = 55 if is_zh else 40

        def cb_translate(step, pct, msg):
            push(job_id, "translating", pct_tr_start + int(pct * 0.25), msg)

        push(job_id, "translating", pct_tr_start, "開始翻譯...")
        pipeline.translate_srt(
            src_srt_path, trans_srt_path, src, tgt, cb_translate)
        j["files"]["translated_srt"] = f"{stem}_{tgt}.srt"
        push(job_id, "translating", 80, "翻譯完成")

        # ── Step 4: Notes ───────────────────────────────────────────────────
        def cb_notes(step, pct, msg):
            push(job_id, "notes", 80 + int(pct * 0.20), msg)

        push(job_id, "notes", 80, "生成筆記...")
        pipeline.generate_notes(src_srt_path, notes_path, src, cb_notes)
        j["files"]["notes"] = f"{stem}_notes.md"
        push(job_id, "notes", 100, "全部完成！", done=True)

    except Exception as e:
        push(job_id, "error", 0, str(e), done=True, error=str(e))


# ══════════════════════════════════════════════════════════════════════════════
#  BURN THREAD (no SSE — frontend polls /api/status)
# ══════════════════════════════════════════════════════════════════════════════

def run_burn(job_id: str, srt_type: str):
    j = jobs[job_id]
    job_dir = UPLOAD_DIR / job_id
    stem = Path(j["files"]["video"]).stem

    key = "src_srt" if srt_type == "src" else "translated_srt"
    srt_file = j["files"].get(key)
    out_name = f"{stem}_final.mp4"

    update(job_id, status="burning", step="burning", percent=0,
           message="燒錄字幕中，請稍候...")
    try:
        pipeline.burn_subtitles(
            str(job_dir / j["files"]["video"]),
            str(job_dir / srt_file),
            str(job_dir / out_name),
        )
        j["files"]["final_video"] = out_name
        update(job_id, status="burn_done", step="burn_done", percent=100,
               message="燒錄完成！")
    except Exception as e:
        update(job_id, status="error", step="burn", percent=0,
               message=str(e), error=str(e))


# ══════════════════════════════════════════════════════════════════════════════
#  ENDPOINTS
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/upload", methods=["POST"])
def upload():
    if "video" not in request.files:
        return jsonify({"error": "缺少 video 欄位"}), 400

    file = request.files["video"]
    if not file.filename:
        return jsonify({"error": "檔名為空"}), 400

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({"error": f"不支援的格式：{ext}"}), 400

    job_id = str(uuid.uuid4())
    job_dir = UPLOAD_DIR / job_id
    job_dir.mkdir(parents=True)

    # Remove unsafe chars but keep extension
    safe_name = secure_filename(file.filename)
    # secure_filename strips non-ASCII; fallback if empty
    if not safe_name or safe_name == ext:
        safe_name = f"video{ext}"
    file.save(str(job_dir / safe_name))

    source_lang = request.form.get("source_lang", "en")
    target_lang = request.form.get("target_lang", "zh-tw")

    jobs[job_id] = new_job(safe_name, source_lang, target_lang)
    return jsonify({"job_id": job_id, "filename": safe_name})


@app.route("/api/process/<job_id>", methods=["POST"])
def process(job_id):
    if job_id not in jobs:
        return jsonify({"error": "找不到 job"}), 404

    body = request.json or {}
    jobs[job_id]["source_lang"] = body.get(
        "source_lang", jobs[job_id]["source_lang"])
    jobs[job_id]["target_lang"] = body.get(
        "target_lang", jobs[job_id]["target_lang"])

    t = threading.Thread(target=run_pipeline, args=(job_id,), daemon=True)
    t.start()
    return jsonify({"ok": True})


@app.route("/api/progress/<job_id>")
def progress(job_id):
    """SSE stream for transcription + translation + notes steps."""
    if job_id not in jobs:
        return jsonify({"error": "找不到 job"}), 404

    @stream_with_context
    def generate():
        q = jobs[job_id]["sse_queue"]
        while True:
            try:
                event = q.get(timeout=30)
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                if event.get("done"):
                    break
            except queue.Empty:
                # heartbeat — keeps connection alive
                yield "data: {\"heartbeat\": true}\n\n"

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control":     "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.route("/api/status/<job_id>")
def status(job_id):
    """Job status snapshot — used for polling during burn."""
    if job_id not in jobs:
        return jsonify({"error": "找不到 job"}), 404

    j = jobs[job_id]
    return jsonify({
        "status":  j["status"],
        "step":    j["step"],
        "percent": j["percent"],
        "message": j["message"],
        "error":   j.get("error"),
        "files":   {k: v for k, v in j["files"].items() if k != "sse_queue"},
    })


@app.route("/api/subtitle/<job_id>/<srt_type>")
def get_subtitle(job_id, srt_type):
    """Return SRT text. srt_type: 'src' | 'translated'"""
    if job_id not in jobs:
        return jsonify({"error": "找不到 job"}), 404

    key = "src_srt" if srt_type == "src" else "translated_srt"
    fname = jobs[job_id]["files"].get(key)
    if not fname:
        return jsonify({"error": "字幕尚未生成"}), 404

    path = UPLOAD_DIR / job_id / fname
    return path.read_text(encoding="utf-8"), 200, {"Content-Type": "text/plain; charset=utf-8"}


@app.route("/api/subtitle/<job_id>/<srt_type>", methods=["PUT"])
def update_subtitle(job_id, srt_type):
    """Save edited SRT text."""
    if job_id not in jobs:
        return jsonify({"error": "找不到 job"}), 404

    key = "src_srt" if srt_type == "src" else "translated_srt"
    fname = jobs[job_id]["files"].get(key)
    if not fname:
        return jsonify({"error": "字幕尚未生成"}), 404

    path = UPLOAD_DIR / job_id / fname
    path.write_text(request.get_data(as_text=True), encoding="utf-8")
    return jsonify({"ok": True})


@app.route("/api/burn/<job_id>", methods=["POST"])
def burn(job_id):
    """Trigger ffmpeg subtitle burn. srt_type: 'src' | 'translated'"""
    if job_id not in jobs:
        return jsonify({"error": "找不到 job"}), 404

    body = request.json or {}
    srt_type = body.get("srt_type", "translated")

    key = "src_srt" if srt_type == "src" else "translated_srt"
    if not jobs[job_id]["files"].get(key):
        return jsonify({"error": "字幕尚未生成"}), 400

    t = threading.Thread(target=run_burn, args=(job_id, srt_type), daemon=True)
    t.start()
    return jsonify({"ok": True})


@app.route("/api/download/<job_id>/<file_type>")
def download(job_id, file_type):
    """Download file. file_type: 'src_srt' | 'translated_srt' | 'notes' | 'final_video'"""
    if job_id not in jobs:
        return jsonify({"error": "找不到 job"}), 404

    fname = jobs[job_id]["files"].get(file_type)
    if not fname:
        return jsonify({"error": "檔案尚未生成"}), 404

    path = UPLOAD_DIR / job_id / fname
    if not path.exists():
        return jsonify({"error": "檔案不存在"}), 404

    return send_file(str(path), as_attachment=True, download_name=fname)


@app.route("/api/upload-merge", methods=["POST"])
def upload_merge():
    """上傳影片 + SRT，驗證相容性，通過後建立 job 準備燒錄。"""
    if "video" not in request.files or "srt" not in request.files:
        return jsonify({"error": "需要 video 和 srt 兩個檔案"}), 400

    video_file = request.files["video"]
    srt_file = request.files["srt"]

    video_ext = Path(video_file.filename).suffix.lower()
    srt_ext = Path(srt_file.filename).suffix.lower()

    if video_ext not in ALLOWED_EXTENSIONS:
        return jsonify({"error": f"不支援的影片格式：{video_ext}"}), 400
    if srt_ext != ".srt":
        return jsonify({"error": "字幕檔必須是 .srt 格式"}), 400

    job_id = str(uuid.uuid4())
    job_dir = UPLOAD_DIR / job_id
    job_dir.mkdir(parents=True)

    safe_video = secure_filename(video_file.filename) or f"video{video_ext}"
    safe_srt = secure_filename(srt_file.filename) or "subtitle.srt"
    if not safe_srt.lower().endswith(".srt"):
        safe_srt += ".srt"

    video_file.save(str(job_dir / safe_video))
    srt_file.save(str(job_dir / safe_srt))

    valid, err_msg, details = pipeline.validate_srt_for_video(
        str(job_dir / safe_video),
        str(job_dir / safe_srt),
    )

    if not valid:
        shutil.rmtree(str(job_dir))   # 驗證失敗時清理暫存檔
        return jsonify({"error": err_msg, "details": details}), 422

    jobs[job_id] = {
        "status":      "merge_ready",
        "step":        "merge_ready",
        "percent":     100,
        "message":     "驗證通過",
        "source_lang": "external",
        "target_lang": "external",
        "files": {
            "video":          safe_video,
            "src_srt":        safe_srt,
            "translated_srt": safe_srt,
        },
        "error":     None,
        "sse_queue": queue.Queue(),
    }

    return jsonify({
        "job_id":        job_id,
        "video_filename": safe_video,
        "srt_filename":   safe_srt,
        **details,
    })


@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve_spa(path):
    if not FRONTEND_DIST.exists():
        return 'Frontend not built. Run: cd frontend && npm run build', 503
    target = FRONTEND_DIST / path
    if path and target.exists():
        return send_from_directory(str(FRONTEND_DIST), path)
    return send_from_directory(str(FRONTEND_DIST), 'index.html')

# ══════════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════


if __name__ == "__main__":
    print("Backend running on http://0.0.0.0:3003")
    app.run(debug=True, threaded=True, host='0.0.0.0', port=3003)
