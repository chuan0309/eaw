"""Daily import of civil judgments that mention a haunted house (凶宅 / 非自然死亡).

Uses the 司法院裁判書開放 API (spec 114.08.22): Auth -> JList (changes from 7 days
ago) -> JDoc per jid. The API only answers 00:00-06:00 Taiwan time.
Only judgments whose property address is written out (not masked with ○) go on
the map; the rest are listed in data/judicial_candidates.json for manual review.
Per the API terms, a judgment that is later withdrawn is removed again.
Env: JUDICIAL_USER, JUDICIAL_PASSWORD. Stdlib only.
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from lvr_import import CITY, TARGETS, locate

API = "https://data.judicial.gov.tw/jdg/api/"
STATE = os.path.join("data", "judicial_state.json")
CANDIDATES = os.path.join("data", "judicial_candidates.json")
TW = timezone(timedelta(hours=8))
REMOVED = "查無資料"
HAUNTED = re.compile(r"凶宅|兇宅|非自然(死亡|身故)")
PROPERTY_DISPUTE = re.compile(r"買賣|租賃|瑕疵|價金|減少價金|解除契約|損害賠償")
CITY_NAMES = "|".join(sorted(set(CITY.values()) | {"臺北縣", "桃園縣", "臺中縣", "臺南縣", "高雄縣"}, key=len, reverse=True))
ADDRESS = re.compile(rf"({CITY_NAMES.replace('臺', '[臺台]')})([^\s，。；、（）()]{{1,4}}?[區鄉鎮市])"
                     r"([^\s，。；、（）()○Ｏ〇]{1,25}?\d+(?:之\d+)?號(?:\d+樓(?:之\d+)?)?)")


def post(endpoint, payload, timeout=60):
    req = urllib.request.Request(API + endpoint, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8-sig"))


def judgment_url(jid):
    return "https://judgment.judicial.gov.tw/FJUD/data.aspx?ty=JD&id=" + urllib.parse.quote(jid)


def find_address(text):
    """First fully written-out address near a haunted-house mention, else ''."""
    for m in HAUNTED.finditer(text):
        window = text[max(0, m.start() - 400): m.end() + 400]
        a = ADDRESS.search(window)
        if a:
            return "".join(a.groups()).replace("台", "臺")
    return ""


def to_record(doc, address, cache):
    jid = doc["JID"]
    city = address[:3]  # every county/city name is 3 characters
    district = re.match(rf"{city}(.+?[區鄉鎮市])", address)
    district = district.group(1) if district else ""
    pos, _ = locate(city, district, address[len(city) + len(district):], cache)
    if not pos:
        return None
    court_year = f"{doc.get('JYEAR', '')}年度{doc.get('JCASE', '')}字第{doc.get('JNO', '')}號"
    reason = (f"司法院公開民事裁判（{court_year}，案由：{doc.get('JTITLE', '')}）提及本址有非自然死亡（凶宅）情事。"
              "裁判書記錄的是當事人間的糾紛，請點原始連結閱讀判決全文確認細節。")
    return {
        "id": f"jud-{jid}", "city": city, "district": district, "address": address, "doorplate_address": address,
        "lat": pos[0], "lng": pos[1], "location_accuracy": "APPROXIMATE", "incident_date": "",
        "building_type": "住宅建物", "current_status": "司法院裁判書（案發日期不詳）", "category": "其他非自然死亡",
        "reason": reason, "source": "司法院裁判書", "source_url": judgment_url(jid),
        "media_verification": "司法院裁判書開放 API", "auction_record": f"裁判字號 {court_year}",
        "db_source": "JUDICIAL_JUDGMENT",
        "history_timeline": [{"year": f"民國{doc.get('JYEAR', '')}年度", "stage": "司法院民事裁判", "detail": reason}],
    }


def main():
    now = datetime.now(TW)
    if now.hour >= 6:
        print(f"Outside the API service window (00:00-06:00 Taiwan time); now {now:%H:%M}. Skipping.")
        return
    deadline = now.replace(hour=5, minute=45)
    state = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {"seen": {}, "geo": {}}
    candidates = json.load(open(CANDIDATES, encoding="utf-8")) if os.path.exists(CANDIDATES) else []

    auth = post("Auth", {"user": os.environ["JUDICIAL_USER"], "password": os.environ["JUDICIAL_PASSWORD"]})
    token = auth.get("Token")
    if not token:
        raise SystemExit(f"Auth failed: {auth.get('error', 'no token')}")

    days = post("JList", {"token": token})
    civil = [j for d in days for j in d.get("list", []) if j.split(",")[0].endswith("V")]
    published = [r["id"][4:] for p in TARGETS for r in json.load(open(p, encoding="utf-8")) if str(r.get("id", "")).startswith("jud-")]
    queue = list(dict.fromkeys(published + civil))  # re-check what we already show, per the API terms
    print(f"{sum(len(d.get('list', [])) for d in days)} changed judgments, {len(civil)} civil; checking {len(queue)}")

    new_records, removed, checked = {}, set(), 0
    for jid in queue:
        if datetime.now(TW) >= deadline:
            print("Service window closing; stopping early.")
            break
        try:
            doc = post("JDoc", {"token": token, "j": jid})
        except Exception as e:
            print(f"  {jid}: {e}")
            continue
        checked += 1
        time.sleep(0.2)  # be gentle with the court's bandwidth
        if REMOVED in str(doc.get("error", "")):
            removed.add(jid)
            continue
        text = (doc.get("JFULLX") or {}).get("JFULLCONTENT") or ""
        if not (HAUNTED.search(text) and PROPERTY_DISPUTE.search(text)):
            state["seen"][jid] = "no"
            continue
        address = find_address(text)
        rec = to_record(doc, address, state["geo"]) if address else None
        state["seen"][jid] = "published" if rec else "candidate"
        if rec:
            new_records[rec["id"]] = rec
        elif not any(c["jid"] == jid for c in candidates):
            candidates.append({"jid": jid, "title": doc.get("JTITLE", ""), "date": doc.get("JDATE", ""),
                               "url": judgment_url(jid), "why": "address masked or not found"})

    candidates = [c for c in candidates if c["jid"] not in removed]
    for path in TARGETS:
        data = [r for r in json.load(open(path, encoding="utf-8"))
                if not (str(r.get("id", "")).startswith("jud-") and (r["id"][4:] in removed or r["id"] in new_records))]
        data.extend(new_records.values())
        json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    os.makedirs("data", exist_ok=True)
    json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(candidates, open(CANDIDATES, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"checked {checked}, published {len(new_records)}, removed {len(removed)}, candidates total {len(candidates)}")


if __name__ == "__main__":
    t = "原告向被告購買門牌號碼臺北市大安區和平東路二段100號5樓房屋，嗣發現該屋曾發生非自然死亡情事"
    assert find_address(t) == "臺北市大安區和平東路二段100號5樓", find_address(t)
    assert find_address("門牌號碼臺北市○○區○○路000號房屋曾發生非自然死亡") == ""
    main()
