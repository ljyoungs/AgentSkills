"""Bounded read-only public adapters. No automatic redistribution or full-text paywall.
Provider credentials/approval are operator supplied. Source text is used as a
draft review excerpt; only the approved editorial preview should be published.
"""
from datetime import datetime, timezone
from urllib.parse import urlsplit
import os
import re
import time

import httpx
from backend.quality import assess

V2EX_NODES=("sidehustle","create")
REDDIT_COMMUNITIES=("SideHustle","SideProject","EntrepreneurRideAlong","smallbusiness","SaaS")

def timestamp(value):
    if isinstance(value,(int,float)):
        return int(value)
    try:
        return int(datetime.fromisoformat(str(value).replace("Z","+00:00")).timestamp())
    except (ValueError,OverflowError):
        return 0

def plain(value,cap=10000):
    from html import unescape
    return " ".join(unescape(re.sub(r"<[^>]*>"," ",str(value or ""))).split())[:cap]

def fetch_extended(rule,client=None,now=None):
    now=int(time.time()) if now is None else now
    cutoff=now-86400*rule.days
    owns=client is None
    c=client or httpx.Client(timeout=httpx.Timeout(12,connect=5),follow_redirects=False,trust_env=False,headers={"User-Agent":"SideHustleRadar/0.5 (operator research)"})
    rows={}
    fetched=0
    failures=0
    def get(url,**kwargs):
        nonlocal failures
        try:
            response=c.get(url,**kwargs)
            response.raise_for_status()
            payload=response.json()
            if not isinstance(payload,dict):
                raise ValueError("Unexpected response")
            return payload
        except (httpx.HTTPError,ValueError,TypeError):
            failures+=1
            return {}
    def offer(external_id,title,body,url,created,metadata=None):
        nonlocal fetched
        fetched+=1
        ts=timestamp(created)
        if not ts or ts<cutoff or ts>now+600:
            return
        title=plain(title,300);body=plain(body)
        q=assess(title,body,rule.provider,rule.keywords,rule.exclude)
        if not q["accepted"]:
            return
        # Excerpt is a private review candidate, not an independently written tutorial.
        # Avoid inventing business details if only a title was returned.
        snippet=body[:180]
        summary=("来源摘录（待审核）："+snippet+"…" if len(body)>180 else "来源摘录（待审核）："+snippet) if snippet else "仅有公开标题；请查阅来源并整理真实项目简介。"
        rows[external_id]={"external_id":external_id,"title":title,"summary":summary,
                           "source_url":url,"category":q["category"],"kind":q["kind"],
                           "tags":[rule.provider,*q["reasons"],"未独立核实"],
                           "published_at":ts,"meta":{**(metadata or {}),"relevance":q["relevance"],
                                                   "review_priority":q["review_priority"],"review_hint":q["review_hint"],
                                                   "reasons":q["reasons"],"evidence":q["evidence"]}}
    try:
        if rule.provider=="hn_search":
            for term in rule.keywords:
                for page in range(2):
                    d=get("https://hn.algolia.com/api/v1/search",params={"query":term,"tags":"(story,comment)",
                              "numericFilters":"created_at_i>="+str(cutoff),"hitsPerPage":50,"page":page})
                    if not d:
                        break
                    for h in d.get("hits",[]):
                        uid=str(h.get("objectID",""))
                        if not uid.isdigit():
                            continue
                        body=h.get("comment_text") or h.get("story_text") or ""
                        title=h.get("title") or h.get("story_title") or ""
                        # A comment is a separate candidate, not the same generic thread title.
                        if h.get("comment_text"):
                            title=plain(body,125) or title
                        offer("hn:"+uid,title,body,"https://news.ycombinator.com/item?id="+uid,h.get("created_at_i"),
                              {"points":h.get("points"),"comments":h.get("num_comments"),"parent_story":h.get("story_id")})
                    if page+1>=int(d.get("nbPages") or 0):
                        break
        elif rule.provider=="v2ex":
            # The official public JSON Feed is sufficient without a personal token.
            # Optional PAT enables bounded node history and a wider source mix.
            d=get("https://www.v2ex.com/feed/sidehustle.json")
            for h in d.get("items",[]):
                match=re.fullmatch(r"https://(?:www\.)?v2ex\.com/t/(\d+)",str(h.get("url","")))
                if match:
                    uid=match.group(1)
                    offer("v2ex:"+uid,h.get("title"),h.get("content_text") or h.get("content_html"),
                          "https://www.v2ex.com/t/"+uid,h.get("date_published"),{"node":"sidehustle","via":"json_feed"})
            token=os.environ.get("RADAR_V2EX_TOKEN")
            if token:
                for node in V2EX_NODES:
                    for page in (1,2):
                        d=get("https://www.v2ex.com/api/v2/nodes/"+node+"/topics",
                              headers={"Authorization":"Bearer "+token},params={"p":page})
                        if not d:
                            break
                        if d.get("success") is False:
                            failures+=1;break
                        items=d.get("result") or []
                        if not isinstance(items,list):
                            failures+=1;break
                        for h in items:
                            uid=str(h.get("id",""))
                            if uid.isdigit():
                                offer("v2ex:"+uid,h.get("title"),h.get("content") or h.get("content_rendered"),
                                      "https://www.v2ex.com/t/"+uid,h.get("created"),{"node":node,"replies":h.get("replies"),"via":"api_v2"})
                        if not items:
                            break
        elif rule.provider=="reddit":
            token=os.environ.get("RADAR_REDDIT_ACCESS_TOKEN")
            if not token or os.environ.get("RADAR_REDDIT_APPROVED")!="1":
                raise RuntimeError("Reddit permission/token missing")
            for community in REDDIT_COMMUNITIES:
                # One bounded request per community. No unofficial anonymous scraping.
                query=" OR ".join('"'+x.replace('"'," ")+'"' for x in rule.keywords)
                d=get("https://oauth.reddit.com/r/"+community+"/search",
                      headers={"Authorization":"Bearer "+token},
                      params={"q":query,"restrict_sr":"true","sort":"relevance","t":"week" if rule.days<=7 else "month" if rule.days<=30 else "year","limit":50,"type":"link"})
                for entry in d.get("data",{}).get("children",[]):
                    h=entry.get("data",{})
                    uid=str(h.get("id",""));path=str(h.get("permalink",""))
                    if h.get("over_18") or h.get("removed_by_category") or not re.fullmatch(r"[a-z0-9]+",uid) or not path.startswith("/r/"):
                        continue
                    if not re.fullmatch(r"/r/[A-Za-z0-9_]+/comments/[a-z0-9]+/[A-Za-z0-9_-]*/?",path):
                        continue
                    offer("reddit:"+uid,h.get("title"),h.get("selftext"),"https://www.reddit.com"+path,h.get("created_utc"),
                          {"community":community,"points":h.get("score"),"comments":h.get("num_comments")})
        elif rule.provider=="x":
            token=os.environ.get("RADAR_X_BEARER_TOKEN")
            if not token or os.environ.get("RADAR_X_APPROVED")!="1":
                raise RuntimeError("X permission/token missing")
            if rule.days>7:
                raise ValueError("X recent search only supports seven days")
            for term in rule.keywords:
                literal=term.replace('"'," ").replace(":"," ")
                d=get("https://api.x.com/2/tweets/search/recent",headers={"Authorization":"Bearer "+token},
                      params={"query":'"'+literal+'" -is:retweet -is:reply',"max_results":50,
                              "tweet.fields":"created_at,public_metrics"})
                if d.get("errors"):
                    failures+=1
                for h in d.get("data") or []:
                    uid=str(h.get("id",""))
                    if uid.isdigit():
                        text=h.get("text") or ""
                        offer("x:"+uid,plain(text,125),text,"https://x.com/i/web/status/"+uid,h.get("created_at"),
                              {"public_metrics":h.get("public_metrics",{})})
        else:
            raise ValueError("Unsupported public source")
        ordered=sorted(rows.values(),key=lambda x:(x["meta"]["review_priority"],x["meta"]["relevance"],x["published_at"]),reverse=True)
        return ordered[:rule.limit],fetched,failures
    finally:
        if owns:
            c.close()
