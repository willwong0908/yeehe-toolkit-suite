"""Deliver account updates only to the configured private, admin-only Feishu Base."""
import json
from pathlib import Path


class SheetError(Exception):
    def __init__(self, code):
        self.code = code


class StaffSheet:
    def __init__(self, path, credentials):
        self.path = Path(path) if path else None
        self.credentials = credentials

    def url(self):
        if not self.path or not self.path.is_file():
            return None
        cfg = json.loads(self.path.read_text())
        return cfg["url"].split("?")[0]+"?table="+cfg["table_id"]

    async def write(self, http, uid, revision, payload):
        if not self.path:
            raise SheetError("未配置账号表")
        cfg = json.loads(self.path.read_text())
        base, table = cfg["app_token"],cfg["table_id"]
        origin = "https://open.feishu.cn/open-apis"
        auth = await http.post(origin+"/auth/v3/tenant_access_token/internal",json={
            "app_id":self.credentials["FEISHU_APP_ID"],"app_secret":self.credentials["FEISHU_APP_SECRET"]})
        token = auth.json().get("tenant_access_token")
        if not token:
            raise SheetError("机器人鉴权失败")

        async def api(method,path,**args):
            response = await http.request(method,origin+path,headers={"Authorization":"Bearer "+token},**args)
            response.raise_for_status()
            result = response.json()
            if result.get("code") != 0:
                raise SheetError(result.get("code","无回执"))
            return result["data"] if "data" in result else {}

        permission = await api("GET",f"/drive/v2/permissions/{base}/public",params={"type":"bitable"})
        rights = permission["permission_public"]
        members = await api("GET",f"/drive/v1/permissions/{base}/members",params={"type":"bitable","page_size":100})
        allowed = set(cfg["allowed_members"])
        if (rights.get("link_share_entity")!="closed" or rights.get("external_access_entity")!="closed"
                or members.get("has_more") or {m["member_id"] for m in members["items"]} != allowed):
            raise SheetError("账号表权限发生变化")

        records = f"/bitable/v1/apps/{base}/tables/{table}/records"
        result = await api("POST",records+"/search",json={"field_names":["人员 ID"],"filter":{
            "conjunction":"and","conditions":[{"field_name":"人员 ID","operator":"is","value":[uid]}]}})
        found = result.get("items",[])
        if len(found)>1 or result.get("has_more"):
            raise SheetError("人员 ID 重复")
        if payload.get("delete"):
            if found:
                await api("DELETE",records+"/"+found[0]["record_id"])
        elif found:
            await api("PUT",records+"/"+found[0]["record_id"],json={"fields":payload})
        else:
            await api("POST",records,params={"client_token":revision},json={"fields":payload})
