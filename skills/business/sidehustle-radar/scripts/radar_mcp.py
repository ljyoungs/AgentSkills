"""Local stdio MCP adapter. User credentials only, never admin credentials."""
import os
import httpx
from mcp.server.fastmcp import FastMCP
from radar import api_base, api_client

mcp = FastMCP("sidehustle-radar")

def call(method, path, *, params=None, data=None):
    base = api_base(os.environ.get("RADAR_API_URL", "http://127.0.0.1:8000"))
    token = os.environ.get("RADAR_USER_TOKEN")
    headers = {"Authorization": "Bearer "+token} if token else {}
    try:
        with api_client(base, headers=headers, timeout=30, follow_redirects=False) as c:
            r = c.request(method, path, params=params, json=data)
            if r.is_error or r.is_redirect:
                return {"status": r.status_code, "detail": "需要有效会员" if r.status_code==403 else "请求失败或内容不存在"}
            return r.json()
    except (httpx.HTTPError, ValueError):
        return {"error": "Backend unavailable or invalid response"}

@mcp.tool()
def search_intelligence(q: str = "", category: str = "", kind: str = "", sort: str = "latest", limit: int = 20, offset: int = 0, has_tutorial: bool | None = None, evidence: str = "", library: str = ""):
    """Search published previews. Evidence: reviewed/customer_reported/test_only/no_sales_reported/platform_payout/crowdfunding/not_established."""
    return call("GET", "/intelligence", params={k:v for k,v in dict(q=q,category=category,kind=kind,sort=sort,limit=limit,offset=offset,has_tutorial=has_tutorial,evidence=evidence,library=library).items() if v!="" and v is not None})

@mcp.tool()
def get_categories():
    """List categories and counts of published previews only."""
    return call("GET", "/categories")

@mcp.tool()
def get_intelligence(item_id: int):
    """Get a public preview, not a tutorial."""
    return call("GET", f"/intelligence/{item_id}")

@mcp.tool()
def get_full_content(item_id: int):
    """Get existing authorized content only when the user requests it. Membership is checked by server."""
    return call("GET", f"/intelligence/{item_id}/content")

@mcp.tool()
def get_resources(item_id: int):
    """List authorized resources; use Skill CLI to download a file after user confirmation. Never execute resources."""
    return call("GET", f"/intelligence/{item_id}/resources")

@mcp.tool()
def get_membership():
    """Check actual membership; no payment or entitlement mutation."""
    return call("GET", "/membership")

@mcp.tool()
def get_comments(item_id: int):
    """Return approved user comments."""
    return call("GET", f"/intelligence/{item_id}/feedback")

@mcp.tool()
def submit_feedback(item_id: int, rating: int, comment: str = "", experience: str = "read", confirmed: bool = False):
    """Submit only the user's explicit rating/comment with confirmation. Never invent experience."""
    if not confirmed:
        return {"error": "Explicit user confirmation required"}
    return call("PUT", f"/intelligence/{item_id}/feedback", data={"rating":rating,"comment":comment,"experience":experience})

if __name__ == "__main__":
    mcp.run(transport="stdio")
