"""Mirror reviewed plugin repair receipts from one Feishu view to GitHub Issues.

Run on the maintainer's server with FEISHU_APP_ID, FEISHU_APP_SECRET,
FEISHU_BASE_APP_TOKEN, REPAIR_FEEDBACK_TABLE_ID, REPAIR_FEEDBACK_VIEW_ID,
REPAIR_GITHUB_REPO (owner/name), and REPAIR_GITHUB_TOKEN (Issues: write).
Use --apply to create issues. Schedule one instance. The default is a dry run.
"""
import argparse
import os
import re
import sys

import httpx

PLUGINS = "workbench|review|translation-preview|integrations|preprocess|memoq|mascot"
RECEIPT = re.compile(r"(?:^|\n)\[译禾插件修复 ([a-f0-9]{64})\]\n插件：("+PLUGINS+r")\n基线：[a-f0-9]{64}\n")
MARKER = re.compile(r"<!-- yeehe-repair:([a-f0-9]{64}) -->")


def checked(value, pattern):
    if not re.fullmatch(pattern, value):
        raise ValueError("Invalid repair mirror configuration or record identifier")
    return value


def sync(env, client, apply=False):
    repository = checked(env["REPAIR_GITHUB_REPO"], r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+")
    if any(part in {".",".."} for part in repository.split("/")):
        raise ValueError("Invalid repository")
    ids = [checked(env[name],r"[A-Za-z0-9]+") for name in
           ("FEISHU_BASE_APP_TOKEN","REPAIR_FEEDBACK_TABLE_ID","REPAIR_FEEDBACK_VIEW_ID")]
    base, table, view = ids
    response=client.post("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
                         json={"app_id":env["FEISHU_APP_ID"],"app_secret":env["FEISHU_APP_SECRET"]})
    token=response.raise_for_status().json()["tenant_access_token"]
    feishu_url=f"https://open.feishu.cn/open-apis/bitable/v1/apps/{base}/tables/{table}/records"
    repairs={}
    params={"view_id":view,"page_size":100}
    while True:
        data=client.get(feishu_url,params=params,headers={"Authorization":"Bearer "+token}).raise_for_status().json()
        if data.get("code")!=0:
            raise RuntimeError("Feishu could not read the repair feedback view")
        for row in data["data"]["items"]:
            fields=row.get("fields",{})
            text=fields.get("反馈","")
            if isinstance(text,list):
                text="".join(t.get("text","") for t in text if isinstance(t,dict))
            receipt=RECEIPT.search(text) if isinstance(text,str) else None
            if receipt:
                fingerprint,plugin=receipt.groups()
                filename=f"{plugin}-{fingerprint[:12]}.patch"
                if any(a.get("name")==filename for a in fields.get("日志") or []):
                    repairs[fingerprint]=(plugin,checked(row["record_id"],r"rec[a-zA-Z0-9]+"))
        if not data["data"].get("has_more"):
            break
        params["page_token"]=data["data"]["page_token"]
    if not repairs:
        return []
    headers={"Authorization":"Bearer "+env["REPAIR_GITHUB_TOKEN"],"Accept":"application/vnd.github+json"}
    url="https://api.github.com/repos/"+repository+"/issues"
    page=1
    while True:
        issues=client.get(url,params={"state":"all","per_page":100,"page":page},headers=headers).raise_for_status().json()
        for issue in issues:
            marker=MARKER.search(issue.get("body") or "")
            if marker and not issue.get("pull_request"):
                repairs.pop(marker[1],None)
        if len(issues)<100:
            break
        page+=1
    results=[]
    for fingerprint,(plugin,record_id) in repairs.items():
        if not apply:
            results.append(f"待同步 {plugin} {fingerprint}")
            continue
        # The private receipt contains the patch and full report. Only its reference leaves Feishu.
        link=f"https://oy98p636wy.feishu.cn/base/{base}?table={table}&view={view}&record={record_id}"
        result=client.post(url,headers=headers,json={"title":f"{plugin} 插件修复 · {fingerprint[:12]}",
            "body":f"问题摘要和源码差异见[内部修复反馈]({link})。\n\n<!-- yeehe-repair:{fingerprint} -->"}).raise_for_status().json()
        results.append(result["html_url"])
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    try:
        with httpx.Client(timeout=30,follow_redirects=False) as client:
            for result in sync(os.environ,client,args.apply):
                print(result)
    except (KeyError,ValueError,RuntimeError,httpx.HTTPError) as error:
        sys.exit(f"同步未完成（{type(error).__name__}），请核对服务器配置及服务状态。")
