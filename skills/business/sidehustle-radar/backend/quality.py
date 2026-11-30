"""Deterministic business-relevance screen. Not a revenue or truth score."""
import re
from html import unescape

GROUPS = {
    "商业变现": ("收入","营收","利润","佣金","订阅","付费","成交","收费","回本","收益","变现","订单","销售","revenue","profit","mrr","arr","paying customer","subscription","commission","sales","monetiz","paid user","first customer","first sale","grossed","sold"),
    "经营复盘": ("复盘","踩坑","亏损","成本","试错","失败","做了","尝试","运营","获客","转化","客单价","流量","开店","postmortem","failed","failure","cost","churn","customer acquisition","conversion","bootstrapped","launched","i built","i run","i started","i sold","case study","experiment"),
    "副业方向": ("副业","兼职","独立开发","小生意","创业","出海","电商","自媒体","摆摊","手工","回收","洗车","众包","短剧","数字产品","side hustle","side project","indie hacker","micro saas","micro-saas","freelanc","small business","digital product","creator economy","bootstrapp","affiliate","etsy","shopify"),
    "需求机会": ("客户需求","痛点","有人需要","市场需求","征集","开放申请","创作者计划","激励计划","looking for a tool","wish there was","would pay","customer demand","affiliate program","creator program","grant program","market need"),
}
PROMO=("加微信领取","免费领取全套","稳赚不赔","保证赚钱","躺赚","无脑赚钱","日入过万","稳赚","加群领资料","get rich quick","guaranteed income","guaranteed profits","dm me for the course","buy my course","referral code","giveaway","airdrop")
CATEGORIES=(
 ("内容创作",("自媒体","视频号","短剧","小红书","短视频","b站","youtube","newsletter","creator","podcast","content creation")),
 ("电商与数字商品",("电商","跨境","店铺","淘宝","闲鱼","shopify","etsy","ecommerce","e-commerce","digital product","print on demand","digital download")),
 ("本地与实体服务",("摆摊","洗车","回收","外卖","众包","跑腿","二手车","实体","handmade","local service","delivery","furniture","retail")),
 ("知识与技能服务",("咨询","培训","接单","自由职业","稿费","教学","freelanc","consulting","tutor","contract work","coaching","certification")),
 ("AI副业",("人工智能","ai工具","ai 工具","ai应用","ai 应用","agent","llm","chatgpt","ai-powered","ai saas","vibe coding")),
 ("软件开发",("独立开发","软件","插件","工具站","saas","app","software","extension","developer","open source")),
)
def normalize(value):
    return " ".join(unescape(re.sub(r"<[^>]*>"," ",str(value or ""))).split()).casefold()

def includes(text,term):
    if term.isascii() and term.isalpha() and len(term)<=4:
        return bool(re.search(r"(?<![a-z0-9])"+re.escape(term)+r"(?![a-z0-9])",text))
    return term in text

def assess(title,body="",provider="",keywords=(),exclude=()):
    text=normalize(str(title or "")+" "+str(body or ""))
    hits={key:[t for t in values if includes(text,t)] for key,values in GROUPS.items()}
    reasons=[k for k,v in hits.items() if v]
    rejected=next((t for t in (*PROMO,*[str(x).casefold() for x in exclude]) if t and includes(text,t)),None)
    money=bool(hits["商业变现"]);ops=bool(hits["经营复盘"])
    side=bool(hits["副业方向"]);demand=bool(hits["需求机会"])
    relevance=(3 if money else 0)+(3 if ops else 0)+(2 if side else 0)+(2 if demand else 0)
    # A repository alone, a generic launch, or a single keyword is not a business case.
    accepted=not rejected and ((money and (ops or side or demand)) or (ops and side) or (demand and (side or ops or money)))
    if provider=="github":
        accepted=not rejected and money and (ops or side or demand)
    if provider not in ("github","hackernews","hn_search") and keywords:
        accepted=accepted and any(includes(text,str(x).casefold()) for x in keywords)
    if not title or len(text)<18:
        accepted=False
    category=next((name for name,terms in CATEGORIES if any(includes(text,t) for t in terms)),"商业认知")
    kind="case" if ops and (money or side) and provider!="github" else "signal"
    evidence="作者自述或讨论，未独立核实" if kind=="case" or money else "机会线索，尚待核实"
    return {"accepted":bool(accepted),"relevance":relevance,"reasons":reasons,
            "rejected_reason":("排除词："+rejected) if rejected else ("" if accepted else "缺少明确商业信号"),
            "category":category,"kind":kind,"evidence":evidence}
