import html
import re
from dataclasses import dataclass
from typing import Any

import requests

DEFAULT_BASE_URL = "https://moodle.siriusuniversity.ru"
_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(text: str) -> str:
    """Convert Moodle message HTML (e.g. <p>...</p>) to plain text."""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>\s*<p[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = _TAG_RE.sub("", text)
    return html.unescape(text).strip()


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

    def send_message(self, text: str) -> MoodleMessage:
        """Send a message to the self-conversation and return the created message."""
        conv_id = self.get_self_conversation_id()
        data = self.call_ajax(
            "core_message_send_messages_to_conversation",
            {
                "conversationid": conv_id,
                "messages": [{"text": text}],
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
