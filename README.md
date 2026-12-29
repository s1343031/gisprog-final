## 臺灣高速公路服務區電動車充電設施之空間分佈與服務可及性分析
---
## App 用途

讓使用者可以透過這個網頁選擇想查詢的高速公路服務區之充電站狀態，可即時查詢到不同服務區各時段的充電槍使用狀態和可使用槍數。
---
## 資料來源與授權

| 資料 | 來源與用途 | 授權 |
|---|---|---|
| 高速公路充電站基本資料、充電槍即時狀態 | [TDX 運輸資料流通服務](https://tdx.transportdata.tw/)，用於顯示充電站位置與充電槍狀態 | TDX 資料依平台標示之「國發會政府資料開放授權條款－第 1 版」提供；使用時請註明來源 |
| 服務區地圖國道路線 | [內政部國土測繪中心「國道及省道（含快速公路以上等級）道路中線」](https://data.gov.tw/dataset/73232)，篩選並標示國1、國3、國5、國6 | 政府資料開放授權條款第 1 版 |
| 間距分析路網 | [Geofabrik Taiwan 的 OpenStreetMap 匯出資料](https://download.geofabrik.de/asia/taiwan.html)，依筆記本流程整理國道主線及候選道路 | © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)；ODbL |

本專案產生的服務區間距與分析圖層，是依上述來源資料整理及計算的結果。距離分析使用的計算方式與資料時間，請以各分析檔案及程式說明為準。

## TDX 額度估算

本 App 使用全站共用快取，充電槍資料至少每 10 分鐘才向 TDX 更新一次，充電站基本資料至少每 24 小時更新一次。使用者共用同一份快取，不會因每位使用者各自開啟頁面，就各自呼叫一次 API。

以一天累計約 5 小時有人使用、每 10 分鐘更新一次估算：

- 充電槍狀態：約 30 次 API 呼叫／日
- 充電站基本資料：約 1 次 API 呼叫／日
- 合計：約 31 次／日，約 930 次／30 日



無法使用即時模式時，App將切換到快照模式，讀取本機快照。





## 資料

| 項目 | 內容 |
|---|---|
| 來源 | TDX運輸資料流動服務 |
| 網址 | `https://tdx.transportdata.tw/api-service/swagger/basic/b378d320-04a9-4fba-80b8-0df1b96dd5e8?op=get%3A%2Fv1%2FEV%2FConnectorLiveStatus%2FFreeway%2FServiceArea#/FreewayEVCharging/ParkingEV_API_NFB_ConnectorLiveStatus` |
| 授權 | 政府資料開放授權條款－第 1 版（使用時須註明來源） |
| 資料時間 | 20261214_1410 |



## 在 Codespaces 執行

1. 在 repo 頁面按 **Code → Codespaces → Create codespace on main**。
2. 等環境建好（第一次約 2–3 分鐘，會自動安裝 `requirements.txt` 的套件）。
3. 在終端機輸入：

   ```bash
   solara run app.py
   ```

4. 右下角出現提示時，按 **Open in Browser**；或到「連接埠」分頁，開啟 8765 埠。

## 修改之後

```bash
git status          # 哪些檔案被改了？
git diff            # 改了哪幾行？
git add app.py      # 只加入你確認過的檔案
git commit -m "說明你改了什麼"
git push
```

**agent 改完之後，一定先看 `git diff` 再 commit。**

## 授權

- **程式碼**（`app.py`、`Dockerfile` 等）：MIT License，見 [`LICENSE`](LICENSE)。可以自由使用、修改、公開，請保留 `LICENSE` 檔。
- **資料**（`data/youbike_sample.csv`）：取自臺北市資料大平臺，依政府資料開放授權條款－第 1 版使用，不適用 MIT。換成自己的資料後，請在上方「資料」表格寫明來源與授權。

#每月點數估算
1.假設每天有30位使用者，每人一天使用10分鐘，RENDER可能被喚醒20次(300分鐘，15分鐘休眠)。
2.即時資料預計10分鐘更新一次，在快取時間的有效範圍內，不同使用者會使用同一份資料。站點資料每天更新一次。假設每位使用者的使用時間都不相同，所以即時資料的呼叫次數也會達我預設的最大值，共計一天5小時、呼叫30次，一天的總資料量為0.55MB。
