import argparse
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from urllib.parse import urlparse

from ai_client import AIClient, ModelConfig, build_default_model_config, load_model_configs
from moodle_client import MoodleSelfChatClient, markdown_to_moodle_html
from page_analyzer import build_vp_prompt, fetch_and_extract_page

BOT_PREFIX = "[AI] "


def load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def update_dotenv_var(key: str, value: str, path: Path = Path(".env")) -> bool:
    os.environ[key] = value
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    updated = False
    new_lines: list[str] = []
    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k, _ = stripped.split("=", 1)
            if k.strip() == key:
                new_lines.append(f"{key}={value}")
                updated = True
                continue
        new_lines.append(raw_line)
    if not updated:
        new_lines.append(f"{key}={value}")
    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    return True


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
            client.session.close()

        time.sleep(interval)


def _short_host(base_url: str) -> str:
    parsed = urlparse(base_url)
    return parsed.netloc or base_url


def resolve_initial_model(requested: str | None, models: dict[str, ModelConfig]) -> ModelConfig:
    if requested:
        req = requested.strip()
        if req.lower() in models:
            return models[req.lower()]
        for cfg in models.values():
            if cfg.model == req:
                return cfg
        return build_default_model_config(req, key="custom")
    return next(iter(models.values()))


def _stats_key(cfg: ModelConfig) -> tuple[str, str]:
    return (cfg.model, cfg.base_url)


def format_mod_status(
    active: ModelConfig,
    models: dict[str, ModelConfig],
    stats: dict[tuple[str, str], dict[str, int | str | None]],
) -> str:
    distinct_urls = {cfg.base_url for cfg in models.values()}
    show_host = len(distinct_urls) > 1 or any(cfg.provider for cfg in models.values())

    active_api = active.provider or _short_host(active.base_url)
    lines = [f"Текущая модель: {active.model} ({active_api})"]
    for key, cfg in models.items():
        is_active = cfg.model == active.model and cfg.base_url == active.base_url
        mark = " [активна]" if is_active else ""
        st = stats.get(_stats_key(cfg), {})
        reqs = st.get("requests", 0)
        tokens = st.get("tokens", 0)
        err = st.get("last_error")
        err_part = f" | ошибка: {err}" if err else ""
        desc_part = f" ({cfg.description})" if cfg.description else ""
        api_tag = ""
        if show_host:
            api_label = cfg.provider or _short_host(cfg.base_url)
            api_tag = f" [{api_label}]"
        lines.append(
            f"{key}. {cfg.model}{desc_part}{api_tag}{mark} — запросов: {reqs}, токенов: {tokens}{err_part}"
        )
    keys_hint = " | ".join(f"?mod {k}" for k in models)
    lines.append(f"Переключить: {keys_hint}")
    return "\n".join(lines)


def handle_mod_command(
    arg: str,
    active: ModelConfig,
    models: dict[str, ModelConfig],
    ai: AIClient,
    stats: dict[tuple[str, str], dict[str, int | str | None]],
) -> tuple[str, ModelConfig | None]:
    sub = arg.strip().lower()
    if not sub or sub == "status":
        return format_mod_status(active, models, stats), None

    chosen: ModelConfig | None = models.get(sub)
    if chosen is None:
        for cfg in models.values():
            if cfg.model.lower() == sub:
                chosen = cfg
                break

    if chosen is not None:
        ai.apply_config(chosen)
        desc_part = f" ({chosen.description})" if chosen.description else ""
        api_label = chosen.provider or _short_host(chosen.base_url)
        return f"Модель переключена на {chosen.key}: {chosen.model}{desc_part} [{api_label}].", chosen

    keys_hint = " | ".join(f"?mod {k}" for k in models)
    return f"Использование: ?mod status | {keys_hint}", None


def cmd_bot(
    client: MoodleSelfChatClient,
    ai: AIClient,
    initial_config: ModelConfig,
    models: dict[str, ModelConfig],
    interval: float,
    system_prompt: str | None,
) -> None:
    conv_id = client.get_self_conversation_id()
    initial = client.get_messages(limit=1)
    last_seen_id = initial[-1].id if initial else 0
    sent_ids: set[int] = set()
    history: list[dict[str, str]] = []
    model_stats: dict[tuple[str, str], dict[str, int | str | None]] = {}
    active_config = initial_config

    keys_hint = " / ".join(f"?mod {k}" for k in models)
    print(
        f"AI-бот запущен (userid={client.userid}, conversation_id={conv_id}, "
        f"model={active_config.model}, api={_short_host(active_config.base_url)}, last_seen_id={last_seen_id}).\n"
        f"Триггер: сообщение с '?' в начале. '?c' — очистить контекст, '?mod status' / {keys_hint} — модели, "
        f"'?sc <cookie>' — сменить сессию, '?vp <url>' — анализ страницы. Ctrl+C для выхода."
    )

    def _split_text_chunks(raw_text: str, max_len: int = 2800) -> list[str]:
        if len(raw_text) <= max_len:
            return [raw_text]
        chunks: list[str] = []
        current = ""
        for line in raw_text.splitlines(keepends=True):
            if len(line) > max_len:
                if current:
                    chunks.append(current.rstrip())
                    current = ""
                for i in range(0, len(line), max_len):
                    chunks.append(line[i : i + max_len])
                continue
            if len(current) + len(line) > max_len:
                chunks.append(current.rstrip())
                current = line
            else:
                current += line
        if current.strip():
            chunks.append(current.rstrip())
        return chunks or [raw_text[:max_len]]

    def send_reply(text: str) -> None:
        nonlocal last_seen_id
        for idx, part in enumerate(_split_text_chunks(text)):
            prefixed = f"{BOT_PREFIX}{part}" if idx == 0 else f"{BOT_PREFIX}(продолжение)\n{part}"
            html_body = markdown_to_moodle_html(prefixed)
            sent = client.send_message(html_body, textformat=1)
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
                    reply, new_cfg = handle_mod_command(mod_arg, active_config, models, ai, model_stats)
                    if new_cfg is not None:
                        active_config = new_cfg
                    print(f"[CMD #{msg.id}] ?{prompt} -> {reply.splitlines()[0]}")
                    send_reply(reply)
                    continue

                if prompt.lower() == "sc" or prompt.lower().startswith("sc "):
                    new_session = prompt[2:].strip()
                    if not new_session:
                        send_reply("Использование: ?sc <новый_MoodleSession>")
                        continue
                    old_userid = client.userid
                    try:
                        _, new_userid = client.set_session(new_session)
                    except Exception as exc:
                        print(f"[CMD #{msg.id}] ?sc -> ошибка: {exc}", file=sys.stderr)
                        send_reply(f"Не удалось сменить сессию (оставлена прежняя): {exc}")
                        continue
                    saved = update_dotenv_var("MOODLE_SESSION", new_session)
                    if new_userid != old_userid:
                        sent_ids.clear()
                        latest = client.get_messages(limit=1)
                        last_seen_id = latest[-1].id if latest else 0
                    suffix = " Сохранено в .env." if saved else ""
                    print(f"[CMD #{msg.id}] ?sc -> сессия обновлена (userid={new_userid})")
                    send_reply(f"Сессия обновлена (userid={new_userid}).{suffix}")
                    continue

                if prompt.lower() == "vp" or prompt.lower().startswith("vp "):
                    vp_arg = prompt[2:].strip()
                    if not vp_arg:
                        send_reply("Использование: ?vp <ссылка> [доп. вопрос]")
                        continue
                    parts = vp_arg.split(None, 1)
                    page_url = parts[0].strip("<>")
                    extra_instruction = parts[1] if len(parts) > 1 else None
                    print(f"[CMD #{msg.id}] ?vp {page_url}")
                    try:
                        page = fetch_and_extract_page(page_url, moodle_client=client)
                    except Exception as exc:
                        print(f"[VP ERROR] {exc}", file=sys.stderr)
                        send_reply(f"Ошибка загрузки страницы: {exc}")
                        continue
                    if not page.text:
                        send_reply("На странице не найдено текстового содержимого.")
                        continue
                    prompt = build_vp_prompt(page, extra_instruction)

                print(f"[IN  #{msg.id}] {prompt}")
                history.append({"role": "user", "content": prompt})

                req_messages = (
                    [{"role": "system", "content": system_prompt}, *history]
                    if system_prompt
                    else list(history)
                )

                st = model_stats.setdefault(
                    _stats_key(active_config),
                    {"requests": 0, "tokens": 0, "last_error": None},
                )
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
            client.session.close()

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

    default_interval = float(os.getenv("MOODLE_INTERVAL", "5.0"))

    p_echo = sub.add_parser("echo", help="Тестовый эхо-бот (поллинг новых сообщений)")
    p_echo.add_argument("--interval", type=float, default=default_interval, help="Интервал опроса в секундах")

    p_bot = sub.add_parser("bot", help="Запустить AI-бота (реагирует на '?' и '?c')")
    p_bot.add_argument("--interval", type=float, default=default_interval, help="Интервал опроса в секундах")
    p_bot.add_argument("--model", default=os.getenv("AI_MODEL"), help="Модель нейронки (имя или ключ из AI_MODEL_<key>)")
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
        models = load_model_configs()
        initial_config = resolve_initial_model(args.model, models)
        ai = AIClient()
        ai.apply_config(initial_config)
        cmd_bot(client, ai, initial_config, models, args.interval, args.system)


if __name__ == "__main__":
    main()
