"""Import haunted-house notes from MOI real-price open data (實價登錄) into public/.

Downloads every season's CSV zip, keeps sales whose 備註 says the unit had an
unnatural death (boilerplate exclusions like 「除外如：非自然身故」 are skipped),
geocodes to road level with OpenStreetMap Nominatim and merges into
public/calibrated_archive.json and public/crawler_vault_backup.json by id.
Re-runnable: seen seasons and geocodes are cached in data/lvr_cache.json.
Stdlib only.
"""
import csv
import io
import json
import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request
import zipfile

CACHE = os.path.join("data", "lvr_cache.json")
TARGETS = [os.path.join("public", "calibrated_archive.json"), os.path.join("public", "crawler_vault_backup.json")]
SOURCE_URL = "https://lvr.land.moi.gov.tw/"
UA = {"User-Agent": "eaw-lvr-import/1.0"}

CITY = {"a": "臺北市", "b": "臺中市", "c": "基隆市", "d": "臺南市", "e": "高雄市", "f": "新北市", "g": "宜蘭縣",
        "h": "桃園市", "i": "嘉義市", "j": "新竹縣", "k": "苗栗縣", "m": "南投縣", "n": "彰化縣", "o": "新竹市",
        "p": "雲林縣", "q": "嘉義縣", "t": "屏東縣", "u": "花蓮縣", "v": "臺東縣", "w": "金門縣", "x": "澎湖縣", "z": "連江縣"}

POS = re.compile(r"(有|曾|發生|屬|為)[^。；，]{0,8}(非自然(死亡|身故)|凶宅|兇宅|自殺|他殺|命案|燒炭|墜樓|跳樓)"
                 r"|(非自然(死亡|身故)|凶宅|兇宅)(之?情事|物件|案件|事件)")
NEG = re.compile(r"(無|除外|並無|未曾|沒有|未發生|非屬|排除|免除)[^。；，]{0,12}(非自然|凶宅|兇宅|自殺|命案)")


def haunted_note(note):
    for seg in re.split(r"[。；;]", note or ""):
        if POS.search(seg) and not NEG.search(seg):
            return seg.strip()
    return ""


def seasons():
    for y in range(101, time.localtime().tm_year - 1911 + 1):
        for s in range(1, 5):
            yield f"{y}S{s}"


def fetch(url, timeout=180):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def season_hits(season):
    url = f"https://plvr.land.moi.gov.tw/DownloadSeason?season={season}&type=zip&fileName=lvr_landcsv.zip"
    try:
        raw = fetch(url)
    except Exception as e:
        print(f"  {season}: download failed ({e})")
        return None
    if not raw.startswith(b"PK"):
        return None  # season not published
    hits = []
    z = zipfile.ZipFile(io.BytesIO(raw))
    for name in z.namelist():
        m = re.match(r"^([a-z])_lvr_land_a\.csv$", name)  # a = existing-home sales
        if not m:
            continue
        rows = list(csv.reader(io.TextIOWrapper(z.open(name), encoding="utf-8-sig")))
        if len(rows) < 3:
            continue
        h = rows[0]
        col = {k: h.index(k) for k in ("鄉鎮市區", "土地位置建物門牌", "交易年月日", "備註", "編號", "建物型態") if k in h}
        for r in rows[2:]:
            if len(r) <= col["備註"]:
                continue
            seg = haunted_note(r[col["備註"]])
            addr = unicodedata.normalize("NFKC", r[col["土地位置建物門牌"]]).replace("巿", "市")
            addr = re.sub(r"^(\S{2}市)\1", r"\1", addr)  # 新竹市新竹市… in district-less cities
            if not seg or "號" not in addr or "地號" in addr:  # land-only plots have no doorplate
                continue
            hits.append({"code": m.group(1), "district": r[col["鄉鎮市區"]], "address": addr,
                         "date": r[col["交易年月日"]], "note": seg, "no": r[col["編號"]],
                         "building": r[col["建物型態"]].split("(")[0] if "建物型態" in col else ""})
    return hits


def geocode(query, cache):
    if query in cache:
        return cache[query]
    time.sleep(1.1)  # Nominatim usage policy: max 1 request/second
    url = "https://nominatim.openstreetmap.org/search?format=json&countrycodes=tw&limit=1&q=" + urllib.parse.quote(query)
    try:
        data = json.loads(fetch(url, 20))
        hit = [round(float(data[0]["lat"]), 6), round(float(data[0]["lon"]), 6)] if data else None
    except Exception:
        return None  # don't cache network errors
    cache[query] = hit
    return hit


def locate(city, district, addr, cache):
    """Road/lane level is the best OSM has in Taiwan; never claim rooftop."""
    road = re.sub(r"\d+(之\d+)?號.*$", "", addr)
    road = road if re.match(r"^[\u4e00-\u9fff]{2}[縣市]", road) else f"{city}{district}{road}"
    lane_cut = re.sub(r"\d+弄$", "", road)
    road_only = re.sub(r"\d+巷.*$", "", road)
    for q in dict.fromkeys([road, lane_cut, road_only]):
        hit = geocode(q, cache)
        if hit:
            return hit, road
    return geocode(f"{city}{district}", cache), road


def to_record(h, cache):
    city = CITY[h["code"]]
    has_admin = re.match(r"^[\u4e00-\u9fff]{2}[縣市]", h["address"])  # may be a pre-2010 county name
    district = "" if h["district"] == city else h["district"]
    addr = h["address"] if has_admin else f"{city}{district}{h['address']}"
    pos, road = locate(city, h["district"], h["address"], cache)
    if not pos:
        return None
    roc = h["date"]
    when = f"民國{int(roc[:-4])}年{int(roc[-4:-2])}月" if len(roc) >= 6 else "交易時"
    reason = (f"內政部實價登錄：{addr}於{when}買賣交易時，申報備註載明「{h['note']}」。"
              "實價登錄只記錄交易，不包含案發日期與經過。")
    return {
        "id": f"lvr-{h['no'] or addr}",
        "city": city,
        "district": h["district"],
        "address": addr,
        "doorplate_address": addr,
        "lat": pos[0],
        "lng": pos[1],
        "location_accuracy": "APPROXIMATE",
        "incident_date": "",
        "building_type": h["building"] or "住宅建物",
        "current_status": "實價登錄申報（案發日期不詳）",
        "category": "其他非自然死亡",
        "reason": reason,
        "source": "內政部不動產交易實價查詢服務網",
        "source_url": SOURCE_URL,
        "media_verification": "內政部實價登錄開放資料（備註欄）",
        "auction_record": f"{when}交易申報",
        "db_source": "MOI_OPEN_DATA",
        "history_timeline": [{"year": when, "stage": "實價登錄交易申報", "detail": reason}],
    }


def main():
    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {"seasons": {}, "geo": {}}
    for season in seasons():
        if season in cache["seasons"]:
            continue
        hits = season_hits(season)
        if hits is None:
            continue
        cache["seasons"][season] = hits
        print(f"  {season}: {len(hits)} notes")
        json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)

    records = {}
    for hits in cache["seasons"].values():
        for h in hits:
            rec = to_record(h, cache["geo"])
            if rec:
                records[rec["id"]] = rec
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)

    for path in TARGETS:
        data = [r for r in json.load(open(path, encoding="utf-8")) if not str(r.get("id", "")).startswith("lvr-")]
        data.extend(records.values())
        json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print(f"{path}: {len(data)} records ({len(records)} from 實價登錄)")


if __name__ == "__main__":
    assert haunted_note("本房屋有發生事故，有非自然死亡情事。")
    assert not haunted_note("賣方免除物之瑕疵擔保責任，惟若重大瑕疵除外如：非自然身故、輻射屋。")
    assert not haunted_note("地上房屋確實無兇宅事件。")
    main()
