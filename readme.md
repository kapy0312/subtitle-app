# 🎬 字幕生成器 (Subtitle App)

本地影片自動字幕系統，以 WhisperX + Ollama qwen3:14b 為核心，支援轉錄、翻譯、筆記生成與字幕燒錄，可透過 Tailscale VPN 從遠端筆電操作。

---

## 功能

- **自動生成字幕**：WhisperX large-v3（CUDA int8）轉錄，輸出原文 SRT
- **AI 修正（中文）**：Ollama 修正同音異字（紙→值、機械學習→機器學習等）
- **批次翻譯**：Ollama 10 段/次批次翻譯，自動偵測簡繁並重試
- **繁中筆記**：自動整理逐字稿為結構化 Markdown 筆記
- **字幕燒錄**：ffmpeg h264_nvenc GPU 加速，燒錄原文或譯文字幕至影片
- **直接合併**：上傳現有 SRT + 影片，自動驗證相容性後直接燒錄
- **線上編輯**：瀏覽器內直接編輯 SRT，儲存後再燒錄

---

## 系統架構

```
影片上傳（瀏覽器）
  → Flask :3003（serve React build + REST API）
  → Background Thread
      ├── WhisperX large-v3 CUDA int8 → 原文 SRT
      ├── [中文來源] correct_zh_srt() → Ollama AI 修正錯字
      ├── Ollama qwen3:14b 批次翻譯（10段/次）→ 譯文 SRT
      └── Ollama → 繁中筆記 .md
  → ffmpeg -hwaccel cuda -c:v h264_nvenc → 燒錄字幕影片
  → 下載
```

---

## 環境需求

| 項目 | 規格 |
|------|------|
| OS | Windows 11 |
| Python | 3.13（Anaconda base） |
| GPU | NVIDIA RTX（建議 16GB VRAM，CUDA 13.2+） |
| Ollama | 執行於 `http://localhost:11434`，需預先拉取 `qwen3:14b` |
| ffmpeg | 需在 PATH 中（含 ffprobe） |

---

## 目錄結構

```
subtitle-app/
├── backend/
│   ├── app.py              ← Flask 主程式，所有 API 端點
│   ├── pipeline.py         ← AI 推理核心（WhisperX / Ollama / ffmpeg）
│   └── Requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.jsx         ← React 主元件（狀態機驅動）
│   │   ├── main.jsx
│   │   └── index.css       ← @import "tailwindcss"
│   ├── vite.config.js      ← @tailwindcss/vite plugin + proxy :3003
│   └── package.json
└── uploads/                ← 執行期自動建立，每 job 獨立資料夾
```

---

## 安裝與啟動

### 1. 安裝後端套件

```bash
cd backend
pip install -r Requirements.txt --break-system-packages
```

> WhisperX、PyTorch（cu128）、opencc 需事先安裝，Requirements.txt 僅補充 Flask 相關套件。

### 2. 建置前端

```bash
cd frontend
npm install
npm run build
```

### 3. 啟動伺服器

```bash
cd backend
python app.py
```

瀏覽器開啟 `http://localhost:3003`

### 遠端存取（Tailscale）

筆電透過 `http://<主機Tailscale IP>:3003` 直接連線，無需額外設定。

---

## 使用方式

### 自動生成字幕

1. 選擇「🎤 自動生成字幕」模式
2. 拖曳或選取影片（MP4 / MOV / MKV / AVI / WebM）
3. 選擇影片語言（英文 / 中文）與翻譯目標語言
4. 點擊「開始生成字幕」，等待處理完成
5. 完成後可在瀏覽器內編輯 SRT，下載字幕或筆記，或燒錄字幕至影片

### 直接合併字幕

1. 選擇「🔗 直接合併字幕」模式
2. 分別選取影片與 SRT 字幕檔
3. 點擊「驗證相容性」，系統自動比對時間戳（容差 2 秒）
4. 驗證通過後確認燒錄

---

## API 端點

| 方法 | 路徑 | 說明 |
|------|------|------|
| POST | `/api/upload` | 上傳影片，建立 job |
| POST | `/api/process/<job_id>` | 啟動轉錄→翻譯→筆記流程 |
| GET  | `/api/progress/<job_id>` | SSE 串流進度 |
| GET  | `/api/status/<job_id>` | Job 狀態快照（供燒錄 polling） |
| GET  | `/api/subtitle/<job_id>/<type>` | 取得 SRT 內容（src / translated） |
| PUT  | `/api/subtitle/<job_id>/<type>` | 儲存編輯後的 SRT |
| POST | `/api/burn/<job_id>` | 觸發 ffmpeg 字幕燒錄 |
| GET  | `/api/download/<job_id>/<type>` | 下載檔案 |
| POST | `/api/upload-merge` | 上傳影片 + SRT，驗證相容性 |

---

## Pipeline 參數

```python
MAX_CHARS_ZH = 20   # 中文每段字數上限
MAX_CHARS_EN = 80   # 英文每段字數上限
MAX_DURATION = 6.0  # 每段最長秒數
BATCH_SIZE   = 10   # Ollama 批次大小
OLLAMA_MODEL = "qwen3:14b"
```

---

## 已知限制

- **中文影片跨批次英文詞分割**：WhisperX word-level 切割有時將英文詞切在 batch 邊界（如 "資料庫D" / "ata1"），目前需手動以 SRT 編輯器修正
- **Job 無清理機制**：`uploads/` 資料夾長期運行後需手動清理
- **無身份驗證**：建議僅在 Tailscale 私有網路內使用，勿暴露於公網
- **ffmpeg 需手動安裝**：確保 `ffmpeg` 與 `ffprobe` 均在系統 PATH 中

---

## 技術棧

**後端**：Python · Flask · WhisperX · Ollama · ffmpeg · OpenCC

**前端**：React 19 · Vite 8 · Tailwind CSS v4