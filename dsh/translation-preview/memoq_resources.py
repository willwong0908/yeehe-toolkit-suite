"""Command-line bridge for the shared memoQ resource reader."""
import json
import os
import sys
from pathlib import Path
from time import monotonic

sys.path.insert(0, str(Path(os.environ.get("YEEHE_DSH_REPO") or Path(__file__).resolve().parents[2])))
from term_extractor_app.ai_review.memoq_references import candidates, limit_tm_hits, lookup, main, tm_fuzzy_cap


def serve(requests, output, credentials_for, open_client):
    """A single workbook owns this pipe and its authenticated HTTP connection."""
    client = None
    credentials = None
    metadata = {}
    refresh_at = 0
    try:
        for line in requests:
            try:
                request = json.loads(line)
                if request.get("op") != "lookup":
                    raise ValueError("工作簿只支持查询资源")
                current = credentials_for()
                if not current or client is not None and current != credentials:
                    raise ValueError("memoQ 登录信息已变更，请重新开始本次翻译")
                if client is None:
                    client = open_client(current)
                    client.client.follow_redirects = False
                    credentials = current
                if monotonic() >= refresh_at:
                    metadata.clear()
                    refresh_at = monotonic() + 60
                data = lookup(client, request["selected"], request["texts"], request["source"], request["target"], metadata)
                reply = {"data": data}
            except Exception as exc:
                reply = {"error": str(exc)}
            print(json.dumps(reply, ensure_ascii=True), file=output, flush=True)
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    try:
        if "--workbook" in sys.argv:
            from term_extractor_app.ai_review import memoq_service as mq
            serve(sys.stdin, sys.stdout, mq._read_resource_credentials, mq.MemoQClient)
        else:
            print(json.dumps(main(json.load(sys.stdin)), ensure_ascii=True))
    except Exception as exc:
        sys.exit(f"memoQ 读取失败：{exc}")
