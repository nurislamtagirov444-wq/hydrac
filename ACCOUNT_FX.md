# FX / ФХ: локальные команды ИИ с аккаунтом ChatGPT
FX (Free Hand) — интерфейс AgentDesk для программного вызова авторизованного ИИ. Существующий Git-оркестратор и встроенный fixture остаются независимыми. Никаких API-ключей, cookie или автоматизации чужих веб-сеансов. Вход через официальный [Sign in with ChatGPT для локального приложения](https://developers.openai.com/siwc/token-sharing-open-source/sign-in); модели и запросы через публичные [официальные endpoints](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference). Это новые запросы через ваш план, НЕ доступ к истории существующих чатов или Dot.

## Установка на собственном Linux
```sh
python3 -m venv .fx-venv
.fx-venv/bin/python -m pip install -r requirements-fx.txt
.fx-venv/bin/python -m agentdesk fx login --profile personal
.fx-venv/bin/python -m agentdesk fx profiles
.fx-venv/bin/python -m agentdesk fx models --profile personal
```
Вход открывает системный браузер для официального consent. Callback только на 127.0.0.1. Не переносите callback в публичный туннель. Для headless VM используйте официальный [порядок для VM](https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms). GitHub Actions используется только для офлайн-тестов, не для входа. Программа не просит присылать коды или секреты.

Отправка из стандартного ввода, один логический вызов:
```sh
printf '%s\n' 'Hello. Reply with one sentence.' | .fx-venv/bin/python -m agentdesk fx send --profile personal --model MODEL --effort default --allow-live --max-turns 1
```
Замените MODEL на точный slug из `models`. Вывод JSON, статус процесса 0 при завершении и 2 при ошибке. Конкретный effort задаётся только при наличии документированной совместимости и доступной модели. Ultra не документирован как reasoning.effort в Responses API, поэтому запрос с ним отклоняется без подстановки. `default` не заявляет конкретный уровень. Receipt показывает отдельно requested/reported/match; совпадение не доказывает внутреннюю работу модели. Неизвестный результат не повторяется автоматически.

Аккаунты имеют отдельные локальные профили. Файлы в ~/.agentdesk-siwc-cli (0700, 0600), без вывода секретов. Автообновление OAuth атомарно под блокировкой профиля, неизвестный результат refresh требует повторного входа. `fx logout --profile personal` пытается отозвать renewable session и очищает локальные токены; если отзыв не подтверждён, отключите приложение в настройках ChatGPT. Не используйте в CI или на общей машине. Не считайте авторизацию подтверждением доступности конкретной модели. [Использование плана и лимиты](https://chatgpt.com/settings/usage): запросы FX расходуют квоту выбранного аккаунта, возможны кредиты; пользователь сам контролирует лимиты. Нет автоматического перехода на платный API, другую модель или другой аккаунт.

## Gemini через собственный Google OAuth
Актуально 23.12.2026. **Не Antigravity и не Gemini API key.** Существует официальный [Google OAuth для Gemini Developer API](https://aistudio.google.com/docs/oauth) — вход в Google-аккаунт с пользовательскими ADC. Это квота отдельного Cloud-проекта, не потребительская квота gemini.google.com. Для личного Google AI Ultra также есть [временный пилот Google](https://aistudio.google.com/docs/google-ai-plan-in-other-apps) только в перечисленных приложениях (включая самостоятельный Vercel fx и OpenCode). AgentDesk не в списке, не используется как прокси этих приложений, не копирует их токены.

Владелец один раз создаёт свой отдельный **не подключённый к биллингу** Google Cloud-проект, включает Generative Language API и Cloud Billing API для проверки статуса, создаёт в этом же проекте Desktop OAuth client ID и добавляет себя как test user. Скачать файл Desktop OAuth client JSON (не Gemini API key), сохранить в закрытом каталоге с режимом 0600. Не публиковать его и не отправлять в чат. Понадобится официальная [Google Cloud CLI](https://cloud.google.com/sdk/docs/install), Python 3.10+ и права просмотра статуса биллинга/использования API в собственном проекте.
```sh
chmod 600 /private/owner-desktop-client.json
.fx-venv/bin/python -m agentdesk fx login --provider gemini --profile owner --project my-dedicated-project --client-id-file /private/owner-desktop-client.json --no-browser
.fx-venv/bin/python -m agentdesk fx profiles --provider gemini
.fx-venv/bin/python -m agentdesk fx models --provider gemini --profile owner
printf '%s\n' 'Ответь одним словом.' | .fx-venv/bin/python -m agentdesk fx send --provider gemini --profile owner --model MODEL --effort default --allow-live --max-turns 1
```
Google CLI запросит официальное согласие владельца; выполните её инструкции лично. Затем команды чтения каталога и отправки работают из терминала. ADC находится отдельно для каждого профиля в ~/.agentdesk-google (0700); никаких чужих cookie, паролей, ключей или скрытых API веб-чата не используется. AgentDesk не выводит или пересылает OAuth credentials. Модель берётся из фактического каталога выбранного проекта с дополнительным списком подтверждённых режимов из [документации Google](https://aistudio.google.com/docs/thinking). При непроверенном/включённом биллинге, неподдерживаемой модели/режиме, отказе квоты или таймауте отправка прекращается без автоматической замены и повтора. Проверка не гарантирует бесплатную доступность модели и не атомарна с запросом: не включайте биллинг и не давайте другим администраторам менять этот выделенный проект. Для безопасного теста используйте только вымышленные сообщения. ФХ не преобразует сессии аккаунтов в ключи и не объединяет квоты.
`fx logout --provider gemini --profile owner` вызывает официальное действие revoke выбранного профиля. `fx providers` возвращает общую схему для ИИ-агентов.

### Gemini: проверка запроса и ответа

Обычная команда `fx send --provider gemini` сообщает модель и уровень, которые **запросил** клиент (`configuration_only`). Добавьте `--require-exact-version`, чтобы вернуть текст только при точном совпадении `modelVersion` в ответе Google с выбранным ID. Пустая версия, иной алиас или незнакомая ревизия отклоняются. Запрос при этом мог уже израсходовать квоту; автоматически его не повторять. Совпадение строки версии является сообщением сервиса, не независимой аттестацией. Ни один режим не удостоверяет фактическую глубину мышления (`effort_attested: false`). Если такое удостоверение обязательно **до** отправки, запрос не отправлять.

По [прайсу Google](https://aistudio.google.com/docs/pricing#gemini-4-neon) на 23.12.2026 ввод и вывод Gemini 4 Neon недоступны на бесплатном уровне Developer API. Этот backend работает только с отключённым биллингом: не предлагает Neon в каталоге и отклоняет ручной выбор до обращения к Google, даже если API перечисляет модель. Отображение другой модели в каталоге также не гарантирует остаток квоты или право запуска. Подписка в потребительском интерфейсе, квота отдельного проекта и авторизация в AI Studio не взаимозаменяемы.
