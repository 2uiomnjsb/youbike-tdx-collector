"""GitHub Actions 用的 TDX 即時車位收集器(只用 Python 標準函式庫,不用 pip install)。

每次執行:抓一次臺中市即時車位 → 只留試辦範圍內的站 → 附加到 data/availability/<日期>.csv
站點清單存在 data/stations.csv,每天更新一次。
金鑰從環境變數 TDX_CLIENT_ID / TDX_CLIENT_SECRET 讀取(GitHub Secrets 提供)。
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
STATIONS_CSV = DATA / "stations.csv"
TZ = timezone(timedelta(hours=8))  # 臺灣時間,無日光節約

CITY = os.getenv("TDX_CITY", "Taichung")
AREA = os.getenv("TDX_AREA", "24.1497,120.6843,1.5")  # 緯度,經度,半徑公里
AUTH_URL = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
API_BASE = "https://tdx.transportdata.tw/api/basic/v2/Bike"
STATION_FIELDS = ["uid", "name", "lat", "lon", "capacity"]
SNAP_FIELDS = ["uid", "ts", "bikes", "docks", "status", "src_updated"]


def http(url: str, data: bytes | None = None, headers: dict | None = None) -> bytes:
    h = {"Accept-Encoding": "gzip", **(headers or {})}
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=30) as r:
                body = r.read()
                return gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:  # 超過頻率限制,稍候重試
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise RuntimeError("unreachable")


def get_token(cid: str, secret: str) -> str:
    body = urllib.parse.urlencode({"grant_type": "client_credentials",
                                   "client_id": cid, "client_secret": secret}).encode()
    j = json.loads(http(AUTH_URL, body, {"Content-Type": "application/x-www-form-urlencoded"}))
    return j["access_token"]


def api(path: str, token: str) -> list[dict]:
    url = f"{API_BASE}/{path}/City/{CITY}?%24format=JSON"
    return json.loads(http(url, headers={"authorization": f"Bearer {token}"}))


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def clean_name(name: str) -> str:
    for p in ("YouBike2.0_", "YouBike1.0_", "YouBike2.0 ", "YouBike_"):
        if name.startswith(p):
            return name[len(p):]
    return name


def parse_stations(raw: list[dict], area: str = AREA) -> list[dict]:
    lat0 = lon0 = km = None
    if area.strip():
        lat0, lon0, km = (float(x) for x in area.split(","))
    out = []
    for d in raw:
        pos, nm = d.get("StationPosition") or {}, d.get("StationName") or {}
        lat, lon = pos.get("PositionLat"), pos.get("PositionLon")
        if lat is None or lon is None:
            continue
        if km is not None and haversine_km(lat0, lon0, float(lat), float(lon)) > km:
            continue
        out.append({"uid": d["StationUID"], "name": clean_name(nm.get("Zh_tw") or nm.get("En") or d["StationUID"]),
                    "lat": float(lat), "lon": float(lon), "capacity": int(d.get("BikesCapacity") or 0)})
    return out


def iso_to_epoch(s: str | None, default: int) -> int:
    if not s:
        return default
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def parse_availability(raw: list[dict], keep: set[str], now: int) -> list[dict]:
    rows = []
    for d in raw:
        if d.get("StationUID") not in keep:
            continue
        rows.append({"uid": d["StationUID"], "ts": now,
                     "bikes": int(d.get("AvailableRentBikes") or 0),
                     "docks": int(d.get("AvailableReturnBikes") or 0),
                     "status": int(d.get("ServiceStatus", 1)),
                     "src_updated": iso_to_epoch(d.get("SrcUpdateTime") or d.get("UpdateTime"), now)})
    return rows


def stations_stale(now: int) -> bool:
    return not STATIONS_CSV.exists() or now - STATIONS_CSV.stat().st_mtime > 86400


def write_csv(path: Path, rows: list[dict], fields: list[str], append: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or not append
    with open(path, "a" if append else "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerows(rows)


def main() -> int:
    cid, secret = os.getenv("TDX_CLIENT_ID", ""), os.getenv("TDX_CLIENT_SECRET", "")
    if not cid or not secret:
        print("缺少 TDX_CLIENT_ID / TDX_CLIENT_SECRET(請到 repo 的 Settings → Secrets 設定)")
        return 1
    now = int(time.time())
    token = get_token(cid, secret)
    if stations_stale(now):
        st = parse_stations(api("Station", token))
        if not st:
            print(f"TDX_AREA={AREA} 範圍內沒有站點")
            return 1
        write_csv(STATIONS_CSV, st, STATION_FIELDS, append=False)
        print(f"更新站點清單:{len(st)} 站")
    with open(STATIONS_CSV, encoding="utf-8") as f:
        keep = {r["uid"] for r in csv.DictReader(f)}
    rows = parse_availability(api("Availability", token), keep, now)
    day = datetime.fromtimestamp(now, TZ).strftime("%Y-%m-%d")
    write_csv(DATA / "availability" / f"{day}.csv", rows, SNAP_FIELDS, append=True)
    print(f"{datetime.fromtimestamp(now, TZ):%Y-%m-%d %H:%M} 收集 {len(rows)} 站")
    return 0


if __name__ == "__main__":
    sys.exit(main())
