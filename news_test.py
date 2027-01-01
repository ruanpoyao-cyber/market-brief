import time, news_feed, build_data_us as U
# 不呼叫 Gemini／新聞源：只測行情與 K 線全流程
news_feed.build = lambda api, mkt, mv, idx, name_of=None: {"ok": True, "news_summary": "測試", "news": [], "analysis": {}, "names": {}}
t = time.time(); U.main(); print("main 秒數", round(time.time() - t)); print("us_market_closed", U.us_market_closed())
t = time.time(); U.ah_update(); print("ah_update 秒數", round(time.time() - t))
