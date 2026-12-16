# services/conversation — Person A 的服務位置（預留）

這個資料夾留給組員 **Person A** 的對話服務（對話紀錄、資料庫、UI 後端）。
Person B（本 repo 目前的內容）只負責 Gateway，這裡暫時只有這份說明。

## 怎麼接上 Gateway

- 呼叫 `POST http://gateway:8000/v1/chat`（本機為 `http://localhost:8000/v1/chat`）。
- 每個請求都要帶 `X-API-Key: <你的金鑰>` header；金鑰不可放在網址參數裡。
- 請求與回應格式（JSON 與 SSE）依 Shared-Specification.md 第 ② 節。
- 錯誤碼：401 `invalid_api_key`、400 `context_overflow`、429 `rate_limited`、503 `overloaded`。

## 啟動方式（約定）

1. 在本資料夾放 `Dockerfile`，服務聽 `8001` 埠。
2. 把根目錄 `docker-compose.yml` 最下方註解掉的 `conversation:` 區塊取消註解。
3. `docker compose up --build`。

## 健康檢查（約定）

`GET /health` 回 `200 {"status": "ok"}`，只檢查自己活著，不檢查 Gateway 或模型。

## 環境變數（約定）

| 變數 | 用途 |
|---|---|
| `GATEWAY_URL` | Gateway 位址，compose 內為 `http://gateway:8000` |
| `GATEWAY_API_KEY` | 呼叫 Gateway 用的 API Key；由使用者自己放進環境，不要寫進 repo |
