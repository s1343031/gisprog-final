"""高速公路電動車充電樁與充電槍查詢頁面。

執行方式：solara run app.py --no-open
資料來源：data/EV_Freeway_*.parquet（使用檔名時間最新的快照）
"""

from pathlib import Path
from functools import lru_cache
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
國道路線圖層檔 = 資料資料夾 / "freeway_routes.geojson"
地圖元件版本 = Path(__file__).stat().st_mtime_ns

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
            if (
                即時資料.get("站點資料") is None
                or 即時資料.get("槍況資料") is None
                or not 即時資料.get("槍況由TDX")
            ):
                原因 = 錯誤 or "TDX 沒有回傳完整資料"
                return 讀取本機快照資料(
                    f"即時 API 失敗，已改用本機快照。提醒：此為快照模式，非即時模式。原因：{原因}"
                )

            槍況原始資料 = dict(即時資料["槍況資料"])
            槍況原始資料["抓取時間"] = 即時資料["抓取時間"]
            目前模式 = "快照模式" if 錯誤 else "即時模式"
            if 錯誤:
                錯誤 = (
                    "TDX 即時更新失敗，已改用伺服器保留的最近一次成功資料；"
                    f"這不是目前即時狀態。原因：{錯誤}"
                )
            return {
                "資料": 讀取最新快照(
                    槍況原始資料,
                    檔名="最近一次抓取資料" if 錯誤 else "TDX 高速公路充電槍即時 API",
                ),
                "站點": 讀取站點基本資料(即時資料["站點資料"]),
                "模式": 目前模式,
                "站點資料時間": 即時資料.get("站點抓取時間"),
                "錯誤": 錯誤,
            }

        if 要求即時資料:
            return 讀取本機快照資料(
                "伺服器未以 TDX_MODE=live 啟動，無法呼叫即時 API。提醒：此為快照模式，非即時模式。"
            )
        最近成功資料 = 資料來源.取得最近成功的高速公路充電資料()
        if 最近成功資料 is not None:
            槍況原始資料 = dict(最近成功資料["槍況資料"])
            槍況原始資料["抓取時間"] = 最近成功資料["抓取時間"]
            return {
                "資料": 讀取最新快照(
                    槍況原始資料,
                    檔名="最近一次抓取資料",
                ),
                "站點": 讀取站點基本資料(最近成功資料["站點資料"]),
                "模式": "快照模式",
                "站點資料時間": 最近成功資料.get("站點抓取時間"),
                "錯誤": None,
            }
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
def 摘要卡片(標題, 數值, 說明, 狀態樣式=None):
    卡片樣式 = ["ev-metric-card"]
    if 狀態樣式:
        卡片樣式.append(f"ev-metric-{狀態樣式}")
    with solara.Card(margin=0, classes=卡片樣式):
        solara.Markdown(f"**{標題}**\n\n# {數值:,}\n\n{說明}")


@solara.component
def 充電站地圖(
    站點表,
    槍況表,
    資料檔名,
    設定選擇站點,
    設定選擇狀態,
    設定選擇規格,
):
    """在臺灣通用電子地圖上標示每個有座標的充電站。"""

    def 建立地圖():
        def 建立點選回呼(站點名稱):
            def 點選站點(*args, **kwargs):
                設定選擇站點(站點名稱)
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
        m.layout.width = "100%"
        m.layout.margin = "0"
        m.layers[0].name = "臺灣通用電子地圖"

        with 國道路線圖層檔.open("r", encoding="utf-8") as 檔案:
            國道路線圖層資料 = json.load(檔案)
        國道路線顏色 = {
            "國道1號": "#D55E00",
            "國道3號": "#0072B2",
            "國道5號": "#CC79A7",
            "國道6號": "#E69F00",
        }
        國道路線圖層們 = {}
        國道路線範圍 = {}
        for 國道名稱, 路線顏色 in 國道路線顏色.items():
            單一路線資料 = {
                "type": "FeatureCollection",
                "features": [
                    feature
                    for feature in 國道路線圖層資料["features"]
                    if feature["properties"].get("路線") == 國道名稱
                ],
            }
            路線圖層 = ipyleaflet.GeoJSON(
                data=單一路線資料,
                name=國道名稱,
                style={"color": 路線顏色, "weight": 4, "opacity": 0.9},
            )
            國道路線圖層們[國道名稱] = 路線圖層
            路線座標們 = [
                座標
                for feature in 單一路線資料["features"]
                for 座標 in feature["geometry"]["coordinates"]
            ]
            國道路線範圍[國道名稱] = [
                [
                    min(座標[1] for 座標 in 路線座標們),
                    min(座標[0] for 座標 in 路線座標們),
                ],
                [
                    max(座標[1] for 座標 in 路線座標們),
                    max(座標[0] for 座標 in 路線座標們),
                ],
            ]
            m.add(路線圖層)
        底圖圖層 = m.layers[0]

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
        站點標記們 = []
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
            站點標記們.append((標記, str(站點.國道), str(站點.方向)))

        國道選擇器 = ipywidgets.Dropdown(
            options=["全部國道", *國道路線顏色],
            value="全部國道",
            description="國道",
            layout=ipywidgets.Layout(width="220px"),
        )
        方向選擇器 = ipywidgets.Dropdown(
            options=["全部方向", "北上", "南下", "東西向"],
            value="全部方向",
            description="方向",
            layout=ipywidgets.Layout(width="220px"),
        )
        方向錯誤提示 = ipywidgets.HTML(value="")
        方向錯誤提示序號 = [0]

        def 更新地圖篩選(change=None):
            選擇國道 = 國道選擇器.value
            選擇方向 = 方向選擇器.value
            if 選擇國道 in ["國道1號", "國道3號", "國道5號"] and 選擇方向 == "東西向":
                方向錯誤提示序號[0] += 1
                動畫名稱 = f"ev-direction-warning-{方向錯誤提示序號[0]}"
                方向錯誤提示.value = (
                    f"<style>@keyframes {動畫名稱} "
                    "{0%, 88% {opacity: 1;} 100% {opacity: 0; visibility: hidden;}}</style>"
                    f"<div style='background:#fff1f0;color:#a8071a;border:1px solid #ffa39e;"
                    f"border-radius:6px;padding:10px 14px;box-shadow:0 1px 5px #888;"
                    f"animation:{動畫名稱} 30s linear forwards;'>"
                    f"錯誤：{選擇國道}沒有東西向充電站，請選擇其他方向。</div>"
                )
            else:
                方向錯誤提示.value = ""
            顯示路線圖層們 = [
                路線圖層
                for 國道名稱, 路線圖層 in 國道路線圖層們.items()
                if 選擇國道 == "全部國道" or 國道名稱 == 選擇國道
            ]
            顯示站點標記們 = [
                標記
                for 標記, 國道名稱, 方向名稱 in 站點標記們
                if (選擇國道 == "全部國道" or 國道名稱 == 選擇國道)
                and (
                    選擇方向 == "全部方向"
                    or 方向名稱 == 選擇方向
                    or (選擇方向 in ["北上", "南下"] and 方向名稱 == "南北向共站")
                )
            ]
            # 一次以新國道的路線與服務區標記取代舊圖層，避免切換時殘留上一條國道。
            m.layers = tuple([底圖圖層, *顯示路線圖層們, *顯示站點標記們])
            if 選擇國道 == "全部國道":
                m.fit_bounds(
                    [
                        [站點表["緯度"].min(), 站點表["經度"].min()],
                        [站點表["緯度"].max(), 站點表["經度"].max()],
                    ]
                )
            else:
                m.fit_bounds(國道路線範圍[選擇國道])

        國道選擇器.observe(更新地圖篩選, names="value")
        方向選擇器.observe(更新地圖篩選, names="value")
        更新地圖篩選()
        地圖篩選控制 = ipywidgets.VBox(
            [
                ipywidgets.HTML("<div style='font-weight:700;color:#173451;margin:0 0 4px'>篩選地圖</div>"),
                國道選擇器,
                方向選擇器,
            ],
            layout=ipywidgets.Layout(
                width="252px",
                padding="10px",
                border="1px solid #d7e1ea",
                background_color="white",
            ),
        )
        m.add_control(ipyleaflet.WidgetControl(widget=地圖篩選控制, position="topleft"))
        m.add_control(ipyleaflet.WidgetControl(widget=方向錯誤提示, position="bottomleft"))

        m.add_control(ipyleaflet.LayersControl(position="bottomright"))
        m.fit_bounds(
            [
                [站點表["緯度"].min(), 站點表["經度"].min()],
                [站點表["緯度"].max(), 站點表["經度"].max()],
            ]
        )
        地圖圖例 = ipywidgets.HTML(
            value=(
                "<div style='width:220px;background:#fffffff5;padding:11px 13px;border-radius:10px;"
                "box-shadow:0 3px 12px #12331a;font:13px/1.8 sans-serif;color:#173451;border:1px solid #d7e1ea'>"
                "<b>國道路線與方向</b><br>"
                "<span style='color:#D55E00'>━━</span> 國道1號　"
                "<span style='color:#0072B2'>━━</span> 國道3號<br>"
                "<span style='color:#CC79A7'>━━</span> 國道5號　"
                "<span style='color:#E69F00'>━━</span> 國道6號<br>"
                "<span style='color:#0072B2'>●</span> 北上<br>"
                "<span style='color:#009E73'>●</span> 南下<br>"
                "<span style='color:#E69F00'>●</span> 東西向<br>"
                "<span style='color:#777777'>●</span> 南北向共站"
                "</div>"
            ),
            layout=ipywidgets.Layout(width="244px"),
        )
        m.add_control(ipyleaflet.WidgetControl(widget=地圖圖例, position="topright"))
        return m

    m = solara.use_memo(建立地圖, dependencies=[資料檔名, 地圖元件版本])
    solara.display(m)


@lru_cache(maxsize=64)
def 讀取分析CSV(檔名):
    """讀取 notebook 已產生的靜態分析表，避免每次頁面更新都重讀檔案。"""
    return pd.read_csv(資料資料夾 / 檔名, encoding="utf-8-sig")


@lru_cache(maxsize=16)
def 讀取分析GeoJSON(檔名):
    """讀取 notebook 已產生的靜態空間分析結果。"""
    with (資料資料夾 / 檔名).open("r", encoding="utf-8") as 檔案:
        return json.load(檔案)


def 分析國道標籤(國道):
    return f"國道{str(國道).removeprefix('國道').removesuffix('號')}號"


@solara.component
def 服務區間距分析地圖():
    def 建立地圖():
        縣市資料 = 讀取分析GeoJSON("counties.geojson")
        淺色底圖資料 = 讀取分析GeoJSON("light_base.json")
        主線資料 = 讀取分析GeoJSON("mainline_counties.geojson")["features"]
        起點首站資料 = 讀取分析GeoJSON("start_to_first.geojson")["features"]
        候選接駁資料 = 讀取分析GeoJSON("service_area_ramps.geojson")
        代表站表 = 讀取分析CSV("directional_sites.csv")

        m = leafmap.Map(
            center=[23.8, 121],
            zoom=7,
            height="560px",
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
        m.layout.width = "85%"
        m.layout.margin = "0"
        底圖圖層 = m.layers[0]
        道路河川圖徵 = []
        for 路段 in 淺色底圖資料["rivers"]:
            道路河川圖徵.append(
                {
                    "type": "Feature",
                    "properties": {"類型": "河川"},
                    "geometry": {"type": "LineString", "coordinates": [[經度, 緯度] for 緯度, 經度 in 路段]},
                }
            )
        道路外框圖徵 = []
        道路內線圖徵 = []
        for 路段 in 淺色底圖資料["roads"]:
            幾何 = {"type": "LineString", "coordinates": [[經度, 緯度] for 緯度, 經度 in 路段]}
            道路外框圖徵.append({"type": "Feature", "properties": {"類型": "道路外框"}, "geometry": 幾何})
            道路內線圖徵.append({"type": "Feature", "properties": {"類型": "道路內線"}, "geometry": 幾何})
        道路河川圖徵.extend(道路外框圖徵)
        道路河川圖徵.extend(道路內線圖徵)

        def 道路河川樣式(feature):
            類型 = feature["properties"]["類型"]
            if 類型 == "河川":
                return {"color": "#87c7e2", "weight": 1.7, "opacity": 1}
            if 類型 == "道路外框":
                return {"color": "#cfcbc3", "weight": 2.5, "opacity": 1}
            return {"color": "#ffffff", "weight": 1.35, "opacity": 1}

        道路河川圖層 = ipyleaflet.GeoJSON(
            data={"type": "FeatureCollection", "features": 道路河川圖徵},
            name="主要道路與河川",
            style_callback=道路河川樣式,
        )
        縣市界圖層 = ipyleaflet.GeoJSON(
            data=縣市資料,
            name="縣市界",
            style={"color": "#45556b", "weight": 1, "fill": False, "fillOpacity": 0},
        )
        城鎮標記 = []
        for 緯度, 經度, 城鎮名稱, _ in 淺色底圖資料["cities"]:
            城鎮標記.append(
                ipyleaflet.Marker(
                    location=(緯度, 經度),
                    icon=ipyleaflet.DivIcon(
                        html=(
                            "<div style='font:600 13px sans-serif;color:#526772;"
                            "text-shadow:0 0 4px white;white-space:nowrap'>"
                            f"{html.escape(str(城鎮名稱))}</div>"
                        ),
                        icon_size=(65, 20),
                        icon_anchor=(28, 10),
                    ),
                    interactive=False,
                )
            )
        城鎮地名圖層 = ipyleaflet.LayerGroup(layers=tuple(城鎮標記), name="城鎮地名")

        間距顏色 = {"短間距": "#128448", "中間距": "#ed870c", "長間距": "#cf303d"}
        間距路線們 = []
        for feature in 主線資料:
            屬性 = feature["properties"]
            國道 = str(屬性["國道"])
            方向 = 屬性["方向"]
            距離 = float(屬性["主線km"])
            popup = ipywidgets.HTML(
                value=(
                    f"<b>國道{國道}號 {html.escape(方向)}</b><br>"
                    f"{html.escape(屬性['起點'])} → {html.escape(屬性['終點'])}<br>"
                    f"主線距離：{距離:.3f} 公里（{html.escape(屬性['分級'])}）<br>"
                    f"途經縣市：{html.escape(屬性['途經縣市'])}"
                )
            )
            座標 = feature["geometry"]["coordinates"]
            路線 = ipyleaflet.Polyline(
                locations=[(點[1], 點[0]) for 點 in 座標],
                color=間距顏色.get(屬性["分級"], "#555555"),
                weight=5,
                opacity=0.9,
                popup=popup,
                name=f"國道{國道}號｜{方向}｜{屬性['起點']}至{屬性['終點']}",
            )
            間距路線們.append((國道, 方向, 路線))

        起點首站路線們 = []
        起點標記們 = []
        for feature in 起點首站資料:
            屬性 = feature["properties"]
            國道 = str(屬性["國道"])
            方向 = 屬性["方向"]
            popup = ipywidgets.HTML(
                value=(
                    f"<b>國道{國道}號 {html.escape(方向)} 起點至第一站</b><br>"
                    f"{html.escape(屬性['起點'])} → {html.escape(屬性['終點'])}<br>"
                    f"主線距離：{float(屬性['主線km']):.3f} 公里（{html.escape(屬性['分級'])}）<br>"
                    f"途經縣市：{html.escape(屬性['途經縣市'])}"
                )
            )
            間距色 = 間距顏色.get(屬性["分級"], "#555555")
            if feature["geometry"]["type"] == "LineString":
                座標 = feature["geometry"]["coordinates"]
                路線 = ipyleaflet.Polyline(
                    locations=[(點[1], 點[0]) for 點 in 座標],
                    color=間距色,
                    weight=6,
                    opacity=0.9,
                    dash_array="9 6",
                    popup=popup,
                    name=f"國道{國道}號｜{方向}｜起點至第一站",
                )
            else:
                座標 = feature["geometry"]["coordinates"]
                路線 = ipyleaflet.CircleMarker(
                    location=(座標[1], 座標[0]),
                    radius=6,
                    color="#ffffff",
                    weight=2,
                    fill_color=間距色,
                    fill_opacity=1,
                    popup=popup,
                    name=f"國道{國道}號｜{方向}｜起點與第一站重合",
                )
            起點首站路線們.append((國道, 方向, 路線))
            起點標記們.append(
                (
                    國道,
                    方向,
                    ipyleaflet.Marker(
                        location=(float(屬性["緯度"]), float(屬性["經度"])),
                        icon=ipyleaflet.DivIcon(
                            html=(
                                "<div style='border:2px solid white;background:#173451;"
                                "color:white;text-align:center;border-radius:6px;"
                                "font:bold 14px/24px sans-serif'>起</div>"
                            ),
                            icon_size=(28, 28),
                            icon_anchor=(14, 28),
                        ),
                        popup=ipywidgets.HTML(value=popup.value),
                    ),
                )
            )

        代表站標記們 = []
        for 站點 in 代表站表.to_dict("records"):
            國道 = str(站點["國道"])
            方向 = str(站點["方向"])
            站名 = html.escape(str(站點["服務區"]))
            popup = ipywidgets.HTML(
                value=(
                    f"<b>{站名}</b><br>國道{國道}號・{html.escape(方向)}<br>"
                    f"官方里程：{float(站點['里程km']):.3f} 公里<br>"
                    f"代表充電站：{html.escape(str(站點['代表站ID']))}"
                )
            )
            標記 = ipyleaflet.CircleMarker(
                location=(float(站點["緯度"]), float(站點["經度"])),
                radius=6,
                color="#ffffff",
                weight=2,
                fill_color="#173451",
                fill_opacity=1,
                popup=popup,
            )
            代表站標記們.append((國道, 方向, 標記))

        接駁圖層 = ipyleaflet.GeoJSON(
            data=候選接駁資料,
            name="候選服務區接駁道路",
            style={"color": "#d58a23", "weight": 2, "opacity": 0.65},
        )
        國道選擇器 = ipywidgets.Dropdown(
            options=["全部國道", "國道1號", "國道3號", "國道5號"],
            value="全部國道",
            description="國道",
            layout=ipywidgets.Layout(width="230px"),
        )
        方向選擇器 = ipywidgets.Dropdown(
            options=["全部方向", "南下", "北上"],
            value="全部方向",
            description="方向",
            layout=ipywidgets.Layout(width="230px"),
        )
        顯示接駁選項 = ipywidgets.Checkbox(value=False, description="顯示候選接駁道路")
        顯示城鎮選項 = ipywidgets.Checkbox(value=False, description="顯示城鎮地名")
        顯示縣市界選項 = ipywidgets.Checkbox(value=False, description="顯示縣市界")
        分析地圖狀態 = ipywidgets.HTML(value="")

        def 更新分析地圖(change=None):
            國道值 = 國道選擇器.value
            方向值 = 方向選擇器.value
            路線圖層們 = [
                路線
                for 國道, 方向, 路線 in 間距路線們
                if (國道值 == "全部國道" or 分析國道標籤(國道) == 國道值)
                and (方向值 == "全部方向" or 方向 == 方向值)
            ]
            起點圖層們 = [
                路線
                for 國道, 方向, 路線 in 起點首站路線們
                if (國道值 == "全部國道" or 分析國道標籤(國道) == 國道值)
                and (方向值 == "全部方向" or 方向 == 方向值)
            ]
            站點圖層們 = [
                標記
                for 國道, 方向, 標記 in 代表站標記們
                if (國道值 == "全部國道" or 分析國道標籤(國道) == 國道值)
                and (方向值 == "全部方向" or 方向 == 方向值)
            ]
            起點標記圖層們 = [
                標記
                for 國道, 方向, 標記 in 起點標記們
                if (國道值 == "全部國道" or 分析國道標籤(國道) == 國道值)
                and (方向值 == "全部方向" or 方向 == 方向值)
            ]
            m.layers = tuple(
                [底圖圖層, 道路河川圖層]
                + ([縣市界圖層] if 顯示縣市界選項.value else [])
                + [*路線圖層們, *起點圖層們, *起點標記圖層們, *站點圖層們]
                + ([城鎮地名圖層] if 顯示城鎮選項.value else [])
                + ([接駁圖層] if 顯示接駁選項.value else [])
            )
            可見座標 = [
                座標
                for 圖層 in [*路線圖層們, *起點圖層們]
                for 座標 in getattr(圖層, "locations", [圖層.location] if hasattr(圖層, "location") else [])
            ]
            if 可見座標 and (國道值 != "全部國道" or 方向值 != "全部方向"):
                m.fit_bounds(
                    [
                        [min(點[0] for 點 in 可見座標), min(點[1] for 點 in 可見座標)],
                        [max(點[0] for 點 in 可見座標), max(點[1] for 點 in 可見座標)],
                    ]
                )
            else:
                m.fit_bounds([[22.33, 120.05], [25.26, 122]])
            分析地圖狀態.value = (
                f"目前顯示 {len(路線圖層們)} 段服務區間／起點路線、{len(站點圖層們)} 個代表站點。"
            )

        for 控制 in (
            國道選擇器,
            方向選擇器,
            顯示接駁選項,
            顯示城鎮選項,
            顯示縣市界選項,
        ):
            控制.observe(更新分析地圖, names="value")
        更新分析地圖()
        間距圖例 = ipywidgets.HTML(
            value=(
                "<div style='background:#fffffff5;padding:10px 12px;border-radius:10px;"
                "box-shadow:0 3px 12px #12331a;font:12px/1.55 sans-serif;color:#173451;max-width:230px;border:1px solid #d7e1ea'>"
                "<b>國道充電站｜主線間距</b><br>"
                "<span style='color:#128448'>━━</span> 短間距（小於 40 公里）<br>"
                "<span style='color:#ed870c'>━━</span> 中間距（40 至未滿 60 公里）<br>"
                "<span style='color:#cf303d'>━━</span> 長間距（60 公里以上）<br>"
                "彩色實線代表相鄰服務區的主線距離<br>"
                "<span style='color:#173451'>起 ┄</span> 國道起點至第一座服務區<br>"
                "<span style='color:#173451'>●</span> 服務區代表點<br>"
                "<small style='font-size:10px'>勾選左上方選項可切換城鎮地名、縣市界與候選接駁道路；點選路段可查看途經縣市。</small>"
                "</div>"
            ),
            layout=ipywidgets.Layout(width="245px"),
        )
        控制面板 = ipywidgets.VBox(
            [
                ipywidgets.HTML("<div style='font-weight:700;color:#173451;margin:0 0 4px'>地圖篩選</div>"),
                國道選擇器,
                方向選擇器,
                顯示城鎮選項,
                顯示縣市界選項,
                顯示接駁選項,
            ],
            layout=ipywidgets.Layout(
                width="260px",
                padding="10px",
                border="1px solid #d7e1ea",
                background_color="white",
            ),
        )
        m.add_control(ipyleaflet.WidgetControl(widget=控制面板, position="topleft"))
        m.add_control(ipyleaflet.WidgetControl(widget=分析地圖狀態, position="bottomleft"))
        m.add_control(ipyleaflet.WidgetControl(widget=間距圖例, position="bottomright"))
        m.add_control(ipyleaflet.LayersControl(position="topright"))
        m.fit_bounds([[22.33, 120.05], [25.26, 122]])
        return m

    m = solara.use_memo(建立地圖, dependencies=[地圖元件版本])
    solara.display(m)


@solara.component
def 距離間距分析頁面():
    with solara.Card(
        title="服務區間距地圖",
        margin=0,
        classes=["ev-section-card"],
    ):
        服務區間距分析地圖()


@solara.component
def Page():
    solara.Title("高速公路電動車充電資訊")
    solara.Style(
        """
        .v-application, .v-main { background: #f3f6fa !important; color: #173451; }
        .ev-hero {
            box-sizing: border-box; padding: 24px 28px; margin: 8px 0 18px;
            border-radius: 18px; color: #fff;
            background: linear-gradient(120deg, #12344f 0%, #176b72 100%);
            box-shadow: 0 8px 24px rgba(23, 52, 81, .14);
        }
        .ev-hero h1 { margin: 0 0 6px; font-size: clamp(25px, 3vw, 34px); font-weight: 750; }
        .ev-hero p { margin: 0; color: #d9f2ef; font-size: 15px; }
        .v-card.ev-metric-card, .v-card.ev-section-card {
            border: 1px solid #e1e8ef !important; border-radius: 14px !important;
            box-shadow: 0 3px 12px rgba(23, 52, 81, .055) !important;
        }
        .v-card.ev-metric-card {
            border-top: 3px solid #16877e !important; min-height: 142px;
            height: 100%; box-sizing: border-box;
        }
        .v-card.ev-metric-available { border-top-color: #16834a !important; }
        .v-card.ev-metric-busy { border-top-color: #2878b5 !important; }
        .v-card.ev-metric-fault { border-top-color: #c94343 !important; }
        .v-card.ev-metric-unknown { border-top-color: #8793a1 !important; }
        .ev-metric-card h1 {
            color: #173451; font-size: 30px !important; line-height: 1.2 !important;
            min-height: 36px; margin: 8px 0;
        }
        .ev-metric-card p { color: #64748b; }
        .v-card.ev-status-card { overflow: hidden; }
        .v-card.ev-status-live { border-left: 5px solid #16834a !important; }
        .v-card.ev-status-snapshot { border-left: 5px solid #d28a16 !important; }
        .ev-mode-pill {
            display: inline-flex; align-items: center; gap: 7px; padding: 6px 11px;
            border-radius: 999px; font-weight: 700; font-size: 14px; margin: 0 0 12px;
        }
        .ev-mode-live { background: #e7f6ee; color: #12663b; }
        .ev-mode-snapshot { background: #fff4dc; color: #875707; }
        .ev-status-grid { display: grid; grid-template-columns: repeat(auto-fit,minmax(190px,1fr)); gap: 10px; }
        .ev-status-item { padding: 10px 12px; background: #f5f8fb; border-radius: 9px; }
        .ev-status-label { display:block; color:#64748b; font-size:12px; margin-bottom:3px; }
        .ev-status-value { color:#173451; font-size:15px; font-weight:650; overflow-wrap:anywhere; }
        .ev-section-card details { border: 1px solid #e1e8ef; border-radius: 10px; padding: 10px 14px; }
        .ev-section-card summary { color:#173451; font-weight:700; cursor:pointer; }
        .ev-map-help { color:#64748b; font-size:13px; margin:0 0 8px; }
        .ev-section-card { margin: 14px 0 !important; }
        .ev-section-card .v-card-title { color: #173451; font-weight: 700; }
        .v-btn { border-radius: 9px !important; text-transform: none !important; }
        .v-field { border-radius: 9px !important; }
        .leaflet-container { border-radius: 12px; }
        .leaflet-control-layers, .leaflet-control, .leaflet-popup-content-wrapper {
            border-radius: 9px !important;
        }
        """
    )
    定時檢查結果 = use_定時檢查()
    初始模式 = "即時模式" if 資料來源.即時模式 else "快照模式"
    資料模式, 設定資料模式 = solara.use_state(初始模式)
    重新讀取次數, 設定重新讀取次數 = solara.use_state(0)
    顯示重新讀取提示, 設定顯示重新讀取提示 = solara.use_state(False)
    選擇站點, 設定選擇站點 = solara.use_state("全部站點")
    選擇狀態, 設定選擇狀態 = solara.use_state("全部狀態")
    選擇規格, 設定選擇規格 = solara.use_state("全部規格")
    排序方式, 設定排序方式 = solara.use_state("設備編號")

    def 清除篩選條件():
        設定選擇站點("全部站點")
        設定選擇狀態("全部狀態")
        設定選擇規格("全部規格")
        設定排序方式("設備編號")
        設定顯示重新讀取提示(False)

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

    solara.HTML(
        tag="header",
        classes=["ev-hero"],
        unsafe_innerHTML=(
            "<h1>高速公路電動車充電資訊</h1>"
            "<p>查看服務區充電站位置、充電槍狀態與服務區間距</p>"
        ),
    )
    狀態樣式 = "snapshot" if 讀取結果["模式"] == "快照模式" else "live"
    with solara.Card(
        title="資料狀態",
        margin=0,
        classes=["ev-section-card", "ev-status-card", f"ev-status-{狀態樣式}"],
    ):
        solara.Select(
            label="資料模式",
            value=資料模式,
            values=["即時模式", "快照模式"],
            on_value=設定資料模式,
        )
        if 讀取結果["模式"] == "快照模式":
            solara.HTML(
                tag="div",
                classes=["ev-mode-pill", "ev-mode-snapshot"],
                unsafe_innerHTML="<span>●</span> 快照模式｜資料可能不是最新",
            )
            狀態項目們 = [
                ("快照擷取時間", 顯示時間(資料["抓取時間"])),
                ("充電槍資料更新時間", 顯示時間(資料["資料時間"])),
                ("站點資料更新時間", 顯示時間(讀取結果["站點資料時間"])),
            ]
            solara.HTML(
                tag="div",
                classes=["ev-status-grid"],
                unsafe_innerHTML="".join(
                    f"<div class='ev-status-item'><span class='ev-status-label'>{html.escape(標籤)}</span>"
                    f"<span class='ev-status-value'>{html.escape(str(值))}</span></div>"
                    for 標籤, 值 in 狀態項目們
                ),
            )
        else:
            solara.HTML(
                tag="div",
                classes=["ev-mode-pill", "ev-mode-live"],
                unsafe_innerHTML="<span>●</span> 即時模式",
            )
            狀態項目們 = [
                ("本頁資料取得時間", 顯示時間(資料["抓取時間"])),
                ("充電槍資料更新時間", 顯示時間(資料["資料時間"])),
                ("資料來源", 資料["檔名"]),
            ]
            solara.HTML(
                tag="div",
                classes=["ev-status-grid"],
                unsafe_innerHTML="".join(
                    f"<div class='ev-status-item'><span class='ev-status-label'>{html.escape(標籤)}</span>"
                    f"<span class='ev-status-value'>{html.escape(str(值))}</span></div>"
                    for 標籤, 值 in 狀態項目們
                ),
            )
    if 讀取結果["錯誤"]:
        solara.Warning(讀取結果["錯誤"])

    with solara.ColumnsResponsive(3, medium=3, small=1):
        摘要卡片("充電站", 站點數, "依站點 ID 計算")
        摘要卡片("充電樁", 樁數, "依充電樁 ID 計算")
        摘要卡片("充電槍總數", len(表), "依回傳槍況列數計算")
    with solara.ColumnsResponsive(3, medium=3, small=1):
        摘要卡片("可使用", 可用數, "目前回報可使用", "available")
        摘要卡片("使用中／佔用", 使用中數, "目前無法提供使用", "busy")
        摘要卡片("故障", 故障數, "目前回報故障", "fault")

    with solara.Card(
        title="服務區地圖",
        subtitle="篩選國道與方向後，點選站點查看充電資訊",
        margin=0,
        classes=["ev-section-card"],
    ):
        solara.Markdown(
            "<div class='ev-map-help'>使用地圖左上角選擇國道與方向；點選圓點可查看站名、服務時間與可用槍數。</div>"
        )
        充電站地圖(
            站點表,
            表,
            資料["檔名"],
            設定選擇站點,
            設定選擇狀態,
            設定選擇規格,
        )

    站點選項 = sorted(站點表["站名"].dropna().astype(str).unique().tolist())
    with solara.Card(title="充電槍查詢與篩選", margin=0, classes=["ev-section-card"]):
        with solara.ColumnsResponsive(4, medium=2, small=1):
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
            solara.Select(
                label="排序",
                value=排序方式,
                values=["設備編號", "更新時間：新到舊", "更新時間：舊到新"],
                on_value=設定排序方式,
            )
        with solara.Row():
            solara.Button(
                "重新讀取資料",
                on_click=lambda: (
                    設定重新讀取次數(重新讀取次數 + 1),
                    設定顯示重新讀取提示(True),
                ),
            )
            solara.Button("清除篩選", on_click=清除篩選條件)

        solara.Markdown(
            f"**目前條件：** 站點「{選擇站點}」　·　狀態「{選擇狀態}」　·　"
            f"規格「{選擇規格}」　·　排序「{排序方式}」"
        )

    if 顯示重新讀取提示:
        solara.Info("已重新載入目前資料；即時模式依全站共用快取週期更新。")

    if 選擇站點 == "全部站點":
        solara.Info("請從地圖點選充電站，或使用上方站點選單選擇站點。")
    else:
        站點基本資訊 = 站點表[站點表["站名"] == 選擇站點]
        if 站點基本資訊.empty:
            solara.Warning("找不到所選站點的基本資料。")
        else:
            站點資料 = 站點基本資訊.iloc[0]
            with solara.Card(title="站點基本資訊", margin=0, classes=["ev-section-card"]):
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
    if 選擇狀態 != "全部狀態":
        篩選表 = 篩選表[篩選表["狀態"] == 選擇狀態]
    if 選擇規格 != "全部規格":
        篩選表 = 篩選表[篩選表["充電規格"] == 選擇規格]
    with solara.Card(
        title=f"充電槍｜符合 {len(篩選表):,} 把",
        margin=0,
        classes=["ev-section-card"],
    ):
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
            狀態標示 = {
                "可使用": "🟢 可使用",
                "使用中／佔用": "🔵 使用中／佔用",
                "故障": "🔴 故障",
                "其他／未知": "⚪ 其他／未知",
            }
            顯示表["狀態"] = 顯示表["狀態"].map(狀態標示).fillna("⚪ 其他／未知")
            顯示表["槍況更新時間"] = 顯示表["槍況更新時間"].map(顯示時間)
            顯示表 = 顯示表.sort_values(["充電站 ID", "充電樁 ID", "充電槍 ID"]).reset_index(drop=True)
            顯示表.index = range(1, len(顯示表) + 1)
            solara.DataFrame(顯示表, items_per_page=20)

    距離間距分析頁面()
    with solara.Card(title="資料來源與使用說明", margin=0, classes=["ev-section-card"]):
        solara.Details(
            summary="展開查看資料來源、資料判讀與使用限制",
            children=[
                solara.Markdown(
                    "**資料來源：**\n\n"
                    "- **充電站與充電槍資料：**[TDX 運輸資料流通服務](https://tdx.transportdata.tw/) 的高速公路充電站基本資料與充電槍狀態 API。\n"
                    "- **服務區地圖國道路線：**[政府資料開放平台「國道及省道（含快速公路以上等級）道路中線」](https://data.gov.tw/dataset/73232)；提供機關：內政部國土測繪中心；政府資料開放授權條款第 1 版。\n"
                    "- **間距分析路網、道路、河川與候選接駁道路：**[Geofabrik Taiwan 的 OpenStreetMap 匯出資料](https://download.geofabrik.de/asia/taiwan.html)，整理為 `mainline_counties.geojson`、`start_to_first.geojson`、`service_area_ramps.geojson` 與 `light_base.json`；"
                    "© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)，ODbL。\n"
                    "- **服務區里程：**參考[交通部高速公路局服務區簡介](https://www.freeway.gov.tw/Publish.aspx?cnid=2901&p=507)，整理於 `directional_sites.csv`。\n"
                    "- **縣市界：**[政府資料開放平台「鄉鎮市區界線（TWD97經緯度）」](https://data.gov.tw/dataset/7441)；提供機關：內政部國土測繪中心。\n"
                    "- **地圖背景底圖：**內政部國土測繪中心臺灣通用電子地圖 WMTS。"
                ),
                solara.Markdown(
                    "**資料判讀：**「可使用」代表資料來源回報該槍可用，實際供電、停車與營運狀況請以現場及業者公告為準。"
                    "快照模式顯示的是快照擷取時的資料，不能視為即時狀態；即時 API 失敗時，頁面會明確提示並改顯示快照資料。"
                ),
                solara.Markdown(
                    "**使用限制：**即時資料依 TDX 更新頻率與服務狀況提供；若連線或 API 更新失敗，系統會顯示最近一次成功資料或本機快照，並標示資料時間，不能視為目前即時狀態。"
                    "服務區間距地圖的主線距離與分級供空間比較參考，不代表實際行車里程、路況或行車時間。"
                ),
            ],
            expand=False,
        )
    with solara.Card(title="TDX 額度估算", margin=0, classes=["ev-section-card"]):
        solara.Markdown(
            "以每天累計 5 小時有人使用、每月 30 天估算；充電槍狀態快取 10 分鐘、站點基本資料快取 24 小時。"
            "單次 gzip 回應量以本 App 實際呼叫結果估算：即時資料約 3.4 KB、站點資料約 4 KB。\n\n"
            "**基礎服務點數公式：每月呼叫次數 ÷ 1,500 + 每月資料量（MB）÷ 150**。\n\n"
            "| 資料 | 每月呼叫次數 | 單次 gzip 資料量 | 每月資料量 | 點數計算 | 點數 |\n"
            "|---|---:|---:|---:|---|---:|\n"
            "| 充電槍即時狀態 | 6 次／小時 × 5 小時／日 × 30 日 = 900 次 | 3.4 KB = 0.0034 MB | 900 × 0.0034 = 3.06 MB | 900 ÷ 1,500 + 3.06 ÷ 150 | 0.6204 |\n"
            "| 充電站基本資料 | 1 次／日 × 30 日 = 30 次 | 4 KB = 0.004 MB | 30 × 0.004 = 0.12 MB | 30 ÷ 1,500 + 0.12 ÷ 150 | 0.0208 |\n"
            "| **合計** | **930 次** | — | **3.18 MB** | **930 ÷ 1,500 + 3.18 ÷ 150** | **約 0.6412 點（約 0.64 點／30 日）** |"
        )
