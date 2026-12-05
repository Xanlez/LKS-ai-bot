# lks-ai-chat

AI-бот для «Личного пространства» (self-chat) в Moodle. Опрашивает новые сообщения в чате с самим собой и отвечает с помощью нейросети через любой OpenAI-совместимый API (Google Gemini, DeepSeek, OpenAI, OpenRouter, Ollama и др.).


---

## Патч-ноут

### Обновление: мульти-API, гибкие модели в `.env` и устойчивость к сбоям прокси
- **Поддержка любых OpenAI-совместимых API**: кроме Google Gemini можно подключать DeepSeek, OpenAI, OpenRouter, локальные серверы (Ollama и др.) — как основным провайдером, так и для отдельных моделей.
- **Описание моделей в `.env`**: список моделей больше не зашит в коде. Добавляйте сколько угодно моделей через `AI_MODEL_1`, `AI_MODEL_2`, `AI_MODEL_3`... с описаниями (`_DESC`) и привязкой к разным API или именованным провайдерам (`AI_PROVIDER_<ИМЯ>_*`).
- **Улучшенная работа с HTTP-прокси**:
  - Отдельный таймаут подключения `AI_CONNECT_TIMEOUT` (по умолчанию `15` сек), чтобы зависший прокси не держал запрос по 5 минут.
  - Автоматические повторы `AI_RETRIES` (по умолчанию `2` повтора) при сбоях прокси/сети (`ProxyError`, `ConnectTimeout`, `ConnectionError`, `502`/`503`/`504`) со сбросом залипших соединений.
  - Поддержка фоллбек-прокси через запятую (`AI_PROXY=http://127.0.0.1:8080,direct`) и явного режима `AI_PROXY=direct` для обхода системных переменных `HTTP_PROXY`/`HTTPS_PROXY`.
- **Красивый вывод кода в Moodle**: ответы бота автоматически форматируются в HTML (`textformat=1`) — блоки кода оборачиваются в `<pre><code>` с сохранением отступов и моноширинным шрифтом.
## **Новые команды `?sc` и `?vp`**:
  - `?sc <новый_MoodleSession>` — смена куки сессии на лету с проверкой, откатом при ошибке и сохранением в `.env`.
  - `?vp <ссылка> [вопрос]` — загрузка страницы/задания Moodle по ссылке (через отдельный модуль `page_analyzer.py`) и разбор/ответ нейросети по её содержимому.

---

## Команды для нейронки в чате Moodle

Бот реагирует только на сообщения, начинающиеся с `?`:

- `? <вопрос>` — задать вопрос нейросети (история диалога сохраняется в оперативной памяти).
- `?vp <ссылка> [доп. вопрос]` — открыть страницу/задание по ссылке (используя текущую сессию Moodle), извлечь задания и получить ответ от нейросети.
- `?sc <новый_MoodleSession>` — сменить ключ сессии `MoodleSession` на лету (с проверкой, откатом при ошибке и сохранением в `.env`).
- `?c` (или русская `?с`) — очистить историю диалога.
- `?mod` или `?mod status` — показать активную модель, её API/провайдер и статистику запросов и токенов за текущий запуск.
- `?mod <ключ>` (например, `?mod 1`, `?mod 2`, `?mod 3`) — переключиться на указанную модель из `.env` вместе с её API-провайдером.
- `?mod <имя_модели>` (например, `?mod deepseek-chat`) — переключиться на модель по её полному имени из `.env`.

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

## 2. Настройка `.env`

Откройте `.env` и заполните переменные:

### Moodle
- **`MOODLE_BASE_URL`** — адрес вашего портала Moodle без слэша в конце (например, `https://moodle.siriusuniversity.ru`).
- **`MOODLE_SESSION`** — значение куки `MoodleSession` из активной сессии в браузере:
  1. Откройте Moodle в браузере и войдите в аккаунт.
  2. Нажмите `F12` (DevTools) → вкладка **Application** (Chrome/Edge) или **Storage** (Firefox).
  3. В левом меню выберите **Cookies** → домен вашего Moodle.
  4. Найдите строку `MoodleSession` и скопируйте значение из колонки **Value**.
  > Если при запуске появляется ошибка `MoodleSession is invalid or expired`, значит сессия в Moodle завершилась — нужно заново войти в браузере и обновить значение `MOODLE_SESSION`.

### Настройка AI API (Gemini, DeepSeek или любой OpenAI-совместимый API)
Базовый провайдер по умолчанию задаётся переменными `AI_*`:
- **`AI_BASE_URL`** — базовый URL API:
  - Google Gemini: `https://generativelanguage.googleapis.com/v1beta/openai`
  - DeepSeek: `https://api.deepseek.com`
  - OpenAI: `https://api.openai.com/v1`
  - OpenRouter: `https://openrouter.ai/api/v1`
- **`AI_ENDPOINT`** — путь запроса (обычно `/chat/completions`).
- **`AI_API_KEY`** — API-ключ провайдера.
- **`AI_MODEL`** — модель по умолчанию (имя модели, например `gemini-3.5-flash-lite` или `deepseek-chat`, либо ключ из списка `AI_MODEL_<ключ>`).

#### Google Gemini (Google AI Studio)
1. Откройте [Google AI Studio](https://aistudio.google.com/) и войдите в Google-аккаунт.
2. Нажмите **Get API key** → **Create API key** (выберите или создайте проект).
3. Скопируйте сгенерированный ключ и вставьте в `AI_API_KEY`.

> Для прямых запросов к Google Gemini API из неподдерживаемых регионов может понадобиться VPN или `AI_PROXY`.

### Добавление нескольких моделей и разных API в `.env`
Список моделей для команды `?mod` описывается в `.env` через `AI_MODEL_<ключ>` (ключи могут быть числами `1`, `2`, `3` или короткими именами):

```env
AI_MODEL_1=gemini-3.5-flash-lite
AI_MODEL_1_DESC=быстрая, макс. лимиты

AI_MODEL_2=gemini-3.8-flash
AI_MODEL_2_DESC=умнее для кода и логики
```

Каждая модель по умолчанию использует `AI_BASE_URL`, `AI_ENDPOINT`, `AI_API_KEY` и остальные `AI_*`.
Чтобы привязать модель к другому API (например, DeepSeek), можно:
1. Указать параметры прямо у модели (`AI_MODEL_3_BASE_URL`, `AI_MODEL_3_ENDPOINT`, `AI_MODEL_3_API_KEY`, `AI_MODEL_3_PROXY`, `AI_MODEL_3_TIMEOUT`, `AI_MODEL_3_CONNECT_TIMEOUT`, `AI_MODEL_3_RETRIES`, `AI_MODEL_3_USERNAME`, `AI_MODEL_3_PASSWORD`).
2. Или вынести провайдера в `AI_PROVIDER_<ИМЯ>_*` и сослаться на него через `AI_MODEL_<ключ>_PROVIDER=<имя>`:
   ```env
   AI_PROVIDER_DEEPSEEK_BASE_URL=https://api.deepseek.com
   AI_PROVIDER_DEEPSEEK_ENDPOINT=/chat/completions
   AI_PROVIDER_DEEPSEEK_API_KEY=your_deepseek_api_key

   AI_MODEL_3=deepseek-chat
   AI_MODEL_3_DESC=DeepSeek V3
   AI_MODEL_3_PROVIDER=deepseek

   AI_MODEL_4=deepseek-reasoner
   AI_MODEL_4_DESC=DeepSeek R1
   AI_MODEL_4_PROVIDER=deepseek
   ```

Приоритет параметров: настройки модели (`AI_MODEL_<ключ>_*`) → настройки провайдера (`AI_PROVIDER_<ИМЯ>_*`) → общие (`AI_*`).

### Прокси, таймауты и опциональные параметры
- **`AI_PROXY`** — HTTP/SOCKS прокси (например, `http://127.0.0.1:8080`). Можно указать несколько вариантов через запятую для авто-переключения при сбое прокси (например, `http://127.0.0.1:8080,direct`), либо `direct` для явного обхода системных `HTTP_PROXY`/`HTTPS_PROXY`.
- **`AI_CONNECT_TIMEOUT`** — таймаут подключения к API/прокси в секундах (по умолчанию `15`).
- **`AI_TIMEOUT`** — таймаут ожидания ответа от API в секундах (по умолчанию `300`).
- **`AI_RETRIES`** — количество повторных попыток при сбое прокси/сети или ответах `502`/`503`/`504` (по умолчанию `2`).
- **`AI_USERNAME` / `AI_PASSWORD`** — логин и пароль, если используется собственный сервер с Basic Auth (для Gemini/DeepSeek должны быть закомментированы или пусты).
- **`AI_SYSTEM_PROMPT`** — системная инструкция для бота (например, `Ты полезный ассистент.`).

---

## 3. Запуск (CLI)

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
Флаги для `bot`: `--interval 3.0` (интервал опроса в секундах), `--model <имя_или_ключ>`, `--system "<prompt>"`.

---

## 4. Как это работает

Проект состоит из трёх модулей:

1. **[`moodle_client.py`](moodle_client.py)** — клиент для работы с личным чатом Moodle (`MoodleSelfChatClient`):
   - Подставляет куку `MoodleSession` и запрашивает `/my/courses.php`, чтобы проверить авторизацию и извлечь из HTML `sesskey` и `userid`.
   - Вызывает внутреннее AJAX API Moodle (`/lib/ajax/service.php`):
     - `core_message_get_self_conversation` — получает ID «Личного пространства»;
     - `core_message_get_conversation_messages` — читает последние сообщения и очищает HTML-теги;
     - `core_message_send_messages_to_conversation` — отправляет ответ обратно в тот же чат.

2. **[`ai_client.py`](ai_client.py)** — клиент нейросети (`AIClient`) и загрузчик конфигураций (`load_model_configs`):
   - Загружает из `.env` список моделей и настройки провайдеров, позволяет переключаться между разными API на лету через `apply_config()`.
   - Отправляет историю диалога (`messages`) POST-запросом в формате OpenAI Chat Completions (`/chat/completions`) с авторизацией `Bearer <API_KEY>` или Basic Auth.
   - Использует раздельный `(connect_timeout, read_timeout)`, повторяет запросы при сбоях прокси/сети и при необходимости переключается на фоллбек-прокси или `direct`.
   - Извлекает текст ответа и сохраняет статистику токенов (`last_usage`).

3. **[`page_analyzer.py`](page_analyzer.py)** — парсер страниц и заданий (`fetch_and_extract_page`, `extract_page_content`, `build_vp_prompt`):
   - Загружает страницу по ссылке (подставляя `MoodleSession` только для домена Moodle), очищает от навигации/скриптов, выделяет основной блок `region-main` и передаёт текст нейросети. Можно запускать и отдельно: `python page_analyzer.py <url>`.

4. **[`main.py`](main.py)** — CLI и основной цикл поллинга:
   - Загружает переменные из `.env` и разбирает аргументы командной строки.
   - В режиме `bot` запоминает ID последнего сообщения (`last_seen_id`) при старте, а затем каждые `--interval` секунд проверяет новые сообщения.
   - Игнорирует собственные ответы бота (по префиксу `[AI] ` и множеству `sent_ids`), чтобы не зациклиться.
   - Обрабатывает команды `?c`, `?mod ...`, `?sc ...`, `?vp ...`, а остальные сообщения с `?` добавляет в `history`, отправляет в `AIClient` и публикует ответ в Moodle.
