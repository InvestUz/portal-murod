# Обновление портала до 0.3.0-rc.15 — инструкция для ИТ

Dec 1, 2026 · @Murodjon

Нужно обновить портал на сервере с 0.3.0-rc.13 до 0.3.0-rc.15 и один раз включить передачу реальных адресов пользователей. Релиз закрывает пункты аудита 4, 7–9 и 12–17 и исправляет ошибки, найденные при проверке кода. Архив rc.14 не ставить: его заменил rc.15. Серверные пункты 1–3, 5–6 и 11 выполняются отдельно и в эту инструкцию не входят.

## Перед началом

Обновление делается в нерабочее время: пока идут копия и миграция, портал закрыт для всех.

- Доступ root (или sudo) к серверу и выход в интернет, как при установке: Docker Hub и пакеты для сборки образов.
- Списки сетей офиса и VPN в формате CIDR (например 10.8.0.0/24). Они понадобятся в разделе «Реальные адреса пользователей».
- Сотрудники предупреждены о смене пароля при следующем входе (раздел «Что изменится для сотрудников»).
- Сейчас установлен rc.13 и сеть портала не менялась вручную после установки, либо изменения известны:

```sh
cd /opt/toshkent-portal/portal
cat RELEASE                                  # ожидается 0.3.0-rc.13
grep -E '^\s*(allow|set_real_ip_from) ' .deploy/nginx.conf   # текущие разрешённые сети
df -h /opt /var/lib/docker                   # место для копии и новых образов
```

Файлы `.deploy/nginx.conf` и `.deploy/portal.env` содержат секреты: целиком их не выводить и никому не пересылать.

## Архив rc.15

Ставится только архив `release-package` из запуска CI № 46599750427 на main (коммит f81ac3d). Перед скачиванием убедиться, что запуск зелёный: у всех четырёх задач стоит ✓. Артефакт доступен до 31.12.2026; после скачивания сохранить копию у себя. Клон репозитория не подходит.

Репозиторий теперь InvestUz/portal-murod. В копии rc.13 на сервере (`server-handoff/handout.md`) ссылки ведут на Murod-trd/portal-murod и устарели: тот репозиторий удалён. В архиве rc.15 ссылки уже исправлены.

Скачать одним из способов:

- В браузере: открыть запуск по ссылке выше, внизу раздел Artifacts → release-package (нужен вход в GitHub). Скачанный файл сам является ZIP: распаковать его в `/root/portal-release`.
- На сервере, если там выполнен `gh auth login`:

```sh
mkdir -p /root/portal-release/old && cd /root/portal-release
mv toshkent-portal-*.zip* old/ 2>/dev/null   # в каталоге должен остаться ровно один ZIP — новый
gh run download 46599750427 -R InvestUz/portal-murod -n release-package
ls toshkent-portal-*.zip                     # ровно один файл
sha256sum -c toshkent-portal-*.zip.sha256    # ожидается OK
unzip -p toshkent-portal-*.zip portal/RELEASE   # ожидается 0.3.0-rc.15
```

При скачивании через браузер выполнить те же `mv`, `ls`, `sha256sum` и `unzip -p` после распаковки. Если хеш не совпал или версия не rc.15, остановиться и сообщить владельцу.

## Обновление

1. Сделать копию и проверить её. Путь копии записан в `.deploy/last-backup.json` (поле `path`).
2. Остановить таймеры проверки и копирования.
3. Отложить старый каталог и распаковать новый целиком, перенеся в него `.deploy`. Не распаковывать поверх старого: оставшиеся файлы `apps/web` и `frontend-dist` не пройдут проверку.
4. Запустить `doctor`, затем `update`.
5. Только после успешного `update` снова включить таймеры.

```sh
# 1. копия
cd /opt/toshkent-portal/portal
python3 portalctl backup
cat .deploy/last-backup.json
python3 portalctl verify-backup <path из last-backup.json>

# 2. таймеры
systemctl stop toshkent-portal-health.timer toshkent-portal-backup.timer

# 3. замена каталога
cd /opt/toshkent-portal
OLD="portal-old-$(date +%Y%m%d%H%M)"
mv portal "$OLD"
unzip -q /root/portal-release/toshkent-portal-*.zip -d /opt/toshkent-portal
mv "$OLD/.deploy" portal/.deploy
echo "$OLD"                     # записать имя: понадобится при откате

# 4. проверка и обновление
cd /opt/toshkent-portal/portal
cat RELEASE                     # 0.3.0-rc.15
python3 portalctl doctor
python3 portalctl update

# 5. таймеры
systemctl start toshkent-portal-health.timer toshkent-portal-backup.timer
```

`update` сначала собирает новые образы, а портал в это время ещё работает. Затем он делает свою копию перед обновлением, останавливает портал, применяет миграции и запускает новую версию. Повторный `update` на тот же номер релиза запрещён.

В конце `update` выводит JSON. Что в нём проверить:

| Поле | Ожидается |
|---|---|
| `updated` | `0.3.0-rc.15` |
| `backup` | путь к копии перед обновлением, записать |
| `securityPolicyChanged` | `REQUIRE_PASSWORD_CHANGE: true` и `SESSION_IDLE_SECONDS: 3600`; пусто, если эти значения уже меняли вручную |
| `allowNetworks` | те же сети, что показал `grep` перед началом |
| `trustedProxies` | `[]` (включается в следующем разделе) |
| `checks` | все `true` |

`update` теперь сам пересобирает `.deploy/nginx.conf` из шаблона rc.15. Список `allow` берётся из работающего файла, поэтому ручные правки ИТ сохраняются; прежний файл остаётся в `.deploy/nginx.conf.previous`. Каталог `$OLD` не удалять до подтверждения владельца.

## Реальные адреса пользователей

Это делается один раз после перехода на rc.15 и только если перед порталом стоит nginx самого сервера. Сейчас портал видит у всех пользователей один адрес шлюза Docker. Поэтому список разрешённых сетей фактически не работает, а блокировка входа после неверных паролей срабатывает сразу на весь офис (пункт аудита 4).

Проверить, нужен ли шаг:

```sh
cd /opt/toshkent-portal/portal
python3 -c 'import json;d=json.load(open(".deploy/installation.json"));print(d["bind"],d["port"],d["allowNetworks"])'
grep -rn 'X-Forwarded-For' /etc/nginx/
```

- `bind` равен `127.0.0.1`: перед порталом стоит nginx сервера, шаг нужен.
- `bind` равен частному адресу сервера (не `127.0.0.1`): пользователи подключаются напрямую, шаг пропустить.

nginx сервера должен передавать адрес клиента: в его `location` для портала нужна строка `proxy_set_header X-Forwarded-For $remote_addr;` (или `$proxy_add_x_forwarded_for`). Если `grep` её не нашёл, добавить, выполнить `nginx -t` и `systemctl reload nginx`.

Если в `allowNetworks` уже есть сети офиса и VPN:

```sh
python3 portalctl network --docker-edge
```

Если там только адреса Docker (172.x), перечислить все сети офиса и VPN в той же команде. `--allow` заменяет список целиком:

```sh
python3 portalctl network --docker-edge --allow <офис CIDR> --allow <VPN CIDR>
```

Команда отказывается работать, если в списке нет ни одной сети пользователей. Сначала она проверяет конфигурацию (`nginx -t`) и только потом перезапускает контейнер proxy; при ошибке работающая конфигурация не меняется. Отменить настройку можно командой `python3 portalctl network --no-trusted-proxy`.

## Проверка после обновления

`<имя портала>` — точное DNS-имя, под которым портал был настроен. Без собственного CA убрать `--cacert`.

```sh
cd /opt/toshkent-portal/portal
python3 portalctl check --pipeline --files; echo "exit=$?"
python3 portalctl status
python3 -c 'import json;d=json.load(open(".deploy/last-check.json"));print([k for k,v in d["checks"].items() if not v] or "all true")'
curl -sS --cacert .deploy/tls/ca.pem https://<имя портала>/api/health/ready
curl -sS --cacert .deploy/tls/ca.pem -o /dev/null -w '%{http_code}\n' https://<имя портала>/
curl -sS --cacert .deploy/tls/ca.pem -o /dev/null -w '%{http_code}\n' https://<имя портала>/api/v1/employees
systemctl list-timers 'toshkent-portal-*'
```

Ожидается: `exit=0`, `all true`, `{"status":"ready"}`, затем `200` и `401`, оба таймера в списке.

Через 15 минут все контейнеры должны быть в состоянии `Up (healthy)` без перезапусков:

```sh
docker ps --filter name=toshkent-invest-portal --format '{{.Names}} {{.Status}}'
for c in $(docker ps -q --filter name=toshkent-invest-portal); do docker inspect -f '{{.Name}} restarts={{.RestartCount}} oom={{.State.OOMKilled}}' $c; done
```

С рабочего компьютера в офисе и через VPN:

- Портал открывается.
- Вход с выданным паролем просит задать свой пароль, после этого открывается портал.
- Загрузка обычного PDF (из Word или со сканера) проходит.
- С телефона без VPN портал не открывается (403 или нет соединения).
- На тестовой учётной записи: после 10 неверных паролей с одного компьютера вход с него закрыт до конца 5-минутного окна, отсчитанного от первой неверной попытки, а с другого компьютера вход работает.

## Если что-то пошло не так

Что делать, зависит от того, на каком этапе остановился `update`. Ничего не удалять: ни каталог `$OLD`, ни тома Docker, ни копии.

| Что видно | Состояние | Что делать |
|---|---|---|
| Ошибка в `doctor` или в `update` без фразы `Update failed; services stopped` | Портал работает на rc.13, данные не менялись | Вернуть старый каталог (команды ниже), включить таймеры, прислать владельцу текст ошибки |
| `Update failed; services stopped. Restore the pre-update snapshot: <путь>` | Портал остановлен, `nginx.conf` возвращён к прежнему. Миграция базы могла уже пройти | Каталоги не менять: `.deploy/portal.env` уже указывает на rc.15. Таймеры не включать. Прислать владельцу текст ошибки и путь снимка |
| Ошибка `portalctl network` | Работающая конфигурация не изменилась | Прислать текст ошибки; портал продолжает работать |

Возврат старого каталога, только для первой строки таблицы. Сначала задать `OLD` заново: в новой сессии терминала переменной уже нет.

```sh
OLD=<имя, записанное на шаге 3, например portal-old-202612012130>
cd /opt/toshkent-portal
mv portal/.deploy "$OLD/.deploy"
mv portal portal-rc15-failed
mv "$OLD" portal
cd portal && cat RELEASE && python3 portalctl status
systemctl start toshkent-portal-health.timer toshkent-portal-backup.timer
```

Восстановление из снимка (вторая строка таблицы) делается только по согласованию с владельцем, по разделу «Восстановление» в `docs/OPERATIONS.md`. Для логов использовать `docker compose --env-file .deploy/portal.env -f compose.yaml logs --tail 100 <app|worker|proxy>`; `docker compose config` и полный `docker inspect` не запускать: они печатают секреты. Код на сервере не править: исправление идёт через репозиторий и новый архив CI.

## Что изменится для сотрудников

Это решение владельца от 01.12.2026 (`docs/adr/005-issued-password-change-and-idle-hour.md`). Текст можно разослать сотрудникам до обновления.

- Кто ещё входит с выданным паролем (включая первого администратора), при следующем входе задаёт свой пароль: не короче 12 символов, не из одних цифр и не похожий на логин. До смены пароля портал не откроется.
- После 60 минут бездействия нужно войти заново. Раньше сессия жила 12 часов без действий; максимум 12 часов остался.
- 10 неверных паролей за 5 минут закрывают вход в эту учётную запись с этого компьютера до конца этих 5 минут (отсчёт от первой неверной попытки). Коллег и другие компьютеры это не затрагивает.
- PDF, которые при открытии переходят на страницу (так сохраняют Word, Acrobat и многие сканеры), теперь загружаются. PDF со скриптами или запуском программ по-прежнему отклоняются.
- Для отдела кадров: карточку администратора может архивировать только администратор, а импорт из Excel больше не изменяет архивные карточки и показывает ошибку в такой строке. Номер сотрудника, повторённый в файле, тоже показывается ошибкой строки уже в предпросмотре.

## Отчёт владельцу

После работы прислать владельцу портала:

```text
Дата и время: начало …, конец …
RELEASE до / после: … / …
sha256 архива: OK да/нет
Копия до обновления: путь …, verify-backup да/нет
Копия из ответа update (поле backup): путь …
update: securityPolicyChanged …, allowNetworks …, trustedProxies …, checks все true да/нет
network --docker-edge: выполнено / не нужно (bind …); сети …
Проверка: exit=0, all true, ready, 200, 401 — да/нет
Через 15 минут: все healthy, restarts=0 — да/нет
Проверка из офиса / VPN / с телефона без VPN: …
Старый каталог: /opt/toshkent-portal/portal-old-… (не удалён)
Ошибки: точный текст или «нет»
```

В отчёт не включать пароли, содержимое `.deploy/portal.env` и `.deploy/nginx.conf`, ключи TLS и ключ копий `.deploy/keys/backup.key`.
