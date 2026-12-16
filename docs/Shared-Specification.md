# Design Claude ｜ Shared Specification v1.2

INFO 7375 System Design · 組員與各自的 AI 共用。本文件是跨服務規格的唯一來源。已按 Isaac 確認的方向整理，待隊友核對。標示「建議」的細節可在首次串接前調整。下列目標尚未實測。

v1.1（2026-12-16）以 v1 為底，回應 Person A 的對照筆記（docs/spec-sync/person-a-findings-2026-12-15.md）。改了哪些地方見文末 Changelog，還沒定的事見「待辦」段落。

## ① 責任分界

[A 的工作單](Person-A-Conversation.md) 負責簡易 UI、身分對應、對話歸屬、資料庫、歷史選取與串流顯示。[B 的工作單](Person-B-Serving.md) 負責 Gateway、系統提示、模型、額度、排隊、監控、AWS 和壓測。A 選擇這次要傳的內容，B 不保存對話歷史。B 可以保存額度和執行中的請求狀態。雙方只透過 API 串接，不讀對方資料庫或引用對方內部程式碼。

## ② API 與身分

每位測試使用者一把獨立 API Key。建議統一用 HTTP Header `X-API-Key: <個人金鑰>`。A 驗證金鑰，據此決定能讀寫的對話，再把金鑰轉交 B。B 獨立驗證並依對應的使用者計算額度。雙方使用同一份受控對應設定。Key 能證明持有憑證，不能證明呼叫一定經過 A。

v1.1 補充：Header 名稱定為 `X-API-Key`。對話服務呼叫 gateway 時轉交使用者自己的金鑰，不使用整個服務共用的一把金鑰。

v1.1 補充（單一金鑰）：Person A 提議另加一層服務金鑰 `X-Service-Key`，用來證明請求經過 A。這一版不加第二層金鑰，gateway 不檢查也不要求這個 Header。原因：TA 的 Artillery 壓測經 ALB 直接打 gateway，若 gateway 要求服務金鑰，就得把它交給壓測環境，第二層就失去意義。因此「使用者可以拿自己的金鑰繞過 A 直接呼叫 gateway」列為已知限制，雙層設計寫進報告當作未來改進。同一類的已知取捨還有一條（v1.2）：部署時 `OPEN_LOADTEST` 預設開，任何人不帶金鑰也能用 gateway，只受壓測額度限制；demo 只開短時間，測完用 `-c open_loadtest=false` 關掉。

v1.2 補充（免金鑰壓測模式）：gateway 有一個開關 `OPEN_LOADTEST`，是為了讓 TA 能照課堂的方式（Artillery 設定不帶任何金鑰）壓測。開啟時，**沒有帶 X-API-Key 這個 Header** 的請求會以 `open-loadtest` 的身分被接受，額度等於 TA 專用金鑰（`OPEN_LOADTEST_TOKENS_PER_MIN`，預設 53,760）；帶了但是錯的、已撤銷的或空字串的金鑰仍然回 401。本機預設關閉，部署到 AWS 時預設開啟。Body 的 user_id 一樣被忽略。A 不受影響：A 永遠轉交使用者自己的金鑰。

v1.2 補充（金鑰來源）：gateway 的金鑰表可以來自 `API_KEYS_FILE`（檔案路徑，本機用）或 `API_KEYS_JSON`（整份 JSON 文字，AWS 上從 Secrets Manager 注入）。兩個都設時以 `API_KEYS_JSON` 為準；`API_KEYS_JSON` 不是合法 JSON 時 gateway 啟動失敗，訊息會寫出 `API_KEYS_JSON`。對話服務本來就兩種都能讀，所以兩邊用同一份來源。

外部及跨服務傳輸使用 HTTPS，本機回環測試可用 HTTP。金鑰不進 Git、前端原始碼、網址或日誌。展示時手動輸入，切換身分時清空上一人的畫面與暫存。B 負責分發測試設定，展示後撤銷金鑰。

**POST /v1/chat** · JSON。A 不傳 session_id 或 conversation_id。相容舊腳本時可接受 body 的 user_id，但一律忽略它，以金鑰對應的身分為準。

```json
{
  "messages": [
    {"role":"user","content":"我在 Northeastern 讀書。"},
    {"role":"assistant","content":"你讀什麼專業？"},
    {"role":"user","content":"我在哪裡讀書？"}
  ],
  "max_tokens": 256,
  "stream": true
}
```

messages 必填，只接受 user、assistant 和文字 content。max_tokens 預設 256，範圍 1–256。stream 預設 false。

- JSON 回覆包含 text、blocked、output_tokens、thinking_tokens、ttft_ms、total_ms、tokens_per_second。blocked 為 true 時不可當成正常答案。
- SSE 回覆為 text/event-stream。A 拼接 delta.text，只有收到 done 且未發生 error 才存為完整回答。W12 可能在 error 後仍送 done。
- A 即時顯示查詢歷史、整理內容及等待回應。B 可在接單後加送 status 事件表示實際進度（建議擴充）。進度訊息不算首個回答 token。決定是否接單前不要送出 HTTP 200。

## ③ 固定 Token Budget

沿用 W12 初始設定，總 context 8,192，分為 4 個 slots，每個 2,048 tokens。A 的 messages 上限 1,536，B 預留 256 給系統提示與模板、256 給輸出。透過環境設定共用上限，不另開查詢 API。

A 優先保留當前問題，歷史可截斷、摘要或檢索。B 以模型實際 tokenizer 和完整模板做最後檢查。首次整合測試短對話、多輪短訊息及邊界長度，確認模板開銷能否放入預留量。若不足，雙方一起調整。不可默默截掉當前問題。

v1.1 補充：1,536 等實測再談，模板開銷由校正測試量出。在那之前 gateway 只檢查 messages 是否在 1,536 以內；若 llama-server 自己因模板過長拒絕，目前回 502 upstream，不回 context_overflow。

## ④ 錯誤與重試

在串流前統一回 JSON，例如 `{"error":"context_overflow"}`。只有歷史可縮減的 context_overflow 能自動重試一次。v1.1 起下表為定案，gateway 的行為以此為準。

| 情境 | B 的回應 | A 的動作 |
|---|---|---|
| 缺少、無效或已撤銷的 Key | 401 invalid_api_key（`OPEN_LOADTEST` 開啟時，「完全沒帶 Header」改為放行；帶錯、已撤銷、空字串仍 401） | A 入口也驗證，提示重新輸入 |
| 超過容量（max_tokens 超出 1–256 或 messages 超過 1,536） | 400 context_overflow | 縮減歷史重送一次，單題超限則提示縮短 |
| 安全攔截 | 輸入被攔：400 `{"error":"blocked","reason":...}`（沿用老師格式）；輸出被攔：200 且 `blocked: true` | 提示攔截，不自動重送 |
| 個人額度用完 | 429 rate_limited | 提示稍後再試 |
| 佇列滿或等 slot 超過 500 ms | 503 overloaded（只用於這兩種情況） | 立即告知忙碌 |
| 生成前逾時 | 504 timeout：只用於非串流請求、在第一個 token 前上游逾時 | 提示逾時，由使用者決定是否重送 |
| 串流在第一個 token 前逾時 | SSE `{"type":"error","error":"timeout"}`，之後仍送 done；串流不會收到 HTTP 504 | 同上，標記未完成 |
| 上游失敗 | 502 upstream：上游連不上、連線被重置、上游回 5xx（上游回 4xx 也算這類），body `{"error":"upstream","detail":...}`；串流中為 SSE `{"type":"error","error":"upstream","status":502}` | 保留可顯示片段並標記未完成，不當成 context_overflow 重試 |
| 使用者停止 | 取消上游工作並確認資源釋放 | 停止接收，標記未完成 |

串流開始後 HTTP 狀態已固定。若 A 已開始向 UI 串流，B 的 HTTP 錯誤也由 A 轉成串流錯誤。未完成的內容不自動加入下一輪歷史。

## ⑤ 效能與過載保護

| 指標 | 第一版目標 |
|---|---|
| UI 首次反應 | 100 ms 內顯示實際狀態 |
| 正常負載下端到端 TTFT p95 | 簡單問題 ≤ 1 秒，複雜問題 ≤ 3 秒 |
| 正常負載成功率 | ≥ 95%，以正常完整回答數除以發送總數 |
| 推論與排隊 | 4 個 slots，等候上限 500 ms，建議最多另排 4 筆 |
| 過載拒絕 | 佇列已滿立即回 503，否則最多等 500 ms。目標 1 秒內通知使用者 |

503 只代表佇列滿或等 slot 超過 500 ms（很忙），不代表上游壞掉；上游壞掉是 502 upstream，生成前逾時是 504 timeout。

雙方先固定簡單與複雜題庫。A 從送出到畫面首次出現回答文字計時，B 另記 Gateway TTFT、吞吐量、忙碌及排隊數。超載時分列完成（200）、429、503、504 timeout 和 502 upstream，確認流量回落後恢復接單。避免用拒絕全部請求換取低延遲。

## ⑥ 整合與部署

共用 Monorepo，A、B 各用自己的 Feature Branch 和 PR。各自維護依賴、Dockerfile 與測試。Docker Compose、CDK 和本規格共用，跨服務改動由雙方確認。先在本機完成串接，再部署 AWS。

1. A 使用假 Gateway，B 使用固定 messages。首次串接先測 JSON、SSE、取消及錯誤。用兩把 Key 交叉測試，確認乙無法取得甲的對話，修改 body 的 user_id 也不會改變額度歸屬。
2. A 準備長對話，驗證縮減內容後仍能正確追問。B 測試超限、快速拒絕、取消及恢復。共同記錄正常與過載數據。
3. B 保留 ALB 的 /v1/chat。W12 兩份 Artillery YAML 和 measure_throughput.py 原本只填 user_id。改由執行環境注入測試 Key：壓測金鑰由 scripts/make_artillery_keys.py 產生 load-test/keys.csv，每個請求把金鑰放在 X-API-Key 標頭（不放網址或 body）。
   壓測時傳 Header 的方式仍要和 TA 確認（待辦）。分開測個人額度與整體容量，避免單一 Key 提早觸發 429 使壓測無法達到滿載。
4. B 依 W12 多次部署測速取平均，發表前重測並交付兩組 duration、arrivalCount、平均 arrivalRate。A 展示對話隔離與進度。結束後 B 清理雲端資源並核對 stack 外的 S3 bucket。

**首次串接前待核對**：

- Header 名稱：已定，X-API-Key
- 每人額度與重置週期：已定，每把 key 每分鐘額度（壓測 key 額度另外調高）
- 佇列長度：已定，4 個 slots 之外另排 4 筆
- 固定題庫：待辦
- AWS 預算：待辦
- 整合日期：待辦
- TA 測試方式：待辦

## Changelog

以專案裡的 docs/Shared-Specification.md 為準，_brief 原版僅供歷史參考。

v1.2（2026-12-16，Person B）：

- ② 新增免金鑰壓測模式 `OPEN_LOADTEST`（只放行完全沒帶 X-API-Key 的請求，本機預設關、AWS 預設開）；說明 gateway 的金鑰表可來自 `API_KEYS_JSON`，兩者都設時 JSON 為準。
- ④ 401 那一列補上免金鑰模式的例外。其他段落沒動，A 不用改程式。

v1.1（2026-12-16，Person B）：

- ② 原規則不變；Header 定為 X-API-Key；說明不加第二層金鑰（X-Service-Key），原因是 TA 經 ALB 直接打 gateway，列為已知限制。
- ③ 數字沒動；補一行「1,536 等實測再談，模板開銷由校正測試量出」。
- ④ 錯誤表定案：補上 blocked 的老師格式、504 timeout 只用於非串流生成前逾時、串流改送 SSE timeout 事件、新增 502 upstream、503 overloaded 只代表很忙。
- ⑤ 數字沒動；寫明 503 不代表上游壞掉，超載時分列加上 504 timeout 和 502 upstream。
- ⑥ 第 3 點改成 make_artillery_keys.py 產生 keys.csv、走 X-API-Key 標頭；待核對清單標出已定與待辦。

## 待辦

- 已解決（v1.2）：AWS 上 gateway 和對話服務都讀同一個 Secrets Manager secret（API_KEYS_JSON）。
- conversation 和 RDS 的 CDK、服務之間 HTTPS 留到 AWS 會議再決定。
- 校正測試拿到 llama-server 真實 400 body 後，才加模板過長的 body 比對（屆時再決定是否改回 context_overflow）。
