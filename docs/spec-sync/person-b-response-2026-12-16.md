# Person B 回覆（2026-12-16）

回覆對象：[person-a-findings-2026-12-15.md](person-a-findings-2026-12-15.md)。
結果已寫進 [docs/Shared-Specification.md](../Shared-Specification.md) v1.1；之後以專案裡這份規格為準，`_brief` 原版僅供歷史參考。

## 逐項回覆

| # | 項目 | 決定 | 負責 | 狀態 |
|---|---|---|---|---|
| 1 | 對話服務呼叫 gateway 用哪把 key | 選 (b)：維持單一金鑰，轉交使用者自己的 X-API-Key；不加 X-Service-Key，列為已知限制寫進規格第②節 | B 改規格與 compose 註解；A 的 README 由 A 自行更新 GATEWAY_API_KEY 說明 | 已寫入規格 |
| 2 | Key 檔格式 | 已確認，A 讀 B 的格式 | — | 已確認 |
| 3 | 對話服務 port | 已確認，8001 | — | 已確認 |
| 4 | conversation README 必留內容 | 已確認 | — | 已確認 |
| 5 | compose 加 conversation 與資料庫 | 同意，四個服務 gateway、inference、conversation、db，共用唯讀 key 檔；同一個 PR 一起改 test_skeleton 的兩個測試 | B（接 compose 的 Feature） | 進行中 |
| 6 | 錯誤表缺 blocked 和 timeout | blocked 沿用老師格式；504 timeout 只用於非串流生成前逾時；串流送 SSE timeout；新增 502 upstream；503 只代表很忙 | B 改規格第④節，gateway 行為由後續 Feature 對齊 | 已寫入規格 |
| 7 | token 估算公式不同 | 已確認，相容不用改 | — | 已確認 |
| 8 | CDK 加 conversation 和 RDS | 留到 AWS 會議；A 傾向自己寫 A 那一段，B 整合 | A 與 B（AWS 會議） | 待辦 |
| 9 | 服務之間 HTTPS | 留到 AWS 會議；本機和 VPC 內先用 HTTP，報告說明取捨 | A 與 B（AWS 會議） | 待辦 |
| 10 | 安全關閉時模型洩漏系統提示 | 已確認，收作 break 示範素材 | — | 已確認 |
| 11 | main 上 test_copied_files_match 失敗 | 已修：README.md 登記進 MODIFIED_FILES（commit 10abbdb） | B | 已完成 |
| 12 | 模板過長不回 context_overflow | 待辦：先回 502 upstream；校正測試拿到 llama-server 真實 400 body 後再加 body 比對 | B（校正測試之後） | 待辦 |
| 13 | ARCHITECTURE.md 的 mock 說明和 ADR 0001 不一致 | Modules 表與資料區塊都改成 ThreadingHTTPServer | B | 已完成 |
| 14 | Unknowns 有一條已經有答案 | 刪掉「section 2 欄位清單拿不到」那條；欄位規則現在在專案內規格第②節 | B | 已完成 |

## 規格變動公告

v1.1 對各段的影響：

| 段落 | 有沒有改 | 組員要不要動程式 |
|---|---|---|
| ① 責任分界 | 沒改 | 不用改 |
| ② API 與身分 | 補充說明：單一金鑰、不加 X-Service-Key | 不用改（A 已轉交使用者自己的金鑰） |
| ③ 固定 Token Budget | 數字沒動，補一行實測說明 | 不用改 |
| ④ 錯誤與重試 | 錯誤表定案，新增 502 upstream、串流 timeout 事件 | 要確認：請組員在 PR 上確認 504 timeout 和 502 upstream 的處理方式 |
| ⑤ 效能與過載保護 | 數字沒動，補 503 的意思與分列項目 | 不用改 |
| ⑥ 整合與部署 | 第 3 點改走 keys.csv 與 X-API-Key；待核對清單標已定與待辦 | 不用改 |

v1.2 對各段的影響（2026-12-16，Person B）：

| 段落 | 有沒有改 | 組員要不要動程式 |
|---|---|---|
| ② API 與身分 | 新增免金鑰壓測模式（OPEN_LOADTEST）和 API_KEYS_JSON 說明 | 不用改（A 仍轉交使用者自己的金鑰，兩邊都讀同一個 secret） |
| ④ 錯誤與重試 | 401 列補上免金鑰模式的例外 | 不用改 |
| 其他 | 沒改 | 不用改 |
