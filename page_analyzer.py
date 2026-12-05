import argparse
from dataclasses import dataclass
from html.parser import HTMLParser
import os
import re
from urllib.parse import urljoin, urlparse

import requests

from moodle_client import MoodleSelfChatClient

DEFAULT_MAX_CHARS = 16000

_SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer"}
_SKIP_IDS = {"nav-drawer", "page-footer", "footnote"}
_BLOCK_TAGS = {"p", "div", "section", "article", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


@dataclass(frozen=True)
class PageContent:
    """Extracted text content from a web/Moodle page."""

    url: str
    title: str
    text: str
    truncated: bool = False


class _MoodleHTMLParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title_parts: list[str] = []
        self._in_title = False

        self._skip_depth = 0
        self._main_depth = 0
        self._has_main = False
        self._pre_depth = 0

        self._main_chunks: list[str] = []
        self._all_chunks: list[str] = []

        self._current_href: str | None = None
        self._link_text: list[str] = []

    def _emit(self, chunk: str) -> None:
        if self._has_main and self._main_depth > 0:
            self._main_chunks.append(chunk)
        self._all_chunks.append(chunk)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "br" and self._skip_depth == 0:
            self._emit("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "title":
            self._in_title = True
            return

        if t in _VOID_TAGS:
            if t == "br" and self._skip_depth == 0:
                self._emit("\n")
            return

        if self._skip_depth > 0:
            self._skip_depth += 1
            return

        elem_id = attr_map.get("id", "").lower()
        role = attr_map.get("role", "").lower()
        if t in _SKIP_TAGS or elem_id in _SKIP_IDS:
            self._skip_depth = 1
            return

        if not self._has_main and (elem_id == "region-main" or role == "main" or t == "main"):
            self._has_main = True
            self._main_depth = 1
        elif self._main_depth > 0:
            self._main_depth += 1

        if t == "pre":
            self._pre_depth += 1
            self._emit("\n```\n")
        elif t == "li":
            self._emit("\n- ")
        elif t in {"td", "th"}:
            self._emit(" | ")
        elif t in _BLOCK_TAGS:
            self._emit("\n")
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.startswith("#") and not href.startswith("javascript:"):
                self._current_href = urljoin(self.base_url, href)
                self._link_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        if t == "title":
            self._in_title = False
            return

        if self._skip_depth > 0:
            self._skip_depth -= 1
            return

        if t == "pre" and self._pre_depth > 0:
            self._pre_depth -= 1
            self._emit("\n```\n")
        elif t in _BLOCK_TAGS:
            self._emit("\n")
        elif t == "a" and self._current_href is not None:
            label = "".join(self._link_text).strip()
            if "pluginfile.php" in self._current_href or "/mod/resource/" in self._current_href:
                self._emit(f" ({self._current_href})")
            elif label and label.startswith("http"):
                pass
            self._current_href = None
            self._link_text = []

        if self._main_depth > 0:
            self._main_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth > 0:
            return
        if self._current_href is not None:
            self._link_text.append(data)
        if self._pre_depth > 0:
            self._emit(data)
        else:
            collapsed = re.sub(r"[ \t\r\n]+", " ", data)
            if collapsed:
                self._emit(collapsed)

    def get_title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()

    def get_text(self) -> str:
        chunks = self._main_chunks if self._main_chunks else self._all_chunks
        raw = "".join(chunks)
        lines = [line.rstrip() for line in raw.splitlines()]
        cleaned = "\n".join(lines)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()


def extract_page_content(html_text: str, url: str, max_chars: int = DEFAULT_MAX_CHARS) -> PageContent:
    """Parse HTML into a clean PageContent object, focusing on Moodle's main content area."""
    parser = _MoodleHTMLParser(base_url=url)
    parser.feed(html_text)
    parser.close()

    title = parser.get_title()
    text = parser.get_text()
    truncated = False
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "\n\n[...содержимое обрезано из-за ограничения длины...]"
        truncated = True

    return PageContent(url=url, title=title, text=text, truncated=truncated)


def fetch_and_extract_page(
    url: str,
    moodle_client: MoodleSelfChatClient | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    timeout: float = 20.0,
) -> PageContent:
    """Fetch a URL (using MoodleSession only for the Moodle host) and extract its text."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Некорректная ссылка: {url}")

    use_moodle_session = False
    if moodle_client is not None:
        moodle_host = urlparse(moodle_client.base_url).netloc.lower()
        if parsed.netloc.lower() == moodle_host:
            use_moodle_session = True

    if use_moodle_session and moodle_client is not None:
        resp = moodle_client.session.get(url, timeout=timeout, allow_redirects=True)
    else:
        resp = requests.get(
            url,
            timeout=timeout,
            allow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0"},
        )

    resp.raise_for_status()
    if use_moodle_session and "login/index.php" in resp.url:
        raise RuntimeError("MoodleSession истекла или недействительна (редирект на страницу входа).")

    return extract_page_content(resp.text, resp.url, max_chars=max_chars)


def build_vp_prompt(page: PageContent, instruction: str | None = None) -> str:
    """Build an AI prompt containing the extracted page content and user instruction."""
    task = (
        instruction.strip()
        if instruction and instruction.strip()
        else (
            "Ответь максимально кратко: без длинных рассуждений и воды, "
            "только суть — готовые ответы/решения по заданиям или краткое описание того, что есть на странице."
        )
    )
    title_line = f"Заголовок: {page.title}\n" if page.title else ""
    return (
        f"Страница: {page.url}\n"
        f"{title_line}\n"
        f"Содержимое страницы:\n"
        f"---\n{page.text}\n---\n\n"
        f"Задача: {task}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch and extract content from a Moodle/web page")
    parser.add_argument("url", help="URL страницы")
    parser.add_argument("--session", default=os.getenv("MOODLE_SESSION"), help="MoodleSession cookie")
    parser.add_argument("--base-url", default=os.getenv("MOODLE_BASE_URL", "https://moodle.siriusuniversity.ru"))
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    args = parser.parse_args()

    client = MoodleSelfChatClient(args.session, base_url=args.base_url) if args.session else None
    page = fetch_and_extract_page(args.url, moodle_client=client, max_chars=args.max_chars)
    print(f"Title: {page.title}")
    print(f"URL: {page.url}")
    print(f"Truncated: {page.truncated}")
    print("-" * 40)
    print(page.text)


if __name__ == "__main__":
    main()
