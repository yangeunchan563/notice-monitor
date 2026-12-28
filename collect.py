"""위탁운용 공고 수집기

- 나라장터: 조달청 공식 OpenAPI (인증키는 GitHub Secrets 의 G2B_KEY)
- 그 외: 각 기관 게시판 첫 페이지만 1회 조회 (robots.txt·이용약관 확인 완료)
결과는 data/notices.json 에 누적 저장된다.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

KST = ZoneInfo("Asia/Seoul")
NOW = datetime.now(KST)
DATA = Path(__file__).parent / "data" / "notices.json"
KEEP_DAYS = 120          # 이 기간이 지난 공고는 목록에서 정리
UA = "Mozilla/5.0 (compatible; mandate-notice-monitor/1.0; personal non-commercial)"

# 제목에 이 키워드가 들어간 공고만 수집 (띄어쓰기 무시)
KEYWORDS = ["위탁운용", "운용사선정"]

# ---------------------------------------------------------------- 나라장터
G2B_BASE = os.environ.get("G2B_BASE", "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02")
G2B_OPS = {
    "용역": "getBidPblancListInfoServcPPSSrch",
    "기타": "getBidPblancListInfoEtcPPSSrch",
}
G2B_QUERIES = ["위탁운용", "운용사 선정", "운용사선정"]
# 사전규격 (별도 활용신청 필요: 조달청_나라장터 사전규격정보서비스)
G2B_PRE_BASE = os.environ.get("G2B_PRE_BASE", "https://apis.data.go.kr/1230000/ao/HrcspSsstndrdInfoService")
G2B_PRE_OP = "getPublicPrcureThngInfoServcPPSSrch"

# ---------------------------------------------------------------- 게시판
# group: 화면 필터용 분류 / keywords: 지정하면 이 게시판만 해당 키워드로 수집
SOURCES = [
    # 공공·협회
    {"name": "금투협 안내사항", "group": "협회", "url": "https://www.kofia.or.kr/brd/m_212/list.do"},
    {"name": "금투협 공지사항", "group": "협회", "url": "https://www.kofia.or.kr/brd/m_17/list.do"},
    {"name": "우정사업본부", "group": "연기금·공제회", "url": "https://www.kpasset.go.kr/", "keywords": ["선정"]},
    {"name": "국민연금", "group": "연기금·공제회", "url": "https://fund.nps.or.kr/impa/dlnginstslctnpbanclist/getOHEF0017M0.do", "keywords": ["선정"]},
    {"name": "행정공제회 공지", "group": "연기금·공제회", "url": "https://www.poba.or.kr/bbs/selectNttList?sechBbsSeq=10"},
    {"name": "행정공제회 입찰", "group": "연기금·공제회", "url": "https://www.poba.or.kr/bbs/selectNttList?sechBbsSeq=11"},
    {"name": "군인공제회", "group": "연기금·공제회", "url": "https://www.mmaa.or.kr/web/contents/notice.do"},
    {"name": "과기공 공지", "group": "연기금·공제회", "url": "https://www.sema.or.kr/sema/bbs/B0000022/list.do?menuNo=200017&optn1=S"},
    {"name": "과기공 입찰", "group": "연기금·공제회", "url": "https://www.sema.or.kr/sema/bbs/B0000024/list.do?menuNo=200018"},
    {"name": "교직원공제회", "group": "연기금·공제회", "url": "https://www.ktcu.or.kr/index"},
    {"name": "노란우산", "group": "연기금·공제회", "url": "https://www.8899.or.kr/"},
    {"name": "벤처캐피탈협회", "group": "협회", "url": "https://www.kvca.or.kr/"},
    # 보험사
    {"name": "교보생명", "group": "보험사", "url": "https://www.kyobo.com/dgt/web/customer/notice/list"},
    {"name": "NH농협생명", "group": "보험사", "url": "https://www.nhlife.co.kr/ho/ci/HOCI0008M00.nhl"},
    {"name": "iM라이프", "group": "보험사", "url": "https://www.imlifeins.co.kr/BD/BD_B010.do"},
    {"name": "DB생명", "group": "보험사", "url": "https://www.idblife.com"},
    {"name": "IBK연금보험", "group": "보험사", "url": "https://www.ibki.co.kr/process/HP_WITHIBK_IBKNEWS_LIST"},
    {"name": "메트라이프", "group": "보험사", "url": "https://www.metlife.co.kr/customer-service/contact-us/announcement-event/"},
    {"name": "NH농협손보", "group": "보험사", "url": "https://www.nhfire.co.kr/main/notice/FMCNST32002"},
    {"name": "코리안리", "group": "보험사", "url": "https://koreanre.co.kr/sub.asp?maincode=501&sub_sequence=518&sub_sub_sequence=&exec=list&strBoardID=kui_518"},
]

DATE_RE = re.compile(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def hit(title: str, keywords=None) -> bool:
    t = norm(title)
    return any(norm(k) in t for k in (keywords or KEYWORDS))


def to_date(text: str):
    m = DATE_RE.search(text or "")
    if not m:
        return None
    y, mo, d = map(int, m.groups())
    try:
        return datetime(y, mo, d).strftime("%Y-%m-%d")
    except ValueError:
        return None


# ---------------------------------------------------------------- 나라장터 수집
G2B_FAILS = {"n": 0, "last": ""}
G2B_NAME = {}                      # 실제로 응답한 오퍼레이션 이름을 기억 (op 또는 op+"02")
START = time.time()
BUDGET = {"g2b": 6 * 60, "all": 15 * 60}   # 나라장터 6분, 전체 15분 안에 끝내고 저장


def time_left(key="all"):
    return BUDGET[key] - (time.time() - START)


def g2b_call(op: str, params: dict, base: str = None):
    """오퍼레이션 이름 뒤에 '02'가 붙는 버전도 자동으로 시도.
    연속 3번 실패하면 나라장터 조회를 건너뛴다 (접속 불가 시 시간 낭비 방지)"""
    if G2B_FAILS["n"] >= 3 or time_left("g2b") <= 0:
        return None
    base = base or G2B_BASE
    names = [G2B_NAME[op]] if op in G2B_NAME else [op, op + "02"]
    for name in names:
        r = None
        for attempt in range(2):                       # 접속이 끊기면 3초 뒤 한 번 더
            try:
                r = requests.get(f"{base}/{name}", params=params, timeout=10,
                                 headers={"User-Agent": UA})
                break
            except Exception as e:
                G2B_FAILS["last"] = f"{name}: 접속 오류 {type(e).__name__}"
                time.sleep(3)
        if r is None:
            continue
        if r.status_code != 200:
            G2B_FAILS["last"] = f"{name}: HTTP {r.status_code} {r.text[:120]!r}"
            continue
        try:
            j = r.json()
        except Exception:
            G2B_FAILS["last"] = f"{name}: JSON 아님 {r.text[:160]!r}"
            continue
        resp = j.get("response") or {}
        code = (resp.get("header") or {}).get("resultCode")
        if code == "00" and resp.get("body") is not None:
            G2B_FAILS["n"] = 0
            G2B_NAME[op] = name
            return resp["body"]
        G2B_FAILS["last"] = f"{name}: {str(j)[:160]}"
    G2B_FAILS["n"] += 1
    print(f"[나라장터 오류] {G2B_FAILS['last']}", file=sys.stderr)
    if G2B_FAILS["n"] >= 3:
        print("[나라장터] 연속 3회 실패로 이번 수집에서는 건너뜀", file=sys.stderr)
    return None


def collect_g2b(key: str, days: int):
    out = []
    end = NOW
    for d in range(days):
        e = end - timedelta(days=d)
        b = e - timedelta(hours=23, minutes=59)
        for kind, op in G2B_OPS.items():
            # 기타공고는 건수가 적고 키워드 검색 시 접속이 끊기는 경우가 있어
            # 하루치를 전부 받은 뒤 제목에서 직접 키워드를 찾는다
            queries = [None] if kind == "기타" else G2B_QUERIES
            for q in queries:
                page = 1
                while True:
                    params = {
                        "serviceKey": key, "type": "json", "inqryDiv": "1",
                        "inqryBgnDt": b.strftime("%Y%m%d%H%M"),
                        "inqryEndDt": e.strftime("%Y%m%d%H%M"),
                        "numOfRows": "100", "pageNo": str(page),
                    }
                    if q:
                        params["bidNtceNm"] = q
                    body = g2b_call(op, params)
                    time.sleep(0.5)
                    if not body:
                        if G2B_FAILS["n"] < 3: print(f"[나라장터] {kind}/{q or '전체'} 조회 실패", file=sys.stderr)
                        break
                    items = body.get("items") or []
                    if isinstance(items, dict):
                        items = items.get("item") or []
                        if isinstance(items, dict):
                            items = [items]
                    for it in items:
                        title = it.get("bidNtceNm", "")
                        if not hit(title):
                            continue
                        out.append({
                            "id": f"g2b-{it.get('bidNtceNo')}-{it.get('bidNtceOrd')}",
                            "source": "나라장터",
                            "group": "나라장터",
                            "org": it.get("dminsttNm") or it.get("ntceInsttNm", ""),
                            "title": title.strip(),
                            "kind": it.get("ntceKindNm", ""),
                            "posted": (it.get("bidNtceDt") or "")[:10],
                            "deadline": (it.get("bidClseDt") or "")[:16],
                            "url": it.get("bidNtceDtlUrl") or it.get("bidNtceUrl") or "",
                        })
                    total = int(body.get("totalCount") or 0)
                    if page * 100 >= total or page >= 10:
                        break
                    page += 1
    return out


def first(it: dict, *names):
    for n in names:
        v = it.get(n)
        if v:
            return str(v)
    return ""


def collect_g2b_prespec(key: str, days: int):
    """나라장터 사전규격(용역). 입찰공고 전에 먼저 공개되는 단계.
    품명 검색조건은 사전규격명과 맞지 않아 결과가 비므로, 하루치 용역 사전규격을
    전부 받아온 뒤 제목에서 키워드를 직접 찾는다."""
    out, ok = [], False
    for d in range(days):
        e = NOW - timedelta(days=d)
        b = e - timedelta(hours=23, minutes=59)
        page = 1
        while True:
            body = g2b_call(G2B_PRE_OP, {
                "serviceKey": key, "type": "json", "inqryDiv": "1",
                "inqryBgnDt": b.strftime("%Y%m%d%H%M"),
                "inqryEndDt": e.strftime("%Y%m%d%H%M"),
                "numOfRows": "100", "pageNo": str(page),
            }, base=G2B_PRE_BASE)
            time.sleep(0.5)
            if not body:
                print("[사전규격] 조회 실패", file=sys.stderr)
                break
            ok = True
            items = body.get("items") or []
            if isinstance(items, dict):
                items = items.get("item") or []
                if isinstance(items, dict):
                    items = [items]
            for it in items:
                title = first(it, "bfSpecNm", "bsnsNm", "prdctClsfcNoNm")
                if not hit(title):
                    # 항목 이름을 모를 때를 대비해 문자열 값 중 키워드가 든 것을 제목으로 사용
                    cand = [str(v) for v in it.values() if isinstance(v, str) and hit(v) and len(v) < 200]
                    if not cand:
                        continue
                    title = max(cand, key=len)
                no = first(it, "bfSpecRgstNo")
                url = next((v for k, v in it.items() if k.lower().endswith("url") and str(v).startswith("http")
                            and "download" not in str(v).lower()), "")
                out.append({
                    "id": f"g2bpre-{no or norm(title)}",
                    "source": "나라장터",
                    "group": "나라장터",
                    "org": first(it, "rlDminsttNm", "dminsttNm", "orderInsttNm", "ntceInsttNm"),
                    "title": title.strip(),
                    "kind": "사전규격",
                    "posted": first(it, "rcptDt", "rgstDt", "regDt", "opninRgstBgnDt")[:10],
                    "deadline": first(it, "opninRgstClseDt", "opninClseDt")[:16],
                    "url": url or "https://www.g2b.go.kr",
                })
            total = int(body.get("totalCount") or 0)
            if page * 100 >= total or page >= 10:
                break
            page += 1
    return out, ok


def core_title(title: str) -> str:
    """중복 판별용 제목: 앞쪽 [기관명] 제거, 기호·공백·'공고' 등 제거"""
    t = title or ""
    while True:
        m = re.match(r"^\s*[\[【(<]([^\]】)>]*)[\]】)>]\s*", t)
        if not m or hit(m.group(1)):
            break
        t = t[m.end():]
    t = re.sub(r"[`']?(20)?\d{2}\s*년도?", "", t)
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", t)
    t = re.sub(r"(재공고|공고|계획|안내|알림)", "", t)
    return t


def mark_duplicates(items: list):
    """같은 공고가 여러 출처(금투협·기관 홈페이지 등)에 올라온 경우 하나로 묶음"""
    order = sorted(items, key=lambda x: (x.get("posted") or x["first_seen"][:10], x["first_seen"]))
    heads = []
    for it in order:
        it.pop("dup_of", None)
        it["also"] = []
        k = core_title(it["title"])
        it["_k"] = k
        for h in heads:
            if h["source"] == it["source"] or (h["source"] == "나라장터" and it["source"] == "나라장터"):
                continue
            hk = h["_k"]
            if len(k) < 8 or len(hk) < 8:
                continue
            short, long_ = sorted((k, hk), key=len)
            same = short == long_ or (short in long_ and len(short) / len(long_) >= 0.85)
            d1, d2 = it.get("posted"), h.get("posted")
            near = not (d1 and d2) or abs((datetime.fromisoformat(d1) - datetime.fromisoformat(d2)).days) <= 7
            if same and near:
                it["dup_of"] = h["id"]
                if it["source"] not in h["also"]:
                    h["also"].append(it["source"])
                break
        else:
            heads.append(it)
    for it in items:
        it.pop("_k", None)


# ---------------------------------------------------------------- 게시판 수집
EXTRACT_JS = r"""
() => {
  const dateRe = /(20\d{2})\s*[.\-\/년]\s*(\d{1,2})\s*[.\-\/월]\s*(\d{1,2})/;
  const out = [];
  for (const el of document.querySelectorAll('tr, li, dl')) {
    if (el.querySelector('tr, li')) continue;           // 가장 안쪽 행만
    const text = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (text.length < 6 || text.length > 400) continue;
    if (!dateRe.test(text)) continue;
    let title = '', link = '';
    for (const a of el.querySelectorAll('a')) {
      const t = (a.innerText || a.getAttribute('title') || '').replace(/\s+/g, ' ').trim();
      if (t.length > title.length) {
        title = t;
        const h = a.getAttribute('href') || '';
        link = (h && !h.startsWith('javascript') && h !== '#') ? a.href : '';
      }
    }
    if (!title) title = text.replace(dateRe, '').trim();
    out.push({ title, text, link });
  }
  return out;
}
"""


def collect_boards():
    from playwright.sync_api import sync_playwright
    out, status = [], {}
    with sync_playwright() as p:
        br = p.chromium.launch()
        ctx = br.new_context(user_agent=UA, locale="ko-KR")
        for s in SOURCES:
            page = ctx.new_page()
            try:
                rows = None
                if time_left() <= 0:
                    raise RuntimeError("전체 수집 시간 초과로 이번 회차는 건너뜀")
                for attempt in range(2):              # 해외에서 느린 사이트가 있어 한 번 더 시도
                    try:
                        # 응답이 오기 시작하면 바로 진행하고, 목록이 그려질 때까지 최대 12초 대기
                        page.goto(s["url"], wait_until="commit", timeout=30000)
                        try:
                            page.wait_for_function(
                                "() => /20\\d{2}[.\\-\\/]\\d{1,2}[.\\-\\/]\\d{1,2}/.test(document.body ? document.body.innerText : '')",
                                timeout=12000)
                        except Exception:
                            pass
                        page.wait_for_timeout(2000)
                        rows = page.evaluate(EXTRACT_JS)
                        break
                    except Exception:
                        if attempt == 1 or time_left() < 120:
                            raise
                        time.sleep(3)
                n = 0
                for r in rows:
                    if not hit(r["title"], s.get("keywords")):
                        continue
                    n += 1
                    out.append({
                        "id": f"{s['name']}-{norm(r['title'])}",
                        "source": s["name"],
                        "group": s["group"],
                        "org": s["name"].split()[0],
                        "title": r["title"],
                        "kind": "",
                        "posted": to_date(r["text"]) or "",
                        "deadline": "",
                        "url": r["link"] or s["url"],
                    })
                status[s["name"]] = {"ok": True, "rows": len(rows), "hits": n}
            except Exception as e:
                status[s["name"]] = {"ok": False, "error": str(e)[:120]}
                print(f"[{s['name']}] 실패: {e}", file=sys.stderr)
            finally:
                page.close()
            time.sleep(2)                                   # 사이트 간 간격
        br.close()
    return out, status


# ---------------------------------------------------------------- 병합·저장
def main():
    old = {"items": []}
    if DATA.exists():
        old = json.loads(DATA.read_text(encoding="utf-8"))
    items = {it["id"]: it for it in old.get("items", [])}
    first_run = not items

    new = []
    key = os.environ.get("G2B_KEY", "").strip()
    g2b_ok = None
    if key:
        # 마지막으로 나라장터 조회에 성공한 시각부터 지금까지를 조회 (최대 3일).
        # 해외 서버에서 접속이 가끔 끊겨 한 회차를 건너뛰어도 다음 회차에서 메워진다
        last_ok = old.get("g2b_last_ok")
        if first_run or not last_ok:
            days = 3
        else:
            gap = (NOW - datetime.fromisoformat(last_ok)).total_seconds() / 86400
            days = min(3, max(1, int(gap) + 1))
        new += collect_g2b(key, days=days)
        pre, pre_ok = collect_g2b_prespec(key, days=days)
        new += pre
        g2b_ok = G2B_FAILS["n"] < 3 and time_left("g2b") > 0   # 시간 초과로 덜 받았으면 다음 회차에서 다시
    else:
        print("G2B_KEY 없음: 나라장터 건너뜀", file=sys.stderr)

    boards, status = collect_boards()
    new += boards
    status["나라장터"] = {"ok": bool(g2b_ok), "hits": sum(1 for n in new if n["source"] == "나라장터" and n["kind"] != "사전규격")}
    if not g2b_ok and key:
        status["나라장터"]["error"] = (G2B_FAILS["last"] or "시간 초과")[:200]
    if key:
        status["나라장터 사전규격"] = {"ok": pre_ok, "hits": len(pre)}

    stamp = NOW.strftime("%Y-%m-%d %H:%M")
    for n in new:
        if n["id"] in items:
            first = items[n["id"]].get("first_seen", stamp)
            items[n["id"]].update(n)
            items[n["id"]]["first_seen"] = first
        else:
            n["first_seen"] = stamp
            items[n["id"]] = n

    cutoff = (NOW - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    kept = [it for it in items.values() if (it.get("posted") or it["first_seen"][:10]) >= cutoff]
    mark_duplicates(kept)
    kept.sort(key=lambda x: (x.get("posted") or x["first_seen"]), reverse=True)

    DATA.parent.mkdir(exist_ok=True)
    last = dict(old.get("last_ok") or {})
    for name, st in status.items():
        if st.get("ok"):
            last[name] = stamp
    out = {"updated": stamp, "status": status, "last_ok": last, "items": kept}
    if g2b_ok:
        out["g2b_last_ok"] = NOW.isoformat()
    elif old.get("g2b_last_ok"):
        out["g2b_last_ok"] = old["g2b_last_ok"]
    DATA.write_text(json.dumps(out,
                               ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"완료: {len(kept)}건 (이번 수집 {len(new)}건)")


if __name__ == "__main__":
    main()