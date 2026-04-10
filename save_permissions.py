#!/usr/bin/env python3
"""
Лабораторная работа №2 — Работа с правами доступа
Сериализация и восстановление прав доступа к файлам/каталогам.
Поддерживает: macOS, Linux
Использование:
  python3 save_permissions.py --serialize   --input <path> --output <file.json>
  python3 save_permissions.py --deserialize --input <file.json> --output <path>
  python3 save_permissions.py               (запуск GUI)
"""

import argparse
import base64
import json
import os
import platform
import stat
import subprocess
import sys
import zipfile
import io
import tempfile


# ─────────────────────────────────────────────
#  Утилиты
# ─────────────────────────────────────────────

def get_os():
    s = platform.system()
    if s == "Darwin":
        return "macos"
    elif s == "Linux":
        return "linux"
    elif s == "Windows":
        return "windows"
    return s.lower()


def read_file_bytes(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def write_file_bytes(path: str, b64: str):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(base64.b64decode(b64))


# ─────────────────────────────────────────────
#  Получение прав (macOS / Linux)
# ─────────────────────────────────────────────

def get_unix_permissions(path: str) -> dict:
    st = os.stat(path)
    mode = stat.S_IMODE(st.st_mode)
    uid = st.st_uid
    gid = st.st_gid
    try:
        import pwd, grp
        owner = pwd.getpwuid(uid).pw_name
        group = grp.getgrgid(gid).gr_name
    except Exception:
        owner = str(uid)
        group = str(gid)
    return {"mode_octal": oct(mode), "uid": uid, "gid": gid,
            "owner": owner, "group": group}


def get_acl_macos(path: str) -> str:
    """Возвращает ACL строку через ls -le или пустую строку."""
    try:
        result = subprocess.run(
            ["ls", "-led", path], capture_output=True, text=True
        )
        lines = result.stdout.strip().split("\n")
        # ACL строки начинаются с пробела/номера после первой строки
        acl_lines = [l for l in lines[1:] if l.strip()]
        return "\n".join(acl_lines)
    except Exception:
        return ""


def get_acl_linux(path: str) -> str:
    """Возвращает ACL через getfacl."""
    try:
        result = subprocess.run(
            ["getfacl", "--absolute-names", "--skip-base", path],
            capture_output=True, text=True
        )
        return result.stdout.strip()
    except Exception:
        return ""


def get_xattr_macos(path: str) -> dict:
    """Возвращает расширенные атрибуты файла."""
    attrs = {}
    try:
        result = subprocess.run(
            ["xattr", "-l", path], capture_output=True, text=True
        )
        if result.returncode == 0 and result.stdout:
            # Сохраняем как base64 для каждого атрибута
            list_result = subprocess.run(
                ["xattr", path], capture_output=True, text=True
            )
            for attr_name in list_result.stdout.strip().split("\n"):
                attr_name = attr_name.strip()
                if not attr_name:
                    continue
                val = subprocess.run(
                    ["xattr", "-px", attr_name, path],
                    capture_output=True, text=True
                )
                if val.returncode == 0:
                    attrs[attr_name] = val.stdout.strip()
    except Exception:
        pass
    return attrs


def get_xattr_linux(path: str) -> dict:
    attrs = {}
    try:
        result = subprocess.run(
            ["getfattr", "--dump", "--absolute-names", path],
            capture_output=True, text=True
        )
        if result.returncode == 0 and result.stdout:
            for line in result.stdout.split("\n"):
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    attrs[k.strip()] = v.strip().strip('"')
    except Exception:
        pass
    return attrs


def get_flags_macos(path: str) -> str:
    """Системные флаги файла (uchg, schg и т.д.)"""
    try:
        result = subprocess.run(
            ["ls", "-lOd", path], capture_output=True, text=True
        )
        parts = result.stdout.split()
        if len(parts) >= 5:
            return parts[4]  # поле флагов
    except Exception:
        pass
    return ""


def collect_permissions(path: str) -> dict:
    os_type = get_os()
    perms = {"os": os_type, "path": os.path.basename(path)}
    perms["unix"] = get_unix_permissions(path)

    if os_type == "macos":
        perms["acl"] = get_acl_macos(path)
        perms["xattr"] = get_xattr_macos(path)
        perms["flags"] = get_flags_macos(path)
    elif os_type == "linux":
        perms["acl"] = get_acl_linux(path)
        perms["xattr"] = get_xattr_linux(path)

    return perms


# ─────────────────────────────────────────────
#  Применение прав
# ─────────────────────────────────────────────

def apply_unix_permissions(path: str, unix: dict):
    try:
        mode = int(unix["mode_octal"], 8)
        os.chmod(path, mode)
    except Exception as e:
        print(f"  [warn] chmod: {e}")
    try:
        os.lchown(path, unix["uid"], unix["gid"])
    except Exception:
        # Не всегда есть права на смену владельца
        pass


def apply_acl_macos(path: str, acl: str):
    if not acl:
        return
    try:
        # Удаляем старый ACL и добавляем сохранённый через chmod +a
        for line in acl.strip().split("\n"):
            line = line.strip()
            if line and not line.startswith("#"):
                # Строки вида: "0: user:username allow read,write"
                # Убираем номер в начале
                if line[0].isdigit() and ":" in line:
                    line = line.split(":", 1)[1].strip()
                subprocess.run(
                    ["chmod", "+a", line, path],
                    capture_output=True
                )
    except Exception as e:
        print(f"  [warn] acl macos: {e}")


def apply_acl_linux(path: str, acl: str):
    if not acl:
        return
    try:
        proc = subprocess.run(
            ["setfacl", "--restore=-"],
            input=acl, text=True, capture_output=True
        )
        if proc.returncode != 0:
            # Пробуем построчно
            for line in acl.strip().split("\n"):
                if line and not line.startswith("#") and not line.startswith("mask"):
                    subprocess.run(
                        ["setfacl", "-m", line.strip(), path],
                        capture_output=True
                    )
    except Exception as e:
        print(f"  [warn] acl linux: {e}")


def apply_xattr_macos(path: str, xattrs: dict):
    for name, hex_val in xattrs.items():
        try:
            subprocess.run(
                ["xattr", "-wx", name, hex_val, path],
                capture_output=True
            )
        except Exception as e:
            print(f"  [warn] xattr {name}: {e}")


def apply_flags_macos(path: str, flags: str):
    if flags and flags not in ("-", ""):
        try:
            subprocess.run(["chflags", flags, path], capture_output=True)
        except Exception as e:
            print(f"  [warn] chflags: {e}")


def apply_permissions(path: str, perms: dict):
    os_type = get_os()
    if "unix" in perms:
        apply_unix_permissions(path, perms["unix"])
    if os_type == "macos":
        apply_acl_macos(path, perms.get("acl", ""))
        apply_xattr_macos(path, perms.get("xattr", {}))
        apply_flags_macos(path, perms.get("flags", ""))
    elif os_type == "linux":
        apply_acl_linux(path, perms.get("acl", ""))


# ─────────────────────────────────────────────
#  Сериализация / Десериализация ФАЙЛА
# ─────────────────────────────────────────────

def serialize_file(input_path: str, output_path: str):
    print(f"Сериализация файла: {input_path} → {output_path}")
    data = {
        "type": "file",
        "name": os.path.basename(input_path),
        "content": read_file_bytes(input_path),
        "permissions": collect_permissions(input_path),
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print("  ✓ Готово")


def deserialize_file(input_path: str, output_path: str):
    print(f"Десериализация файла: {input_path} → {output_path}")
    with open(input_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("type") != "file":
        raise ValueError("Файл содержит данные каталога, ожидался файл")
    write_file_bytes(output_path, data["content"])
    apply_permissions(output_path, data["permissions"])
    print("  ✓ Готово")


# ─────────────────────────────────────────────
#  Сериализация / Десериализация КАТАЛОГА
# ─────────────────────────────────────────────

def serialize_dir(input_path: str, output_path: str):
    print(f"Сериализация каталога: {input_path} → {output_path}")
    entries = []

    for root, dirs, files in os.walk(input_path):
        # Права на сам каталог
        rel_root = os.path.relpath(root, input_path)
        entries.append({
            "kind": "dir",
            "rel_path": rel_root,
            "permissions": collect_permissions(root),
        })
        for fname in files:
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, input_path)
            entries.append({
                "kind": "file",
                "rel_path": rel,
                "content": read_file_bytes(fpath),
                "permissions": collect_permissions(fpath),
            })

    data = {
        "type": "directory",
        "name": os.path.basename(os.path.abspath(input_path)),
        "entries": entries,
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"  ✓ Сериализовано {len(entries)} элементов")


def deserialize_dir(input_path: str, output_path: str):
    print(f"Десериализация каталога: {input_path} → {output_path}")
    with open(input_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("type") != "directory":
        raise ValueError("Файл содержит данные файла, ожидался каталог")

    # Сначала создаём все каталоги и записываем файлы
    dir_entries = []
    for entry in data["entries"]:
        rel = entry["rel_path"]
        target = os.path.join(output_path, rel) if rel != "." else output_path

        if entry["kind"] == "dir":
            os.makedirs(target, exist_ok=True)
            dir_entries.append((target, entry["permissions"]))
        elif entry["kind"] == "file":
            os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
            write_file_bytes(target, entry["content"])
            apply_permissions(target, entry["permissions"])

    # Права на каталоги применяем в обратном порядке (от вложенных к корню),
    # чтобы права родительского каталога не блокировали запись в дочерние
    for target, perms in reversed(dir_entries):
        apply_permissions(target, perms)

    print(f"  ✓ Восстановлено {len(data['entries'])} элементов")


# ─────────────────────────────────────────────
#  Унифицированный вход
# ─────────────────────────────────────────────

def serialize(input_path: str, output_path: str):
    if os.path.isdir(input_path):
        serialize_dir(input_path, output_path)
    else:
        serialize_file(input_path, output_path)


def deserialize(input_path: str, output_path: str):
    with open(input_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("type") == "directory":
        deserialize_dir(input_path, output_path)
    else:
        deserialize_file(input_path, output_path)


# ─────────────────────────────────────────────
#  GUI
# ─────────────────────────────────────────────

def launch_gui():
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox, scrolledtext
    except ImportError:
        print("tkinter не найден. Используйте CLI режим.")
        sys.exit(1)

    root = tk.Tk()
    root.title("Permissions Tool — Лаб. №2")
    root.resizable(False, False)
    root.configure(bg="#1e1e2e")

    COLORS = {
        "bg":       "#1e1e2e",
        "surface":  "#2a2a3e",
        "accent":   "#7c3aed",
        "accent2":  "#10b981",
        "text":     "#e2e8f0",
        "muted":    "#64748b",
        "border":   "#3f3f5f",
        "danger":   "#ef4444",
        "warning":  "#f59e0b",
        "success":  "#22c55e",
    }

    style = ttk.Style()
    style.theme_use("clam")
    style.configure("TNotebook", background=COLORS["bg"], borderwidth=0)
    style.configure("TNotebook.Tab",
                    background=COLORS["surface"], foreground=COLORS["muted"],
                    padding=[18, 8], font=("SF Pro Text", 12))
    style.map("TNotebook.Tab",
              background=[("selected", COLORS["accent"])],
              foreground=[("selected", "#ffffff")])
    style.configure("TFrame", background=COLORS["bg"])
    style.configure("TSeparator", background=COLORS["border"])

    def mk_label(parent, text, size=12, bold=False, color=None):
        font = ("SF Pro Text", size, "bold" if bold else "normal")
        lbl = tk.Label(parent, text=text, font=font,
                       bg=COLORS["bg"], fg=color or COLORS["text"])
        return lbl

    def mk_entry(parent, width=52):
        e = tk.Entry(parent, width=width, font=("SF Pro Mono", 12),
                     bg=COLORS["surface"], fg=COLORS["text"],
                     insertbackground=COLORS["text"],
                     relief="flat", bd=0,
                     highlightthickness=1,
                     highlightbackground=COLORS["border"],
                     highlightcolor=COLORS["accent"])
        return e

    def mk_button(parent, text, command, color=None):
        c = color or COLORS["accent"]
        btn = tk.Button(parent, text=text, command=command,
                        font=("SF Pro Text", 12, "bold"),
                        bg=c, fg="white", activebackground=COLORS["accent2"],
                        activeforeground="white",
                        relief="flat", bd=0, cursor="hand2",
                        padx=18, pady=8)
        return btn

    def mk_browse_btn(parent, entry, is_dir=False, save=False):
        def browse():
            if save:
                path = filedialog.asksaveasfilename(
                    filetypes=[("JSON files", "*.json"), ("All", "*.*")],
                    defaultextension=".json"
                )
            elif is_dir:
                path = filedialog.askdirectory()
            else:
                path = filedialog.askopenfilename()
            if path:
                entry.delete(0, tk.END)
                entry.insert(0, path)
        return mk_button(parent, "…", browse, color=COLORS["surface"])

    # ── Notebook ──
    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=20, pady=20)

    # ══ Вкладка 1: Сериализация ══
    tab_ser = ttk.Frame(nb)
    nb.add(tab_ser, text="  📦 Сериализация  ")

    frame_ser = tk.Frame(tab_ser, bg=COLORS["bg"])
    frame_ser.pack(fill="both", expand=True, padx=30, pady=24)

    mk_label(frame_ser, "Сохранение файла/каталога с правами доступа",
             14, bold=True, color=COLORS["accent"]).grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 18))

    mk_label(frame_ser, "Исходный файл / каталог:").grid(
        row=1, column=0, sticky="w", pady=6)
    ser_in = mk_entry(frame_ser)
    ser_in.grid(row=1, column=1, padx=10)
    mk_browse_btn(frame_ser, ser_in, is_dir=False).grid(row=1, column=2)

    mk_label(frame_ser, "Или выбрать каталог:").grid(
        row=2, column=0, sticky="w", pady=6)
    ser_in_dir = mk_entry(frame_ser)
    ser_in_dir.grid(row=2, column=1, padx=10)
    mk_browse_btn(frame_ser, ser_in_dir, is_dir=True).grid(row=2, column=2)

    mk_label(frame_ser, "Выходной файл (.json):").grid(
        row=3, column=0, sticky="w", pady=6)
    ser_out = mk_entry(frame_ser)
    ser_out.grid(row=3, column=1, padx=10)
    mk_browse_btn(frame_ser, ser_out, save=True).grid(row=3, column=2)

    ser_log = scrolledtext.ScrolledText(
        frame_ser, height=8, width=62,
        font=("SF Pro Mono", 11),
        bg=COLORS["surface"], fg=COLORS["text"],
        insertbackground=COLORS["text"], relief="flat",
        highlightthickness=1, highlightbackground=COLORS["border"]
    )
    ser_log.grid(row=5, column=0, columnspan=3, pady=(18, 0))

    def do_serialize():
        inp = ser_in.get().strip() or ser_in_dir.get().strip()
        out = ser_out.get().strip()
        ser_log.delete("1.0", tk.END)
        if not inp or not out:
            messagebox.showerror("Ошибка", "Укажите входной путь и выходной файл")
            return
        if not os.path.exists(inp):
            messagebox.showerror("Ошибка", f"Путь не найден: {inp}")
            return
        try:
            import io, contextlib
            buf = io.StringIO()
            old_out = sys.stdout
            sys.stdout = buf
            serialize(inp, out)
            sys.stdout = old_out
            ser_log.insert(tk.END, buf.getvalue())
            ser_log.insert(tk.END, "\n✅ Сериализация завершена успешно!\n")
            ser_log.see(tk.END)
        except Exception as e:
            sys.stdout = sys.__stdout__
            ser_log.insert(tk.END, f"\n❌ Ошибка: {e}\n")
            ser_log.see(tk.END)

    mk_button(frame_ser, "📦  Сериализовать", do_serialize,
              color=COLORS["accent"]).grid(
        row=4, column=0, columnspan=3, pady=14, ipadx=20)

    # ══ Вкладка 2: Десериализация ══
    tab_des = ttk.Frame(nb)
    nb.add(tab_des, text="  📂 Десериализация  ")

    frame_des = tk.Frame(tab_des, bg=COLORS["bg"])
    frame_des.pack(fill="both", expand=True, padx=30, pady=24)

    mk_label(frame_des, "Восстановление файла/каталога с правами доступа",
             14, bold=True, color=COLORS["accent2"]).grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 18))

    mk_label(frame_des, "Входной файл (.json):").grid(
        row=1, column=0, sticky="w", pady=6)
    des_in = mk_entry(frame_des)
    des_in.grid(row=1, column=1, padx=10)
    mk_browse_btn(frame_des, des_in).grid(row=1, column=2)

    mk_label(frame_des, "Выходной путь:").grid(
        row=2, column=0, sticky="w", pady=6)
    des_out = mk_entry(frame_des)
    des_out.grid(row=2, column=1, padx=10)
    mk_browse_btn(frame_des, des_out, save=True).grid(row=2, column=2)

    des_log = scrolledtext.ScrolledText(
        frame_des, height=8, width=62,
        font=("SF Pro Mono", 11),
        bg=COLORS["surface"], fg=COLORS["text"],
        insertbackground=COLORS["text"], relief="flat",
        highlightthickness=1, highlightbackground=COLORS["border"]
    )
    des_log.grid(row=4, column=0, columnspan=3, pady=(18, 0))

    def do_deserialize():
        inp = des_in.get().strip()
        out = des_out.get().strip()
        des_log.delete("1.0", tk.END)
        if not inp or not out:
            messagebox.showerror("Ошибка", "Укажите входной и выходной пути")
            return
        if not os.path.exists(inp):
            messagebox.showerror("Ошибка", f"Файл не найден: {inp}")
            return
        try:
            buf = io.StringIO()
            old_out = sys.stdout
            sys.stdout = buf
            deserialize(inp, out)
            sys.stdout = old_out
            des_log.insert(tk.END, buf.getvalue())
            des_log.insert(tk.END, "\n✅ Десериализация завершена успешно!\n")
            des_log.see(tk.END)
        except Exception as e:
            sys.stdout = sys.__stdout__
            des_log.insert(tk.END, f"\n❌ Ошибка: {e}\n")
            des_log.see(tk.END)

    mk_button(frame_des, "📂  Десериализовать", do_deserialize,
              color=COLORS["accent2"]).grid(
        row=3, column=0, columnspan=3, pady=14, ipadx=20)

    # ══ Вкладка 3: Просмотр прав ══
    tab_view = ttk.Frame(nb)
    nb.add(tab_view, text="  🔍 Просмотр прав  ")

    frame_view = tk.Frame(tab_view, bg=COLORS["bg"])
    frame_view.pack(fill="both", expand=True, padx=30, pady=24)

    mk_label(frame_view, "Просмотр текущих прав доступа",
             14, bold=True, color=COLORS["warning"]).grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 18))

    mk_label(frame_view, "Файл / каталог:").grid(
        row=1, column=0, sticky="w", pady=6)
    view_in = mk_entry(frame_view)
    view_in.grid(row=1, column=1, padx=10)
    mk_browse_btn(frame_view, view_in).grid(row=1, column=2)

    view_log = scrolledtext.ScrolledText(
        frame_view, height=16, width=62,
        font=("SF Pro Mono", 11),
        bg=COLORS["surface"], fg=COLORS["text"],
        insertbackground=COLORS["text"], relief="flat",
        highlightthickness=1, highlightbackground=COLORS["border"]
    )
    view_log.grid(row=3, column=0, columnspan=3, pady=(18, 0))

    def do_view():
        inp = view_in.get().strip()
        view_log.delete("1.0", tk.END)
        if not inp or not os.path.exists(inp):
            messagebox.showerror("Ошибка", "Укажите существующий путь")
            return
        perms = collect_permissions(inp)
        view_log.insert(tk.END, json.dumps(perms, ensure_ascii=False, indent=2))

    mk_button(frame_view, "🔍  Показать права", do_view,
              color=COLORS["warning"]).grid(
        row=2, column=0, columnspan=3, pady=14, ipadx=20)

    # ── Статус бар ──
    status_var = tk.StringVar(value=f"ОС: {platform.system()} {platform.machine()}  |  Python {sys.version.split()[0]}")
    status_bar = tk.Label(root, textvariable=status_var,
                          font=("SF Pro Text", 10),
                          bg=COLORS["surface"], fg=COLORS["muted"],
                          anchor="w", padx=12, pady=5)
    status_bar.pack(fill="x", side="bottom")

    root.mainloop()


# ─────────────────────────────────────────────
#  CLI точка входа
# ─────────────────────────────────────────────

def main():
    if len(sys.argv) == 1:
        launch_gui()
        return

    parser = argparse.ArgumentParser(
        description="Сериализация и восстановление прав доступа к файлам/каталогам"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--serialize",   action="store_true",
                      help="Сохранить файл/каталог с правами доступа")
    mode.add_argument("--deserialize", action="store_true",
                      help="Восстановить файл/каталог с правами доступа")

    parser.add_argument("--input",  "-i", required=True,
                        help="Входной путь (файл/каталог или .json)")
    parser.add_argument("--output", "-o", required=True,
                        help="Выходной путь")

    args = parser.parse_args()

    if args.serialize:
        if not os.path.exists(args.input):
            print(f"Ошибка: путь не найден: {args.input}", file=sys.stderr)
            sys.exit(1)
        serialize(args.input, args.output)
    else:
        if not os.path.exists(args.input):
            print(f"Ошибка: файл не найден: {args.input}", file=sys.stderr)
            sys.exit(1)
        deserialize(args.input, args.output)


if __name__ == "__main__":
    main()
