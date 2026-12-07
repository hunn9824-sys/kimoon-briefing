import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import json
import os
import re
import html
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))
DATA_FILE = "news_data.json"

# 수집 키워드 설정 (구글 뉴스 RSS)
QUERIES = [
    {
        "q": "(백화점 OR 유통업 OR 대형마트 OR 면세점) (노조 OR 임금 OR 근로 OR 인사 OR 노무 OR 파업)",
        "default_cat": "issue",
        "tag": "백화점·유통업",
    },
    {
        "q": "(민주노총 OR 한국노총) (파업 OR 교섭 OR 임금 OR 투쟁 OR 근로 OR 노사)",
        "default_cat": "issue",
        "tag": "양대노총",
    },
    {
        "q": "(근로기준법 OR 노동조합법 OR 노동관계법령 OR 중대재해처벌법) (발의 OR 개정 OR 입법 OR 논의 OR 국회)",
        "default_cat": "policy",
        "tag": "법령·발의",
    },
    {
        "q": "고용노동부 (보도자료 OR 정책 OR 지침 OR 근로감독 OR 발표 OR 개편)",
        "default_cat": "policy",
        "tag": "고용노동부",
    },
    {
        "q": "통상임금 OR 부당해고 OR \"직장 내 괴롭힘\" OR 노사협의회 OR 근로시간",
        "default_cat": "issue",
        "tag": "노무일반",
    },
]

RETAIL_WORDS = ["백화점", "유통", "면세점", "대형마트", "롯데쇼핑", "신세계", "현대백화점", "이마트", "홈플러스", "쿠팡"]
UNION_WORDS = ["민주노총", "한국노총", "양대노총"]
LAW_WORDS = ["발의", "개정안", "입법", "법안", "국회", "시행령", "법령", "논의"]
POLICY_WORDS = ["고용노동부", "노동부", "중앙노동위원회", "중노위", "최저임금위원회", "국회", "정부", "시행령", "입법예고"]


def clean_text(text):
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_title(title):
    return re.sub(r"[^가-힣a-zA-Z0-9]", "", title)


def classify_article(title, default_cat, base_tag):
    category = default_cat
    if any(w in title for w in POLICY_WORDS):
        category = "policy"

    # 우선순위(오늘의 주요 기사) 판별
    priority = False
    priority_badge = ""
    if any(w in title for w in RETAIL_WORDS):
        priority = True
        priority_badge = "유통업 노무"
    elif any(w in title for w in UNION_WORDS):
        priority = True
        priority_badge = "양대노총 동향"
    elif any(w in title for w in LAW_WORDS) and any(
        w in title for w in ["근로", "노동", "임금", "노조", "해고", "중대재해", "산재", "육아휴직", "정년"]
    ):
        priority = True
        priority_badge = "법령 발의·논의"

    # 세부 태그 생성
    tags = [base_tag]
    tag_map = {
        "통상임금": "통상임금",
        "부당해고": "부당해고",
        "괴롭힘": "직장 내 괴롭힘",
        "중대재해": "중대재해처벌법",
        "근로기준법": "근로기준법",
        "정년": "정년·고용",
        "파업": "노사관계",
        "교섭": "노사관계",
    }
    for kw, label in tag_map.items():
        if kw in title and label not in tags:
            tags.append(label)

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

            # 제목 끝의 " - 언론사명" 제거
            if press and raw_title.endswith(f" - {press}"):
                title = raw_title[: -(len(press) + 3)].strip()
            elif " - " in raw_title:
                parts = raw_title.rsplit(" - ", 1)
                title = parts[0].strip()
                if not press:
                    press = parts[1].strip()
            else:
                title = raw_title

            if not title or not link:
                continue

            try:
                dt = parsedate_to_datetime(pub_date_str).astimezone(KST)
            except Exception:
                dt = datetime.now(KST)

            date_str = dt.strftime("%Y-%m-%d")
            time_str = dt.strftime("%H:%M")

            category, priority, priority_badge, tags = classify_article(
                title, query_info["default_cat"], query_info["tag"]
            )

            items.append({
                "id": f"{date_str}-{abs(hash(normalize_title(title))) % 10000000}",
                "title": title,
                "press": press or "주요 언론",
                "date": date_str,
                "time": time_str,
                "url": link,
                "category": category,
                "priority": priority,
                "priorityBadge": priority_badge,
                "tags": tags,
            })
    except Exception as e:
        print(f"수집 중 오류 ({query_info['tag']}): {e}")
    return items


def main():
    # 기존 누적 데이터 불러오기 (지난 날짜 검색용)
    existing = []
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                existing = data.get("articles", [])
        except Exception:
            existing = []

    seen_titles = {normalize_title(a["title"]) for a in existing}
    new_articles = []

    for q in QUERIES:
        fetched = fetch_google_news(q)
        for art in fetched:
            norm = normalize_title(art["title"])
            if norm not in seen_titles:
                seen_titles.add(norm)
                new_articles.append(art)

    # 최근 90일 기사만 유지 (파일 크기 관리)
    cutoff = (datetime.now(KST) - timedelta(days=90)).strftime("%Y-%m-%d")
    merged = [a for a in (new_articles + existing) if a.get("date", "") >= cutoff]

    # 최신 날짜 → 주요 기사 → 최신 시간 순 정렬
    merged.sort(key=lambda x: (x["date"], 1 if x.get("priority") else 0, x["time"]), reverse=True)

    output = {
        "updatedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
        "totalCount": len(merged),
        "articles": merged,
    }

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"신규 기사 {len(new_articles)}건 추가 / 전체 {len(merged)}건 저장 완료")


if __name__ == "__main__":
    main()
