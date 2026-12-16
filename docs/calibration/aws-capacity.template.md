# AWS 容量紀錄（範本）

複製成 `docs/calibration/aws-capacity.md` 後填寫。這份紀錄由人手動確認，不算 agent-loop 的合併門檻。

- 部署規模：**1 台**推論、**4 個 slot**
- 量測指令：`python3 scripts/measure_throughput.py --url http://<ALB> --slots 4`（**--slots 4**）
- 日期：______　　帳號編號後四碼：______

## 三次量測

| 次 | TTFT（秒） | 每筆秒數 | 最大可承受速率（筆／秒） |
|---|---|---|---|
| 1 | | | |
| 2 | | | |
| 3 | | | |
| 平均 | | | |

## 課堂版壓測的狀態碼數量

| 200 | 401 | 429 | 503 | 504 |
|---|---|---|---|---|
| | | | | |

## 重算後的壓測量

- 低負載（0.5 倍）：duration ______、arrivalCount ______
- 高負載（3 倍）：duration ______、arrivalCount ______
