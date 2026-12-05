import html
import re
from dataclasses import dataclass
from typing import Any

import requests

DEFAULT_BASE_URL = "https://moodle.siriusuniversity.ru"
_TAG_RE = re.compile(r"<[^>]+>")
_FENCED_CODE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)[ \t]*\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)


def strip_html(text: str) -> str:
    """Convert Moodle message HTML (e.g. <p>...</p>) to plain text."""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>\s*<p[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(pre|li|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = _TAG_RE.sub("", text)
    return html.unescape(text).strip()


def _format_prose_html(text: str) -> str:
    """Format non-code-block Markdown prose into Moodle-safe HTML."""
    inline_tokens: list[str] = []

    def _save_inline(match: re.Match[str]) -> str:
        idx = len(inline_tokens)
        inline_tokens.append(f"<code>{html.escape(match.group(1))}</code>")
        return f"\x00INLINE{idx}\x00"

    text = _INLINE_CODE_RE.sub(_save_inline, text)
    text = html.escape(text)
    text = _HEADING_RE.sub(r"<strong>\1</strong>", text)
    text = _BOLD_RE.sub(r"<strong>\1</strong>", text)

    for idx, token in enumerate(inline_tokens):
        text = text.replace(f"\x00INLINE{idx}\x00", token)

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text.strip()) if p.strip()]
    return "".join(f"<p>{p.replace(chr(10), '<br />')}</p>" for p in paragraphs)


def markdown_to_moodle_html(text: str) -> str:
    """Convert Markdown (including fenced code blocks) to Moodle-safe HTML."""
    parts: list[str] = []
    last_end = 0

    for match in _FENCED_CODE_RE.finditer(text):
        before = text[last_end : match.start()]
        if before.strip():
            parts.append(_format_prose_html(before))

        lang = match.group(1).strip()
        code = match.group(2).rstrip("\n")
        escaped_code = html.escape(code)
        if lang:
            parts.append(f"<p><strong>{html.escape(lang)}:</strong></p><pre><code>{escaped_code}</code></pre>")
        else:
            parts.append(f"<pre><code>{escaped_code}</code></pre>")
        last_end = match.end()

    tail = text[last_end:]
    if tail.strip():
        parts.append(_format_prose_html(tail))

    return "".join(parts) if parts else f"<p>{html.escape(text)}</p>"


@dataclass
class MoodleMessage:
    id: int
    userid_from: int
    text_html: str
    text: str
    time_created: int


class MoodleSelfChatClient:
    """Client for reading and writing messages in Moodle's self-conversation ('Личное пространство')."""

    def __init__(
        self,
        moodle_session: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.cookies.set("MoodleSession", moodle_session)
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                )
            }
        )
        self.sesskey: str | None = None
        self.userid: int | None = None
        self.conversation_id: int | None = None

    def set_session(self, new_session: str) -> tuple[str, int]:
        """Hot-swap MoodleSession cookie, verify it works, or roll back on failure."""
        cleaned = new_session.strip()
        if not cleaned:
            raise ValueError("Пустое значение MoodleSession.")

        old_cookie = self.session.cookies.get("MoodleSession")
        old_sesskey = self.sesskey
        old_userid = self.userid
        old_conv_id = self.conversation_id

        self.session.cookies.set("MoodleSession", cleaned)
        self.sesskey = None
        self.userid = None
        self.conversation_id = None

        try:
            sesskey, userid = self.init_session()
            self.get_self_conversation_id()
            return sesskey, userid
        except Exception:
            if old_cookie is not None:
                self.session.cookies.set("MoodleSession", old_cookie)
            self.sesskey = old_sesskey
            self.userid = old_userid
            self.conversation_id = old_conv_id
            raise

    def init_session(self) -> tuple[str, int]:
        """Fetch /my/courses.php to extract sesskey and userid and verify MoodleSession."""
        resp = self.session.get(f"{self.base_url}/my/courses.php", timeout=self.timeout, allow_redirects=True)
        resp.raise_for_status()

        if "/login/" in resp.url:
            raise RuntimeError("MoodleSession is invalid or expired (redirected to login page).")

        sesskey_match = re.search(r'"sesskey"\s*:\s*"([^"]+)"', resp.text)
        if not sesskey_match:
            raise RuntimeError("Could not find sesskey in Moodle page HTML.")
        self.sesskey = sesskey_match.group(1)

        userid_match = re.search(r'data-userid="(\d+)"', resp.text)
        if not userid_match:
            userid_match = re.search(r'"userid"\s*:\s*(\d+)', resp.text)
        if not userid_match:
            raise RuntimeError("Could not find userid in Moodle page HTML.")
        self.userid = int(userid_match.group(1))

        return self.sesskey, self.userid

    def call_ajax(self, methodname: str, args: dict[str, Any]) -> Any:
        """Call a Moodle /lib/ajax/service.php method."""
        if not self.sesskey:
            self.init_session()

        resp = self.session.post(
            f"{self.base_url}/lib/ajax/service.php",
            params={"sesskey": self.sesskey, "info": methodname},
            json=[{"index": 0, "methodname": methodname, "args": args}],
            timeout=self.timeout,
        )
        resp.raise_for_status()
        payload = resp.json()

        if not isinstance(payload, list) or not payload:
            raise RuntimeError(f"Unexpected Moodle response: {payload}")

        item = payload[0]
        if item.get("error"):
            exc = item.get("exception") or item
            raise RuntimeError(f"Moodle AJAX error in {methodname}: {exc}")

        return item["data"]

    def get_self_conversation_id(self) -> int:
        """Resolve and cache the user's self-conversation ID."""
        if self.conversation_id is not None:
            return self.conversation_id
        if self.userid is None:
            self.init_session()

        data = self.call_ajax(
            "core_message_get_self_conversation",
            {
                "userid": self.userid,
                "messagelimit": 1,
                "messageoffset": 0,
                "newestmessagesfirst": True,
            },
        )
        self.conversation_id = int(data["id"])
        return self.conversation_id

    def get_messages(self, limit: int = 20, offset: int = 0) -> list[MoodleMessage]:
        """Fetch messages from the self-conversation, ordered oldest-to-newest."""
        conv_id = self.get_self_conversation_id()
        data = self.call_ajax(
            "core_message_get_conversation_messages",
            {
                "currentuserid": self.userid,
                "convid": conv_id,
                "limitfrom": offset,
                "limitnum": limit,
                "newest": True,
            },
        )
        raw_messages = data.get("messages", [])
        messages = [
            MoodleMessage(
                id=int(m["id"]),
                userid_from=int(m["useridfrom"]),
                text_html=m["text"],
                text=strip_html(m["text"]),
                time_created=int(m["timecreated"]),
            )
            for m in raw_messages
        ]
        messages.sort(key=lambda m: m.id)
        return messages

    def send_message(self, text: str, textformat: int = 0) -> MoodleMessage:
        """Send a message to the self-conversation and return the created message.

        textformat: 0=FORMAT_MOODLE, 1=FORMAT_HTML, 2=FORMAT_PLAIN, 4=FORMAT_MARKDOWN.
        """
        conv_id = self.get_self_conversation_id()
        msg_payload: dict[str, Any] = {"text": text}
        if textformat:
            msg_payload["textformat"] = textformat
        data = self.call_ajax(
            "core_message_send_messages_to_conversation",
            {
                "conversationid": conv_id,
                "messages": [msg_payload],
            },
        )
        m = data[0]
        return MoodleMessage(
            id=int(m["id"]),
            userid_from=int(m["useridfrom"]),
            text_html=m["text"],
            text=strip_html(m["text"]),
            time_created=int(m["timecreated"]),
        )
