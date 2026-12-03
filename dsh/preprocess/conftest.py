import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import term_review


@pytest.fixture(autouse=True)
def offline_reviewer(monkeypatch):
    def confirm_page(identity, scope, rows, feedback=""):
        decisions = []
        for row in rows:
            for term in row.get("verify", []):
                disposition = {"category":row["initial"][term]} if term in row["initial"] else {"exclude":True}
                decisions.append({"id":row["id"], "term":term, "quote":term, **disposition})
        content = json.dumps({"checked":[r["id"] for r in rows],"decisions":decisions})
        return {"choices":[{"finish_reason":"stop","message":{"content":content}}],
                "usage":{"prompt_tokens":30,"completion_tokens":10,"total_tokens":40}}
    monkeypatch.setattr(term_review, "model_call", confirm_page)


def complete_review(call, pending):
    assert pending["status"] == "reviewing" and "outputFile" not in pending
    while pending["status"] == "reviewing":
        pending = call("review_step", taskId=pending["taskId"], cursor=pending["review"]["checked"],
                       _identity={"model":"offline"})
    return pending
