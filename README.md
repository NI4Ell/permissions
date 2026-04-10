# Лабораторная работа №2 — Работа с правами доступа

## Описание

Программа умеет:
- **Сериализовать** файл или каталог вместе с его правами доступа в один JSON-файл
- **Десериализовать** обратно на том же или другом компьютере
- Сохраняет: UNIX-права (chmod/chown), ACL, расширенные атрибуты (xattr), системные флаги (macOS)
- Работает на **macOS** и **Linux**
- Поддерживает **файлы и каталоги** (целиком, рекурсивно)
- Имеет **GUI** (graphical user interface на tkinter)

---

## Требования

- Python 3.6+
- tkinter (входит в стандартную поставку Python)
- На macOS: ничего дополнительно не нужно
- На Linux: опционально `acl` и `attr` (`sudo apt install acl attr`)

---

## Запуск

### GUI (рекомендуется для демонстрации)
```bash
python3 save_permissions.py
```

### CLI — Сериализация файла
```bash
python3 save_permissions.py --serialize --input testfile.file --output serialized.json
```

### CLI — Сериализация каталога
```bash
python3 save_permissions.py --serialize --input my_folder/ --output folder_backup.json
```

### CLI — Десериализация
```bash
python3 save_permissions.py --deserialize --input serialized.json --output testfile_restored.file
```

---

## Как проверить (пошагово)

### 1. Создать тестовый файл с нестандартными правами

```bash
# Создаём файл
echo "Hello, permissions!" > testfile.file

# Устанавливаем права: owner=rw, group=r, others=--- (640)
chmod 640 testfile.file

# На macOS — добавим ACL (запрет execute для всех)
chmod +a "everyone deny execute" testfile.file

# Посмотреть текущие права
ls -le testfile.file
```

### 2. Сериализовать
```bash
python3 save_permissions.py --serialize --input testfile.file --output serialized.json
```

### 3. Проверить содержимое JSON
```bash
cat serialized.json
```
Должен быть JSON с полями: `type`, `name`, `content` (base64), `permissions` (unix, acl, xattr, flags).

### 4. Изменить оригинальные права (имитация "другого компьютера")
```bash
chmod 777 testfile.file
# На macOS убрать ACL:
chmod -N testfile.file
```

### 5. Восстановить права
```bash
python3 save_permissions.py --deserialize --input serialized.json --output testfile_restored.file
```

### 6. Проверить восстановленные права
```bash
ls -le testfile_restored.file
# Должно показать chmod 640 и ACL как в оригинале
```

---

### Проверка с каталогом

```bash
# Создаём тестовую структуру
mkdir -p test_dir/subdir
echo "file1" > test_dir/file1.txt
echo "file2" > test_dir/subdir/file2.txt

chmod 750 test_dir/
chmod 640 test_dir/file1.txt
chmod 600 test_dir/subdir/file2.txt

# Сериализуем
python3 save_permissions.py --serialize --input test_dir/ --output dir_backup.json

# Восстанавливаем в другое место
python3 save_permissions.py --deserialize --input dir_backup.json --output test_dir_restored/

# Проверяем
ls -lR test_dir_restored/
```

---

### Проверка через GUI

```bash
python3 save_permissions.py
```

1. Открыть вкладку **"Сериализация"**
2. Выбрать файл или каталог
3. Указать выходной JSON
4. Нажать **"Сериализовать"**
5. Перейти на вкладку **"Десериализация"**
6. Выбрать созданный JSON
7. Указать путь для восстановления
8. Нажать **"Десериализовать"**
9. Вкладка **"Просмотр прав"** — посмотреть права любого файла

---

## Структура JSON

```json
{
  "type": "file",
  "name": "testfile.file",
  "content": "<base64 содержимое файла>",
  "permissions": {
    "os": "macos",
    "path": "testfile.file",
    "unix": {
      "mode_octal": "0o640",
      "uid": 501,
      "gid": 20,
      "owner": "username",
      "group": "staff"
    },
    "acl": "0: everyone deny execute",
    "xattr": {},
    "flags": "-"
  }
}
```

---

## Поддерживаемые ОС

| ОС      | UNIX-права | ACL           | xattr     | Флаги    |
|---------|-----------|---------------|-----------|----------|
| macOS   | ✅        | ✅ (ls/chmod) | ✅ (xattr)| ✅ (chflags) |
| Linux   | ✅        | ✅ (getfacl)  | ✅ (getfattr) | —    |

---

