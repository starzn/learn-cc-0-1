#!/usr/bin/env python3
# Harness: compression -- clean memory for infinite sessions.
"""
s06_context_compact.py - Compact

Three-layer compression pipeline so the agent can work forever:

    Every turn:
    +------------------+
    | Tool call result |
    +------------------+
            |
            v
    [Layer 1: micro_compact]        (silent, every turn)
      Replace non-read_file tool_result content older than last 3
      with "[Previous: used {tool_name}]"
            |
            v
    [Check: tokens > 50000?]
       |               |
       no              yes
       |               |
       v               v
    continue    [Layer 2: auto_compact]
                  Save full transcript to .transcripts/
                  Ask LLM to summarize conversation.
                  Replace all messages with [summary].
                        |
                        v
                [Layer 3: compact tool]
                  Model calls compact -> immediate summarization.
                  Same as auto, triggered manually.

Key insight: "The agent can forget strategically and keep working forever."
"""

import json
import os
import subprocess
import time
from pathlib import Path

from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv(override=True)

if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

WORKDIR = Path.cwd()
client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"))
MODEL = os.environ["MODEL_ID"]

SYSTEM = f"You are a coding agent at {WORKDIR}. Use tools to solve tasks."

# 建议调小以测试自动压缩的功能，经验值 20000
THRESHOLD = 8000
TRANSCRIPT_DIR = WORKDIR / ".transcripts"
KEEP_RECENT = 3
# 工具调用结果需要保留的工具名称列表
PRESERVE_RESULT_TOOLS = {"read_file"}


# 粗略估算 token 数 的方法
def estimate_tokens(messages: list) -> int:
    """Rough token count: ~4 chars per token."""
    return len(str(messages)) // 4


# -- Layer 1: micro_compact - replace old tool results with placeholders --
def micro_compact(messages: list) -> list:
    # Collect (msg_index, part_index, tool_result_dict) for all tool_result entries
    tool_results = []
    # 循环消息列表
    for msg_idx, msg in enumerate(messages):
        # 过滤出用户消息
        if msg["role"] == "user" and isinstance(msg.get("content"), list):
            # 循环用户消息内容
            for part_idx, part in enumerate(msg["content"]):
                # 过滤出工具调用结果
                if isinstance(part, dict) and part.get("type") == "tool_result":
                    tool_results.append((msg_idx, part_idx, part))
    # 如果工具调用结果数量小于等于KEEP_RECENT，直接返回原始消息列表
    if len(tool_results) <= KEEP_RECENT:
        return messages
    # Find tool_name for each result by matching tool_use_id in prior assistant messages
    # 从助手消息中（assistant）提取工具调用结果的工具名称和id
    tool_name_map = {}
    # 循环消息列表
    # 过滤出助手消息
    for msg in messages:
        if msg["role"] == "assistant":
            content = msg.get("content", [])
            if isinstance(content, list):
                for block in content:
                    if hasattr(block, "type") and block.type == "tool_use":
                        tool_name_map[block.id] = block.name
    # Clear old results (keep last KEEP_RECENT). Preserve read_file outputs because
    # they are reference material; compacting them forces the agent to re-read files.
    # 过滤出要清除的工具调用结果，取“除了最后 KEEP_RECENT 个元素之外”的前面所有元素，赋值给 to_clear
    # 保留最近的若干条结果（user），其余的准备清理
    to_clear = tool_results[:-KEEP_RECENT]
    for _, _, result in to_clear:
        # 过滤出工具调用结果内容为字符串且长度大于100的元素
        if not isinstance(result.get("content"), str) or len(result["content"]) <= 100:
            continue
        tool_id = result.get("tool_use_id", "")
        tool_name = tool_name_map.get(tool_id, "unknown")
        # 如果工具名称在需要保留的工具名称列表中，跳过
        if tool_name in PRESERVE_RESULT_TOOLS:
            continue
        result["content"] = f"[Previous: used {tool_name}]"
    # 返回原始对象，里面的content已经被修改
    return messages


# -- Layer 2: auto_compact - save transcript, summarize, replace messages --
def auto_compact(messages: list) -> list:
    # Save full transcript to disk
    TRANSCRIPT_DIR.mkdir(exist_ok=True)
    # jsonl示例
    # {"role":"user","content":"hi"}
    # {"role":"assistant","content":"hello"}
    # {"role":"user","content":"继续"}
    transcript_path = TRANSCRIPT_DIR / f"transcript_{int(time.time())}.jsonl"
    with open(transcript_path, "w") as f:
        for msg in messages:
            # 当对象里有 JSON 不认识的类型（比如 datetime 、某些自定义对象）时，转成字符串，避免报错 TypeError: not JSON serializable 。
            f.write(json.dumps(msg, default=str) + "\n")
    print(f"\033[36m[transcript saved: {transcript_path}]\033[0m")
    # Ask LLM to summarize，拿最近的上下文进行压缩
    conversation_text = json.dumps(messages, default=str)[-80000:]
    response = client.messages.create(
        model=MODEL,
        messages=[
            {
                "role": "user",
                "content": "Summarize this conversation for continuity. Include: "
                "1) What was accomplished, 2) Current state, 3) Key decisions made. "
                "Be concise but preserve critical details.\n\n" + conversation_text,
            }
        ],
        max_tokens=2000,
    )
    summary = next(
        (block.text for block in response.content if hasattr(block, "text")), ""
    )
    if not summary:
        summary = "No summary generated."
    # Replace all messages with compressed summary
    return [
        {
            "role": "user",
            "content": f"[Conversation compressed. Transcript: {transcript_path}]\n\n{summary}",
        },
    ]


# -- Tool implementations --
def safe_path(p: str) -> Path:
    path = (WORKDIR / p).resolve()
    if not path.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {p}")
    return path


def run_bash(command: str) -> str:
    dangerous = ["rm -rf /", "sudo", "shutdown", "reboot", "> /dev/"]
    if any(d in command for d in dangerous):
        return "Error: Dangerous command blocked"
    try:
        r = subprocess.run(
            command,
            shell=True,
            cwd=WORKDIR,
            capture_output=True,
            text=True,
            timeout=120,
        )
        out = (r.stdout + r.stderr).strip()
        return out[:50000] if out else "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Timeout (120s)"


def run_read(path: str, limit: int = None) -> str:
    try:
        lines = safe_path(path).read_text().splitlines()
        if limit and limit < len(lines):
            lines = lines[:limit] + [f"... ({len(lines) - limit} more)"]
        return "\n".join(lines)[:50000]
    except Exception as e:
        return f"Error: {e}"


def run_write(path: str, content: str) -> str:
    try:
        fp = safe_path(path)
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content)
        return f"Wrote {len(content)} bytes"
    except Exception as e:
        return f"Error: {e}"


def run_edit(path: str, old_text: str, new_text: str) -> str:
    try:
        fp = safe_path(path)
        content = fp.read_text()
        if old_text not in content:
            return f"Error: Text not found in {path}"
        fp.write_text(content.replace(old_text, new_text, 1))
        return f"Edited {path}"
    except Exception as e:
        return f"Error: {e}"


TOOL_HANDLERS = {
    "bash": lambda **kw: run_bash(kw["command"]),
    "read_file": lambda **kw: run_read(kw["path"], kw.get("limit")),
    "write_file": lambda **kw: run_write(kw["path"], kw["content"]),
    "edit_file": lambda **kw: run_edit(kw["path"], kw["old_text"], kw["new_text"]),
    "compact": lambda **kw: "Manual compression requested.",
}

TOOLS = [
    {
        "name": "bash",
        "description": "Run a shell command.",
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
    {
        "name": "read_file",
        "description": "Read file contents.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write content to file.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": "Replace exact text in file.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
            },
            "required": ["path", "old_text", "new_text"],
        },
    },
    {
        "name": "compact",
        "description": "Trigger manual conversation compression.",
        "input_schema": {
            "type": "object",
            "properties": {
                "focus": {
                    "type": "string",
                    "description": "What to preserve in the summary",
                }
            },
        },
    },
]


def agent_loop(messages: list):
    while True:
        # Layer 1: micro_compact before each LLM call
        # 副作用函数
        micro_compact(messages)
        # Layer 2: auto_compact if token estimate exceeds threshold
        if estimate_tokens(messages) > THRESHOLD:
            print("\033[36m[自动压缩：auto_compact triggered]\033[0m")
            # 副作用函数，会对外层的history列表进行修改，因为他们指向同一地址，最终压缩之后只有这一个item了，历史全部写入了文件中
            messages[:] = auto_compact(messages)
        response = client.messages.create(
            model=MODEL,
            system=SYSTEM,
            messages=messages,
            tools=TOOLS,
            max_tokens=8000,
        )
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            return
        results = []
        manual_compact = False
        for block in response.content:
            if block.type == "tool_use":
                if block.name == "compact":
                    manual_compact = True
                    output = "Compressing..."
                else:
                    handler = TOOL_HANDLERS.get(block.name)
                    try:
                        output = (
                            handler(**block.input)
                            if handler
                            else f"Unknown tool: {block.name}"
                        )
                    except Exception as e:
                        output = f"Error: {e}"
                print(f"\033[35m>命令名称：\033[0m {block.name}")
                print(f"\033[33m>命令参数：\033[0m {block.input}")
                output_text = str(output)
                preview_limit = 400
                if len(output_text) > preview_limit:
                    omitted_chars = len(output_text) - preview_limit
                    output_preview = (
                        f"{output_text[:preview_limit]}"
                        f"\n...（已省略 \033[31m{omitted_chars}\033[0m 个字符）"
                    )
                else:
                    output_preview = output_text
                print(f"\033[32m>命令输出：\033[0m {output_preview}")
                print()
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": str(output),
                    }
                )
        messages.append({"role": "user", "content": results})
        # Layer 3: manual compact triggered by the compact tool
        if manual_compact:
            # 一般工具不会手动返回这个工具调用，需要手动触发压缩功能
            print("\033[36m[工具手动压缩：manual compact]\033[0m")
            messages[:] = auto_compact(messages)
          #   手动结束循环：
          #     这样做通常有三个目的：
          #     - 避免同一轮里“先产出 compact 工具结果 + 再立刻用新摘要继续跑”导致状态混乱或重复响应。
          #     - 保证压缩后会话边界清晰：当前轮到此结束，下一轮从摘要后的 messages 重新开始。
          #     - 避免额外一次模型调用开销（当前函数是 while True ，不 return 会继续下一轮调用）。
          #     - 自动压缩路径没有 return 因为它发生在“本轮调用模型之前”，压完正好继续当前轮就行；手动压缩发生在“处理完工具结果之后”，时机不同，所以直接结束当前轮更干净。
            return


if __name__ == "__main__":
    history = []
    while True:
        try:
            query = input("\033[36ms06 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break
        history.append({"role": "user", "content": query})
        agent_loop(history)
        response_content = history[-1]["content"]
        if isinstance(response_content, list):
            for block in response_content:
                if hasattr(block, "text"):
                    print(
                        f"\033[36m 模型最终输出：类型是{block.type}\033[0m 文本是: {block.text}"
                    )
        print()
