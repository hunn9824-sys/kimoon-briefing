import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import json
import os
import re
import html
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))
DATA_FILE = "news_data.json"

# 안전관리·산업재해 등 비(非)노무 실무 키워드 제외
EXCLUDE_WORDS = [
    "중대재해", "중대재해처벌법", "산재", "산업재해", "산업안전", "안전보건",
    "안전관리", "추락", "끼임", "매몰", "감전", "질식", "화재", "폭발",
    "사망사고", "건설현장", "공사장", "안전사고", "작업중지", "안전점검",
]

# 유통업 인사·노무 특화 수집 키워드
QUERIES = [
    {
        "q": "(백화점 OR 유통업 OR 대형마트 OR 면세점 OR 쇼핑몰) (노조 OR 임금 OR 근로 OR 인사 OR 노무 OR 파업 OR 교섭 OR 휴일 OR 의무휴업 OR 인력)",
        "default_cat": "issue",
        "tag": "백화점·유통업",
        "media_type": "general",
    },
    {
        "q": "(민주노총 OR 한국노총) (파업 OR 교섭 OR 임금 OR 근로기준법 OR 노사 OR 정년 OR 최저임금)",
        "default_cat": "issue",
        "tag": "양대노총",
        "media_type": "general",
    },
    {
        "q": "(근로기준법 OR 노동조합법 OR 노동관계법령 OR 최저임금법 OR 남녀고용평등법) (발의 OR 개정 OR 입법 OR 논의 OR 국회 OR 통과)",
        "default_cat": "policy",
        "tag": "법령·발의",
        "media_type": "general",
    },
    {
        "q": "고용노동부 (임금 OR 근로시간 OR 통상임금 OR 휴가 OR 육아휴직 OR 정년 OR 노사 OR 근로감독 OR 행정해석 OR 지침)",
        "default_cat": "policy",
        "tag": "고용노동부",
        "media_type": "general",
    },
    {
        "q": "통상임금 OR 부당해고 OR \"직장 내 괴롭힘\" OR 노사협의회 OR 주52시간 OR 포괄임금제 OR 연장근로 OR 연차수당",
        "default_cat": "issue",
        "tag": "임금·통상임금",
        "media_type": "general",
    },
    {
        "q": "site:labortoday.co.kr (유통 OR 백화점 OR 임금 OR 통상임금 OR 근로기준법 OR 노조 OR 교섭 OR 해고 OR 징계 OR 근로시간 OR 정년 OR 판례)",
        "default_cat": "issue",
        "tag": "매일노동뉴스",
        "media_type": "labortoday",
    },
    {
        "q": "site:worklaw.co.kr (임금 OR 통상임금 OR 근로기준법 OR 노조 OR 해고 OR 징계 OR 근로시간 OR 판례 OR 유통 OR 인사 OR 노동법 OR 연차)",
        "default_cat": "issue",
        "tag": "월간노동법률",
        "media_type": "worklaw",
    },
]

RETAIL_WORDS = ["백화점", "유통", "면세점", "대형마트", "롯데쇼핑", "신세계", "현대백화점", "이마트", "홈플러스", "쿠팡", "올리브영", "편의점"]
UNION_WORDS = ["민주노총", "한국노총", "양대노총"]
LAW_WORDS = ["발의", "개정안", "입법", "법안", "국회", "시행령", "법령", "논의", "통과"]
POLICY_WORDS = ["고용노동부", "노동부", "중앙노동위원회", "중노위", "최저임금위원회", "국회", "정부", "시행령", "입법예고", "행정해석"]

# 중복 판별 시 무시할 일반적인 단어(노무 공통어·기사 관용어)
STOP_WORDS = {
    "기자", "오늘", "관련", "대한", "위해", "이번", "논란", "이유", "발표", "추진", "검토", "예정",
    "속보", "단독", "종합", "영상", "포토", "뉴스", "보도", "진행", "개최", "실시", "대응", "강화",
    "마련", "확대", "방안", "우려", "목소리", "본격", "시작", "나서", "열어", "개소", "제작", "예방",
    "방지", "활용", "직장", "괴롭힘", "근로", "노동", "노무", "임금", "노조", "인사", "기업", "직원",
}
JOSA_PATTERN = re.compile(r"(에서|으로|까지|부터|에게|처럼|보다|라는|하고|에는|에도|은|는|이|가|을|를|의|에|로|과|와|도|만|들)$")


def clean_text(text):
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip()


def is_excluded(title):
    return any(w in title for w in EXCLUDE_WORDS)


def normalize_for_compare(title):
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", title)
    t = re.sub(r"[^가-힣a-zA-Z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def extract_tokens(title):
    norm = normalize_for_compare(title)
    tokens = set()
    for raw in norm.split():
        w = JOSA_PATTERN.sub("", raw) if len(raw) >= 3 else raw
        if len(w) >= 2 and w not in STOP_WORDS:
            tokens.add(w)
    return tokens


def is_similar_article(a_title, a_date, b_title, b_date):
    try:
        d1 = datetime.strptime(a_date, "%Y-%m-%d")
        d2 = datetime.strptime(b_date, "%Y-%m-%d")
        if abs((d1 - d2).days) > 3:
            return False
    except Exception:
        pass

    n1 = normalize_for_compare(a_title).replace(" ", "")
    n2 = normalize_for_compare(b_title).replace(" ", "")
    if not n1 or not n2:
        return False
    if n1 == n2:
        return True

    # 1) 문자열 유사도
    if SequenceMatcher(None, n1, n2).ratio() >= 0.42:
        return True

    # 2) 핵심 고유어(조사·공통어 제거) 겹침 체크
    t1 = extract_tokens(a_title)
    t2 = extract_tokens(b_title)
    if not t1 or not t2:
        return False

    common = set()
    for w1 in t1:
        for w2 in t2:
            if w1 == w2 or (len(w1) >= 2 and len(w2) >= 2 and (w1 in w2 or w2 in w1)):
                common.add(min(w1, w2, key=len))

    min_len = min(len(t1), len(t2))
    if len(common) >= 2:
        return True
    if min_len >= 2 and (len(common) / min_len) >= 0.4:
        return True

    return False


def detect_media_type(press, url, default_type):
    if default_type in ("labortoday", "worklaw"):
        return default_type
    if "매일노동뉴스" in press or "labortoday.co.kr" in url:
        return "labortoday"
    if "노동법률" in press or "worklaw.co.kr" in url:
        return "worklaw"
    return "general"


def classify_article(title, default_cat, base_tag):
    category = default_cat
    if any(w in title for w in POLICY_WORDS):
        category = "policy"

    priority = False
    priority_badge = ""
    if any(w in title for w in RETAIL_WORDS):
        priority = True
        priority_badge = "유통업 노무"
    elif any(w in title for w in UNION_WORDS):
        priority = True
        priority_badge = "양대노총 동향"
    elif any(w in title for w in LAW_WORDS) and any(
        w in title for w in ["근로", "노동", "임금", "노조", "해고", "육아휴직", "정년", "최저임금", "연차"]
    ):
        priority = True
        priority_badge = "법령 발의·논의"

    tags = []
    if base_tag not in ("매일노동뉴스", "월간노동법률"):
        tags.append(base_tag)

    tag_rules = [
        (["백화점", "유통", "면세점", "대형마트", "롯데쇼핑", "신세계", "현대백화점", "이마트", "홈플러스"], "백화점·유통업"),
        (["민주노총", "한국노총", "양대노총"], "양대노총"),
        (["발의", "개정안", "입법", "법안", "시행령", "근로기준법", "노동조합법"], "법령·발의"),
        (["고용노동부", "노동부", "중노위", "중앙노동위원회", "행정해석"], "고용노동부"),
        (["통상임금", "임금", "최저임금", "포괄임금", "수당", "상여금", "퇴직금"], "임금·통상임금"),
        (["근로시간", "주52시간", "연장근로", "휴일", "연차", "휴가", "교대근무", "의무휴업"], "근로시간·휴일"),
        (["부당해고", "해고", "징계", "괴롭힘", "인사발령", "전보", "권고사직"], "해고·징계"),
        (["노조", "교섭", "파업", "단체협약", "노사협의회", "임단협", "쟁의"], "노사·교섭"),
    ]
    for keywords, label in tag_rules:
        if any(k in title for k in keywords) and label not in tags:
            tags.append(label)

    if not tags:
        tags.append("노사·교섭")

    return category, priority, priority_badge, tags[:3]


def fetch_google_news(query_info):
    encoded_q = urllib.parse.quote(query_info["q"])
    url = f"https://news.google.com/rss/search?q={encoded_q}&hl=ko&gl=KR&ceid=KR:ko"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    items = []
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        for item in root.findall(".//item")[:20]:
            raw_title = clean_text(item.findtext("title", ""))
            link = item.findtext("link", "").strip()
            pub_date_str = item.findtext("pubDate", "")
            source_el = item.find("source")
            press = clean_text(source_el.text) if source_el is not None and source_el.text else ""

            if press and raw_title.endswith(f" - {press}"):
                title = raw_title[: -(len(press) + 3)].strip()
            elif " - " in raw_title:
                parts = raw_title.rsplit(" - ", 1)
                title = parts[0].strip()
                if not press:
                    press = parts[1].strip()
            else:
                title = raw_title

            if not title or not link or is_excluded(title):
                continue

            try:
                dt = parsedate_to_datetime(pub_date_str).astimezone(KST)
            except Exception:
                dt = datetime.now(KST)

            date_str = dt.strftime("%Y-%m-%d")
            time_str = dt.strftime("%H:%M")

            media_type = detect_media_type(press, link, query_info["media_type"])
            category, priority, priority_badge, tags = classify_article(
                title, query_info["default_cat"], query_info["tag"]
            )

            items.append({
                "id": f"{date_str}-{abs(hash(normalize_for_compare(title))) % 10000000}",
                "title": title,
                "press": press or ("매일노동뉴스" if media_type == "labortoday" else "월간노동법률" if media_type == "worklaw" else "주요 언론"),
                "date": date_str,
                "time": time_str,
                "url": link,
                "category": category,
                "mediaType": media_type,
                "priority": priority,
                "priorityBadge": priority_badge,
                "tags": tags,
            })
    except Exception as e:
        print(f"수집 중 오류 ({query_info['tag']}): {e}")
    return items


def deduplicate_articles(articles):
    # 최신 날짜 → 주요 기사 → 최신 시간 순으로 정렬 후, 유사 기사는 1건만 유지
    articles.sort(key=lambda x: (x["date"], 1 if x.get("priority") else 0, x.get("time", "")), reverse=True)
    kept = []
    for art in articles:
        if is_excluded(art["title"]):
            continue
        m_type = art.get("mediaType", "general")
        duplicate = False
        for existing in kept:
            if existing.get("mediaType", "general") != m_type:
                continue
            if is_similar_article(art["title"], art["date"], existing["title"], existing["date"]):
                duplicate = True
                break
        if not duplicate:
            kept.append(art)
    return kept


def main():
    existing = []
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                for a in data.get("articles", []):
                    if is_excluded(a.get("title", "")):
                        continue
                    m_type = detect_media_type(a.get("press", ""), a.get("url", ""), a.get("mediaType", "general"))
                    base_tag = "백화점·유통업" if any(w in a["title"] for w in RETAIL_WORDS) else "노사·교섭"
                    cat, pri, p_badge, tags = classify_article(a["title"], a.get("category", "issue"), base_tag)
                    a["mediaType"] = m_type
                    a["category"] = cat
                    a["priority"] = pri
                    a["priorityBadge"] = p_badge
                    a["tags"] = tags
                    existing.append(a)
        except Exception:
            existing = []

    fetched_all = []
    for q in QUERIES:
        fetched_all.extend(fetch_google_news(q))

    cutoff = (datetime.now(KST) - timedelta(days=90)).strftime("%Y-%m-%d")
    combined = [a for a in (fetched_all + existing) if a.get("date", "") >= cutoff]
    cleaned = deduplicate_articles(combined)

    output = {
        "updatedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
        "totalCount": len(cleaned),
        "articles": cleaned,
    }

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"중복 제거 완료: 총 {len(cleaned)}건 저장")


if __name__ == "__main__":
    main()
