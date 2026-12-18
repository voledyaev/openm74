#!/usr/bin/env python3
"""Language for the GUI: Russian and English, chosen from the system or by the user.

Two decisions shape this file.

**What gets translated.** The interface does, completely. The engine's log does not, and
that is deliberate rather than lazy: it is a stream of addresses, hex, register names, baud
rates and status bytes, and translating `ACK`, `MOV` or `baud` makes a log harder to search,
harder to compare against the docs and harder to paste into a bug report. What a user
actually needs to *understand* -- how far along the job is, whether it worked, what to do
when it did not -- does not come from that stream at all. It arrives as structured events
(see `--progress json`), and the interface renders those in whichever language is selected.
That split is why localisation here is a catalogue rather than a rewrite.

**Which language.** Russian if the system says Russian, English for everything else,
overridable by the user and remembered. The default leans English on purpose: this ECU is
mostly a Russian-speaking audience, so the Russian half of the interface is the one that
must be right -- but a tool that silently speaks Russian to someone whose machine is set to
Portuguese is a tool they cannot use at all.
"""
import os
import sys

LANGS = ("ru", "en")
DEFAULT = "en"
_lang = DEFAULT


def detect():
    """The language this machine is set to, as best it can be asked.

    Environment first, so a deliberate override always wins and so tests can pin it. Then
    the platform, because the environment is exactly what a GUI application does NOT get:
    a bundle launched from a desktop inherits almost none of a shell's variables, which is
    why LANG alone would report English to half the people this is written for.
    """
    for var in ("OPENM74_LANG", "LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        v = os.environ.get(var)
        if v:
            return "ru" if v.strip().lower().startswith("ru") else "en"

    if sys.platform == "darwin":
        try:
            import subprocess
            out = subprocess.check_output(
                ["defaults", "read", "-g", "AppleLocale"],
                stderr=subprocess.DEVNULL, timeout=5)
            return "ru" if out.decode("utf-8", "replace").strip().lower().startswith("ru") \
                else "en"
        except Exception:
            pass
    elif sys.platform == "win32":
        try:
            import ctypes
            # low 10 bits are the primary language; 0x19 is LANG_RUSSIAN
            return "ru" if (ctypes.windll.kernel32.GetUserDefaultUILanguage()
                            & 0x3FF) == 0x19 else "en"
        except Exception:
            pass

    try:
        import locale
        loc = (locale.getdefaultlocale()[0] or "")
        return "ru" if loc.lower().startswith("ru") else "en"
    except Exception:
        return DEFAULT


def set_lang(code):
    global _lang
    _lang = code if code in LANGS else DEFAULT
    return _lang


def get_lang():
    return _lang


def t(key, *args, lang=None):
    """Look a string up in the current language.

    A missing key returns the key itself rather than raising: a half-translated build should
    look obviously unfinished, not refuse to open the window someone needs to flash an ECU.
    tools/check_gui_platform.py fails on any key missing from any language, so 'obviously
    unfinished' is a thing that gets caught before shipping rather than in front of a user.
    """
    row = STRINGS.get(key)
    if row is None:
        return key
    s = row.get(lang or _lang) or row.get(DEFAULT) or key
    return (s % args) if args else s


def missing():
    """Every (key, language) pair that has no string.  Used by the platform checks."""
    out = []
    for key, row in STRINGS.items():
        for lang in LANGS:
            if not row.get(lang):
                out.append((key, lang))
    return out


# ---------------------------------------------------------------------------
# The catalogue.  Keys are dotted and grouped by where they appear, so a screen can be
# reviewed by reading one block rather than by hunting.
STRINGS = {
    "offline.title": {"ru": "Работа с файлами · без ЭБУ", "en": "Files only · offline"},
    "offline.info": {
        "ru": "Поиск адаптеров, чтение и запись ЭБУ отключены.",
        "en": "Adapter detection, ECU reads and writes are disabled.",
    },
    "offline.files": {
        "ru": "Выберите образ для проверки размера и КС или откройте сравнение двух файлов.",
        "en": "Choose an image to check its size and checksum, or compare two files.",
    },
    "offline.records": {
        "ru": "Откройте «История…», чтобы посмотреть результаты, сверить файлы "
              "или сохранить отчёт. Папка карточек — %s",
        "en": "Use Job history… to review attempts, check files or export a report. "
              "Record folder — %s",
    },
    "offline.status": {
        "ru": "Состояние ЭБУ по файлам неизвестно.",
        "en": "The current ECU state cannot be determined from files.",
    },
    "record.trial": {
        "ru": "УЧЕБНЫЙ ПРИМЕР · Синтетические файлы. Операций с ЭБУ не было.",
        "en": "TRAINING EXAMPLE · Synthetic files. No ECU operation took place.",
    },
    "record.trial_only": {
        "ru": "Учебные данные. Запись в ЭБУ запрещена.",
        "en": "Training data cannot be written to an ECU.",
    },
    "record.check": {"ru": "Сверить файлы", "en": "Check files"},
    "record.checked": {
        "ru": "Размеры и SHA-256 образа и исходной резервной копии совпали с карточкой. "
              "Блок не проверялся.",
        "en": "Image and original backup sizes and SHA-256 match the record. "
              "The ECU has not been checked.",
    },
    "record.boot_changed": {
        "ru": "Загрузочный сектор этого снимка отличается от исходной резервной копии.",
        "en": "The boot sector in this snapshot differs from the original backup.",
    },
    "record.previous": {
        "ru": "Предыдущая попытка могла изменить память блока. Последующий отказ "
              "до стирания не подтверждает восстановление исходного состояния.",
        "en": "An earlier attempt may have changed flash. A later refusal before "
              "erasure does not confirm restoration of the original state.",
    },
    "record.retries": {
        "ru": "Отказ до стирания относится только к указанной попытке. Предыдущая попытка "
              "могла изменить память блока.",
        "en": "A refusal before erasure applies to that attempt only. A previous attempt "
              "may have changed flash memory.",
    },
    "record.progress": {
        "ru": "Подтверждено секторов до остановки: %d. Из них уже совпадали: %d.",
        "en": "Sectors confirmed before the stop: %d. Already matched: %d.",
    },
    "record.excluded": {"ru": "Недоступные участки", "en": "Unmapped regions"},
    "record.planned": {"ru": "Заданная область", "en": "Intended region"},
    "record.reviewed": {"ru": "Задание принято", "en": "Job accepted"},
    "record.backup-verified": {"ru": "Резервная копия проверена", "en": "Backup verified"},
    "record.erase-requested": {"ru": "Запрошено стирание сектора", "en": "Sector erase requested"},
    "record.sector-checked": {"ru": "Сектор проверен", "en": "Sector checked"},
    "record.unmapped": {"ru": "Участок недоступен", "en": "Region unavailable"},
    "record.read_title": {
        "ru": "OpenM74 · Отчёт о чтении",
        "en": "OpenM74 · Read report",
    },
    "record.read": {
        "ru": "Чтение",
        "en": "Read",
    },
    "record.write": {
        "ru": "Запись",
        "en": "Write",
    },
    "record.full": {
        "ru": "Полный дамп",
        "en": "Full capture",
    },
    "record.partial": {
        "ru": "Неполное чтение",
        "en": "Incomplete read",
    },
    "record.limited": {
        "ru": "Заданный диапазон",
        "en": "Requested range",
    },
    "record.read_size": {
        "ru": "Запрошено %d из %d байт. Сохранено %d байт.",
        "en": "Requested %d of %d bytes. Saved %d bytes.",
    },
    "record.short_by": {
        "ru": "До конца запрошенного диапазона не хватает %d байт.",
        "en": "Missing %d bytes from the requested range.",
    },
    "record.not_full": {
        "ru": "Этот файл нельзя использовать как полную резервную копию.",
        "en": "This file cannot serve as a full backup.",
    },
    "record.capture": {
        "ru": "Сохранённый дамп",
        "en": "Saved capture",
    },
    "record.read_check": {
        "ru": "Проверить файл",
        "en": "Check capture",
    },
    "record.capture_checked": {
        "ru": "Длина и SHA-256 файла совпали с карточкой чтения.",
        "en": "The file size and SHA-256 match the read record.",
    },
    "record.capture_unavailable": {
        "ru": "Дамп недоступен. Проверьте путь в карточке чтения.",
        "en": "Capture unavailable. Check the path in the read record.",
    },
    "record.capture_changed": {
        "ru": "Размер или SHA-256 дампа изменился. Выберите исходный файл чтения.",
        "en": "Capture size or SHA-256 has changed. Locate the original capture.",
    },
    "record.reference": {
        "ru": "Эталон при чтении",
        "en": "Reference at the time of reading",
    },
    "record.ref_compare": {
        "ru": "Сравнить с эталоном",
        "en": "Compare with reference",
    },
    "record.reference_changed": {
        "ru": "Размер или SHA-256 эталона изменился с момента чтения.",
        "en": "The reference size or SHA-256 has changed since the read.",
    },
    "record.reference_unavailable": {
        "ru": "Прежний эталон недоступен. Проверьте путь в карточке.",
        "en": "Original reference unavailable. Check the path in the record.",
    },
    "record.prefix": {
        "ru": "С эталоном сверены только первые %d байт. SHA-256 этой части",
        "en": "Only the first %d bytes of the reference were compared. SHA-256 of this part",
    },
    "record.whole_compare": {
        "ru": "В окне сравнения открываются файлы целиком, включая остаток эталона.",
        "en": "The comparison window shows whole files, including the rest of the reference.",
    },
    "record.ref_match": {
        "ru": "При чтении сохранённые байты совпали с эталоном в пределах сверки.",
        "en": "The saved bytes matched the reference within the range compared at read time.",
    },
    "record.ref_different": {
        "ru": "При чтении обнаружены отличия от эталона.",
        "en": "The capture differed from the reference at read time.",
    },
    "record.ref_not_requested": {
        "ru": "При чтении эталон не задан. Независимой сверки не было.",
        "en": "No reference supplied at read time. No independent comparison was made.",
    },
    "record.ref_out_of_range": {
        "ru": "Эталон не охватывает весь запрошенный участок. Сверка не состоялась.",
        "en": "The reference did not cover the requested region. No comparison was made.",
    },
    "record.ref_unavailable": {
        "ru": "При чтении эталон оказался недоступен или пуст. Сверка не состоялась.",
        "en": "The reference was unavailable or empty at read time. No comparison was made.",
    },
    "record.read_limit": {
        "ru": "Карточка описывает момент чтения. Текущее состояние блока неизвестно.",
        "en": "The record describes the original read. The current ECU state is unknown.",
    },
    "record.read_io": {
        "ru": "Дамп сохранён, карточку чтения записать не удалось. Проверьте папку журнала.",
        "en": "Capture saved, but the read record could not be saved. Check the log folder.",
    },
    "record.empty_writes": {
        "ru": "В этой папке ещё нет карточек записи. Выберите карточку из другой папки.",
        "en": "No write records in this folder yet. Select one from another folder.",
    },
    "record.title": {"ru": "История операций", "en": "Job history"},
    "record.button": {"ru": "История…", "en": "Job history…"},
    "record.choose": {
        "ru": "Выберите карточку прерванной записи",
        "en": "Choose an interrupted write",
    },
    "record.clear": {"ru": "Снять выбор", "en": "Clear selection"},
    "record.empty": {
        "ru": "Здесь появятся карточки чтения и записи. Можно открыть карточку из другой "
              "папки.",
        "en": "Read and write records will appear here. You can open a record from another "
              "folder.",
    },
    "record.open": {"ru": "Открыть карточку…", "en": "Open record…"},
    "record.attach": {"ru": "Подготовить продолжение", "en": "Prepare to resume"},
    "record.attached": {"ru": "Выбрана карточка %s", "en": "Selected record %s"},
    "record.compare": {"ru": "Сравнить копию и образ", "en": "Compare backup and image"},
    "record.export": {"ru": "Отчёт…", "en": "Export report…"},
    "record.close": {"ru": "Закрыть", "en": "Close"},
    "record.report": {"ru": "OpenM74 · Отчёт о записи", "en": "OpenM74 · Write report"},
    "record.export_error": {
        "ru": "Отчёт не сохранён. Итог операции не изменился.",
        "en": "Report not saved. The job outcome is unchanged.",
    },
    "record.export_ok": {
        "ru": "Отчёт сохранён без путей и серийных номеров.",
        "en": "Report saved without paths or serial numbers.",
    },
    "record.new_file": {
        "ru": "Выберите новое имя отчёта в формате .txt.",
        "en": "Choose a new .txt file name for the report.",
    },
    "record.record_changed": {
        "ru": "Карточка изменилась. Откройте её заново и проверьте сведения.",
        "en": "The record changed. Reopen it and review its contents.",
    },
    "record.image": {"ru": "Выбранный образ", "en": "Intended image"},
    "record.original": {"ru": "Исходная резервная копия", "en": "Original backup"},
    "record.later": {"ru": "Снимок перед этой попыткой", "en": "Snapshot before this attempt"},
    "record.attempt": {"ru": "Попытка %d", "en": "Attempt %d"},
    "record.bytes": {"ru": "%d байт", "en": "%d bytes"},
    "record.last": {"ru": "Последний проверенный сектор", "en": "Last checked sector"},
    "record.stage": {"ru": "Последний этап", "en": "Last stage"},
    "record.scope": {"ru": "Область записи", "en": "Write region"},
    "record.identity": {"ru": "Признаки блока", "en": "Target evidence"},
    "record.boot": {"ru": "Загрузочный сектор", "en": "Boot sector"},
    "record.limit": {
        "ru": "Признаки блока и хеш загрузочного сектора могут совпасть у разных экземпляров. "
              "Работоспособность двигателя не проверялась.",
        "en": "Different units can share the same identifiers and boot sector hash. Engine "
              "operation has not been tested.",
    },
    "record.unknown": {"ru": "Нет подтверждения", "en": "Unconfirmed"},
    "record.complete": {"ru": "Запись завершена", "en": "Write complete"},
    "record.failed": {"ru": "Попытка завершилась ошибкой", "en": "Attempt failed"},
    "record.interrupted": {"ru": "Запись прервана", "en": "Write interrupted"},
    "record.running": {
        "ru": "Нет сохранённого итога. Убедитесь, что операция уже остановилась.",
        "en": "No recorded outcome. Check that the operation has stopped.",
    },
    "record.unreadable": {"ru": "Не удалось открыть карточку", "en": "Cannot open record"},
    "record.confirm": {
        "ru": "Я проверил, что на стенде тот же физический блок и предыдущая операция "
              "остановлена. Продолжить после повторной проверки файлов и блока?",
        "en": "I have checked that this is the same physical ECU and the previous operation "
              "has stopped. Resume after rechecking the files and target?",
    },
    "record.record_invalid": {
        "ru": "Неподдерживаемая или повреждённая карточка.",
        "en": "Unsupported or damaged record.",
    },
    "record.record_unreadable": {
        "ru": "Не удалось прочитать карточку. Проверьте файл и права доступа.",
        "en": "Cannot read the record. Check the file and permissions.",
    },
    "record.record_busy": {
        "ru": "Карточка уже используется. Дождитесь окончания операции.",
        "en": "Record in use. Wait for the job to finish.",
    },
    "record.record_complete": {
        "ru": "Эта запись уже завершена.",
        "en": "This write has already completed.",
    },
    "record.image_changed": {
        "ru": "Образ отсутствует или его SHA-256 отличается от указанного в карточке. "
              "Проверьте исходный файл.",
        "en": "Image missing or SHA-256 differs from the record. Check the original file.",
    },
    "record.backup_unavailable": {
        "ru": "Не найдена исходная резервная копия. Проверьте путь в карточке.",
        "en": "Original backup unavailable. Check the path in the record.",
    },
    "record.backup_changed": {
        "ru": "Исходная резервная копия не прошла сверку. Проверьте размер и SHA-256.",
        "en": "The original backup failed verification. Check its size and SHA-256.",
    },
    "record.evidence_missing": {
        "ru": "Для продолжения не хватает подтверждённых сведений о блоке или исходной копии.",
        "en": "Not enough verified evidence about the target or original backup to resume.",
    },
    "record.target_changed": {
        "ru": "Признаки блока отличаются от сохранённых. Проверьте подключение и выбор "
              "карточки.",
        "en": "Target evidence differs from the record. Check the connection and record "
              "selection.",
    },
    "record.record_required": {
        "ru": "Сначала выберите прерванную запись в списке карточек.",
        "en": "Select an interrupted write from the records first.",
    },
    "record.record_io": {
        "ru": "Не удалось обновить карточку. Проверьте свободное место и права записи. "
              "Последние сведения могут отсутствовать.",
        "en": "Could not update the record. Check free space and write permissions. Recent "
              "information may be missing.",
    },
    "record.confirmation_required": {
        "ru": "Подтвердите, что на стенде тот же блок.",
        "en": "Confirm that this is the same physical ECU.",
    },
    "record.writing": {"ru": "Запись секторов", "en": "Programming sectors"},
    "record.verifying": {"ru": "Итоговая сверка", "en": "Final verification"},
    "record.backup": {"ru": "Получение резервной копии", "en": "Capturing backup"},
    "record.backup-saved": {"ru": "Резервная копия сохранена", "en": "Backup saved"},
    "record.connect": {
        "ru": "Подключение и проверка блока",
        "en": "Connection and identification",
    },
    "job.sectors": {"ru": "Записано секторов: %d, уже совпадали: %d.",
                    "en": "Sectors programmed: %d, already matched: %d."},
    "job.backup_failed": {"ru": "Не удалось получить проверенную резервную копию.",
                          "en": "Could not obtain a verified backup."},
    "job.partial": {"ru": "Сохранена часть чтения: %d байт; недостаёт %d.",
                    "en": "Partial capture saved: %d bytes, %d missing."},
    "job.read": {"ru": "Прочитано %d байт.", "en": "Read %d bytes."},
    "job.read_no_reference": {"ru": "Прочитано %d байт. Эталон для сверки не задан.",
                              "en": "Read %d bytes. No reference supplied."},
    "job.read_match": {"ru": "Прочитано %d байт. Содержимое совпадает с эталоном.",
                       "en": "Read %d bytes. Contents match the reference."},
    "job.read_different": {"ru": "Прочитано %d байт. Есть отличия от эталона.",
                           "en": "Read %d bytes. Contents differ from the reference."},
    "job.read_unchecked": {"ru": "Прочитано %d байт. Сверка с эталоном не выполнена.",
                           "en": "Read %d bytes. Reference comparison unavailable."},
    "job.read_incomplete": {"ru": "Чтение не завершено.", "en": "Read incomplete."},
    "job.write_incomplete": {"ru": "Запись не завершена. Состояние ЭБУ не подтверждено. "
                                   "Сохраните исходную резервную копию.",
                             "en": "Write incomplete. ECU state uncertain. "
                                   "Keep the original backup."},
    "job.write_refused": {
        "ru": "Остановлено до стирания. В этой попытке флеш-память не изменялась.",
        "en": "Stopped before erase. This attempt did not change flash memory.",
    },
    "job.sector_checksum": {"ru": "Запись завершена. Режим проверки по контрольной сумме.",
                            "en": "Write complete. Sector checksum verification mode."},
    "job.final_byte_readback": {"ru": "Запись завершена. Выполнена итоговая побайтная сверка.",
                                "en": "Write complete. Final byte-for-byte readback passed."},
    "job.unmapped": {"ru": "Недоступных участков: %d. Не размещено байт образа: %d.",
                     "en": "Unmapped regions: %d. Image bytes not placed: %d."},
    "job.boot": {"ru": "Сохранён загрузочный сектор ЭБУ; в нём %d байт отличаются от образа.",
                 "en": "ECU boot sector preserved; %d bytes differ from the image."},

    # --- identity ---------------------------------------------------------
    "app.title": {
        "ru": u"openm74 — чтение и запись флеша ЭБУ M74 CAN",
        "en": u"openm74 — read and write the M74 CAN ECU flash",
    },
    "app.device": {
        "ru": u"ЭБУ Итэлма M74 CAN · 11183-1411020-62 · плата M74_v6.36 · Infineon XC2765X",
        "en": u"Itelma M74 CAN ECU · 11183-1411020-62 · board M74_v6.36 · Infineon XC2765X",
    },

    # --- main window ------------------------------------------------------
    "ui.read_tab": {"ru": u"Чтение", "en": u"Read"},
    "ui.write_tab": {"ru": u"Запись", "en": u"Write"},
    "ui.connection": {
        "ru": u"Подключение",
        "en": u"Connection",
    },
    "ui.target_ecu": {
        "ru": u"Целевой блок",
        "en": u"Target ECU",
    },
    "ui.ecu_unchecked": {
        "ru": u"ЭБУ ещё не проверен",
        "en": u"ECU not checked yet",
    },
    "ui.ecu_checked": {
        "ru": u"Последняя проверка: блок опознан",
        "en": u"Last check: ECU identified",
    },
    "ui.ecu_overridden": {
        "ru": u"Проверка не пройдена — включён обход",
        "en": u"Check failed — override enabled",
    },
    "ui.ecu_refused": {
        "ru": u"Проверка блока не пройдена",
        "en": u"ECU check failed",
    },
    "ui.wiring": {
        "ru": u"Схема подключения",
        "en": u"Wiring diagram",
    },
    "ui.files_location": {
        "ru": u"Откройте «Журнал», чтобы узнать папку резервных копий.",
        "en": u"Open the log to find the backup folder.",
    },
    "ui.operation": {
        "ru": u"Операция с прошивкой",
        "en": u"Firmware operation",
    },
    "ui.read_description": {
        "ru": u"Сохранение полного образа флеша. Содержимое ЭБУ не меняется.",
        "en": u"Save the full flash image. The ECU is not modified.",
    },
    "ui.write_description": {
        "ru": u"Запись образа с резервной копией и проверкой результата.",
        "en": u"Write an image with a backup and verification.",
    },
    "ui.hash_compare": {"ru": "Сравнить файлы…", "en": "Compare files…"},
    "ui.hash_file": {"ru": "Файл %d", "en": "File %d"},
    "ui.hash_recheck": {"ru": "Проверить снова", "en": "Check again"},
    "ui.hash_retry_changed": {
        "ru": "Проверка повторится автоматически, если проблемный файл появится или изменится.",
        "en": "The check will run again automatically if the affected file appears or changes.",
    },
    "ui.hash_stale": {
        "ru": "Файл изменён, заменён или удалён после проверки. Нажмите «Проверить снова».",
        "en": "A file changed, was replaced or was removed after this check. Click Check again.",
    },
    "ui.hash_busy": {"ru": "Вычисление SHA-256…", "en": "Computing SHA-256…"},
    "ui.hash_same_file": {
        "ru": "Оба пути ведут к одному файлу. Для проверки копии выберите отдельный файл.",
        "en": "Both paths point to the same file. To check a copy, select a separate file.",
    },
    "ui.hash_empty": {
        "ru": "Файл пуст (0 байт). Выберите файл с данными.",
        "en": "The file is empty (0 bytes). Choose a file containing data.",
    },
    "ui.hash_match": {
        "ru": "SHA-256 файлов совпадает. Различающихся байтов: 0.",
        "en": "The file hashes match. Differing bytes: 0.",
    },
    "ui.hash_differ": {
        "ru": "Различающихся байтов: %d. Первое отличие по смещению 0x%X от начала файла.",
        "en": "Differing bytes: %d. First difference at file offset 0x%X.",
    },
    "ui.hash_sizes": {
        "ru": "Размеры различаются. Файл 1: %d Б. Файл 2: %d Б.",
        "en": "Sizes differ. File 1: %d bytes. File 2: %d bytes.",
    },
    "ui.hash_overlap_match": {
        "ru": "Короткий файл целиком совпадает с началом длинного (%d Б).",
        "en": "The shorter file matches the first %d bytes of the longer file.",
    },
    "ui.hash_overlap_differ": {
        "ru": "В общей части различающихся байтов: %d. Первое отличие по смещению 0x%X.",
        "en": "Differing bytes within the common length: %d. First difference at file offset 0x%X.",
    },
    "ui.hash_extra_bytes": {
        "ru": "Дополнительные данные файла %d начинаются со смещения 0x%X и занимают %d Б.",
        "en": "File %d is longer. Starting at offset 0x%X, it has %d additional bytes.",
    },
    "ui.hash_copy_offset": {
        "ru": "Копировать %s для поиска по картам",
        "en": "Copy %s for map search",
    },
    "ui.hash_copied_offset": {"ru": "Скопировано %s", "en": "Copied %s"},
    "ui.csv_export": {"ru": "Все диапазоны в CSV…", "en": "Export all ranges to CSV…"},
    "ui.csv_saving": {"ru": "Сохранение CSV…", "en": "Saving CSV…"},
    "ui.csv_saved": {"ru": "Отчёт CSV сохранён в %s", "en": "CSV report saved to %s"},
    "ui.csv_unsafe": {
        "ru": "Выберите отдельный файл CSV. Этот путь ведёт к исходному файлу, ссылке или папке.",
        "en": "Choose a separate CSV file. This path is an input, a link, or a special file.",
    },
    "ui.csv_suffix": {"ru": "Выберите имя с расширением .csv.", "en": "Use a .csv filename."},
    "ui.csv_target_changed": {
        "ru": "Файл отчёта изменился во время экспорта. Выберите путь ещё раз.",
        "en": "The report destination changed during export. Choose the path again.",
    },
    "ui.hash_ranges": {
        "ru": "Диапазоны отличий, показано %d из %d (границы включительно)",
        "en": "Difference ranges, showing %d of %d (inclusive offsets)",
    },
    "ui.hash_range": {
        "ru": "0x%08X–0x%08X  ·  %d Б",
        "en": "0x%08X–0x%08X  ·  %d B",
    },
    "ui.range_copy": {"ru": "Копировать диапазон", "en": "Copy range"},
    "ui.range_copied": {"ru": "Диапазон скопирован", "en": "Range copied"},
    "ui.range_reversed": {
        "ru": "Конец диапазона должен быть не меньше начала.",
        "en": "The end offset must be at or after the start.",
    },
    "ui.range_not_inside": {
        "ru": "Указанные границы должны лежать внутри одного диапазона отличий.",
        "en": "Both offsets must lie within one difference range.",
    },
    "ui.range_query": {"ru": "Номер или адрес 0x…", "en": "Number or offset 0x…"},
    "ui.range_go": {"ru": "Перейти", "en": "Go"},
    "ui.range_bad_query": {
        "ru": "Введите номер, смещение (0x1A) или границы (@0x1A-0x2F).",
        "en": "Enter a number, an offset (0x1A), or a range (@0x1A-0x2F).",
    },
    "ui.range_bad_number": {
        "ru": "Номер диапазона должен быть от 1 до %d.",
        "en": "Enter a range number from 1 to %d.",
    },
    "ui.range_equal_at": {
        "ru": "По смещению 0x%X байты обоих файлов совпадают.",
        "en": "Both files have the same byte at offset 0x%X.",
    },
    "ui.range_outside_files": {
        "ru": "Смещение находится за концом обоих файлов.",
        "en": "The offset is beyond the end of both files.",
    },
    "ui.range_previous": {"ru": "← Предыдущий", "en": "← Previous"},
    "ui.range_next": {"ru": "Следующий →", "en": "Next →"},
    "ui.range_position": {
        "ru": "Диапазон %d из %d  ·  0x%X–0x%X  ·  %d Б",
        "en": "Range %d of %d  ·  0x%X–0x%X  ·  %d B",
    },
    "ui.range_index_error": {
        "ru": "Список для переходов недоступен. Повторите проверку или сохраните диапазоны в CSV.",
        "en": "Range navigation is unavailable. Check again or export the ranges to CSV.",
    },
    "ui.hash_hex": {
        "ru": "Байты у отличия 0x%X  ·  [ ] отличие, -- конец файла",
        "en": "Bytes at difference 0x%X  ·  [ ] difference, -- end of file",
    },
    "ui.hash_unreadable": {
        "ru": "Не удалось открыть обычный файл.", "en": "Unable to open a regular file.",
    },
    "ui.hash_changed": {
        "ru": "Файл изменился при чтении.", "en": "The file changed while being read.",
    },
    "ui.hash_rom_label": {"ru": "КС ПЗУ", "en": "ROM checksum"},
    "ui.hash_rom_size": {
        "ru": "Не проверена. Для проверки КС в этом окне нужен образ 768 или 832 КиБ.",
        "en": "Not checked. This window checks ROM images of 768 or 832 KiB.",
    },
    "ui.hash_rom_mismatch": {
        "ru": "Записанная в файле КС расходится с расчётной.",
        "en": "The stored checksum differs from the calculated value.",
    },
    "ui.hash_scope": {
        "ru": "SHA-256 сравнивает содержимое файлов. КС ПЗУ проверяется внутри каждого образа. "
              "Для оценки совместимости нужны данные ЭБУ.",
        "en": "SHA-256 compares file contents. The ROM checksum is checked within each image. "
              "Assessing compatibility requires ECU information.",
    },
    "ui.folder_dump": {"ru": u"Папка образа", "en": u"Show dump in folder"},
    "ui.folder_partial": {"ru": u"Папка неполного образа", "en": u"Show partial dump in folder"},
    "ui.folder_backup": {"ru": u"Папка резервной копии", "en": u"Show backup in folder"},
    "ui.saved_missing": {
        "ru": u"Сохранённый файл был удалён, перемещён или изменён:\n%s",
        "en": u"The saved file was removed, moved or changed:\n%s",
    },
    "ui.folder_failed": {
        "ru": u"Не удалось открыть папку файла %s\n%s",
        "en": u"Could not open the folder for %s\n%s",
    },
    "ui.output_file": {
        "ru": u"Файл для сохранения",
        "en": u"Output file",
    },
    "ui.last_read_path": {
        "ru": u"Последний выбранный путь для чтения",
        "en": u"Last selected read destination",
    },
    "ui.output_before_read": {
        "ru": u"Папка и имя будут выбраны перед чтением",
        "en": u"Choose the folder and filename before reading",
    },
    "ui.image_not_found": {
        "ru": u"Файл по этому пути не найден. Проверьте путь или выберите файл заново.",
        "en": u"No file was found at this path. Check the path or choose the file again.",
    },
    "ui.image_is_folder": {
        "ru": u"Выбрана папка. Выберите в ней файл образа.",
        "en": u"This path is a folder. Choose the image file inside it.",
    },
    "ui.image_no_access": {
        "ru": u"Нет доступа к этому пути. Проверьте права доступа к файлу и папке.",
        "en": u"Access to this path was denied. Check the file and folder permissions.",
    },
    "ui.image_not_regular": {
        "ru": u"Этот путь указывает на специальный файл. Выберите обычный файл образа.",
        "en": u"This path points to a special file. Choose a regular image file.",
    },
    "ui.image_path_error": {
        "ru": u"Не удалось открыть путь к образу. Проверьте путь и доступность диска.",
        "en": u"The image path is unavailable. Check the path and that the drive is accessible.",
    },
    "ui.no_image": {
        "ru": u"Выберите доступный файл образа",
        "en": u"Choose a readable image file",
    },
    "ui.preproduction_sum": {
        "ru": "Досерийный I414DA01. По адресу файла 0x8BD58 записано 0x%04X, "
              "расчётная сумма 0x%04X. Это расхождение присутствует в заводском эталоне.",
        "en": "Pre-production I414DA01. File offset 0x8BD58 stores 0x%04X, "
              "and the computed sum is 0x%04X. The factory reference has this discrepancy.",
    },
    "ui.file_checksum_busy": {
        "ru": u"Проверяем контрольную сумму файла…",
        "en": u"Checking the file checksum…",
    },
    "ui.file_checksum_match": {
        "ru": u"Контрольная сумма ПЗУ в файле совпадает с расчётной.",
        "en": u"The file’s stored ROM checksum matches the calculated value.",
    },
    "ui.file_checksum_mismatch": {
        "ru": u"Внимание: контрольная сумма ПЗУ расходится. При записи файл не исправляется.",
        "en": u"Warning: ROM checksum mismatch. Writing preserves the file’s original bytes.",
    },
    "ui.file_checksum_unknown": {
        "ru": u"Контрольная сумма ПЗУ не проверена: схема в этом файле не распознана.",
        "en": u"ROM checksum unchecked: the checksum scheme in this file could not be identified.",
    },
    "ui.file_checksum_read_error": {
        "ru": u"Не удалось прочитать полный образ. Проверьте файл и права доступа.",
        "en": u"Could not read the complete image. Check the file and its permissions.",
    },
    "ui.file_checksum_failed": {
        "ru": u"Не удалось проверить контрольную сумму ПЗУ этого файла.",
        "en": u"The file’s ROM checksum could not be checked.",
    },
    "ui.file_changed": {
        "ru": u"Файл изменился. Перед записью проверьте новый результат.",
        "en": u"The file changed. Review its new status before writing.",
    },
    "ui.image_details": {
        "ru": u"%s · %d КБ",
        "en": u"%s · %d KB",
    },
    "ui.reliable_short": {
        "ru": u"Надёжно",
        "en": u"Reliable",
    },
    "ui.fast_short": {
        "ru": u"Быстро",
        "en": u"Fast",
    },
    "ui.read_summary": {
        "ru": u"После чтения проверяются размер образа и контрольная сумма ПЗУ, "
              u"если её удаётся определить.",
        "en": u"After reading, image size and ROM checksum are checked "
              u"when the checksum can be identified.",
    },
    "ui.progress": {
        "ru": u"Ход операции",
        "en": u"Operation progress",
    },
    "ui.open_log": {
        "ru": u"Журнал ↗",
        "en": u"Log ↗",
    },
    "ui.log_title": {
        "ru": u"openm74 — журнал операций",
        "en": u"openm74 — operation log",
    },
    "ui.adapter": {"ru": u"Адаптер:", "en": u"Adapter:"},
    "ui.refresh": {"ru": u"Обновить", "en": u"Refresh"},
    "ui.image_file": {"ru": u"Файл образа:", "en": u"Image file:"},
    "ui.choose": {"ru": u"Выбрать…", "en": u"Choose…"},
    "menu.view": {"ru": u"Вид", "en": u"View"},
    "menu.help": {"ru": u"Помощь", "en": u"Help"},
    "menu.language": {"ru": u"Язык", "en": u"Language"},
    "menu.theme": {"ru": u"Оформление", "en": u"Appearance"},
    "menu.theme_auto": {"ru": u"Как в системе", "en": u"Match the system"},
    "menu.theme_light": {"ru": u"Светлое", "en": u"Light"},
    "menu.theme_dark": {"ru": u"Тёмное", "en": u"Dark"},
    "ui.mode_frame": {"ru": u"Режим записи", "en": u"Write mode"},
    "ui.mode_reliable": {
        "ru": u"Надёжно — полная побайтная сверка каждого сектора и всего образа в конце. "
              u"Дольше.",
        "en": u"Reliable — every sector verified byte for byte, and the whole image read "
              u"back at the end. Slower.",
    },
    "ui.mode_fast": {
        # "вдвое"/"twice" was never measured: 206 sectors come out at ~8 min fast against
        # ~13 reliable, which is about 1.6x.  The CLI's own --mode help says "about a third
        # quicker"; this label is the same claim and must not disagree with it.
        "ru": u"Быстро — сверка каждого сектора по контрольной сумме. Примерно на треть "
              u"быстрее.",
        "en": u"Fast — each sector verified by a checksum the ECU computes. About a third "
              u"quicker.",
    },
    "ui.backup_note": {
        "ru": u"Полный бэкап перед записью снимается в обоих режимах, и без него запись не "
              u"начнётся.",
        "en": u"A full backup is taken before writing in both modes, and a write that "
              u"cannot get one does not start.",
    },
    "ui.resume_review": {
        "ru": "Для этой попытки выбрано продолжение. Совпадающие секторы будут пропущены.",
        "en": "Resume selected for this attempt. Matching sectors will be skipped.",
    },
    "ui.resume_check": {
        "ru": u"Продолжить прерванную запись — читать каждый сектор и пропускать уже "
              u"правильные",
        "en": u"Resume an interrupted write — read every sector and skip the ones already "
              u"correct",
    },
    "ui.read_btn": {"ru": u"Прочитать образ из ЭБУ", "en": u"Read image from the ECU"},
    "ui.write_btn": {"ru": u"Записать образ в ЭБУ", "en": u"Write image to the ECU"},
    "ui.help_btn": {"ru": u"Справка", "en": u"Help"},
    "ui.log": {"ru": u"Журнал:", "en": u"Log:"},
    "ui.copy": {"ru": u"Копировать", "en": u"Copy"},
    "ui.save_as": {"ru": u"Сохранить в файл…", "en": u"Save to file…"},
    "ui.clear": {"ru": u"Очистить", "en": u"Clear"},
    "menu.select_all": {"ru": u"Выделить всё", "en": u"Select all"},
    "menu.advanced": {"ru": u"Дополнительно", "en": u"Advanced"},
    "menu.force_ecu": {
        "ru": u"ОПАСНО: писать в блок, который не опознан",
        "en": u"DANGER: write to an ECU that is not recognised",
    },
    "dlg.force_title": {"ru": u"Отключить проверку блока?", "en": u"Turn the ECU check off?"},
    "dlg.force_body": {
        "ru": u"Перед записью программа спрашивает у кристалла, что он такое, и отказывается "
              u"писать, если это не тот процессор, под который собраны загружаемые в ЭБУ "
              u"куски кода.\n\n"
              u"Проверка нужна не от того, что вы выбрали не тот файл. Она нужна от другого: "
              u"в этом же семействе есть процессоры, которые отвечают на то же рукопожатие, "
              u"честно сообщают те же 832 КБ и имеют ДРУГУЮ карту памяти. Глазами это не "
              u"отличить. Код, залитый в такой блок, выполнится по чужим адресам.\n\n"
              u"Отключать её осмысленно, если вы точно знаете, что ваш блок совместим — "
              u"например по списку в документации. Всё остальное вы берёте на себя.\n\n"
              u"Отключить до закрытия программы?",
        "en": u"Before writing, the program asks the silicon what it is and refuses if it "
              u"is not the processor the code uploaded into the ECU was built for.\n\n"
              u"That check is not there because you might have picked the wrong file. It is "
              u"there because this family contains processors that answer the same "
              u"handshake, honestly report the same 832 KB, and have a DIFFERENT memory "
              u"map. You cannot tell them apart by looking. Code uploaded into one of those "
              u"would execute against the wrong addresses.\n\n"
              u"Turning it off makes sense if you know your ECU is compatible — from the "
              u"list in the documentation, say. Everything beyond that is on you.\n\n"
              u"Turn it off until the program is closed?",
    },
    "st.force_on": {
        "ru": u"Проверка блока ОТКЛЮЧЕНА. Запись пойдёт в любой ЭБУ, который ответит. "
              u"Действует до закрытия программы.\n",
        "en": u"The ECU check is OFF. A write will go into any ECU that answers. This lasts "
              u"until the program is closed.\n",
    },
    "st.force_off": {
        "ru": u"Проверка блока снова включена.\n",
        "en": u"The ECU check is on again.\n",
    },
    "ui.text_files": {"ru": u"Текст", "en": u"Text"},
    "ui.image_files": {"ru": u"Образ прошивки", "en": u"Firmware image"},
    "ui.all_files": {"ru": u"Все файлы", "en": u"All files"},

    # --- status line ------------------------------------------------------
    "st.ready": {
        "ru": u"Готов. Подключите адаптер и выберите файл.",
        "en": u"Ready. Connect the adapter and choose a file.",
    },
    "st.files_here": {
        "ru": u"Файлы программы (журнал, настройки, бэкапы) — рядом с ней: %s\n",
        "en": u"The program's files (log, settings, backups) live beside it: %s\n",
    },
    "st.files_elsewhere": {
        "ru": u"Рядом с программой писать нельзя, файлы идут в %s\n",
        "en": u"Cannot write beside the program, so its files go to %s\n",
    },
    "st.copied": {
        "ru": u"Журнал скопирован в буфер обмена.",
        "en": u"Log copied to the clipboard.",
    },
    "st.saved": {"ru": u"Журнал сохранён: %s", "en": u"Log saved: %s"},
    "st.pick_port": {"ru": u"Выберите порт адаптера в списке слева.",
                     "en": u"Select the adapter port in the list on the left."},
    "st.no_adapter": {
        "ru": u"Адаптер не найден. Подключите кабель и нажмите «Обновить».",
        "en": u"No adapter found. Connect the cable and press Refresh.",
    },
    "st.reading": {"ru": u"Чтение образа из ЭБУ", "en": u"Reading the image from the ECU"},
    "st.writing": {"ru": u"Запись образа в ЭБУ", "en": u"Writing the image to the ECU"},
    "st.backup_at": {"ru": u"→ бэкап: %s\n", "en": u"→ backup: %s\n"},
    "st.unwritable": {
        "ru": u"→ 0x%06X: не записывается (не флеш)",
        "en": u"→ 0x%06X: cannot be written (not flash)",
    },
    "st.unwritable_bad": {
        "ru": u" И ОБРАЗ ХОЧЕТ ДРУГОГО",
        "en": u" AND THE IMAGE WANTS DIFFERENT BYTES",
    },
    "st.protection_installed": {
        "ru": u"→ на этом ЭБУ установлена защита флеша от записи",
        "en": u"→ this ECU has flash write protection installed",
    },
    # --flash never writes the boot sector.  If the image carries a different one the ECU
    # ends up running that image's application under its own existing loader, which is a
    # thing to be told during the run rather than to work out afterwards.
    # The tool has bounded what it can do and is going ahead anyway.  That belongs in the
    # window, not only in the log: it changes what the user should expect to see.  The two
    # rate-decision problems (rate_unconfirmed, rate_unverified) deliberately stay in the
    # log -- they are transport-internal, they can fire several times in a run, and the
    # user's decision does not change because of them.
    "st.stopping": {
        "ru": u"Останавливаем запись на границе сектора…",
        "en": u"Stopping the write at a sector boundary…",
    },
    "st.link_below_target": {
        "ru": u"→ связь хуже, чем нужно для записи страниц: идём на самой медленной "
              u"скорости, повторы ожидаемы",
        "en": u"→ the link is below what page programming wants: running at the slowest "
              u"rate, expect resends",
    },
    # The ROM checksum verdict.  Reported, never enforced: openm74 writes the bytes it is
    # given.  What a mismatch means depends on the image's own P0601 monitor mask.
    "st.rom_ok": {
        "ru": u"→ контрольная сумма ПЗУ (%s): сходится",
        "en": u"→ ROM checksum (%s): OK",
    },
    "st.rom_mismatch": {
        "ru": u"→ контрольная сумма ПЗУ (%s) НЕ СХОДИТСЯ: ",
        "en": u"→ ROM checksum (%s) DOES NOT MATCH: ",
    },
    # Hedged on purpose: P0601 was observed once, on one car, and "masked off" is read from
    # the disassembly, not from a run.
    "st.rom_p0601_on": {
        "ru": u"монитор P0601 в образе включён, вероятен P0601 (на стендовой машине — через "
              u"~3 мин, наблюдалось один раз). Если это не задумано, пересчитайте сумму в "
              u"редакторе калибровок",
        "en": u"the P0601 monitor is enabled in this image, so P0601 is likely (on the bench "
              u"car ~3 min after start, observed once). If that is not intended, recompute "
              u"it in your calibration editor",
    },
    "st.rom_p0601_off": {
        "ru": u"монитор P0601 в образе выключен — по коду блок не должен об этом сообщать "
              u"(вывод из дизассемблера, на железе не проверялось)",
        "en": u"the P0601 monitor is masked off in this image — by its code the ECU should "
              u"not report it (read from disassembly, not observed on hardware)",
    },
    "st.rom_result": {
        "ru": u"ЭБУ после этой записи",
        "en": u"the ECU after this write",
    },
    "st.rom_p0601_unknown": {
        "ru": u"включён ли в образе монитор P0601, определить не удалось",
        "en": u"whether this image reports P0601 could not be determined",
    },
    "st.rom_unchecked": {
        "ru": u"→ контрольная сумма ПЗУ (%s) не проверена — подробности в журнале",
        "en": u"→ ROM checksum (%s) not checked — details in the log",
    },
    "st.boot_differs": {
        "ru": u"→ загрузочный сектор образа отличается (%d байт) и НЕ записывается",
        "en": u"→ the image's boot sector differs (%d bytes) and is NOT being written",
    },

    # --- progress rendered from engine events -----------------------------
    "op.read": {"ru": u"Чтение", "en": u"Reading"},
    "op.backup": {"ru": u"Снятие бэкапа", "en": u"Backing up"},
    "op.verify": {"ru": u"Итоговая сверка", "en": u"Final verify"},
    "op.write": {"ru": u"Запись", "en": u"Writing"},
    "pr.sectors": {
        "ru": u"%s: сектор %d из %d%s%s",
        "en": u"%s: sector %d of %d%s%s",
    },
    "pr.bytes": {
        "ru": u"%s: %d%% (%d из %d КБ)%s",
        "en": u"%s: %d%% (%d of %d KB)%s",
    },
    "pr.retries": {"ru": u", повторов %d", "en": u", %d retries"},
    "pr.eta": {"ru": u", осталось %d:%02d", "en": u", %d:%02d left"},

    # --- coarse stages ----------------------------------------------------
    "sg.handshake": {
        "ru": u"ЭБУ ответил, загрузчик активен.",
        "en": u"The ECU answered; the loader is live.",
    },
    "sg.handoff": {
        "ru": u"Программа-агент передана в ЭБУ.",
        "en": u"The agent program has been delivered to the ECU.",
    },
    "sg.calibrated": {
        "ru": u"Стенд измерен, скорость и число повторов подобраны.",
        "en": u"The bench has been measured; speed and retry count chosen.",
    },
    "sg.backup": {
        "ru": u"Снимаю полный бэкап до первой стёртой ячейки…",
        "en": u"Taking a full backup before a single byte is erased…",
    },
    "sg.backup_saved": {"ru": u"Бэкап сохранён.", "en": u"Backup saved."},
    "sg.writing": {"ru": u"Записываю…", "en": u"Writing…"},
    "sg.verifying": {"ru": u"Сверяю записанное…", "en": u"Verifying what was written…"},
    "sg.power_cycled": {
        "ru": u"Питание ЭБУ передёрнуто автоматически.",
        "en": u"The ECU's power was cycled automatically.",
    },

    # --- verdicts ---------------------------------------------------------
    "vd.handshake": {
        "ru": u"Блок не ответил. Чаще всего +12 на A4/B2 подано ПОСЛЕ питания, а надо ДО. "
              u"Передёрните питание и попробуйте снова.",
        "en": u"The ECU did not answer. Most often +12 V reached A4/B2 AFTER main power "
              u"instead of before. Cycle the power and try again.",
    },
    "vd.link": {
        "ru": u"Связь оборвалась. Проверьте соединение и посмотрите в журнале, "
              u"на каком этапе это произошло.",
        "en": u"The link was lost. Check the connection and see the log for the last stage.",
    },
    "vd.read": {
        "ru": u"Чтение не завершено: поток встал, образ неполный. Передёрните питание и "
              u"повторите.",
        "en": u"The read did not finish: the stream stalled and the image is incomplete. "
              u"Cycle the power and repeat.",
    },
    "vd.output_is_reference": {
        "ru": u"Для сохранения выбран эталонный файл. Выберите другой путь для дампа.",
        "en": u"The selected output is the reference file. Choose another path for the dump.",
    },
    "vd.stopped_untouched": {
        "ru": u"Остановлено по запросу. Память ЭБУ осталась без изменений.",
        "en": u"Stopped by request. ECU flash is unchanged.",
    },
    "vd.stopped_partial": {
        "ru": u"Запись остановлена между секторами. Записанные секторы проверены.",
        "en": u"Write stopped between sectors. The sectors written were verified.",
    },
    "vd.output_error": {
        "ru": u"Не удалось сохранить файл. Подробности в журнале.",
        "en": u"Could not save the file. See the log for details.",
    },
    "vd.generic": {
        "ru": u"Защита сработала, работа остановлена. Смотрите журнал.",
        "en": u"A safety check stopped the run. See the log.",
    },

    # --- dialogs ----------------------------------------------------------
    "dl.no_adapter": {"ru": u"Адаптер не выбран.", "en": u"No adapter selected."},
    "dl.pick_image": {
        "ru": u"Выберите файл образа для записи.",
        "en": u"Choose an image file to write.",
    },
    "dl.wrong_size": {
        "ru": u"Файл должен быть ровно %d байт (832 КБ).\nВыбранный файл: %d байт.",
        "en": u"The file must be exactly %d bytes (832 KB).\nThe chosen file is %d bytes.",
    },
    "dl.power_title": {"ru": u"Передёрните питание ЭБУ", "en": u"Cycle the ECU's power"},
    "dl.power_body": {
        "ru": u"Снимите +12 с X2:H1/H2 и подайте снова.\n\nУбедитесь, что +12 на X1:A4 и "
              u"X1:B2 подано ДО основного питания.\n\nЗатем нажмите OK — программа сразу "
              u"начнёт работу.",
        "en": u"Remove +12 V from X2:H1/H2 and apply it again.\n\nMake sure +12 V reaches "
              u"X1:A4 and X1:B2 BEFORE main power.\n\nThen press OK — the program starts "
              u"immediately.",
    },
    "dl.quit_title": {"ru": u"Остановить запись?", "en": u"Stop the write?"},
    "dl.quit_body": {
        "ru": u"Программа завершит текущий сектор, закроет адаптер и затем окно. "
              u"Образ может остаться записанным частично. Сохраните исходную резервную копию.\n\n"
              u"Не отключайте питание и кабель, пока окно не закроется. Продолжить?",
        "en": u"The current sector will finish before the adapter and window close. "
              u"The image may remain partly written. Keep the original backup.\n\n"
              u"Keep power and the cable connected until the window closes. Continue?",
    },
    "dl.quit_read_title": {"ru": u"Закрыть после чтения?", "en": u"Close after reading?"},
    "dl.quit_read_body": {
        "ru": u"Окно закроется после завершения чтения и закрытия адаптера. "
              u"До этого не отключайте питание и кабель. Продолжить?",
        "en": u"The window will close after the read finishes and the adapter closes. "
              u"Keep power and the cable connected until then. Continue?",
    },
    "st.waiting_read": {
        "ru": u"Дожидаемся завершения чтения и закрытия адаптера…",
        "en": u"Waiting for the read to finish and the adapter to close…",
    },
    "ui.blocking": {"ru": "Запуск заблокирован", "en": "Start blocked"},
    "ui.warnings": {"ru": "Предупреждения", "en": "Warnings"},
    "ui.read_target_blocked": {"ru": "Нельзя заменить выбранный файл дампа: %s",
                               "en": "Cannot replace the selected dump file: %s"},
    "ui.storage_denied": {
        "ru": "Невозможно сохранить файл в папке %s (%s).",
        "en": "Cannot save a file in %s (%s).",
    },
    "ui.storage_low": {
        "ru": "В папке %s свободно %d Б, требуется как минимум %d Б.",
        "en": "The folder %s has %d B free. At least %d B is required.",
    },
    "ui.backup_free": {"ru": "Свободно для резервной копии: %d Б.",
                       "en": "Free space for the backup: %d B."},
    "ui.settings_changed": {"ru": "Настройки операции изменились. Проверьте задание повторно.",
                            "en": "Job settings changed. Review the job again."},
    "ui.override_warning": {"ru": "Включено разрешение записи в неопознанный ЭБУ.",
                            "en": "The override for an unidentified ECU is enabled."},
    "dl.confirm_title": {"ru": u"Подтверждение записи", "en": u"Confirm the write"},
    "dl.confirm_body": {
        "ru": u"Будет перезаписана прошивка ЭБУ.\n\nФайл: %s\nПорт: %s\nРежим: %s\n\n"
              u"Запись начнётся после сохранения полной резервной копии текущей прошивки. "
              u"Загрузочный сектор не затрагивается.\n\nБэкап будет сохранён в:\n%s\n\n"
              u"Займёт %s. Не отключайте питание и кабель.",
        "en": u"The ECU's firmware will be overwritten.\n\nFile: %s\nPort: %s\nMode: %s\n\n"
              u"Writing starts only after the program saves a full backup of the current firmware. "
              u"The boot sector is left untouched.\n\nThe backup will be saved to:\n%s\n\n"
              u"This takes %s. Do not disconnect power or the cable.",
    },
    "dl.mode_fast": {
        "ru": u"быстро — сверка по контрольной сумме",
        "en": u"fast — verified by checksum",
    },
    "dl.mode_reliable": {
        "ru": u"надёжно — полная побайтная сверка",
        "en": u"reliable — full byte-for-byte verify",
    },
    "dl.write_time_fast": {"ru": u"около восьми минут", "en": u"about eight minutes"},
    "dl.write_time_reliable": {"ru": u"около тринадцати минут", "en": u"about thirteen minutes"},
    "dl.error": {"ru": u"ОШИБКА: %s\n", "en": u"ERROR: %s\n"},

    # --- the WHY table: raw failures translated into the action that fixes them
    "why.write_timeout": {
        "ru": u"Адаптер не отвечает. Выньте и вставьте его USB-кабель — драйвер иногда "
              u"зависает намертво.",
        "en": u"The adapter is not responding. Unplug and replug its USB cable — the driver "
              u"sometimes hangs solid.",
    },
    "why.adapter_wedged": {
        "ru": u"Адаптер завис: он виден системе, но драйвер не принимает никаких настроек. "
              u"Попробуйте другой порт USB, затем перезагрузку компьютера, затем этот же "
              u"адаптер на другой машине. Переподключение кабеля само по себе не помогает, "
              u"а передёргивание питания ЭБУ тут ни при чём.",
        "en": u"The adapter is wedged: the system still sees it, but its driver will not "
              u"accept any settings. Try a different USB port, then rebooting this machine, "
              u"then the same adapter on another computer. Replugging alone does not clear "
              u"it, and power-cycling the ECU has nothing to do with it.",
    },
    "why.no_permission": {
        "ru": u"Система не дала доступ к порту. На Linux это почти всегда группа: "
              u"sudo usermod -aG dialout $USER, затем перезайти в систему.",
        "en": u"The system refused access to the port. On Linux this is almost always "
              u"group membership: sudo usermod -aG dialout $USER, then log out and back in.",
    },
    "why.port_busy": {
        "ru": u"Порт занят другой программой или адаптер отключён.",
        "en": u"The port is held by another program, or the adapter is unplugged.",
    },
    "why.access_denied": {
        "ru": u"Порт занят другой программой. Закройте её.",
        "en": u"The port is held by another program. Close it.",
    },
    "why.no_ack": {
        "ru": u"Блок не ответил. Чаще всего +12 на A4/B2 подано ПОСЛЕ питания, а надо ДО. "
              u"Передёрните питание и попробуйте снова.",
        "en": u"The ECU did not answer. Most often +12 V reached A4/B2 AFTER main power "
              u"instead of before. Cycle the power and try again.",
    },
    "why.backup_failed": {
        "ru": u"Не удалось снять бэкап, поэтому запись не начата. Проверьте связь и "
              u"повторите.",
        "en": u"The backup could not be taken, so the write never started. Check the link "
              u"and repeat.",
    },
    "why.verify_failed": {
        "ru": u"Сверка выявила несовпадение. Работа остановлена. Адрес и подробности — в журнале.",
        "en": u"Verification mismatch. The run stopped. See the log for the address and details.",
    },
    "why.link_lost": {
        "ru": u"Связь оборвалась. Проверьте соединение и посмотрите в журнале, "
              u"на каком этапе это произошло.",
        "en": u"The link was lost. Check the connection and see the log for the last stage.",
    },

    # --- the drawings -----------------------------------------------------
    "dg.connectors_title": {
        "ru": u"Колодки ЭБУ, вид со стороны разъёмов",
        "en": u"The ECU's connectors, seen from the plug side",
    },
    "dg.connectors_warn": {
        "ru": u"Колодки зеркальны: у X1 буквы идут справа налево, у X2 слева направо. "
              u"Сверяйтесь с маркировкой на самой колодке.",
        "en": u"The two housings are mirrored: X1's letters run right to left, X2's left to "
              u"right. Check against the markings on the connector itself.",
    },
    "dg.x1_sub": {"ru": u"сигнальная, большая", "en": u"signal, the large one"},
    "dg.x2_sub": {"ru": u"силовая, малая", "en": u"power, the small one"},
    "dg.pinout_title": {
        "ru": u"Куда подключаться на самом ЭБУ",
        "en": u"Where to connect on the ECU itself",
    },
    "dg.pinout_warn": {
        "ru": u"У блока ДВЕ колодки, и координаты пинов на них повторяются. "
              u"X1 — сигнальная (большая), X2 — силовая (малая).",
        "en": u"The ECU has TWO connectors and the pin coordinates repeat on both. "
              u"X1 is signal (large), X2 is power (small).",
    },
    "dg.col_circuit": {"ru": u"Цепь", "en": u"Circuit"},
    "dg.col_pins": {"ru": u"Колодка и пины", "en": u"Connector and pins"},
    "dg.col_note": {"ru": u"Примечание", "en": u"Note"},

    "pin.pwr_k30": {"ru": u"+12 постоянное (K30)", "en": u"+12 V permanent (K30)"},
    "pin.pwr_k15": {"ru": u"+12 зажигание (K15)", "en": u"+12 V ignition (K15)"},
    "pin.gnd": {"ru": u"Масса (GND)", "en": u"Ground (GND)"},
    "pin.gnd_short": {"ru": u"Масса", "en": u"Ground"},
    "pin.ena": {"ru": u"Разрешение программирования", "en": u"Programming enable"},
    "pin.sig": {"ru": u"K-line (обмен)", "en": u"K-line (the link)"},
    "pin.sig_long": {"ru": u"K-line, обмен с адаптером", "en": u"K-line, to the adapter"},
    "pin.can": {"ru": u"CAN-H / CAN-L", "en": u"CAN-H / CAN-L"},

    "note.main_power": {"ru": u"основное питание", "en": u"main supply"},
    "note.j1": {"ru": u"J1 не нужен, проверено", "en": u"J1 is not needed, verified"},
    "note.not_g1": {
        "ru": u"не G1; брать с блока питания",
        "en": u"not G1; take it from the supply",
    },
    "note.before_power": {"ru": u"подать ДО питания", "en": u"apply BEFORE power"},
    "note.obd7": {"ru": u"на пин 7 разъёма OBD", "en": u"to pin 7 of the OBD connector"},
    "note.can_unused": {
        "ru": u"для прошивки не нужны",
        "en": u"not used for flashing",
    },
    # Pin coordinates are identifiers, not prose, and stay identical in both languages --
    # they are catalogued anyway so the legend has one uniform kind of entry rather than a
    # rule about which column is translatable.
    "lg.pwr_k30": {"ru": u"X2: H1, H2", "en": u"X2: H1, H2"},
    "lg.pwr_k15": {"ru": u"X2: F2", "en": u"X2: F2"},
    "lg.not_g1": {"ru": u"X2: G2, G3, G4   (не G1)", "en": u"X2: G2, G3, G4   (not G1)"},
    "lg.ena": {
        "ru": u"X1: A4 и B2   — подать ДО питания",
        "en": u"X1: A4 and B2   — apply BEFORE power",
    },
    "lg.sig": {"ru": u"X1: G3   → пин 7 OBD", "en": u"X1: G3   → OBD pin 7"},
}


# ---------------------------------------------------------------------------
# Help tabs.  Kept apart from the catalogue above because they are pages rather than
# strings: each is reviewed and translated as a whole, and mixing them into the table would
# bury every short label in the file.
HELP = [
    ("help.what", {
        "ru": u"""
%s

Программа читает и записывает внутреннюю флеш-память этого ЭБУ через K-line, на
столе. Образ — обычный файл .bin ровно 832 КБ (851 968 байт).

Содержимое образа программа не разбирает и не меняет: она работает с ним как с
набором байт. Никаких калибровок, карт и правок — только «снять целиком» и
«залить целиком».

ЧЕГО ОНА НЕ ДЕЛАЕТ

  • не трогает загрузочный сектор (0xC00000-0xC02000) — он защищён и не нужен
  • не работает с внешней микросхемой EEPROM 95160: это отдельный чип, он
    снимается программатором с прищепкой, а не через этот разъём
  • не подходит для ЭБУ других семейств — только M74 с CAN
  • не выходит в сеть: ни телеметрии, ни проверки обновлений

ПОЧЕМУ ЭТО ВООБЩЕ ВОЗМОЖНО

Внутри процессора есть загрузчик, зашитый в ПЗУ на заводе. Он не зависит от
того, что записано во флеш, и позволяет загрузить в оперативную память свой
код. Поэтому даже полностью стёртый блок поднимается этой же программой —
неудачная запись не приговор.
""",
        "en": u"""
%s

This program reads and writes the ECU's internal flash over K-line, on a bench.
An image is an ordinary .bin file of exactly 832 KB (851,968 bytes).

It does not parse or alter the contents: it treats an image as a run of bytes.
No calibrations, no maps, no edits — only "take the whole thing off" and "put
the whole thing back".

WHAT IT DOES NOT DO

  • it leaves the boot sector alone (0xC00000-0xC02000) — protected, and not needed
  • it does not touch the external 95160 EEPROM: that is a separate chip and wants
    a clip-on programmer, not this connector
  • it does not fit other ECU families — M74 with CAN only
  • it never touches the network: no telemetry, no update checks

WHY THIS IS POSSIBLE AT ALL

The microcontroller carries a loader burned into ROM at the factory. It does not
depend on what is in flash and it accepts code into RAM. That is why even a fully
erased ECU comes back through this same program — a bad write is not a verdict.
"""}),

    ("help.wiring", {
        "ru": u"""
СО СТОРОНЫ АДАПТЕРА

  пин 7      — K-line, идёт на X1:G3
  пин 4 и 5  — масса, общая с блоком
  пин 16     — +12. Без него передатчик адаптера молчит, и связи не будет

ПОРЯДОК ПОДКЛЮЧЕНИЯ

  1. всё смонтировать при снятом питании
  2. подать +12 на A4 и B2   (разрешение программирования)
  3. только теперь подать основное питание на H1/H2
  4. подать зажигание на F2
  5. запускать операцию в программе

Если A4/B2 поданы, блок молчит по CAN и не заводится — это нормально и
означает, что он сидит в загрузчике и ждёт нас.

ПИТАНИЕ И ПРОВОДА

Массу и питание берите ближе к блоку и напрямую с источника: через адаптер
бывает просадка. Провод K-line — коротким, длинный собирает помехи.
""",
        "en": u"""
ON THE ADAPTER SIDE

  pin 7      — K-line, goes to X1:G3
  pins 4, 5  — ground, common with the ECU
  pin 16     — +12 V. Without it the adapter's transmitter is mute and nothing happens

ORDER OF CONNECTION

  1. assemble everything with the power off
  2. apply +12 V to A4 and B2   (programming enable)
  3. only now apply main power to H1/H2
  4. apply ignition to F2
  5. start the operation in the program

With A4/B2 applied the ECU stays silent on CAN and does not run. That is correct:
it means the unit is sitting in the loader, waiting for us.

POWER AND WIRING

Take ground and power close to the ECU and straight from the supply — routing
through the adapter can sag. Keep the K-line wire short; a long one collects noise.
"""}),

    ("help.order", {
        "ru": u"""
ЧТЕНИЕ

  1. выбрать адаптер, нажать «Прочитать образ из ЭБУ», указать куда сохранить
  2. по подсказке передёрнуть питание блока
  3. подождать около двенадцати минут — программа сохранит файл и посчитает контрольную
     сумму

ЗАПИСЬ

  1. выбрать файл образа (ровно 832 КБ), нажать «Записать образ в ЭБУ»
  2. подтвердить, по подсказке передёрнуть питание
  3. программа сначала снимет полный бэкап текущей прошивки, затем запишет
     новую и проверит каждый сектор. Около тринадцати минут в режиме
     «надёжно», около восьми в режиме «быстро»

ПОЧЕМУ ПРОСИТ ПЕРЕДЁРНУТЬ ПИТАНИЕ

Заводской загрузчик запускается только при настоящем сбросе по питанию и
подстраивается под скорость обмена по первому же байту — ровно один раз за
сброс. Второй попытки в той же сессии не бывает, поэтому каждая операция
начинается со снятия и возврата +12 на X2:H1/H2.

Это свойство процессора, а не недоработка программы, и это проверено: сброс
по сторожевому таймеру загрузчик не поднимает — управление уходит в резидентный
загрузчик во флеше, который по K-line молчит.

СКОЛЬКО ЗАНИМАЕТ ВРЕМЯ И ПОЧЕМУ

Большую часть времени занимает не обмен и не стирание сектора (оно длится
20 миллисекунд), а программирование страниц. Оно зависит от скорости связи,
и программа выбирает её сама. На исправном стенде полная заливка вместе с
бэкапом идёт около восьми минут в режиме «быстро» и около тринадцати в
режиме «надёжно» — разница в том, насколько строго проверяется записанное.
""",
        "en": u"""
READING

  1. pick the adapter, press "Read image from the ECU", choose where to save it
  2. cycle the ECU's power when prompted
  3. wait about twelve minutes — the program saves the file and reports its checksum

WRITING

  1. choose an image file (exactly 832 KB), press "Write image to the ECU"
  2. confirm, and cycle the power when prompted
  3. the program first takes a full backup of the current firmware, then writes the
     new one and verifies every sector. About thirteen minutes in reliable mode,
     about eight in fast

WHY IT ASKS FOR A POWER CYCLE

The factory loader starts only on a true power-on reset, and it measures the line
speed from the very first byte — exactly once per reset. There is no second attempt
in the same session, so every operation begins by removing and restoring +12 V on
X2:H1/H2.

That is a property of the microcontroller rather than a shortcoming here, and it has
been measured: after a watchdog reset the loader does not answer. Where control goes
instead has not been established — most likely the resident loader in the boot sector,
which does not speak K-line, but the application would look the same from here.

HOW LONG IT TAKES, AND WHY

Most of the time goes on programming pages, not on the link and not on the sector
erase, which takes 20 milliseconds. Programming does scale with the line speed, and
the program picks that speed itself. On a healthy bench a whole image, backup
included, runs about eight minutes in fast mode and about thirteen in reliable — the
difference is how hard the written data is checked.
"""}),

    ("help.safety", {
        "ru": u"""
ЧТО СДЕЛАНО, ЧТОБЫ НЕ ИСПОРТИТЬ БЛОК

  Бэкап до записи
      Перед первой же стёртой ячейкой снимается полная копия текущей прошивки.
      Не удалось её прочитать — запись не начнётся вообще. Файл кладётся рядом
      с программой — в ту папку, что названа в первой строке журнала. В имени
      дата и время.

  Проверка каждого сектора
      Записанный сектор тут же читается обратно и сверяется побайтно. Не сошлось
      — работа останавливается сразу, а не в конце.

  Полная сверка в конце (режим «надёжно»)
      Весь образ вычитывается ещё раз и сравнивается с файлом. В режиме
      «быстро» этого шага нет — там сверка идёт посекторно, по контрольной
      сумме.

  Контроль целостности посылок
      Каждая посылка защищена 16-битной контрольной суммой, помехи ловятся,
      посылка повторяется. Испорченная посылка до флеша не доходит — а если бы
      одна на 65536 всё же прошла, её поймает посекторная сверка.

  Подстройка под ваш стенд
      Программа сама измеряет качество связи и подбирает скорость и число
      повторов. Настраивать ничего не нужно.

ЕСЛИ ЗАПИСЬ ВСЁ-ТАКИ ПРЕРВАЛАСЬ

Сначала проверьте итог операции. Если стирание уже началось, состояние
прошивки может быть неопределённым. Сохраните исходную резервную копию.

Перед новой попыткой проверьте, что выбраны тот же ЭБУ и тот же файл.
Откройте «История…», выберите нужную карточку и проверьте исходную копию.
«Подготовить продолжение» только заполняет форму. Перед запуском подтвердите,
что на стенде тот же блок. Программа заново сверяет секторы и пропускает
совпадающие. Выбор действует на одну попытку. Следующая копия может содержать
частично записанный образ.
""",
        "en": u"""
WHAT IS IN PLACE SO THE ECU DOES NOT GET RUINED

  A backup before writing
      A full copy of the current firmware is taken before a single cell is erased.
      If it cannot be read, the write does not start at all. The file lands beside the
      program — in the folder named on the log's first line — with the date and
      time in its name.

  Every sector verified
      A written sector is read straight back and compared byte for byte. On a
      mismatch the run stops there and then, not at the end.

  A full verify at the end (reliable mode)
      The whole image is read out once more and compared against the file. Fast
      mode does not do this step: it verifies sector by sector, by checksum.

  Integrity on every transfer
      Every frame carries a 16-bit checksum, noise is caught, the frame is resent.
      A corrupted frame does not reach flash — and if one in 65536 slipped past,
      the per-sector verify catches it.

  It tunes itself to your bench
      The program measures link quality and picks the speed and the retry count.
      There is nothing to configure.

IF THE WRITE WAS INTERRUPTED ANYWAY

Check the job outcome first. If erase had started, the state of the firmware
may be uncertain. Keep the original backup.

Before starting another attempt, check that the ECU and the file are the same.
Open "Job history…", select the record and check the original backup.
"Prepare to resume" fills in the form. Confirm the same physical ECU before
starting. The program reads the sectors again and skips those that match.
This selection is for one attempt. A new backup may contain a partly written image.
"""}),

    ("help.trouble", {
        "ru": u"""
«Адаптер не найден»
    Проверьте кабель и драйвер адаптера. Кнопка «Обновить» перечитывает список.

«Блок не ответил» — и так несколько раз подряд
    Самая частая причина: +12 на A4/B2 подано ПОСЛЕ основного питания, а надо
    до. Снимите всё, подайте A4/B2, затем питание.
    Вторая по частоте: плохой контакт в колодке — прижмите разъём.
    Третья: на адаптере нет +12 на пине 16.

Программа замерла, полоса прогресса стоит, ничего не происходит
    Известная беда USB-адаптеров: драйвер иногда зависает намертво, и его не
    снять даже диспетчером задач. Выньте и вставьте USB-кабель адаптера —
    программа оживёт. Данные в блоке при этом не портятся.

«Порт занят» или порт не открывается
    Порт держит другая программа — диагностический сканер, монитор порта,
    предыдущая копия этой программы. Закройте её.

Очень много сообщений о повторах в журнале
    Сами по себе повторы — норма: помехи ловятся и посылки повторяются. Но если
    их сотни, укоротите провод K-line, возьмите массу ближе к блоку, проверьте
    +12 на пине 16 адаптера и уберите провод подальше от силовых кабелей.

Запись остановилась с сообщением о несовпадении
    Откройте журнал и проверьте адрес несовпадения. Сохраните исходную
    резервную копию. Перед повторной попыткой проверьте ЭБУ и файл. Если хотите
    пропускать уже совпадающие секторы, выберите «Продолжить прерванную запись».

Ничего из перечисленного не помогло
    Сохраните текст из журнала целиком: в нём есть всё для разбора — какая
    скорость выбрана, сколько было повторов и на чём именно всё встало.
""",
        "en": u"""
"No adapter found"
    Check the cable and the adapter's driver. The Refresh button re-reads the list.

"The ECU did not answer" — several times running
    The most common cause: +12 V reached A4/B2 AFTER main power instead of before.
    Take everything down, apply A4/B2, then power.
    Second most common: a poor contact in the housing — press the connector home.
    Third: no +12 V on pin 16 of the adapter.

The program is frozen, the progress bar is stuck, nothing happens
    A known USB-adapter problem: the driver sometimes hangs so hard that even the
    task manager cannot end it. Unplug and replug the adapter's USB cable and the
    program comes back. Nothing in the ECU is harmed by this.

"Port busy", or the port will not open
    Another program is holding it — a diagnostic scanner, a port monitor, an earlier
    copy of this program. Close it.

A great many retry messages in the log
    Retries are normal in themselves: noise is caught and frames are resent. But if
    there are hundreds, shorten the K-line wire, take ground closer to the ECU, check
    +12 V on pin 16 of the adapter, and move the wire away from power cables.

The write stopped with a mismatch message
    Find the mismatch address in the log and keep the original backup. Before a
    new attempt, check the ECU and image. To skip sectors that already match,
    select "Resume an interrupted write".

None of the above helped
    Save the whole log text: it has everything needed to work this out — which speed
    was chosen, how many retries there were, and exactly where it stopped.
"""}),
]

HELP_TITLES = {
    "help.what": {"ru": u"Что это", "en": u"What this is"},
    "help.wiring": {"ru": u"Подключение", "en": u"Wiring"},
    "help.order": {"ru": u"Порядок работы", "en": u"How to run it"},
    "help.safety": {"ru": u"Защита от порчи", "en": u"Safety net"},
    "help.trouble": {"ru": u"Если не работает", "en": u"If it does not work"},
}


def help_tabs(device):
    """(title, body) for every help tab, in the current language."""
    out = []
    for key, bodies in HELP:
        body = bodies.get(_lang) or bodies[DEFAULT]
        if "%s" in body:
            body = body % device
        out.append((HELP_TITLES[key].get(_lang) or HELP_TITLES[key][DEFAULT], body))
    return out
