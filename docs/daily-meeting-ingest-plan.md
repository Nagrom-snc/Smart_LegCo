# 每日會議抓取計劃

這份文件決定每日如何把立法會當日會議放進資料庫。

每日工作在香港時間下午 2 時 30 分跑一次。它先存當日議程和會前文件。會議紀要、表決和較後才出現的文件留到之後的日子補。

## 每日索引讀 Tmeeting

[立法會日誌](https://www.legco.gov.hk/tc/legco-business/useful-information/legco-calendar.html) 的 HTML 沒有會議清單。頁面留空，由 `/cs/scripts/legco-calendar-bundle.js` 在瀏覽器裡填上。該程式連到 `https://ws1.legco.gov.hk/signalr`。

開放數據 [Tmeeting](https://app.legco.gov.hk/ScheduleDB/odata/Tmeeting) 在 2026-11-17 回了兩筆。兩筆的中文議程網址就是這兩條。

- https://www.legco.gov.hk/yr2026/chinese/panels/ci/agenda/ci20261117.htm
- https://www.legco.gov.hk/yr2026/chinese/bc/bc106/agenda/bc10620261117.htm

每日索引讀 Tmeeting 裡 `start_date_time` 落在當日香港日期的列。委員會名稱只存 `subject_chi`。議程頁上的委員會名稱不另存一欄。

## 下午 2 時 30 分存議程，紀要留待補

工商及創新科技事務委員會 11 月 17 日議程的頁腳寫立法會秘書處 2026 年 11 月 16 日。《2026年調解(修訂)條例草案》委員會那份寫 2026 年 11 月 17 日。同一天才發出的議程，早上的工作會錯過。下午 2 時 30 分是為了接住當日發出的議程。文件在幾點放上網站，這次沒有量度。

當日議程頁有項目標題和會前文件連結。頁上沒有會議紀要，也沒有表決結果。

實測如下。

- `panels/ci/minutes/ci20261117.pdf` 在 2026-11-19 是 404。
- `panels/ci/minutes/ci20261020.pdf` 是 PDF。回應的 Last-Modified 是 2026-10-30。10 月 20 日的紀要，10 日後才在伺服器上。
- `bc/bc106/minutes/bc10620261030.pdf` 是 PDF。
- 立法會會議沒有對應的 minutes PDF。`counmtg/floor/cm20261111-confirm-ec.pdf` 是 PDF，約 17MB。這是會議過程紀錄，不是短紀要。
- [vVotingResult](https://app.legco.gov.hk/vrdb/odata/vVotingResult) 在 `vote_date` 為 2026-11-18 和 2026-11-19 時有 Council Meeting 列。每一列是一位議員。同一議案的 `motion_ch` 和 `overall_result` 在這些列上重複。
- `counmtg/voting/v20261111.pdf` 和 `v20261118.pdf` 是 PDF。`vote_date` 等於 2026-11-11 的查詢沒有列。延續會議是另一個 `meet_id`，共用第一天的議程網址。

未完成的會議會在其後的每天下午再讀一次。窗口是會議日起 21 日。21 來自上面那份 10 日後才出現的紀要，再留餘地。這是選擇，不是量到的上限。窗口最後一日仍沒有紀要，`status` 標成 `expired`。

## 為何分成四張表

第一種形狀是一場會議一列。議程、文件和議案都放在該列的清單裡。議程解析和表決解析都寫這一列。重跑要整列重寫。

第二種形狀是四張表。會議、議程項目、文件、議案各有一個寫入者。

用第二種。議程解析只寫議程項目和會前文件。表決解析只寫議案。重跑按主鍵更新。

不存每位議員一列。開放數據有議員姓名。這裡要的是議案名稱和通過或否決，所以摺成一筆議案。CSV 只寫這筆結果。

不抽取 PDF 文字。PDF 檔本身要存下來。來源網址仍寫在 `url`。

## 四張表

`meeting` 的主人是 Tmeeting 的 `meet_id`。

- `meet_id`
- `meeting_date`，香港日期
- `start_time`
- `committee_name`，即 `subject_chi`
- `agenda_url`
- `venue_name`
- `meeting_type`
- `follow_up_until`，`meeting_date` 加 21 日
- `status`，`open`、`complete` 或 `expired`

`agenda_item` 的主人是一場會議裡的一個項目。

- `meet_id`
- `item_key`，例如 I 或 II
- `title`

主鍵是 `meet_id` 加 `item_key`。

`document` 的主人是一場會議裡的一份文件。

- `meet_id`
- `role`，`agenda_paper`、`minutes`、`voting_sheet` 或 `later_paper`
- `paper_label`，例如 `CB(2)1517/2026(01)`。沒有編號就空着
- `title`
- `url`。只限委員參閱、頁上沒有連結時是空
- `local_path`。當日已在網站上、而且已經下載的 PDF 才有值，即 `data/pdf/manifest.json` 裏的路徑。否則是空

主鍵是 `meet_id`、`role`，再加 `paper_label` 或 `url`。

PDF 的路徑只由網址決定，見 `scripts/store.py`。立法會網址的路徑去掉 `chinese` 一段，放在 `data/pdf/` 下面。其他網站的檔放在 `data/pdf/external/{主機}/`。

- `https://www.legco.gov.hk/yr2026/chinese/panels/ws/papers/ws20261109cb1-1387-1-c.pdf` 存在 `data/pdf/yr2026/panels/ws/papers/ws20261109cb1-1387-1-c.pdf`。
- 食物安全的紀要即使由工務小組委員會的議程連結，網址仍在 `panels/fseh/minutes/`，所以只存一份。
- 新的委員會，例如 2026-11-26 的 `bc/bc09`，不用改程式。

舊版按會議類別、委員會名稱和日期開資料夾。名稱和日期要從「哪一場會議先見到這份檔」推出來，所以同一份檔的位置要看抓取先後；委員會表漏了 `bc09`，同一份檔就存了兩次。`scripts/migrate_layout.py` 在 2026-11-27 把舊檔搬到新位置。

存了哪些檔記在 `data/pdf/manifest.json`，每個路徑一筆：網址、位元組數、SHA256 和下載時間。快照只記網站上有什麼，不記本地路徑。按委員會或日期找檔，用 `data/meetings.csv` 的「委員會名稱」「日期」「本地路徑」三欄。

`motion` 的主人是一場會議裡的一次表決。

- `meet_id`
- `vote_type`
- `vote_number`
- `motion_title`
- `result`
- `vote_time`

主鍵是 `meet_id`、`vote_type`、`vote_number`。不存議員姓名和個別投票。

11 月 17 日法案委員會議程有「只限委員參閱」而沒有連結的文件，例如 `CB(3)1397/2026(02)`。這一列仍存編號和標題，`url` 留空。

## 資料在邊界解析

HTTP 和 HTML 在邊界收成上面的列。邊界之內不再檢查空值。

- `parseMeeting` 讀 Tmeeting 一列，得到 `meeting`。
- `parseAgenda` 讀議程 HTML 的 `data-unit`，得到 `agenda_item`，以及 `role` 為 `agenda_paper` 的 `document`。以 `/` 開頭的連結補上 `https://www.legco.gov.hk`。
- `foldVotes` 把同一 `vote_type` 和 `vote_number` 的議員列摺成一筆 `motion`。議員姓名不留。
- `minutesUrl` 由議程網址和日期推出紀要位址，再請求確認。推不出或不是 200，就留空。
- `votingSheetUrl` 只對立法會會議試 `counmtg/voting/v` 加日期的 PDF。

紀要位址來自下面三個實測例子，不是從議程頁的連結讀到的。

- 事務委員會是 `/yr2026/chinese/panels/{code}/minutes/{code}{YYYYMMDD}.pdf`。`ci20261020.pdf` 曾回 200。
- 法案委員會是 `/yr2026/chinese/bc/{code}/minutes/{code}{YYYYMMDD}.pdf`。`bc10620261030.pdf` 曾回 200。
- 立法會會議用 `/yr2026/chinese/counmtg/floor/cm{YYYYMMDD}-confirm-ec.pdf` 當會議紀錄連結，`role` 仍是 `minutes`。`cm20261111-confirm-ec.pdf` 曾回 200。

新的委員會種類若得到 404，就留空，下一輪再試。不猜第二條路徑。

表決接到會議的規則如下。`vote_date` 的日期等於 `meeting_date`，而且 `vote_type` 是 Council Meeting 時，接到當日 `subject_chi` 含「立法會會議」的 `meet_id`，包括延續會議。其他 `vote_type` 只在名稱能對上 `committee_name` 時才接。對不上就不掛。延續會議的表決掛在表決當日那一筆 `meet_id`，不掛回第一天。CSV 只寫通過或否決，不寫每位議員。

## 每天下午的一輪

時區是 `Asia/Hong_Kong`。每日 14:30 跑一次。14:30 之前不讀議程。

執行命令是 `python3 scripts/ingest.py`。`--date YYYY-MM-DD` 重讀該日下午 2 時 30 分的一輪，結果併入已存的快照：已見過在網站上的文件留着，`complete` 和 `expired` 不再改回。2 時 30 分之前呼叫會直接返回，不讀議程，也不寫檔。`data/legco.sqlite` 每輪由快照重建四張表，只供查詢，不納入版本庫。

時鐘是 GitHub Actions。`.github/workflows/daily-ingest.yml` 在 UTC 06:41 啟動，即香港時間 14:41，避開最擠的整點和半點。GitHub 遲開跑也不影響結果，因為每份檔都按當日 14:30 的 Last-Modified 判斷。

不帶日期時，程式補齊最新快照之後、到最近一個已過 14:30 的日子為止的每一天，最多 14 日。沒有缺的日子時，仍會重試下載失敗的檔和重寫 CSV。

寫入次序是 PDF、manifest、較早的快照，最後才是當日快照。當日快照就是「這一天做完」的記號，所以中途停掉的一輪，下一輪會整日重做，不會當成已完成跳過。

離開碼 0 是成功，3 是有 PDF 下載失敗、下一輪會重試，其他是程式出錯。工作流程只在 0 或 3 時提交，提交前先跑 `scripts/check_data.py`。有改動就推上 `ingest/YYYY-MM-DD`，開拉取請求並即時合併入 `main`，所以第二天一定從前一天的結果開始。`data/` 只由這條工作流程寫入，見 `AGENTS.md`。

一輪的順序如下。

1. 讀當日 Tmeeting。按 `meet_id` upsert `meeting`。新會議的 `status` 是 `open`。
2. 再取出 `status` 仍是 `open`、而且 `follow_up_until` 尚未過去的舊會議。
3. 對每一場讀 `agenda_url`。upsert 議程項目和 `agenda_paper`。主鍵已在就更新標題和 `url`。已在網站上的 PDF 記下網址，稍後下載。
4. 試紀要位址。截止時間前已在網站上，就 upsert `role` 為 `minutes` 的文件。PDF 的位置只由網址決定（`scripts/store.py`），同一網址只存一份。
5. 讀當日 `vVotingResult`，摺成 `motion`，掛到對得上的 `meet_id`。只留議案和整體結果。
6. 立法會會議再試表決 PDF。200 就 upsert `voting_sheet`。
7. 議程上新出現、又不是上面幾種的連結，用 `later_paper` 插入。
8. 這一輪存到紀要，就把 `status` 改為 `complete`。`follow_up_until` 已過而仍然沒有紀要，就改為 `expired`。沒有表決的會議也可以 `complete`。事務委員會常常沒有表決。
9. 重寫 `data/meetings.csv`。每次抓取都要做。寫了快照而沒有重寫這份 CSV，這輪不算完成。當日沒有會議也要重寫，只是該日沒有新列。

找到紀要的那一輪會先再讀議程，所以和紀要同一輪出現的新文件會一併寫入。紀要入庫之後才放上的文件，這一版不再回頭。表決通常早於紀要。11 月 18 日和 19 日的 Council Meeting 列在紀要 PDF 出現之前已經能查到。

同一 `meet_id` 再跑不會多一列會議。議程存了就留着，只做更新。中途停掉時，下一輪看資料庫裡已經有的列，不看上一輪打算做到哪裡。

## 會議文件 CSV

`data/meetings.csv` 把已抓取各日的議程文件和表決合成一張表，方便直接打開。它不是另一張資料表。會議紀要和表決結果 PDF 不在這張表。同一份檔在議程上出現兩次，就寫兩列。截止時間後的表決留在快照的 `votes_after_cutoff`，不寫進 CSV。

`紀錄種類` 把列分開。

- `議程文件`：議程上的一份文件，`role` 為 `agenda_paper`。
- `表決結果`：一項在下午 2 時 30 分前已投完的議案，寫整體結果。不寫每位議員的投票。

欄位如下。某一類用不到的欄留空。

- `紀錄種類`
- `日期`
- `時間`，會議開始時間，寫成 `HH:MM`
- `地點`
- `委員會名稱`
- `議程項目`，項目編號加議程上的項目標題
- `文件名稱`，議程連結上的文字
- `網址`
- `本地路徑`。截止時間前未在網站上的 PDF，以及不是 PDF 的連結，留空
- `表決編號`
- `議案`
- `整體結果`，通過或否決
- `表決時間`，寫成 `HH:MM:SS`
- `下載時間`，這份 PDF 寫入本地的時間，ISO 8601，含時區。沒有本地檔就留空
- `SHA256`，本地 PDF 的 SHA256，十六進位。沒有本地檔就留空

來源是 `data/snapshots/` 下每個快照，加上 `data/pdf/manifest.json`。每輪都重寫這一份，不另存一日一份。`scripts/check_data.py` 會檢查它是否與快照一致。`python3 scripts/export_meetings_csv.py` 可以單獨再重寫一次。檔案是 UTF-8，開頭有 BOM。議程頁在截止時間後才修改的會議沒有文件列。2026-11-08 沒有會議，所以沒有列。

## 狀態圖

系統裏有三樣東西會隨時間改變狀態：每一個日子、每一個會議、每一份 PDF。以下三張圖的規則全部取自 `scripts/ingest.py` 和 `scripts/store.py`。圖中的時間寫成全形「14：30」，因為 Mermaid 的狀態圖把半形冒號當作分隔符號。

### 一個日子

以 D 代表一個香港日期。「已入庫」指 `main` 上有 `data/snapshots/D.json`。

```mermaid
stateDiagram-v2
  未到期: 未到期<br/>D 的 14：30 之前
  待抓: 待抓<br/>main 沒有 D 的快照
  抓取中: 抓取中<br/>工作流程執行中
  已入庫: 已入庫<br/>main 有 snapshots/D.json
  補不到: 補不到<br/>要手動指定 date
  [*] --> 未到期
  未到期 --> 待抓: 過了 D 的 14：30
  待抓 --> 抓取中: 14：41 排程，或手動執行（date 留空）
  待抓 --> 補不到: 已有更遲的快照，<br/>或落後超過 14 日
  補不到 --> 抓取中: 手動執行，date 填 D
  抓取中 --> 待抓: 程式出錯、check_data 不通過，<br/>或合併失敗（main 沒有改動）
  抓取中 --> 已入庫: 快照最後寫入，<br/>check_data 通過，PR 合併入 main
  已入庫 --> 抓取中: 手動執行，date 填 D（重讀）
```

- D 的快照在 PDF、manifest 和其他日子的快照都寫好之後才寫，所以它一出現就代表 D 已完成。中途停止時 D 仍是「待抓」，下一輪整日重做。
- 從「已入庫」重讀 D，仍用 D 的 14:30 截止時間，結果併入已存的快照：見過在網站上的文件不會刪除，`complete` 和 `expired` 不會變回 `open`。
- 自動補抓只補最新快照之後的日子，最多 14 日。在最新快照之前的空檔不會自動補上，例如 2026-11-21 和 2026-11-22。要補的話，手動執行並填 `date`，例如 `2026-11-21..2026-11-22`。

### 一個會議

```mermaid
stateDiagram-v2
  direction LR
  [*] --> open: 第一次在 D 抓到
  open --> open: 每日跟進，紀要未出
  open --> complete: 跟進時見到紀要，<br/>而且在當日 14：30 前已上網
  open --> expired: 過了 follow_up_until<br/>（會議日後 21 日）仍沒有紀要
  open --> open: 立法會改期，<br/>移到新日子，重新計 21 日
  expired --> open: 立法會改期
  complete --> [*]
  expired --> [*]
```

立法會會議以「會議過程正式紀錄」（`counmtg/floor/cm{日期}-confirm-ec.pdf`）作為紀要。錯過了到期當日的排程，下一輪會直接標成 `expired`，不再讀網站。

### 一份 PDF

一份 PDF 以網址識別。「已存」指 `data/pdf/manifest.json` 有它的 sha256。

```mermaid
stateDiagram-v2
  未上網: 未上網<br/>Last-Modified 遲於 14：30，或 404
  未下載: 未下載<br/>14：30 前已在網上
  已存: 已存<br/>manifest 有 sha256
  失敗: 下載失敗<br/>failed_downloads 加 1
  omitted: omitted<br/>只記網址
  [*] --> 未上網
  [*] --> 未下載
  未上網 --> 未下載: 跟進時發現已上網
  未下載 --> 已存: 下載成功，內容是 PDF
  未下載 --> 失敗: 不是 200，或不是 PDF
  失敗 --> 未下載: 下一輪再試
  失敗 --> omitted: 第 7 次失敗
  未下載 --> omitted: 大於 100 MB
  已存 --> [*]
  omitted --> [*]
```

「已存」是最後狀態：同一網址日後換了新版 PDF，也不會再下載。延續會議會以延續當日的日期試表決結果 PDF（例如 `v20261105.pdf`），但立法會只以第一日的日期發出，所以這類 PDF 會一直停在「未上網」。

## 這一版不做的事

不抓英文頁。不存議員逐一的表決。不抽取 PDF 文字。不猜第二條紀要路徑。
