# CatalyFlow

用十種高階積木拼出多 agent 流程，自動編譯成 Langflow 流程並在本機執行的平台。模型全部走本機 Ollama，不需要任何雲端 API 金鑰。

## 要解決的痛點

| 痛點 | CatalyFlow 的做法 | 狀態 |
|---|---|---|
| Langflow 有數百個元件，一個 agent 要接提示詞、模型、工具好幾個元件，流程一複雜就難讀 | 約十種高階積木，每塊自動展開成一組 Langflow 元件；文件處理範本 9 塊積木，在 Langflow 是 16 個元件 | ✓ 第一階段 |
| Langflow、Ollama、模型、資料庫要分開安裝，架起來要半天 | `./catalyflow up` 一行指令：檢查 Docker 與 Ollama、下載缺少的模型、啟動服務、匯入範本 | ✓ 第一階段 |
| 流程只會在有人按下執行時才跑 | 排程執行，失敗自動重試，重試失敗發通知 | 規劃中 |
| AI 結果只能全自動（有風險）或全人工（沒效率） | 信心低於門檻才暫停送人審，其餘自動放行 | 規劃中 |
| 改了提示詞，不知道變好還是變壞 | 同一份測試集跑新舊版本並排比較，退步就不上線 | 規劃中 |
| 每個流程要自己加防護，漏一個就外洩 | 所有執行統一經過安全閘道（提示注入檢查、個資遮罩） | 規劃中 |

## 實測數字

測試環境：MacBook Pro（Apple M3 Pro、18 GB 記憶體）、macOS 26.7、Docker 29.4、Ollama 0.40.1（在 Mac 上原生執行，使用 GPU）。

**從乾淨狀態到第一次成功執行文件處理範本：57 秒**（映像檔已建置、Ollama 模型已下載）

| 階段 | 耗時 |
|---|---|
| `./catalyflow up`：檢查環境、啟動服務、建立資料庫、匯入範本，到 API 就緒 | 9 秒 |
| 上傳一份 PDF 合約，文件處理範本執行完成（含文件解析模型第一次下載，約 530 MB） | 48 秒 |

這個數字的前提是容器映像檔已經建置好、Ollama 模型已經下載。第一次建置映像檔（沒有任何快取）另外需要：後端 72 秒、主控台 14 秒（下載速度會影響）；模型下載時間取決於網路速度（`breeze2:8b`、`qwen3:4b-instruct`、`bge-m3`）。

**積木數與 Langflow 元件數**（由「匯出到 Langflow」產生的流程檔實際計算，不含 CatalyFlow 自動加入的分段接手節點）

| 範本 | CatalyFlow 積木 | Langflow 元件 | Langflow 連線 | Langflow 流程檔 |
|---|---|---|---|---|
| 文件處理 | 9 | 16 | 17 | 2（文件解析後自動切段） |
| 研究助理 | 5 | 9 | 9 | 1 |

## 架構

```
┌ 主控台（React + React Flow）──────────────────────────┐
│ 首頁 ｜ 流程列表 ｜ 畫布編輯器 ｜ 執行紀錄與批次 ｜ 知識庫     │
└──────────────┬──────────────────────────────────────┘
               │ REST ＋ SSE（即時進度）
┌ API 服務（FastAPI）───────────────────────────────────┐
│ 流程與版本 ｜ 驗證 ｜ 編譯器（積木 → Langflow 1.9.1 流程）    │
│ 執行與批次 ｜ 知識庫上傳 ｜ 內建範本                         │
└───────┬──────────────────────────┬──────────────────┘
        │ 任務佇列（Redis／arq）       │
┌ Worker ────────────────────┐   PostgreSQL ＋ pgvector
│ 以 lfx 逐段執行編譯後的流程     │   （流程、版本、執行、步驟、
│ 每塊積木的開始／完成 → Redis    │     知識庫向量）
└───────┬────────────────────┘
        │
   Ollama（本機，Mac 上原生執行以使用 GPU）
```

- **編譯器**：每塊積木展開成一組 Langflow 元件（例如 Agent 積木 = Agent ＋ Ollama 模型元件），節點命名為 `積木ID__元件`，執行時再把每個節點的事件彙整回積木層級。
- **分段**：文件解析之後自動切段，前一段的全文原封不動交給下一段，不會被截斷；匯出到 Langflow 時每段是一個流程檔。
- **版本**：每次儲存都產生新版本；執行綁定開始時的版本，跑到一半修改流程不影響正在跑的執行。
- **即時進度**：worker 把 lfx 的節點事件轉成積木的「執行中／完成／失敗／未經過」，經 Redis 推到主控台；連線中斷時自動改用輪詢，漏掉結束事件時 API 會查資料庫補送。
- **不需要常駐 Langflow 伺服器**：完整的 Langflow 只在你選擇「匯出到 Langflow」繼續編輯時才需要。

## 積木

| 積木 | 用途 | 第一階段 |
|---|---|---|
| 輸入 | 流程起點，接收文字或上傳檔案（PDF、Word、PowerPoint、Excel、Markdown、文字、圖片） | ✓ |
| 文件解析 | 用 docling 把文件轉成文字，可開啟 OCR | ✓ |
| Agent | 有角色與指示的 agent，模型從本機 Ollama 選，可接工具 | ✓ |
| 工具 | 給 Agent 使用：計算機、讀取網頁 | ✓ |
| 知識庫 | 從上傳到知識庫的文件檢索相關段落（向量模型 `bge-m3`） | ✓ |
| 條件分支 | 依「包含關鍵字」「完全相符」「正規表示式」或「由模型判斷」走不同路線 | ✓ |
| 輸出 | 流程結果 | ✓ |
| 人工審核 | 低信心結果暫停等人 | 規劃中 |
| 安全檢查 | 在流程中間額外加一道提示注入或個資檢查 | 規劃中 |
| 排程觸發 | 依時間自動啟動 | 規劃中 |

畫布會即時檢查連線型別（文件、文字、工具），不相容的連線接不上去並說明原因；儲存時後端再驗證一次，問題直接標在對應的積木上。

## 部署

需要：Docker Desktop、Ollama（[下載](https://ollama.com/download)，安裝後保持執行）。

```bash
git clone <這個 repo>
cd CatalyFlow
./catalyflow up
```

看到 `CatalyFlow 已啟動：http://localhost:3800` 就可以打開主控台。第一次會建置映像檔、下載缺少的模型與文件解析模型，需要較久。

| 指令 | 作用 |
|---|---|
| `./catalyflow up` | 檢查 Docker 與 Ollama、下載缺少的模型、建置並啟動所有服務 |
| `./catalyflow down` | 停止所有服務，資料保留 |
| `./catalyflow status` | 各服務狀態，以及 Ollama 是否連得上、模型是否齊全 |
| `./catalyflow logs [服務]` | 查看紀錄，例如 `./catalyflow logs worker` |

- Ollama 不放在容器裡：在 Mac 上原生執行才能用 GPU，容器透過 `host.docker.internal` 連線。Ollama 在別的位址時，設定 `OLLAMA_URL`（給部署指令）與 `CATALYFLOW_OLLAMA_URL`（給容器）。
- 上傳的文件、知識庫檔案與文件解析模型存在 `./data`，資料庫在 Docker volume，`down` 之後再 `up` 都還在。

## 開發

```bash
docker compose up -d db redis     # Postgres 54329、Redis 63799
```

```bash
cd backend
uv sync && uv run alembic upgrade head
uv run uvicorn catalyflow.api.app:create_app --factory --port 3801   # API
uv run arq catalyflow.worker.WorkerSettings                          # worker（另開一個終端機）
```

```bash
cd frontend
npm install && npm run dev        # http://localhost:3800，/api 會轉到 3801
```

測試：

```bash
cd backend && uv run ruff check . && uv run mypy catalyflow && uv run pytest
cd frontend && npx vitest run && npx tsc --noEmit
```

需要模型的測試標記為 `ollama`，Ollama 沒開時自動略過。

## 目前限制

- 排程、人工審核、版本比較與安全閘道屬於第二階段，對應的積木已出現在畫布上但還不能使用。
- 畫布上的接線目前只能用滑鼠拖拉；其他操作（新增、選取、設定、刪除積木）可以用鍵盤完成。
- 文件解析在容器內以 CPU 執行，一份幾頁的 PDF 約需 10 到 30 秒；後端映像檔約 3.2 GB。
- 上傳的原始檔會保留在 `./data`，目前沒有自動清除的期限；主控台還沒有「重新執行」按鈕，要重跑請重新送出檔案。
- 送進任務佇列前若 Redis 中斷，該筆執行或文件會直接標為失敗並提示重新執行；但若 API 恰好在寫入資料庫與送進佇列之間當掉，該筆會停在「排隊中」。
- 模型只支援本機 Ollama。

## 授權

MIT
