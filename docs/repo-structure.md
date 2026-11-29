# Repo 結構

本 repo 分三部分：`scripts/` 是程式，`data/` 只由 Daily ingest 工作流程寫入，`.github/workflows/` 決定何時執行和如何驗證。每日流程和各種狀態見 [daily-meeting-ingest-plan.md](daily-meeting-ingest-plan.md)。

```
Smart_LegCo/
├── README.md
├── AGENTS.md                    規則：data/ 只由工作流程寫入；PDF 路徑只看網址
├── .github/workflows/
│   ├── daily-ingest.yml         每日 14:41 HKT：test → ingest → check_data → PR → 合併
│   └── checks.yml               每個 PR 和每次推上 main：test + check_data
├── scripts/
│   ├── ingest.py                主程式：選日子、合併快照、跟進、寫入次序、離開碼
│   ├── fetch_day.py             網絡邊界：讀會議清單、議程、表決，不寫任何檔案
│   ├── store.py                 網址 → 路徑、manifest、下載 PDF
│   ├── export_meetings_csv.py   由快照和 manifest 生成 meetings.csv
│   ├── check_data.py            檢查 data/ 有否違反存放規則
│   ├── migrate_layout.py        一次性：由舊的委員會／日期資料夾搬到現在的結構
│   └── test_ingest.py           單元測試，不需上網
├── data/
│   ├── meetings.csv             自動生成，不要手改
│   ├── snapshots/YYYY-MM-DD.json  當日 14:30 網站上有甚麼，加上之後跟進到的
│   └── pdf/
│       ├── manifest.json        每份已存 PDF 的網址、大小、SHA256、下載時間
│       ├── yr2026/…             立法會網站的檔案，路徑照搬網址（去掉 chinese 一段）
│       ├── general/…            立法會網站 /general/ 下的檔案
│       └── external/<主機>/…     其他網站的檔案
├── docs/
│   ├── daily-meeting-ingest-plan.md  每日流程、四張表、CSV、狀態圖
│   └── repo-structure.md        本文件
└── .audit/                      2026-11-27 重寫時的決策紀錄和工作流程模擬器
```

`data/legco.sqlite` 每輪由快照重建，只供本地查詢，不納入版本庫。

## 誰呼叫誰

```mermaid
flowchart LR
  DI["daily-ingest.yml"] --> T["test_ingest.py"]
  DI --> I["ingest.py"]
  DI --> C["check_data.py"]
  CK["checks.yml"] --> T
  CK --> C
  I --> F["fetch_day.py"]
  I --> S["store.py"]
  I --> E["export_meetings_csv.py"]
  C --> S
  C --> E
  E --> S
  M["migrate_layout.py"] --> S
  M --> E
  F -->|HTTPS| L[("立法會網站<br/>和開放數據")]
  S --> P[("data/pdf/")]
  I --> N[("data/snapshots/")]
  E --> V[("data/meetings.csv")]
```

只有 `fetch_day.py` 會上網讀立法會，只有 `store.py` 決定 PDF 放在哪裏。要改存放規則，只需改 `store.py`，再以 `check_data.py` 驗證。

## PDF 放在哪裏

路徑只由網址決定，與哪個會議見到它、委員會名稱或抓取先後無關：

| 網址 | 存放位置 |
|---|---|
| `https://www.legco.gov.hk/yr2026/chinese/panels/ea/papers/ea20261124cb1-1479-1-c.pdf` | `data/pdf/yr2026/panels/ea/papers/ea20261124cb1-1479-1-c.pdf` |
| `https://www.legco.gov.hk/yr2026/english/panels/ajls/papers/ajlscb3-1330-1-e.pdf` | `data/pdf/yr2026/english/panels/ajls/papers/ajlscb3-1330-1-e.pdf` |
| `https://www.legco.gov.hk/general/chinese/sec/reports/c_2025.pdf` | `data/pdf/general/sec/reports/c_2025.pdf` |
| `https://www.doj.gov.hk/en/hkiltta/pdf/anniversary_booklet_2024_2026_en.pdf` | `data/pdf/external/www.doj.gov.hk/en/hkiltta/pdf/anniversary_booklet_2024_2026_en.pdf` |

只有網址以 `.pdf` 結尾、而且在當日 14:30 前已在網上的檔案才會下載。大於 100 MB 或下載失敗 7 次的檔案在 manifest 標為 `omitted`，只記網址。
