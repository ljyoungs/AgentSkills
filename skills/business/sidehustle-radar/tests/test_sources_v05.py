"""Pure quality and provider regression tests, no database or real network."""
import os
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from backend.quality import assess
from backend.public_sources import fetch_extended

class QualityTest(unittest.TestCase):
    def test_quality(self):
        cases=[
            ("generic AI library","A library for local language models and developer tools","github",False),
            ("micro SaaS subscription service","paying customers and bootstrapped operation","github",True),
            ("独立开发副业复盘","有付费客户但成本远超收入","v2ex",True),
            ("副业变现复盘","保证赚钱加群领资料","v2ex",False),
            ("自助洗车店","开店收入及日常运营成本复盘","v2ex",True),
            ("My side project","I built a SaaS with paying customers and high API cost","hn_search",True),
            ("Python array performance","Optimizing arrays and compiler","hn_search",False),
            ("Small business problem","I would pay for a tool to automate billing","reddit",True),
        ]
        for title,body,provider,expected in cases:
            with self.subTest(title=title):
                self.assertEqual(assess(title,body,provider)["accepted"],expected)

class ExtendedProvidersTest(unittest.TestCase):
    def setUp(self):
        self.now=int(time.time())
        self.date=datetime.fromtimestamp(self.now,timezone.utc).isoformat()

    def rule(self,provider,terms,days=90):
        return SimpleNamespace(provider=provider,keywords=terms,exclude=[],days=days,limit=50)

    def call(self,provider,terms,payload,env=None,days=90):
        with patch.dict(os.environ,env or {},clear=True),httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,json=payload))) as c:
            return fetch_extended(self.rule(provider,terms,days),c,self.now)

    def test_v2ex(self):
        payload={"items":[{"url":"https://www.v2ex.com/t/1","title":"副业洗车店经营复盘","content_html":"<p>开店成本、收入和日常维护</p>","date_published":self.date},{"url":"https://www.v2ex.com/t/2","title":"普通 AI 项目","content_text":"技术库","date_published":self.date},{"url":"https://bad.example/t/3","title":"副业收入","content_text":"经营成本复盘","date_published":self.date}]}
        rows,n,f=self.call("v2ex",["副业","收入"],payload)
        self.assertEqual((len(rows),n,f),(1,2,0))
        self.assertEqual(rows[0]["external_id"],"v2ex:1")
        self.assertEqual(rows[0]["category"],"本地与实体服务")

    def test_hn_comments(self):
        payload={"nbPages":1,"hits":[{"objectID":"11","story_title":"Ask HN","comment_text":"I built a side project with paying customers and API costs","created_at_i":self.now},{"objectID":"12","title":"Generic compiler optimization","created_at_i":self.now}]}
        rows,n,f=self.call("hn_search",["side project"],payload)
        self.assertEqual((len(rows),n,f),(1,2,0))
        self.assertEqual(rows[0]["external_id"],"hn:11")

    def test_reddit(self):
        payload={"data":{"children":[{"data":{"id":"abc","title":"My side hustle revenue","selftext":"I started a small business with high costs","permalink":"/r/SideHustle/comments/abc/my_post/","created_utc":self.now}},{"data":{"id":"def","title":"side hustle revenue","selftext":"I started a small business","permalink":"/r/SideHustle/comments/def/my_post/","created_utc":self.now,"over_18":True}}]}}
        rows,n,f=self.call("reddit",["side hustle"],payload,{"RADAR_REDDIT_ACCESS_TOKEN":"test","RADAR_REDDIT_APPROVED":"1"})
        self.assertEqual((len(rows),f),(1,0))
        self.assertEqual(rows[0]["external_id"],"reddit:abc")

    def test_x(self):
        payload={"data":[{"id":"123","text":"I built a side hustle with paying customers and operating costs","created_at":self.date}]}
        rows,n,f=self.call("x",["side hustle"],payload,{"RADAR_X_BEARER_TOKEN":"test","RADAR_X_APPROVED":"1"},7)
        self.assertEqual((len(rows),f),(1,0))
        self.assertEqual(rows[0]["external_id"],"x:123")

    def test_missing_approval(self):
        for provider in ("reddit","x"):
            with self.subTest(provider=provider), self.assertRaises(RuntimeError):
                self.call(provider,["side hustle"],{},days=7)

    def test_rate_limit(self):
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(429))) as c:
            self.assertEqual(fetch_extended(self.rule("hn_search",["side project"]),c,self.now),([],0,1))

if __name__=="__main__":
    unittest.main()
