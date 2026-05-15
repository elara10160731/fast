from pathlib import Path
import zipfile
import shutil

project_name = "ticket_agent_github"

files = {
    "app.py": r'''import json
import re
import sqlite3
import uuid
from datetime import datetime
from typing import Optional, Dict, Any, List

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel


DB_FILE = "ticket_agent.db"


def get_conn():
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        state TEXT NOT NULL,
        slot_data TEXT NOT NULL,
        current_ticket_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        title TEXT NOT NULL,
        category TEXT,
        description TEXT,
        priority TEXT,
        contact TEXT,
        department TEXT,
        status TEXT NOT NULL,
        assignee TEXT,
        resolution TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS ticket_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket_id TEXT NOT NULL,
        action TEXT NOT NULL,
        message TEXT,
        operator TEXT,
        created_at TEXT NOT NULL
    )
    """)

    conn.commit()
    conn.close()


class ChatRequest(BaseModel):
    user_id: str
    session_id: Optional[str] = None
    message: str


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    state: str
    current_ticket_id: Optional[str] = None
    data: Optional[Dict[str, Any]] = None


class UpdateTicketRequest(BaseModel):
    ticket_id: str
    assignee: Optional[str] = None
    status: Optional[str] = None
    resolution: Optional[str] = None


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def new_session(user_id: str) -> Dict[str, Any]:
    session_id = str(uuid.uuid4())
    session = {
        "session_id": session_id,
        "user_id": user_id,
        "state": "IDLE",
        "slot_data": {},
        "current_ticket_id": None,
        "created_at": now_str(),
        "updated_at": now_str(),
    }
    save_session(session)
    return session


def get_session(session_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
    row = cur.fetchone()
    conn.close()
    if not row:
        return None
    return {
        "session_id": row["session_id"],
        "user_id": row["user_id"],
        "state": row["state"],
        "slot_data": json.loads(row["slot_data"]),
        "current_ticket_id": row["current_ticket_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def save_session(session: Dict[str, Any]):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
    INSERT OR REPLACE INTO sessions (
        session_id, user_id, state, slot_data, current_ticket_id, created_at, updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        session["session_id"],
        session["user_id"],
        session["state"],
        json.dumps(session["slot_data"], ensure_ascii=False),
        session["current_ticket_id"],
        session["created_at"],
        session["updated_at"],
    ))
    conn.commit()
    conn.close()


def reset_session(session: Dict[str, Any]):
    session["state"] = "IDLE"
    session["slot_data"] = {}
    session["current_ticket_id"] = None
    session["updated_at"] = now_str()
    save_session(session)


def create_ticket(user_id: str, slot_data: Dict[str, Any]) -> str:
    ticket_id = "TK" + datetime.now().strftime("%Y%m%d%H%M%S")
    title = slot_data.get("title", "未命名问题")
    category = slot_data.get("category", "")
    description = slot_data.get("description", "")
    priority = slot_data.get("priority", "中")
    contact = slot_data.get("contact", "")
    department = slot_data.get("department", "")
    assignee = auto_assign(category)
    status = "待处理"
    created_at = now_str()

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
    INSERT INTO tickets (
        ticket_id, user_id, title, category, description, priority,
        contact, department, status, assignee, resolution, created_at, updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        ticket_id, user_id, title, category, description, priority,
        contact, department, status, assignee, "", created_at, created_at
    ))
    conn.commit()
    conn.close()

    add_ticket_log(ticket_id, "CREATE", f"工单已创建，并自动分配给 {assignee}", "system")
    return ticket_id


def auto_assign(category: str) -> str:
    mapping = {
        "网络": "网络组",
        "软件": "应用支持组",
        "硬件": "桌面运维组",
        "账号": "IAM组",
        "权限": "IAM组",
        "其他": "服务台",
    }
    return mapping.get(category, "服务台")


def add_ticket_log(ticket_id: str, action: str, message: str, operator: str = "system"):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
    INSERT INTO ticket_logs (ticket_id, action, message, operator, created_at)
    VALUES (?, ?, ?, ?, ?)
    """, (ticket_id, action, message, operator, now_str()))
    conn.commit()
    conn.close()


def get_ticket(ticket_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,))
    row = cur.fetchone()
    conn.close()
    if not row:
        return None
    return dict(row)


def update_ticket(ticket_id: str, assignee=None, status=None, resolution=None):
    ticket = get_ticket(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")

    assignee = assignee if assignee is not None else ticket["assignee"]
    status = status if status is not None else ticket["status"]
    resolution = resolution if resolution is not None else ticket["resolution"]

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
    UPDATE tickets
    SET assignee = ?, status = ?, resolution = ?, updated_at = ?
    WHERE ticket_id = ?
    """, (assignee, status, resolution, now_str(), ticket_id))
    conn.commit()
    conn.close()

    add_ticket_log(ticket_id, "UPDATE", f"更新工单状态为 {status}", "admin")


def list_user_tickets(user_id: str, limit: int = 5) -> List[Dict[str, Any]]:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
    SELECT * FROM tickets
    WHERE user_id = ?
    ORDER BY created_at DESC
    LIMIT ?
    """, (user_id, limit))
    rows = cur.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_ticket_logs(ticket_id: str) -> List[Dict[str, Any]]:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
    SELECT * FROM ticket_logs
    WHERE ticket_id = ?
    ORDER BY id ASC
    """, (ticket_id,))
    rows = cur.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def extract_ticket_id(text: str) -> Optional[str]:
    match = re.search(r"(TK\d{14})", text)
    return match.group(1) if match else None


def parse_priority(text: str) -> Optional[str]:
    if "紧急" in text or "高优" in text or "高优先级" in text:
        return "高"
    if "低优" in text or "低优先级" in text:
        return "低"
    if "中" in text:
        return "中"
    return None


def parse_category(text: str) -> Optional[str]:
    if any(k in text for k in ["网络", "wifi", "WiFi", "WIFI", "VPN", "断网"]):
        return "网络"
    if any(k in text for k in ["软件", "系统", "应用", "打不开", "报错", "Office"]):
        return "软件"
    if any(k in text for k in ["电脑", "打印机", "硬件", "键盘", "显示器"]):
        return "硬件"
    if any(k in text for k in ["账号", "登录", "密码", "权限", "访问不了"]):
        return "账号"
    return None


def parse_contact(text: str) -> Optional[str]:
    phone_match = re.search(r"1\d{10}", text)
    if phone_match:
        return phone_match.group(0)
    return None


def has_create_intent(text: str) -> bool:
    keywords = ["报修", "提工单", "提交工单", "创建工单", "有问题", "故障", "无法", "不能", "报障"]
    return any(k in text for k in keywords)


def has_query_intent(text: str) -> bool:
    keywords = ["查工单", "工单状态", "查询工单", "进度", "状态", "看看工单"]
    return any(k in text for k in keywords)


def has_urge_intent(text: str) -> bool:
    keywords = ["催办", "催一下", "尽快", "加急", "帮我催"]
    return any(k in text for k in keywords)


def is_confirm_yes(text: str) -> bool:
    yes_words = ["是", "对", "确认", "可以", "没问题", "满意", "关闭吧", "同意", "已解决"]
    return any(w in text for w in yes_words)


def is_confirm_no(text: str) -> bool:
    no_words = ["否", "不", "没有", "未解决", "不满意", "还有问题", "不能关闭", "没修好"]
    return any(w in text for w in no_words)


def format_ticket(ticket: Dict[str, Any]) -> str:
    return (
        f"工单号：{ticket['ticket_id']}\n"
        f"标题：{ticket['title']}\n"
        f"类别：{ticket['category']}\n"
        f"优先级：{ticket['priority']}\n"
        f"状态：{ticket['status']}\n"
        f"负责人：{ticket['assignee']}\n"
        f"处理结果：{ticket['resolution'] or '暂无'}\n"
        f"更新时间：{ticket['updated_at']}"
    )


def handle_message(session: Dict[str, Any], message: str) -> Dict[str, Any]:
    msg = message.strip()
    state = session["state"]
    slots = session["slot_data"]

    if extract_ticket_id(msg):
        tid = extract_ticket_id(msg)
        ticket = get_ticket(tid)
        if ticket:
            return {
                "reply": format_ticket(ticket),
                "state": state,
                "current_ticket_id": session["current_ticket_id"],
                "data": ticket
            }

    if has_query_intent(msg) and state == "IDLE":
        tickets = list_user_tickets(session["user_id"])
        if not tickets:
            return {
                "reply": "你当前没有历史工单。若要新建工单，请直接描述你的问题。",
                "state": state,
                "current_ticket_id": None,
                "data": {}
            }
        lines = ["你最近的工单如下："]
        for t in tickets:
            lines.append(f"- {t['ticket_id']} | {t['title']} | 状态：{t['status']} | 负责人：{t['assignee']}")
        return {
            "reply": "\n".join(lines),
            "state": state,
            "current_ticket_id": None,
            "data": {"tickets": tickets}
        }

    if has_urge_intent(msg):
        tid = extract_ticket_id(msg) or session.get("current_ticket_id")
        if not tid:
            return {
                "reply": "请提供要催办的工单号，例如：催办 TK20250101123045",
                "state": state,
                "current_ticket_id": session["current_ticket_id"],
                "data": {}
            }
        ticket = get_ticket(tid)
        if not ticket:
            return {
                "reply": f"未找到工单 {tid}。",
                "state": state,
                "current_ticket_id": session["current_ticket_id"],
                "data": {}
            }
        add_ticket_log(tid, "URGE", "用户发起催办", session["user_id"])
        return {
            "reply": f"已为工单 {tid} 发起催办，当前负责人：{ticket['assignee']}，当前状态：{ticket['status']}。",
            "state": state,
            "current_ticket_id": tid,
            "data": ticket
        }

    if state == "IDLE":
        if has_create_intent(msg):
            slots["title"] = msg[:30]
            slots["category"] = parse_category(msg)
            slots["priority"] = parse_priority(msg)
            contact = parse_contact(msg)
            if contact:
                slots["contact"] = contact
            session["slot_data"] = slots

            if not slots.get("category"):
                session["state"] = "COLLECT_CATEGORY"
                session["updated_at"] = now_str()
                save_session(session)
                return {
                    "reply": "我来帮你创建工单。请问问题类别是什么？可选：网络 / 软件 / 硬件 / 账号 / 其他",
                    "state": session["state"],
                    "current_ticket_id": None,
                    "data": slots
                }

            session["state"] = "COLLECT_DESCRIPTION"
            session["updated_at"] = now_str()
            save_session(session)
            return {
                "reply": "请详细描述一下问题现象、影响范围，以及是否有报错信息。",
                "state": session["state"],
                "current_ticket_id": None,
                "data": slots
            }
        else:
            return {
                "reply": "你好，我是工单助手。你可以直接描述故障，例如：我电脑连不上公司 WiFi，需要报修。也可以说：查询工单 / 催办工单。",
                "state": session["state"],
                "current_ticket_id": None,
                "data": {}
            }

    elif state == "COLLECT_CATEGORY":
        category = parse_category(msg)
        if not category:
            category = msg if msg in ["网络", "软件", "硬件", "账号", "其他", "权限"] else None
        if not category:
            return {
                "reply": "未识别到类别，请从以下选择一个：网络 / 软件 / 硬件 / 账号 / 其他",
                "state": state,
                "current_ticket_id": None,
                "data": slots
            }
        slots["category"] = "账号" if category == "权限" else category
        session["slot_data"] = slots
        session["state"] = "COLLECT_DESCRIPTION"
        session["updated_at"] = now_str()
        save_session(session)
        return {
            "reply": "请详细描述一下问题现象、影响范围，以及是否有报错信息。",
            "state": session["state"],
            "current_ticket_id": None,
            "data": slots
        }

    elif state == "COLLECT_DESCRIPTION":
        slots["description"] = msg
        if not slots.get("title"):
            slots["title"] = msg[:30]
        session["slot_data"] = slots
        session["state"] = "COLLECT_PRIORITY"
        session["updated_at"] = now_str()
        save_session(session)
        return {
            "reply": "请问优先级是？可选：高 / 中 / 低",
            "state": session["state"],
            "current_ticket_id": None,
            "data": slots
        }

    elif state == "COLLECT_PRIORITY":
        p = parse_priority(msg)
        if not p and msg in ["高", "中", "低"]:
            p = msg
        if not p:
            return {
                "reply": "请明确优先级：高 / 中 / 低",
                "state": state,
                "current_ticket_id": None,
                "data": slots
            }
        slots["priority"] = p
        session["slot_data"] = slots
        session["state"] = "COLLECT_CONTACT"
        session["updated_at"] = now_str()
        save_session(session)
        return {
            "reply": "请提供联系方式（手机号）或输入“跳过”。",
            "state": session["state"],
            "current_ticket_id": None,
            "data": slots
        }

    elif state == "COLLECT_CONTACT":
        if msg != "跳过":
            contact = parse_contact(msg)
            if not contact:
                return {
                    "reply": "请提供有效手机号，或输入“跳过”。",
                    "state": state,
                    "current_ticket_id": None,
                    "data": slots
                }
            slots["contact"] = contact

        session["slot_data"] = slots
        session["state"] = "CONFIRM_CREATE"
        session["updated_at"] = now_str()
        save_session(session)

        summary = (
            f"请确认是否创建工单：\n"
            f"标题：{slots.get('title', '')}\n"
            f"类别：{slots.get('category', '')}\n"
            f"描述：{slots.get('description', '')}\n"
            f"优先级：{slots.get('priority', '')}\n"
            f"联系方式：{slots.get('contact', '未提供')}\n"
            f"回复“确认”即可创建，回复“取消”放弃。"
        )
        return {
            "reply": summary,
            "state": session["state"],
            "current_ticket_id": None,
            "data": slots
        }

    elif state == "CONFIRM_CREATE":
        if is_confirm_yes(msg):
            tid = create_ticket(session["user_id"], slots)
            session["current_ticket_id"] = tid
            reply = f"工单已创建成功，单号：{tid}\n已自动分配给：{get_ticket(tid)['assignee']}\n你可以随时回复“查询工单 {tid}”查看进度。"
            reset_session(session)
            session["current_ticket_id"] = tid
            save_session(session)
            return {
                "reply": reply,
                "state": "IDLE",
                "current_ticket_id": tid,
                "data": get_ticket(tid)
            }
        elif "取消" in msg:
            reset_session(session)
            return {
                "reply": "已取消本次工单创建。如需重新提交，请直接描述你的问题。",
                "state": "IDLE",
                "current_ticket_id": None,
                "data": {}
            }
        else:
            return {
                "reply": "请回复“确认”创建工单，或回复“取消”放弃。",
                "state": state,
                "current_ticket_id": None,
                "data": slots
            }

    elif state == "WAIT_USER_CLOSE_CONFIRM":
        tid = session["current_ticket_id"]
        if not tid:
            reset_session(session)
            return {
                "reply": "当前没有待确认关闭的工单。",
                "state": "IDLE",
                "current_ticket_id": None,
                "data": {}
            }

        ticket = get_ticket(tid)
        if not ticket:
            reset_session(session)
            return {
                "reply": "工单不存在，流程已重置。",
                "state": "IDLE",
                "current_ticket_id": None,
                "data": {}
            }

        if is_confirm_yes(msg):
            update_ticket(tid, status="已关闭")
            add_ticket_log(tid, "CLOSE", "用户确认问题已解决，工单关闭", session["user_id"])
            reset_session(session)
            return {
                "reply": f"工单 {tid} 已关闭，感谢你的确认，本次工单已完成闭环。",
                "state": "IDLE",
                "current_ticket_id": tid,
                "data": get_ticket(tid)
            }
        elif is_confirm_no(msg):
            update_ticket(tid, status="处理中")
            add_ticket_log(tid, "REOPEN", "用户反馈问题未解决，工单重新打开", session["user_id"])
            reset_session(session)
            return {
                "reply": f"已将工单 {tid} 重新打开，并通知处理人员继续跟进。",
                "state": "IDLE",
                "current_ticket_id": tid,
                "data": get_ticket(tid)
            }
        else:
            return {
                "reply": "请回复“已解决/确认”来关闭工单，或回复“未解决/不满意”重新打开工单。",
                "state": state,
                "current_ticket_id": tid,
                "data": ticket
            }

    else:
        reset_session(session)
        return {
            "reply": "系统状态异常，已为你重置会话。请重新描述问题。",
            "state": "IDLE",
            "current_ticket_id": None,
            "data": {}
        }


app = FastAPI(title="多轮工单闭环 Agent")


@app.on_event("startup")
def startup():
    init_db()


@app.get("/")
def root():
    return {"message": "Ticket Agent is running"}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    session = None
    if req.session_id:
        session = get_session(req.session_id)
        if session and session["user_id"] != req.user_id:
            raise HTTPException(status_code=403, detail="session_id 与 user_id 不匹配")

    if not session:
        session = new_session(req.user_id)

    result = handle_message(session, req.message)
    latest_session = get_session(session["session_id"])

    return ChatResponse(
        session_id=session["session_id"],
        reply=result["reply"],
        state=latest_session["state"] if latest_session else result["state"],
        current_ticket_id=result.get("current_ticket_id"),
        data=result.get("data", {})
    )


@app.get("/ticket/{ticket_id}")
def ticket_detail(ticket_id: str):
    ticket = get_ticket(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")
    logs = get_ticket_logs(ticket_id)
    return {"ticket": ticket, "logs": logs}


@app.post("/admin/ticket/update")
def admin_update_ticket(req: UpdateTicketRequest):
    ticket = get_ticket(req.ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")

    update_ticket(
        ticket_id=req.ticket_id,
        assignee=req.assignee,
        status=req.status,
        resolution=req.resolution
    )

    if req.status == "待确认关闭":
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("""
        SELECT * FROM sessions
        WHERE user_id = ?
        ORDER BY updated_at DESC
        LIMIT 1
        """, (ticket["user_id"],))
        row = cur.fetchone()
        conn.close()

        if row:
            session = {
                "session_id": row["session_id"],
                "user_id": row["user_id"],
                "state": "WAIT_USER_CLOSE_CONFIRM",
                "slot_data": json.loads(row["slot_data"]),
                "current_ticket_id": req.ticket_id,
                "created_at": row["created_at"],
                "updated_at": now_str(),
            }
        else:
            session = new_session(ticket["user_id"])
            session["state"] = "WAIT_USER_CLOSE_CONFIRM"
            session["current_ticket_id"] = req.ticket_id
            session["updated_at"] = now_str()

        save_session(session)

    return {
        "message": "更新成功",
        "ticket": get_ticket(req.ticket_id)
    }


@app.get("/user/{user_id}/tickets")
def user_tickets(user_id: str):
    return {"tickets": list_user_tickets(user_id)}


@app.post("/admin/ticket/finish/{ticket_id}")
def admin_finish_and_wait_confirm(ticket_id: str):
    ticket = get_ticket(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")

    update_ticket(ticket_id, status="待确认关闭", resolution="问题已处理，请用户确认")
    add_ticket_log(ticket_id, "RESOLVED", "处理人员标记已解决，等待用户确认关闭", "admin")

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
    SELECT * FROM sessions
    WHERE user_id = ?
    ORDER BY updated_at DESC
    LIMIT 1
    """, (ticket["user_id"],))
    row = cur.fetchone()
    conn.close()

    if row:
        session = {
            "session_id": row["session_id"],
            "user_id": row["user_id"],
            "state": "WAIT_USER_CLOSE_CONFIRM",
            "slot_data": json.loads(row["slot_data"]),
            "current_ticket_id": ticket_id,
            "created_at": row["created_at"],
            "updated_at": now_str(),
        }
        save_session(session)
    else:
        session = new_session(ticket["user_id"])
        session["state"] = "WAIT_USER_CLOSE_CONFIRM"
        session["current_ticket_id"] = ticket_id
        session["updated_at"] = now_str()
        save_session(session)

    return {
        "message": f"工单 {ticket_id} 已进入待用户确认关闭状态。请通知用户回复“已解决”或“未解决”。"
    }
''',

    "requirements.txt": r'''fastapi==0.115.0
uvicorn==0.30.6
pydantic==2.9.2
''',

    "README.md": r'''# 多轮工单闭环 Agent

一个基于 **FastAPI + SQLite + 状态机** 的多轮工单闭环 Agent Demo。

## 功能
- 用户提报问题
- 多轮追问补全信息
- 创建工单
- 查询工单
- 催办工单
- 管理员更新状态
- 用户确认关闭 / 重新打开
- 完整工单闭环

## 技术栈
- Python 3.10+
- FastAPI
- SQLite
- Pydantic

## 快速启动

### 1. 安装依赖
```bash
pip install -r requirements.txt
