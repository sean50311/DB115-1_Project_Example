# 115-1 資料庫管理 - I'm in 專案範例

## 專案簡介

在學習過程中，常常會遇到作業難以完成或期中考前需要密集討論的情況，然而找到適合的學習夥伴卻不容易。**I'm in** 是一個給大學生發起讀書會的平台，讓大家能在特定日期和時段內租借教室，舉辦「一次性讀書會」。

這是授課團隊提供的**最低限度範例**，示範 115-1 期末專案規範中最基本的要求：

| 規範要求 | 本範例的做法 |
|---|---|
| 前後端分離、透過 API 溝通 | Flask REST API（JSON）＋ 純 HTML/JS 網頁前端 |
| client-server、多個前端同時連線 | 後端多執行緒處理請求，每個請求使用連線池中獨立的資料庫連線 |
| 關聯式資料庫（交易資料） | PostgreSQL，7 張資料表，最大的表有 78 萬筆 |
| NoSQL 資料庫（行為資料） | MongoDB，儲存搜尋與瀏覽紀錄，並有對應的分析 |
| 避免誤刪資料（規範 §3.2.1 註腳） | `status` 欄位做軟刪除；Foreign key 不再全部 `CASCADE` |
| 交易管理 | 每個請求一個交易；批次匯入課程整批成功或整批回滾 |
| 併行控制 | `SELECT ... FOR UPDATE` 列鎖 ＋ `UNIQUE` 限制，防止重複借用教室與讀書會超額報名 |
| 索引與效能調校 | 見 `analysis/perf_list_events.sql` |
| 分析功能（至少 5 個，至少 1 個 NoSQL） | `analysis/analytics.sql`（5 個 SQL）＋ `analysis/mongo_analytics.py`（2 個 NoSQL） |

> 範例只有 7 張資料表；規範期待各組的系統有十張以上的資料表，請大家做得比範例更完整。

:link: 113-1 版（console 版本）的展示影片：https://youtu.be/YG6_KMKiZ4s

## 使用者功能

### User（一般使用者）

- **註冊／登入／登出、修改個人資料**：註冊後系統分配一個 user ID，以 user ID 和密碼登入。
- **瀏覽可加入的讀書會**：列出尚未舉行、尚未額滿的讀書會，可依課程名稱篩選，分頁顯示。
- **查看讀書會詳細資訊、加入／退出讀書會**：退出不會刪除紀錄，而是把參與狀態改成 `Left`；之後可以再加入。
- **發起讀書會**：選課程、教室、日期、開始節次（8–21）、長度（1–3 節，需連續）及人數上限。畫面會即時顯示該教室當天哪些節次已被借用。
- **我的讀書會**：列出自己發起的與參加過的讀書會。
- **查詢課程**：依課程名稱或授課教師查詢。
- **查詢教室借用狀況**：查詢某天各教室已被借用的節次。

### Admin（業務經營者）

除了 User 的所有功能，還可以：

- **管理課程**：新增、修改、移除（軟刪除）、查詢，以及上傳 CSV 批次匯入課程。
- **管理教室**：新增、修改、移除（軟刪除）、查詢。
- **查詢使用者**：查看任一使用者的資料、發起與參加過的讀書會，並可修改其資料。
- **查詢讀書會**：依課程查詢所有狀態的讀書會及其參與者。

## 安裝與執行

### 1. 準備環境

- Python 3.10 以上
- Docker（用來執行 PostgreSQL 與 MongoDB；也可以自行安裝這兩個資料庫）

### 2. 啟動 PostgreSQL 並還原資料庫

```bash
# 啟動 PostgreSQL 16（已經有 PostgreSQL 的話可略過）
docker run -d --name imin-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5432:5432 postgres:16

# 建立使用者與資料庫
docker exec -i imin-pg psql -U postgres -c "CREATE ROLE dbta LOGIN PASSWORD '1234';"
docker exec -i imin-pg psql -U postgres -c 'CREATE DATABASE "IM_IN_115" OWNER dbta;'

# 還原備份檔（約 1 分鐘）
docker exec -i imin-pg pg_restore -U postgres -d IM_IN_115 --no-owner --role=dbta < db/im_in_115.backup
```

### 3. 啟動 MongoDB 並匯入行為紀錄

```bash
docker run -d --name imin-mongo -p 127.0.0.1:27017:27017 mongo:7
docker exec -i imin-mongo mongorestore --archive --gzip < db/im_in_mongo.archive.gz
```

也可以不匯入備份，改用腳本重新產生約 7 萬筆紀錄：`python scripts/seed_mongo_logs.py`

### 4. 安裝套件並啟動後端

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python backend/app.py
```

看到 `Open http://127.0.0.1:8000/ in your browser.` 後，用瀏覽器打開 http://127.0.0.1:8000/ 即可使用。

資料庫連線設定在 `backend/config.py`，也可以用環境變數覆寫，例如 `PG_HOST`、`PG_PORT`、`PG_DB`、`PG_USER`、`PG_PASSWORD`、`MONGO_URI`、`PORT`。

### 測試帳號

| 角色 | User ID | 密碼 |
|---|---|---|
| Admin | 10026727 | j2ueZAZaGJ |
| User | 10043837 | 33byoXfAsZuB |

也可以在登入頁自行註冊新帳號。

## 技術細節

### 系統架構

```
瀏覽器（frontend/）  ──HTTP/JSON──▶  Flask 後端（backend/）  ──▶  PostgreSQL（交易資料）
  index.html / app.js                 app.py：API 路由              USER, COURSE, CLASSROOM, ...
  sessionStorage 存 token             services/：SQL 與交易         
                                      auth.py：登入 token     ──▶  MongoDB（行為資料）
                                                                    user_actions
```

- 前端只負責畫面，所有資料都透過 `fetch()` 呼叫 `/api/...` 取得。後端回傳 JSON，不產生 HTML。
- 後端以 `threaded=True` 執行，每個請求在獨立執行緒中處理。
- `backend/db.py` 使用 `ThreadedConnectionPool`，每個請求從連線池借一條**自己的連線**，在 `with transaction()` 區塊中執行，成功則 COMMIT，發生例外則 ROLLBACK。113-1 版所有使用者共用同一條連線與 cursor，一個使用者 rollback 會連帶撤銷別人尚未 commit 的操作，這個版本修正了這個問題。

### 交易管理

- **發起讀書會**：`STUDY_EVENT` 與數筆 `STUDY_EVENT_PERIOD` 在同一個交易中新增，透過 `Create_Study_Group()`（`db/helper.sql`）。
- **註冊**：`USER` 與 `USER_ROLE` 在同一個交易中新增。
- **批次匯入課程**：整個 CSV 在一個交易中匯入；任何一列不合法，整批 ROLLBACK，一筆都不會寫入。請見 `backend/services/course_service.py` 的 `upload_courses()`。

### NoSQL 資料庫（MongoDB）

搜尋與瀏覽紀錄量大、只會新增不會修改、每種動作的欄位不同，也不需要和交易資料一起做交易管理，因此存在 MongoDB 的 `user_actions` collection：

```json
{ "user_id": 10043837, "action": "search_course", "keyword": "線性代數",
  "result_count": 9, "course_ids": [61760, 65831], "ts": "2026-11-30T21:15:02" }
{ "user_id": 10043837, "action": "view_event", "event_id": 1081, "course_id": 96050,
  "ts": "2026-11-30T21:15:40" }
```

- 寫入：`backend/mongo.py` 的 `log_action()`，在查詢課程、以課程篩選讀書會、查看讀書會詳細資訊時呼叫。寫入失敗只會印出警告，不會影響主要功能。
- 分析：`analysis/mongo_analytics.py`。

### 資料來源

- `COURSE`、`CLASSROOM`：以爬蟲取自臺大課程網（5,799 門課程、902 間教室）。
- `USER`、`STUDY_EVENT`、`STUDY_EVENT_PERIOD`、`PARTICIPATION`：隨機生成（4,000 位使用者、30 萬場讀書會、78 萬筆借用時段、87 萬筆參與紀錄）。日期已平移到 115 學年度（2026-09 至 2027-06）。
- MongoDB 行為紀錄：由 `scripts/seed_mongo_logs.py` 生成。課程熱門度呈長尾分布，期中考與期末考前及晚上的使用量較高。

## 程式說明

```
backend/
  app.py              Flask 進入點與所有 API 路由
  config.py           資料庫與伺服器設定
  db.py               PostgreSQL 連線池與 transaction()
  mongo.py            MongoDB 連線與 log_action()
  auth.py             登入 token 與權限檢查（login_required / admin_required）
  errors.py           ApiError：回傳給前端的錯誤
  services/
    user_service.py       註冊、登入、使用者資料
    event_service.py      讀書會：列表、發起、加入、退出、紀錄（含併行控制）
    course_service.py     課程查詢、管理、CSV 批次匯入（含交易管理）
    classroom_service.py  教室查詢、管理、借用狀況
frontend/
  index.html, app.js, style.css   網頁前端
db/
  im_in_115.backup        PostgreSQL 備份檔（pg_dump custom format，PostgreSQL 16）
  im_in_mongo.archive.gz  MongoDB 備份檔（mongodump archive）
  migration_115.sql       主要 SQL 腳本
  helper.sql              Create_Study_Group() 函式
analysis/                 分析 SQL、NoSQL 分析、效能比較
scripts/
  seed_mongo_logs.py      產生 MongoDB 行為紀錄
  concurrency_demo.py     併行控制示範
```

### 主要 API

| 方法 | 路徑 | 說明 |
|---|---|---|
| POST | `/api/signup`、`/api/login`、`/api/logout` | 註冊、登入、登出 |
| GET / PATCH | `/api/me` | 查看、修改個人資料 |
| GET | `/api/me/history` | 我發起與參加的讀書會 |
| GET | `/api/events?course=&page=` | 可加入的讀書會（分頁） |
| GET | `/api/events/<id>` | 讀書會詳細資訊 |
| POST | `/api/events` | 發起讀書會 |
| POST | `/api/events/<id>/join`、`/leave` | 加入、退出讀書會 |
| GET | `/api/courses?name=&instructor=` | 查詢課程 |
| GET | `/api/classrooms`、`/api/classrooms/<id>/booked?date=`、`/api/reservations?date=` | 教室與借用狀況 |
| GET / POST / PATCH / DELETE | `/api/admin/courses[...]`、`/api/admin/classrooms[...]` | Admin：課程與教室管理 |
| POST | `/api/admin/courses/upload` | Admin：CSV 批次匯入課程 |
| GET / PATCH | `/api/admin/users/<id>` | Admin：查詢、修改使用者 |
| GET | `/api/admin/events?course=`、`/api/admin/events/<id>/participants` | Admin：查詢讀書會與參與者 |

## 開發環境

- macOS、Python 3.13
  - flask 3.1.2、psycopg2-binary 2.9.10、pymongo 4.15.4、pandas 2.3.3
- PostgreSQL 16
- MongoDB 7
