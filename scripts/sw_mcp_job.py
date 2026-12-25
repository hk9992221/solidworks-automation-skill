"""Run a short local modeling script through one MCP search-mode session.

The stdio child inherits this Python process's environment, not another host's
private settings. Use the configured host when its own approval UI is required.
Completed steps are not rolled back. Never replay a failed job automatically.
"""
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


ROOT = Path(__file__).resolve().parents[1]


class JobError(RuntimeError):
    """A step stopped the sequence. The failed call may already have made changes."""

    def __init__(self, step, name, result, completed):
        self.step, self.name, self.result, self.completed = step, name, result, completed
        reason = result.get("message") or result.get("error") or result.get("status")
        # Approval tokens are session-bound. A new one-shot process cannot resume this request.
        reason = str(reason or "请检查返回结果").splitlines()[0]
        if "需要人工批准" in reason:
            reason += " 本次会话已结束，请使用已配置的 MCP 客户端。"
        super().__init__(f"第 {step} 步 {name} 已停止，未重试。{reason}")


def _request(step):
    if not isinstance(step, dict) or step.keys() - {"name", "params", "document_target"}:
        raise ValueError("每步只接受 name、params 和可选的 document_target")
    name, params = step.get("name"), step.get("params")
    if not isinstance(name, str) or not name.strip() or not isinstance(params, dict):
        raise ValueError("每步需要工具名 name 和参数对象 params")
    if params.get("response_format", "json") != "json":
        raise ValueError("批量调用需要 JSON 响应")
    request = {"name": name, "arguments": {"params": params}}
    if "document_target" in step:
        target = step["document_target"]
        if not isinstance(target, dict) or set(target) != {"process_id", "path"}:
            raise ValueError("document_target 需要 process_id 和 path")
        request["document_target"] = target
    return request


def _payload(reply):
    text = next((block.text for block in reply.content if block.type == "text"), "")
    if reply.isError:
        return {"status": "error", "message": text or "MCP 调用失败"}
    data = reply.structuredContent
    if isinstance(data, dict) and set(data) == {"result"}:
        data = data["result"]
    if data is None:
        data = text
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise ValueError("MCP 响应不是 JSON 对象")
    return data


def _passed(result):
    if not isinstance(result, dict) or result.get("status") not in ("ok", "pass", "success"):
        return False
    if any(result.get(k) for k in ("manual_review_required", "approval_required", "review_required", "error", "errors")):
        return False
    if any(result.get(k) is False for k in ("success", "rebuild_ok", "saved", "feature_created")):
        return False
    return all(_passed(result[k]) for k in ("model_audit", "review") if k in result)


async def _run(requests):
    server = StdioServerParameters(command=sys.executable, args=[str(ROOT / "mcp-server" / "server.py")],
                                   cwd=str(ROOT), env=dict(os.environ))
    completed = []
    async with stdio_client(server) as (rx, tx):
        async with ClientSession(rx, tx) as session:
            await session.initialize()
            for index, request in enumerate(requests, 1):
                try:
                    result = _payload(await session.call_tool("sw_call_tool", request))
                except Exception as exc:
                    result = {"status": "error", "message": str(exc)}
                if request["name"] == "solidworks_create_plate" and result.get("status") == "ok":
                    if (result.get("saved") is not True or result.get("closed") is not True
                            or not result.get("output_path") or not result.get("geometry")
                            or not _passed(result.get("model_audit"))):
                        result.update(status="review_required", message="板件缺少终检、保存或关闭证据")
                if not _passed(result):
                    # Raise after leaving the SDK's task groups to preserve the step error.
                    return JobError(index, request["name"], result, completed)
                fields = ("status", "output_path", "path", "saved", "closed", "process_id", "assumptions",
                          "feature_name", "hole_count", "thread_representation", "geometry")
                item = {"name": request["name"], **{k: result[k] for k in fields if k in result}}
                if result.get("tap"):
                    keys = ("standard", "size", "thread_depth_mm", "depth_mm", "thread_count", "thread_representation")
                    item["tap"] = {k: result["tap"][k] for k in keys if k in result["tap"]}
                if "model_audit" in result:
                    audit = result["model_audit"]
                    item["model_audit"] = {k: audit[k] for k in ("status", "sketch_count", "fully_defined_count")
                                           if k in audit}
                completed.append(item)
    return completed


def run_job(steps):
    """Submit [{name, params, document_target?}, ...] in order. Raise JobError on the first stop."""
    if (os.getenv("SW_MCP_DISCOVERY", "search").strip().lower() != "search"
            or os.getenv("SW_MCP_APPROVAL", "auto").strip().lower() == "client"):
        raise RuntimeError("当前发现或审批模式需要使用已配置的 MCP 客户端。")
    requests = [_request(step) for step in steps]
    if not requests:
        raise ValueError("任务至少需要一步")
    json.dumps(requests, allow_nan=False)  # Reject malformed later steps before any writes.
    result = asyncio.run(_run(requests))
    if isinstance(result, JobError):
        raise result
    return result
