#!/usr/bin/env python3
"""Scheduled collector for the GitHub Pages OBS/PRISM breaking-news overlay.

Standard library only; use in GitHub Actions. Headlines are not independent
fact-checks. Review broadcasting permissions before public redistribution.
"""
from __future__ import annotations

import argparse
import hashlib
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor, as_completed
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

from ai_news import BREAKING_RE, VERSION as AI_REVIEW_VERSION, breaking_caption, comparable_caption, too_similar_caption
from ai_news import unsuitable_automatic_item, LIGHT_BROADCAST_REASON, stale_event_title, stale_automatic_item, stale_prior_report, STALE_EVENT_REASON
from live_gate import broadcast_session
import kma

ROOT = Path(__file__).resolve().parent
STORE_PATH = ROOT / "data" / "seen.json"
OUT_PATH = ROOT / "private" / "payload.json"
CONFIG_PATH = ROOT / "config.json"
UTC = timezone.utc
RSS_WORKERS = 8

# RSS feeds are retrieved server-side: mobile devices do not directly contact them.
# KBS/MBC discovery via Google News; not official broadcaster RSS.
# JTBC primary feed is the user-provided breaking RSS.
# Google News searches are discovery only; original publisher is checked below.
# Extra focused personnel searches help keep time-sensitive Korean appointments
# from being buried in large general politics feeds.
NEWS_FEEDS = {
    "KBS": "https://news.google.com/rss/search?" + urlencode({
        "q": "site:news.kbs.co.kr (대통령 OR 국회 OR 민주당 OR 국민의힘 OR 특검 OR 정치 OR 계엄 OR 최교진 OR 최민희 OR 정청래 OR 장관 OR 법사위 OR 청문보고서 OR 인사청문 OR 법무 OR 윤리심판원 OR 중징계 OR 당원권 OR 발탁 OR 사의) when:6h",
        "hl": "ko", "gl": "KR", "ceid": "KR:ko"
    }),
    "MBC": "https://news.google.com/rss/search?" + urlencode({
        "q": "site:imnews.imbc.com (대통령 OR 국회 OR 민주당 OR 국민의힘 OR 특검 OR 정치 OR 계엄 OR 최교진 OR 최민희 OR 정청래 OR 장관 OR 법사위 OR 청문보고서 OR 인사청문 OR 법무 OR 윤리심판원 OR 중징계 OR 당원권 OR 발탁 OR 사의) when:6h",
        "hl": "ko", "gl": "KR", "ceid": "KR:ko"
    }),
    "JTBC": "https://news-ex.jtbc.co.kr/v1/get/rss/newsflesh",
    "연합뉴스": "https://news.google.com/rss/search?" + urlencode({
        "q": "site:yna.co.kr (대통령 OR 국회 OR 민주당 OR 국민의힘 OR 최교진 OR 최민희 OR 정청래 OR 장관 OR 차관 OR 법사위 OR 청문보고서 OR 법무 OR 윤리심판원 OR 중징계 OR 당원권 OR 발탁 OR 사퇴 OR 사의) when:6h",
        "hl": "ko", "gl": "KR", "ceid": "KR:ko"
    }),
}
JTBC_BACKUP = "https://fs.jtbc.co.kr/RSS/newsflash.xml"
MBC_DIRECT_POLITICS_RSS = "https://imnews.imbc.com/rss/news/news_01.xml"
JTBC_DIRECT_POLITICS_RSS = "https://news-ex.jtbc.co.kr/v1/get/rss/section/10"
# Official Yonhap feeds. Commercial RSS use requires prior written permission:
# https://www.yna.co.kr/rss/index
YONHAP_DIRECT_POLITICS_RSS = "https://www.yna.co.kr/rss/politics.xml"
YONHAP_DIRECT_LATEST_RSS = "https://www.yna.co.kr/rss/news.xml"
DIRECT_RSS_FEEDS = [
    ("JTBC", NEWS_FEEDS["JTBC"]), ("JTBC", JTBC_BACKUP),
    ("JTBC", JTBC_DIRECT_POLITICS_RSS), ("MBC", MBC_DIRECT_POLITICS_RSS),
    ("연합뉴스", YONHAP_DIRECT_POLITICS_RSS), ("연합뉴스", YONHAP_DIRECT_LATEST_RSS),
]
PUBLISHER_DOMAINS = {
    "KBS": "kbs.co.kr", "MBC": "imbc.com",
    "JTBC": "jtbc.co.kr", "연합뉴스": "yna.co.kr",
}

def publisher_matches(source: str, link: str) -> bool:
    host = (urlparse(link).hostname or "").lower()
    expected = PUBLISHER_DOMAINS.get(source)
    return bool(expected and (host == expected or host.endswith("." + expected)))
JTBC_POLITICS_SEARCH = "https://news.google.com/rss/search?" + urlencode({
    "q": "site:news.jtbc.co.kr (대통령 OR 국회 OR 민주당 OR 국민의힘 OR 특검 OR 정치 OR 계엄 OR 최교진 OR 최민희 OR 정청래 OR 장관 OR 법사위 OR 청문보고서 OR 인사청문 OR 법무 OR 윤리심판원 OR 중징계 OR 당원권 OR 발탁 OR 사퇴) when:6h",
    "hl": "ko", "gl": "KR", "ceid": "KR:ko"
})
PERSONNEL_TERMS = "(사의 OR 사퇴 OR 사임 OR 사표 OR 발탁 OR 지명 OR 임명 OR 내정 OR 경질 OR 해임 OR 교체 OR 인선 OR 후보자)"
FOCUSED_FEEDS = [
    (source, "https://news.google.com/rss/search?" + urlencode({
        "q": f"site:{domain} (교육부 OR 최교진 OR 장관 OR 차관 OR 국무총리 OR 대통령실 OR 국정원장 OR 국가정보원 OR 외교부 OR 통일부 OR 행안부 OR 문체부 OR 개각 OR 법사위 OR 법무부 OR 법무) {PERSONNEL_TERMS} when:6h",
        "hl": "ko", "gl": "KR", "ceid": "KR:ko"
    }))
    for source, domain in (
        ("KBS", "news.kbs.co.kr"),
        ("MBC", "imnews.imbc.com"),
        ("JTBC", "news.jtbc.co.kr"),
        ("연합뉴스", "yna.co.kr"),
    )
]


# The general political query can bury a time-sensitive national party ethics
# decision in its first 100 Google News results. Focused discovery is
# publisher-verified like all other Google News search feeds.
ETHICS_FEEDS = [
    (source, "https://news.google.com/rss/search?" + urlencode({
        "q": f"site:{domain} (윤리심판원 OR 중앙당윤리위 OR 징계위원회) "
             "(중징계 OR 징계 의결 OR 당원권 OR 당원자격 OR 당직자격 OR 제명) when:6h",
        "hl": "ko", "gl": "KR", "ceid": "KR:ko"
    }))
    for source, domain in (
        ("KBS", "news.kbs.co.kr"),
        ("MBC", "imnews.imbc.com"),
        ("JTBC", "news.jtbc.co.kr"),
        ("연합뉴스", "yna.co.kr"),
    )
]

# Dedicated presidential-news search: the general politics query can bury
# direct presidential quotes, including their two Sino-Korean glyph variants.
# 연합뉴스 is a first-class source, with the same original publisher check.
PRESIDENT_FEEDS = [
    (source, "https://news.google.com/rss/search?" + urlencode({
        "q": f'site:{domain} ("이 대통령" OR "이재명 대통령" OR "李대통령" OR "李대통령") '
             '(지시 OR 발언 OR 위임 OR 부여 OR 정책 OR 개혁 OR 국정과제 OR 부동산 OR 집값 OR 전월세 OR 주택 OR 실거래 OR 속보) when:4h',
        "hl": "ko", "gl": "KR", "ceid": "KR:ko"
    }))
    for source, domain in (
        ("KBS", "news.kbs.co.kr"),
        ("MBC", "imnews.imbc.com"),
        ("JTBC", "news.jtbc.co.kr"),
        ("연합뉴스", "yna.co.kr"),
    )
]

# Domestic civil-defense warning discovery. These queries never promote a
# missile launch/military activity story unless a Korean area's 경계경보 was
# actually issued, lifted, or corrected in the verified publisher headline.
WARNING_FEEDS = [
    (source, "https://news.google.com/rss/search?" + urlencode({
        "q": f'site:{domain} ("경계경보" OR "경계 경보") when:6h',
        "hl": "ko", "gl": "KR", "ceid": "KR:ko"
    }))
    for source, domain in (
        ("KBS", "news.kbs.co.kr"),
        ("MBC", "imnews.imbc.com"),
        ("JTBC", "news.jtbc.co.kr"),
        ("연합뉴스", "yna.co.kr"),
    )
]


# Additional discovery only: GPT determines actual severity and urgency.
DISASTER_FEEDS = [
    (source, "https://news.google.com/rss/search?" + urlencode({
        "q": f'site:{domain} (중대재해 OR 산업재해 OR 대형화재 OR 산불 OR 붕괴 OR 폭발 OR 침수 OR 홍수 OR 태풍 OR 열차사고 OR 여객기 OR 여객선 OR 인명피해 OR 위급재난문자 OR 긴급재난문자 OR 대피명령 OR 대피령 OR 산사태) when:2h',
        "hl": "ko", "gl": "KR", "ceid": "KR:ko"
    }))
    for source, domain in (
        ("KBS", "news.kbs.co.kr"), ("MBC", "imnews.imbc.com"),
        ("JTBC", "news.jtbc.co.kr"), ("연합뉴스", "yna.co.kr")
    )
]

# Select verified recent politics articles with or without a breaking badge.
POLITICAL_RE = re.compile(
    r"대통령|대통령실|청와대|국회|법사위|법제사법위원회|인사청문|청문보고서|국정|정치|여당|야당|민주당|국민의힘|조국혁신당|"
    r"국무회의|정부|총리|장관|정당|선거|대선|총선|지방선거|의원|특검|탄핵|"
    r"검찰|헌법재판소|헌재|이재명|(?:李|李)\s*대통령|윤석열|정청래|김민석|조희대|계엄|내란|"
    r"민주유공자|사법개혁|정책발표|국정과제|공직|최교진|최민희|"
    r"교육부|교육장관|교육부장관|장관|차관|총리|부총리|"
    r"보건복지부|복지부|국토교통부|국토부|고용노동부|노동부|"
    r"금융감독원|경찰청|기상청|행정안전부|기획재정부|산업통상부|"
    r"사의|사표|사퇴|사임|임명|발탁|내정|지명|경질|해임|인사|인선|개각|국정원장|국가정보원|외교부|통일부|행안부|문체부"
)
# Source labels marked as exclusive are deliberately excluded even if they
# report an otherwise eligible concrete event. The check runs on the original
# publisher headline before any paraphrase or category selection.
EXCLUSIVE_TAG_RE = re.compile(
    r"[\[［【(（]\s*단독(?:\s*보도)?\s*[\]］】)）]"
)


# Explicit viewer-side editorial exclusions: do not broadcast National Election
# Commission / election-fraud coverage, regardless of the publisher or whether
# a shortened caption still contains the original terms.
EXCLUDED_ELECTION_TOPIC_RE = re.compile(
    r"선\s*관\s*위|선거\s*관리\s*위원회|부정\s*선거|선거\s*(?:조작|부정)|"
    r"(?:사전\s*)?(?:투표|개표|투표지|투표함)\s*(?:조작|부정)|"
    r"(?:조작|부정)\s*(?:투표|개표|투표지|투표함)"
)

# User-requested exclusion of all Reform Party / 조국혁신당-related coverage,
# including items whose rewritten caption no longer names the party.
EXCLUDED_PARTY_TOPIC_RE = re.compile(r"조국\s*혁신당|혁신당")

# A local office/personnel reshuffle is usually not national breaking news.
# Apply only when the headline includes a personnel action, so local-policy
# decisions and high-impact incidents elsewhere in the ticker remain eligible.
LOCAL_MINOR_PERSONNEL_POST_RE = re.compile(
    r"경제자유구역청(?:장)?|부시장|부지사|부군수|부구청장|"
    r"(?:시청|도청|군청|구청).{0,35}?(?:국장|과장|실장|본부장|센터장|사업소장)|"
    r"(?:도시|관광|시설관리|교통|환경|개발|문화|체육)\s*(?:공사|공단|재단)"
    r".{0,18}?(?:이사장|사장|대표|원장|본부장)|"
    r"(?:시|도|군|구)\s*(?:산하|소속).{0,30}?"
    r"(?:국장|과장|실장|본부장|센터장|이사장|사장|대표)"
)


def excluded_ticker_topic(title: str) -> bool:
    """Reject exclusive tags, election topics and minor local personnel."""
    return bool(EXCLUSIVE_TAG_RE.search(title)
        or EXCLUDED_ELECTION_TOPIC_RE.search(title)
        or EXCLUDED_PARTY_TOPIC_RE.search(title) or (
        GOVERNMENT_PERSONNEL_ACTION_RE.search(title)
        and LOCAL_MINOR_PERSONNEL_POST_RE.search(title)
    ))


# Conservative editorial exclusion: title-only rules have false positives and false negatives.
# The overlay must not be described as neutral or comprehensive news coverage.
DEM_ACTORS = re.compile(
    r"더불어민주당|민주당|민주\s*진영|여당|집권\s*여당|與\s*(?:대표|의원|지도부)|"
    r"이재명|[李李]\s*대통령|이\s*대통령|정청래|김민석|최민희|"
    r"대통령실|현\s*정부|국정\s*운영"
)
NEGATIVE_TERMS = re.compile(
    r"압수수색|소환|구속|체포|기소|유죄|징역|실형|비리|부패|뇌물|"
    r"사퇴|사임|징계|제명|불법|위법|벌금|당내\s*논란|공천\s*의혹|"
    r"지지율\s*(?:하락|급락)|의혹|논란|비판|비난|공방|반발|책임론|"
    r"문책|질타|특혜|실패|부실|무능|사과\s*(?:요구|촉구)|"
    r"탄핵\s*(?:요구|촉구)|수사\s*(?:요구|촉구)"
)
PROGRESSIVE_ACTORS = re.compile(r"범진보|진보\s*(?:진영|정당|정치권|후보|의원|당|인사|단체)|정의당|진보계|친명\s*(?:계|파|진영|인사|의원|후보|그룹|핵심)?|친\s*이재명")
ADVERSE_OUTCOME = re.compile(
    r"낙선|패배|부결|파면|직위\s*상실|당선\s*무효|당원권.{0,12}?정지|"
    r"지지율.{0,8}(?:하락|급락)|승인\s*거부"
)
ANTI_LEE_ADVERSE = re.compile(
    r"(?:반명\s*(?:계|파|인사|진영|의원)|이재명\s*(?:대통령\s*)?반대파).{0,42}?"
    r"(?:압수수색|소환|구속|체포|기소|유죄|징역|실형|사퇴|사임|징계|제명|당원권\s*정지|낙선|패배|파면|벌금|당선\s*무효)"
)
MEMBER_SUSPENSION = r"당원권.{0,12}?정지"
# Headline-only editorial selection is fallible; negative terms for unrelated
# public figures do not necessarily indicate criticism of the governing party.


# Exclude opposition-led anti-government street rallies and response stories
# about those same rallies. This is an editorial choice, not a neutral news feed.
RALLY_EVENT_RE = re.compile(
    r"장외\s*(?:집회|투쟁)|정권\s*규탄|(?:대통령|정권|정부|이재명)\s*(?:퇴진|규탄)|"
    r"반정부\s*(?:집회|시위)|퇴진\s*(?:집회|시위)"
)
RALLY_CONTEXT_RE = re.compile(
    r"국민의힘|국힘|보수\s*(?:단체|진영)|야당|대구|이재명|李\s*대통령"
)


def excluded_anti_government_rally(title: str) -> bool:
    return bool(RALLY_EVENT_RE.search(title) and RALLY_CONTEXT_RE.search(title))


# Deliberate editorial scope: this ticker covers South Korean domestic politics
# only. A Korean broadcaster covering foreign/world news does not make it domestic.
# First reject explicit foreign names and international events, then require an
# identifiable South Korean actor, institution or domestic-policy context.
FOREIGN_NEWS_RE = re.compile(
    r"\bFBI\b|\bCIA\b|\bEU\b|\bNATO\b|\bUN\b|\bG7\b|\bG20\b|"
    r"트럼프|바이든|푸틴|시진핑|젤렌스키|마크롱|다카이치|"
    r"미국|미\s*연방|美\s*(?:대선|정부|대통령|공화|민주|의회|연방|FBI|법원|증시)|"
    r"중국|中\s*(?:정부|당국|공산당|주석)|일본|日\s*(?:총리|정부|여당|야당)|"
    r"러시아|우크라이나|대만|홍콩|북한|평양|김정은|"
    r"영국|프랑스|독일|이탈리아|스페인|유럽|캐나다|호주|"
    r"인도네시아|베트남|태국|필리핀|싱가포르|인도|파키스탄|"
    r"이스라엘|팔레스타인|가자지구|이란|이라크|시리아|중동|"
    r"멕시코|브라질|아르헨티나|남아공|남아프리카공화국|에티오피아|페루|"
    r"칠레|콜롬비아|나이지리아|케냐|튀르키예|튀르키에|사우디|"
    r"말레이시아|뉴질랜드|폴란드|스웨덴|네덜란드|스위스|"
    r"아프리카|남미|"
    r"국제\s*(?:뉴스|정세|사회|회의|기구|분쟁)|해외|외신|"
    r"정상회담|국제사회|유엔|연합국|중동전쟁|미군",
    re.I,
)
DOMESTIC_CONTEXT_RE = re.compile(
    r"대한민국|한국|국내|우리나라|이재명|이\s*대통령|[李李]\s*대통령|尹\s*대통령|윤석열|최교진|"
    r"민주당|국민의힘|국힘|조국혁신당|정청래|최민희|김민석|조희대|추미애|교육부|"
    r"교육장관|교육부장관|국무위원|정부서울청사|정부세종청사|"
    r"국회|법사위|법제사법위원회|인사청문|청문보고서|대통령실|청와대|국무회의|국무총리|국정|정부|"
    r"헌법재판소|헌재|대법원|검찰|특검|지방선거|수능|교육부|"
    r"서울|경기|인천|부산|대구|광주|대전|울산|세종|충북|충남|"
    r"경북|경남|전북|전남|강원|제주|여의도|용산|"
    r"국회의원|행정안전부|기획재정부|금융위원회|민생|법무부|"
    r"보건복지부|복지부|국토교통부|국토부|고용노동부|노동부|"
    r"금융감독원|경찰청|기상청|산업통상부|"
    r"국정원장|국가정보원|국정원|개각|인선|외교부|외교장관|통일부|통일장관|행안부|행안장관|문체부|문체장관|문화체육관광부|강금실|임웅순|홍익표|한준호|강유정",
    re.I,
)


def domestic_politics_only(title: str) -> bool:
    return bool(DOMESTIC_CONTEXT_RE.search(title) and
                not FOREIGN_NEWS_RE.search(title))


# Priority for substantive, confirmed Korean government appointments/exits.
# Mere demands, speculation or "should resign" stories are not confirmations.
GOVERNMENT_PERSONNEL_ACTOR_RE = re.compile(
    r"최교진|교육부|국무총리|부총리|국무위원|대통령실|장관|차관|"
    r"비서실장|수석비서관|청장|장관급|차관급|국정원장|국가정보원장|개각|외교부|통일부|행안부|문체부"
)
GOVERNMENT_PERSONNEL_ACTION_RE = re.compile(
    r"사의|사표|사직서|사퇴|사임|경질|해임|교체|발탁|내정|지명|임명"
)
UNCONFIRMED_APPOINTMENT_RE = re.compile(
    r"촉구|요구|압박|가능성|거론|검토|전망|발탁설|사퇴설|임명설|"
    r"인사설|교체설|지명설|내정설|하마평|유력|관측|하라|해야|할까|하나|추측|루머|확인\s*어렵|철회\s*요구"
)


# Criticism about a resignation is not an official personnel announcement.
# Exclude reactive statements from every political party consistently.
PARTY_NAME_PATTERN = r"(?:국민의힘|국힘|더불어민주당|민주당|민주|조국혁신당|혁신당)"
PARTY_QUOTED_OPINION_RE = re.compile(
    PARTY_NAME_PATTERN + r"\s*(?:대변인|대표|원내대표)?\s*(?:[:：,，]\s*)?[“\"‘'「『]"
)
PARTY_REACTION_RE = re.compile(
    PARTY_NAME_PATTERN + r".{0,55}?"
    r"(?:논평|반박|비판|비난|규탄|공세|책임론|공방|"
    r"못\s*믿|끝날\s*일\s*아냐|끝날\s*일\s*아니|"
    r"끝날\s*문제\s*아니|사퇴로\s*끝날|사퇴만으론|"
    r"사퇴에\s*그쳐선|책임\s*물어야)"
)


def party_commentary(title: str) -> bool:
    clean = BREAKING_RE.sub("", title, count=1).strip()
    return bool(PARTY_QUOTED_OPINION_RE.search(clean)
                or PARTY_REACTION_RE.search(clean))


def confirmed_personnel_news(title: str) -> bool:
    return bool(not excluded_ticker_topic(title)
                and domestic_politics_only(title)
                and not party_commentary(title)
                and GOVERNMENT_PERSONNEL_ACTOR_RE.search(title)
                and GOVERNMENT_PERSONNEL_ACTION_RE.search(title)
                and not UNCONFIRMED_APPOINTMENT_RE.search(title))



def now_utc() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_date(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        date = parsedate_to_datetime(s)
    except (ValueError, TypeError, IndexError):
        try:
            date = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    # Source feeds occasionally omit their timezone; treat such dates as UTC
    # instead of inheriting the runner's local timezone.
    if date.tzinfo is None:
        date = date.replace(tzinfo=UTC)
    return date.astimezone(UTC)


def get_url(url: str, *, attempts: int = 2, timeout: int = 12) -> bytes:
    last_error = None
    for n in range(attempts):
        try:
            req = Request(url, headers={
                "User-Agent": "OBS-Korean-Breaking-Alerts/1.0 (+GitHub Pages; personal news monitor)",
                "Accept": "application/xml,text/xml,application/rss+xml,application/json,*/*",
            })
            with urlopen(req, timeout=timeout) as response:
                return response.read(4_000_000)
        except Exception as exc:
            last_error = exc
            if n < attempts - 1:
                time.sleep(2)
    raise RuntimeError(f"Failed {url}: {last_error}")


def read_json(path: Path, default: dict) -> dict:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else default
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def clean_title(title: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", "", title or ""))
    text = re.sub(r"\s*[-|]\s*(?:KBS\s*뉴스|KBS뉴스|MBC\s*뉴스|MBC뉴스|MBC|JTBC\s*뉴스|JTBC|연합뉴스)\s*$", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:160]


MAJOR_DECISION_RE = re.compile(
    r"(?:국회|법사위|법제사법위원회|국무회의|헌법재판소|헌재|대법원|대통령실|선관위|정부)"
    r".{0,85}?(?:가결|부결|의결|법안\s*통과|예산안\s*통과|(?:인사)?청문(?:경과)?보고서\s*채택|최종\s*확정|선고|파면|기각|발효|공포)"
)


# This is intentionally much narrower than domestic military coverage.
# Only a confirmed area-level 경계경보 change is an eligible alert.
WARNING_LOCATION_RE = re.compile(
    r"울릉도|울릉군|독도|백령도|연평도|연천군|파주시|철원군|고성군|강화군|"
    r"서울|부산|인천|대구|광주|대전|울산|세종|경기도|강원도|충청북도|충청남도|"
    r"전라북도|전라남도|경상북도|경상남도|제주도|경기|강원|충북|충남|전북|"
    r"전남|경북|경남|제주|(?:[가-힣]{2,8})(?:시|군)"
)
WARNING_UNCONFIRMED_RE = re.compile(
    r"훈련|모의|가상|예행|테스트|예고|예정|가능성|검토|대비|시뮬레이션|"
    r"오보|오발령|잘못\s*발령|발령\s*요청|발령\s*촉구|발령\s*시|"
    r"발령\s*때|발령\s*한다면|발령\s*방안"
)


def confirmed_warning_caption(title: str) -> str | None:
    """Only a reported domestic 경계경보 state change, never a missile headline.

    Strip any military explanation and retain just the region and alert state.
    This is an editorial news overlay, not a replacement for public alerts.
    """
    clean = clean_title(BREAKING_RE.sub("", title, count=1)).replace("경계 경보", "경계경보")
    if "경계경보" not in clean or WARNING_UNCONFIRMED_RE.search(clean):
        return None
    if not re.search(r"경계경보.{0,55}(?:발령|해제|정정)|(?:발령|해제|정정).{0,55}경계경보", clean):
        return None
    # Require a concrete Korean locality rather than a generic military event.
    locations = [match for match in WARNING_LOCATION_RE.finditer(clean)
                 if not match.group().startswith(("북한", "러시아"))]
    if not locations:
        return None
    alert_pos = clean.find("경계경보")
    # Prefer the locality closest to the actual warning rather than a foreign
    # military actor mentioned in a preceding explanatory clause.
    area = min(locations, key=lambda m: abs(m.start() - alert_pos)).group()
    if area in ("울릉도", "울릉군"):
        area = "울릉도"
    # A combined "issued and lifted" story reports the most recent state.
    state = "해제" if "해제" in clean else ("정정" if "정정" in clean else "발령")
    return f"{area} 경계경보 {state}"


def important_politics_news(title: str) -> bool:
    # Routine visits, remarks and party reactions are not a breaking headline.
    if (excluded_ticker_topic(title) or party_commentary(title)
            or secondary_court_explainer(title)):
        return False
    return bool(confirmed_personnel_news(title)
                or BREAKING_RE.search(title)
                or MAJOR_DECISION_RE.search(title))


# Do not repackage older events as fresh breaking news.
RECAPPED_EVENT_RE = re.compile(r"지난\s*(?:주|달|해|\d+\s*(?:일|주|개월))|어제|그제|과거|회고|재조명|당시")

CONFIRMED_NATIONAL_ACTION_RE = re.compile(
    r"(?:국회|정부|대통령실|청와대|대통령|헌법재판소|헌재|대법원|국무회의|"
    r"특검|검찰|기획재정부|금융위원회|금융당국)"
    r".{0,65}?(?:가결|부결|의결|통과|선고|판결|파면|기각|구속|체포|기소|"
    r"최종\s*확정|공식\s*발표|발효|공포|시행|승인|재가|지시|제정|개정|항소|상고)"
)
UNCONFIRMED_EVENT_RE = re.compile(
    r"(?:인사|사퇴|교체|임명|경질|발탁)설|수사\s*착수설|발표설|확대설|시행설|"
    r"가능성|관측|전망|검토|촉구|요구|"
    r"예정|예고|논의\s*중|추측|하마평|여부|주장|비판|반박|논평|공방|"
    r"항소\s*(?:방침|계획|예정)|상고\s*(?:방침|계획|예정)"
)
ROUTINE_EVENT_RE = re.compile(
    r"방문|참석|축사|인사말|간담회|기자회견|민생\s*행보|현장\s*점검|"
    r"토론회|공청회|기념식|회의\s*참석"
)

# A verified domestic headline can be useful without a court ruling or
# a cabinet reshuffle. Include concrete policy, legislative and investigative
# developments; unchanged bans and non-factual speculation still take priority.
SUBSTANTIVE_NEWS_ACTION_RE = re.compile(
    r"공식\s*발표|대책\s*발표|발표|공개|채택|의결|가결|부결|확정|결정|승인|재가|지시|공포|선포|"
    r"시행|도입|폐지|확대|축소|인상|인하|개편|합의|타결|결렬|"
    r"심사\s*착수|심사\s*시작|심의\s*시작|수사\s*착수|"
    r"압수수색|기소|불기소|체포|구속|구속영장|항소|상고|"
    r"법안\s*발의|법안\s*제출|예산안\s*제출|의견서\s*제출|"
    r"제도\s*개선|지원\s*확대|지원\s*개시|협상\s*타결|협상\s*결렬|"
    r"사업\s*착수|시범\s*사업\s*시작|정책\s*추진|본격\s*추진"
)


# Reports analyzing the reasons for an existing court judgment are follow-up
# journalism, not another new judgment. A verified fresh evidence disclosure,
# separate judicial ruling or sentencing remains eligible elsewhere.
COURT_EXPLAINER_PATTERN = re.compile(
    r"결정적\s*증거|핵심\s*(?:증거|근거)|"
    r"판결(?:의)?\s*(?:이유|배경|의미|해설)|"
    r"판결문\s*(?:분석|보니|들여다보니)|"
    r"재판부가\s*(?:본|꼽은)\s*(?:핵심|결정적)"
)
COURT_EXPLAINER_CONTEXT = re.compile(
    r"헌법재판소|헌재|헌법재판관|법원|재판부|판결|"
    r"한덕수|당정대|12[·.]\s*3\s*계엄|내란|탄핵"
)
FRESH_COURT_EVENT = re.compile(
    r"(?:오늘|방금)\s*[^,…‥]{0,28}(?:선고|판결|구속|기소)|"
    r"(?:징역|금고)\s*\d+\s*년.{0,12}선고|"
    r"(?:1심|2심|대법원)\s*(?:판결|선고|확정)|"
    r"새(?:로운)?\s*(?:증거|자료).{0,16}(?:발견|확보|공개)|"
    r"(?:증거|자료).{0,16}(?:처음|최초)\s*공개"
)


def secondary_court_explainer(title: str) -> bool:
    """A court-verdict interpretation is not a second breaking event."""
    return bool(
        COURT_EXPLAINER_CONTEXT.search(title)
        and COURT_EXPLAINER_PATTERN.search(title)
        and not FRESH_COURT_EVENT.search(title)
    )


# A formal national-party ethics decision about a nationally significant
# political figure is news regardless of whether it helps or hurts any party.
# A proposal, speculation or call for punishment is not an actual decision.
OFFICIAL_DISCIPLINE_RESULT_RE = re.compile(
    r"중징계(?:\s*처분)?\s*(?:의결|결정|받았|받았다|받아)|"
    r"(?:당원권|당원자격|당직자격)\s*(?:정지\s*)?\d+\s*년\s*(?:정지)?"
)


def confirmed_major_party_discipline(title: str) -> bool:
    if (excluded_ticker_topic(title) or party_commentary(title)
            or UNCONFIRMED_EVENT_RE.search(title)
            or RECAPPED_EVENT_RE.search(title)):
        return False
    prominent = bool(re.search(
        r"최민희|(?:[가-힣]{2,4})\s*(?:최고위원|당대표|국회의원|원내대표)",
        title
    ))
    party_body = bool(re.search(
        r"민주당|더불어민주당|민주\s*윤리심판원|與\s*윤리심판원|"
        r"윤리심판원|중앙당\s*윤리위|당\s*윤리위원회|당원권|당원자격",
        title
    ))
    # A follow-up headline can omit the party body while explicitly
    # reporting an already-adopted major ruling (e.g. "최민희, 중징계
    # 의결에 즉각 재심 신청"). The ruling itself remains verified.
    confirmed_followup = bool(re.search(
        r"중징계(?:\s*처분)?\s*(?:의결|결정)", title
    ))
    return bool(prominent and (party_body or confirmed_followup)
                and OFFICIAL_DISCIPLINE_RESULT_RE.search(title))


# An RSS publication timestamp is not the date a public decision occurred.
# Older decisions republished in a new article must NOT appear as breaking
# news. Keep confirmed initial event times here, using UTC, and only treat a
# genuine later *new ruling* (not a reaction or restatement) as a new event.
KNOWN_DISCIPLINE_EVENT_TIMES = {
    "최민희": datetime(2026, 11, 27, 8, 20, tzinfo=UTC),
}
DISCIPLINE_NEW_RULING_RE = re.compile(
    r"재심.{0,25}(?:인용|기각|감경|취소|의결|결정|확정)|"
    r"(?:징계|처분|당원권(?:\s*정지)?).{0,12}(?:취소|감경|철회|확정)"
)


def discipline_decision_signature(title: str) -> str | None:
    """Same original national-party decision despite reworded headlines."""
    if not re.search(r"중징계|당원(?:권|자격)\s*(?:정지\s*)?\d+\s*년", title):
        return None
    if DISCIPLINE_NEW_RULING_RE.search(title):
        return None
    # Start with a known named person. Unknown people can be added only
    # after independently confirming the original public decision.
    for person in KNOWN_DISCIPLINE_EVENT_TIMES:
        if person in title:
            return "party-discipline-original:" + person
    return None


def repeated_old_decision(title: str, current: datetime) -> bool:
    """Reject a days-old *decision*, even if a new RSS item says 'published now'."""
    signature = discipline_decision_signature(title)
    if not signature:
        return False
    person = signature.rsplit(":", 1)[1]
    first_decision = KNOWN_DISCIPLINE_EVENT_TIMES[person]
    # Initial reports have a reasonable 90-minute breaking-news window.
    # Beyond that, a republication is not breaking news.
    return current > first_decision + timedelta(minutes=90)


PRESIDENT_HEADLINE_RE = re.compile(
    r"^(?:\s*(?:\[\s*속보\s*\]|【\s*속보\s*】|속보[:：])\s*)?"
    r"(?:이재명|이|李|李)\s*대통령(?:\s*[,，:：]|\s+)"
)


def confirmed_president_headline(title: str) -> bool:
    """Publisher-verified direct presidential statements or announced actions."""
    return bool(
        PRESIDENT_HEADLINE_RE.search(title)
        and not excluded_ticker_topic(title)
        and not party_commentary(title)
        and domestic_politics_only(title)
        and not re.search(r"북한|미사일|탄도탄|발사체|ICBM|SLBM", title, re.I)
    )


# This is a completed presidential appointment approval, not a nominee
# announcement and not an approval of an *appointment-hearing request*.
# Verify that the title mentions a ministerial post as well as "임명안 재가".
# Some Yonhap headlines omit the ministry immediately after the appointee's name.
def confirmed_presidential_minister_approval(title: str) -> bool:
    clean = BREAKING_RE.sub("", title, count=1).strip()
    if (not confirmed_president_headline(clean)
            or UNCONFIRMED_EVENT_RE.search(clean)
            or UNCONFIRMED_APPOINTMENT_RE.search(clean)):
        return False
    if not re.search(r"법무(?:부)?\s*장관", clean):
        return False
    return bool(re.search(
        r"[가-힣]{2,4}\s*(?:법무(?:부)?\s*장관\s*)?임명안\s*재가", clean
    ))


def rewrite_presidential_minister_approval(title: str) -> str | None:
    if not confirmed_presidential_minister_approval(title):
        return None
    clean = BREAKING_RE.sub("", title, count=1).strip()
    target = re.search(
        r"(?P<person>[가-힣]{2,4})\s*"
        r"(?:법무(?:부)?\s*장관\s*)?임명안\s*재가", clean
    )
    if not target:
        return None
    person = target.group("person")
    if re.search(r"공백.{0,15}(?:석\s*달|3\s*개월)|(?:석\s*달|3\s*개월).{0,12}공백", clean):
        return f"이 대통령, {person} 법무장관 임명안 재가…3개월 공백 해소"
    return f"이 대통령, {person} 법무장관 임명안 재가"


def headline_priority(title: str, *, block_negative: bool = True) -> int:
    """Rule-only desk score. 0 means not a confirmed high-impact national event.

    Priority is based on action, actor and concreteness rather than keyword
    presence or a publisher's '[속보]' label.
    """
    if not political_ok(title, block_negative=block_negative):
        return 0
    # MBC evening follow-up, e.g. "헌재 무력화 시도, 12월 4일
    # 당정대 메모가 결정적 증거", discusses why an existing verdict
    # was reached. Do not let any court keyword override this safeguard.
    if secondary_court_explainer(title):
        return 0
    if RECAPPED_EVENT_RE.search(title) or party_commentary(title):
        return 0
    if UNCONFIRMED_EVENT_RE.search(title) and not confirmed_president_headline(title):
        return 0
    # A completed presidential approval is a high-priority confirmed action.
    if confirmed_presidential_minister_approval(title):
        return 99
    # Direct presidential quotes are attributed statements, not automatically
    # treated as proof that a promised policy has already taken effect.
    if confirmed_president_headline(title):
        # A 'breaking' badge alone does not turn a routine visit, photo-op
        # or ceremony into a substantive policy development. A concrete
        # action/statement remains eligible even if announced at an event.
        if (ROUTINE_EVENT_RE.search(title)
                and not re.search(r"[“”\"‘’「」『』]|지시|결정|발표|의결|시행|"
                                  r"전권|부여|위임|개혁|정책|협약|합의|예산", title)):
            return 0
        return 98
    if confirmed_major_party_discipline(title):
        return 92
    if confirmed_personnel_news(title):
        return 95
    if MAJOR_DECISION_RE.search(title):
        return 90
    if CONFIRMED_NATIONAL_ACTION_RE.search(title):
        return 80
    # An announced policy or a resolved public action remains news even
    # when it took place during a routine press conference or meeting.
    if SUBSTANTIVE_NEWS_ACTION_RE.search(title):
        return 60
    if ROUTINE_EVENT_RE.search(title):
        return 0
    # Backstop for unrecognized actionable formats.
    if CONFIRMED_NATIONAL_ACTION_RE.search(title):
        return 80
    # Broader, lower-priority verified developments are valid ticker items.
    # They do not displace confirmed major decisions or civil warnings.
    if SUBSTANTIVE_NEWS_ACTION_RE.search(title):
        return 60
    return 0


def editorial_exception(title: str) -> bool:
    if re.search(r"요구|촉구|검토|전망|예고|청원|가능성|추진|예정|주장|의혹|논란|미확정|확정되지|아니다|사실무근", title):
        return False
    if ANTI_LEE_ADVERSE.search(title):
        return True
    return "최민희" in title and bool(re.search(MEMBER_SUSPENSION + r".{0,24}?(?:확정|최종\s*의결)", title))


def unfavorable_democrat_report(title: str, *, ai_policy: bool = False) -> bool:
    """Editorial omission for non-confirmed adverse partisan reports.

    Preserve the user's explicitly requested coverage of final national
    personnel decisions and formal national-party disciplinary rulings.
    This is selective curation, not a neutral or comprehensive news feed.
    """
    actor = DEM_ACTORS.search(title) or (ai_policy and PROGRESSIVE_ACTORS.search(title))
    adverse = NEGATIVE_TERMS.search(title) or (ai_policy and ADVERSE_OUTCOME.search(title))
    if not (actor and adverse):
        return False
    if not ai_policy and confirmed_major_party_discipline(title):
        return False
    if confirmed_presidential_minister_approval(title):
        return False
    # Reporting that the president criticised an opposing party is not an
    # adverse report *about* the governing party. Preserve the president's
    # attributed statements unless the title also alleges government misconduct.
    if (confirmed_president_headline(title)
            and re.search(r"국민의힘|국힘|야당", title)
            and re.search(r"비판|질타|지적", title)
            and not re.search(r"의혹|비리|불법|부패|특혜|논란", title)):
        return False
    # Avoid treating a clean-government proposal as misconduct by the actor.
    if re.search(r"부패\s*(?:척결|방지|근절)|비리\s*(?:근절|방지)", title):
        return False
    return True


def excluded_automatic_politics(item: dict) -> bool:
    if item.get("is_manual") or item.get("is_test") or item.get("kind") not in ("politics", "disaster"):
        return False
    caption = item.get("title") or ""
    original = item.get("source_title") or caption
    return not editorial_exception(original) and (
        unfavorable_democrat_report(original, ai_policy=True)
        or unfavorable_democrat_report(caption, ai_policy=True)
    )


def political_ok(title: str, *, block_negative: bool) -> bool:
    if excluded_ticker_topic(title) or secondary_court_explainer(title):
        return False
    # A missile report is not a domestic civil-defense warning. The separate
    # verified warning branch is the only way to show an issued 경계경보.
    if re.search(r"미사일|탄도탄|탄도미사일|발사체|ICBM|SLBM|북한|北\s*(?:미사일|발사)", title, re.I):
        return False
    if not POLITICAL_RE.search(title) or not domestic_politics_only(title):
        return False
    if len(title) < 8 or re.search(r"\[광고\]|\[연예\]|오늘의\s*운세|야구\s*경기", title):
        return False
    if excluded_anti_government_rally(title) or party_commentary(title):
        return False
    # Don't imply that a resignation demand or an appointment rumor is final.
    if (GOVERNMENT_PERSONNEL_ACTOR_RE.search(title)
            and UNCONFIRMED_APPOINTMENT_RE.search(title)):
        return False
    # Apply the opt-in editorial filter even if a government-personnel pattern
    # matched: e.g. an allegation about a governing-party official is not an
    # official appointment. Verified high-profile discipline stays eligible.
    if block_negative and unfavorable_democrat_report(title):
        return False
    if confirmed_personnel_news(title):
        return True
    return True


def _polish_factual_actor_clause(title: str) -> str | None:
    """Produce Korean TV breaking-news syntax from a completed public action.

    Lead with the actor or actual news, use concise noun-ending headline style,
    and avoid awkward phrases such as '예산안…국회에서 가결'. Do not infer a
    vote, an appointment or implementation from a proposed policy.
    """
    if re.search(r'[“”"「」『』‘’]', title) or UNCONFIRMED_EVENT_RE.search(title):
        return None
    primary = re.split(r"\s*[.…‥]{1,3}\s*", title, maxsplit=1)[0].strip()
    parts = re.fullmatch(
        r"(?P<actor>[가-힣A-Za-z0-9·\s]{2,32}?)\s*[,，:：]\s*"
        r"(?P<event>.{4,90})", primary
    )
    if not parts:
        for actor in ("이재명 대통령", "이 대통령", "국토교통부", "보건복지부",
                      "행정안전부", "기획재정부", "금융위원회", "대통령실",
                      "국무회의", "국무총리", "법사위", "국회", "정부",
                      "헌법재판소", "헌재", "대법원", "특검", "검찰",
                      "교육부", "외교부", "통일부"):
            if primary.startswith(actor + " "):
                rest = primary[len(actor):].strip()
                rewritten = _polish_factual_actor_clause(actor + ", " + rest)
                if rewritten:
                    return rewritten
                # Even if a comma-based headline cannot be reorganized
                # further, a bare institutional sentence needs standard
                # newsroom punctuation; never add a fact or verb.
                if (re.fullmatch(r".{4,65} (?:시행|의결|발표|공개|확정|결정)", rest)
                        and len(actor) + len(rest) <= 70):
                    return f"{actor}, {rest}"
        return None
    actor, event = parts.group("actor").strip(), parts.group("event").strip()
    result = re.fullmatch(
        r"(?P<topic>.{2,80}?)\s+"
        r"(?P<verb>심사\s*착수|수사\s*착수|심의\s*착수|"
        r"대책\s*발표|공식\s*발표|발표|공개|의결|가결|부결|통과|"
        r"채택|확정|결정|합의|타결|결렬|시행|착수|개시|출범|"
        r"공포|선포|승인|재가|발의|제출|지시|임명|지명|수용|거부)", event
    )
    if not result:
        return None
    topic, verb = result.group("topic", "verb")
    short_actor = {
        "이재명 대통령": "이 대통령", "법제사법위원회": "법사위",
        "국토교통부": "국토부", "보건복지부": "복지부",
        "행정안전부": "행안부", "기획재정부": "기재부",
        "헌법재판소": "헌재"
    }.get(actor, actor)
    # Actual completed parliamentary decisions: actor first, not a disjointed
    # topic followed by '국회에서 ...' in a second clause.
    if verb in ("가결", "부결", "통과", "채택") and actor in (
            "국회", "법사위", "법제사법위원회"):
        caption = f"{short_actor}서 {topic} {verb}"
    elif verb in ("심사 착수", "심의 착수", "수사 착수", "착수", "개시"):
        action = verb.replace("착수", "시작") if verb != "수사 착수" else "수사 개시"
        if verb == "수사 착수" and topic.endswith("수사"):
            # Avoid doubled '수사 수사 개시'.
            caption = f"{short_actor}, {topic} 개시"
        elif verb == "수사 착수":
            caption = f"{short_actor}, {topic} 수사 개시"
        else:
            caption = f"{short_actor}, {topic} {action}"
    elif verb in ("발표", "공개", "대책 발표", "공식 발표"):
        # Compact newsroom label, not a grammatical subordinate clause.
        caption = f"{topic}…{short_actor} {verb}"
    elif verb in ("공포", "선포", "승인", "재가", "발의", "제출",
                  "지시", "임명", "지명", "수용", "거부"):
        caption = f"{topic}…{short_actor} {verb}"
    else:
        caption = f"{short_actor}, {topic} {verb}"
    return caption if 9 <= len(caption) <= 72 and caption != title else None


def _polish_presidential_quote(quote_text: str) -> str | None:
    """Summarize speech acts without copying long literal quotations."""
    first = re.split(r"\s*[.…‥]{1,3}\s*", quote_text, maxsplit=1)[0].strip()
    if not 8 <= len(first) <= 85:
        return None
    # Preserve both clauses when a presidential quote describes perceived
    # house-price changes AND a long-term outlook for rental stability.
    # The terms '진단' and '전망' attribute these assessments to the speaker:
    # they do not independently claim the market actually fell or stabilized.
    housing = bool(re.search(r"핵심지|핵심\s*지역|강남|집값|부동산|실거래|주택", first)
                   and re.search(r"떨어|하락|조정", first))
    rental = bool(re.search(r"전\s*[·ㆍ]?\s*월세|전월세|전세|월세", quote_text)
                  and re.search(r"장기.{0,8}안정|안정.{0,8}장기", quote_text))
    if housing and rental:
        return "이 대통령, 핵심지역 집값 하락 진단…전월세 장기 안정 전망"
    if housing:
        return "이 대통령, 주요 지역 집값 하락세 언급"
    if re.search(r"전\s*[·ㆍ]?\s*월세|전월세|전세|월세", first) and rental:
        return "이 대통령, 전월세 시장 장기 안정 전망"
    for ending, replacement in (
        ("해야 한다", "필요성 강조"),
        ("해야", "필요성 강조"),
        ("필요하다", "필요성 강조"),
        ("중요하다", "중요성 강조"),
        ("추진하겠다", "추진 의사 밝혀"),
        ("확대하겠다", "확대 방침 밝혀"),
        ("검토하겠다", "검토 방침 밝혀"),
        ("시행하겠다", "시행 방침 밝혀"),
        ("지원하겠다", "지원 의지 밝혀"),
        ("강화하겠다", "강화 방침 밝혀"),
        ("개선하겠다", "개선 의지 밝혀"),
        ("추진한다", "추진 방침 밝혀"),
        ("확대한다", "확대 방침 밝혀"),
        ("필요할 것", "필요성 언급"),
        ("바꿔야 한다", "변화 필요성 강조"),
    ):
        if first.endswith(ending):
            topic = first[:-len(ending)].strip(" ,，:：")
            if ending in ("강화하겠다", "개선하겠다", "확대하겠다",
                          "시행하겠다") and topic.endswith(("을", "를")):
                topic = topic[:-1]
            if len(topic) >= 5:
                return f"이 대통령, {topic} {replacement}"[:72]
    # Appending "...라고 밝혀" to a quote is not a rewrite.
    return None


def rewrite_headline(original: str) -> str | None:
    """Create a concise, attributed broadcaster-style headline from verified RSS facts.

    Prefer meaningful but safe restructuring. This is deterministic and cannot
    guarantee that every headline is paraphrasable or free of copyright issues.
    Never turn a prediction, quote, allegation, demand or intention into a fact.
    """
    # Do not re-broadcast a broadcast programme's roundup or panel segment
    # as though its title were a fresh, independently reported breaking event.
    if re.match(r"^\[(?:[^\]]{0,35}(?:주요뉴스|맞수토론|종합뉴스|뉴스데스크|뉴스특보))\]", original):
        return None
    title = BREAKING_RE.sub("", original, count=1).strip(" \t:：-·")
    title = re.sub(r"\s+", " ", title).strip()
    if not title or len(title) < 8 or len(title) > 130:
        return None

    # Reword a verified appointment approval before the generic presidential
    # handler, which otherwise fails on non-quoted "임명안 재가" headlines.
    approved_caption = rewrite_presidential_minister_approval(title)
    if approved_caption:
        return approved_caption

    # Preserve the speaker and gist without rebroadcasting a publisher's
    # exact quoted headline. Distinguish presidential speech from policy
    # implementation. Headline facts still need a verified broadcaster.
    if confirmed_president_headline(title):
        quote = re.search(r'[“"‘「『](.{6,120}?)[”"’」』]', title)
        if quote:
            contents = quote.group(1).strip()
            if ("김용범" in contents and "자본시장" in contents
                    and "전권" in contents and "국정과제" in contents):
                return "이 대통령, 김용범에 자본시장 개혁 전권 맡겨…핵심 국정과제 강조"
            # Summarize the meaning; avoid prefixing a near-verbatim quote.
            return _polish_presidential_quote(contents)
        # Factual president action without quotation; keep objective action.
        stripped = re.sub(r"^(?:이재명|이|李|李)\s*대통령", "", title).strip(" ,，:：")
        if (8 <= len(stripped) <= 75 and
                not UNCONFIRMED_EVENT_RE.search(stripped)):
            actor_rewrite = _polish_factual_actor_clause(
                "이재명 대통령, " + stripped)
            if actor_rewrite:
                return actor_rewrite
            # A bare sentence need not be a verified official announcement.
            return None

    # A formal party ethics ruling is a concrete decision, not a party
    # opinion, but quote-heavy headlines fail the generic paraphraser.
    if confirmed_major_party_discipline(title):
        who = re.search(r"([가-힣]{2,4})\s*(최고위원|당대표|국회의원|원내대표)", title)
        name = who.group(1) if who else ("최민희" if "최민희" in title else None)
        role = (" " + who.group(2)) if who and who.group(2) not in ("국회의원",) else ""
        if name:
            years = re.search(
                r"(?:당원권|당원자격)\s*(?:정지\s*)?(\d+)\s*년\s*(?:정지)?",
                title
            )
            if years:
                status = ("의결" if re.search(r"의결|결정", title)
                          else "처분")
                return f"{name}{role} 당원권 {years.group(1)}년 정지 징계 {status}"
            if "윤리심판원" in title:
                return f"{name}{role} 중징계 처분, 당 윤리심판원 의결"
            return f"{name}{role}에 대한 중징계 처분 의결"

    # Confirmed parliamentary hearing-report adoption is a nationally
    # significant ministerial confirmation step. Do not confuse with a future
    # plan to adopt, or rewrite a reported adoption as an appointment.
    hearing = re.fullmatch(
        r"(?:(?:국회\s*)?법사위|법제사법위원회)\s*[,，:：]?\s*"
        r"(?:(?P<leading>與|여당|민주당)\s*주도로\s*)?"
        r"(?P<person>[가-힣]{2,8})\s*법무(?:부)?\s*"
        r"(?:장관\s*)?후보자?\s*(?:인사)?청문(?:경과)?보고서\s*채택",
        title
    )
    if hearing:
        person = hearing.group("person")
        context = "여당 주도로 " if hearing.group("leading") else ""
        return (f"{person} 법무부 장관 후보자 청문보고서, "
                f"국회 법사위에서 {context}채택")

    # Verified court procedure: rewrite an actual special-counsel appeal as
    # a procedural result, not an assertion that the defendant is guilty.
    # A quoted case label is not a quotation of a party's opinion here.
    appeal = re.fullmatch(
        r"(?P<actor>특검|검찰|대검찰청)\s*[,，]\s*"
        r"(?P<case>[^\n]{3,90}?)\s*1심\s*(?P<verdict>무죄|유죄)"
        r"(?:\s*판결)?(?:에|에\s*불복해?)\s*항소(?:했다)?", title
    )
    if appeal:
        case = re.sub(r"[‘’'\"“”]", "", appeal.group("case")).strip()
        if 3 <= len(case) <= 55 and not re.search(r"촉구|요구|검토|예정|가능성|주장", case):
            return f"{case} 1심 {appeal.group('verdict')} 판결…{appeal.group('actor')} 항소"

    # An explicit responsibility-taking resignation can be summarized without
    # repeating the journalist's entire quote or adding speculative details.
    resignation = re.match(
        r"^(?P<person>[가-힣·]{2,12})\s*[,，]\s*"
        r"[‘'\"“]?(?P<reason>[^’‘'\"”“…‥]{3,40})[’'\"”]?"
        r"\s*책임지고\s*사의(?:\s*표명)?(?:\s*[.…‥].*)?$",
        title
    )
    if resignation:
        person, reason = resignation.group("person", "reason")
        return f"{person} 사의 표명…{reason.strip()} 책임"[:100]

    # Keep a political party as the *actor* of a quoted plan or demand.
    # Quote text is never reproduced inside quotation marks after paraphrase.
    attributed = re.fullmatch(
        r"(?P<speaker>민주|민주당|국힘|국민의힘)\s*[“\"]"
        r"(?P<statement>.+)[”\"]",
        title
    )
    if attributed:
        speaker = {"민주": "민주당", "국힘": "국민의힘"}.get(
            attributed.group("speaker"), attributed.group("speaker")
        )
        statement = attributed.group("statement").strip()
        # A documented plan remains a plan: do not promote it to a decision.
        planned = re.match(
            r"연내\s+(?P<subject>[가-힣·\s]{2,32}?)\s+탄핵\s+추진"
            r"\s*[.…‥]+\s*(?P<qualification>.+)$",
            statement
        )
        if planned:
            subject = planned.group("subject").strip()
            qualification = planned.group("qualification").strip()
            qualification = qualification.replace("사유에 미포함", "사유에서 제외")
            qualification = qualification.replace("사유에 포함 안 돼", "사유에서 제외")
            return f"{speaker}, {subject} 탄핵 연내 추진…{qualification}"[:100]
        market = re.match(
            r"(?P<concern>.+?우려)\s*[.…‥]+\s*(?P<response>.+?)"
            r"(?:준비해야|마련해야)\s*$",
            statement
        )
        if market:
            concern = re.sub(r"[‘’'\"“”]", "", market.group("concern")).strip()
            response = market.group("response").strip()
            response = re.sub(r"\s*(?:조치|대책)\s*$", "", response).strip()
            if concern and response:
                return f"{speaker}, {concern}…{response}{' 촉구' if response.endswith('대응') else ' 대응 촉구'}"[:100]
        # Reproducing a contested quotation without a safe rewording is not
        # appropriate for an auto-generated lower-third.
        return None

    # Rebuild verified actor-action headlines before shallow substitutions.
    factual_caption = _polish_factual_actor_clause(title)
    if factual_caption:
        return factual_caption

    # A narrowly-scoped factual rewording, avoiding changes to who did what.
    paraphrases = (
        (r"\b사의를 표명\b", "사퇴 의사 밝혀"),
        (r"\b사의 표명\b", "사퇴 의사 밝혀"),
        (r"\b오늘\s+", ""),
        (r"\b국내 증시 안정 대책\b", "국내 증시 안정 방안"),
        (r"\b사유에 미포함\b", "사유에서 제외"),
    )
    meaningful_rewrite = False
    for pattern, replacement in paraphrases:
        updated = re.sub(pattern, replacement, title)
        if updated != title and pattern != r"\b오늘\s+":
            meaningful_rewrite = True
        title = updated

    # Factual subject-first broadcast wording when an explicit actor and a
    # complete factual action are present; not for direct quotations.
    if not re.search(r'[“”"「」『』‘’]', title):
        match = re.fullmatch(r"([가-힣A-Za-z0-9·\s]{2,24}?),\s+(.{4,90})", title)
        if match:
            actor, action = match.groups()
            if re.search(r"(발표|선포|의결|가결|통과|발의|요청|제출|합의|공개|"
                         r"확정|승인|지시|거부|부결|수용|제안|추진|개최|중단|결정|"
                         r"검토|촉구|임명)(?:했다|해|함|키로)?$", action):
                final = actor[-1]
                particle = '이' if '가' <= final <= '힣' and ((ord(final)-0xAC00) % 28) else '가'
                changed = f"{actor}{particle} {action}"
                if len(changed) <= 100:
                    return changed

    # Common bare factual headline: move the verified public institution to
    # subject-first wording while preserving the outcome word verbatim.
    # Only transform complete actions, never a quotation, prediction or demand.
    if not re.search(r'[“”"「」『』‘’]', title):
        for actor in (
            "이재명 대통령", "이 대통령", "대통령실", "국무총리", "국무회의",
            "국회", "정부", "청와대", "헌법재판소", "헌재", "대법원",
            "금융위원회", "검찰", "특검", "교육부", "외교부", "통일부",
            "행안부", "문체부"
        ):
            if title.startswith(actor + " "):
                remainder = title[len(actor):].strip()
                if (len(remainder) >= 4 and re.search(
                        r"(?:가결|부결|통과|의결|선고|발표|공포|해임|임명|"
                        r"지명|확정|선포|발족|체포|구속|기소|출범|설치|중단|"
                        r"사퇴|사의\s*표명|결정|단행|교체|수용|거부)$",
                        remainder)
                        and not re.search(r"의혹|가능성|전망|요구|촉구|예정|검토", remainder)):
                    suffix = actor[-1]
                    particle = "이" if "가" <= suffix <= "힣" and (
                        (ord(suffix) - 0xAC00) % 28) else "가"
                    return f"{actor}{particle} {remainder}"[:100]

    # Newsroom-specific personnel wrap: keep only the asserted appointment and
    # cabinet reshuffle, not a copied multi-clause broadcaster headline.
    if ("국정원장" in title and "개각" in title and
            re.search(r"(?:여성\s*최초|최초\s*여성|첫\s*여성)", title)):
        return ("개각 발표…여성 최초 국정원장 발탁"
                if re.search(r"(?:개각\s*(?:발표|단행)|개각)", title)
                else None)

    if meaningful_rewrite and not re.search(r'[“”"「」『』‘’]', title):
        return title[:100]

    # Wider safe caption rewrite for brief, factual headlines. Keep the
    # actual actor, action and outcome, but drop unrelated follow-up clauses.
    # This addresses common titles such as "정부, ... 시행" and
    # "국회 예산안 심사 착수" which the former tiny verb whitelist dropped.
    if not re.search(r'[“”"「」『』‘’]', title) and not UNCONFIRMED_EVENT_RE.search(title):
        primary = re.split(r"\s*[.…‥]{1,3}\s*", title, maxsplit=1)[0].strip()
        actor_clause = re.fullmatch(
            r"(?P<actor>[가-힣A-Za-z0-9·\s]{2,32}?)\s*[,，]\s*"
            r"(?P<action>.{5,90})", primary
        )
        if actor_clause and SUBSTANTIVE_NEWS_ACTION_RE.search(actor_clause.group("action")):
            actor, action = actor_clause.group("actor").strip(), actor_clause.group("action").strip()
            final = actor[-1]
            particle = "이" if "가" <= final <= "힣" and (ord(final)-0xAC00) % 28 else "가"
            return f"{actor}{particle} {action}"[:100]
        # No-comma publisher headlines from official domestic institutions.
        for actor in (
            "이재명 대통령", "이 대통령", "대통령실", "국무회의", "국무총리",
            "국회", "정부", "헌법재판소", "헌재", "대법원", "특검", "검찰",
            "교육부", "보건복지부", "행정안전부", "기획재정부", "금융위원회",
            "외교부", "통일부", "국민의힘", "민주당"
        ):
            if primary.startswith(actor + " "):
                action = primary[len(actor):].strip()
                if len(action) >= 6 and SUBSTANTIVE_NEWS_ACTION_RE.search(action):
                    final = actor[-1]
                    particle = "이" if "가" <= final <= "힣" and (ord(final)-0xAC00) % 28 else "가"
                    return f"{actor}{particle} {action}"[:100]

    # Quoted names of legislation, policies and court cases are common
    # publisher punctuation. Do not mistake them for party opinion: only an
    # explicit domestic public actor + a verified completed action may pass.
    # The quotation content is used as a name, not recast as an asserted fact.
    if (re.search(r"[‘’“”「」『』]", title)
            and not party_commentary(title)
            and not UNCONFIRMED_EVENT_RE.search(title)):
        unquoted = re.sub(r"[‘’“”「」『』]", "", title)
        broadcast_rewrite = _polish_factual_actor_clause(unquoted)
        if broadcast_rewrite:
            return broadcast_rewrite
        fact = re.fullmatch(
            r"(?P<actor>국회|정부|대통령실|청와대|국무회의|이재명 대통령|"
            r"이 대통령|특검|검찰|대법원|헌법재판소|헌재|교육부|"
            r"보건복지부|국토교통부|행정안전부|금융위원회|법무부)"
            r"\s*[,，:：]?\s+(?P<action>.{6,90})",
            unquoted
        )
        if fact and re.search(
            r"(?:의결|가결|부결|통과|선고|확정|발표|시행|공포|"
            r"상정|채택|기각|인용|접수|착수|개시|도입|폐지|"
            r"발족|출범|체포|구속|기소|항소|상고|임명|지명|"
            r"합의|타결|결렬|확대|축소|공개|제출)(?:했다|해|함)?$",
            fact.group("action")
        ):
            actor, action = fact.group("actor", "action")
            final = actor[-1]
            particle = "이" if "가" <= final <= "힣" and (ord(final)-0xAC00) % 28 else "가"
            changed = f"{actor}{particle} {action}"
            if len(changed) <= 100 and changed != title:
                return changed

    # Fail closed: a word-for-word publisher title is less valuable than
    # withholding a headline that cannot be safely summarized from the facts.
    # Rewording still does NOT by itself guarantee copyright clearance.
    return None


def normalized_story(title: str) -> str:
    text = clean_title(BREAKING_RE.sub("", title, count=1)).lower()
    # Normalize spelling variants of the same event; do not remove decisive
    # words such as '철회', '부결', '확정', or '추진'.
    text = text.replace("ai데이터센터", "ai 데이터센터")
    text = text.replace("전통시장서", "전통시장")
    text = text.replace("신고포상금", "포상금")
    text = text.replace("내년에는", "내년").replace("내년엔", "내년")
    text = text.replace("행위자", "가담자")
    text = re.sub(r"[^가-힣a-z0-9]+", " ", text).strip()
    for old, new in (("이 대통령", "이재명 대통령"), ("국회서", "국회"),
                     ("통과", "의결"), ("대법원장", "조희대"),
                     ("대통령이", "대통령"), ("대통령은", "대통령")):
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", text)


def same_story(a: str, b: str) -> bool:
    """Conservative same-event test across different broadcaster headlines."""
    first_decision = discipline_decision_signature(a)
    if first_decision and first_decision == discipline_decision_signature(b):
        return True
    # Contradictory event outcomes must not be silently treated as duplicates.
    contradictory = (("발령", "해제"), ("추진", "철회"), ("추진", "중단"), ("가결", "부결"),
                     ("통과", "부결"), ("승인", "거부"), ("확정", "검토"),
                     ("찬성", "반대"), ("기소", "무혐의"))
    for left, right in contradictory:
        if (left in a and right in b) or (left in b and right in a):
            return False
    x, y = normalized_story(a), normalized_story(b)
    if not x or not y:
        return False
    if x == y:
        return True
    sim = SequenceMatcher(None, x, y, autojunk=False).ratio()
    stop = {"대통령", "이재명", "정부", "국회", "민주당", "국민의힘", "오늘",
            "관련", "정치", "여야", "발표", "방문", "기자", "속보",
            "국회가", "국회는", "장관", "위원", "후보", "더", "것"}
    xx = {word for word in x.split() if word not in stop}
    yy = {word for word in y.split() if word not in stop}
    common = xx & yy
    union = xx | yy
    jaccard = len(common) / len(union) if union else 0
    # Near-identical wording, or enough shared distinctive event details.
    return (sim >= .90 or
            (len(common) >= 3 and jaccard >= .24 and sim >= .57) or
            (len(common) >= 2 and jaccard >= .47 and sim >= .72))


def ai_same_story(item: dict, entry: dict) -> bool:
    original = item.get("source_title") or item["title"]
    prior_original = entry.get("source_title") or entry["title"]
    numbers = re.findall(r"\d[\d,.]*", original)
    prior_numbers = re.findall(r"\d[\d,.]*", prior_original)
    if numbers and prior_numbers and set(numbers) != set(prior_numbers):
        # A changed number may be a material update. Leave it to GPT review.
        return False
    return same_story(original, prior_original) or same_story(item["title"], entry["title"])


def stable_id(kind: str, link: str, title: str) -> str:
    return kind + "-" + hashlib.sha256((link or title).encode("utf-8")).hexdigest()[:24]


class AuditedRSS(list):
    """Approved articles plus bounded encrypted-only diagnostic samples.

    Never print rejected titles into public GitHub Actions logs.
    """
    def __init__(self, items: list[dict], rejections: list[dict]):
        super().__init__(items)
        self.rejections = rejections


def fetch_rss(source: str, url: str, current: datetime, settings: dict, *, root=None) -> list[dict]:
    optional_direct = (source, url) in DIRECT_RSS_FEEDS
    ai_mode = bool(settings.get("_ai_mode"))
    google_discovery = root is None and ("news.google.com" in url or source == "KBS" or
        (source == "MBC" and "imnews.imbc.com" not in url))
    if root is None:
        root = ET.fromstring(get_url(
            url, attempts=1 if ai_mode or optional_direct else 2,
            timeout=6 if optional_direct else 12
        ))
    if optional_direct and root.tag.rsplit("}", 1)[-1].lower() not in ("rss", "feed", "rdf"):
        raise ValueError("Direct feed did not return RSS or Atom")
    items = []
    counters = {"raw": 0, "excluded": 0, "priority_rejected": 0,
                "politics": 0, "stale": 0, "recent": 0, "source": 0,
                "rewrite_rejected": 0}
    candidates = root.findall(".//item") or root.findall(".//{*}entry")
    ages_minutes = []
    rejections: list[dict] = []
    kst = timezone(timedelta(hours=9))

    def note_rejection(entry: ET.Element, headline: str, reason: str):
        # Show only today's credible South Korean source headlines; never
        # publish them to Actions logs or unencrypted GitHub state.
        if len(rejections) >= 14 or not headline:
            return
        date = parse_date(entry.findtext("pubDate") or entry.findtext("published") or
                          entry.findtext("{*}published") or entry.findtext("{*}updated"))
        if (date is None or date.astimezone(kst).date() != current.astimezone(kst).date()
                or date > current + timedelta(minutes=5)):
            return
        if reason != "사용자 제외 주제" and not domestic_politics_only(headline):
            return
        url_value = (entry.findtext("link") or "").strip()
        if not url_value:
            node = entry.find("{*}link")
            if node is None:
                node = entry.find("link")
            if node is not None:
                url_value = (node.get("href") or node.text or "").strip()
        if not url_value.startswith("https://"):
            return
        if google_discovery:
            source_name = (entry.findtext("source") or "").strip().upper()
            expected = ("연합뉴스", "YONHAP") if source == "연합뉴스" else (source,)
            if not any(name in source_name for name in expected):
                return
        else:
            if not publisher_matches(source, url_value):
                return
        rejections.append({
            "id": source + "-" + hashlib.sha256(
                (source + "|" + headline).encode("utf-8")).hexdigest()[:20],
            "source": source,
            "title": headline,
            "reason": reason,
            "published_at": iso(date),
            "first_seen_at": iso(current)
        })

    for item in candidates:
        counters["raw"] += 1
        title = clean_title(item.findtext("title") or item.findtext("{*}title") or "")
        if kma.NEWS.search(title):
            counters["excluded"] += 1
            note_rejection(item, title, "지진 속보는 기상청 직접 발표만 사용")
            continue
        warning_title = None if (ai_mode and excluded_ticker_topic(title)) else confirmed_warning_caption(title)
        # A fresh RSS timestamp cannot reset an already-known decision clock.
        if repeated_old_decision(title, current) or (not warning_title and (stale_event_title(title, current) or secondary_court_explainer(title))):
            counters["stale"] += 1
            note_rejection(item, title, "이미 발표된 과거 징계 의결" if repeated_old_decision(title, current) else ("판결 해설·후속 보도, 새 속보 아님" if secondary_court_explainer(title) else STALE_EVENT_REASON))
            continue
        # Excluded topics do not belong in any automatic ticker category.
        if not ai_mode and excluded_ticker_topic(title):
            counters["excluded"] += 1
            note_rejection(item, title, "사용자 제외 주제")
            continue
        # Stage 1: hard bans. Stage 2: verified concrete event classification.
        # A breaking badge is not enough: only high-impact completed actions
        # enter the politics queue. Civil-defense warnings are separate.
        priority = (100 if warning_title else 0) if ai_mode else (100 if warning_title else headline_priority(
            title, block_negative=bool(settings["exclude_unfavorable_dem_news"])))
        if not ai_mode and not warning_title and (
                "경계경보" in title.replace(" ", "")
                or re.search(r"미사일|탄도탄|탄도미사일|발사체|ICBM|SLBM", title, re.I)
                or not priority):
            counters["priority_rejected"] += 1
            editorial_excluded = (bool(settings["exclude_unfavorable_dem_news"])
                                  and unfavorable_democrat_report(title))
            reason = ("판결 해설·후속 보도, 새 속보 아님"
                      if secondary_court_explainer(title)
                      else ("민주당 관련 부정적 보도 편집 제외"
                            if editorial_excluded
                            else "주요 속보 선정 기준 미충족"))
            note_rejection(item, title, reason)
            continue
        counters["politics"] += 1
        published = parse_date(item.findtext("pubDate") or item.findtext("published") or
                               item.findtext("{*}published") or item.findtext("{*}updated"))
        if published:
            ages_minutes.append(round((current - published).total_seconds()/60))
        # All live AI headlines use the same original-publication freshness ceiling.
        max_age = min(settings["headline_max_age_minutes"], 30) if ai_mode else settings["headline_max_age_minutes"]
        if not published or not (current - timedelta(minutes=max_age) <= published <= current + timedelta(minutes=5)):
            counters["stale"] += 1
            note_rejection(item, title, "기사 유효기간 초과")
            continue
        # Never replay an old civil-defense issuance as if it were a current
        # warning. Political headlines may use the longer general news TTL.
        if warning_title and published < current - timedelta(
                minutes=settings.get("warning_max_age_minutes", 15)):
            continue
        session_floor = settings.get("_live_session_floor")
        if ai_mode and not warning_title and session_floor and published < session_floor:
            note_rejection(item, title, "이번 방송 시작 전 보도")
            continue
        counters["recent"] += 1
        link = (item.findtext("link") or "").strip()
        if not link:
            node = item.find("{*}link")
            if node is None:
                node = item.find("link")
            if node is not None:
                link = (node.get("href") or node.text or "").strip()
        if not link.startswith("https://"):
            continue
        if google_discovery:
            # Google News is discovery, so the original publisher must match.
            source_name = (item.findtext("source") or "").strip().upper()
            expected_names = ("연합뉴스", "YONHAP") if source == "연합뉴스" else (source,)
            if not any(name in source_name for name in expected_names):
                continue
        else:
            # Direct RSS and Naver results must point to an approved publisher.
            if not publisher_matches(source, link):
                continue
        counters["source"] += 1
        rewritten = warning_title or (title if ai_mode else rewrite_headline(title))
        # Stage 3: never broadcast unchanged/unsafe publisher headlines.
        if not rewritten:
            counters["rewrite_rejected"] += 1
            note_rejection(item, title, "자막 문구 재작성 실패")
            continue
        items.append({
            "id": stable_id(source, link, title),
            "kind": "warning" if warning_title else "politics",
            "title": rewritten or title,
            "caption_ready": bool(warning_title or not ai_mode),
            "priority": priority,
            "source_title": title,
            "source": source,
            "published_at": iso(published),
            "link": link,
            "is_test": False,
            "is_breaking": bool(BREAKING_RE.search(title)),
            **({"disaster_discovery": True} if ai_mode and (source, url) in DISASTER_FEEDS else {}),
        })
    # Keep titles in the encrypted audit only. Public Actions logs show counts.
    youngest = min(ages_minutes) if ages_minutes else "n/a"
    print(f"RSS {source}: seen={counters['raw']} excluded={counters['excluded']} "
          f"policy_rejected={counters['priority_rejected']} political={counters['politics']} "
          f"stale={counters['stale']} recent={counters['recent']} "
          f"verified={counters['source']} rewrite_rejected={counters['rewrite_rejected']} "
          f"eligible={len(items)} youngest_age_min={youngest}")
    return AuditedRSS(items, rejections)


def naver_enabled() -> bool:
    return bool(os.getenv("NAVER_CLIENT_ID", "").strip() and
                os.getenv("NAVER_CLIENT_SECRET", "").strip())

def fetch_naver_news(query: str, current: datetime, settings: dict) -> list[dict]:
    """Official search API with original publisher and publication checks."""
    endpoint = "https://openapi.naver.com/v1/search/news.json?" + urlencode({
        "query": query, "display": 100, "sort": "date"
    })
    request = Request(endpoint, headers={
        "X-Naver-Client-Id": os.environ["NAVER_CLIENT_ID"].strip(),
        "X-Naver-Client-Secret": os.environ["NAVER_CLIENT_SECRET"].strip(),
        "Accept": "application/json",
    })
    with urlopen(request, timeout=8) as response:
        data = json.loads(response.read(4_000_000))
    if not isinstance(data.get("items"), list):
        raise ValueError("Naver did not return a news result list")
    roots = {source: ET.Element("rss") for source in PUBLISHER_DOMAINS}
    for article in data["items"]:
        if not isinstance(article, dict):
            continue
        link = str(article.get("originallink") or "")
        if not link.startswith("https://"):
            continue
        source = next((x for x in roots if publisher_matches(x, link)), None)
        if source is None:
            continue
        item = ET.SubElement(roots[source], "item")
        for tag, value in (("title", article.get("title")), ("link", link),
                           ("pubDate", article.get("pubDate"))):
            ET.SubElement(item, tag).text = str(value or "")
    items, rejections = [], []
    for source, root in roots.items():
        if not len(root):
            continue
        result = fetch_rss(source, endpoint, current, settings, root=root)
        items.extend(result)
        rejections.extend(result.rejections)
    return AuditedRSS(items, rejections)

def live_request_groups(current: datetime, ai_mode: bool) -> list[list[tuple[str, str]]]:
    """Keep direct feeds independent; rotate expensive Google specialist searches."""
    general = [(source, url) for source, url in NEWS_FEEDS.items() if "news.google.com" in url]
    general.append(("JTBC", JTBC_POLITICS_SEARCH))
    if not ai_mode:
        return [list(NEWS_FEEDS.items()) + FOCUSED_FEEDS + ETHICS_FEEDS +
                PRESIDENT_FEEDS + WARNING_FEEDS + [("JTBC", JTBC_BACKUP), ("JTBC", JTBC_POLITICS_SEARCH)]]
    minute = int(current.timestamp() // 60)
    specialist = [FOCUSED_FEEDS, ETHICS_FEEDS, PRESIDENT_FEEDS, DISASTER_FEEDS]
    return [DIRECT_RSS_FEEDS, general + WARNING_FEEDS, specialist[minute % len(specialist)]]

def fetch_quakes(current: datetime, settings: dict) -> list[dict]:
    """Retired USGS ingestion: never make network requests or issue live quake alerts."""
    return []

def make_test(mode: str, current: datetime, custom_text: str = "") -> dict:
    import uuid
    earth = mode == "test_earthquake"
    if earth:
        default = "[테스트] 한반도 인근 규모 4.3 지진 발생 (가상 상황)"
    else:
        default = "[테스트] 국회가 주요 안건 표결 예정 (가상 뉴스)"
    # Custom test text has a visible [테스트] label so it cannot be mistaken for real reporting.
    title = "[테스트] " + re.sub(r"\s+", " ", clean_title(custom_text)).strip() if custom_text else default
    return {
        "id": "test-" + uuid.uuid4().hex,
        "kind": "earthquake" if earth else "politics",
        "title": title[:160],
        "source": "방송 테스트 · 실제 뉴스 아님",
        "published_at": iso(current),
        "detected_at": iso(current),
        "link": "",
        "is_test": True,
    }


def make_manual(current: datetime, custom_text: str) -> dict:
    """Trusted GitHub workflow operator's own caption; not a publisher RSS."""
    import uuid
    title = re.sub(r"\s+", " ", str(custom_text or "")).strip()
    if not title:
        raise ValueError("수동 자막이 비어 있습니다. Run workflow의 caption_text에 문구를 입력하세요.")
    if len(title) > 200:
        raise ValueError("수동 자막은 200자 이내로 입력하세요.")
    if excluded_ticker_topic(title) or re.search(
            r"북한|미사일|탄도탄|발사체|ICBM|SLBM", title, re.I):
        raise ValueError("Manual headline matches a user-excluded topic.")
    if re.search(r"[\x00-\x1f\x7f]", title):
        raise ValueError("Invalid control character in manual headline.")
    return {
        "id": "manual-" + uuid.uuid4().hex,
        "kind": "politics",
        "title": title,
        "source_title": "",
        "source": "직접 입력",
        "priority": 200,
        "caption_ready": True,
        "published_at": iso(current),
        "detected_at": iso(current),
        "link": "",
        "is_test": False,
        "is_manual": True
    }


def persist_ai_reservation(state: dict) -> None:
    """Save the reservation on main before an Actions run may spend it."""
    write_json(STORE_PATH, state)
    repo = ROOT.parent
    subprocess.run(["git", "add", "--", str(STORE_PATH)], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "chore: reserve AI review budget"], cwd=repo, check=True)
    subprocess.run(["git", "push", "origin", "HEAD:refs/heads/main"], cwd=repo, check=True)


def restyle_active_captions(items: list, *, block_negative: bool = True, current=None) -> list:
    current = current or now_utc()
    styled = []
    for item in items:
        if isinstance(item, dict) and kma.news_item(item):
            if (item.get("kind") == "earthquake" and item.get("source") == "기상청"
                    and str(item.get("id")).startswith("kma-")
                    and item.get("link") in (kma.BULLETIN, kma.CATALOG)
                    and parse_date(item.get("published_at"))
                    and isinstance(item.get("magnitude10"), int)
                    and isinstance(item.get("location"), str)
                    and isinstance(item.get("estimate"), bool)):
                styled.append(item)
            continue
        if isinstance(item, dict) and (unsuitable_automatic_item(item) or stale_automatic_item(item,current)):
            continue
        if isinstance(item, dict) and not (item.get("is_manual") or item.get("is_test") or item.get("kind") == "warning") and (repeated_old_decision(item.get("source_title") or item.get("title") or "",current) or secondary_court_explainer(item.get("source_title") or item.get("title") or "")):
            continue
        if isinstance(item, dict) and block_negative and excluded_automatic_politics(item):
            continue
        if not isinstance(item, dict) or item.get("review_engine") != AI_REVIEW_VERSION:
            styled.append(item)
            continue
        previous = item.get("title") or ""
        caption = breaking_caption(previous)
        if not 8 <= len(caption) <= 90:
            continue
        if not (item.get("is_manual") or item.get("is_test") or item.get("kind") == "warning") and too_similar_caption(caption, item.get("source_title") or ""):
            continue
        styled.append({**item, "title": caption} if caption != previous else item)
    return styled


def run(mode: str = "live", custom_text: str = "", *, persist_reservation=None) -> dict:
    settings = read_json(CONFIG_PATH, {})
    defaults = {
        "exclude_unfavorable_dem_news": True,
        "headline_max_age_minutes": 30,
        "warning_max_age_minutes": 15,
        "active_window_minutes": 16,
        "max_news_per_run": 3,
    }
    settings = {**defaults, **settings}
    block_negative = bool(settings["exclude_unfavorable_dem_news"])
    if mode == "restyle":
        prev = read_json(OUT_PATH, {"items": []})
        items = restyle_active_captions(prev["items"], block_negative=block_negative)
        # Migration: legacy automatic queues have no live-session identity.
        if not prev.get("live_session_started_at"):
            items = [x for x in items if x.get("is_manual") or x.get("is_test")]
        if items != prev["items"] or prev.get("display_seconds") != 50:
            prev["items"] = items
            prev["display_seconds"] = 50
            write_json(OUT_PATH, prev)
            print("Updated the active automatic caption queue.")
        return prev
    ai_mode = mode == "live" and os.getenv("NEWS_AI_ENABLED") == "1"
    settings["_ai_mode"] = ai_mode
    current = now_utc()
    state = read_json(STORE_PATH, {"initialized": False, "seen": {}})
    seen = state.get("seen", {}) if isinstance(state.get("seen", {}), dict) else {}
    # Retire all provider-specific throttle/error state; previous 429s must
    # not interfere with deterministic screening on subsequent cron runs.
    for obsolete in ("ai_provider", "ai_next_attempt_at", "ai_last_http_status"):
        state.pop(obsolete, None)
    prev = read_json(OUT_PATH, {"items": []})
    # A delayed or failed trigger is NOT evidence of a new broadcast.
    # Identify the actual YouTube broadcast by its authenticated ID and start.
    live_session_start = parse_date(prev.get("live_session_started_at"))
    live_broadcast_id = prev.get("live_broadcast_id")
    session = None
    new_live_session = False
    if ai_mode:
        session = broadcast_session(report=True)
        if session is None or session[1] > current + timedelta(minutes=5):
            print("Broadcast offline or session unverifiable; stop RSS collection and skip OpenAI.")
            return prev
        live_broadcast_id, actual_start = session
        new_live_session = (prev.get("live_broadcast_id") != live_broadcast_id
                            or live_session_start != actual_start)
        live_session_start = actual_start
        settings["_live_session_floor"] = live_session_start
        print("Verified YouTube broadcast session: " + ("new" if new_live_session else "continuing"))
    def same_live_session():
        return session is not None and broadcast_session() == session
    # Cross-broadcaster story history lives only inside the encrypted payload.
    old_history = prev.get("history", [])
    if not isinstance(old_history, list):
        old_history = []
    history: list[dict] = [
        entry for entry in old_history
        if isinstance(entry, dict) and isinstance(entry.get("title"), str)
        and (date := parse_date(entry.get("published_at")))
        and current - timedelta(days=7) <= date <= current + timedelta(minutes=5)
    ][-300:]
    recent: list[dict] = []
    pending_quakes = []
    for old in restyle_active_captions(prev.get("items", []), block_negative=block_negative and ai_mode, current=current):
        if not isinstance(old, dict) or not old.get("id") or not old.get("title"):
            continue
        if ai_mode and not old.get("is_manual") and not old.get("is_test"):
            published = parse_date(old.get("published_at"))
            if (new_live_session or not published or
                    published < current - timedelta(minutes=15 if old.get("kind") == "warning" else 30)
                    or (old.get("kind") != "warning" and live_session_start and published < live_session_start)):
                continue
        if old.get("kind") == "earthquake" and not old.get("is_test"):
            pending_quakes.append(old)
            continue
        # Purge old USGS entries from the active queue.
        # Their historical audit records stay untouched.
        if (str(old.get("source", "")).strip().upper() == "USGS"
                or str(old.get("id", "")).lower().startswith("usgs-")):
            continue
        when = parse_date(old.get("detected_at") or old.get("published_at"))
        # Apply safety checks to the ORIGINAL source headline, not a rewritten
        # lower-third. A concise approved headline can omit the actor, causing
        # the previously approved alert to disappear on the next refresh.
        original_title = old.get("source_title") or old.get("title", "")
        ai_verified = old.get("review_engine") == AI_REVIEW_VERSION
        if not ai_verified and (excluded_ticker_topic(original_title)
                or excluded_ticker_topic(old.get("title", ""))
                or repeated_old_decision(original_title, current)):
            continue
        if old.get("kind") == "disaster":
            published = parse_date(old.get("published_at"))
            if not ai_verified or not published or published < current - timedelta(minutes=30):
                continue
        if old.get("kind") == "warning":
            if confirmed_warning_caption(original_title) != old.get("title"):
                continue
            published = parse_date(old.get("published_at"))
            if not published or published < current - timedelta(
                    minutes=settings.get("warning_max_age_minutes", 15)):
                continue
        if (old.get("kind") == "politics" and not old.get("is_manual")
                and not old.get("is_test") and not ai_verified):
            if not headline_priority(
                original_title, block_negative=bool(settings["exclude_unfavorable_dem_news"])):
                continue
            # Do not retain unsafe legacy headlines selected by an LLM.
            if (not old.get("source_title") or
                    not old.get("caption_ready", True) or
                    clean_title(BREAKING_RE.sub("", original_title, count=1))
                    == clean_title(old.get("title", ""))):
                continue
            old = {
                **{k: v for k, v in old.items()
                   if k not in ("ai_approved", "rules_fallback_approved")},
                "rules_approved": True
            }
        if (when and current - timedelta(minutes=settings["active_window_minutes"]) <= when <= current + timedelta(minutes=5)):
            recent.append(old)
    old_rejections = prev.get("rejection_log", [])
    if not isinstance(old_rejections, list):
        old_rejections = []
    rejected_now: list[dict] = []
    new = []
    news: list[dict] = []
    failures = []
    news_source_successes = 0
    eligible_feed_articles = 0
    candidate_articles = 0
    quake_updates = []
    if ai_mode:
        reports, errors = kma.fetch()
        failures.extend(errors)
        pending_quakes, quake_updates = kma.reconcile(
            reports, pending_quakes, current, live_session_start)
    recent.extend(pending_quakes)
    if quake_updates:
        # Publish first, without waiting for the RSS waves or AI review.
        # The next minute's regular scan resumes automatically.
        if not same_live_session():
            return prev
        new.extend(quake_updates)
        ai_status = "deferred_for_kma"
    elif mode.startswith("test_"):
        new.append(make_test(mode, current, custom_text))
    elif mode == "manual":
        new.append(make_manual(current, custom_text))
    elif mode == "live":
        news = []
        # Independent provider waves; Google rate limits must not block direct RSS.
        groups = live_request_groups(current, ai_mode)
        if ai_mode and naver_enabled():
            if not same_live_session():
                print("Broadcast offline or unverifiable; stop RSS collection and skip OpenAI.")
                return prev
            queries = ("대통령", "국회", "정부", "정치", "특검", "장관")
            offset = 2 * (int(current.timestamp() // 60) % 3)
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(fetch_naver_news, q, current, settings)
                           for q in queries[offset:offset + 2]]
                for future in as_completed(futures):
                    try:
                        fetched = future.result()
                        news.extend(fetched)
                        rejected_now.extend(fetched.rejections)
                        news_source_successes += 1
                    except Exception as exc:
                        failures.append("Naver search error: " + str(exc))
        google_throttled = False
        with ThreadPoolExecutor(max_workers=RSS_WORKERS) as pool:
            for requests in groups:
                is_google_group = all("news.google.com" in url for _, url in requests)
                if ai_mode and is_google_group and google_throttled:
                    continue
                wave_size = RSS_WORKERS if ai_mode else len(requests)
                for start in range(0, len(requests), wave_size):
                    if ai_mode and is_google_group and google_throttled:
                        break
                    if ai_mode and not same_live_session():
                        print("Broadcast offline or unverifiable; stop RSS collection and skip OpenAI.")
                        return prev
                    futures = {
                        pool.submit(fetch_rss, source, url, current, settings): (source, url)
                        for source, url in requests[start:start + wave_size]
                    }
                    for future in as_completed(futures):
                        source, url = futures[future]
                        try:
                            fetched = future.result()
                            news.extend(fetched)
                            rejected_now.extend(getattr(fetched, "rejections", []))
                            news_source_successes += 1
                        except Exception as exc:
                            failures.append(f"{source} feed error: {exc}")
                            if "news.google.com" in url and "429" in str(exc):
                                google_throttled = True
                if ai_mode and google_throttled:
                    print("Google RSS rate limited; remaining Google requests deferred this poll.")
        eligible_feed_articles = len(news)
        if ai_mode:
            if not same_live_session():
                print("Broadcast ended or changed; skip OpenAI and retain previous state.")
                return prev
            from ai_news import review_candidates
            # Earlier publisher-validated reports remain freshness evidence even if never aired.
            earlier_reports = [*history, *[x for x in [*old_rejections,*rejected_now]
                if isinstance(x,dict) and x.get("reason") in ("기사 유효기간 초과","이번 방송 시작 전 보도","이미 발표된 과거 징계 의결",STALE_EVENT_REASON)]]
            news, ai_rejections, ai_status = review_candidates(
                news, history, seen, state, now_utc(), persist_reservation=persist_reservation,
                block_negative=block_negative, earlier_reports=earlier_reports)
            if not same_live_session():
                print("Broadcast ended or changed during review; skip publication.")
                return prev
            rejected_now.extend(ai_rejections)
            if ai_status not in ("ok", "idle"):
                failures.append("AI desk: " + ai_status)
        news.sort(key=lambda x: (
            x.get("priority", (
                100 if x["kind"] == "warning" else
                headline_priority(x.get("source_title") or x["title"],
                                  block_negative=bool(settings["exclude_unfavorable_dem_news"]))
            )),
            x["published_at"]
        ), reverse=True)
        candidate = [
            item for item in news[:100]
            if str(item.get("source", "")).strip().upper() != "USGS"
            and not str(item.get("id", "")).lower().startswith("usgs-")
            and not kma.news_item(item)
        ]
        candidate_articles = len(candidate)
        candidate.sort(key=lambda x: (
            x.get("priority", (
                100 if x["kind"] == "warning" else
                headline_priority(x.get("source_title") or x["title"],
                                  block_negative=bool(settings["exclude_unfavorable_dem_news"]))
            )),
            x["published_at"]
        ), reverse=True)
        # Everything after this point is deterministic; no external AI calls.
        print(f"{'AI' if ai_mode else 'Rules-only'} desk: validated candidates={len(candidate)}")
        politics_added = 0
        duplicate_count = 0
        for item in candidate:
            if item["id"] in seen:
                continue
            original_title = item.get("source_title") or item["title"]
            if unsuitable_automatic_item(item):
                seen[item["id"]] = iso(current)
                rejected_now.append({"id":item["id"], "source":item["source"], "title":original_title,
                    "published_at":item["published_at"], "first_seen_at":iso(current), "reason":LIGHT_BROADCAST_REASON})
                continue
            if ai_mode:
                published = parse_date(item.get("published_at"))
                warning = item["kind"] == "warning"
                if (not published or published < current - timedelta(minutes=15 if warning else 30)
                        or published > current + timedelta(minutes=5)
                        or (not warning and live_session_start and published < live_session_start)):
                    seen[item["id"]] = iso(current)
                    rejected_now.append({"id":item["id"], "source":item["source"], "title":original_title,
                        "published_at":item["published_at"], "first_seen_at":iso(current),
                        "reason":"기사 유효기간 초과 또는 이번 방송 시작 전 보도"})
                    continue
            ai_verified = item.get("review_engine") == AI_REVIEW_VERSION
            if ai_mode and block_negative and excluded_automatic_politics(item):
                seen[item["id"]] = iso(current)
                rejected_now.append({"id":item["id"], "source":item["source"], "title":original_title,
                    "published_at":item["published_at"], "first_seen_at":iso(current),
                    "reason":"자동 속보 편집 기준에 따라 제외"})
                continue
            if item["kind"] != "warning" and (repeated_old_decision(original_title, current)
                    or secondary_court_explainer(original_title) or stale_automatic_item(item,current)
                    or (ai_mode and stale_prior_report(item,earlier_reports,current))):
                seen[item["id"]] = iso(current)
                rejected_now.append({"id":item["id"],"source":item["source"],"title":original_title,
                    "published_at":item["published_at"],"first_seen_at":iso(current),"reason":STALE_EVENT_REASON})
                continue
            # Same event across broadcasters and successive checks:
            # retain up to seven days of decision history, so a new article
            # cannot re-introduce a previously announced headline.
            if ai_verified:
                duplicate = any(ai_same_story(item, entry) for entry in history
                                if entry.get("kind", "politics") != "warning")
            else:
                duplicate = item["kind"] in ("politics", "warning") and any(
                    same_story(item["title"], entry["title"])
                    and (item["kind"] != "warning" or (
                        abs((parse_date(item["published_at"]) -
                             parse_date(entry["published_at"])).total_seconds()) <= 1200
                        and entry.get("kind", "politics") == "warning"
                    ))
                    for entry in history
                )
            if duplicate:
                seen[item["id"]] = iso(current)
                duplicate_count += 1
                continue
            if item["kind"] == "politics":
                original_title = item.get("source_title") or item["title"]
                # Stage 4: final decision, applied also to synthetic/legacy
                # candidates before deduplication or state consumption.
                if not ai_verified and not headline_priority(
                        original_title, block_negative=bool(settings["exclude_unfavorable_dem_news"])):
                    seen[item["id"]] = iso(current)
                    continue
                if not item.get("caption_ready", True):
                    seen[item["id"]] = iso(current)
                    continue
            if item["kind"] == "politics" and politics_added >= settings["max_news_per_run"]:
                # Do not consume overflowed major breaking events. They will
                # be picked up by the next RSS check instead of silently lost.
                continue
            seen[item["id"]] = iso(current)
            if item["kind"] == "politics" and not ai_verified:
                item = {**item, "rules_approved": True}
            if item["kind"] in ("politics", "warning", "disaster"):
                if item["kind"] == "politics":
                    politics_added += 1
                history.append({"title": item["title"], "published_at": item["published_at"],
                                "kind": item["kind"],
                                **({"source_title": original_title} if ai_verified else {})})
            if state.get("initialized"):
                new.append({**item, "detected_at": iso(current)})
        print(f"Selection: newly_accepted={len(new)} rules_only={not ai_mode} duplicates_omitted={duplicate_count}")
        state["initialized"] = True
    else:
        raise ValueError(f"Unknown mode: {mode}")

    # Unique rejected-source articles, encrypted just like selected/displayed
    # captions. A title accepted through another RSS route is not "dropped".
    accepted_titles = {(item.get("source"), item.get("source_title")) for item in news
                       if not unsuitable_automatic_item(item) and not (ai_mode and block_negative and excluded_automatic_politics(item))}
    merged_rejections: dict[str, dict] = {}
    for entry in [*old_rejections, *rejected_now]:
        if (not isinstance(entry, dict) or not entry.get("id")
                or not entry.get("title") or not entry.get("published_at")):
            continue
        published = parse_date(entry.get("published_at"))
        if (not published or current - timedelta(hours=24) > published
                or published > current + timedelta(minutes=5)
                or (entry.get("source"), entry.get("title")) in accepted_titles):
            continue
        merged_rejections[entry["id"]] = entry if entry["id"] not in merged_rejections else {
            **entry, "first_seen_at": merged_rejections[entry["id"]].get("first_seen_at",
                                                                  entry.get("first_seen_at"))
        }
    # Bound the encrypted history to keep payload size and browser rendering
    # manageable while prioritizing newly published reports.
    rejection_log = sorted(merged_rejections.values(),
                           key=lambda x: x.get("published_at", ""), reverse=True)[:180]

    # Encrypted history of actual news selected for overlay delivery.
    # This confirms publication to the viewer feed, NOT OBS output on-air.
    previous_log = prev.get("delivery_log", [])
    if not isinstance(previous_log, list):
        previous_log = []
    delivery_log = []
    for entry in previous_log:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            continue
        date = parse_date(entry.get("detected_at") or entry.get("published_at"))
        # A delivery log is an immutable audit trail of what the server selected,
        # not an RSS input feed. Never retroactively erase legitimate selected
        # headlines just because a rewritten headline no longer matches filters.
        if (date and current - timedelta(days=30) <= date <= current + timedelta(minutes=5)
                and not entry.get("is_test") and isinstance(entry.get("title"), str)):
            delivery_log.append(entry)
    logged_ids = {x["id"] for x in delivery_log}
    for item in new:
        if item.get("is_test") or item["id"] in logged_ids:
            continue
        delivery_log.append({
            "id": item["id"],
            "kind": item["kind"],
            "title": item["title"],
            "source": item["source"],
            "published_at": item["published_at"],
            "detected_at": item.get("detected_at") or iso(current),
            "link": item.get("link", ""),
            "display_seconds": 50
        })
        logged_ids.add(item["id"])
    delivery_log = delivery_log[-500:]

    # Prevent simultaneous updates from displaying duplicates; newest first.
    combined = {x["id"]: x for x in [*recent, *new]}
    active = sorted(combined.values(), key=lambda x: (x.get("source") == "기상청",
                    x.get("detected_at") or x["published_at"]), reverse=True)[:20]
    cutoff = current - timedelta(days=3)
    seen = {k: t for k, t in seen.items() if (parse_date(t) or current) >= cutoff}
    state["seen"] = seen
    # Avoid commits every five minutes when nothing changed, reducing Actions usage.
    if state != read_json(STORE_PATH, {"initialized": False, "seen": {}}):
        write_json(STORE_PATH, state)
    old_items = prev.get("items", [])
    output = {
        "generated_at": iso(current) if active != old_items else prev.get("generated_at"),
        "update_interval_minutes": 1,
        "display_seconds": 50,
        "items": active,
        "live_broadcast_id": live_broadcast_id,
        "live_session_started_at": iso(live_session_start) if ai_mode and live_session_start else prev.get("live_session_started_at"),
        "last_live_scan_at": iso(now_utc()) if ai_mode and (news_source_successes > 0 or quake_updates) else prev.get("last_live_scan_at"),
        "history": history[-300:],
        "delivery_log": delivery_log,
        "rejection_log": rejection_log,
        # Explain empty output honestly. A working RSS poll can still yield no
        # verified, safely paraphrased national breaking-news candidates.
        "selection_diagnostics": ({
            "rss_sources_ok": news_source_successes,
            "eligible_feed_articles": eligible_feed_articles,
            "candidate_articles": candidate_articles,
            "newly_selected": len(new),
            **({"ai_status": ai_status, "ai_budget": state.get("ai_budget_v1", {})} if ai_mode else {})
        } if mode == "live" else prev.get("selection_diagnostics", {})),
        "last_check_errors": failures,
        # This heartbeat tracks a successful broadcaster request, not merely
        # an attempted workflow run. Keep it separate from last_scan_at:
        # otherwise every RSS source could fail while the dashboard looks fresh.
        "last_news_source_success_at": (
            iso(current) if mode == "live" and news_source_successes > 0 and
            (not parse_date(prev.get("last_news_source_success_at")) or
             current - parse_date(prev.get("last_news_source_success_at")) >= timedelta(minutes=15))
            else prev.get("last_news_source_success_at")
        ),
        # Persist a roughly 15-minute heartbeat even without accepted news.
        # History viewer can distinguish stale collection from an empty feed.
        "last_scan_at": (iso(current) if mode == "live" and
                         (not parse_date(prev.get("last_scan_at"))
                          or current - parse_date(prev.get("last_scan_at")) >= timedelta(minutes=15))
                         else prev.get("last_scan_at")),
        "notice": "선별 송출 서비스이며 전체 속보 목록이나 공적 경보 시스템이 아닙니다.",
    }
    if (active != old_items or output["history"] != old_history or
            output["live_broadcast_id"] != prev.get("live_broadcast_id") or
            output["live_session_started_at"] != prev.get("live_session_started_at") or
            output["last_live_scan_at"] != prev.get("last_live_scan_at") or
            delivery_log != previous_log or rejection_log != old_rejections
            or output["last_scan_at"] != prev.get("last_scan_at")
            or output["selection_diagnostics"] != prev.get("selection_diagnostics")
            or output["last_news_source_success_at"] != prev.get("last_news_source_success_at")
            or failures != prev.get("last_check_errors", [])
            or not OUT_PATH.exists()):
        write_json(OUT_PATH, output)
    if mode == "live" and not news_source_successes and not quake_updates:
        print("WARNING All broadcaster RSS requests failed; new politics may be missing", file=sys.stderr)
    print(f"Mode {mode}. News sources OK: {news_source_successes}; Live items: {len(active)}; new items: {len(new)}; failures: {len(failures)}")
    for failure in failures:
        print("WARNING " + failure, file=sys.stderr)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default=os.getenv("ALERT_MODE", "live"),
                        choices=["live", "manual", "test_politics", "test_earthquake", "restyle"])
    parser.add_argument("--text", default=os.getenv("TEST_TEXT", ""))
    args = parser.parse_args()
    if args.mode == "live" and os.getenv("NEWS_AI_ENABLED") != "1":
        print("Live collection requires the authenticated AI workflow.")
        raise SystemExit(0)
    if args.mode == "restyle" and os.getenv("GITHUB_EVENT_NAME") == "push":
        # Read-only deployment smoke test. Never put probe data in the overlay.
        _, errors = kma.fetch(probe=True)
        for error in errors:
            print("::warning::" + error)
    run(args.mode, args.text, persist_reservation=persist_ai_reservation)
