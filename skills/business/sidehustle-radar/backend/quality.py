"""Deterministic business-relevance screen. Not a revenue or truth score."""
import re
from html import unescape

GROUPS = {
    "商业变现": ("收入","营收","利润","佣金","订阅","付费","成交","收费","回本","收益","变现","订单","销售","营业额","回款","平台结算","revenue","profit","mrr","arr","paying customer","subscription","commission","sales","monetiz","paid user","first customer","first sale","grossed","sold"),
    "经营复盘": ("复盘","踩坑","亏损","成本","试错","失败","做了","尝试","运营","获客","转化","客单价","流量","开店","出摊","回头客","进货","接单记录","postmortem","failed","failure","cost","churn","customer acquisition","conversion","bootstrapped","launched","i built","i run","i started","i sold","case study","experiment"),
    "副业方向": ("副业","兼职","独立开发","小生意","创业","出海","电商","自媒体","摆摊","手工","回收","洗车","众包","短剧","数字产品","接单","摆地摊","出摊","配送","side hustle","side project","indie hacker","micro saas","micro-saas","freelanc","small business","digital product","creator economy","bootstrapp","affiliate","etsy","shopify"),
    "需求机会": ("客户需求","痛点","有人需要","市场需求","征集","开放申请","创作者计划","激励计划","looking for a tool","wish there was","would pay","customer demand","affiliate program","creator program","grant program","market need"),
}
PROMO=("加微信领取","免费领取全套","稳赚不赔","保证赚钱","无脑赚钱","日入过万","稳赚","加群领资料","get rich quick","guaranteed income","guaranteed profits","dm me for the course","buy my course","referral code","giveaway","airdrop")
TEMPLATE_TERMS=("boilerplate", "starter kit", "saas template", "saas starter", "脚手架", "订阅模板", "支付模板")
REPORTED_RESULTS = re.compile(
    r"\d+\+?\s*(?:paying customers|paid users|sales|位付费|名付费|个付费|笔订单)|"
    r"first paying customer (?:same (?:week|day)|after|within)|"
    r"(?:we|i)\s+(?:sold|earned|lost money)|(?:累计收入|实际收到|亏损了)\s*[￥¥$]?\s*\d|"
    r"(?:we|i)\s+(?:had|got|made)\s+(?:zero sales|no sales|no revenue)|(?:上线后|发布后)(?:仍|一直)?零收入"
)
PAYMENT_DETAIL = re.compile(
    r"(?:累计|首笔|实际|客户|会员|订阅|订单|月|年)(?:收入|流水|成交|回款)|付费客户|付费用户|"
    r"(?:收入|流水|收款|赚了?|回款|第一单|首单)\s*(?:大概|约|为|有|接近)?\s*[￥¥$]?\s*\d|"
    r"\b(?:paying customers?|paid users?|first sale|first paying|we sold|i sold)\b|"
    r"\$[\d,.]+\s*(?:in\s+)?(?:mrr|arr|revenue|sales)\b"
)
REVIEW_SIGNALS=(
    (("发起退款","测试单","自测单","自付","test payment","test purchase","refunded myself"), "先核对付款人及退款"),
    (("零收入","没有收入","未覆盖成本","没有覆盖成本","亏损","未回本","零付费","没人付费","zero revenue","no paying customers","lost money","zero sales"), "核对亏损、零收入的期间与成本"),
    (("场租","场地成本","保洁","库存周转","扣款","获客成本","单位成本","shipping costs","payment fees","customer acquisition cost"), "核对实际运营投入"),
    (("接广","平台结算","派费","平台分成"), "区分客户付款和平台结算"),
    (("营业额","回头客","确认收货后"), "核对成交期间、营业额与利润"),
    (("拉新","归因测试"), "核对推广归因及结算记录"),
)
HYPE_PHRASES=("轻松躺赚","带你躺赚","自动躺赚","躺赚项目","躺赚教程")
HEARSAY_INCOME = re.compile(r"(?:号称|网传|听说有人|据说有人)[^。！？.!?]{0,35}(?:赚了?|收入|月入)\s*\d")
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

def assess(title, body="", provider="", keywords=(), exclude=()):
    text = normalize(f"{title or ''} {body or ''}")
    reasons = [name for name, terms in GROUPS.items() if any(includes(text, term) for term in terms)]
    money = "商业变现" in reasons
    operations = "经营复盘" in reasons
    side_business = "副业方向" in reasons
    demand = "需求机会" in reasons
    detail = PAYMENT_DETAIL.search(text) is not None
    result_reported = REPORTED_RESULTS.search(text) is not None
    review_hint = next((hint for terms, hint in REVIEW_SIGNALS if any(term in text for term in terms)), "")

    excluded = next((term for term in (*PROMO, *(str(t).casefold() for t in exclude))
                     if term and includes(text, term)), None)
    rejection = ""
    if excluded:
        rejection = "排除词：" + excluded
    elif any(term in text for term in HYPE_PHRASES) or ("躺赚" in text and not (review_hint or detail)):
        rejection = "收益宣传"
    elif any(term in text for term in TEMPLATE_TERMS) and not result_reported:
        rejection = "仅有产品模板及收费功能描述"
    elif HEARSAY_INCOME.search(text) and not (review_hint or result_reported):
        rejection = "第三方收入传闻，缺少当事人的经营记录"
    elif provider == "github" and not (detail or result_reported or review_hint or demand):
        rejection = "项目介绍缺少具体经营记录或需求"

    if not review_hint and (detail or result_reported):
        review_hint = "核对付款人、期间与金额口径"
    review_priority = int(bool(review_hint))
    relevant = len(reasons) >= 2 or (side_business and bool(review_hint))
    if provider == "github":
        relevant = money and (operations or side_business or demand or result_reported)
    # The GitHub and HN clients already constrain retrieval by search terms.
    if provider not in ("github", "hackernews", "hn_search") and keywords:
        relevant = relevant and any(includes(text, str(term).casefold()) for term in keywords)
    accepted = bool(title and len(text) >= 18 and relevant and not rejection)
    kind = "case" if (operations or review_hint) and (money or side_business) and provider != "github" else "signal"
    if any(term in normalize(title) for term in ("评估一下", "该不该", "到底是真风口", "would you pay")):
        kind = "signal"
        review_priority = 0
        review_hint = "区分方案、需求与已发生的交易"
    if "拉新" in text and any(term in text for term in ("没有成功", "未能归因", "未归因")):
        kind = "signal"
        review_hint = "核对拉新是否归因及结算"

    return {
        "accepted": accepted,
        "relevance": 3 * (int(money) + int(operations)) + 2 * (int(side_business) + int(demand)),
        "reasons": reasons,
        "review_priority": review_priority,
        "review_hint": review_hint or ("核对需求方及原话" if demand else "待核对商业依据"),
        "rejected_reason": rejection or ("" if accepted else "缺少明确商业信号或未命中规则关键词"),
        "category": next((name for name, terms in CATEGORIES if any(includes(text, t) for t in terms)), "商业认知"),
        "kind": kind,
        "evidence": "作者自述或讨论，未独立核实" if kind == "case" or money else "机会线索，尚待核实",
    }
