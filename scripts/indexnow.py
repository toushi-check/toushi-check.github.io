"""IndexNow で Bing などに新しいページ・更新したページを知らせる。

使い方(GitHub Actions から呼ぶ):
  python scripts/indexnow.py prepare   # サイト生成の後。鍵ファイルを site/ に置き、送るURLを決める
  python scripts/indexnow.py submit    # 公開(deploy)の後。決めたURLを送る

- 鍵は初回に自動で作り、data/indexnow.json に保存します(秘密情報ではありません)。
- 初回と、前回の全件送信から30日たったときは sitemap の全URLを送ります。
- それ以外の日は、その日に新しく載った業者ページと、トップ・一覧ページだけを送ります。
- 送信に失敗してもサイトの更新は止めません(エラーは表示だけ)。
"""
import datetime as dt
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from common import DATA_DIR, ROOT, load_config, read_json, write_json

STATE_JSON = DATA_DIR / "indexnow.json"
QUEUE_JSON = ROOT / ".indexnow-queue.json"  # 同じ実行の中だけで使う一時ファイル(コミットも公開もしない)
SITE = ROOT / "site"
ENDPOINT = "https://api.indexnow.org/indexnow"
FULL_EVERY_DAYS = 30
JST = dt.timezone(dt.timedelta(hours=9))


def today() -> dt.date:
    return dt.datetime.now(JST).date()


def sitemap_urls() -> list:
    tree = ET.parse(SITE / "sitemap.xml")
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    return [loc.text.strip() for loc in tree.getroot().findall("s:url/s:loc", ns) if loc.text]


def prepare() -> None:
    cfg = load_config()
    base = cfg["base_url"].rstrip("/")
    state = read_json(STATE_JSON, default={}) or {}
    if not state.get("key"):
        state["key"] = secrets.token_hex(16)

    key = state["key"]
    (SITE / f"{key}.txt").write_text(key, encoding="utf-8")

    all_urls = sitemap_urls()
    last_full = state.get("last_full")
    need_full = True
    if last_full:
        try:
            need_full = (today() - dt.date.fromisoformat(last_full)).days >= FULL_EVERY_DAYS
        except ValueError:
            need_full = True

    if need_full:
        urls = all_urls
        state["last_full"] = today().isoformat()
        reason = "全件"
    else:
        companies = read_json(DATA_DIR / "companies.json", default=[]) or []
        new_ids = [c["id"] for c in companies if c.get("first_seen") == today().isoformat() and not c.get("removed")]
        urls = [f"{base}/c/{i}/" for i in new_ids]
        if urls:  # 新しい業者がいた日は、それが載る一覧ページも送る
            years = sorted({(c.get("listed_ym") or "")[:4] for c in companies if c["id"] in new_ids} - {""})
            urls += [f"{base}/", f"{base}/list/"] + [f"{base}/list/{y}/" for y in years]
        reason = "新規分"

    urls = [u for u in dict.fromkeys(urls) if u in set(all_urls)]  # sitemap にあるものだけ・重複なし
    state["last_prepared"] = today().isoformat()
    state["last_count"] = len(urls)
    write_json(STATE_JSON, state)
    QUEUE_JSON.write_text(json.dumps({"key": key, "urls": urls}, ensure_ascii=False), encoding="utf-8")
    print(f"IndexNow: 鍵ファイルを配置 / 送信予定 {len(urls)} 件({reason})")


def submit() -> None:
    if not QUEUE_JSON.exists():
        print("IndexNow: 送信予定がありません")
        return
    q = json.loads(QUEUE_JSON.read_text(encoding="utf-8"))
    urls, key = q["urls"], q["key"]
    if not urls:
        print("IndexNow: 今日は送るURLがありません")
        return
    base = load_config()["base_url"].rstrip("/")
    host = base.split("://", 1)[1].split("/", 1)[0]
    time.sleep(30)  # 公開直後は鍵ファイルがまだ届かないことがあるので少し待つ
    for i in range(0, len(urls), 10000):
        body = json.dumps({"host": host, "key": key, "keyLocation": f"{base}/{key}.txt",
                           "urlList": urls[i:i + 10000]}).encode("utf-8")
        req = urllib.request.Request(ENDPOINT, data=body, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=60) as res:
                print(f"IndexNow: {len(urls[i:i + 10000])} 件を送信しました(応答 {res.status})")
        except urllib.error.HTTPError as e:
            print(f"IndexNow: 送信に失敗しました(応答 {e.code})。サイトの更新には影響しません。")
        except Exception as e:  # noqa: BLE001
            print(f"IndexNow: 送信に失敗しました({e})。サイトの更新には影響しません。")


if __name__ == "__main__":
    {"prepare": prepare, "submit": submit}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
