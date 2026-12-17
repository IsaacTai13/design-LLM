# Runbook：部署、量測、清理（Person B Gateway）

這份手冊照順序做就能在本機把整套服務跑起來、用壓測金鑰打 Gateway、量出容量數字，最後收乾淨。
所有指令都從 repository 根目錄執行。手冊不放任何真實金鑰：`<key>` 這類寫法請換成你自己的值。

## 費用與拆除

**先看這一段再部署。** 部署之後資源每天都在計費，量完如果你不拆，費用會一直累積。agent-loop 不會替你部署、量測或拆除：下面所有 AWS 指令都由你自己在終端機執行。

下表依公開牌價估算（us-east-1，Fargate x86、Linux），**未實測**，實際金額以 AWS 帳單為準；合計只是給你判斷「放一天值不值得」的檢查清單。

| 資源 | 規格 | 每天大約（美元） |
|---|---|---|
| 推論（llama-server） | Fargate 4 vCPU、8 GB | 4.7 |
| Gateway | Fargate 0.5 vCPU、1 GB | 0.6 |
| 對話服務 | Fargate 0.5 vCPU、1 GB | 0.6 |
| NAT Gateway | 1 個（外加流量費） | 1.1 |
| 兩個 ALB | 公開 1 個、內部 1 個 | 1.1 |
| RDS | db.t4g.micro、20 GB、單一可用區 | 0.5 |
| **合計** | | **約 8.6** |

建議拆除日期：______

收尾與暫停的指令（`<ClusterName>`、`<InferenceServiceName>` 在 `cdk deploy` 結束時印出的 Outputs 裡）：

```bash
# 只把推論降到 0（最貴的一項停下來；NAT 和 ALB 還是會計費）
aws ecs update-service --cluster <ClusterName> --service <InferenceServiceName> --desired-count 0
# 想再開：把 --desired-count 0 改回 1

# 完整拆除（資料庫也會一起刪除）
cd cdk && cdk destroy -c model_bucket=<bucket>
```

- 模型 bucket 和 `design-llm/api-keys` 這個 secret 都**不在 stack 裡**，拆除後還在。bucket 內的模型檔很大，留著下次不用重傳；secret 不用了的話自己刪：
  `aws secretsmanager delete-secret --secret-id design-llm/api-keys --force-delete-without-recovery`
- 拆除完用 `aws cloudformation describe-stacks` 確認 stack 不見了，再去帳單頁面看有沒有殘留（例如沒刪掉的 NAT）。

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

`load-test/load-test.yml` 現在是 17 筆（下限 17 × 1,792 = 30,464）。額度仍維持以 30 筆算出的 53,760 和 60,000：它們都高於 30,464，而且 TA 自己的檔案筆數可能不同，留著餘裕比較安全。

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

## 7. 部署到 AWS（你自己做）

這一整段由你手動執行，agent-loop 不使用你的 AWS 帳號。順序：確認帳號 → 部署 → 三種金鑰驗收 → 課堂版壓測 → 量容量 → 收尾（見最前面的「費用與拆除」）。

### 7.1 確認帳號

```bash
export AWS_PROFILE=<你的 profile 名稱>
aws sts get-caller-identity
```

自己核對輸出的帳號編號是你要用的那個，確認後才繼續；agent-loop 不使用你的 AWS 帳號，所有 AWS 指令都由你自己執行。不要把 access key 貼進對話或專案檔案；這份手冊只用你電腦上 `~/.aws` 裡的 profile。

### 7.2 部署

**直接上雲、不先跑本機也可以**（第 1 到 6 節是本機流程，不是部署的前提），但要先備好：AWS CLI 和 profile、Docker 開著（`cdk deploy` 會在你的電腦上建三個映像檔）、Node 的 `cdk`、`pip install -r cdk/requirements.txt`、一份填好真金鑰的 `api_keys.json`（從 `api_keys.example.json` 複製，第 1 節），以及放著模型檔的 bucket。第一次在這個帳號和區域用 CDK 的話，要先確認有沒有 bootstrap：`aws cloudformation describe-stacks --stack-name CDKToolkit`，找不到就先執行 `cdk bootstrap`。

**部署時的設定**（都已經是預設，這裡寫清楚）：
- 安全模式預設是 `input_output`（輸入和輸出都檢查）。老師的預設是 `off`，那樣 demo 時模型可能在投影幕上說出機密字串（例如 BLUEFALCON42）。要關掉才用 `-c safety_mode=off`。
- 對話服務有開「斷路器」（circuit breaker）：容器一直啟動失敗時，部署會很快判定失敗並回復，不會卡好幾個小時。老師的兩個服務沒動。
- 免金鑰壓測開關預設是開的：部署期間，任何人不帶金鑰都能用 Gateway，只受額度限制（共用 53,760 tokens／分）。這是為了讓 TA 能照課堂的方式壓測，demo 時間很短（約半小時）可以接受；測完建議關：`cdk deploy -c open_loadtest=false`。報告裡請把它寫成「已知取捨」，和「使用者可以拿自己的金鑰繞過 A 直接打 gateway」放在一起。

```bash
# 找放 Qwen3.5-2B 的 bucket：恰好一個符合才用（這一步只是「找」，不會上傳任何東西）
aws s3 ls
aws s3 ls s3://<bucket>/models/ | grep -i "Qwen3.5-2B.*gguf"

# 用本機的 api_keys.json 建立 secret（內容不會進 git，也不會被 stack 管理）
aws secretsmanager create-secret --name design-llm/api-keys --secret-string file://api_keys.json

cd cdk
cdk deploy -c model_bucket=<bucket>
```

部署結束會印出 `PublicAlbDns`（Gateway 在 80 埠、對話服務在 8001 埠）。等三個 target group 都至少有 1 個 healthy（推論要先下載模型，約幾分鐘）：

```bash
aws elbv2 describe-target-groups --query "TargetGroups[].[TargetGroupName,TargetGroupArn]" --output text
aws elbv2 describe-target-health --target-group-arn <推論、Gateway、對話服務各一個 ARN>
```

**找不到模型？要自己上傳一次。** 推論服務啟動時會從你帳號的 S3 bucket 把模型檔下載到容器裡，所以模型檔（`Qwen3.5-2B-Q4_K_M.gguf`，約 1.3 GB）必須先放在那裡。這個 bucket 不在 stack 裡，上傳一次之後 `cdk destroy` 也不會刪掉，下次不用再傳（儲存費很小）。如果課堂用過的帳號已經有，上面的 `aws s3 ls` 就會找到，不用再傳。

1. 先在你的電腦上有這個檔案。專案裡沒有它（`models/` 只放說明，`.gguf` 被 git 忽略）；怎麼下載或量化，看老師課堂的 `LOCAL_SETUP.md`。
2. 建 bucket（名稱全球唯一，區域要和部署的區域一樣）並上傳，檔名和路徑要完全一樣，因為 `cdk/cdk.json` 的 `model_key` 是 `models/Qwen3.5-2B-Q4_K_M.gguf`：

```bash
aws s3 mb s3://<你的 bucket 名稱> --region <region>
aws s3 cp <本機路徑>/Qwen3.5-2B-Q4_K_M.gguf s3://<你的 bucket 名稱>/models/Qwen3.5-2B-Q4_K_M.gguf
# 或用老師給的腳本（要先 pip install -r scripts/requirements.txt）：
python3 scripts/seed.py --file <本機路徑>/Qwen3.5-2B-Q4_K_M.gguf --bucket <你的 bucket 名稱> --key models/Qwen3.5-2B-Q4_K_M.gguf
```

3. 再執行上面的 `cdk deploy -c model_bucket=<你的 bucket 名稱>`。上傳 1.3 GB 要幾分鐘，看你的網路。

### 7.3 三種金鑰驗收

`ALB=$(aws cloudformation describe-stacks --stack-name LlmServingStack --query "Stacks[0].Outputs[?OutputKey=='PublicAlbDns'].OutputValue" --output text)`

```bash
# 1. 有效 key：預期 200
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://$ALB/v1/chat -H "X-API-Key: <有效 key>" -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":16}'
# 2. 錯的 key：預期 401
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://$ALB/v1/chat -H "X-API-Key: wrong" -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":16}'
# 3. 不帶 key：預期 200（免金鑰壓測開關預設開）
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://$ALB/v1/chat -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":16}'
```

**只測「不帶 key 回 200」不算通過**：三種都要符合，才代表金鑰檢查和免金鑰開關都正常。

### 7.4 課堂版壓測

```bash
artillery run --target http://$ALB --output aws-report.json load-test/classroom/load-test-containment.yml
```

這份設定和課堂的一樣，不帶金鑰。照第 4 節「狀態碼分開記錄」的方式，記下 200、401、429、503、504 各有幾筆（不設成功率門檻）。預期：200 大於 0；401 和 429 都是 0（免金鑰模式下沒有人會被金鑰或額度擋掉）。

### 7.5 量容量

部署的規模是 **1 台推論、4 個 slot**。在你的電腦上對 ALB 量三次：

```bash
MEASURE_API_KEY=<有效 key> python3 scripts/measure_throughput.py --url http://$ALB --slots 4
```

跑 3 次取平均，記進 `docs/calibration/aws-capacity.md`（範本 `docs/calibration/aws-capacity.template.md`，欄位：TTFT、每筆秒數、最大可承受速率）。這份紀錄由你手動填，**不算 agent-loop 的合併門檻**；沒有這份檔案時自動測試會略過它。

用量到的「最大可承受速率」重算兩份壓測量：低負載取它的 0.5 倍、高負載取 3 倍（各容許 ±20%）：

- 例：每筆平均 25.8 秒、4 個 slot，最大可承受速率 = 4 ÷ 25.8 ≈ 0.155 筆／秒。
- 低負載（0.5 倍）= 0.078 筆／秒；`duration: 240` 時 `arrivalCount` ≈ 0.078 × 240 ≈ 19。
- 高負載（3 倍）= 0.465 筆／秒；`duration: 60` 時 `arrivalCount` ≈ 0.465 × 60 ≈ 28。
- 額度也要跟著重算（第 5 節的公式），並更新 secret：`aws secretsmanager put-secret-value --secret-id design-llm/api-keys --secret-string file://api_keys.json`，再重啟 Gateway 和對話服務的 task。

### 7.6 三種收尾

| 做法 | 做什麼 | 之後每天大約剩下 |
|---|---|---|
| 保留 | 什麼都不做 | 約 8.6 美元（全部照常計費） |
| 推論降到 0 | `aws ecs update-service ... --desired-count 0` | 約 3.9 美元；**NAT 和兩個 ALB 在推論降到 0 後仍然計費** |
| 完全拆除 | `cdk destroy -c model_bucket=<bucket>`，再看帳單 | 0（模型 bucket 的儲存費和 secret 另計，很小） |

量完先不拆也可以，但請在「建議拆除日期」那一格寫下日期，並在行事曆提醒自己。
