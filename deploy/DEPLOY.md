# Деплой на VPS

## 1. Сервер
- Ubuntu 24.04 LTS, **2 vCPU / 4 GB RAM / 40 GB SSD** (с запасом на годы данных двух магазинов).
- Подойдёт любой провайдер (Hetzner, DigitalOcean, локальные хостинги в Узбекистане).
  Узбекский провайдер даёт меньшую задержку до Uzum и Telegram, зарубежный обычно дешевле.
- Откройте порты 22, 80, 443.

## 2. Домен (рекомендуется)
Купите домен или используйте поддомен, например `stats.pixelon.uz`, и создайте **A-запись** на IP сервера.
Без домена система тоже работает, но по `http://IP` без шифрования. Для паролей и ключей лучше HTTPS.

## 3. Установка Docker
```bash
ssh root@IP_СЕРВЕРА
```
```bash
curl -fsSL https://get.docker.com | sh
```
```bash
apt-get install -y git
```

## 4. Код и настройки
```bash
git clone https://github.com/vito-at/myuzum.git /opt/myuzum
```
```bash
cd /opt/myuzum && cp .env.example .env
```
Сгенерируйте секреты и впишите их в `.env` (`nano .env`):
```bash
openssl rand -hex 24   # → POSTGRES_PASSWORD
```
```bash
openssl rand -hex 32   # → APP_SECRET
```
```bash
docker run --rm python:3.12-slim sh -c "pip -q install cryptography && python -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())'"   # → FERNET_KEY
```
С доменом: `DOMAIN=stats.pixelon.uz` и `COOKIE_SECURE=true`.
Сохраните копию `.env` в надёжном месте. Без `FERNET_KEY` сохранённые API-ключи не расшифровать.

## 5. Запуск
```bash
docker compose up -d --build
```
```bash
docker compose ps
```
Все сервисы должны быть `running`/`healthy`. Миграции БД применяются автоматически при старте `api`.

## 6. Создать владельца
```bash
docker compose exec api python -m app.cli create-owner --org "Pixelon" --login admin --name "Ваше имя"
```
Пароль спросит интерактивно. Затем откройте `https://ВАШ_ДОМЕН` (или `http://IP`), войдите,
перейдите в **Настройки → API-ключ Uzum** и вставьте ключ. Первая загрузка начнётся в течение минуты.

## Обслуживание
| Задача | Команда |
|---|---|
| Логи синхронизации | `docker compose logs -f worker` |
| Логи API | `docker compose logs -f api` |
| Обновление | `git pull && docker compose up -d --build` |
| Бэкапы | ежедневно в `/opt/myuzum/backups/` (хранятся 14 дней) |
| Восстановление | `gunzip -c backups/ФАЙЛ.sql.gz \| docker compose exec -T db psql -U myuzum myuzum` |

Бэкапы лучше дополнительно копировать с сервера, например раз в неделю скачивать на свой компьютер через `scp`.

## Вариант: общий сервер (где уже работают CRM и другие сайты)
Порты 80/443 там уже заняты, поэтому собственный Caddy не запускаем. Интерфейс слушает только `127.0.0.1:3100`,
а наружу его отдаёт существующий nginx (или Caddy). База данных отдельная, в своём контейнере, и с базами CRM не пересекается.

1. Шаги 3–4 выше: установка Docker, если его ещё нет, клон в `/opt/myuzum` и `.env`. Для HTTPS: `COOKIE_SECURE=true`, а `DOMAIN` оставить пустым.
2. Запуск:
```bash
cd /opt/myuzum && docker compose -f docker-compose.yml -f deploy/docker-compose.shared.yml up -d --build
```
3. Поддомен: A-запись `uzum.ваш-домен` на IP сервера. Затем скопируйте `deploy/nginx-myuzum.conf` в `/etc/nginx/sites-available/`, впишите свой поддомен и подключите конфиг:
```bash
sudo ln -s /etc/nginx/sites-available/nginx-myuzum.conf /etc/nginx/sites-enabled/ && sudo nginx -t && sudo systemctl reload nginx
```
```bash
sudo certbot --nginx -d uzum.ваш-домен
```
4. Шаг 6 выше: создать владельца.

Если порт 3100 занят, замените его в `deploy/docker-compose.shared.yml` и в конфиге nginx.
