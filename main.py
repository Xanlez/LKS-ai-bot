import argparse
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from ai_client import AIClient
from moodle_client import MoodleSelfChatClient

BOT_PREFIX = "[AI] "

AVAILABLE_MODELS: dict[str, tuple[str, str]] = {
    "1": ("gemini-3.5-flash-lite", "быстрая, макс. лимиты"),
    "2": ("gemini-3.8-flash", "умнее для кода и логики"),
}


def load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def format_ts(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def cmd_check(client: MoodleSelfChatClient, limit: int) -> None:
    conv_id = client.get_self_conversation_id()
    print(f"OK! userid={client.userid}, conversation_id={conv_id}, sesskey={client.sesskey}")
    messages = client.get_messages(limit=limit)
    print(f"\nПоследние {len(messages)} сообщений:")
    for msg in messages:
        print(f"  [{msg.id}] ({format_ts(msg.time_created)}) {msg.text}")


def cmd_send(client: MoodleSelfChatClient, text: str) -> None:
    sent = client.send_message(text)
    print(f"Отправлено: [{sent.id}] ({format_ts(sent.time_created)}) {sent.text}")


def cmd_echo(client: MoodleSelfChatClient, interval: float) -> None:
    conv_id = client.get_self_conversation_id()
    initial = client.get_messages(limit=1)
    last_seen_id = initial[-1].id if initial else 0
    sent_ids: set[int] = set()

    print(
        f"Слушаю self-chat (userid={client.userid}, conversation_id={conv_id}, "
        f"last_seen_id={last_seen_id})... Ctrl+C для выхода."
    )

    while True:
        try:
            messages = client.get_messages(limit=20)
            for msg in messages:
                if msg.id <= last_seen_id:
                    continue
                last_seen_id = msg.id

                if msg.id in sent_ids or msg.text.startswith(BOT_PREFIX):
                    continue

                print(f"[IN  #{msg.id}] {msg.text}")
                reply_text = f"{BOT_PREFIX}Получил: {msg.text}"
                sent = client.send_message(reply_text)
                sent_ids.add(sent.id)
                last_seen_id = max(last_seen_id, sent.id)
                print(f"[OUT #{sent.id}] {sent.text}")

        except KeyboardInterrupt:
            print("\nОстановлено.")
            break
        except Exception as exc:
            print(f"[WARN] {exc}", file=sys.stderr)

        time.sleep(interval)


def format_mod_status(active_model: str, stats: dict[str, dict[str, int | str | None]]) -> str:
    lines = [f"Текущая модель: {active_model}"]
    for idx, (model_id, desc) in AVAILABLE_MODELS.items():
        mark = " [активна]" if model_id == active_model else ""
        st = stats.get(model_id, {})
        reqs = st.get("requests", 0)
        tokens = st.get("tokens", 0)
        err = st.get("last_error")
        err_part = f" | ошибка: {err}" if err else ""
        lines.append(f"{idx}. {model_id} ({desc}){mark} — запросов: {reqs}, токенов: {tokens}{err_part}")
    lines.append("Точные остатки квот Google API не отдаёт по ключу (см. aistudio.google.com).")
    lines.append("Переключить: ?mod 1 или ?mod 2")
    return "\n".join(lines)


def handle_mod_command(
    arg: str,
    ai: AIClient,
    stats: dict[str, dict[str, int | str | None]],
) -> str:
    sub = arg.strip().lower()
    if not sub or sub == "status":
        return format_mod_status(ai.model, stats)
    if sub in AVAILABLE_MODELS:
        model_id, desc = AVAILABLE_MODELS[sub]
        ai.model = model_id
        return f"Модель переключена на {sub}: {model_id} ({desc})."
    return "Использование: ?mod status | ?mod 1 | ?mod 2"


def cmd_bot(client: MoodleSelfChatClient, ai: AIClient, interval: float, system_prompt: str | None) -> None:
    conv_id = client.get_self_conversation_id()
    initial = client.get_messages(limit=1)
    last_seen_id = initial[-1].id if initial else 0
    sent_ids: set[int] = set()
    history: list[dict[str, str]] = []
    model_stats: dict[str, dict[str, int | str | None]] = {}

    print(
        f"AI-бот запущен (userid={client.userid}, conversation_id={conv_id}, "
        f"model={ai.model}, last_seen_id={last_seen_id}).\n"
        f"Триггер: сообщение с '?' в начале. '?c' — очистить контекст, '?mod status' / '?mod 1' / '?mod 2' — модели. Ctrl+C для выхода."
    )

    def send_reply(text: str) -> None:
        nonlocal last_seen_id
        sent = client.send_message(f"{BOT_PREFIX}{text}")
        sent_ids.add(sent.id)
        last_seen_id = max(last_seen_id, sent.id)
        print(f"[OUT #{sent.id}] {sent.text}")

    while True:
        try:
            messages = client.get_messages(limit=20)
            for msg in messages:
                if msg.id <= last_seen_id:
                    continue
                last_seen_id = msg.id

                if msg.id in sent_ids or msg.text.startswith(BOT_PREFIX):
                    continue

                raw = msg.text.strip()
                if not raw.startswith("?"):
                    continue

                prompt = raw[1:].lstrip()
                if not prompt:
                    continue

                if prompt.lower() in {"c", "с"}:
                    history.clear()
                    print(f"[CMD #{msg.id}] ?c -> контекст очищен")
                    send_reply("Контекст очищен.")
                    continue

                if prompt.lower() == "mod" or prompt.lower().startswith("mod "):
                    mod_arg = prompt[3:]
                    reply = handle_mod_command(mod_arg, ai, model_stats)
                    print(f"[CMD #{msg.id}] ?{prompt} -> {reply.splitlines()[0]}")
                    send_reply(reply)
                    continue

                print(f"[IN  #{msg.id}] {prompt}")
                history.append({"role": "user", "content": prompt})

                req_messages = (
                    [{"role": "system", "content": system_prompt}, *history]
                    if system_prompt
                    else list(history)
                )

                st = model_stats.setdefault(ai.model, {"requests": 0, "tokens": 0, "last_error": None})
                try:
                    answer = ai.chat(req_messages)
                except Exception as exc:
                    history.pop()
                    st["last_error"] = "429 (лимит)" if "429" in str(exc) else type(exc).__name__
                    print(f"[AI ERROR] {exc}", file=sys.stderr)
                    send_reply(f"Ошибка нейронки: {exc}")
                    continue

                st["requests"] = int(st["requests"] or 0) + 1
                if ai.last_usage and "total_tokens" in ai.last_usage:
                    st["tokens"] = int(st["tokens"] or 0) + int(ai.last_usage["total_tokens"])
                st["last_error"] = None

                history.append({"role": "assistant", "content": answer})
                send_reply(answer)

        except KeyboardInterrupt:
            print("\nОстановлено.")
            break
        except Exception as exc:
            print(f"[WARN] {exc}", file=sys.stderr)

        time.sleep(interval)


def main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser(description="Moodle self-chat reader/writer")
    parser.add_argument(
        "--session",
        default=os.getenv("MOODLE_SESSION"),
        help="Значение куки MoodleSession (или переменная MOODLE_SESSION / .env)",
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("MOODLE_BASE_URL", "https://moodle.siriusuniversity.ru"),
        help="Базовый URL Moodle",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Проверить подключение и вывести последние сообщения")
    p_check.add_argument("--limit", type=int, default=10)

    p_send = sub.add_parser("send", help="Отправить одно сообщение в Личное пространство")
    p_send.add_argument("text", help="Текст сообщения")

    p_echo = sub.add_parser("echo", help="Тестовый эхо-бот (поллинг новых сообщений)")
    p_echo.add_argument("--interval", type=float, default=3.0, help="Интервал опроса в секундах")

    p_bot = sub.add_parser("bot", help="Запустить AI-бота (реагирует на '?' и '?c')")
    p_bot.add_argument("--interval", type=float, default=3.0, help="Интервал опроса в секундах")
    p_bot.add_argument("--model", default=os.getenv("AI_MODEL", "5.1.0"), help="Модель нейронки")
    p_bot.add_argument("--system", default=os.getenv("AI_SYSTEM_PROMPT"), help="System prompt")

    args = parser.parse_args()
    if not args.session:
        parser.error("Нужно передать --session или задать MOODLE_SESSION в .env / окружении.")

    client = MoodleSelfChatClient(moodle_session=args.session, base_url=args.base_url)

    if args.command == "check":
        cmd_check(client, args.limit)
    elif args.command == "send":
        cmd_send(client, args.text)
    elif args.command == "echo":
        cmd_echo(client, args.interval)
    elif args.command == "bot":
        ai = AIClient(
            base_url=os.getenv("AI_BASE_URL", "https://ai.xanlez.ru.net"),
            model=args.model,
            endpoint=os.getenv("AI_ENDPOINT", "/v1/chat/completions"),
            username=os.getenv("AI_USERNAME"),
            password=os.getenv("AI_PASSWORD"),
            api_key=os.getenv("AI_API_KEY"),
            proxy=os.getenv("AI_PROXY"),
            timeout=float(os.getenv("AI_TIMEOUT", "300")),
        )
        cmd_bot(client, ai, args.interval, args.system)


if __name__ == "__main__":
    main()
