import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from radar import api_base
from radar_ops import parse_feed, enrich

class ToolTest(unittest.TestCase):
    def test_urls(self):
        self.assertEqual(api_base('http://127.0.0.1:8000/'), 'http://127.0.0.1:8000')
        for url in ('http://example.com','https://u:p@example.com','https://example.com?a=1'):
            with self.assertRaises(ValueError):
                api_base(url)
    def test_feed(self):
        raw = b'<rss><channel><item><title>Test project</title><guid>1</guid><description>&lt;p&gt;Example&lt;/p&gt;</description></item></channel></rss>'
        result = parse_feed(raw, 1)
        self.assertEqual(result[0]['summary'],'Example')
        self.assertEqual(result[0]['published_at'],0)
        self.assertEqual(result[0]['content'],'')
    def test_ai_mock(self):
        def mock(request):
            self.assertNotIn(b'PRIVATE',request.content)
            return httpx.Response(200,json={'choices':[{'message':{'content':'{"summary":"summary","category":"AI","tags":["AI"]}'}}]})
        with patch.dict(os.environ,{'RADAR_LLM_MODEL':'synthetic'}), httpx.Client(base_url='https://example.com/v1',transport=httpx.MockTransport(mock)) as client:
            result=enrich({'title':'test','summary':'example','content':'PRIVATE'}, client)
        self.assertEqual(result['content'],'PRIVATE')
        self.assertEqual(result['category'],'AI')

if __name__ == '__main__':
    unittest.main()
