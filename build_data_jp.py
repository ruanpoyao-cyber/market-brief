# -*- coding: utf-8 -*-
"""日股盤後資料產生器（Yahoo Finance Japan 核心版）→ data_jp.json。
kabutan/minkabu 已封鎖 GitHub Actions 雲端 IP；改用 Yahoo（排行頁內嵌 __PRELOADED_STATE__ JSON、不擋雲端）。
功能：漲幅前20 / 跌幅前10 / 成交額前20、日經225+TOPIX K線、Gemini 繁中新聞。
族群＝市場別（主板/標準/成長）；本版不含市值增加、業種、英文名（那些來源被擋）。lite=True。
被擋/抓不到時保留前次 data_jp.json，不覆蓋、不崩潰。
"""
import os, json, time, re, datetime as dt, urllib.request, urllib.parse
import news_feed

RETAIN_DAYS = 60
GAIN_N, TURN_N, LOSE_N = 20, 20, 10
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
YB = "https://finance.yahoo.co.jp"
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"   # 個股 60 日 K：Yahoo 圖表 API（<code>.T，含字母代號如 285A 也支援）
# 指數（2026-07-27 改）：finance.yahoo.co.jp 歷史頁已改版（Next.js RSC、伺服器端 histories 為空），舊解析失效。
# 現值=CNBC（.N225/.TOPX 真實點位，同美股端點、不擋雲端）；K 線=query1（^N225 真點位；TOPIX 用 1348.T ETF 校準）。
MK = {"東証PRM": "主板", "東証STD": "標準", "東証GRT": "成長", "東証P": "主板", "東証S": "標準", "東証G": "成長",
      "名証PRM": "主板", "名証MN": "標準", "名証NX": "成長", "札証": "札證", "福証": "福證", "東証ETF": "ETF"}


def _http(url, timeout=30, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept": "text/html,application/json,*/*",
                "Accept-Language": "ja,en;q=0.8"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception as e:
            last = e
            time.sleep(min(2.5 * (i + 1), 12))
    raise last


def _f(x):
    if x is None: return None
    s = str(x).replace(",", "").replace("＋", "+").replace("－", "-").replace("%", "").replace("％", "").strip()
    if s in ("", "-", "--", "N/A"): return None
    try: return float(s)
    except ValueError: return None


def mlabel(m):
    return MK.get((m or "").strip(), (m or "其他").strip() or "其他")


def jpname(s):
    """日文社名精簡：去掉株式会社符號與控股／集團字樣（使用者要求不顯示 holding/会社）。"""
    s = (s or "").strip()
    for x in ("（株）", "(株)", "㈱", "（同）", "(同)"):
        s = s.replace(x, "")
    s = re.sub(r"ホールディングス|ホールディングＨ|ＨＤ$|ｸﾞﾙｰﾌﾟ$|グループ$", "", s)
    return s.strip("　 ・") or (s or "")


def _preload(html):
    m = re.search(r"__PRELOADED_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>", html, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except Exception:
        return None


def yahoo_ranking(slug):
    """漲幅/跌幅排行 → [{code,name,market,price,chg,volume}]。"""
    try:
        data = _preload(_http(f"{YB}/stocks/ranking/{slug}?market=all&term=daily"))
    except Exception:
        return []
    if not data:
        return []
    out = []
    for r in (data.get("mainRankingList") or {}).get("results") or []:
        cpr = ((r.get("rankingResult") or {}).get("changePriceRate")) or {}
        out.append({"code": r.get("stockCode"), "name": (r.get("stockName") or "").strip(),
                    "market": r.get("marketName"), "price": _f(r.get("savePrice")),
                    "chg": _f(cpr.get("changePriceRate")), "volume": _f(cpr.get("volume"))})
    return out


def yahoo_turnover():
    """成交額(売買代金)排行；slug/結構未定 → 嘗試多個 slug，並印出 rankingResult keys 以便定位金額欄位。"""
    for slug in ("tradingValue", "tradingValueHigh", "salesValue", "transactionValue", "depositValue"):
        try:
            data = _preload(_http(f"{YB}/stocks/ranking/{slug}?market=all&term=daily"))
        except Exception:
            continue
        results = (data or {}).get("mainRankingList", {}).get("results") or []
        if not results:
            continue
        print(f"成交額 slug = {slug}；rankingResult keys = {list((results[0].get('rankingResult') or {}).keys())}")
        print(f"  rankingResult sample = {json.dumps(results[0].get('rankingResult'), ensure_ascii=False)[:300]}")
        out = []
        for r in results:
            rr = r.get("rankingResult") or {}
            # tradingValueHigh 排行：頂層 changePriceRate 為 null，金額與漲跌都在 tradingValue 子物件
            tvo = rr.get("tradingValue") or {}
            out.append({"code": r.get("stockCode"), "name": (r.get("stockName") or "").strip(),
                        "market": r.get("marketName"), "price": _f(r.get("savePrice")),
                        "chg": _f(tvo.get("changePriceRate")), "volume": _f(tvo.get("volume")),
                        "turnover_raw": _f(tvo.get("tradingValue"))})
        return out, slug
    return [], None


def _chart_ohlc(sym, rng="4mo"):
    """query1 圖表 API → (ohlcv, dates) 或 (None, None)。sym 直接用（^N225、1348.T、7203.T）。日期採 JST。"""
    try:
        data = json.loads(_http(CHART + urllib.parse.quote(sym) + f"?range={rng}&interval=1d"))
    except Exception:
        return None, None
    res = (((data.get("chart") or {}).get("result")) or [None])[0]
    if not res or not res.get("timestamp"):
        return None, None
    ts = res["timestamp"]
    q = (((res.get("indicators") or {}).get("quote")) or [{}])[0]
    op, hi, lo, cl, vo = q.get("open"), q.get("high"), q.get("low"), q.get("close"), q.get("volume")
    oh, dates = [], []
    for i in range(len(ts)):
        c = cl[i] if cl and i < len(cl) and cl[i] is not None else None
        if c is None:
            continue
        o = op[i] if op and op[i] is not None else c
        h = hi[i] if hi and hi[i] is not None else c
        l = lo[i] if lo and lo[i] is not None else c
        v = vo[i] if vo and i < len(vo) and vo[i] is not None else 0
        d = dt.datetime.utcfromtimestamp(ts[i] + 9 * 3600).date().isoformat()
        oh.append([round(o, 2), round(h, 2), round(l, 2), round(c, 2), int(v or 0)])
        dates.append(d)
    if len(oh) < 2:
        return None, None
    return oh[-60:], dates[-60:]


def jp_stock_history(code, rng="4mo"):
    """個股 60 日 K 線 → ohlcv 或 None。讓日股也能像美股 hover 看 K。"""
    oh, _ = _chart_ohlc(str(code) + ".T", rng)
    return oh


def jp_cnbc_indices():
    """日經/TOPIX 真實即時點位（CNBC，同美股端點、不擋雲端）→ {key:{v,c,date,prev}}。"""
    sym2key = {".N225": "N225", ".TOPX": "TOPIX"}
    url = ("https://quote.cnbc.com/quote-html-webservice/quote.htm?symbols=" +
           urllib.parse.quote("|".join(sym2key.keys()), safe="") + "&requestMethod=quick&output=json")
    out = {}
    try:
        arr = (((json.loads(_http(url)).get("QuickQuoteResult") or {}).get("QuickQuote")) or [])
        if isinstance(arr, dict):
            arr = [arr]
        for it in arr:
            k = sym2key.get(it.get("symbol"))
            if not k:
                continue
            v = _f(it.get("last"))
            c = _f(it.get("change_pct"))
            if v is not None:
                out[k] = {"v": round(v, 2), "c": round(c, 2) if c is not None else 0.0,
                          "date": (it.get("last_time") or "")[:10],
                          "prev": _f(it.get("previous_day_closing"))}
    except Exception:
        pass
    return out


# ---------- 樞紐（依市場別）----------
def pivot(lst):
    agg = {}
    for r in lst:
        a = agg.setdefault(r["sector"], {"sector": r["sector"], "count": 0, "sc": 0.0, "st": 0.0})
        a["count"] += 1; a["sc"] += r["chg"]; a["st"] += r["turnover"]
    out = [{"sector": a["sector"], "count": a["count"], "avg_chg": round(a["sc"] / a["count"], 2),
            "mcap_chg": 0.0, "turnover": round(a["st"], 1)} for a in agg.values()]
    return sorted(out, key=lambda x: x["count"], reverse=True)


# ---------- AI 新聞/分析（Gemini，選填）----------
def ai_layer(movers, indices):
    """新聞與分析。新聞一律來自 news_feed 抓到的真實報導，Gemini 只負責挑選／翻譯／摘要／中文名。"""
    _seen = set(); movers = [m for m in movers if not (m["sym"] in _seen or _seen.add(m["sym"]))]
    return news_feed.build(os.environ.get("GEMINI_API_KEY"), "JP", movers, indices)


def _dedup(rs):
    s, o = set(), []
    for r in rs:
        if r["code"] and r["code"] not in s:
            s.add(r["code"]); o.append(r)
    return o


def main():
    now_tpe = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8)
    today = now_tpe.date().isoformat()
    session = (now_tpe.date() - dt.timedelta(days=1)).isoformat()

    gain = _dedup(yahoo_ranking("up"))
    lose = _dedup(yahoo_ranking("down"))
    turn_rows, turn_slug = yahoo_turnover()
    turn = _dedup(turn_rows)
    print(f"Yahoo 排行：漲{len(gain)} 跌{len(lose)} 成交額{len(turn)}(slug={turn_slug})")
    if len(gain) < 3:
        print("漲幅排行抓不到（疑似來源異常），保留前次 data_jp.json，本次不更新、不呼叫 AI。")
        return

    def mkrow(r, tv=None):
        price, chg = r.get("price"), r.get("chg")
        if chg is None:
            chg = 0.0
        if tv is None:
            tv = round((price or 0) * (r.get("volume") or 0) / 1e8, 1)   # price×量→億円
        return {"sym": r["code"], "name": jpname(r["name"]), "sector": mlabel(r.get("market")),
                "price": round(price, 2) if price else 0.0, "chg": round(chg, 2),
                "turnover": tv, "mcap": None, "mcap_chg": None}

    gainers = [mkrow(r) for r in gain[:GAIN_N]]
    losers = [mkrow(r) for r in lose[:LOSE_N]]
    # 売買代金原值為円 → 換算億円（÷1e8）；缺值則退回 price×量
    turnover = [mkrow(r, round((r.get("turnover_raw") or 0) / 1e8, 1) if r.get("turnover_raw") else None)
                for r in turn[:TURN_N]]

    # 指數 + K線：現值=CNBC 真點位；K 線=query1（^N225 真點位；TOPIX 用 1348.T ETF 走勢校準到真值，同美股 DIA/SPY 模式）
    idx_row, idx_hist, axis = [], {}, []
    cnbcjp = jp_cnbc_indices()
    for key, name, chart_sym, is_proxy in (("N225", "日經225", "^N225", False),
                                           ("TOPIX", "TOPIX", "1348.T", True)):
        q = cnbcjp.get(key) or {}
        v, c, qdate, qprev = q.get("v"), q.get("c"), q.get("date"), q.get("prev")
        oh, dates = _chart_ohlc(chart_sym)
        lagging = bool(oh and qdate and dates and qdate > dates[-1])   # 歷史落後報價一天（盤後常見）
        if is_proxy and oh and v:                                      # ETF 走勢校準到真實指數點位
            anchor = qprev if (lagging and qprev) else v
            k = anchor / oh[-1][3]
            oh = [[round(o * k, 2), round(h * k, 2), round(l * k, 2), round(cl_ * k, 2), vol]
                  for (o, h, l, cl_, vol) in oh]
        if oh and lagging and v is not None:                           # 補當日一根，保證卡片==K線
            pc = qprev if qprev else oh[-1][3]
            oh = oh + [[round(pc, 2), round(max(pc, v), 2), round(min(pc, v), 2), round(v, 2), 0]]
            dates = dates + [qdate]
        if oh:
            oh, dates = oh[-60:], dates[-60:]
            idx_hist[key] = {"name": name, "ohlcv": oh}
            if not axis:
                axis = dates
            if v is None and len(oh) >= 2:                             # 無 CNBC 值時退用歷史末值
                v, c = oh[-1][3], round((oh[-1][3] / oh[-2][3] - 1) * 100, 2)
        if v is not None:
            idx_row.append({"key": key, "name": name, "value": round(v, 2), "chg": c})
            print(f"指數 {key} OK：value={round(v,2)} chg={c} bars={len(oh) if oh else 0}")
        time.sleep(0.2)

    ai = ai_layer(turnover[:5] + gainers[:5] + gainers + turnover + losers, idx_row)

    try:
        bundle = json.load(open("data_jp.json"))
    except Exception:
        bundle = {"symbols": {}, "indices_history": {}, "reports": {}, "dates": [], "streak3": {}, "axis": []}

    if not idx_row:                                            # 指數來源全失敗 → 沿用前次歷史算卡片（略舊但不空白）
        for key, name in (("N225", "日經225"), ("TOPIX", "TOPIX")):
            h = ((bundle.get("indices_history") or {}).get(key) or {}).get("ohlcv") or []
            if len(h) >= 2:
                idx_row.append({"key": key, "name": name, "value": h[-1][3],
                                "chg": round((h[-1][3] / h[-2][3] - 1) * 100, 2)})
        if idx_row:
            print("指數：本次來源失敗，沿用前次歷史值")

    if not ai.get("ok") and today in bundle.get("reports", {}):
        _prev = bundle["reports"][today]
        if any(n.get("orig") for n in _prev.get("news", [])):   # 只重用真實新聞（舊版 AI 自產的不用）
            ai = {"ok": False, "news_summary": _prev.get("news_summary", ""),
                  "news": _prev.get("news", []), "analysis": _prev.get("analysis", {})}
    nm = ai.get("names", {})
    for r in gainers + turnover + losers:
        r["analysis"] = ai["analysis"].get(r["sym"], "")
        info = nm.get(r["sym"]) or {}
        zh = (info.get("zh") or "").strip()
        en = (info.get("en") or "").strip()
        r["name"] = zh or en or r["name"]   # 顯示順序：中文→英文→日文（r["name"] 已是日文精簡名）

    # 個股 60 日 K 線（Yahoo 圖表 API）：讓日股也能像美股 hover 看 K；每次重建、只留當期標的保持檔案精簡
    bundle["symbols"] = {}
    _sk = set()
    for r in gainers + turnover + losers:
        code = r["sym"]
        if not code or code in _sk:
            continue
        _sk.add(code)
        oh = jp_stock_history(code)
        if oh:
            bundle["symbols"][code] = {"name": r["name"], "sector": r["sector"], "ohlcv": oh}
        time.sleep(0.15)
    print(f"個股 K 線：{len(bundle['symbols'])}/{len(_sk)} 檔取得")

    dates_sorted = sorted(set(bundle.get("dates", []) + [today]), reverse=True)[:RETAIN_DAYS]
    bundle["reports"][today] = {
        "us_session": session, "market": "JP", "lite": True,
        "indices": idx_row,
        "news_summary": ai["news_summary"], "news": ai["news"],
        "gainers": gainers, "turnover": turnover, "losers": losers,
        "mcap_up": [], "mcap_down": [],
        "pivot_up": pivot(gainers), "pivot_turnover": pivot(turnover), "pivot_down": pivot(losers),
        "pivot_up_mcap": [], "pivot_down_mcap": []}
    bundle["dates"] = dates_sorted
    bundle["reports"] = {d: bundle["reports"][d] for d in dates_sorted if d in bundle["reports"]}
    if idx_hist:
        bundle["indices_history"] = idx_hist
        bundle["axis"] = axis
    bundle["streak3"] = {today: []}
    bundle["generated_at"] = now_tpe.strftime("%Y-%m-%d %H:%M") + " (台北)"
    bundle["color_convention"] = "INTL"
    bundle["market"] = "JP"
    bundle["lite"] = True
    json.dump(bundle, open("data_jp.json", "w"), ensure_ascii=False)
    print(f"完成 {today}：漲{len(gainers)} 成交{len(turnover)} 跌{len(losers)} 指數{len(idx_row)} 新聞{len(ai['news'])}")


if __name__ == "__main__":
    main()
