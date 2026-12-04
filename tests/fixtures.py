"""Builders for SYNTHETIC exports. No real user data is used anywhere in the test suite.

Shapes follow the documented export formats (see the parser module docstrings). Every
person, address and number below is invented; card and IBAN values are the public test
numbers that card networks and banks publish for examples.
"""

from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path
from typing import Any

T0 = 1735689600.0  # 2025-01-01T00:00:00Z
DAY = 86400.0


# --- ChatGPT ------------------------------------------------------------------------


def cg_node(
    node_id: str,
    parent: str | None,
    children: list[str],
    role: str | None,
    text: str = "",
    t: float | None = None,
    content_type: str = "text",
    **extra: Any,
) -> dict[str, Any]:
    message = None
    if role is not None:
        content: dict[str, Any] = {"content_type": content_type, "parts": [text]}
        if content_type == "user_editable_context":
            content = {"content_type": content_type, **extra.pop("context", {})}
        message = {
            "id": node_id,
            "author": {"role": role},
            "content": content,
            "create_time": t,
            "recipient": extra.pop("recipient", "all"),
            "metadata": extra.pop("metadata", {}),
        }
    return {"id": node_id, "parent": parent, "children": children, "message": message}


def cg_linear(
    conv_id: str, title: str, turns: list[tuple[str, str]], day: int = 0
) -> dict[str, Any]:
    """A conversation without branches. ``turns`` = [(role, text), ...]."""
    mapping = {"root": cg_node("root", None, [], None)}
    prev = "root"
    for i, (role, text) in enumerate(turns):
        nid = f"{conv_id}-n{i}"
        mapping[prev]["children"].append(nid)
        mapping[nid] = cg_node(nid, prev, [], role, text, T0 + day * DAY + i * 10)
        prev = nid
    return {
        "id": conv_id,
        "title": title,
        "create_time": T0 + day * DAY,
        "update_time": T0 + day * DAY + 600,
        "current_node": prev,
        "mapping": mapping,
    }


def cg_branched(current: str = "a2") -> dict[str, Any]:
    """User edited their message: two branches after the system root.

    root -> u1 -> a1                      (old branch)
              -> u1b -> a2 -> u3 -> a3   (new branch, edited prompt)
    """
    m = {
        "root": cg_node("root", None, ["sys"], None),
        "sys": cg_node("sys", "root", ["u1", "u1b"], "system", "You are ChatGPT.", T0),
        "u1": cg_node("u1", "sys", ["a1"], "user", "OLD prompt about cats", T0 + 1),
        "a1": cg_node("a1", "u1", [], "assistant", "OLD answer", T0 + 2),
        "u1b": cg_node("u1b", "sys", ["a2"], "user", "NEW prompt about dogs", T0 + 3),
        "a2": cg_node("a2", "u1b", ["u3"], "assistant", "NEW answer", T0 + 4),
        "u3": cg_node("u3", "a2", ["a3"], "user", "follow-up", T0 + 5),
        "a3": cg_node("a3", "u3", [], "assistant", "final answer", T0 + 6),
    }
    return {
        "id": "branchy",
        "title": "Branches",
        "create_time": T0,
        "update_time": T0 + 9,
        "current_node": current,
        "mapping": m,
    }


def write_chatgpt_zip(path: Path, conversations: list[dict[str, Any]], split: bool = False) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        if split:
            half = len(conversations) // 2 or 1
            z.writestr("conversations-000.json", json.dumps(conversations[:half]))
            z.writestr("conversations-001.json", json.dumps(conversations[half:]))
        else:
            z.writestr("conversations.json", json.dumps(conversations))
        z.writestr("user.json", json.dumps({"id": "user-synthetic"}))
        z.writestr("chat.html", "<html></html>")
    return path


# --- Claude -------------------------------------------------------------------------


def cl_message(
    uuid: str,
    sender: str,
    text: str,
    ts: str = "2025-03-01T10:00:00Z",
    blocks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "uuid": uuid,
        "sender": sender,
        "text": text,
        "content": blocks if blocks is not None else [{"type": "text", "text": text}],
        "created_at": ts,
        "updated_at": ts,
        "attachments": [],
        "files": [],
    }


def cl_conversation(
    uuid: str, name: str, messages: list[dict[str, Any]], created: str = "2025-03-01T10:00:00Z"
) -> dict[str, Any]:
    return {
        "uuid": uuid,
        "name": name,
        "summary": "",
        "created_at": created,
        "updated_at": created,
        "account": {"uuid": "acct-synthetic"},
        "chat_messages": messages,
    }


def write_claude_dir(
    root: Path,
    conversations: list[dict[str, Any]],
    memories: list[dict[str, Any]] | None = None,
    projects: list[dict[str, Any]] | None = None,
    per_file_projects: bool = False,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "conversations.json").write_text(json.dumps(conversations), encoding="utf-8")
    (root / "users.json").write_text(
        json.dumps([{"uuid": "acct-synthetic", "full_name": "Test Person"}])
    )
    if memories is not None:
        (root / "memories.json").write_text(json.dumps(memories), encoding="utf-8")
    if projects is not None:
        if per_file_projects:
            (root / "projects").mkdir(exist_ok=True)
            for p in projects:
                (root / "projects" / f"{p['uuid']}.json").write_text(json.dumps(p))
        else:
            (root / "projects.json").write_text(json.dumps(projects), encoding="utf-8")
    return root


# --- Microsoft Copilot (Privacy Dashboard CSV) ----------------------------------------

COPILOT_ACTIVITY_FIELDS = ["Conversation", "Time", "Author", "Message"]
COPILOT_CHAT_FIELDS = ["CreatedAt", "MessageContent", "Author", "ChatName"]


def write_copilot_csv(path: Path, rows: list[dict[str, str]], layout: str = "activity") -> Path:
    fields = COPILOT_ACTIVITY_FIELDS if layout == "activity" else COPILOT_CHAT_FIELDS
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_copilot_dir(
    root: Path,
    activity_rows: list[dict[str, str]] | None = None,
    chat_rows: list[dict[str, str]] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    if activity_rows is not None:
        write_copilot_csv(root / "copilot-activity-history.csv", activity_rows, "activity")
    if chat_rows is not None:
        write_copilot_csv(root / "copilot-chat-activity.csv", chat_rows, "chat")
    return root


# --- Gemini (Google Takeout, My Activity) ---------------------------------------------


def gm_details(conv: str, when: str, prompt: str, answer: str) -> dict[str, Any]:
    return {
        "header": "Gemini",
        "title": "Used Gemini Apps",
        "titleUrl": f"https://gemini.google.com/app/c/{conv}",
        "time": when,
        "products": ["Gemini Apps"],
        "details": [{"name": "Request", "value": prompt}, {"name": "Response", "value": answer}],
    }


def gm_prompted(conv: str | None, when: str, prompt: str, answer_html: str) -> dict[str, Any]:
    e: dict[str, Any] = {
        "header": "Gemini Apps",
        "title": f"Prompted {prompt}",
        "time": when,
        "products": ["Gemini Apps"],
        "safeHtmlItem": [{"html": answer_html}],
    }
    if conv:
        e["titleUrl"] = f"https://gemini.google.com/app/{conv}"
    return e


def gm_interaction(conv: str, when: str, prompt: str, answer: str) -> dict[str, Any]:
    request = json.dumps([[prompt, 0, None], ["en"], "rid_123"])
    response = json.dumps([None, [["rc_1", [answer]]], "x"])
    return {
        "header": "Gemini",
        "title": "Used Gemini Apps",
        "titleUrl": f"https://gemini.google.com/app/c/{conv}",
        "time": when,
        "products": ["Gemini Apps"],
        "userInteractions": [
            {"userInteraction": {"endpoint": 2, "request": request, "response": response}}
        ],
    }


def write_takeout(
    root: Path,
    entries: list[dict[str, Any]],
    filename: str = "MyActivity.json",
    folder: str = "Gemini Apps",
) -> Path:
    d = root / "Takeout" / "My Activity" / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / filename).write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    # Other Takeout products sit next to it and must be ignored.
    other = root / "Takeout" / "My Activity" / "Search"
    other.mkdir(parents=True, exist_ok=True)
    (other / "MyActivity.json").write_text(
        json.dumps(
            [
                {
                    "header": "Search",
                    "title": "Searched for weather",
                    "time": "2025-01-01T00:00:00Z",
                    "products": ["Search"],
                }
            ]
        )
    )
    return root / "Takeout"


# --- Shared story used by several tests ------------------------------------------------

STORY_EN = [
    (
        "Editor",
        [("user", "Remember that I use Neovim with LazyVim on macOS."), ("assistant", "Got it.")],
    ),
    (
        "Operator",
        [
            ("user", "I'm working on Lighthouse, a Kubernetes operator for batch jobs."),
            ("assistant", "Sounds fun."),
        ],
    ),
    (
        "Crash",
        [
            ("user", "My Lighthouse pods on Kubernetes keep crashing."),
            ("assistant", "Check the logs."),
        ],
    ),
    (
        "Charts",
        [
            ("user", "Write a Helm chart for Lighthouse on Kubernetes."),
            ("assistant", "Here it is."),
        ],
    ),
    (
        "Style",
        [("user", "From now on, always respond with short bullet points."), ("assistant", "Okay.")],
    ),
    (
        "Secrets",
        [
            ("user", "My email is jane.roe@example.org and card 4111 1111 1111 1111."),
            ("assistant", "Please don't share those."),
        ],
    ),
]

STORY_TR = [
    ("Tanışma", [("user", "Benim adım Deniz. İzmir'de yaşıyorum."), ("assistant", "Merhaba!")]),
    ("Kural", [("user", "Bundan sonra cevapları Türkçe yaz."), ("assistant", "Tamam.")]),
    ("Aile", [("user", "Eşim Elif hafta sonu geliyor, bunu unutma."), ("assistant", "Not aldım.")]),
    ("İş", [("user", "Veri mühendisi olarak çalışıyorum."), ("assistant", "Harika.")]),
]


def story(
    conversations: list[tuple[str, list[tuple[str, str]]]], prefix: str = "c", start_day: int = 0
) -> list[dict[str, Any]]:
    return [
        cg_linear(f"{prefix}{i}", title, turns, day=start_day + i)
        for i, (title, turns) in enumerate(conversations)
    ]
