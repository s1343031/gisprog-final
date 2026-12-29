"""TDX 資料層：token 快取、全站共用的 TTL 快取、開發模式讀快照、API 失敗時保留上一次成功的資料。

這個模組在伺服器上只載入一次，所有使用者共用同一份快取：
不管有幾個人同時開著 App，同一個縣市的即時資料 10 分鐘內只會呼叫 TDX 一次。

環境變數：
- TDX_MODE：設為 live 才會呼叫 TDX；沒設（或設成其他值）就是開發模式，讀 data/snapshot/ 的快照。
- TDX_CLIENT_ID、TDX_CLIENT_SECRET：TDX 會員中心的金鑰。只放在 Codespaces secrets 或 Render 的 Environment Variables。
"""

import gzip
import json
import os
import hashlib
import threading
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

TW = ZoneInfo("Asia/Taipei")
AUTH_URL = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
API_BASE = "https://tdx.transportdata.tw/api/basic/v2/Bike"
高速公路EV_API_BASE = "https://tdx.transportdata.tw/api/basic"
快照資料夾 = Path(__file__).parent / "data" / "snapshot"
資料資料夾 = Path(__file__).parent / "data"
高速公路EV暫存檔名 = "tdx-freeway-ev-" + hashlib.sha256(
    str(Path(__file__).resolve().parent).encode()
).hexdigest()[:16] + ".json"
使用者快取目錄 = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
高速公路EV暫存檔 = 使用者快取目錄 / "gisprog-final" / 高速公路EV暫存檔名
舊高速公路EV暫存檔 = Path(tempfile.gettempdir()) / 高速公路EV暫存檔名

即時模式 = os.environ.get("TDX_MODE", "").strip().lower() == "live"
快取分鐘 = 10  # 即時資料 10 分鐘內抓過就不再呼叫（TDX 每 1 分鐘更新一次，10 分鐘是額度與即時性的取捨）
站點快取小時 = 24  # 站點位置很少變動，一天抓一次就好
失敗後等幾分鐘 = 2  # 呼叫失敗後先等 2 分鐘再試，避免每個使用者都去重試、碰到每分鐘 5 次的上限

# $select：只拿 App 用得到的欄位，傳輸量比較小（臺中市即時資料 gzip 後 29.8 KB → 19.1 KB，2026-11-19 實測）
即時欄位 = "StationUID,ServiceStatus,AvailableRentBikes,AvailableReturnBikes,SrcUpdateTime,UpdateTime"
站點欄位 = "StationUID,StationID,StationName,StationPosition,BikesCapacity"

_token = {"value": None, "expires": 0.0}
_快取 = {}  # 縣市代碼 → 這個縣市的站點、即時資料、抓取時間、錯誤訊息
_高速公路EV快取 = {}  # 全站共用的高速公路充電站與充電槍快照
_鎖 = threading.Lock()  # 同一時間只讓一個使用者去更新快取，其他人等它更新完直接用
呼叫紀錄 = []  # 這次啟動後的每一次 API 呼叫（時間、種類、狀態碼、gzip KB），用來核對會員中心的使用統計


def _取得token(重新取得=False):
    """回傳 access token；還沒過期就沿用（token 效期 24 小時，TDX 要求實作 token 快取）。"""
    if not 重新取得 and _token["value"] and time.time() < _token["expires"] - 60:
        return _token["value"]
    r = requests.post(
        AUTH_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": os.environ["TDX_CLIENT_ID"],
            "client_secret": os.environ["TDX_CLIENT_SECRET"],
        },
        timeout=30,
    )
    r.raise_for_status()
    資料 = r.json()
    _token["value"] = 資料["access_token"]
    _token["expires"] = time.time() + 資料["expires_in"]
    return _token["value"]


def _呼叫(種類, 縣市, 欄位):
    """呼叫一次 TDX（種類是 Station 或 Availability），回傳 list。401 時換新 token 再試一次，其他錯誤直接丟出。"""
    for 第幾次 in range(2):
        r = requests.get(
            f"{API_BASE}/{種類}/City/{縣市}",
            headers={"authorization": f"Bearer {_取得token(重新取得=第幾次 > 0)}", "Accept-Encoding": "gzip"},
            params={"$format": "JSON", "$select": 欄位},
            timeout=30,
        )
        紀錄 = {
            "時間": datetime.now(TW).strftime("%m-%d %H:%M:%S"),
            "種類": 種類,
            "縣市": 縣市,
            "狀態碼": r.status_code,
            "gzip_KB": round(int(r.headers.get("Content-Length", 0)) / 1024, 1),  # 扣點以 gzip 後的量計算
        }
        呼叫紀錄.append(紀錄)
        print("TDX 呼叫", 紀錄, flush=True)  # 印在終端機與 Render 的 Logs，方便核對次數
        if r.status_code == 401 and 第幾次 == 0:
            continue  # token 失效：換新的再試一次
        r.raise_for_status()
        return r.json()


def _呼叫高速公路EV(端點):
    """呼叫一次 TDX 高速公路電動車資料 API。"""
    for 第幾次 in range(2):
        r = requests.get(
            f"{高速公路EV_API_BASE}/v1/EV/{端點}",
            headers={"authorization": f"Bearer {_取得token(重新取得=第幾次 > 0)}", "Accept-Encoding": "gzip"},
            # 此 v1 ServiceArea 端點的回應是包絡物件；TDX 的 OData schema
            # 不允許選取包絡欄位，且會排除 App 必須用來配對的 StationID。
            params={"$format": "JSON"},
            timeout=30,
        )
        紀錄 = {
            "時間": datetime.now(TW).strftime("%m-%d %H:%M:%S"),
            "種類": f"v1/EV/{端點}",
            "狀態碼": r.status_code,
            "gzip_KB": round(int(r.headers.get("Content-Length", 0)) / 1024, 1),
        }
        呼叫紀錄.append(紀錄)
        print("TDX 呼叫", 紀錄, flush=True)
        if r.status_code == 401 and 第幾次 == 0:
            continue
        r.raise_for_status()
        return r.json()


def _取包絡內容(資料, 欄位):
    """從 TDX 的單筆包絡或本機快照中取出指定清單。"""
    if isinstance(資料, dict):
        return 資料.get(欄位, [])
    if isinstance(資料, list):
        if len(資料) == 1 and isinstance(資料[0], dict) and 欄位 in 資料[0]:
            return 資料[0].get(欄位, [])
        return 資料
    return []


def _讀本機站點資料():
    """即時 API 首次失敗時，以專案既有站點資料維持頁面可用。"""
    with (資料資料夾 / "station_freeway_ev.json").open("r", encoding="utf-8") as 檔案:
        return json.load(檔案)


def _讀本機槍況資料():
    """即時 API 首次失敗時，讀取最新本機 Parquet 快照。"""
    import pandas as pd

    檔案們 = sorted(資料資料夾.glob("EV_Freeway_*.parquet"))
    if not 檔案們:
        return None
    原始表 = pd.read_parquet(檔案們[-1])
    if 原始表.empty:
        return None
    列 = 原始表.iloc[0]
    return {
        "UpdateTime": 列.get("UpdateTime"),
        "SrcUpdateTime": 列.get("SrcUpdateTime"),
        "LiveStatuses": 列.get("LiveStatuses", []),
    }


def _讀取高速公路EV暫存(快取):
    """載入先前成功的 TDX 快照，讓短暫重載不會清空 TTL。"""
    使用舊暫存檔 = False
    try:
        暫存檔 = 高速公路EV暫存檔
        if not 暫存檔.exists() and 舊高速公路EV暫存檔.exists():
            暫存檔 = 舊高速公路EV暫存檔
            使用舊暫存檔 = True
        with 暫存檔.open("r", encoding="utf-8") as 檔案:
            暫存 = json.load(檔案)
        for 名稱 in ["站點", "槍況"]:
            if 暫存.get(名稱) is None:
                continue
            快取[名稱] = 暫存[名稱]
            快取[f"{名稱}抓取時間"] = datetime.fromisoformat(暫存[f"{名稱}抓取時間"])
            快取[f"{名稱}下次更新"] = datetime.fromisoformat(暫存[f"{名稱}下次更新"])
            快取[f"{名稱}錯誤"] = 暫存.get(f"{名稱}錯誤")
            快取[f"{名稱}由TDX"] = True
    except FileNotFoundError:
        return False
    except Exception as e:
        print("讀取高速公路 TDX 快取檔失敗：", repr(e), flush=True)
    return 使用舊暫存檔


def _寫入高速公路EV暫存(快取):
    """原子寫入最近成功的 TDX 回應與各自 TTL。"""
    暫存 = {}
    for 名稱 in ["站點", "槍況"]:
        if not 快取.get(f"{名稱}由TDX") or 快取.get(名稱) is None:
            continue
        暫存[名稱] = 快取[名稱]
        暫存[f"{名稱}抓取時間"] = 快取[f"{名稱}抓取時間"].isoformat()
        暫存[f"{名稱}下次更新"] = 快取[f"{名稱}下次更新"].isoformat()
        暫存[f"{名稱}錯誤"] = 快取.get(f"{名稱}錯誤")
    if not 暫存:
        return

    暫存檔路徑 = None
    try:
        高速公路EV暫存檔.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=高速公路EV暫存檔.parent, delete=False
        ) as 檔案:
            暫存檔路徑 = Path(檔案.name)
            json.dump(暫存, 檔案, ensure_ascii=False)
        os.replace(暫存檔路徑, 高速公路EV暫存檔)
    except Exception as e:
        print("寫入高速公路 TDX 快取檔失敗：", repr(e), flush=True)
        if 暫存檔路徑 is not None:
            try:
                暫存檔路徑.unlink(missing_ok=True)
            except OSError:
                pass


def _更新高速公路站點(快取, 現在):
    """站點資料每日更新一次；失敗時保留舊值或使用本機備援。"""
    if 現在 < 快取.get("站點下次更新", 現在):
        return
    try:
        回應 = _呼叫高速公路EV(
            "Station/Freeway/ServiceArea",
        )
        站點們 = _取包絡內容(回應, "Stations")
        if not 站點們:
            raise ValueError("TDX 沒有回傳高速公路站點資料")
        快取["站點"] = {"Stations": 站點們}
        快取["站點抓取時間"] = datetime.now(TW)
        快取["站點錯誤"] = None
        快取["站點由TDX"] = True
        快取["站點下次更新"] = datetime.now(TW) + timedelta(hours=站點快取小時)
    except Exception as e:
        快取["站點錯誤"] = f"站點資料更新失敗：{_錯誤說明(e)}"
        快取["站點下次更新"] = datetime.now(TW) + timedelta(minutes=失敗後等幾分鐘)
        print(快取["站點錯誤"], repr(e), flush=True)
        if "站點" not in 快取:
            快取["站點"] = _讀本機站點資料()
            快取["站點抓取時間"] = None
            快取["站點由TDX"] = False


def _更新高速公路槍況(快取, 現在):
    """槍況快照每 10 分鐘更新一次；失敗時保留最後成功資料。"""
    if 現在 < 快取.get("槍況下次更新", 現在):
        return
    try:
        回應 = _呼叫高速公路EV(
            "ConnectorLiveStatus/Freeway/ServiceArea",
        )
        包絡 = 回應[0] if isinstance(回應, list) and 回應 else 回應
        if not isinstance(包絡, dict) or not _取包絡內容(包絡, "LiveStatuses"):
            raise ValueError("TDX 沒有回傳高速公路充電槍狀態")
        快取["槍況"] = 包絡
        快取["槍況抓取時間"] = datetime.now(TW)
        快取["槍況錯誤"] = None
        快取["槍況由TDX"] = True
        快取["槍況下次更新"] = datetime.now(TW) + timedelta(minutes=快取分鐘)
    except Exception as e:
        快取["槍況錯誤"] = f"充電槍資料更新失敗：{_錯誤說明(e)}"
        快取["槍況下次更新"] = datetime.now(TW) + timedelta(minutes=失敗後等幾分鐘)
        print(快取["槍況錯誤"], repr(e), flush=True)
        if "槍況" not in 快取:
            快取["槍況"] = _讀本機槍況資料()
            快取["槍況抓取時間"] = None
            快取["槍況由TDX"] = False


def 取得高速公路充電資料():
    """回傳全站共用的高速公路充電站與槍況資料及快照時間。"""
    if not 即時模式:
        return None
    with _鎖:
        現在 = datetime.now(TW)
        使用舊暫存檔 = False
        if not _高速公路EV快取:
            使用舊暫存檔 = _讀取高速公路EV暫存(_高速公路EV快取)
        站點到期 = 現在 >= _高速公路EV快取.get("站點下次更新", 現在)
        槍況到期 = 現在 >= _高速公路EV快取.get("槍況下次更新", 現在)
        _更新高速公路站點(_高速公路EV快取, 現在)
        _更新高速公路槍況(_高速公路EV快取, 現在)
        if 站點到期 or 槍況到期 or 使用舊暫存檔:
            _寫入高速公路EV暫存(_高速公路EV快取)
        return {
            "站點資料": _高速公路EV快取.get("站點"),
            "槍況資料": _高速公路EV快取.get("槍況"),
            "站點抓取時間": _高速公路EV快取.get("站點抓取時間"),
            "抓取時間": _高速公路EV快取.get("槍況抓取時間"),
            "站點錯誤": _高速公路EV快取.get("站點錯誤"),
            "槍況錯誤": _高速公路EV快取.get("槍況錯誤"),
            "站點由TDX": _高速公路EV快取.get("站點由TDX", False),
            "槍況由TDX": _高速公路EV快取.get("槍況由TDX", False),
        }


def _讀快照(種類, 縣市):
    """開發模式：讀 data/snapshot/ 裡的原始回應（和 API 回傳的格式一樣）。"""
    檔案 = 快照資料夾 / f"{種類.lower()}_{縣市}.json.gz"
    with gzip.open(檔案, "rt", encoding="utf-8") as f:
        return json.load(f)


def _整理站點(資料):
    """站點 API 的 list → 每站一列：StationUID、站名、經度、緯度、車柱數。"""
    表 = pd.DataFrame(
        {
            "StationUID": [d["StationUID"] for d in 資料],
            "站名": [d["StationName"]["Zh_tw"].replace("YouBike2.0_", "") for d in 資料],
            "經度": [d["StationPosition"]["PositionLon"] for d in 資料],
            "緯度": [d["StationPosition"]["PositionLat"] for d in 資料],
            "車柱數": [d.get("BikesCapacity") for d in 資料],
        }
    )
    表["車柱數"] = 表["車柱數"].astype("Int64")  # 有些站沒有車柱數，用可空整數，不會變成小數
    return 表


def _整理即時(資料):
    """即時 API 的 list → 每站一列。

    彰化縣、雲林縣（Moovo）沒有 AvailableReturnBikes，可借車數為 0 的站也沒有 AvailableRentBikes，
    所以用 d.get()：缺的欄位是空值，不是 0。
    """
    表 = pd.DataFrame(
        {
            "StationUID": [d["StationUID"] for d in 資料],
            "ServiceStatus": [d.get("ServiceStatus") for d in 資料],
            "可借車": [d.get("AvailableRentBikes") for d in 資料],
            "可還空位": [d.get("AvailableReturnBikes") for d in 資料],
            "UpdateTime": [d.get("UpdateTime") for d in 資料],
        }
    )
    表[["ServiceStatus", "可借車", "可還空位"]] = 表[["ServiceStatus", "可借車", "可還空位"]].astype("Int64")
    表["UpdateTime"] = pd.to_datetime(表["UpdateTime"]).dt.tz_convert(TW)
    return 表


def 判斷狀態(表):
    """依 ServiceStatus 與車數分成四類。順序很重要：先看是否營運，再看空車，最後看滿站。"""
    狀態 = pd.Series("正常", index=表.index)
    狀態[表["可還空位"].fillna(1) == 0] = "滿站"  # 沒有可還空位資料的縣市，不會被判成滿站
    狀態[表["可借車"].fillna(0) == 0] = "空車"  # Moovo 可借車為 0 時欄位不存在，所以空值當 0
    狀態[表["ServiceStatus"].fillna(-1) != 1] = "暫停營運"  # 0 停止營運、2 暫停營運
    return 狀態


def _錯誤說明(e):
    """把例外轉成使用者看得懂的原因。"""
    if isinstance(e, requests.HTTPError):
        狀態碼 = e.response.status_code
        return {401: "HTTP 401（金鑰錯誤或 token 失效）", 429: "HTTP 429（呼叫太頻繁）"}.get(狀態碼, f"HTTP {狀態碼}")
    if isinstance(e, requests.Timeout):
        return "連線逾時"
    if isinstance(e, requests.ConnectionError):
        return "連不上 TDX"
    if isinstance(e, KeyError):
        return f"沒有設定環境變數 {e.args[0]}"
    return type(e).__name__


def _更新站點(快取, 縣市, 現在):
    """站點資料超過 24 小時才重抓；抓不到就沿用舊的，連舊的都沒有就讀快照。"""
    if "站點" in 快取 and 現在 - 快取["站點時間"] < timedelta(hours=站點快取小時):
        return
    try:
        快取["站點"] = _整理站點(_呼叫("Station", 縣市, 站點欄位))
    except Exception as e:
        print("站點資料取得失敗：", repr(e), flush=True)
        if "站點" in 快取:
            return
        快取["站點"] = _整理站點(_讀快照("Station", 縣市))
    快取["站點時間"] = 現在


def _更新即時(快取, 縣市, 現在):
    """到了下次更新時間才呼叫 API。成功就換掉舊資料；失敗就保留上一次成功的資料，並記下錯誤。"""
    if 現在 < 快取.get("下次更新", 現在):
        return
    try:
        快取["即時"] = _整理即時(_呼叫("Availability", 縣市, 即時欄位))
        快取["抓取時間"] = 現在
        快取["錯誤"] = None
        快取["下次更新"] = 現在 + timedelta(minutes=快取分鐘)
    except Exception as e:
        快取["錯誤"] = f"{現在:%H:%M} 更新失敗：{_錯誤說明(e)}"
        快取["下次更新"] = 現在 + timedelta(minutes=失敗後等幾分鐘)
        print(快取["錯誤"], repr(e), flush=True)  # 完整的錯誤只印在 Logs，畫面上顯示看得懂的原因
        if "即時" not in 快取:  # 剛啟動就失敗，手上沒有任何資料：先顯示快照，並清楚標示
            快取["即時"] = _整理即時(_讀快照("Availability", 縣市))
            快取["抓取時間"] = None


def 取得即時資料(縣市):
    """回傳一個 dict：合併好的站點表與資料時間等資訊。快取還沒過期就直接回傳，不會呼叫 API。"""
    with _鎖:
        快取 = _快取.setdefault(縣市, {})
        現在 = datetime.now(TW)
        if 即時模式:
            _更新站點(快取, 縣市, 現在)
            _更新即時(快取, 縣市, 現在)
        elif "即時" not in 快取:  # 開發模式：只讀一次快照，之後都用記憶體裡的
            快取["站點"] = _整理站點(_讀快照("Station", 縣市))
            快取["即時"] = _整理即時(_讀快照("Availability", 縣市))
            快取["抓取時間"] = None
            快取["錯誤"] = None
        即時, 站點 = 快取["即時"], 快取["站點"]
        錯誤 = 快取.get("錯誤")
        抓取時間 = 快取.get("抓取時間")
        下次更新 = 快取.get("下次更新") if 即時模式 else None

    表 = 即時.merge(站點, on="StationUID", how="left", indicator=True)
    沒有座標 = int((表["_merge"] == "left_only").sum())  # 即時資料有、站點資料沒有：新設站或代碼不一致
    表 = 表[表["_merge"] == "both"].drop(columns="_merge").reset_index(drop=True)
    表["狀態"] = 判斷狀態(表)
    return {
        "表": 表,
        "資料時間": 即時["UpdateTime"].max(),  # TDX 平臺的更新時間（不是我們抓取的時間）
        "抓取時間": 抓取時間,  # None 表示目前顯示的是快照
        "下次更新": 下次更新,
        "錯誤": 錯誤,
        "沒有座標": 沒有座標,
        "呼叫次數": len(呼叫紀錄),
    }
