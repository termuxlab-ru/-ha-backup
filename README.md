# HA Backup for Termux

Дополнительная копия Home Assistant на Android. **Лабораторный прототип.**
Проверки на Linux не подтверждают работу Android или восстановление системы HA.
Используйте только выделенное тестовое устройство без секретов и изолированную сеть.
Не открывайте порт в интернет. Сохраните независимую копию и ключ восстановления отдельно.

## Установка на чистом устройстве

Остановите старый экземпляр этого проекта, если запускали его. Старый конфиг с
internal-sftp не ограничивает доступ к файлам Termux. Установщик откажется менять
существующий ~/.ha-backup. Сохраните старые архивы отдельно до миграции.
Старые скрипты автозапуска остаются на телефоне даже после обновления Git.
Отключите их перед перезагрузкой. Установка копирует код в ~/.ha-backup,
обновление репозитория не обновляет установленные скрипты. Новый run.sh
отклонит старый формат установки. Не запускайте старый sshd_config вручную.

1. Создайте на доверенной машине отдельную пару ключей Ed25519 без парольной фразы.
   На телефон перенесите только публичный ключ. В Termux из каталога проекта выполните
   `HA_BACKUP_LAB_ONLY=1 bash setup.sh 192.168.1.25 ~/ha.pub`, подставив адрес телефона.
2. Запустите `bash run.sh`. Сверьте отпечаток ключа
   сервера с выводом установки через доверенный клиент. Остановка по Ctrl+C.
3. В [SFTP Storage](https://www.home-assistant.io/integrations/sftp_storage/)
   задайте IP телефона, порт 8023, выведенное установщиком имя, закрытый ключ и
   путь **/backup**. Включите дополнительное место хранения в настройках копий.
   Не полагайтесь на автоматическую проверку ключа сервера клиентом HA.
4. Создайте тестовую копию, проверьте наличие архива и скрытого файла метаданных.
   Скачайте через HA и восстановите на отдельном тестовом экземпляре.
   Сравните ожидаемые настройки, автоматизации и данные. Проверьте удаление тестовой
   копии и повторите после перезапуска Android. Этот сценарий пока не подтверждён.

## Контроль целостности

После передачи выполните из каталога проекта с Python 3.11+.

```sh
python check_backups.py ~/.ha-backup/storage --save ~/baseline.json
python check_backups.py ~/.ha-backup/storage --verify ~/baseline.json
```

Сохраните эталон отдельно. Повторная запись поверх него запрещена. Код 1 означает
пропажу или изменение ранее учтённых файлов, включая плановое удаление,
либо нарушение соответствия архива метаданным. Допускаются новые полные пары.
Если есть invalid_pairs, сохраните файлы отдельно и проверьте причину перед повторной передачей. SHA-256 не доказывает, что исходный архив пригоден для восстановления.

## Ограничения

- OpenSSH принудительно запускает storage.py. Клиенту доступны только обычные
  .tar и .ID.metadata.json в одном каталоге. Это фильтрация запросов приложения,
  без системного chroot и отдельного UID. Локальным процессам Termux нужно доверять.
  У клиента есть право удаления. Независимый аудит не проводился.
- Один писатель, последовательная запись, 4 ГиБ суммарно, резерв 256 МиБ,
  до 1024 файлов. Перезапись запрещена. В одной сессии отправьте сначала
  архив, затем .ID.metadata.json (до 1 МиБ). До закрытия метаданных архив
  остаётся временным. Проверяются путь, идентификатор и размер. Одиночная
  загрузка .tar обычным SFTP-клиентом не сохраняется.
  Публикация двух имён и удаление пары не атомарны при аварии устройства.
  После сбоя запустите проверку целостности.
- Журнал ~/.ha-backup/server.log ротируется во время работы при 1 МиБ,
  сохраняется один предыдущий файл. При ошибке sshd скрипт пытается отправить
  уведомление через доступную команду termux-notification. При остановке Android
  уведомление не гарантируется. Для добровольного автозапуска после ручной проверки
  откройте Termux:Boot, выполните `mkdir -p ~/.termux/boot` и
  `install -m 700 run.sh ~/.termux/boot/ha-backup`. Закрепите IP телефона на роутере.
  Пока адрес недоступен, скрипт повторяет проверку с интервалом от 2 до 60 секунд.
  Смена адреса и остановка процесса Android требуют ручного вмешательства.

## Проверки разработчика

На Linux нужны Python 3.11+, клиент и сервер OpenSSH. Выполните
`bash -n setup.sh && bash -n run.sh && python -m unittest -v`.
Для проверки AsyncSSH установите зависимости по версиям из .github/workflows/tests.yml.
Отдельный тест `python -m unittest -v ha_integration` использует клиент SFTP Storage
из пакета Home Assistant с тестовыми параметрами и синтетическим архивом.
Он сверяет описание копии через read_backup до передачи и после скачивания.
Он не запускает панель HA и не восстанавливает систему.

## English

Lab only. Use a disposable Termux installation on an isolated LAN. Keep independent
backups and recovery keys. Run the setup command above with your phone IP and a
dedicated Ed25519 public key. Start the foreground server as shown in step 2.
Use the printed username, port 8023, unencrypted private key and /backup in HA
SFTP Storage. Enable the location, upload, download and restore on a separate test
instance before relying on it. Android and HA recovery remain unverified.

Application-level SFTP filtering only. No OS jail. The client can delete backups.
One sequential writer, no overwrite, 4 GiB quota and 256 MiB reserve. Send the archive
and matching metadata in one session, in that order. The server discards a lone
archive. A power loss during publication can still leave an incomplete pair. Keep the SHA-256 baseline offline.
Verification reports changed or missing files and allows additions.

[Termux Lab](https://t.me/termuxlab_ru)
