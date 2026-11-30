import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

APP = Path(__file__).resolve().parents[1] / "src/openthesis/web/app.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required")


def api_failure(detail: Any) -> dict[str, Any]:
    # Execute the real fetch adapter before DOM event wiring. No browser or network is needed.
    script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const boundary = source.indexOf('\nfunction showError(');
if (boundary < 0) throw new Error('Missing DOM wiring boundary');
const calls = [];
const context = {
  fetch: async (path, options) => {
    calls.push(JSON.parse(options.body));
    return {ok: false, status: 422, json: async () => ({detail: input})};
  }
};
vm.runInNewContext(source.slice(0, boundary), context);
(async () => {
  try {
    await context.api('/api/tasks', {method: 'POST', body: JSON.stringify({
      topic: 'Harness^2', allow_cloud_knowledge: true
    })});
    process.exitCode = 1;
  } catch (error) {
    process.stdout.write(JSON.stringify({message: error.message, calls}));
  }
})();
"""
    result = subprocess.run(
        ["node", "-e", script, str(APP)],
        input=json.dumps(detail),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_old_server_validation_requests_restart_without_dropping_cloud_consent() -> None:
    result = api_failure(
        [
            {
                "type": "extra_forbidden",
                "loc": ["body", "allow_cloud_knowledge"],
                "input": True,
                "msg": "fake-private-value",
            }
        ]
    )
    assert "重启" in result["message"]
    assert "fake-private-value" not in result["message"]
    assert len(result["calls"]) == 1
    assert result["calls"][0]["allow_cloud_knowledge"] is True


@pytest.mark.parametrize(
    "field,kind,expected",
    [
        ("topic", "string_too_short", "研究问题不能为空"),
        ("max_papers", "greater_than_equal", "精读篇数"),
        ("document_ids", "string_pattern_mismatch", "重新上传"),
    ],
)
def test_validation_errors_identify_the_actual_field(field: str, kind: str, expected: str) -> None:
    result = api_failure([{"type": kind, "loc": ["body", field], "input": "fake-private-value"}])
    assert expected in result["message"]
    assert "fake-private-value" not in result["message"]


def test_safe_server_message_is_preserved() -> None:
    assert api_failure("模型配置未完成")["message"] == "模型配置未完成"
