"""Retry a pre-connect failure using the Windows user's HTTPS proxy settings."""
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENDPOINT = "https://yeehe-telemetry.willwong0908.workers.dev/feedback"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def send(data):
    request = Request(ENDPOINT, data=data, headers={"Content-Type": "application/json"})
    try:
        response = build_opener(NoRedirect()).open(request, timeout=60)
    except HTTPError as error:
        response = error
    with response:
        return {"status": response.status, "body": response.read(65536).decode("utf-8", "replace")}


if __name__ == "__main__":
    try:
        print(json.dumps(send(sys.stdin.buffer.read())))
    except (URLError, OSError) as error:
        cause = getattr(error, "reason", error)
        sys.exit(f"{type(cause).__name__} {getattr(cause, 'errno', '')}")
