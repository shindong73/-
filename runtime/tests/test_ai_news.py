import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ai_news import review_candidates, LIMIT_MICRO_USD
from collector import excluded_automatic_politics, restyle_active_captions

class TestAIReview(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,1,tzinfo=timezone.utc)
        self.article={"id":"a","kind":"politics","title":"원래 제목","source_title":"정부가 새로운 국가 정책을 발표",
                      "published_at":self.now.isoformat(),"source":"KBS"}
    def reply(self,payload,key):
        return {"status":"completed","usage":{"input_tokens":500,"output_tokens":50},
                "output":[{"type":"message","content":[{"type":"output_text","text":json.dumps(
                    {"decisions":[{"id":"a","selected":True,"caption":"정부, 새 국가 정책 공개",
                     "priority":90,"reason":"새 정책 발표"}]})}]}]}
    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_accept_and_cost(self):
        state={}
        result, rejects, status=review_candidates([self.article],[],{},state,self.now,self.reply)
        self.assertEqual(status,"ok")
        self.assertEqual(result[0]["review_engine"],"openai-v1")
        self.assertEqual(rejects,[])
        self.assertGreater(state["ai_budget_v1"]["reserved_micro_usd"],0)

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_model_output_uses_ticker_style(self):
        for model_caption, expected in (
                ("정부, 새 대책을 발표했습니다.", "정부, 새 대책을 발표"),
                ("정부, 새 대책 공개 예정입니다.", "정부, 새 대책 공개 예정"),
                ("정부, 새 대책 검토 중", "정부, 새 대책 검토 중"),
                ("정부가 새 대책을 내놨습니다.", None),
                ("상황 전해드립니다. 정부, 새 대책 공개", None),
                ("정부가 새로운 국가 정책을 발표했습니다.", None)):
            with self.subTest(model_caption=model_caption):
                def reply(payload, key):
                    self.assertIn("속보 자막 말투", payload["instructions"])
                    response = self.reply(payload, key)
                    output = response["output"][0]["content"][0]
                    decisions = json.loads(output["text"])
                    decisions["decisions"][0]["caption"] = model_caption
                    output["text"] = json.dumps(decisions)
                    return response

                items, _, status = review_candidates([self.article], [], {}, {}, self.now, reply)
                self.assertEqual(status, "ok")
                self.assertEqual([x["title"] for x in items], [expected] if expected else [])

    def test_active_restyle_preserves_manual_and_only_updates_ai_text(self):
        active = {"id":"a", "review_engine":"openai-v1", "title":"소방 당국, 공장 화재 진화 중입니다.",
                  "published_at":self.now.isoformat(), "source_title":"공장에 불…소방 당국이 불길 잡는 중"}
        manual = {"id":"b", "is_manual":True, "title":"수동 송출 문구입니다."}
        unsafe = {**active, "id":"c", "title":"화재 소식을 전해 드립니다."}
        result = restyle_active_captions([active, manual, unsafe])
        self.assertEqual(result, [{**active, "title":"소방 당국, 공장 화재 진화 중"}, manual])
        self.assertTrue(active["title"].endswith("입니다."))

    def test_editorial_exceptions_require_confirmed_source_evidence(self):
        blocked = (
            "이재명 대통령 국정 지지율 급락", "진보 진영 후보 선거 패배", "민주당 공천 특혜 의혹 수사 착수",
            "반명계 인사, 이재명 대통령 강하게 비판", "최민희 당원권 정지 확정 요구", "친명계 의원 기소", "친이재명 인사 구속", "진보 인사 비리 의혹",
            "최민희 당원권 정지 미확정",
        )
        allowed = (
            "민주당 반명계 인사에 대한 징계 최종 확정", "최민희 당원권 6개월 정지 확정",
            "이재명 대통령, 공장 화재 대응 지시", "대통령실, 외곽 마을 대피령 발령",
        )
        for original, should_block in [(x, True) for x in blocked] + [(x, False) for x in allowed]:
            with self.subTest(original=original):
                # A neutral rewrite does not hide an excluded source story.
                item = {"kind":"politics", "source_title":original, "title":"국회, 현안 관련 공식 발표"}
                self.assertEqual(excluded_automatic_politics(item), should_block)
                self.assertEqual(restyle_active_captions([item]), [] if should_block else [item])
        manual = {"kind":"politics", "is_manual":True, "title":blocked[0]}
        warning = {"kind":"warning", "title":"경계경보 발령"}
        self.assertEqual(restyle_active_captions([manual, warning]), [manual, warning])

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_ai_instruction_includes_the_operator_exceptions(self):
        def reply(payload, key):
            for wording in ("진보 정치권에 불리한", "반명 인사", "최민희 당원권 정지 확정"):
                self.assertIn(wording, payload["instructions"])
            return self.reply(payload, key)
        self.assertEqual(review_candidates([self.article], [], {}, {}, self.now, reply)[2], "ok")
    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_no_duplicate_call(self):
        result,_,status=review_candidates([self.article],[],{"a":"seen"},{},self.now,
                                         lambda *_:self.fail("called model"))
        self.assertEqual(status,"idle")
        self.assertEqual(result,[])
    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_budget_and_failure(self):
        state={"ai_budget_v1":{"month":"2026-12","reserved_micro_usd":LIMIT_MICRO_USD}}
        self.assertEqual(review_candidates([self.article],[],{},state,self.now,
                         lambda *_:self.fail("called model"))[2],"monthly_budget_reached")
        state={}
        def fail(*args): raise OSError("network")
        seen={}
        self.assertEqual(review_candidates([self.article],[],seen,state,self.now,fail)[2],"request_failed")
        self.assertEqual(seen,{})
        self.assertEqual(review_candidates([self.article],[],seen,state,self.now,fail)[2],"backoff")

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_rejected_article_not_retried(self):
        def reply(payload,key):
            r=self.reply(payload,key)
            r["output"][0]["content"][0]["text"]=json.dumps({"decisions":[
                {"id":"a","selected":False,"caption":"","priority":0,"reason":"후속 해설"}]})
            return r
        seen={}
        state={}
        result,rejections,status=review_candidates([self.article],[],seen,state,self.now,reply)
        self.assertEqual(status,"ok")
        self.assertEqual(result,[])
        self.assertEqual(rejections[0]["reason"],"후속 해설")
        self.assertIn("a",seen)
        self.assertEqual(review_candidates([self.article],[],seen,state,self.now,
                         lambda *_:self.fail("called model"))[2],"idle")

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_invalid_response_fails_closed(self):
        result,rejections,status=review_candidates([self.article],[],{}, {},self.now,
            lambda *_:{"status":"incomplete","usage":{"input_tokens":500,"output_tokens":100}})
        self.assertEqual(status,"request_failed")
        self.assertEqual(result,[])

    @patch.dict(os.environ,{"OPENAI_API_KEY":""})
    def test_missing_key_fails_closed(self):
        self.assertEqual(review_candidates([self.article],[],{}, {},self.now,
                         lambda *_:self.fail("called model"))[2],"missing_key")

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_disaster_classification_and_expiry(self):
        def reply(payload,key):
            r=self.reply(payload,key)
            r["output"][0]["content"][0]["text"]=json.dumps({"decisions":[
                {"id":"a","selected":True,"caption":"가상 공장 화재, 소방 대응 중","priority":110,"reason":"긴급 재난"}]})
            return r
        from datetime import timedelta
        article={**self.article,"source_title":"가상 공장 대형 화재로 소방 대응","disaster_discovery":True}
        result,_,status=review_candidates([article],[],{}, {},self.now,reply)
        self.assertEqual(status,"ok")
        self.assertEqual(result[0]["kind"],"disaster")
        self.assertEqual(result[0]["priority"],110)
        stale={**article,"published_at":(self.now-timedelta(minutes=31)).isoformat()}
        result,_,status=review_candidates([stale],[],{}, {},self.now,reply)
        self.assertEqual(result,[])

    @patch("live_gate.is_live",return_value=False)
    @patch("ai_news.urlopen")
    def test_real_model_request_blocked_offline(self, network, live):
        from ai_news import call_model
        with self.assertRaises(RuntimeError):
            call_model({},"test")
        network.assert_not_called()

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_reservation_is_required_before_request_when_persistence_is_configured(self):
        state = {}
        def unavailable(saved):
            self.assertGreater(saved["ai_budget_v1"]["reserved_micro_usd"], 0)
            raise OSError("push failed")
        with self.assertRaisesRegex(OSError, "push failed"):
            review_candidates([self.article], [], {}, state, self.now,
                lambda *_: self.fail("API called before persistence"), persist_reservation=unavailable)

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_model_cannot_copy_headline_or_add_casualty_numbers_or_orders(self):
        article = {**self.article, "source_title":"【속보】 가상 공장에 큰불로 소방 당국 진화 중"}
        for caption in ("가상 공장에 큰불로, 소방 당국 진화 중", "가상 공장 화재로 5명 사망",
                        "가상 공장 화재로 수십 명이 다쳐", "가상 공장 화재로 대피령 발령"):
            with self.subTest(caption=caption):
                def reply(payload, key):
                    response = self.reply(payload, key)
                    response["output"][0]["content"][0]["text"] = json.dumps({"decisions":[
                        {"id":"a", "selected":True, "caption":caption, "priority":110, "reason":"긴급"}]})
                    return response
                result, rejections, _ = review_candidates([article], [], {}, {}, self.now, reply)
                self.assertEqual(result, [])
                self.assertEqual(len(rejections), 1)

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_routine_road_crash_rejected_at_all_priorities(self):
        article = {**self.article, "source_title":"영동고속도로 역주행 사고로 2명 사망",
                   "disaster_discovery":True}
        for priority in (80,90,95,110):
            with self.subTest(priority=priority):
                def reply(payload, key):
                    response = self.reply(payload, key)
                    response["output"][0]["content"][0]["text"] = json.dumps({"decisions":[
                        {"id":"a","selected":True,"caption":"영동고속도로 역주행으로 2명 사망",
                         "priority":priority,"reason":"긴급"}]})
                    return response
                result, rejects, status = review_candidates([article], [], {}, {}, self.now,
                    lambda *_: self.fail("fatal crash must be blocked before API"))
                self.assertEqual(status,"idle")
                self.assertEqual(result,[])
                self.assertIn("국가적 재난 기준", rejects[0]["reason"])
                nonfatal = {**article, "source_title":"영동고속도로 역주행 사고로 차량 파손"}
                result, rejects, status = review_candidates([nonfatal], [], {}, {}, self.now, reply)
                self.assertEqual(status,"ok")
                self.assertEqual(result,[])
                self.assertTrue(rejects)

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_near_verbatim_titles_are_rejected(self):
        article = {**self.article, "source_title":"국회가 내년도 국가 예산안을 본회의에서 최종 가결"}
        for caption, accepted in (
                ("국회, 내년도 국가 예산안을 본회의에서 최종 가결", False),
                ("국회가 내년도 국가 예산안을 본회의에서 최종 통과", False),
                ("내년도 국가 예산안, 국회 본회의 통과", True)):
            with self.subTest(caption=caption):
                def reply(payload,key):
                    self.assertIn("독립적인 방송 자막", payload["instructions"])
                    response = self.reply(payload,key)
                    response["output"][0]["content"][0]["text"] = json.dumps({"decisions":[
                        {"id":"a","selected":True,"caption":caption,"priority":95,"reason":"확정"}]})
                    return response
                items, rejected, status = review_candidates([article],[],{}, {},self.now,reply)
                self.assertEqual(status,"ok")
                self.assertEqual(bool(items),accepted)
                if not accepted:
                    self.assertIn("유사", rejected[0]["reason"])
        queued = {**article, "review_engine":"openai-v1",
                  "title":"국회, 내년도 국가 예산안을 본회의에서 최종 가결"}
        self.assertEqual(restyle_active_captions([queued]), [])

    def test_road_emergency_threshold(self):
        from ai_news import routine_road_incident
        self.assertTrue(routine_road_incident("고속도로 추돌 사고로 2명 사망"))
        self.assertFalse(routine_road_incident("고속도로 연쇄 추돌로 12명 사망"))
        self.assertFalse(routine_road_incident("터널 사고로 주민 긴급 대피령 발령"))
        self.assertFalse(routine_road_incident("정부, 새 교통 정책 발표"))


    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_light_broadcast_tragedies_blocked_before_api(self):
        for title in ("원로 정치인 별세", "배우, 극단적 선택 시도", "화재로 주민 숨져",
                      "대형 참사 관련 유가족 기자회견", "아동 학대 혐의",
                      "국가재난사태 선포…주민 사망", "실종자 수색 착수", "유명인 암 투병"):
            with self.subTest(title=title):
                item={**self.article,"source_title":title}
                seen={}
                result,rejected,status=review_candidates([item],[],seen,{},self.now,
                    lambda *_:self.fail("tragedy must not consume API"))
                self.assertEqual(status,"idle")
                self.assertEqual(result,[])
                self.assertIn("방송 분위기 부적합",rejected[0]["reason"])
                self.assertIn(item["id"],seen)
                self.assertEqual(restyle_active_captions([{**item,"review_engine":"openai-v1"}]),[])

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_light_broadcast_checks_model_output_and_keeps_safety_alerts(self):
        def reply(payload,key):
            self.assertIn("최우선 편집 제한",payload["instructions"])
            response=self.reply(payload,key)
            response["output"][0]["content"][0]["text"]=json.dumps({"decisions":[
                {"id":"a","selected":True,"caption":"소방 당국, 주민 긴급 대피령 발령","priority":110,"reason":"안전"}]})
            return response
        item={**self.article,"source_title":"산불 확산에 당국, 인근 주민에게 대피령 발령"}
        result,_,status=review_candidates([item],[],{}, {},self.now,reply)
        self.assertEqual(status,"ok")
        self.assertEqual(result[0]["kind"],"disaster")
        def bad(payload,key):
            response=self.reply(payload,key)
            response["output"][0]["content"][0]["text"]=json.dumps({"decisions":[
                {"id":"a","selected":True,"caption":"국무위원 별세 소식 발표","priority":95,"reason":"속보"}]})
            return response
        self.assertEqual(review_candidates([self.article],[],{}, {},self.now,bad)[0],[])

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_known_old_yoon_verdict_never_republished(self):
        from ai_news import stale_event_title
        now=datetime.fromisoformat("2026-12-04T09:53:00+00:00")
        for title in ("윤석열 평양 무인기 항소심 징역 23년 감형",
                      "尹 2심 7년 감경…징역 23년",
                      "윤 전 대통령 일반이적 2심 형량 감경 이유"):
            item={**self.article,"source_title":title,"published_at":now.isoformat()}
            result,rejected,status=review_candidates([item],[],{}, {},now,
                lambda *_:self.fail("old event must not consume API"))
            self.assertEqual((result,status),([],"idle"))
            self.assertIn("최초 보도",rejected[0]["reason"])
            self.assertEqual(restyle_active_captions([{**item,"review_engine":"openai-v1"}],current=now),[])
        self.assertFalse(stale_event_title("윤석열 평양 무인기 항소심 징역 23년 감형",
                         datetime.fromisoformat("2026-12-04T06:55:00+00:00")))
        self.assertFalse(stale_event_title("윤석열 무인기 항소심 판결에 상고 제기",now))

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_fresh_article_timestamp_does_not_reset_old_event(self):
        from datetime import timedelta
        old={"title":self.article["source_title"],"published_at":(self.now-timedelta(hours=2)).isoformat()}
        result,rejects,status=review_candidates([self.article],[],{}, {},self.now,
             lambda *_:self.fail("already reported event must not call API"),earlier_reports=[old])
        self.assertEqual((result,status),([],"idle"))
        self.assertIn("최초 보도",rejects[0]["reason"])
        def reply(payload,key):
            self.assertIn("최우선 최신성",payload["instructions"])
            self.assertTrue(json.loads(payload["input"])["earlier_reports"])
            return self.reply(payload,key)
        related={**old,"title":"정부의 이전 국가 정책 대책 발표"}
        self.assertEqual(review_candidates([self.article],[],{}, {},self.now,reply,earlier_reports=[related])[2],"ok")

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_budget_settles_only_confirmed_usage_and_keeps_legacy_reserve(self):
        legacy=1000000
        state={"ai_budget_v1":{"month":"2026-12","reserved_micro_usd":legacy,
            "actual_micro_usd":10000,"requests":100,"input_tokens":500,"output_tokens":50}}
        saved=[]
        def reply(payload,key):
            self.assertGreater(saved[-1],legacy)
            return self.reply(payload,key)
        _,_,status=review_candidates([self.article],[],{},state,self.now,reply,
            persist_reservation=lambda s:saved.append(s["ai_budget_v1"]["reserved_micro_usd"]))
        b=state["ai_budget_v1"]
        self.assertEqual(status,"ok")
        self.assertEqual(b["reserved_micro_usd"],legacy+75)
        self.assertEqual(b["actual_micro_usd"],10075)
        self.assertEqual(b["settled_requests"],1)
        self.assertEqual(b["released_micro_usd"],saved[0]-legacy-75)
        for usage in (None,{},{"input_tokens":0,"output_tokens":0},
                      {"input_tokens":-10,"output_tokens":50}):
            state={}; saved=[]
            def no_usage(payload,key):
                r=self.reply(payload,key);r["usage"]=usage;return r
            _,_,status=review_candidates([self.article],[],{},state,self.now,no_usage,
                persist_reservation=lambda s:saved.append(s["ai_budget_v1"]["reserved_micro_usd"]))
            self.assertEqual(status,"ok")
            self.assertEqual(state["ai_budget_v1"]["reserved_micro_usd"],saved[0])
            self.assertEqual(state["ai_budget_v1"]["actual_micro_usd"],0)

    @patch.dict(os.environ,{"OPENAI_API_KEY":"test"})
    def test_unusable_response_with_usage_still_settles_without_approving(self):
        state={}
        result,_,status=review_candidates([self.article],[],{},state,self.now,
            lambda *_:{"status":"incomplete","usage":{"input_tokens":500,"output_tokens":100}})
        self.assertEqual((result,status),([],"request_failed"))
        self.assertEqual(state["ai_budget_v1"]["reserved_micro_usd"],100)
        self.assertEqual(state["ai_budget_v1"]["actual_micro_usd"],100)
