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
