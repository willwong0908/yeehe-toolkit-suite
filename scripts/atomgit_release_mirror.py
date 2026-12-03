"""Mirror one verified desktop installer as an AtomGit Release attachment."""

import json
import re
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _api(url, token, *, params=None, body=None, missing_ok=False):
    # AtomGit requires the user token as a query parameter. Keep it out of
    # redirects, returned URLs and exception messages.
    query = urlencode({"access_token": token, **(params or {})})
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    req = Request(f"{url}?{query}", data=data, headers={
        "User-Agent": "Yeehe-Assistant-Release", "Accept": "application/json",
        "Content-Type": "application/json",
    })
    try:
        with build_opener(_NoRedirect()).open(req, timeout=30) as response:
            result = json.load(response)
    except HTTPError as exc:
        exc.close()
        if exc.code == 404 and missing_ok:
            return None
        raise RuntimeError(f"AtomGit Release 接口返回 HTTP {exc.code}") from None
    except (OSError, URLError, ValueError):
        raise RuntimeError("无法读取 AtomGit Release 接口响应") from None
    if not isinstance(result, dict):
        raise RuntimeError("AtomGit Release 接口返回了无效的数据")
    return result


def _https_url(value):
    parts = urlsplit(value)
    return parts.scheme == "https" and bool(parts.hostname) and parts.username is None and parts.password is None


def _upload(signed, installer):
    url = signed.get("url", "")
    headers = signed.get("headers")
    if not isinstance(url, str) or not _https_url(url) or not isinstance(headers, dict):
        raise RuntimeError("AtomGit 返回了无效的附件上传地址或请求头")
    with installer.open("rb") as stream:
        req = Request(url, data=stream, headers=headers, method="PUT")
        req.add_header("Content-Length", str(installer.stat().st_size))
        try:
            with build_opener(_NoRedirect()).open(req, timeout=600) as response:
                response.read(65536)
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f"AtomGit 安装包上传失败（HTTP {exc.code}）") from None
        except (OSError, URLError):
            raise RuntimeError("AtomGit 安装包上传中断，请重试发布命令") from None


def _attachment_url(release, filename):
    for asset in release.get("assets", []):
        if asset.get("name") == filename:
            url = asset.get("browser_download_url", "")
            if not isinstance(url, str) or not _https_url(url) or urlsplit(url).query or urlsplit(url).fragment:
                raise RuntimeError("AtomGit 没有提供永久的 HTTPS 附件下载地址")
            return url
    return None


def mirror_installer(repo: str, tag: str, installer: Path, notes: str, token: str) -> str:
    if installer.suffix.lower() != ".exe":
        raise ValueError("请选择有效的桌面安装包")
    return mirror_asset(repo, tag, installer, notes, token)


def mirror_asset(repo: str, tag: str, installer: Path, notes: str, token: str) -> str:
    """Return the candidate URL. The publisher must verify it anonymously before announcing it."""
    parts = repo.split("/")
    if len(parts) < 2 or any(not re.fullmatch(r"[\w.-]+", part) or part in (".", "..") for part in parts):
        raise ValueError("AtomGit 仓库应使用 owner/repo 格式")
    if not token.strip() or not re.fullmatch(r"assistant-v\d+\.\d+\.\d+", tag):
        raise ValueError("AtomGit 镜像需要 ATOMGIT_TOKEN 和译禾小助手正式版标签")
    if not installer.is_file() or installer.suffix.lower() not in (".exe", ".zip") or not installer.stat().st_size:
        raise ValueError("请选择有效的发布附件")
    owner = quote("/".join(parts[:-1]), safe="")
    base = f"https://api.atomgit.com/api/v5/repos/{owner}/{quote(parts[-1], safe='')}/releases"
    release_url = f"{base}/{tag}"
    release = _api(release_url, token, missing_ok=True)
    if release is None:
        release = _api(base, token, body={"tag_name": tag, "name": f"译禾小助手 {tag[10:]}",
                                          "body": notes or tag, "release_status": "latest"})
    existing = _attachment_url(release, installer.name)
    if existing:
        return existing
    signed = _api(f"{release_url}/upload_url", token, params={"file_name": installer.name})
    _upload(signed, installer)
    # OBS registers the release attachment via a callback after the PUT.
    for delay in (0, 1, 2, 4, 8, 15):
        if delay:
            time.sleep(delay)
        url = _attachment_url(_api(release_url, token), installer.name)
        if url:
            return url
    raise RuntimeError("安装包已传输，AtomGit 暂未返回附件地址，稍后重新运行即可")
