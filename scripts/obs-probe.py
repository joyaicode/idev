#!/usr/bin/env python3
"""Observability pre-probe: which channel answers, does this app have collection.

Root-cause practice exposed the waste: the agent poked the digger MCP tools
one by one to discover "target app has no collection / channel 403",
burning rounds. This script answers those two questions in two or three
calls, BEFORE the hypothesis round starts, and prints a fact table:

    python3 scripts/obs-probe.py --app <appName> [--window "<from>..<to>"] [--json]

    --window format: "2026-12-25 03:00..2026-12-25 03:30" (minute precision,
    local timezone; default = the last hour before now)

Probes (one line each, PASS / GAP / BLOCKED):

  1. instance list   AIQueryAppIpListTool      empty -> GAP 无采集
  2. window stat     AIErrorLogStatTool (app channel, productName: "app")
  3. window stat     AIErrorLogStatTool (jdoscn channel, productName: "jdoscn")
  4. any call hitting "custom auth check failed" / HTTP 403 ->
                     GAP 授权缺口 (ask the platform to grant the account)

**只探测不取证不立论.** Probe results are facts — "this channel answers",
"this app has no collection", "this channel is 403". They are NOT evidence
for a root cause: a root cause still goes through the hypothesis ledger
(hypothesis.py, rootcause-guards.md). GAP is an output of the probe, not a
failure of it.

Exit: 0 probe completed (however many GAPs); 2 BLOCKED (MCP unreachable /
no token / bad args).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

MCP_URL = "http://aigateway.jdcloud.com/mcp-servers/digger-mcp"
AUTHZ_403_MARKERS = ("custom auth check failed",)
HTTP_403_TEXTS = ("403", "forbidden", "权限", "unauthorized")

# ---------------------------------------------------------------------------
# Pure functions (unit-tested by --selftest, no network)


def parse_window(raw: str) -> tuple[dt.datetime, dt.datetime] | None:
    """Parse "YYYY-MM-DD HH:MM..YYYY-MM-DD HH:MM" in local timezone.

    Returns None if the string is malformed. The second endpoint may omit
    the date (then it shares the first date), so "2026-12-25 03:00..03:30"
    is also accepted.
    """
    lo, sep, hi = str(raw).partition("..")
    if not sep:
        return None
    lo, hi = lo.strip(), hi.strip()

    def _one(text: str, default_date: str | None = None) -> dt.datetime | None:
        try:
            if re.fullmatch(r"\d{2}:\d{2}", text):  # time-only tail
                if default_date is None:
                    return None
                text = f"{default_date} {text}"
            return dt.datetime.strptime(text, "%Y-%m-%d %H:%M")
        except ValueError:
            return None

    start = _one(lo)
    if start is None:
        return None
    end = _one(hi, default_date=start.strftime("%Y-%m-%d"))
    if end is None:
        return None
    if end < start:
        return None
    return start, end


def to_epoch_ms(t: dt.datetime) -> int:
    """Local-time -> Unix milliseconds (AIErrorLogStatTool takes ms)."""
    return int(t.timestamp() * 1000)


def to_epoch_s(t: dt.datetime) -> int:
    """Local-time -> Unix seconds.

    AIKeywordStatTool / AIKeywordCountRangeTool take seconds — documented
    here so nobody converts by hand; the probe itself only needs ms.
    """
    return int(t.timestamp())


def normalize_token(raw: str) -> str:
    """Accept the header value with or without the 'Bearer ' prefix."""
    raw = raw.strip()
    if raw.lower().startswith("bearer "):
        raw = raw[len("bearer "):].strip()
    return f"Bearer {raw}"


def is_authz_denied(status_or_error: object, text: str) -> bool:
    """True when a response is a 403 / custom auth check failed."""
    if isinstance(status_or_error, int) and status_or_error == 403:
        return True
    lowered = str(text).lower()
    if any(marker.lower() in lowered for marker in AUTHZ_403_MARKERS):
        return True
    return any(marker in lowered for marker in ("forbidden", "unauthorized"))


def parse_tool_result(payload: dict) -> tuple[bool, str, object | None]:
    """Parse a JSON-RPC tools/call response.

    Returns (is_error, text, parsed) where:
      is_error — MCP-level isError flag
      text     — content[0].text as a string ("" when absent)
      parsed   — json.loads(text) when text is itself a JSON string
                 (digger wraps tool output that way), else None
    """
    if not isinstance(payload, dict):
        return True, "response is not a JSON object", None
    if "error" in payload and payload["error"]:
        err = payload["error"]
        return True, str(err.get("message", err)), None
    result = payload.get("result")
    if not isinstance(result, dict):
        return True, "response has no result object", None
    is_error = bool(result.get("isError"))
    content = result.get("content") or []
    text = ""
    if content and isinstance(content[0], dict):
        text = str(content[0].get("text", ""))
    parsed = None
    if text:
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            parsed = None
    return is_error, text, parsed


def instance_count(parsed: object) -> int | None:
    """Instance count from an AIQueryAppIpListTool result; None = unparseable.

    The tool answers with a JSON list (content[0].text is a JSON array), or
    an object carrying a list under a known key. Empty string/empty list
    means no collection — count 0.
    """
    if isinstance(parsed, str):
        # empty text from the tool = nobody collected: count 0
        return len([x for x in parsed.split(",") if x.strip()])
    if isinstance(parsed, list):
        return len(parsed)
    if isinstance(parsed, dict):
        for key in ("ips", "ipList", "data", "result", "list"):
            value = parsed.get(key)
            if isinstance(value, list):
                return len(value)
            if isinstance(value, str):
                return len([x for x in value.split(",") if x.strip()])
        return None
    return None


def window_total(parsed: object) -> int | None:
    """Total log count from an AIErrorLogStatTool result; None = unparseable."""
    if not isinstance(parsed, dict):
        return None
    for key in ("total", "totalLogs", "totalCount", "count", "logCount"):
        value = parsed.get(key)
        if isinstance(value, (int, float)):
            return int(value)
    # nested under data/result
    for nest in ("data", "result"):
        inner = parsed.get(nest)
        if isinstance(inner, dict):
            for key in ("total", "totalLogs", "totalCount", "count", "logCount"):
                value = inner.get(key)
                if isinstance(value, (int, float)):
                    return int(value)
    return None


# ---------------------------------------------------------------------------
# Token + MCP transport


def load_token() -> tuple[str, str]:
    """(token, source). Bearer prefix normalized on both paths."""
    env = os.environ.get("DIGGER_TOKEN", "").strip()
    if env:
        return normalize_token(env), "env DIGGER_TOKEN"
    config = Path.home() / ".claude.json"
    try:
        with open(config, encoding="utf-8") as fh:
            data = json.load(fh)
        raw = (data.get("mcpServers", {}).get("digger-mcp", {})
                   .get("headers", {}).get("Authorization", ""))
        if str(raw).strip():
            return normalize_token(str(raw)), "~/.claude.json mcpServers.digger-mcp"
    except (OSError, ValueError, AttributeError):
        pass
    return "", ""


def mcp_call(tool: str, arguments: dict, token: str, req_id: int = 1,
             timeout: int = 30) -> tuple[dict | None, int | None, str]:
    """One JSON-RPC tools/call.

    Returns (payload, http_status, raw_body). payload None means the HTTP
    layer itself failed (unreachable / non-JSON); raw_body then carries the
    diagnostic.
    """
    body = json.dumps({
        "jsonrpc": "2.0", "id": req_id, "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }).encode()
    req = urllib.request.Request(
        MCP_URL, data=body, method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": token,
            "Accept": "application/json, text/event-stream",
        })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace") if exc.fp else str(exc)
        return None, exc.code, raw
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return None, None, f"MCP unreachable: {exc}"
    # text/event-stream bodies: take the first data: line
    text = raw
    if not raw.lstrip().startswith("{"):
        for line in raw.splitlines():
            if line.startswith("data:"):
                text = line[len("data:"):].strip()
                break
    try:
        return json.loads(text), status, text
    except ValueError:
        return None, status, f"non-JSON response: {text[:200]}"


# ---------------------------------------------------------------------------
# Probe


def probe(app: str, start: dt.datetime, end: dt.datetime,
          as_json: bool) -> int:
    token, source = load_token()
    if not token:
        msg = ("BLOCKED 无 token：设 DIGGER_TOKEN，或在 ~/.claude.json 的 "
               "mcpServers.digger-mcp.headers.Authorization 里配置")
        print(msg, file=sys.stderr)
        if as_json:
            print(json.dumps({"probe": "obs-probe", "verdict": "BLOCKED",
                              "detail": msg}, ensure_ascii=False))
        return 2

    ms_lo, ms_hi = to_epoch_ms(start), to_epoch_ms(end)
    rows: list[dict] = []

    def record(probe_name: str, verdict: str, detail: str) -> None:
        rows.append({"probe": probe_name, "verdict": verdict, "detail": detail})
        if not as_json:
            print(f"  {verdict:<6} {probe_name}  {detail}")

    def blocked(msg: str) -> int:
        if not as_json:
            print(f"BLOCKED {msg}", file=sys.stderr)
        else:
            print(json.dumps({"probe": "obs-probe", "verdict": "BLOCKED",
                              "detail": msg}, ensure_ascii=False))
        return 2

    # -- probe 1: instance list ------------------------------------------
    payload, status, raw = mcp_call("AIQueryAppIpListTool",
                                    {"appName": app}, token, req_id=1)
    if payload is None and status is None:
        return blocked(f"MCP 不可达（{raw}）")
    if is_authz_denied(status, raw):
        record("instance-list", "GAP",
               "授权缺口（custom auth check failed，找平台方给账号开该域权限）")
    else:
        is_err, text, parsed = parse_tool_result(payload or {})
        if is_err or parsed is None and not text:
            record("instance-list", "GAP", f"工具返回错误: {text[:120]}")
        else:
            count = instance_count(parsed) if parsed is not None else None
            if count == 0:
                record("instance-list", "GAP", "无采集（实例列表空）")
            elif count is None:
                # The tool answered but in a shape we do not recognize —
                # that is a fact, not a failure; show the raw head.
                record("instance-list", "FACT",
                       f"实例列表非标准结构: {text[:120]}")
            else:
                record("instance-list", "PASS", f"{count} 实例")

    # -- probes 2/3: window stats per channel ----------------------------
    for channel in ("app", "jdoscn"):
        probe_name = f"window-stat({channel})"
        payload, status, raw = mcp_call(
            "AIErrorLogStatTool",
            {"appName": app, "productName": channel,
             "startTime": ms_lo, "endTime": ms_hi},
            token, req_id=2 if channel == "app" else 3)
        if payload is None and status is None:
            return blocked(f"MCP 不可达（{raw}）")
        if is_authz_denied(status, raw):
            record(probe_name, "GAP",
                   "授权缺口（custom auth check failed，找平台方给账号开该域权限）")
            continue
        is_err, text, parsed = parse_tool_result(payload or {})
        if is_err:
            record(probe_name, "GAP", f"工具返回错误: {text[:120]}")
            continue
        total = window_total(parsed)
        if total is None:
            record(probe_name, "FACT", f"窗口统计非标准结构: {text[:120]}")
        elif total > 0:
            record(probe_name, "PASS", f"有日志数据（total={total}）")
        else:
            # total=0 alone does not conclude anything: pair it with the
            # instance list below before saying "no collection".
            record(probe_name, "FACT", "total=0（配合实例列表判断）")

    # -- summary ----------------------------------------------------------
    gap_lines = [r for r in rows if r["verdict"] == "GAP"]
    no_collection = any("实例列表空" in r["detail"] for r in rows)
    summary = (f"app={app} 窗口 {start:%Y-%m-%d %H:%M}..{end:%Y-%m-%d %H:%M}"
               f"（token 来源: {source}；AIErrorLogStatTool 用毫秒 "
               f"{ms_lo}..{ms_hi}，AIKeywordStatTool 口径为秒 "
               f"{to_epoch_s(start)}..{to_epoch_s(end)}）")
    if as_json:
        print(json.dumps({"probe": "obs-probe", "verdict": "DONE",
                          "detail": summary, "rows": rows},
                         ensure_ascii=False, indent=2))
    else:
        print()
        print(f"小结: {summary}")
        if no_collection:
            print("结论(事实): 该应用在 digger 通道无采集。"
                  "根因仍走假设台账，不以此立论。")
        elif gap_lines:
            print(f"GAP {len(gap_lines)} 项 —— GAP 是探测产出，不是失败。")
        else:
            print("两/三发探测完成；后续取证照 evidence.md 闭环走。")
    return 0


# ---------------------------------------------------------------------------
# Offline selftest: pure functions only, no network, no MCP.


def _selftest() -> int:
    checks: list[tuple[str, bool]] = []

    def check(name: str, cond: bool) -> None:
        checks.append((name, bool(cond)))

    # -- 403 / authz-denied recognition ---------------------------------
    check("403 by status code",
          is_authz_denied(403, "anything"))
    check("403 by marker text",
          is_authz_denied(None, "MCP error: custom auth check failed for domain jdoscn"))
    check("forbidden text counts as authz denial",
          is_authz_denied(None, "HTTP 403 Forbidden"))
    check("unauthorized text counts as authz denial",
          is_authz_denied(None, "401 unauthorized"))
    check("ordinary error is NOT authz denial",
          not is_authz_denied(500, "internal error"))
    check("200 with normal body is NOT authz denial",
          not is_authz_denied(200, '{"total": 5}'))

    # -- ms / s conversion ------------------------------------------------
    t = dt.datetime(2026, 12, 25, 3, 0)
    ms = to_epoch_ms(t)
    s = to_epoch_s(t)
    check("ms is exactly s * 1000", ms == s * 1000)
    check("ms has millisecond precision", ms % 1000 == 0)
    # a fixed cross-check: 2026-12-25 03:00 +08:00 == 1796... compute via
    # the function itself is circular, so verify against a second datetime
    # path (datetime -> timestamp roundtrip).
    utc_equiv = t - dt.timedelta(hours=8)  # assume CST local in the fixture
    # only assert the internal consistency that does not depend on tz:
    check("30-minute window spans 1_800_000 ms",
          to_epoch_ms(t + dt.timedelta(minutes=30)) - ms == 1_800_000)
    check("1 hour spans 3600 s",
          to_epoch_s(t + dt.timedelta(hours=1)) - s == 3600)

    # -- window parsing ---------------------------------------------------
    w = parse_window("2026-12-25 03:00..2026-12-25 03:30")
    check("window parses", w is not None)
    if w:
        check("window start is 03:00", w[0].hour == 3 and w[0].minute == 0)
        check("window end is 03:30", w[1].hour == 3 and w[1].minute == 30)
    check("time-only tail shares the date",
          parse_window("2026-12-25 03:00..03:30") is not None)
    check("missing '..' is rejected", parse_window("2026-12-25 03:00") is None)
    check("end before start is rejected",
          parse_window("2026-12-25 03:30..2026-12-25 03:00") is None)

    # -- empty instance list -> GAP ---------------------------------------
    check("empty JSON list -> count 0", instance_count([]) == 0)
    check("empty string list -> count 0", instance_count("") == 0)
    check("list of 3 -> count 3", instance_count(["10.0.0.1", "10.0.0.2", "10.0.0.3"]) == 3)
    check("object with ips list", instance_count({"ips": ["a", "b"]}) == 2)
    check("comma string of ips", instance_count({"ips": "10.0.0.1, 10.0.0.2"}) == 2)
    check("unrecognized shape -> None", instance_count({"foo": "bar"}) is None)
    check("count 0 reads as 无采集 GAP",
          "无采集" if instance_count([]) == 0 else "x" == "无采集")

    # -- isError response parsing ------------------------------------------
    is_err, text, parsed = parse_tool_result({
        "result": {"isError": True,
                   "content": [{"type": "text", "text": "tool blew up"}]}})
    check("isError flag surfaces", is_err is True)
    check("isError text extracted", text == "tool blew up")
    check("isError text is not JSON-parsed", parsed is None)

    ok_err, _, _ = parse_tool_result({
        "result": {"isError": False, "content": [
            {"type": "text", "text": "[]"}]}})
    check("empty-list text parses without isError", ok_err is False)

    # -- double JSON parsing (digger wraps tool output) --------------------
    _, text2, parsed2 = parse_tool_result({
        "result": {"isError": False, "content": [
            {"type": "text", "text": '{"total": 7, "errorCount": 3}'}]}})
    check("inner JSON string is double-parsed", parsed2 == {"total": 7, "errorCount": 3})
    check("total extracted from wrapped JSON", window_total(parsed2) == 7)
    _, _, parsed3 = parse_tool_result({
        "result": {"isError": False, "content": [
            {"type": "text", "text": '[{"ip":"1.1.1.1"},{"ip":"2.2.2.2"}]'}]}})
    check("wrapped JSON list of ips counts 2", instance_count(parsed3) == 2)

    # -- window_total shapes -------------------------------------------------
    check("window_total direct key", window_total({"total": 12}) == 12)
    check("window_total nested under data",
          window_total({"data": {"total": 9}}) == 9)
    check("window_total zero", window_total({"total": 0}) == 0)
    check("window_total unrecognized -> None", window_total({"x": 1}) is None)

    # -- token normalization -------------------------------------------------
    check("bare token gets Bearer prefix",
          normalize_token("abc123") == "Bearer abc123")
    check("Bearer-prefixed token is unchanged",
          normalize_token("Bearer abc123") == "Bearer abc123")
    check("lowercase bearer also normalized",
          normalize_token("bearer abc123") == "Bearer abc123")
    check("surrounding whitespace stripped",
          normalize_token("  Bearer abc  ") == "Bearer abc")

    failed = [name for name, cond in checks if not cond]
    for name, cond in checks:
        print(f"  {'ok  ' if cond else 'FAIL'} {name}")
    print(f"selftest {'PASS' if not failed else 'FAIL'} "
          f"({len(checks) - len(failed)}/{len(checks)} checks)")
    return 0 if not failed else 1


# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="obs-probe.py",
        description="观测通道前置探测：实例列表 + 窗口统计两三发探明通道与采集，"
                    "输出事实表。只探测不取证不立论。")
    parser.add_argument("--app", help="目标应用名（digger appName）")
    parser.add_argument("--window",
                        help='时间窗 "YYYY-MM-DD HH:MM..YYYY-MM-DD HH:MM"（本地时区，'
                             "分钟精度；缺省为当前时间前 1 小时）")
    parser.add_argument("--json", action="store_true", help="结构化输出")
    parser.add_argument("--selftest", action="store_true",
                        help="离线自检（纯函数断言，不联网）")
    args = parser.parse_args(argv)

    if args.selftest:
        return _selftest()
    if not args.app:
        parser.error("missing --app（真实探测必填；离线自检用 --selftest）")
        return 2

    if args.window:
        parsed = parse_window(args.window)
        if parsed is None:
            print(f"BLOCKED --window 格式应为 \"YYYY-MM-DD HH:MM..YYYY-MM-DD HH:MM\"，"
                  f"收到: {args.window}", file=sys.stderr)
            return 2
        start, end = parsed
    else:
        end = dt.datetime.now().replace(second=0, microsecond=0)
        start = end - dt.timedelta(hours=1)

    if not args.json:
        print(f"# 观测前置探测  app={args.app}  "
              f"窗口 {start:%Y-%m-%d %H:%M}..{end:%Y-%m-%d %H:%M}（本地时区）")
        print("# 只探测不取证不立论：GAP 是产出；根因仍走假设台账")
        print()
    return probe(args.app, start, end, args.json)


if __name__ == "__main__":
    sys.exit(main())
