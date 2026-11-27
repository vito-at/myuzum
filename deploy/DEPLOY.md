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
