"""Send a compact badge state and its UTF-8 diagnostic over a single ASCII line."""

import base64
from datetime import datetime
import re
import sqlite3
import sys
from uuid import UUID

from monitor import DEFAULT_DATA, DEFAULT_QUIET, Reader


# Keep the always-visible caption short. The second string appears on hover.
STATES = {
    "Running": ("running", "会话仍标为运行中，正在等待下一条模型或工具记录。"),
    "Running tool": ("tool", "已发出工具调用，日志还没有对应的返回结果。"),
    "Queued": ("queued", "请求已进入队列，等待开始执行。"),
    "Pending": ("await-start", "请求待处理，模型是否已开始执行仍待确认。"),
    "Starting": ("starting", "会话标为启动中，等待第一条执行记录。"),
    "Awaiting first progress": ("await-progress", "已收到请求，尚未记录模型输出或工具活动。"),
    "Waiting for input": ("waiting", "Antigravity 正在等你输入或批准操作。"),
    "Waiting for tool": ("wait-tool", "Antigravity 明确标为等待工具返回。"),
    "Waiting": ("wait-unknown", "Antigravity 标为等待中，现有记录没有说明在等什么。"),
    "Background tool started": ("bg-tool", "工具已报告启动后台任务，结果待确认。"),
    "Retry recorded": ("retry-recorded", "Antigravity 已记录重试，本轮结果待确认。"),
    "Recent error": ("retry", "最近一次操作报错，会话仍标为运行中。"),
    "No progress": ("quiet", "会话仍标为运行中，暂时没有新进展记录。"),
    "Still no progress": ("late", "会话仍标为运行中，日志已持续一段时间没有新进展。"),
    "Possibly stalled": ("stalled", "可能卡住。会话仍标为运行中，日志尚无停止记录。"),
    "Service not detected": ("offline", "会话仍标为活动。当前 Windows 会话中未检测到语言服务进程，执行结果待确认。"),
    "Activity unverified": ("unverified", "会话仍标为活动，现有记录不足以判断执行是否仍在推进。"),
    "Failed": ("failed", "Antigravity 已将本轮执行标记为失败。"),
    "Stopped": ("stopped", "Antigravity 已记录取消或停止。"),
    "Stopped after an error": ("error-idle", "主会话已转为空闲，最后一条执行记录是错误。"),
    "Background activity": ("pending", "主会话已空闲，Antigravity 仍标有后台活动。"),
    "Turn complete": ("finished", "已记录模型回复，主会话已结束本轮运行。"),
    "Run ended": ("ended", "Antigravity 已标记本轮结束，当前日志未记录最终回复。"),
    "Idle": ("idle", "主会话已空闲，现有日志未能确认本轮结果。"),
    "Status unknown": ("unknown", "当前记录不足，暂时无法判断是否仍在运行。"),
}

ERRORS = {
    "Response stream ended early (EOF)": "响应数据流提前结束（EOF）",
    "Remote host closed the connection": "远端关闭了连接",
    "Connection reset": "网络连接被重置",
    "Connection refused": "连接被拒绝",
    "Host name lookup failed": "主机名解析失败",
    "Request timed out": "请求超时",
    "Service quota or capacity reached": "服务配额或容量已达上限",
    "Service rate limit reached": "服务端限制了请求频率",
    "Service denied access": "服务拒绝访问",
    "Request canceled": "本次请求被取消",
    "Service rejected the request": "服务端拒绝了请求",
    "Authentication failed": "身份验证失败",
    "Request is too large": "请求内容超过大小限制",
    "Internal service error": "服务端内部错误",
    "Bad gateway": "网关收到无效的上游响应",
    "Service unavailable": "服务暂时不可用",
    "Gateway timed out": "网关等待上游响应超时",
    "Service returned an HTTP error": "服务端返回 HTTP 错误",
    "Connection ended early (EOF)": "连接提前结束（EOF）",
}
TOOLS = {
    "Read file": "读取文件", "Edit file": "编辑文件", "Write file": "写入文件",
    "Run command": "执行命令", "Check command status": "查询命令状态",
    "List directory": "列出目录", "Update task steps": "更新任务步骤",
    "Search the web": "搜索网页", "Find text": "查找文本", "Send notification": "发送通知",
}
EVENTS = {
    "input": "收到请求", "reply": "收到模型回复", "progress": "模型完成一步",
    "tool": "发起工具调用", "tool_result": "工具已返回", "tool_warning": "工具返回异常",
}


def clock(at, now):
    if at is None:
        return ""
    value = datetime.fromtimestamp(at)
    return value.strftime("%H:%M:%S" if value.date() == datetime.fromtimestamp(now).date()
                          else "%Y-%m-%d %H:%M:%S")


def describe_progress(item):
    kind = item.get("kind")
    if kind == "tool":
        names = [TOOLS.get(name, "其他工具") for name in item.get("detail", "").split(", ") if name]
        if names:
            return "调用工具（" + "、".join(dict.fromkeys(names)) + "）"
    exit_code = re.fullmatch(r"Exit code (-?\d{1,10})", item.get("detail", ""))
    if exit_code:
        return "命令结束，退出码 " + exit_code[1]
    if item.get("label") == "Background task started":
        return "后台任务已启动"
    return EVENTS.get(kind, "已记录活动")


def wire(code, detail):
    return code + "\t" + base64.b64encode(detail.encode("utf-8")).decode("ascii")


def badge(snapshot, *, details=False):
    code, summary = STATES.get(snapshot["state"], STATES["Status unknown"])
    checked = snapshot["checked"]
    progress = snapshot.get("progress")
    if code in ("quiet", "late", "stalled") and progress is not None:
        elapsed = max(0, int(checked - progress))
        code += f"|{elapsed}"
        minutes, seconds = divmod(elapsed, 60)
        duration = f"{minutes} 分 {seconds} 秒" if minutes else f"{seconds} 秒"
        summary = f"已连续 {duration} 没有新进展。"
        summary += ("可能卡住，尚无停止记录。" if snapshot["state"] == "Possibly stalled"
                    else "Antigravity 仍将本轮标为运行中。")
    if not details:
        # Older badges have no hover card. Keep elapsed silence visible when an
        # error or retry arrives without new model or tool progress.
        if code in ("retry", "retry-recorded") and progress is not None:
            elapsed = int(checked - progress)
            quiet = snapshot.get("quiet_seconds", DEFAULT_QUIET)
            if elapsed >= quiet:
                stage = "stalled" if elapsed >= 6 * quiet else "late" if elapsed >= 3 * quiet else "quiet"
                return f"{stage}|{elapsed}"
        return {
            "starting": "running", "queued": "running", "await-start": "running", "await-progress": "running",
            "wait-tool": "tool", "wait-unknown": "unknown", "bg-tool": "tool",
            "unverified": "unknown", "retry-recorded": "retry", "offline": "unknown", "ended": "idle",
        }.get(code, code)
    lines = [summary]
    if progress is not None:
        item = snapshot.get("last_progress_event")
        if item and item["at"] == progress and item["kind"] != "input":
            lines.append(f"最近进展　{clock(progress, checked)} · {describe_progress(item)}")
        else:
            lines.append(f"请求时间　{clock(progress, checked)}")
    last = snapshot.get("last_event") or {}
    if code.split("|")[0] in ("quiet", "late", "stalled"):
        if last.get("kind") == "tool":
            lines.append("工具调用已发出，日志里还没有返回结果。")
        elif last.get("kind") == "input":
            lines.append("已收到请求，尚无模型或工具活动记录。")
    record = {"waiting": "等待输入", "cancel": "执行取消", "retry": "重试"}.get(last.get("kind"))
    if last.get("label") == "User canceled execution":
        record = "用户取消"
    if record and last.get("at") is not None:
        lines.append(f"{record}记录　{clock(last['at'], checked)}")
    error = snapshot.get("last_error")
    if error:
        cause = ERRORS.get(error.get("label"), "执行报错，日志未给出可识别的原因")
        prefix = "最近错误"
        if error.get("kind") == "tool_warning":
            cause = describe_progress(error)
        if snapshot.get("error_recovered"):
            prefix = "此前错误（之后有新进展）"
        when = clock(error.get("at"), checked)
        attempt = re.search(r"\bAttempt (\d{1,6})\b", error.get("detail", ""))
        http = re.search(r"\bHTTP ([1-5]\d\d)\b", error.get("detail", ""))
        if http:
            cause += f"（HTTP {http[1]}）"
        suffix = f" · 第 {attempt[1]} 次尝试" if attempt else ""
        lines.append(f"{prefix}　{when + ' · ' if when else ''}{cause}{suffix}")
    if snapshot.get("log_available") is False:
        lines.append("本轮事件日志暂不可读，以上判断来自会话状态。")
    elif snapshot.get("partial"):
        lines.append("当前仅能查看本轮日志的末段。")
    return wire(code, "\n".join(lines))


def main():
    details = "--details" in sys.argv[1:]
    reader = Reader(DEFAULT_DATA)
    for line in sys.stdin:
        try:
            conversation = str(UUID(line.strip()))
            snapshot = reader.snapshot(conversation, DEFAULT_QUIET, include_choices=False)
            result = badge(snapshot, details=details)
        except (ValueError, OSError, OverflowError, sqlite3.Error):
            result = wire("unknown", "暂时无法读取当前对话的状态，是否停止仍待确认。") if details else "unknown"
        print(result, flush=True)


if __name__ == "__main__":
    main()
