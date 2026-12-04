#!/usr/bin/env python3
"""
龙猫票价监控小工具
每 15 分钟检查一次：
  1. West End Ticket Lottery 的《龙猫》页面（抽签 / Rush 票）
  2. 《龙猫》官网票务页 totoroshow.com/tickets（周末票价区间）
  3. TodayTix 的龙猫页面（每一场的普通票最低价、Rush 票、抽签）
（LW Theatres 页面的每场标价数据不准，会误报，所以没有用）
发现【周六 / 周日】有【£30 及以下】的票，就推送到 ntfy。
同一条消息只推送一次（记录在 state.json 里），不会每 15 分钟重复轰炸你。

只用 Python 自带的库，不需要 pip install 任何东西。

用法：
  python3 totoro_watch.py          # 一直运行，每 15 分钟检查一次
  python3 totoro_watch.py --once   # 只检查一次就退出（适合测试）
  python3 totoro_watch.py --test   # 只发一条测试推送，确认手机能收到
"""

import datetime
import html
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

# ===================== 可以按需修改的设置 =====================
# ntfy 频道名不写在代码里（代码会公开放到 GitHub 上，频道名被别人看到就能给你乱发消息）。
# 在 GitHub 上：从 Secrets 里的 NTFY_TOPIC 读取；
# 在自己电脑上：从同一个文件夹里的 ntfy_topic.txt 读取（这个文件不要上传）。
_TOPIC_FILE = Path(__file__).with_name("ntfy_topic.txt")
NTFY_TOPIC = (os.environ.get("NTFY_TOPIC")
              or (_TOPIC_FILE.read_text().strip() if _TOPIC_FILE.exists() else ""))
MAX_PRICE = 30.0                      # 不高于这个价格（英镑）才提醒
CHECK_EVERY_MINUTES = 15              # 检查间隔
WEEKEND_DAYS = {5, 6}                 # 5=周六, 6=周日（Python 里周一是 0）
# ============================================================

LOTTERY_URL = "https://westendticketlottery.com/my-neighbour-totoro"
OFFICIAL_URL = "https://totoroshow.com/tickets/"
BOOK_URL = "https://ticketing.lwtheatres.co.uk/event/6351/"
TODAYTIX_URL = "https://www.todaytix.com/london/shows/25389-my-neighbour-totoro"

STATE_FILE = Path(__file__).with_name("state.json")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130 Safari/537.36")
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def log(msg):
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] {msg}", flush=True)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def page_text(raw_html):
    """把网页 HTML 变成一行行纯文字，方便查找。"""
    s = re.sub(r"<script.*?</script>|<style.*?</style>", "", raw_html, flags=re.S)
    s = html.unescape(re.sub(r"<[^>]+>", "\n", s))
    return "\n".join(line.strip() for line in s.splitlines() if line.strip())


def prices_in(text):
    """找出一段文字里所有的 £ 价格，例如 '£25 – £75' -> [25.0, 75.0]"""
    return [float(p.replace(",", "")) for p in re.findall(r"£\s*([\d,]+(?:\.\d+)?)", text)]


def notify(title, message, click=None):
    """用 ntfy 的 JSON 接口推送（支持中文标题）。"""
    if not NTFY_TOPIC:
        raise RuntimeError("没有设置 ntfy 频道名：请设置 NTFY_TOPIC，或在 ntfy_topic.txt 里写上频道名")
    payload = {"topic": NTFY_TOPIC, "title": title, "message": message,
               "tags": ["ticket"], "priority": 4}
    if click:
        payload["click"] = click
    req = urllib.request.Request(
        "https://ntfy.sh/", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()
    log(f"已推送：{title}")


# ---------------- 三个数据源的检查函数 ----------------
# 每个函数返回一个列表，每一项是 (唯一编号, 标题, 内容, 点击链接)

def check_lottery_site():
    text = page_text(fetch(LOTTERY_URL))
    found = []

    # 抽签部分：现在写着 "No lottery policy has been announced."
    m = re.search(r"Lottery tickets\n(.*?)\nRush tickets", text, re.S)
    lottery_part = m.group(1) if m else ""
    if lottery_part and "no lottery" not in lottery_part.lower():
        cheap = [p for p in prices_in(lottery_part) if p <= MAX_PRICE]
        found.append((
            "lottery:" + lottery_part[:80],
            "🎟 龙猫开放抽签了！",
            f"West End Ticket Lottery 显示：\n{lottery_part[:300]}"
            + (f"\n价格低至 £{min(cheap):g}" if cheap else ""),
            LOTTERY_URL))

    # Rush 票：每天 10 点放出当天的票，所以只在周六、周日当天提醒
    m = re.search(r"Rush tickets\n(.*?)\nAbout the show", text, re.S)
    rush_part = m.group(1) if m else ""
    rush_prices = [p for p in prices_in(rush_part) if p <= MAX_PRICE]
    today = datetime.date.today()
    if rush_prices and today.weekday() in WEEKEND_DAYS:
        found.append((
            f"rush:{today.isoformat()}:{min(rush_prices)}",
            f"⚡ 今天{WEEKDAY_CN[today.weekday()]}有 £{min(rush_prices):g} Rush 票",
            "龙猫 Rush 票每天上午 10 点在 LW Theatres 开抢，先到先得，每人最多 2 张。\n"
            f"今天是 {today:%m月%d日}，赶紧去看看！",
            BOOK_URL))
    log(f"Lottery 网站：抽签={'有' if found and found[0][0].startswith('lottery') else '无'}，"
        f"Rush 价格={prices_in(rush_part) or '未找到'}")
    return found


def check_official_site():
    text = page_text(fetch(OFFICIAL_URL))
    found = []
    # 官网写的是 "PEAK\nFriday, Saturday and Sunday\n£32.50 – £89.50"
    m = re.search(r"PEAK\n[^\n]*Saturday[^\n]*\n([^\n]*£[^\n]*)", text)
    if m:
        low = min(prices_in(m.group(1)))
        log(f"官网：周末票价最低 £{low:g}")
        if low <= MAX_PRICE:
            found.append((f"official-peak:{low}",
                          f"💷 官网周末票价降到 £{low:g}",
                          f"totoroshow.com 显示周五～周日票价：{m.group(1)}",
                          OFFICIAL_URL))
    else:
        log("官网：没找到周末票价那一段（网页可能改版了）")

    # 官网上任何提到 lottery / rush / day seats 的地方
    for kw in ("lottery", "rush", "day seat"):
        for line in text.splitlines():
            if kw in line.lower():
                found.append((f"official-kw:{line[:80]}",
                              "📢 官网出现抽签/特价票信息",
                              line[:300], OFFICIAL_URL))
    return found


def _find_key(obj, key):
    """在嵌套的 JSON 里找到第一个名为 key 的字段。"""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        children = obj.values()
    elif isinstance(obj, list):
        children = obj
    else:
        return None
    for child in children:
        result = _find_key(child, key)
        if result is not None:
            return result
    return None


def _gbp(price_obj):
    try:
        return float(price_obj["value"])
    except (TypeError, KeyError, ValueError):
        return None


def check_todaytix():
    raw = fetch(TODAYTIX_URL)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    if not m:
        log("TodayTix：没找到场次数据（网页可能改版了）")
        return []
    data = json.loads(m.group(1))
    showtimes = _find_key(data, "initialShowtimes") or []
    found = []
    summary = []

    # 整个剧有没有开放抽签
    if _find_key(data, "areLotteryTicketsAvailable") is True:
        found.append(("tt-lottery-open", "🎟 TodayTix 龙猫开放抽签了！",
                      "打开 TodayTix App 进入龙猫页面参加抽签。", TODAYTIX_URL))

    for st in showtimes:
        try:
            start = datetime.datetime.strptime(
                f"{st['localDate']} {st['localTime']}", "%Y-%m-%d %H:%M")
        except (KeyError, ValueError):
            continue
        if start.weekday() not in WEEKEND_DAYS:
            continue
        when = f"{start:%m月%d日} {WEEKDAY_CN[start.weekday()]} {start:%H:%M}"
        slot = f"{st['localDate']}T{st['localTime']}"

        # 1) 普通票最低价
        regular = st.get("regularTickets") or {}
        low = _gbp(regular.get("lowPrice"))
        if low is not None:
            summary.append(f"{start:%m/%d} {WEEKDAY_CN[start.weekday()]} {start:%H:%M} £{low:g}")
            if low <= MAX_PRICE:
                found.append((f"tt-reg:{slot}:{low}",
                              f"🐾 TodayTix：{when} 有 £{low:g} 的票",
                              f"TodayTix 上 {when} 这场普通票最低 £{low:g}，赶紧去看看！",
                              TODAYTIX_URL))

        # 2) Rush 票（TodayTix 叫 Spirit Seats，当天开抢）
        rush = st.get("rushTickets") or {}
        rush_low = _gbp(rush.get("lowPrice"))
        if rush_low is not None and rush_low <= MAX_PRICE:
            qty = rush.get("quantityAvailable")
            opens = rush.get("availableAfter", "")
            try:
                opens_local = datetime.datetime.fromisoformat(
                    opens.replace("Z", "+00:00")).astimezone()
                opens_txt = f"{opens_local:%m月%d日 %H:%M}（你电脑的时区）开抢"
            except ValueError:
                opens_txt = "当天开抢"
            sold_out = qty == 0
            found.append((f"tt-rush:{slot}:{rush_low}:{'soldout' if sold_out else 'open'}",
                          f"⚡ TodayTix Rush：{when} £{rush_low:g}"
                          + ("（已抢完）" if sold_out else ""),
                          f"{rush.get('rushBannerText') or 'Rush 票'}，{opens_txt}，"
                          f"每人最多 {rush.get('maxTickets', 2)} 张。"
                          + (f"\n剩余 {qty} 张" if qty else "")
                          + "\nRush 票通常要在 TodayTix App 里抢。",
                          TODAYTIX_URL))

        # 3) 单场抽签
        lottery = st.get("lotteryTickets") or {}
        lot_low = _gbp(lottery.get("lowPrice")) if isinstance(lottery, dict) else None
        if lottery and (lot_low is None or lot_low <= MAX_PRICE):
            price_txt = f" £{lot_low:g}" if lot_low is not None else ""
            found.append((f"tt-lot:{slot}",
                          f"🎟 TodayTix 抽签：{when}{price_txt}",
                          "这场开放抽签了，打开 TodayTix App 参加。",
                          TODAYTIX_URL))

    log(f"TodayTix：共 {len(showtimes)} 场，周末普通票最低价 → " + "，".join(summary))
    return found


# ---------------- 主流程 ----------------

def load_state():
    try:
        return set(json.loads(STATE_FILE.read_text()))
    except (FileNotFoundError, ValueError):
        return set()


def save_state(seen):
    STATE_FILE.write_text(json.dumps(sorted(seen), ensure_ascii=False, indent=1))


def check_once():
    seen = load_state()
    new_count = 0
    for name, checker in (("West End Ticket Lottery", check_lottery_site),
                          ("龙猫官网", check_official_site),
                          ("TodayTix", check_todaytix)):
        try:
            results = checker()
        except Exception as e:  # 一个网站出错不影响另外两个
            log(f"⚠️ 检查 {name} 出错：{e}")
            continue
        for key, title, msg, click in results:
            if key in seen:
                continue
            try:
                notify(title, msg, click)
                seen.add(key)
                new_count += 1
            except Exception as e:
                log(f"⚠️ 推送失败：{e}")
    save_state(seen)
    log(f"本轮检查完成，新提醒 {new_count} 条。")


def main():
    args = sys.argv[1:]
    if "--test" in args:
        notify("✅ 龙猫监控测试", "如果你在手机上看到这条消息，说明 ntfy 推送设置成功了！",
               OFFICIAL_URL)
        return
    if "--once" in args:
        check_once()
        return
    log(f"开始监控，每 {CHECK_EVERY_MINUTES} 分钟检查一次。按 Ctrl+C 停止。")
    while True:
        check_once()
        time.sleep(CHECK_EVERY_MINUTES * 60)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("已停止。")
