# lks-ai-chat

AI-бот для «Личного пространства» (self-chat) в Moodle. Опрашивает новые сообщения в чате с самим собой и отвечает с помощью нейросети через OpenAI-совместимый API (по умолчанию настроен на Google Gemini).

---

## 1. Установка

1. Перейдите в папку проекта:
   ```bash
   cd lks-ai-chat
   ```
2. Создайте и активируйте виртуальное окружение (Python 3.10+):
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   ```
3. Установите зависимость:
   ```bash
   pip install requests
   ```
4. Создайте файл `.env` из шаблона:
   ```bash
   cp .env.example .env
   ```

---

## 2. Где найти значения для `.env`

Откройте `.env` и заполните переменные:

### Moodle
- **`MOODLE_BASE_URL`** — адрес вашего портала Moodle без слэша в конце (например, `https://moodle.siriusuniversity.ru`).
- **`MOODLE_SESSION`** — значение куки `MoodleSession` из активной сессии в браузере:
  1. Откройте Moodle в браузере и войдите в аккаунт.
  2. Нажмите `F12` (DevTools) → вкладка **Application** (Chrome/Edge) или **Storage** (Firefox).
  3. В левом меню выберите **Cookies** → домен вашего Moodle.
  4. Найдите строку `MoodleSession` и скопируйте значение из колонки **Value**.
  > Если при запуске появляется ошибка `MoodleSession is invalid or expired`, значит сессия в Moodle завершилась — нужно заново войти в браузере и обновить значение `MOODLE_SESSION`.

### Google Gemini (Google AI Studio)
- **`AI_API_KEY`** — бесплатный API-ключ:
  1. Откройте [Google AI Studio](https://aistudio.google.com/) и войдите в Google-аккаунт.
  2. Нажмите **Get API key** → **Create API key** (выберите или создайте проект).
  3. Скопируйте сгенерированный ключ и вставьте в `AI_API_KEY`.
- **`AI_BASE_URL`** — `https://generativelanguage.googleapis.com/v1beta/openai`
- **`AI_ENDPOINT`** — `/chat/completions`
- **`AI_MODEL`** — модель по умолчанию, например `gemini-3.5-flash-lite` (высокие бесплатные лимиты) или `gemini-3.8-flash`.

> Для прямых запросов к Google Gemini API из неподдерживаемых регионов может понадобиться VPN.

### Опциональные параметры
- **`AI_USERNAME` / `AI_PASSWORD`** — логин и пароль, если вместо Gemini используется собственный сервер с Basic Auth (для Gemini должны быть закомментированы или пусты).
- **`AI_SYSTEM_PROMPT`** — системная инструкция для бота (например, `Ты полезный ассистент.`).
- **`AI_TIMEOUT`** — таймаут ожидания ответа от API в секундах (по умолчанию `300`).

---

## 3. Запуск

```bash
# Проверить подключение к Moodle и вывести последние сообщения
python main.py check --limit 10

# Отправить одно сообщение в self-chat
python main.py send "Привет!"

# Запустить тестовый эхо-бот (без нейросети)
python main.py echo

# Запустить AI-бота
python main.py bot
```

Общие флаги (указываются до команды): `--session <cookie>`, `--base-url <url>`.
Флаги для `bot`: `--interval 3.0` (интервал опроса в секундах), `--model <name>`, `--system "<prompt>"`.

### Команды бота в чате Moodle
Бот реагирует только на сообщения, начинающиеся с `?`:

- `?<вопрос>` — задать вопрос нейросети (история диалога сохраняется в оперативной памяти).
- `?c` (или русская `?с`) — очистить историю диалога.
- `?mod status` (или `?mod`) — показать активную модель и статистику запросов/токенов за текущий запуск.
- `?mod 1` — переключиться на `gemini-3.5-flash-lite` (быстрая, максимальные лимиты).
- `?mod 2` — переключиться на `gemini-3.8-flash` (умнее для кода и логики).

---

## 4. Как это работает

Проект состоит из трёх модулей:

1. **[`moodle_client.py`](moodle_client.py)** — клиент для работы с личным чатом Moodle (`MoodleSelfChatClient`):
   - Подставляет куку `MoodleSession` и запрашивает `/my/courses.php`, чтобы проверить авторизацию и извлечь из HTML `sesskey` и `userid`.
   - Вызывает внутреннее AJAX API Moodle (`/lib/ajax/service.php`):
     - `core_message_get_self_conversation` — получает ID «Личного пространства»;
     - `core_message_get_conversation_messages` — читает последние сообщения и очищает HTML-теги;
     - `core_message_send_messages_to_conversation` — отправляет ответ обратно в тот же чат.

2. **[`ai_client.py`](ai_client.py)** — клиент нейросети (`AIClient`):
   - Отправляет историю диалога (`messages`) POST-запросом в формате OpenAI Chat Completions (`/chat/completions`) с авторизацией `Bearer <AI_API_KEY>` (или Basic Auth).
   - Извлекает текст ответа и сохраняет статистику токенов (`last_usage`).

3. **[`main.py`](main.py)** — CLI и основной цикл поллинга:
   - Загружает переменные из `.env` и разбирает аргументы командной строки.
   - В режиме `bot` запоминает ID последнего сообщения (`last_seen_id`) при старте, а затем каждые `--interval` секунд проверяет новые сообщения.
   - Игнорирует собственные ответы бота (по префиксу `[AI] ` и множеству `sent_ids`), чтобы не зациклиться.
   - Обрабатывает команды `?c` и `?mod ...`, а остальные сообщения с `?` добавляет в `history`, отправляет в `AIClient` и публикует ответ в Moodle.
