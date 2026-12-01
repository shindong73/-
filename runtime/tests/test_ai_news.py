import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ai_news import review_candidates, LIMIT_MICRO_USD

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
