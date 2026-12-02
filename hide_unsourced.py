"""Move case records that have no verifiable source link out of public/.

Hidden records go to data/hidden_unsourced.json (not served), so nothing is deleted.
A merged location keeps only its sub-cases that have a link. Re-runnable.
"""
import json
import os
import re

PUBLIC = "public"
HIDDEN = os.path.join("data", "hidden_unsourced.json")
COUNT_NOTE = re.compile(r"\s*（系統已自動比對整合本路段／社區共\s*\d+\s*筆歷年事故紀錄）")


def has_url(r):
    url = str(r.get("source_url") or "")
    return url.startswith("http") and "/search?" not in url  # a search page is not a source


def norm(text):
    return COUNT_NOTE.sub("", str(text or "")).strip()


def clean(rec):
    """Return (kept_record_or_None, hidden_parts)."""
    subs = rec.get("merged_cases") or []
    if not subs:
        return (rec, []) if has_url(rec) else (None, [rec])
    keep = [s for s in subs if has_url(s)]
    if not keep:
        return None, [rec]
    if len(keep) == len(subs):
        return rec, []
    dropped = [s for s in subs if not has_url(s)]
    out = dict(rec)
    if not has_url(rec):  # primary fields came from a dropped sub-case
        first = keep[0]
        out.update({k: first[k] for k in ("id", "incident_date", "category", "reason", "source", "source_url", "db_source") if k in first})
        out["address"] = first.get("original_address", out.get("address"))
    kept_reasons = {norm(s.get("reason")) for s in keep}
    out["history_timeline"] = [t for t in rec.get("history_timeline") or [] if norm(t.get("detail")) in kept_reasons]
    out["merged_cases"] = keep
    out["merged_count"] = len(keep)
    note = f"（系統已自動比對整合本路段／社區共 {len(keep)} 筆歷年事故紀錄）" if len(keep) > 1 else ""
    out["reason"] = norm(out.get("reason")) + ("\n" + note if note else "")
    return out, [dict(rec, merged_cases=dropped)]


def clean_list(records, hidden):
    kept = []
    for r in records:
        k, h = clean(r)
        hidden.extend(h)
        if k:
            kept.append(k)
    return kept


def cat_counts(lst):
    out = {"ALL": len(lst), "刑事命案": 0, "輕生事故": 0, "意外身亡": 0, "法拍與其他": 0}
    for r in lst:
        out[r.get("category") if r.get("category") in out else "法拍與其他"] += 1
    return out


def main():
    hidden = json.load(open(HIDDEN, encoding="utf-8")) if os.path.exists(HIDDEN) else []
    lists = {}
    for name in ("calibrated_archive.json", "crawler_vault_backup.json", "jp_verified_archive.json"):
        path = os.path.join(PUBLIC, name)
        before = json.load(open(path, encoding="utf-8"))
        lists[name] = clean_list(before, hidden)
        json.dump(lists[name], open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print(f"{name}: {len(before)} -> {len(lists[name])}")

    tw, jp = lists["crawler_vault_backup.json"], lists["jp_verified_archive.json"]
    boot_path = os.path.join(PUBLIC, "initial_boot_records.json")
    boot = json.load(open(boot_path, encoding="utf-8"))
    boot.update({
        "records": tw[:200] + jp[:200],
        "isPartialInitial": len(tw) + len(jp) > 400,
        "totalCount": len(tw) + len(jp),
        "categoryCounts": cat_counts(tw + jp),
        "countryCategoryCounts": {"TW": cat_counts(tw), "JP": cat_counts(jp)},
    })
    json.dump(boot, open(boot_path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))

    os.makedirs("data", exist_ok=True)
    json.dump(hidden, open(HIDDEN, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"hidden total: {len(hidden)} -> {HIDDEN}")


if __name__ == "__main__":
    main()
