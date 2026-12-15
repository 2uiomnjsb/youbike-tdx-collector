# YouBike 即時車位收集器

用 GitHub Actions 每 5 分鐘向交通部 TDX 抓一次臺中市公共自行車即時車位,只保留試辦範圍(預設中心 24.1497,120.6843、半徑 1.5 公里)內的站點,存成 CSV。

- `data/stations.csv`:站點清單(每天更新一次)
- `data/availability/YYYY-MM-DD.csv`:每次收集的車位快照,欄位 `uid, ts, bikes, docks, status, src_updated`(時間為 epoch 秒)

資料來源:交通部運輸資料流通服務平臺(TDX)公共自行車即時車位資料,依政府資料開放授權條款第 1 版使用。
