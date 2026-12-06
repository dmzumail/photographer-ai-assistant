# AI Photographer Assistant
## Архитектура

- **Frontend:** статическая страница HTML/CSS/JavaScript, обслуживается Nginx.
- **Backend:** FastAPI, маршруты `/api/chat`, `/api/chat/lead`, `/api/leads`, `/api/health`.
- **LLM:** GigaChat SDK. Диалог консультирует клиента и помогает собрать параметры фотосъёмки.
- **Database:** PostgreSQL, таблица `leads`.
- **Notifications:** SMTP-уведомление после сохранения заявки.
- **Deployment:** Kubernetes, namespace `photographer-ai`.

## Структура

```text
photographer-ai/
├── backend/
│   ├── main.py
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── index.html
│   └── Dockerfile
├── database/
│   └── schema.sql
├── k8s/
│   ├── namespace.yaml
│   ├── postgres.yaml
│   ├── backend.yaml
│   ├── frontend.yaml
│   └── secret.example.yaml
├── .env.example
└── README.md
```

## Переменные окружения

Скопируйте `.env.example` в `.env` и заполните значения локально. Не добавляйте `.env` и реальные Kubernetes Secrets в Git.

Backend:
- `GIGACHAT_AUTH_KEY`
- `GIGACHAT_SCOPE` (по умолчанию `GIGACHAT_API_PERS`)
- `GIGACHAT_MODEL` (по умолчанию `GigaChat-3-Ultra`)
- `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `NOTIFY_EMAIL`

## Локальный запуск backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Для локального запуска PostgreSQL должен быть доступен по параметрам из `.env`. Перед запуском экспортируйте переменные окружения, например через `set -a; source ../.env; set +a`.

## Сборка backend-образа

```bash
docker build -t photographer-backend:latest ./backend
```

Для k3s с локальным образом его нужно импортировать в containerd тем способом, который используется в кластере. В манифесте сохранён `imagePullPolicy: Never`, как в исходной схеме развёртывания.

## Kubernetes

1. Создайте namespace:

```bash
kubectl apply -f k8s/namespace.yaml
```

2. Создайте Secret командой, не сохраняя реальные значения в Git:

```bash
kubectl -n photographer-ai create secret generic photographer-secrets   --from-literal=POSTGRES_DB='photographer'   --from-literal=POSTGRES_USER='photographer'   --from-literal=POSTGRES_PASSWORD='REPLACE_ME'   --from-literal=GIGACHAT_AUTH_KEY='REPLACE_ME'   --from-literal=SMTP_HOST='REPLACE_ME'   --from-literal=SMTP_USER='REPLACE_ME'   --from-literal=SMTP_PASSWORD='REPLACE_ME'   --from-literal=NOTIFY_EMAIL='REPLACE_ME'
```

Замените все `REPLACE_ME` реальными значениями непосредственно в терминале. Не вставляйте их в README, Git или публичные сообщения.

3. Создайте ConfigMap frontend из исходного HTML:

```bash
kubectl -n photographer-ai create configmap photographer-frontend   --from-file=index.html=frontend/index.html   --dry-run=client -o yaml | kubectl apply -f -
```

4. Примените PostgreSQL, backend и frontend:

```bash
kubectl apply -f k8s/postgres.yaml
kubectl apply -f k8s/backend.yaml
kubectl apply -f k8s/frontend.yaml
```

5. Соберите backend image и импортируйте его в k3s на узле, где запускается Pod. Затем перезапустите Deployment:

```bash
kubectl -n photographer-ai rollout restart deployment/photographer-backend
kubectl -n photographer-ai rollout status deployment/photographer-backend
```

## API

- `GET /api/health` — состояние API и доступность PostgreSQL.
- `POST /api/chat` — сообщение клиента и история диалога.
- `POST /api/chat/lead` — извлечение и сохранение заявки из истории диалога.
- `POST /api/leads` — прямое создание заявки.
- `GET /api/leads` — последние заявки. Этот маршрут нельзя оставлять публично доступным без авторизации или сетевого ограничения.

Пример запроса к чату:

```json
{
  "message": "Хочу семейную фотосессию",
  "history": []
}
```

## Безопасность перед публикацией

- Не публиковать `.env`, реальные пароли, GigaChat authorization key, SMTP credentials и Kubernetes Secret с настоящими значениями.
- Не публиковать реальные заявки, номера телефонов и персональные данные клиентов.
- Не коммитить дампы PostgreSQL.
- Ограничить доступ к `/api/leads`.
- Для публичного сайта настроить HTTPS, rate limiting и резервное копирование PostgreSQL.
- Не включать в репозиторий реальные клиентские фотографии без отдельного разрешения.

