# HA Backup for Termux

Дополнительная копия Home Assistant на Android. **Лабораторный прототип.**
Проверки на Linux не подтверждают работу Android, интеграции HA или восстановления.
Используйте только выделенное тестовое устройство без секретов и изолированную сеть.
Не открывайте порт в интернет. Сохраните независимую копию и ключ восстановления отдельно.

## Установка на чистом устройстве

Остановите старый экземпляр этого проекта, если запускали его. Старый конфиг с
internal-sftp не ограничивает доступ к файлам Termux. Установщик откажется менять
существующий ~/.ha-backup. Сохраните старые архивы отдельно до миграции.

1. Создайте на доверенной машине отдельную пару ключей Ed25519 без парольной фразы.
   На телефон перенесите только публичный ключ. В Termux из каталога проекта выполните
   `HA_BACKUP_LAB_ONLY=1 bash setup.sh 192.168.1.25 ~/ha.pub`, подставив адрес телефона.
2. Запустите `sshd -D -e -f ~/.ha-backup/sshd_config`. Сверьте отпечаток ключа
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
python -m unittest -v
```

Сохраните эталон отдельно. Повторная запись поверх него запрещена. Код 1 означает
пропажу или изменение ранее учтённых файлов, включая плановое удаление. Новые файлы
допускаются. SHA-256 не доказывает, что исходный архив пригоден для восстановления.

## Ограничения

- OpenSSH принудительно запускает storage.py. Клиенту доступны только обычные
  .tar и .ID.metadata.json в одном каталоге. Это фильтрация запросов приложения,
  без системного chroot и отдельного UID. Локальным процессам Termux нужно доверять.
  У клиента есть право удаления. Независимый аудит не проводился.
- Один писатель, последовательная запись, 4 ГиБ суммарно, резерв 256 МиБ,
  до 1024 файлов. Перезапись запрещена. Обрыв до CLOSE оставляет файл
  неопубликованным. После аварийного завершения остаток очищается при следующей
  загрузке. Закрытый короткий архив или архив без метаданных возможен.
- Для запуска с журналом используйте `bash run.sh`. Журнал ~/.ha-backup/server.log
  ротируется при запуске после 1 МиБ. При ошибке sshd скрипт пытается отправить
  уведомление через доступную команду termux-notification. При остановке Android
  уведомление не гарантируется. Для добровольного автозапуска после ручной проверки
  откройте Termux:Boot, выполните `mkdir -p ~/.termux/boot` и
  `install -m 700 run.sh ~/.termux/boot/ha-backup`. Нужен доступный при старте
  постоянный IP. Повторных попыток при отсутствии сети нет.

## English

Lab only. Use a disposable Termux installation on an isolated LAN. Keep independent
backups and recovery keys. Run the setup command above with your phone IP and a
dedicated Ed25519 public key. Start the foreground server as shown in step 2.
Use the printed username, port 8023, unencrypted private key and /backup in HA
SFTP Storage. Enable the location, upload, download and restore on a separate test
instance before relying on it. Android and HA recovery remain unverified.

Application-level SFTP filtering only. No OS jail. The client can delete backups.
One sequential writer, no overwrite, 4 GiB quota and 256 MiB reserve. An archive
and its metadata are committed separately. Keep the SHA-256 baseline offline.
Verification reports changed or missing files and allows additions.

[Termux Lab](https://t.me/termuxlab_ru)
