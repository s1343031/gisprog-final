"""高速公路電動車充電樁與充電槍查詢頁面。

執行方式：solara run app.py --no-open
資料來源：data/EV_Freeway_*.parquet（使用檔名時間最新的快照）
"""

from pathlib import Path
import html
import json
import math

import ipyleaflet
import ipywidgets
import leafmap.leafmap as leafmap
import pandas as pd
import solara
import solara.server.settings
import tdx as 資料來源


資料資料夾 = Path(__file__).parent / "data"
資料檔案樣式 = "EV_Freeway_*.parquet"
站點基本資料檔 = 資料資料夾 / "station_freeway_ev.json"

# 臺灣通用電子地圖（內政部國土測繪中心 WMTS）
底圖網址 = "https://wmts.nlsc.gov.tw/wmts/EMAP/default/GoogleMapsCompatible/{z}/{y}/{x}"
底圖出處 = "臺灣通用電子地圖 © 內政部國土測繪中心"

# 快照只包含設備 ID 和即時槍況，沒有站名或座標，因此以 ID 提供查詢。
狀態名稱 = {
    1: "可使用",
    2: "使用中／佔用",
    3: "故障",
}
狀態順序 = ["可使用", "使用中／佔用", "故障", "其他／未知"]
規格名稱 = {
    1: "CCS1",
    2: "CCS2",
    3: "CHAdeMO",
    4: "Tesla TPC",
    5: "J1772（Type 1）",
    6: "Mennekes（Type 2）",
    254: "其他規格",
    255: "未知規格",
}
# assets 資料夾存在時才加入 Solara 的素材路徑。
資產路徑 = Path(__file__).parent / "assets"
if 資產路徑.is_dir():
    solara.server.settings.assets.extra_locations.append(str(資產路徑))


def 讀取最新快照(原始資料=None, 檔名=None):
    """讀取檔名時間最新的快照，並把巢狀槍況整理成一把槍一列。"""
    if 原始資料 is None:
        檔案們 = sorted(資料資料夾.glob(資料檔案樣式))
        if not 檔案們:
            raise FileNotFoundError(f"在 {資料資料夾} 找不到 {資料檔案樣式}")
        檔案 = 檔案們[-1]
        原始表 = pd.read_parquet(檔案)
        檔名 = 檔案.name
    elif isinstance(原始資料, dict):
        原始表 = pd.DataFrame([原始資料])
    else:
        原始表 = 原始資料
    槍況們 = []
    for _, 列 in 原始表.iterrows():
        槍況 = 列.get("LiveStatuses")
        if 槍況 is not None:
            槍況們.extend(槍況)

    if not 槍況們:
        raise ValueError("最新快照沒有充電槍狀態資料")

    表 = pd.DataFrame(槍況們)
    必要欄位 = ["StationID", "ChargingPointID", "ConnectorID", "ConnectorStatus", "ConnectorType"]
    for 欄位 in 必要欄位:
        if 欄位 not in 表:
            表[欄位] = None

    表["狀態"] = 表["ConnectorStatus"].map(狀態名稱).fillna("其他／未知")
    表["充電規格"] = 表["ConnectorType"].map(規格名稱).fillna("其他／未知規格")
    表["最後更新"] = pd.to_datetime(表.get("LastUpdateTime"), errors="coerce")

    抓取時間 = None
    if "抓取時間" in 原始表 and 原始表["抓取時間"].notna().any():
        抓取時間 = pd.to_datetime(原始表["抓取時間"].dropna().max())

    資料時間 = 表["最後更新"].max()
    if pd.isna(資料時間) and "UpdateTime" in 原始表:
        資料時間 = pd.to_datetime(原始表["UpdateTime"].max(), errors="coerce")

    return {
        "表": 表,
        "檔名": 檔名 or "本機快照",
        "抓取時間": 抓取時間,
        "資料時間": None if pd.isna(資料時間) else 資料時間,
    }


def 讀取站點基本資料(原始資料=None):
    """讀取站點資訊，略過沒有有效經緯度的站點。"""
    if 原始資料 is None:
        with 站點基本資料檔.open("r", encoding="utf-8") as 檔案:
            原始資料 = json.load(檔案)

    站點列 = []
    for 站點 in 原始資料.get("Stations", []):
        緯度 = pd.to_numeric(站點.get("PositionLat"), errors="coerce")
        經度 = pd.to_numeric(站點.get("PositionLon"), errors="coerce")
        if pd.isna(緯度) or pd.isna(經度) or not (-90 <= 緯度 <= 90 and -180 <= 經度 <= 180):
            continue

        站名欄位 = 站點.get("StationName") or {}
        if isinstance(站名欄位, dict):
            站名 = 站名欄位.get("Zh_tw", "未命名充電站")
        else:
            站名 = str(站名欄位)

        位置資料 = 站點.get("Location") or {}
        高速公路位置 = 位置資料.get("Freeway") or {}
        地址資料 = 位置資料.get("Address") or {}
        if isinstance(地址資料, dict):
            地址 = "".join(
                str(地址資料.get(欄位, ""))
                for 欄位 in ["City", "Town", "Road", "Lane", "Alley", "No"]
                if 地址資料.get(欄位)
            )
        else:
            地址 = ""
        if not 地址:
            地址 = (位置資料.get("Place") or {}).get("POI") or ""
        if not 地址:
            服務區名稱 = 高速公路位置.get("ServiceArea", "")
            地址 = f"未提供街道地址（位置：{服務區名稱}）" if 服務區名稱 else "未提供"

        道路名稱 = 高速公路位置.get("Road", "")
        方向文字 = f"{站名} {高速公路位置.get('ServiceArea', '')}"
        if "國道6號" in 道路名稱 or "東西向" in 方向文字:
            方向 = "東西向"
        elif any(標記 in 方向文字 for 標記 in ["北向", "北站", "北上"]):
            方向 = "北上"
        elif any(標記 in 方向文字 for 標記 in ["南向", "南站", "南下"]):
            方向 = "南下"
        else:
            方向 = "南北向共站"

        站點ID = str(站點.get("StationID", ""))

        站點列.append(
            {
                "StationID": 站點ID,
                "站名": 站名,
                "方向": 方向,
                "國道": 道路名稱,
                "地址": 地址,
                "緯度": float(緯度),
                "經度": float(經度),
                "充電樁數": 站點.get("ChargingPoints"),
                "電話": 站點.get("Telephone", "未提供"),
                "服務時間": 站點.get("ServiceTime", "未提供"),
                "停車費率": 站點.get("ParkingRate", "未提供"),
                "充電費率": 站點.get("ChargingRate", "未提供"),
            }
        )

    if not 站點列:
        raise ValueError("站點基本資料沒有可用的座標")
    return pd.DataFrame(站點列)


def 讀取本機快照資料(提醒=None):
    """讀取站點 JSON 與最新槍況 Parquet，並整理快照時間。"""
    with 站點基本資料檔.open("r", encoding="utf-8") as 檔案:
        站點原始資料 = json.load(檔案)
    return {
        "資料": 讀取最新快照(),
        "站點": 讀取站點基本資料(站點原始資料),
        "模式": "快照模式",
        "站點資料時間": 站點原始資料.get("UpdateTime"),
        "錯誤": 提醒,
    }


def 安全讀取最新快照(要求即時資料=False):
    """讀取即時資料；API 失敗時退回本機快照並標明非即時。"""
    try:
        if 要求即時資料 and 資料來源.即時模式:
            即時資料 = 資料來源.取得高速公路充電資料()
            錯誤們 = [即時資料.get("站點錯誤"), 即時資料.get("槍況錯誤")]
            錯誤 = "；".join(訊息 for 訊息 in 錯誤們 if 訊息)
            if 錯誤 or 即時資料.get("站點資料") is None or 即時資料.get("槍況資料") is None:
                原因 = 錯誤 or "TDX 沒有回傳完整資料"
                return 讀取本機快照資料(
                    f"即時 API 失敗，已改用本機快照。提醒：此為快照模式，非即時模式。原因：{原因}"
                )

            return {
                "資料": 讀取最新快照(
                    即時資料["槍況資料"],
                    檔名="TDX 高速公路充電槍即時 API",
                ),
                "站點": 讀取站點基本資料(即時資料["站點資料"]),
                "模式": "即時模式",
                "站點資料時間": None,
                "錯誤": None,
            }

        if 要求即時資料:
            return 讀取本機快照資料(
                "伺服器未以 TDX_MODE=live 啟動，無法呼叫即時 API。提醒：此為快照模式，非即時模式。"
            )
        return 讀取本機快照資料()
    except Exception as 錯誤:
        return {"資料": None, "站點": None, "模式": "快照模式", "站點資料時間": None, "錯誤": str(錯誤)}


def use_定時檢查():
    """頁面開啟時每分鐘觸發一次重繪；頁面關閉時由 Solara 停止等待。"""
    def 每分鐘觸發(cancel):
        if not 資料來源.即時模式:
            return
        while not cancel.wait(60):
            yield pd.Timestamp.now(tz="Asia/Taipei").timestamp()

    return solara.use_thread(每分鐘觸發)


def 顯示時間(時間):
    """把時間顯示成臺灣時區的易讀格式。"""
    if 時間 is None or pd.isna(時間):
        return "資料未提供"
    時間 = pd.Timestamp(時間)
    if 時間.tzinfo is None:
        時間 = 時間.tz_localize("Asia/Taipei")
    else:
        時間 = 時間.tz_convert("Asia/Taipei")
    return 時間.strftime("%Y-%m-%d %H:%M:%S")


def 計算直線距離公里(起點緯度, 起點經度, 終點緯度, 終點經度):
    """用兩個座標計算地表直線距離，單位為公里。"""
    地球半徑公里 = 6371.0088
    起點緯度弧度 = math.radians(起點緯度)
    終點緯度弧度 = math.radians(終點緯度)
    緯度差 = math.radians(終點緯度 - 起點緯度)
    經度差 = math.radians(終點經度 - 起點經度)
    a = (
        math.sin(緯度差 / 2) ** 2
        + math.cos(起點緯度弧度)
        * math.cos(終點緯度弧度)
        * math.sin(經度差 / 2) ** 2
    )
    return 2 * 地球半徑公里 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def 建立服務區距離表(站點表):
    """依地理行進順序列出同路線的相鄰服務區直線距離。"""
    可配對方向 = ["北上", "南下", "東西向", "南北向共站"]
    可計算站點 = 站點表[
        站點表["國道"].fillna("").astype(str).str.len().gt(0)
        & 站點表["方向"].isin(可配對方向)
    ]

    距離資料 = []
    for (國道, 方向), 同路線站點 in 可計算站點.groupby(["國道", "方向"]):
        if 方向 == "南下":
            站點們 = 同路線站點.sort_values("緯度", ascending=False)
        elif 方向 == "東西向":
            站點們 = 同路線站點.sort_values("經度")
        else:
            站點們 = 同路線站點.sort_values("緯度")
        站點們 = 站點們.drop_duplicates("StationID").to_dict("records")

        if len(站點們) == 1:
            距離資料.append(
                {
                    "國道": 國道,
                    "方向": 方向,
                    "起點服務區": 站點們[0]["站名"],
                    "下一個服務區": "沒有可配對的下一站",
                    "直線距離（公里）": "無法計算",
                }
            )
            continue

        for 起點, 終點 in zip(站點們, 站點們[1:]):
            距離 = 計算直線距離公里(
                起點["緯度"], 起點["經度"], 終點["緯度"], 終點["經度"]
            )
            距離資料.append(
                {
                    "國道": 國道,
                    "方向": 方向,
                    "起點服務區": 起點["站名"],
                    "下一個服務區": 終點["站名"],
                    "直線距離（公里）": round(距離, 1),
                }
            )
    return pd.DataFrame(距離資料)


@solara.component
def 摘要卡片(標題, 數值, 說明):
    with solara.Card(margin=0):
        solara.Markdown(f"**{標題}**\n\n# {數值:,}\n\n{說明}")


@solara.component
def 充電站地圖(
    站點表,
    槍況表,
    資料檔名,
    設定選擇站點,
    設定搜尋字串,
    設定選擇狀態,
    設定選擇規格,
):
    """在臺灣通用電子地圖上標示每個有座標的充電站。"""

    def 建立地圖():
        def 建立點選回呼(站點名稱):
            def 點選站點(*args, **kwargs):
                設定選擇站點(站點名稱)
                設定搜尋字串("")
                設定選擇狀態("全部狀態")
                設定選擇規格("全部規格")

            return 點選站點

        m = leafmap.Map(
            center=[站點表["緯度"].median(), 站點表["經度"].median()],
            zoom=7,
            height="540px",
            basemap=ipyleaflet.TileLayer(
                url=底圖網址,
                attribution=底圖出處,
                max_zoom=19,
                name="臺灣通用電子地圖",
            ),
            draw_control=False,
            measure_control=False,
            toolbar_control=False,
            search_control=False,
        )
        m.layers[0].name = "臺灣通用電子地圖"

        方向顏色 = {
            "北上": "#0072B2",
            "南下": "#009E73",
            "東西向": "#E69F00",
            "南北向共站": "#777777",
        }
        有槍況的站點 = set(槍況表["StationID"].dropna().astype(str))
        可使用槍數 = (
            槍況表[槍況表["狀態"] == "可使用"]
            .groupby("StationID")
            .size()
            .to_dict()
        )
        for 站點 in 站點表.itertuples(index=False):
            站名 = html.escape(str(站點.站名))
            方向 = html.escape(str(站點.方向))
            電話 = html.escape(str(站點.電話))
            服務時間 = html.escape(str(站點.服務時間))
            if str(站點.StationID) in 有槍況的站點:
                可用槍數 = f"{可使用槍數.get(站點.StationID, 0)} 把"
            else:
                可用槍數 = "無槍況資料"
            資訊 = ipywidgets.HTML(
                value=(
                    f"<div style='width:420px; max-width:420px; white-space:normal'>"
                    f"<b>{站名}</b><br>方向：{方向}<br>"
                    f"可使用槍數：{可用槍數}<br>聯絡電話：{電話}<br>"
                    f"服務時間：{服務時間}</div>"
                )
            )
            標記 = ipyleaflet.CircleMarker(
                location=(站點.緯度, 站點.經度),
                radius=8,
                color=方向顏色[站點.方向],
                weight=2,
                fill_color=方向顏色[站點.方向],
                fill_opacity=0.9,
                popup_min_width=380,
                popup_max_width=520,
                popup=資訊,
            )
            標記.on_click(建立點選回呼(str(站點.站名)))
            m.add(標記)

        m.add_legend(
            title="充電站方向",
            legend_dict={
                "充電站(北上)": "0072B2",
                "充電站(南下)": "009E73",
                "充電站(東西向)": "E69F00",
                "充電站(南北向共站)": "777777",
            },
            position="topright",
        )
        m.fit_bounds(
            [
                [站點表["緯度"].min(), 站點表["經度"].min()],
                [站點表["緯度"].max(), 站點表["經度"].max()],
            ]
        )
        return m

    m = solara.use_memo(建立地圖, dependencies=[資料檔名])
    solara.display(m)


@solara.component
def Page():
    solara.Title("高速公路電動車充電資訊")
    定時檢查結果 = use_定時檢查()
    初始模式 = "即時模式" if 資料來源.即時模式 else "快照模式"
    資料模式, 設定資料模式 = solara.use_state(初始模式)
    重新讀取次數, 設定重新讀取次數 = solara.use_state(0)
    搜尋字串, 設定搜尋字串 = solara.use_state("")
    選擇站點, 設定選擇站點 = solara.use_state("全部站點")
    選擇狀態, 設定選擇狀態 = solara.use_state("全部狀態")
    選擇規格, 設定選擇規格 = solara.use_state("全部規格")

    讀取結果 = solara.use_memo(
        lambda: 安全讀取最新快照(資料模式 == "即時模式"),
        dependencies=[重新讀取次數, 定時檢查結果.value, 資料模式],
    )
    if 讀取結果["資料"] is None:
        solara.Markdown("# 高速公路電動車充電資訊")
        solara.Error(f"讀取充電資料失敗：{讀取結果['錯誤'] or '沒有可用資料'}")
        return
    資料 = 讀取結果["資料"]
    站點表 = 讀取結果["站點"]

    表 = 資料["表"]
    可用數 = int((表["狀態"] == "可使用").sum())
    使用中數 = int((表["狀態"] == "使用中／佔用").sum())
    故障數 = int((表["狀態"] == "故障").sum())
    站點數 = int(表["StationID"].nunique())
    樁數 = int(表["ChargingPointID"].nunique())

    solara.Markdown("# 高速公路充電站資訊")
    solara.Select(
        label="資料模式",
        value=資料模式,
        values=["即時模式", "快照模式"],
        on_value=設定資料模式,
    )
    if 讀取結果["模式"] == "快照模式":
        solara.Warning("提醒：此為快照模式，非即時模式。")
    with solara.Card(margin=0):
        if 讀取結果["模式"] == "快照模式":
            solara.Markdown(
                f"### 快照資料時間\n\n"
                f"# {顯示時間(資料['抓取時間'])}\n\n"
                f"充電槍即時資料內容最後更新時間：{顯示時間(資料['資料時間'])}。"
                f"站點基本資料更新時間：{顯示時間(讀取結果['站點資料時間'])}。"
                f"來源檔案：{資料['檔名']}。"
            )
        else:
            solara.Markdown(
                f"### 本頁資料取得時間\n\n"
                f"# {顯示時間(資料['抓取時間'])}\n\n"
                f"以上時間為這份資料被擷取的時間（臺灣時間）。"
                f"資料內容最後更新時間：{顯示時間(資料['資料時間'])}。來源：{資料['檔名']}。"
            )
    if 讀取結果["錯誤"]:
        solara.Warning(讀取結果["錯誤"])

    with solara.ColumnsResponsive(5, medium=3):
        摘要卡片("充電站", 站點數, "依站點 ID 計算")
        摘要卡片("充電樁", 樁數, "依充電樁 ID 計算")
        摘要卡片("充電槍", len(表), "快照中的槍數")
        摘要卡片("可使用", 可用數, "目前可提供充電")
        摘要卡片("使用中／佔用", 使用中數, "目前無法提供使用")
    solara.Markdown(f"故障槍數：**{故障數:,}**　·　狀態不明：**{int((表['狀態'] == '其他／未知').sum()):,}**")

    solara.Markdown("## 服務區地圖")
    solara.Markdown("###點選地圖上的圓點，可查看站點資訊，並顯示該站所有狀態的充電槍。")
    充電站地圖(
        站點表,
        表,
        資料["檔名"],
        設定選擇站點,
        設定搜尋字串,
        設定選擇狀態,
        設定選擇規格,
    )

    站點選項 = sorted(站點表["站名"].dropna().astype(str).unique().tolist())
    with solara.Row():
        solara.Select(
            label="站點",
            value=選擇站點,
            values=["全部站點", *站點選項],
            on_value=設定選擇站點,
        )
        solara.Select(
            label="槍狀態",
            value=選擇狀態,
            values=["全部狀態", *狀態順序],
            on_value=設定選擇狀態,
        )
        規格選項 = sorted(表["充電規格"].dropna().unique().tolist())
        solara.Select(
            label="充電規格",
            value=選擇規格,
            values=["全部規格", *規格選項],
            on_value=設定選擇規格,
        )
        solara.Button("重新讀取資料", on_click=lambda: 設定重新讀取次數(重新讀取次數 + 1))
        solara.InputText(
            label="搜尋站點／充電樁／充電槍 ID",
            value=搜尋字串,
            on_value=設定搜尋字串,
        )

    solara.Markdown("## 基本資訊")
    if 選擇站點 == "全部站點":
        solara.Info("請從地圖點選充電站，或使用上方站點選單選擇站點。")
    else:
        站點基本資訊 = 站點表[站點表["站名"] == 選擇站點]
        if 站點基本資訊.empty:
            solara.Warning("找不到所選站點的基本資料。")
        else:
            站點資料 = 站點基本資訊.iloc[0]
            with solara.Card(margin=0):
                solara.Markdown(
                    f"**充電站：** {站點資料['站名']}\n\n"
                    f"**地址：** {站點資料['地址']}\n\n"
                    f"**停車費率：** {站點資料['停車費率']}\n\n"
                    f"**充電費率：**\n\n{站點資料['充電費率']}"
                )

    篩選表 = 表.copy()
    if 選擇站點 != "全部站點":
        選擇站點ID = 站點表.loc[站點表["站名"] == 選擇站點, "StationID"].astype(str)
        篩選表 = 篩選表[篩選表["StationID"].astype(str).isin(選擇站點ID)]
    if 搜尋字串.strip():
        關鍵字 = 搜尋字串.strip().casefold()
        符合 = pd.Series(False, index=篩選表.index)
        for 欄位 in ["StationID", "ChargingPointID", "ConnectorID"]:
            符合 |= 篩選表[欄位].fillna("").astype(str).str.casefold().str.contains(關鍵字, regex=False)
        篩選表 = 篩選表[符合]
    if 選擇狀態 != "全部狀態":
        篩選表 = 篩選表[篩選表["狀態"] == 選擇狀態]
    if 選擇規格 != "全部規格":
        篩選表 = 篩選表[篩選表["充電規格"] == 選擇規格]
    solara.Markdown(f"## 充電槍　（符合 {len(篩選表):,} 把）")
    if 篩選表.empty:
        solara.Warning("找不到符合條件的充電槍，請調整搜尋文字或篩選條件。")
    else:
        顯示表 = 篩選表[
            [
                "StationID",
                "ChargingPointID",
                "ConnectorID",
                "狀態",
                "充電規格",
                "最後更新",
            ]
        ].rename(
            columns={
                "StationID": "充電站 ID",
                "ChargingPointID": "充電樁 ID",
                "ConnectorID": "充電槍 ID",
                "最後更新": "槍況更新時間",
            }
        )
        顯示表["槍況更新時間"] = 顯示表["槍況更新時間"].map(顯示時間)
        顯示表 = 顯示表.sort_values(["充電站 ID", "充電樁 ID", "充電槍 ID"])
        solara.DataFrame(顯示表.reset_index(drop=True), items_per_page=20)

    solara.Markdown(
        "資料來源：TDX 運輸資料流通服務 － 高速公路充電槍即時狀態與充電站基本資料。"
        ""
        "「可使用」僅表示槍況回報可用，實際能否停車仍以現場與業者資訊為準。"
    )

    solara.Markdown("## 同國道、同方向服務區距離")
    solara.Markdown("下表依行進方向列出相鄰服務區的座標直線距離；這不是沿國道行駛里程。")
    距離表 = 建立服務區距離表(站點表)
    if 距離表.empty:
        solara.Warning("目前沒有可計算的同國道、同方向服務區配對。")
    else:
        solara.DataFrame(距離表, items_per_page=20)
