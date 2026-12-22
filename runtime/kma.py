"""Domestic KMA bulletins. The automatic estimate and analyst report are distinct."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import re
from urllib.request import Request, urlopen

BULLETIN = "https://www.weather.go.kr/w/wnuri-eqk-vol/eqk/warning.do"
CATALOG = "https://www.weather.go.kr/w/earthquake-volcano/search/korea.do"
KST = timezone(timedelta(hours=9))
MINIMUM = 40  # tenths, never round a sub-threshold value up
WINDOW = timedelta(minutes=15)
REGION = re.compile(r"^(서울|경기|인천|강원|충북|충남|대전|세종|전북|전남광주|전남|광주|경북|경남|대구|울산|부산|제주)")
NEWS = re.compile(r"지진(?!해일)|여진(?:이|을|도|은|\s|$)|진앙|진원지|(?:추정\s*)?규모\s*\d\.\d(?!\d|\s*(?:조|억|만|%|배))|earthquake", re.I)


def news_item(item):
    return not (item.get("is_manual") or item.get("is_test") or item.get("kind") == "warning") and (
        item.get("kind") == "earthquake" or any(
            NEWS.search(item.get(key) or "") for key in ("source_title", "title")))


class Tables(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.rows, self.row, self.cell = [], [], None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        if tag in ("th", "td"):
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        if tag == "tr" and self.row:
            self.rows.append(self.row)
            self.row = []


@dataclass(frozen=True)
class Report:
    origin: datetime
    magnitude: int
    location: str
    estimate: bool

    @property
    def stamp(self):
        return self.origin.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_fields(when, value, place, estimate):
    place = re.split(r"\s*\(\s*위도", place)[0].strip()
    match = re.fullmatch(r"([1-9])\.([0-9])(?:\s*\(\s*±\s*\d\.\d\s*\))?", value)
    if not match or not REGION.match(place) or not re.fullmatch(r"[가-힣0-9km .·()-]{3,55}", place):
        return None
    pattern = "%Y/%m/%d %H:%M:%S" if "/" in when else "%Y년 %m월 %d일 %H시 %M분 %S초"
    try:
        origin = datetime.strptime(when, pattern).replace(tzinfo=KST)
    except ValueError:
        return None
    return Report(origin, int("".join(match.groups())), place, estimate)


def parse_catalog(html):
    reports = []
    for row in Tables(html).rows:
        if len(row) < 8 or not row[0].isdigit():
            continue
        report = parse_fields(row[1], row[2], row[7], False)
        if report:
            reports.append(report)
    if not reports and not re.search("자료가 없습니다|조회된 데이터가 없습니다|검색 결과가 없습니다", html):
        raise ValueError("domestic earthquake table unavailable")
    return reports


def parse_bulletin(html):
    fields = {}
    for row in Tables(html).rows:
        if len(row) >= 2:
            fields[re.sub(r"\s+", "", row[0]).split("(")[0]] = row[1]
    if "발생시각" not in fields:
        if "존재하지 않습니다" in html or "발생하지 않았습니다" in html:
            return []
        raise ValueError("earthquake bulletin unavailable")
    estimate = "추정규모" in fields
    place = fields.get("추정위치" if estimate else "발생위치", "")
    if place and not REGION.match(place):
        return []
    report = parse_fields(fields["발생시각"], fields.get("추정규모" if estimate else "규모", ""),
                          place, estimate)
    if not report:
        raise ValueError("unrecognized earthquake bulletin fields")
    return [report]


def read(url):
    req = Request(url, headers={"User-Agent": "OBS-Korean-Breaking-Alerts/1.0",
                                "Cache-Control": "no-cache", "Accept": "text/html"})
    with urlopen(req, timeout=5) as response:
        if response.geturl().split("?")[0] != url:
            raise ValueError("unexpected KMA redirect")
        return response.read(2_000_000).decode("utf-8")


def fetch(reader=read, *, probe=False):
    reports, errors = [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [(pool.submit(reader, url), parser) for url, parser in
                 ((BULLETIN, parse_bulletin), (CATALOG, parse_catalog))]
        for request, parse in tasks:
            try:
                entries = parse(request.result())
                reports.extend(entries)
                if probe:
                    latest = max(entries, key=lambda r: r.origin, default=None)
                    print(f"KMA {parse.__name__}: OK rows={len(entries)} latest={latest}")
            except (OSError, ValueError, TimeoutError) as error:
                errors.append(f"KMA {parse.__name__}: {error}")
    return reports, errors


def same_event(a, b):
    # P-wave origin times and epicentres can shift during manual analysis.
    return abs(a.origin - b.origin) <= timedelta(seconds=15) and (
        a.location.split()[:2] == b.location.split()[:2] or
        (a.estimate != b.estimate and abs(a.origin - b.origin) <= timedelta(seconds=3)))


def prior(item):
    return Report(datetime.fromisoformat(item["published_at"]), item["magnitude10"],
                  item["location"], item["estimate"])


def reconcile(reports, pending, now, start):
    """Return the current queue and new deliveries. Never downgrade to cached estimates."""
    active = [x for x in pending if now - WINDOW <= prior(x).origin <= now
              and prior(x).origin >= start]
    updates = []
    # Analyst results supersede a delayed estimate even on the very first poll.
    # Prefer the domestic analyst catalog when the standalone bulletin is cached.
    reports = [r for r in reports if now - WINDOW <= r.origin <= now]
    finals = [r for r in reports if not r.estimate]
    for report in sorted(reports, key=lambda r: r.estimate):
        if not report.estimate and any(same_event(report, r) for r in finals[finals.index(report)+1:] if r != report):
            continue
        if report.estimate and any(same_event(report, r) for r in finals):
            continue
        old = next((x for x in active if same_event(report, prior(x))), None)
        if old:
            if report.estimate and not old["estimate"]:
                continue
            if report.magnitude == old["magnitude10"] and report.estimate == old["estimate"]:
                continue
            active.remove(old)
            if old in updates:
                updates.remove(old)
            if report.magnitude == old["magnitude10"]:
                # Same result. Keep the original ID so previously aired screens don't repeat it.
                active.append({**old, "estimate": False, "link": CATALOG, "location": report.location,
                               "title": old["title"].replace(old["location"], report.location).replace(" (추정)", "")
                               if old["sequence"] else f"{report.location} 규모 {report.magnitude/10:.1f} 지진 발생"})
                continue
        elif report.magnitude < MINIMUM or report.origin < start:
            continue
        mag = report.magnitude
        stamp = old["published_at"] if old else report.stamp
        sequence = old["sequence"] + 1 if old else 0
        event = old["event"] if old else "kma-" + stamp
        title = f"{report.location} 규모 {mag/10:.1f} 지진 발생"
        if report.estimate:
            title = f"{report.location} 지진 발생…추정 규모 {mag/10:.1f}"
        if old:
            title = f"[정정] {report.location} 지진 규모 {old['magnitude10']/10:.1f} → {mag/10:.1f}"
            if report.estimate:
                title += " (추정)"
        entry = dict(id=f"{event}-{sequence}", event=event, sequence=sequence,
                     kind="earthquake", title=title, source="기상청", priority=120,
                     link=BULLETIN if report.estimate else CATALOG, caption_ready=True,
                     published_at=stamp, detected_at=now.isoformat(), magnitude10=mag,
                     estimate=report.estimate, location=report.location)
        active.append(entry)
        updates.append(entry)
    return active, updates
