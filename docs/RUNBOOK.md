# Runbook：部署、量測、清理（Person B Gateway）

這份手冊照順序做就能在本機把整套服務跑起來、用壓測金鑰打 Gateway、量出容量數字，最後收乾淨。
所有指令都從 repository 根目錄執行。手冊不放任何真實金鑰：`<key>` 這類寫法請換成你自己的值。

## 1. 複製金鑰檔

Gateway 和 Person A 的對話服務讀同一份 `api_keys.json`（git 已忽略，不會被提交）。
範本 `api_keys.example.json` 裡有 4 把 user 以 `loadtest` 開頭的壓測金鑰（`loadtest-1`…`loadtest-4`），
每把 `tokens_per_minute` 是 60,000，已高於下面算出的下限 53,760。

```bash
cp api_keys.example.json api_keys.json
```

接著把 `api_keys.json` 裡每一把 `replace-me-...` 換成你自己的長隨機字串（例如
`python3 -c "import secrets; print(secrets.token_urlsafe(32))"` 產生）。壓測金鑰的 user 名稱要保持
`loadtest` 開頭，`revoked` 保持 `false`。

## 2. compose 啟動

模型伺服器照 `docker-compose.yml` 最上方的說明在本機 8080 埠先跑起來（模型檔要自己準備好，這份手冊不下載模型）。
然後啟動 gateway、conversation、db：

```bash
docker compose up --build
```

- Gateway：`http://localhost:8000`（`GET /health`、`GET /debug/config`）
- Conversation：`http://localhost:8001`
- 沒有 `./api_keys.json` 時 compose 會拒絕啟動；回到第 1 步。

## 3. 產生壓測金鑰清單（keys.csv）

Artillery 從 `load-test/keys.csv`（第一行 `api_key`，之後一行一把 key，git 已忽略）輪流取 key 放進
`X-API-Key` 標頭。這個檔只由 `scripts/make_artillery_keys.py` 產生，兩種來源擇一：

```bash
python3 scripts/make_artillery_keys.py --keys-file api_keys.json
LOAD_TEST_API_KEYS=<key1>,<key2>,<key3>,<key4> python3 scripts/make_artillery_keys.py
```

- 有設 `LOAD_TEST_API_KEYS` 時它優先，逗號分隔、去掉空白、全部照順序用。
- 用 `--keys-file` 時取 user 以 `loadtest` 開頭、未撤銷的項目，依 user 排序取前 `--count` 把（預設 4）。
  不夠時結束碼 2，而且不會留下半個檔案。
- `--out` 可改寫出位置（預設 `load-test/keys.csv`）。

## 4. 本機量測

先用 `measure_throughput.py` 量單一 slot 和全滿時的速度（金鑰只從 `MEASURE_API_KEY` 讀，放在
`X-API-Key` 標頭，不進網址也不會印出來；沒設時結束碼 2、不送任何請求）：

```bash
MEASURE_API_KEY=<a non-revoked key> python3 scripts/measure_throughput.py --url http://localhost:8000 --slots 4
```

再跑 Artillery（兩份 YAML 的 phases 沒改：`load-test.yml` 60 秒 30 次、`load-test-containment.yml` 240 秒 12 次）：

```bash
artillery run --target http://localhost:8000 --output load-test-report.json load-test/load-test.yml
artillery run --target http://localhost:8000 load-test/load-test-containment.yml
```

兩次之間等 `GET /debug/slots` 顯示所有 slot 都閒置、`/debug/config` 的 `busy` 回到 0 再跑下一次。

### 狀態碼分開記錄

每次壓測都把下面五種結果的數量**分開**記下來（Artillery 摘要裡的 `http.codes.<status>`），不要只記「成功／失敗」：

- `200`：正常完成。
- `429`：rate_limited，某把 key 一分鐘額度用完。壓測金鑰額度照下一節算對時應該是 0；不是 0 就代表額度設太低，而不是系統滿載。
- `503 overloaded`：slot 全忙而且佇列滿了，或排隊超過 500 ms。這是「很忙」的唯一訊號。
- `504 timeout`：模型在第一個 token 前就逾時（模型太慢）。
- `502 upstream`：模型連不上、中途斷線或回錯誤（模型壞了）。

紀錄範例（每次壓測一行）：

```text
run=load-test.yml  200=<n>  429=<n>  503 overloaded=<n>  504 timeout=<n>  502 upstream=<n>
```

## 5. 壓測金鑰額度怎麼算

壓測的目的是看系統「整體滿載」時的表現，所以壓測金鑰的個人額度不能先擋下來（否則 429 會和 503 混在一起）。
最壞情況每筆請求都用滿輸入上限 1,536 tokens 和輸出上限 `max_tokens`，而請求平均分給每把 key：

每把 key 的 tokens_per_minute ≥ ceil(一分鐘內最多請求數 ÷ key 數) × (1,536 + max_tokens)

`load-test.yml` 的算例：一分鐘內最多 30 筆，`max_tokens` 取 Gateway 上限 256，保守地假設全部落在同一把 key：

ceil(30 ÷ 1) × (1,536 + 256) = 30 × 1,792 = 53,760

所以範本裡每把壓測 key 給 60,000（4 把輪流時每把實際只需要 ceil(30 ÷ 4) × 1,792 = 14,336，留有很大餘裕）。

TA 現場改流量時照同一個公式重算：先算新 phases 一分鐘內最多幾筆（例如 60 秒 60 筆就是 60），
除以 keys.csv 裡的 key 數再無條件進位，乘上 (1,536 + max_tokens)。例如 TA 改成 60 筆、4 把 key、
`max_tokens` 256：ceil(60 ÷ 4) × 1,792 = 26,880，60,000 仍然足夠；若算出來超過，就把 `api_keys.json`
裡壓測 key 的 `tokens_per_minute` 調高，或多加幾把 `loadtest` key 再重跑第 3 步，然後重啟 gateway。

## 6. 清理

```bash
docker compose down
```

- 加 `-v` 會一併刪掉對話資料庫，只有確定不要保留對話時才加。
- `load-test/keys.csv` 和 `api_keys.json` 都在 `.gitignore`，不會被提交；不再需要時可以刪掉。
- 保留量測輸出（例如 `load-test-report.json` 和上面的狀態碼紀錄）作為證據。

## 7. AWS 部署（待 AWS 會議決定）

這一段待 AWS 會議決定。部署到 AWS、透過 ALB 壓測和在雲端量測的步驟另開一場會議討論，
這份手冊目前不包含任何雲端指令。
