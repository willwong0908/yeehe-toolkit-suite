"""Import employees from the telemetry PM mapping, without reading their API keys."""
import asyncio
import os
import re
import uuid

import httpx

from .ledger import Ledger
from .server import settings
from .staff_admin import StaffAdmin


async def seed():
    directory = StaffAdmin(Ledger(os.environ["RELAY_DB"]),os.environ["RELAY_HMAC_SECRET"],settings()["users"])
    app = os.environ["FEISHU_BASE_APP_TOKEN"]
    table = os.environ["FEISHU_PM_MAPPING_TABLE_ID"]
    url = f"https://open.feishu.cn/open-apis/bitable/v1/apps/{app}/tables/{table}/records/search"
    async with httpx.AsyncClient(timeout=20) as http:
        auth = await http.post("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
                       json={"app_id":os.environ["FEISHU_APP_ID"],"app_secret":os.environ["FEISHU_APP_SECRET"]})
        headers = {"Authorization":"Bearer "+auth.json()["tenant_access_token"]}
        page = {"page_size":100}
        staff = {}
        while True:
            response = await http.post(url,params=page,headers=headers,json={"field_names":["人员"]})
            response.raise_for_status()
            data = response.json()
            if data.get("code")!=0:
                raise RuntimeError("读取 PM 映射表失败")
            for row in data["data"].get("items",[]):
                value = row.get("fields",{}).get("人员","")
                full = (value if isinstance(value,str) else "".join(x.get("text","") for x in value)).strip()
                if not full:
                    continue
                login = re.sub(r"^([\u3400-\u9fff]+)\s*[-－].+$", r"\1", full).strip()
                if login in staff and staff[login] != full:
                    raise ValueError("映射表里存在重名的账号，请核对："+login)
                staff[login] = full
            if not data["data"].get("has_more"):
                break
            page["page_token"] = data["data"]["page_token"]
    created = 0
    for login, full in staff.items():
        stable = uuid.uuid5(uuid.NAMESPACE_URL,f"{url}#{login}").hex
        result = directory.write(None,{"name":full,"login":login},import_id=stable)
        created += result["sync"] == "queued"
    print(f"读取 {len(staff)} 人，本次新增 {created} 人。")


if __name__=="__main__":
    asyncio.run(seed())
