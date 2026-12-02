"""Policy regressions for OBS editorial exclusions and safe paraphrasing."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import collector

NOW = datetime(2026, 11, 24, 0, 40, tzinfo=timezone.utc)
CFG = {"headline_max_age_minutes": 180, "exclude_unfavorable_dem_news": True}


class EditorialPolicyTests(unittest.TestCase):
    def test_editorial_negative_filter_can_be_enabled_without_hiding_confirmed_rulings(self):
        self.assertTrue(collector.read_json(collector.CONFIG_PATH, {}).get(
            "exclude_unfavorable_dem_news"))
        negative = (
            "[속보] 민주당 공천 특혜 의혹 수사 착수",
            "여당 지도부 당내 논란에 비판 확산",
            "李대통령 지지율 급락 논란",
            "대통령실 인사 비리 의혹 제기",
            "김민석 총리 특혜 의혹 논란",
            "최민희 최고위원 비리 의혹 조사",
        )
        for title in negative:
            with self.subTest(title=title):
                self.assertTrue(collector.unfavorable_democrat_report(title))
                self.assertFalse(collector.political_ok(title, block_negative=True))
        protected = (
            "민주당 윤리심판원, 최민희 최고위원 중징계 의결",
            "이 대통령, 이용철 법무장관 임명안 재가",
            "이 대통령, 야당 행태 강하게 비판",
            "대통령실, 부패 척결 방안 공식 발표",
        )
        for title in protected:
            with self.subTest(title=title):
                self.assertFalse(collector.unfavorable_democrat_report(title))
                self.assertTrue(collector.political_ok(title, block_negative=True))
        self.assertTrue(collector.political_ok(
            "민주당 인사 불법 벌금", block_negative=False))

    def test_additional_confirmed_news_actions_use_broadcast_paraphrases(self):
        cases = (
            ("[속보] 정부, 공공주택 계획 승인",
             "공공주택 계획…정부 승인"),
            ("대통령실, 재난 대응 조치 지시",
             "재난 대응 조치…대통령실 지시"),
            ("국회, 민생지원 법안 제출",
             "민생지원 법안…국회 제출"),
            ("이 대통령, 취약계층 지원 확대 지시",
             "취약계층 지원 확대…이 대통령 지시"),
            ('이 대통령 “청년 지원을 강화하겠다”',
             "이 대통령, 청년 지원 강화 방침 밝혀"),
            ('李대통령 “주거 정책을 개선하겠다”',
             "이 대통령, 주거 정책 개선 의지 밝혀"),
            ('이 대통령 “지원 절차를 간소화해 시행하겠다”',
             "이 대통령, 지원 절차를 간소화해 시행 방침 밝혀"),
        )
        for original, caption in cases:
            with self.subTest(original=original):
                self.assertEqual(collector.rewrite_headline(original), caption)
                self.assertNotEqual(original, caption)
                self.assertGreater(collector.headline_priority(original), 0)
        # An unattributed opinion, a rumor, and editorially excluded reports
        # may not be reworded into ostensibly confirmed government actions.
        for uncertain in (
            "정부, 민생 지원 확대 검토",
            "여당, 장관 임명 가능성 제기",
            "민주당, 내부 비리 의혹",
        ):
            with self.subTest(uncertain=uncertain):
                self.assertEqual(collector.headline_priority(
                    uncertain, block_negative=True), 0)

    def test_optional_negative_filter_in_verified_rss_rejection_audit(self):
        from xml.sax.saxutils import escape
        # This verifies that the *original* ruling was eligible while the
        # negative-allegation editorial filter still worked. Repackaging
        # the Nov 27 decision on Nov 30 must be rejected, not approved.
        at = datetime(2026, 11, 27, 8, 42, tzinfo=timezone.utc)
        included = "[속보] 민주당 윤리심판원, 최민희 최고위원 중징계 의결"
        excluded = "[속보] 민주당 공천 특혜 의혹 수사 착수"
        body = "<rss><channel>"
        for index, title in enumerate((included, excluded)):
            body += ("<item><title>" + escape(title) + "</title>"
                     "<pubDate>Fri, 27 Nov 2026 08:39:00 GMT</pubDate>"
                     "<link>https://news.google.com/rss/articles/editorial-" +
                     str(index) + "</link><source>연합뉴스</source></item>")
        body += "</channel></rss>"
        with patch.object(collector, "get_url", return_value=body.encode("utf-8")):
            results = collector.fetch_rss(
                "연합뉴스", collector.NEWS_FEEDS["연합뉴스"], at,
                {"headline_max_age_minutes":90,
                 "exclude_unfavorable_dem_news":True})
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["priority"], 92)
        self.assertTrue(any(
            e["title"] == excluded and
            e["reason"] == "민주당 관련 부정적 보도 편집 제외"
            for e in results.rejections
        ))

    def test_sino_korean_president_quote_selected_from_yonhap(self):
        from urllib.parse import unquote
        headline = "[속보]李대통령 “김용범에 자본시장 개혁 전권 부여…핵심 국정과제”"
        expected = "이 대통령, 김용범에 자본시장 개혁 전권 맡겨…핵심 국정과제 강조"
        self.assertTrue(collector.confirmed_president_headline(headline))
        self.assertTrue(collector.political_ok(headline, block_negative=True))
        self.assertEqual(collector.headline_priority(headline),98)
        self.assertEqual(collector.rewrite_headline(headline),expected)
        for glyph in ("李", "李", "이", "이재명"):
            variant = headline.replace("李",glyph)
            with self.subTest(glyph=glyph):
                self.assertGreater(collector.headline_priority(variant),0)
                self.assertEqual(collector.rewrite_headline(variant),expected)
        self.assertTrue(any(source == "연합뉴스" and "김용범" not in unquote(url)
                            and "대통령" in unquote(url)
                            for source,url in collector.PRESIDENT_FEEDS))
        raw = (
            "<rss><channel><item><title>" + headline + "</title>"
            "<pubDate>Fri, 27 Nov 2026 14:27:00 GMT</pubDate>"
            "<link>https://news.google.com/rss/articles/president-capital</link>"
            "<source>연합뉴스</source></item></channel></rss>"
        )
        at = datetime(2026, 11, 27, 14, 28, tzinfo=timezone.utc)
        with patch.object(collector, "get_url", return_value=raw.encode("utf-8")):
            results = collector.fetch_rss("연합뉴스",collector.NEWS_FEEDS["연합뉴스"],at,
                {"headline_max_age_minutes":90,"exclude_unfavorable_dem_news":False})
        self.assertEqual(len(results),1)
        self.assertEqual(results[0]["title"],expected)
        self.assertEqual(results[0]["source"],"연합뉴스")
        self.assertEqual(results[0]["priority"],98)

    def test_today_ministerial_approval_becomes_a_new_broadcast_caption(self):
        cases = {
            "[속보] 이 대통령, 이용철 법무장관 임명안 재가‥공백 석 달여 만":
                "이 대통령, 이용철 법무장관 임명안 재가…3개월 공백 해소",
            "[속보] 李대통령, 이용철 법무부 장관 임명안 재가":
                "이 대통령, 이용철 법무장관 임명안 재가",
            "李대통령, 이용철 임명안 재가…법무장관 공백 3개월여만 해소":
                "이 대통령, 이용철 법무장관 임명안 재가…3개월 공백 해소",
            "李대통령, 이용철 법무부장관 임명안 재가":
                "이 대통령, 이용철 법무장관 임명안 재가",
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                self.assertTrue(collector.confirmed_presidential_minister_approval(title))
                self.assertEqual(collector.headline_priority(title), 99)
                self.assertEqual(collector.rewrite_headline(title), expected)
                self.assertNotEqual(collector.clean_title(
                    collector.BREAKING_RE.sub("", title, count=1)), expected)

    def test_hearing_request_not_falsely_described_as_ministerial_approval(self):
        for title in (
            "이 대통령, 이용철 법무장관 인사청문요청안 재가",
            "李대통령, 이용철 법무장관 임명안 재가 예정",
            "李대통령, 이용철 법무장관 임명안 재가 가능성",
            "[단독] 이 대통령, 이용철 법무장관 임명안 재가",
        ):
            with self.subTest(title=title):
                self.assertFalse(collector.confirmed_presidential_minister_approval(title))
                self.assertIsNone(collector.rewrite_presidential_minister_approval(title))

    def test_mbc_and_yonhap_appointment_obey_same_30_minute_limit(self):
        # Even confirmed appointments must now expire after 30 minutes.
        at = datetime(2026, 11, 29, 6, 53, tzinfo=timezone.utc)
        fresh_at = datetime(2026, 11, 29, 5, 40, tzinfo=timezone.utc)
        cases = (
            ("MBC", "[속보] 이 대통령, 이용철 법무장관 임명안 재가‥공백 석 달여 만",
             "Sun, 29 Nov 2026 05:21:00 GMT",
             "이 대통령, 이용철 법무장관 임명안 재가…3개월 공백 해소"),
            ("연합뉴스", "[속보] 李대통령, 이용철 법무부 장관 임명안 재가",
             "Sun, 29 Nov 2026 05:19:00 GMT",
             "이 대통령, 이용철 법무장관 임명안 재가"),
        )
        for source, original, published, expected in cases:
            raw = (
                "<rss><channel><item><title>" + original + "</title>"
                "<pubDate>" + published + "</pubDate>"
                "<link>https://news.google.com/rss/articles/minister-approval</link>"
                "<source>" + source + " 뉴스</source></item></channel></rss>"
            )
            with self.subTest(source=source), patch.object(
                collector, "get_url", return_value=raw.encode("utf-8")
            ):
                settings = {"headline_max_age_minutes": 30,
                            "exclude_unfavorable_dem_news": False}
                stale = collector.fetch_rss(source, collector.NEWS_FEEDS[source], at, settings)
                self.assertEqual(len(stale), 0)
                selected = collector.fetch_rss(source, collector.NEWS_FEEDS[source], fresh_at, settings)
                self.assertEqual(len(selected), 1)
                self.assertEqual(selected[0]["priority"], 99)
                self.assertEqual(selected[0]["title"], expected)
                self.assertEqual(selected[0]["source_title"], original)
                self.assertTrue(selected[0]["caption_ready"])

    def test_presidential_news_bans_remain_effective(self):
        blocked = (
            "[단독]李대통령 “김용범에 자본시장 개혁 전권 부여”",
            "[속보] 李대통령 “선관위 대책 발표”",
            "[속보] 李대통령 “혁신당 관련 발언”",
            "[속보] 李대통령 “북한 미사일 발사 확인”",
        )
        for headline in blocked:
            with self.subTest(headline=headline):
                self.assertEqual(collector.headline_priority(headline),0)

    def test_manual_accepts_short_and_long_operator_text_without_rewriting(self):
        for title in ("공지", "- 안내", "가"*121, "가"*200):
            with self.subTest(length=len(title)):
                self.assertEqual(collector.make_manual(NOW,title)["title"],title)
        for title in ("", "   ", "가"*201):
            with self.subTest(length=len(title)):
                with self.assertRaises(ValueError):
                    collector.make_manual(NOW,title)

    def test_operator_manual_submission_persists_in_live_encrypted_feed(self):
        import tempfile
        root=Path(tempfile.mkdtemp())
        title="이재명 대통령, 자본시장 개혁 정책 방향 발표"
        manual=collector.make_manual(NOW,title)
        self.assertTrue(manual["is_manual"])
        self.assertFalse(manual["is_test"])
        self.assertEqual(manual["source"],"직접 입력")
        self.assertEqual(manual["priority"],200)
        for blocked in (
            "[단독] 국회 대통령 주요 법안 가결",
            "선관위 부정선거 대책 발표",
            "혁신당 정기 기자회견 내용",
        ):
            with self.subTest(blocked=blocked):
                with self.assertRaises(ValueError):
                    collector.make_manual(NOW,blocked)
        with patch.object(collector,"CONFIG_PATH",root/"config.json"),\
             patch.object(collector,"STORE_PATH",root/"seen.json"),\
             patch.object(collector,"OUT_PATH",root/"payload.json"),\
             patch.object(collector,"now_utc",return_value=NOW):
            first=collector.run("manual",title)
            self.assertEqual(len(first["items"]),1)
            self.assertTrue(first["items"][0]["is_manual"])
            self.assertEqual(first["delivery_log"][0]["source"],"직접 입력")
            with patch.object(collector,"fetch_rss",return_value=[]):
                second=collector.run("live")
            self.assertEqual(len(second["items"]),1)
            self.assertEqual(second["items"][0]["id"],first["items"][0]["id"])

    def test_substantive_ordinary_headlines_are_allowed(self):
        # The ticker must not require every real Korean policy development
        # to be a cabinet shake-up or a high court judgment.
        samples = {
            "국회, 예산안 심사 착수": "국회, 예산안 심사 시작",
            "정부, 청년 주거지원 확대 발표": "청년 주거지원 확대…정부 발표",
            "특검, 주요 사건 수사 착수": "특검, 주요 사건 수사 개시",
            "정부 주택정책 개편 시행": "정부, 주택정책 개편 시행",
            "국회, 법안 처리 합의…상임위 후속 논의": "국회, 법안 처리 합의",
            "보건복지부, 지원 대상 확대 발표": "지원 대상 확대…복지부 발표",
            "국토교통부, 주택 공급계획 공개": "주택 공급계획…국토부 공개",
        }
        for original, expected in samples.items():
            with self.subTest(title=original):
                self.assertTrue(collector.political_ok(original, block_negative=True))
                self.assertGreater(collector.headline_priority(original), 0)
                self.assertEqual(collector.rewrite_headline(original), expected)
                self.assertNotEqual(collector.rewrite_headline(original), original)

    def test_editorial_caption_is_not_only_particle_replacement(self):
        # A substantive restructure must actually change publisher phrasing.
        samples = {
            "[속보] 정부, 청년 주거지원 확대 발표":
                "청년 주거지원 확대…정부 발표",
            "[속보] 국회, 예산안 가결":
                "국회서 예산안 가결",
            "[속보] 국회, 주요 법안 통과":
                "국회서 주요 법안 통과",
            "[속보] 특검, 주요 사건 수사 착수":
                "특검, 주요 사건 수사 개시",
            "정부 주택정책 개편 시행":
                "정부, 주택정책 개편 시행",
        }
        for original, expected in samples.items():
            with self.subTest(original=original):
                output = collector.rewrite_headline(original)
                self.assertEqual(output, expected)
                self.assertLess(len(output), 101)
                self.assertNotEqual(
                    output,
                    original.replace("[속보] ", "").replace(",", "가"),
                )

    def test_presidential_quotes_are_summary_not_copied_speech(self):
        self.assertEqual(
            collector.rewrite_headline(
                '이 대통령 “청년 주거지원 확대하겠다”'),
            "이 대통령, 청년 주거지원 확대 방침 밝혀",
        )
        self.assertEqual(
            collector.rewrite_headline(
                '李대통령 “민생안정 정책 추진하겠다”'),
            "이 대통령, 민생안정 정책 추진 의사 밝혀",
        )
        self.assertIsNone(collector.rewrite_headline(
            '이 대통령 “이것은 아직 이름을 붙이기 어려운 문제”'))
        self.assertIsNone(collector.rewrite_headline(
            '민주당 “국정 운영 전면 비판”'))

    def test_president_housing_and_rent_quote_is_safely_attributed(self):
        original = ('[속보] 李대통령 "핵심지 부동산 놀랄 정도 떨어져'
                    '…전월세 장기적 안정"')
        expected = "이 대통령, 핵심지역 집값 하락 진단…전월세 장기 안정 전망"
        self.assertTrue(collector.confirmed_president_headline(original))
        self.assertEqual(collector.headline_priority(original), 98)
        self.assertEqual(collector.rewrite_headline(original), expected)
        self.assertNotEqual(expected, original)
        for variant in (
            original.replace("李대통령", "李대통령"),
            original.replace("李대통령", "이 대통령"),
            original.replace("李대통령", "이재명 대통령"),
            original.replace("놀랄 정도 떨어져", "크게 하락").replace(
                "장기적 안정", "장기적으로 안정"),
        ):
            with self.subTest(variant=variant):
                self.assertEqual(collector.rewrite_headline(variant), expected)
        self.assertEqual(collector.rewrite_headline(
            '李대통령 "강남 아파트 실거래가 크게 떨어져"'),
            "이 대통령, 주요 지역 집값 하락세 언급")

    def test_president_housing_quote_discovery_with_verified_sources_and_freshness(self):
        from urllib.parse import unquote
        for source in ("KBS", "MBC", "JTBC", "연합뉴스"):
            urls = [url for publisher,url in collector.PRESIDENT_FEEDS
                    if publisher == source]
            self.assertEqual(len(urls), 1)
            self.assertIn("부동산", unquote(urls[0]))
            self.assertIn("전월세", unquote(urls[0]))
        title = '[속보] 李대통령 "핵심지 부동산 놀랄 정도 떨어져…전월세 장기적 안정"'
        expected = "이 대통령, 핵심지역 집값 하락 진단…전월세 장기 안정 전망"
        at = datetime(2026, 11, 29, 7, 52, tzinfo=timezone.utc)
        for publisher in ("MBC", "연합뉴스"):
            raw = (
                "<rss><channel><item><title>" + title.replace('"', '&quot;') + "</title>"
                "<pubDate>Sun, 29 Nov 2026 07:45:00 GMT</pubDate>"
                "<link>https://news.google.com/rss/articles/president-housing"
                + publisher + "</link>"
                "<source>" + publisher + " 뉴스</source></item></channel></rss>"
            )
            with self.subTest(publisher=publisher), patch.object(
                collector, "get_url", return_value=raw.encode("utf-8")
            ):
                selected = collector.fetch_rss(
                    publisher, collector.NEWS_FEEDS[publisher], at,
                    {"headline_max_age_minutes":90,
                     "exclude_unfavorable_dem_news":False}
                )
            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0]["title"], expected)
            self.assertEqual(selected[0]["priority"], 98)
            self.assertEqual(selected[0]["source_title"], title)
            self.assertEqual(selected[0]["source"], publisher)
        # Repackaged historical presidential remarks must not appear as new.
        old = raw.replace("Sun, 29 Nov 2026 07:45:00 GMT",
                          "Tue, 03 Nov 2026 01:51:00 GMT")
        with patch.object(collector, "get_url", return_value=old.encode("utf-8")):
            selected = collector.fetch_rss(
                "연합뉴스", collector.NEWS_FEEDS["연합뉴스"], at,
                {"headline_max_age_minutes":90,
                 "exclude_unfavorable_dem_news":False}
            )
        self.assertEqual(selected, [])

    def test_president_property_quote_still_respects_hard_exclusions(self):
        for original in (
            '[단독] 李대통령 "핵심지 부동산 떨어져…전월세 장기적 안정"',
            '李대통령 "북한 미사일 대응…전월세 장기적 안정"',
            '李대통령 "선관위 부정선거…전월세 장기적 안정"',
            '李대통령 "혁신당 정책…전월세 장기적 안정"',
        ):
            with self.subTest(original=original):
                self.assertEqual(collector.headline_priority(original), 0)

    def test_generic_government_still_requires_no_foreign_context(self):
        self.assertTrue(collector.political_ok(
            "정부, 청년 주거지원 확대 발표", block_negative=True))
        self.assertGreater(collector.headline_priority(
            "정부 주택정책 개편 시행"), 0)
        for foreign in (
            "에티오피아 정부 총리 임명",
            "페루 정부 대통령 사임",
            "남아공 정부 세제개편 발표",
            "미국 정부 주거지원 확대 발표",
        ):
            with self.subTest(foreign=foreign):
                self.assertFalse(collector.political_ok(
                    foreign, block_negative=True))

    def test_relaxed_rules_preserve_hard_safety_exclusions(self):
        excluded = (
            "[단독] 정부, 청년 주거지원 확대 발표",
            "선관위, 개표 관련 정책 발표",
            "정부, 부정선거 관련 대책 발표",
            "울산시, 경제자유구역청장 해임 발표",
            "국민의힘, 정부 정책 비판 논평",
            "정부, 지원 정책 검토 발표 예정",
            "이재명 대통령 전통시장 방문",
            "정부, 수사 착수설 확산",
            "북한 미사일 발사에 국회 긴급 대응",
        )
        for title in excluded:
            with self.subTest(title=title):
                self.assertEqual(collector.headline_priority(title), 0)

    def test_regular_verified_policy_story_survives_rss_gate(self):
        raw = (
            "<rss><channel><item><title>보건복지부, 지원 대상 확대 발표</title>"
            "<pubDate>Tue, 24 Nov 2026 00:39:00 GMT</pubDate>"
            "<link>https://news.google.com/rss/articles/policy</link>"
            "<source>KBS 뉴스</source></item></channel></rss>"
        )
        with patch.object(collector, "get_url", return_value=raw.encode("utf-8")):
            results = collector.fetch_rss("KBS", collector.NEWS_FEEDS["KBS"], NOW, CFG)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "지원 대상 확대…복지부 발표")
        self.assertEqual(results[0]["priority"], 60)

    def test_quoted_official_document_titles_are_paraphrased(self):
        title = "국회, ‘청년지원법’ 본회의 통과"
        self.assertGreater(collector.headline_priority(title), 0)
        self.assertEqual(
            collector.rewrite_headline(title),
            "국회서 청년지원법 본회의 통과"
        )

        # An official announcement remains eligible even at a press briefing.
        self.assertGreater(collector.headline_priority(
            "정부, 기자회견 통해 청년 정책 발표"), 0)

        for excluded in (
            "조국혁신당, ‘청년 지원 확대’ 발표",
            "[단독] 국회, ‘청년지원법’ 본회의 통과",
            "선관위, ‘선거 결과’ 공식 발표"
        ):
            with self.subTest(excluded=excluded):
                self.assertEqual(collector.headline_priority(excluded), 0)

    def test_parliament_hearing_report_adoption_is_important_news(self):
        title = "법사위, 與 주도로 이용철 법무 후보자 청문보고서 채택"
        expected = ("이용철 법무부 장관 후보자 청문보고서, "
                    "국회 법사위에서 여당 주도로 채택")
        self.assertTrue(collector.political_ok(title, block_negative=True))
        self.assertTrue(collector.domestic_politics_only(title))
        self.assertEqual(collector.headline_priority(title), 90)
        self.assertEqual(collector.rewrite_headline(title), expected)
        self.assertNotEqual(expected, title)
        from urllib.parse import unquote
        self.assertIn("법사위", unquote(collector.NEWS_FEEDS["MBC"]))
        self.assertIn("청문보고서", unquote(collector.NEWS_FEEDS["MBC"]))
        for variant, caption in (
            ("법사위, 이용철 법무장관 후보자 인사청문경과보고서 채택",
             "이용철 법무부 장관 후보자 청문보고서, 국회 법사위에서 채택"),
            ("[속보] 법사위, 여당 주도로 이용철 법무부 후보자 청문보고서 채택",
             expected),
        ):
            with self.subTest(variant=variant):
                self.assertGreater(collector.headline_priority(variant), 0)
                self.assertEqual(collector.rewrite_headline(variant), caption)

    def test_hearing_report_rss_mbc_source_and_exclusion_guards(self):
        title = "법사위, 與 주도로 이용철 법무 후보자 청문보고서 채택"
        raw = (
            "<rss><channel><item><title>" + title + "</title>"
            "<pubDate>Tue, 24 Nov 2026 00:39:00 GMT</pubDate>"
            "<link>https://news.google.com/rss/articles/hearing-report</link>"
            "<source>MBC 뉴스</source></item></channel></rss>"
        )
        with patch.object(collector, "get_url", return_value=raw.encode("utf-8")):
            selected = collector.fetch_rss("MBC", collector.NEWS_FEEDS["MBC"], NOW, CFG)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["priority"], 90)
        self.assertEqual(selected[0]["source"], "MBC")
        self.assertEqual(selected[0]["source_title"], title)
        self.assertNotEqual(selected[0]["title"], title)
        for blocked in (
            "[단독] " + title,
            title + " 예정",
            "법사위, 조국혁신당 주도로 이용철 법무 후보자 청문보고서 채택",
            "선관위, 이용철 법무 후보자 청문보고서 채택",
        ):
            with self.subTest(blocked=blocked):
                self.assertEqual(collector.headline_priority(blocked), 0)

    def test_november_27_discipline_ruling_must_not_be_november_30_breaking(self):
        first = "최민희 중징계 처분, 당 윤리심판원 의결"
        republication = "[속보] 최민희 당원권 2년 정지 징계 처분"
        decision_at = datetime(2026, 11, 27, 8, 20, tzinfo=timezone.utc)
        now = datetime(2026, 11, 30, 9, 55, tzinfo=timezone.utc)
        self.assertEqual(
            collector.discipline_decision_signature(first),
            collector.discipline_decision_signature(republication)
        )
        self.assertTrue(collector.same_story(first, republication))
        self.assertFalse(collector.repeated_old_decision(
            republication, decision_at + collector.timedelta(minutes=40)))
        self.assertTrue(collector.repeated_old_decision(republication, now))
        self.assertFalse(collector.repeated_old_decision(
            "국회서 예산안 가결", now))
        self.assertFalse(collector.repeated_old_decision(
            "최민희, 당원권 정지 징계 재심 인용·처분 취소", now))

    def test_fresh_rss_pubdate_does_not_reset_original_discipline_event_time(self):
        # The RSS item is new; the decision was nevertheless announced on
        # Nov 27. It must be rejected on Nov 30 by KBS/MBC/JTBC/Yonhap.
        now = datetime(2026, 11, 30, 9, 55, tzinfo=timezone.utc)
        variants = (
            "[속보] 최민희 당원권 2년 정지 징계 처분",
            "민주당, 최민희 최고위원 중징계 의결",
            "與, 최민희 '당원권 2년 정지' 중징계",
        )
        from xml.sax.saxutils import escape
        for source in ("KBS", "MBC", "JTBC", "연합뉴스"):
            for title in variants:
                with self.subTest(source=source, title=title):
                    if source == "JTBC":
                        url = "https://news.jtbc.co.kr/article/NBstale"
                        feed = collector.NEWS_FEEDS["JTBC"]
                    else:
                        url = "https://news.google.com/rss/articles/stale-ethics"
                        feed = collector.NEWS_FEEDS[source]
                    raw = (
                        "<rss><channel><item><title>" + escape(title) + "</title>"
                        "<pubDate>Mon, 30 Nov 2026 09:54:00 GMT</pubDate>"
                        "<link>" + url + "</link>"
                        + ("" if source == "JTBC" else
                           "<source>" + source + " 뉴스</source>")
                        + "</item></channel></rss>"
                    )
                    with patch.object(collector, "get_url",
                                      return_value=raw.encode("utf-8")):
                        result = collector.fetch_rss(
                            source, feed, now,
                            {"headline_max_age_minutes": 90,
                             "exclude_unfavorable_dem_news": True})
                    self.assertEqual(result, [])
                    self.assertEqual(len(result.rejections), 1)
                    self.assertEqual(result.rejections[0]["reason"],
                                     "이미 발표된 과거 징계 의결")

    def test_on_november_27_initial_discipline_was_still_eligible(self):
        now = datetime(2026, 11, 27, 8, 42, tzinfo=timezone.utc)
        original = "[속보] 민주당 윤리심판원, 최민희 최고위원 중징계 의결"
        rss = (
            "<rss><channel><item><title>" + original + "</title>"
            "<pubDate>Fri, 27 Nov 2026 08:20:00 GMT</pubDate>"
            "<link>https://news.google.com/rss/articles/first-ethics</link>"
            "<source>연합뉴스</source></item></channel></rss>"
        )
        with patch.object(collector, "get_url", return_value=rss.encode("utf-8")):
            eligible = collector.fetch_rss(
                "연합뉴스", collector.NEWS_FEEDS["연합뉴스"], now,
                {"headline_max_age_minutes":90,
                 "exclude_unfavorable_dem_news":True})
        self.assertEqual(len(eligible), 1)
        self.assertEqual(eligible[0]["priority"], 92)

    def test_formal_high_profile_party_discipline_is_not_a_negative_news_ban(self):
        observed = {
            '[속보] 민주 윤리심판원 "최민희, 당 품위 훼손‥중징계 의결"':
                "최민희 중징계 처분, 당 윤리심판원 의결",
            "[속보] 민주당 윤리심판원, 최민희 최고위원 중징계 처분 의결":
                "최민희 최고위원 중징계 처분, 당 윤리심판원 의결",
            '[속보] 與 윤리심판원 "최민희 일부 발언 당 품위 훼손…중징계 의결"':
                "최민희 중징계 처분, 당 윤리심판원 의결",
            "與, 최민희 '당원권 2년 정지' 중징계 의결":
                "최민희 당원권 2년 정지 징계 의결",
        }
        for original, caption in observed.items():
            with self.subTest(original=original):
                self.assertTrue(collector.confirmed_major_party_discipline(original))
                self.assertTrue(collector.political_ok(original, block_negative=True))
                self.assertEqual(collector.headline_priority(
                    original, block_negative=True), 92)
                self.assertEqual(collector.rewrite_headline(original), caption)
                self.assertNotEqual(original, caption)

    def test_followup_without_named_party_body_retains_confirmed_ruling(self):
        title = "최민희, 중징계 의결에 즉각 \"재심 신청\"‥정청래도 \"납득 어려워\""
        self.assertTrue(collector.confirmed_major_party_discipline(title))
        self.assertEqual(collector.headline_priority(title, block_negative=True), 92)
        self.assertEqual(collector.rewrite_headline(title),
                         "최민희에 대한 중징계 처분 의결")
        self.assertEqual(collector.headline_priority(
            "최민희, 중징계 심의에 즉각 재심 검토", block_negative=True), 0)

    def test_unconfirmed_party_ethics_discussion_stays_blocked(self):
        rejected = (
            "민주당 최민희 중징계 예정",
            "민주당 윤리심판원, 최민희 중징계 검토",
            "민주당 윤리심판원, 최민희 중징계 요구",
            "민주당 윤리심판원, 최민희 중징계 가능성",
            "[단독] 민주당 윤리심판원 최민희 중징계 의결",
            "조국혁신당, 최민희 중징계 의결",
            "선관위, 최민희 중징계 의결"
        )
        for title in rejected:
            with self.subTest(title=title):
                self.assertFalse(collector.confirmed_major_party_discipline(title))
                self.assertEqual(collector.headline_priority(title), 0)

    def test_mbc_news_rss_accepts_official_ethics_decision(self):
        from urllib.parse import unquote
        self.assertIn("윤리심판원", unquote(collector.NEWS_FEEDS["MBC"]))
        self.assertTrue(any(source == "MBC" and "윤리심판원" in unquote(feed)
                            for source, feed in collector.ETHICS_FEEDS))
        title = '[속보] 민주 윤리심판원 "최민희, 당 품위 훼손‥중징계 의결"'
        raw = (
            '<rss><channel><item><title>' + title.replace('"', '&quot;') + '</title>'
            '<pubDate>Fri, 27 Nov 2026 08:20:00 GMT</pubDate>'
            '<link>https://news.google.com/rss/articles/ethics-decision</link>'
            '<source>MBC 뉴스</source></item></channel></rss>'
        )
        at = datetime(2026, 11, 27, 8, 21, tzinfo=timezone.utc)
        with patch.object(collector, "get_url", return_value=raw.encode("utf-8")):
            results = collector.fetch_rss("MBC", collector.NEWS_FEEDS["MBC"], at,
                {"headline_max_age_minutes":90, "exclude_unfavorable_dem_news":True})
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["priority"], 92)
        self.assertEqual(results[0]["title"], "최민희 중징계 처분, 당 윤리심판원 의결")
        self.assertNotEqual(results[0]["title"], results[0]["source_title"])

    def test_court_memo_verdict_explainer_is_not_new_breaking_news(self):
        from xml.sax.saxutils import escape
        title = "헌재 무력화 시도, 12월 4일 당정대 메모가 결정적 증거"
        self.assertTrue(collector.secondary_court_explainer(title))
        self.assertFalse(collector.important_politics_news(title))
        self.assertFalse(collector.political_ok(title, block_negative=False))
        self.assertEqual(collector.headline_priority(
            title, block_negative=False), 0)
        # Adding a broadcaster '[속보]' tag must not promote analysis
        # of an already announced verdict to new court action.
        self.assertEqual(collector.headline_priority(
            "[속보] " + title, block_negative=False), 0)
        # MBC 2026-11-30 19:51 KST = 10:51 UTC; use a fresh RSS sample.
        rss = (
            "<rss><channel><item><title>" + escape(title) + "</title>"
            "<pubDate>Mon, 30 Nov 2026 10:51:00 GMT</pubDate>"
            "<link>https://news.google.com/rss/articles/court-memo-analysis</link>"
            "<source>MBC 뉴스</source></item></channel></rss>"
        )
        current = datetime(2026, 11, 30, 11, 0, tzinfo=timezone.utc)
        with patch.object(collector, "get_url", return_value=rss.encode("utf-8")):
            collected = collector.fetch_rss(
                "MBC", collector.NEWS_FEEDS["MBC"], current,
                {"headline_max_age_minutes":90,"exclude_unfavorable_dem_news":True})
        self.assertEqual(collected, [])
        self.assertEqual(len(collected.rejections),1)
        self.assertEqual(collected.rejections[0]["reason"],
                         "판결 해설·후속 보도, 새 속보 아님")

    def test_actual_new_court_ruling_is_not_banned_as_explainer(self):
        titles = (
            "법원, 한덕수 전 총리 헌법재판관 미임명 징역 3년 선고",
            "헌재, 주요 탄핵심판 최종 선고",
            "재판부, 헌재 무력화 시도 인정해 징역 3년 선고",
            "특검, 관련 사건 새로운 증거 최초 공개",
            "대법원, 새 증거 최초 공개…핵심 증거와 결론",
        )
        for title in titles:
            with self.subTest(title=title):
                self.assertFalse(collector.secondary_court_explainer(title))

    def test_already_queued_court_analysis_is_removed_at_next_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            title="헌재 무력화 시도, 12월 4일 당정대 메모가 결정적 증거"
            current=datetime(2026,11,30,11,30,tzinfo=timezone.utc)
            old={
                "id":"MBC-memo-interpretation","kind":"politics",
                "title":"당정대 메모, 헌재 무력화 시도 판단 핵심 근거",
                "source_title":title,"source":"MBC",
                "published_at":collector.iso(current-collector.timedelta(minutes=25)),
                "detected_at":collector.iso(current-collector.timedelta(minutes=10)),
                "is_test":False,"caption_ready":True,
                "priority":90,"link":"https://news.google.com/rss/articles/memo-old"
            }
            (root/"payload.json").write_text(json.dumps({"items":[old]}),
                                               encoding="utf-8")
            with patch.object(collector,"CONFIG_PATH",root/"config.json"),\
                 patch.object(collector,"STORE_PATH",root/"seen.json"),\
                 patch.object(collector,"OUT_PATH",root/"payload.json"),\
                 patch.object(collector,"now_utc",return_value=current),\
                 patch.object(collector,"fetch_rss",return_value=[]):
                result=collector.run("live")
            self.assertEqual(result["items"], [],
                             "old explainer must not survive in the OBS queue")

    def test_confirmed_appeal_is_eligible_and_reworded(self):
        title = "특검, 추경호 '12·3 계엄 표결 방해' 1심 무죄에 항소"
        self.assertGreater(collector.headline_priority(title), 0)
        self.assertEqual(
            collector.rewrite_headline(title),
            "추경호 12·3 계엄 표결 방해 1심 무죄 판결…특검 항소"
        )
        rss = (
            "<rss><channel><item>"
            "<title>특검, 추경호 '12·3 계엄 표결 방해' 1심 무죄에 항소</title>"
            "<pubDate>Tue, 24 Nov 2026 00:39:00 GMT</pubDate>"
            "<link>https://news.google.com/rss/articles/appeal</link>"
            "<source>KBS 뉴스</source></item></channel></rss>"
        )
        with patch.object(collector, "get_url", return_value=rss.encode("utf-8")):
            got = collector.fetch_rss("KBS", collector.NEWS_FEEDS["KBS"], NOW, CFG)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["priority"], 80)
        self.assertEqual(got[0]["title"],
                         "추경호 12·3 계엄 표결 방해 1심 무죄 판결…특검 항소")
        self.assertNotEqual(got[0]["title"], got[0]["source_title"])

    def test_unconfirmed_appeal_does_not_become_concrete_event(self):
        for title in (
            "특검, 추경호 1심 무죄 판결 항소 검토",
            "특검, 추경호 1심 무죄 판결 항소 예정",
            "특검, 추경호 1심 무죄 판결 항소 촉구",
            "특검, 추경호 무죄 판결 비판",
        ):
            with self.subTest(title=title):
                self.assertEqual(collector.headline_priority(title), 0)

    def test_innovation_party_is_never_selected(self):
        samples = (
            "조국혁신당, 주요 법안 추진 발표",
            "[속보] 혁신당 원내대표 새 인선 발표",
            "국회 조국혁신당 의석 관련 처리 결정",
            "정부가 혁신당 공약 수용 발표",
        )
        for title in samples:
            with self.subTest(title=title):
                self.assertTrue(collector.excluded_ticker_topic(title))
                self.assertFalse(collector.political_ok(title, block_negative=True))
                self.assertEqual(collector.headline_priority(title), 0)

    def test_exclusive_badges_excluded_regardless_of_topic(self):
        exclusive = (
            "[단독] 국회, 예산안 최종 가결",
            "【단독】 이재명 대통령 신임 장관 지명",
            "(단독) 정부 주요 정책 발표",
            "［ 단독 ］ 울릉도 경계경보 발령",
            "[속보] [단독 보도] 국회 주요 법안 통과",
            "국회 주요 법안 가결 [단독]",
        )
        for title in exclusive:
            with self.subTest(title=title):
                self.assertTrue(collector.excluded_ticker_topic(title))
                self.assertFalse(collector.political_ok(title, block_negative=False))
                self.assertFalse(collector.important_politics_news(title))
                self.assertFalse(collector.confirmed_personnel_news(title))
        self.assertFalse(collector.excluded_ticker_topic(
            "[속보] 국회, 예산안 최종 가결"))
        self.assertFalse(collector.excluded_ticker_topic(
            "[속보] 단독 처리된 법안 공개"))

    def test_exclusive_tagged_warning_is_not_selected(self):
        warning = "[단독] 울릉도 경계경보 발령"
        self.assertIsNotNone(collector.confirmed_warning_caption(warning))
        # Classification alone is insufficient: exclusions apply before
        # category selection and must block the resulting warning item.
        original = (
            "<rss><channel><item><title>[단독] 울릉도 경계경보 발령</title>"
            "<pubDate>Tue, 24 Nov 2026 00:39:00 GMT</pubDate>"
            "<link>https://news.google.com/rss/articles/exclusive</link>"
            "<source>KBS 뉴스</source></item></channel></rss>"
        )
        with patch.object(collector, "get_url", return_value=original.encode("utf-8")):
            self.assertEqual(collector.fetch_rss(
                "KBS", collector.WARNING_FEEDS[0][1], NOW, CFG), [])

    def test_election_commission_topics_are_always_excluded(self):
        samples = (
            "특검 출범 후 첫 구속…나머지 선관위 직원 7명 기각",
            "[속보] 선거관리위원회 직원 구속",
            "[속보] 정부, 부정선거 의혹 수사",
            "[속보] 국회 투표 조작 문제 논의",
            "[속보] 사전투표 조작 논란",
        )
        for title in samples:
            with self.subTest(title=title):
                self.assertTrue(collector.excluded_ticker_topic(title))
                self.assertFalse(collector.political_ok(title, block_negative=True))
                self.assertFalse(collector.important_politics_news(title))
                self.assertFalse(collector.confirmed_personnel_news(title))

    def test_minor_local_personnel_not_national_breaking_news(self):
        samples = (
            "울산시, 이경식 울산경제자유구역청장 해임",
            "[속보] 부산시 부시장 경질",
            "서울시청 기획국장 임명 발표",
            "울산도시공사 사장 해임",
        )
        for title in samples:
            with self.subTest(title=title):
                self.assertTrue(collector.excluded_ticker_topic(title))
                self.assertFalse(collector.political_ok(title, block_negative=True))
                self.assertFalse(collector.confirmed_personnel_news(title))

    def test_national_events_and_local_nonpersonnel_not_blanket_blocked(self):
        for title in (
            "[속보] 국회, 예산안 가결",
            "[속보] 이재명 대통령, 신임 장관 지명",
            "[속보] 울산시, 재난 대응 계획 발표",
            "[속보] 국회, 지방선거법 개정안 통과",
        ):
            with self.subTest(title=title):
                self.assertFalse(collector.excluded_ticker_topic(title))
        self.assertTrue(collector.political_ok(
            "[속보] 국회, 예산안 가결", block_negative=True))
        self.assertTrue(collector.political_ok(
            "[속보] 이재명 대통령, 신임 장관 지명", block_negative=True))

    def test_publishers_titles_must_be_safely_reworded_or_dropped(self):
        self.assertEqual(collector.rewrite_headline(
            "[속보] 국회, 예산안 가결"), "국회서 예산안 가결")
        self.assertEqual(collector.rewrite_headline(
            "[속보] 교육부 장관 사의 표명"), "교육부 장관 사퇴 의사 밝혀")
        self.assertIsNone(collector.rewrite_headline(
            "[속보] 원형 변경이 어려운 문장"))
        self.assertIsNone(collector.rewrite_headline(
            "최민희 \"확인되지 않은 의혹\""))
        self.assertIsNone(collector.rewrite_headline(
            "[MBC 뉴스데스크 주요뉴스] 이 대통령 내각 개편 발표"))
        self.assertIsNone(collector.rewrite_headline(
            "[맞수토론] 이 대통령 개각 단행"))

    def test_verified_rss_drops_exclusions_before_editing(self):
        import xml.etree.ElementTree as ET
        items = [
            "[속보] 특검 출범 후 첫 구속…나머지 선관위 직원 7명 기각",
            "[속보] 울산시, 이경식 울산경제자유구역청장 해임",
            "[속보] 정부, 부정선거 의혹 조사 착수",
            "[속보] 국회, 주요 법안 가결",
        ]
        from xml.sax.saxutils import escape
        raw = "<rss><channel>" + "".join(
            f"<item><title>{escape(t)}</title>"
            "<pubDate>Tue, 24 Nov 2026 00:39:00 GMT</pubDate>"
            f"<link>https://news.google.com/rss/articles/{i}</link>"
            "<source>KBS 뉴스</source></item>"
            for i, t in enumerate(items)
        ) + "</channel></rss>"
        ET.fromstring(raw)
        with patch.object(collector, "get_url", return_value=raw.encode("utf-8")):
            selected = collector.fetch_rss(
                "KBS", collector.NEWS_FEEDS["KBS"], NOW, CFG)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["title"], "국회서 주요 법안 가결")
        self.assertEqual(selected[0]["source"], "KBS")

    def test_warning_and_missile_policy_unchanged(self):
        self.assertEqual(
            collector.confirmed_warning_caption("울릉도 경계경보 해제"),
            "울릉도 경계경보 해제")
        self.assertFalse(collector.political_ok(
            "[속보] 북한 미사일 발사", block_negative=True))


if __name__ == "__main__":
    unittest.main()
