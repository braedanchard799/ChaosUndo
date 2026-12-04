import os
import sys
import json
import time
import math
import shutil
import winreg
import threading
import pystray
import keyboard
import customtkinter as ctk
from tkinter import filedialog
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from datetime import datetime, timedelta
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

ctk.set_appearance_mode("dark")

APP_DATA_DIR = os.path.join(os.path.expanduser("~"), "ChaosUndo_Data")
DEFAULT_WATCH = os.path.join(os.path.expanduser("~"), "Downloads")
UNDO_BIN = os.path.join(APP_DATA_DIR, "_Undo_Bin")
LOG_FILE = os.path.join(APP_DATA_DIR, "file_history.json")
CONFIG_FILE = os.path.join(APP_DATA_DIR, "config.json")

os.makedirs(APP_DATA_DIR, exist_ok=True)
os.makedirs(UNDO_BIN, exist_ok=True)
if not os.path.exists(DEFAULT_WATCH):
    DEFAULT_WATCH = os.path.abspath("Test_Downloads")
    os.makedirs(DEFAULT_WATCH, exist_ok=True)

PROTECTED_EXTS = (".exe", ".msi", ".iso")


def resource_path(relative_path):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative_path)


def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                return json.load(f)
        except json.JSONDecodeError:
            pass
    return {"protect_installers": True, "watch_folder": DEFAULT_WATCH}


def save_config(cfg):
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)


def load_history():
    if os.path.exists(LOG_FILE):
        try:
            with open(LOG_FILE, "r") as f:
                return json.load(f)
        except json.JSONDecodeError:
            return []
    return []


def save_history(history):
    with open(LOG_FILE, "w") as f:
        json.dump(history, f, indent=2)


def auto_purge_old_bin(days=7):
    """Deletes files in _Undo_Bin older than 7 days to save disk space."""
    cutoff = time.time() - (days * 86400)
    purged = 0
    for name in os.listdir(UNDO_BIN):
        path = os.path.join(UNDO_BIN, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                os.remove(path)
                purged += 1
        except OSError:
            pass
    return purged


def is_startup_enabled():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ)
        winreg.QueryValueEx(key, "ChaosUndo")
        winreg.CloseKey(key)
        return True
    except WindowsError:
        return False


def set_startup_enabled(enable):
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)
        if enable:
            exe_path = f'"{sys.executable}"' if getattr(sys, "frozen", False) else f'"{sys.executable}" "{os.path.abspath(__file__)}"'
            winreg.SetValueEx(key, "ChaosUndo", 0, winreg.REG_SZ, exe_path)
        else:
            try:
                winreg.DeleteValue(key, "ChaosUndo")
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except WindowsError:
        return False


def safe_move(src, dst):
    if os.path.exists(dst):
        base, ext = os.path.splitext(dst)
        dst = f"{base}_{int(time.time())}{ext}"
    for _ in range(5):
        try:
            shutil.move(src, dst)
            return True
        except PermissionError:
            try:
                shutil.copy2(src, dst)
                os.remove(src)
                return True
            except PermissionError:
                if os.path.exists(dst):
                    os.remove(dst)
                time.sleep(0.8)
    return False


def create_tray_pil_image():
    """Creates the glowing red icon for the Windows System Tray."""
    img = Image.new("RGBA", (64, 64), (18, 10, 14, 255))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, 62, 62], radius=14, fill="#140a0e", outline="#ff2a2a", width=3)
    d.arc([14, 14, 50, 50], start=45, end=315, fill="#ff3b3b", width=6)
    d.polygon([(12, 26), (25, 14), (27, 29)], fill="#ff3b3b")
    return img


def create_clock_icon(size=18, color="#ff3b3b"):
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad, w, c = 12, 9, s // 2
    draw.arc([pad, pad, s - pad, s - pad], start=40, end=320, fill=color, width=w)
    draw.line([c, c, c, pad + 16], fill=color, width=w)
    draw.line([c, c, c + 20, c + 12], fill=color, width=w)
    return ctk.CTkImage(img.resize((size, size), Image.LANCZOS), size=(size, size))


def create_folder_icon(size=18, color="#22c55e"):
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([8, 20, s - 8, s - 12], radius=10, fill=color)
    draw.rounded_rectangle([8, 12, 36, 28], radius=6, fill=color)
    return ctk.CTkImage(img.resize((size, size), Image.LANCZOS), size=(size, size))


def create_trash_icon(size=15, color="#ff3b3b"):
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.line([12, 16, s - 12, 16], fill=color, width=8)
    draw.rectangle([22, 8, s - 22, 16], outline=color, width=7)
    draw.rectangle([16, 16, s - 16, s - 8], outline=color, width=7)
    return ctk.CTkImage(img.resize((size, size), Image.LANCZOS), size=(size, size))


def get_font(size, bold=False, italic=False):
    if bold and italic:
        candidates = ["segoeuiz.ttf", "arialbi.ttf"]
    elif bold:
        candidates = ["segoeuib.ttf", "arialbd.ttf"]
    else:
        candidates = ["segoeui.ttf", "arial.ttf"]
    for name in candidates:
        path = os.path.join("C:\\Windows\\Fonts", name)
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def build_neon_backdrop(width=1024, height=576, glow_intensity=1.0):
    bg_file = resource_path("theme_bg.png")
    if os.path.exists(bg_file):
        base = Image.open(bg_file).convert("RGBA").resize((width, height), Image.LANCZOS)
    else:
        base = Image.new("RGBA", (width, height), "#09090d")

    cards = [
        (32, 120, 992, 202),   # Monitored Folder Card
        (32, 212, 992, 296),   # Recovery Options Card
        (32, 306, 992, 520),   # Activity Log Card
    ]

    bloom = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(bloom)

    alpha_outer = int(170 * glow_intensity)
    alpha_inner = int(220 * glow_intensity)

    b_draw.rounded_rectangle([3, 3, width - 3, height - 3], radius=14, outline=(255, 30, 30, alpha_outer), width=6)

    lx, ly, lr = 58, 66, 28
    b_draw.arc([lx - lr, ly - lr, lx + lr, ly + lr], start=45, end=315, fill=(255, 35, 35, alpha_inner), width=12)

    for x1, y1, x2, y2 in cards:
        b_draw.rounded_rectangle([x1, y1, x2, y2], radius=12, outline=(255, 28, 28, alpha_inner), width=5)

    b_draw.line([(34, 558), (275, 558)], fill=(255, 30, 30, alpha_outer), width=6)

    soft_halo = bloom.filter(ImageFilter.GaussianBlur(14))
    tight_halo = bloom.filter(ImageFilter.GaussianBlur(4))

    base = Image.alpha_composite(base, soft_halo)
    base = Image.alpha_composite(base, tight_halo)

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    draw.rounded_rectangle([1, 1, width - 2, height - 2], radius=14, outline="#ff2a2a", width=2)

    draw.arc([lx - lr, ly - lr, lx + lr, ly + lr], start=45, end=315, fill="#ff3b3b", width=7)
    draw.polygon([(lx - 26, ly - 10), (lx - 10, ly - 24), (lx - 8, ly - 6)], fill="#ff3b3b")
    draw.ellipse([lx - 5, ly - 5, lx + 5, ly + 5], fill="#ff3b3b")

    f_title = get_font(38, bold=True)
    f_sub = get_font(14)
    draw.text((104, 34), "Chaos", font=f_title, fill="#ffffff")
    chaos_w = draw.textlength("Chaos", font=f_title)
    draw.text((104 + chaos_w, 34), "Undo", font=f_title, fill="#ff3b3b")
    draw.text((106, 80), "Instant recovery for messy downloads, unzips, and accidental moves.", font=f_sub, fill="#e2e8f0")

    border_hex = "#ff3333" if glow_intensity > 0.85 else "#dc2626"
    for x1, y1, x2, y2 in cards:
        draw.rounded_rectangle([x1, y1, x2, y2], radius=12, fill=(13, 9, 13, 222), outline=border_hex, width=2)

    f_sec = get_font(12, bold=True)
    draw.rounded_rectangle([46, 132, 62, 144], radius=2, fill="#ff3b3b")
    draw.rounded_rectangle([46, 129, 53, 134], radius=1, fill="#ff3b3b")
    draw.text((70, 129), "MONITORED FOLDER", font=f_sec, fill="#f8fafc")

    draw.ellipse([46, 223, 62, 239], outline="#ff3b3b", width=2)
    draw.line([54, 231, 54, 226], fill="#ff3b3b", width=2)
    draw.line([54, 231, 58, 233], fill="#ff3b3b", width=2)
    draw.text((70, 223), "RECOVERY OPTIONS", font=f_sec, fill="#f8fafc")

    draw.line([(45, 325), (50, 325), (53, 318), (56, 332), (59, 325), (63, 325)], fill="#ff3b3b", width=2)
    draw.text((70, 318), "ACTIVITY LOG", font=f_sec, fill="#f8fafc")

    f_tag = get_font(16, bold=True, italic=True)
    draw.text((34, 536), "RECOVER. RESTORE. ", font=f_tag, fill="#ffffff")
    tag_w = draw.textlength("RECOVER. RESTORE. ", font=f_tag)
    draw.text((34 + tag_w, 536), "RELAX.", font=f_tag, fill="#ff3b3b")

    draw.rounded_rectangle([926, 534, 992, 560], radius=6, fill=(18, 12, 16, 235), outline="#ff3333", width=1)
    draw.text((938, 539), "v1.1.0", font=get_font(12, bold=True), fill="#f8fafc")

    combined = Image.alpha_composite(base, overlay).convert("RGB")
    return ctk.CTkImage(combined, size=(width, height))


class FileChaosHandler(FileSystemEventHandler):
    def __init__(self, log_callback):
        self.log_callback = log_callback

    def on_created(self, event):
        if not event.is_directory:
            self.record_event("created", event.src_path)

    def on_moved(self, event):
        if not event.is_directory:
            self.record_event("moved", event.dest_path, event.src_path)

    def record_event(self, action, current_path, old_path=None):
        abs_path = os.path.abspath(current_path)
        if APP_DATA_DIR in abs_path or os.path.basename(abs_path).endswith((".tmp", ".crdownload", ".part")):
            return
        history = load_history()
        entry = {
            "timestamp": datetime.now().isoformat(),
            "action": action,
            "current_path": abs_path,
            "old_path": old_path
        }
        history.append(entry)
        save_history(history)
        self.log_callback(f"Detected ({action}) — ", os.path.basename(abs_path), "file")


class ChaosUndoAppV110(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.W, self.H = 1024, 576
        self.geometry(f"{self.W}x{self.H}")
        self.resizable(False, False)
        self.overrideredirect(True)
        self.configure(fg_color="#09090d")

        self.config = load_config()
        self.watch_folder = self.config.get("watch_folder", DEFAULT_WATCH)
        if not os.path.exists(self.watch_folder):
            self.watch_folder = DEFAULT_WATCH

        self.observer = None
        self.tray_icon = None
        self._drag_x = 0
        self._drag_y = 0
        self._pulse_step = 0

        # Pre-render 12 smooth breathing glow frames
        self.glow_frames = []
        steps = 12
        for i in range(steps):
            intensity = 0.85 + 0.30 * math.sin((2 * math.pi * i) / steps)
            self.glow_frames.append(build_neon_backdrop(self.W, self.H, intensity))

        self.bg_label = ctk.CTkLabel(self, text="", image=self.glow_frames[0], width=self.W, height=self.H)
        self.bg_label.place(x=0, y=0)

        self.bg_label.bind("<Button-1>", self._start_drag)
        self.bg_label.bind("<B1-Motion>", self._do_drag)

        # Custom Glowing Top-Right Window Controls (—  □  ✕ -> Hides to Tray)
        ctrl_frame = ctk.CTkFrame(self, fg_color="transparent")
        ctrl_frame.place(x=905, y=8)

        for symbol, cmd in [("—", self.hide_to_tray), ("□", lambda: None), ("✕", self.hide_to_tray)]:
            ctk.CTkButton(
                ctrl_frame, text=symbol, width=32, height=26, corner_radius=5,
                fg_color="#1f0a0e", hover_color="#991b1b",
                border_width=1, border_color="#ff3b3b",
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                text_color="#ff6b6b", command=cmd
            ).pack(side="left", padx=2)

        # Glowing Green Watching Pill
        self.status_pill = ctk.CTkFrame(
            self, fg_color="#0c2418", border_width=2,
            border_color="#22c55e", corner_radius=8
        )
        self.status_pill.place(x=856, y=54)
        self.status_lbl = ctk.CTkLabel(
            self.status_pill, text="●  Watching Active",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color="#4ade80", padx=12, pady=4
        )
        self.status_lbl.pack()

        # --- MONITORED FOLDER BAR ---
        path_box = ctk.CTkFrame(
            self, width=808, height=38, corner_radius=7,
            fg_color="#0b080c", border_width=1, border_color="#7f1d1d"
        )
        path_box.place(x=46, y=152)
        path_box.pack_propagate(False)

        self.folder_label = ctk.CTkLabel(
            path_box, text=f"  {self.watch_folder}",
            image=create_folder_icon(16, "#94a3b8"), compound="left",
            font=ctk.CTkFont(family="Segoe UI", size=13),
            text_color="#f8fafc", anchor="w"
        )
        self.folder_label.pack(side="left", padx=12, fill="both", expand=True)

        ctk.CTkButton(
            self, text="✎  Change Folder", width=116, height=38, corner_radius=7,
            fg_color="#1f1116", hover_color="#3b141c",
            border_width=1, border_color="#ef4444",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color="#ffffff", command=self.pick_folder
        ).place(x=864, y=152)

        # --- RECOVERY OPTION BUTTONS ---
        self.clock_icon = create_clock_icon(18, "#ff3b3b")
        self.folder_green = create_folder_icon(18, "#22c55e")
        self.trash_icon = create_trash_icon(15, "#ff3b3b")

        btn_specs = [
            (46, 5, "Undo 5 Min (Ctrl+Shift+Z)"),
            (283, 15, "Undo 15 Min"),
            (520, 60, "Undo 1 Hour"),
        ]
        for x_pos, mins, label in btn_specs:
            ctk.CTkButton(
                self, text=f" {label}", image=self.clock_icon, compound="left",
                width=225, height=42, corner_radius=8,
                fg_color="#240d13", hover_color="#45121d",
                border_width=2, border_color="#ef4444",
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                text_color="#ffffff",
                command=lambda m=mins: self.run_undo(m)
            ).place(x=x_pos, y=244)

        ctk.CTkButton(
            self, text="  Open Undo Bin", image=self.folder_green, compound="left",
            width=225, height=42, corner_radius=8,
            fg_color="#0b291b", hover_color="#12452d",
            border_width=2, border_color="#22c55e",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            text_color="#ffffff",
            command=self.open_undo_bin
        ).place(x=757, y=244)

        # --- SETTINGS SWITCHES IN FOOTER BAR ---
        self.protect_var = ctk.BooleanVar(value=self.config.get("protect_installers", True))
        ctk.CTkSwitch(
            self, text="Keep Installers (.exe/.msi/.iso)", variable=self.protect_var,
            progress_color="#ef4444", button_color="#ffffff",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color="#cbd5e1", command=self.toggle_protect
        ).place(x=340, y=536)

        self.startup_var = ctk.BooleanVar(value=is_startup_enabled())
        ctk.CTkSwitch(
            self, text="Start with Windows", variable=self.startup_var,
            progress_color="#22c55e", button_color="#ffffff",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color="#cbd5e1", command=self.toggle_startup
        ).place(x=600, y=536)

        # --- CLEAR LOG BUTTON ---
        ctk.CTkButton(
            self, text=" Clear Log", image=self.trash_icon, compound="left",
            width=102, height=28, corner_radius=7,
            fg_color="#210e13", hover_color="#3f131c",
            border_width=1, border_color="#ef4444",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color="#ffffff", command=self.clear_log
        ).place(x=880, y=314)

        # --- LIVE ACTIVITY LOG ---
        self.log_box = ctk.CTkTextbox(
            self, width=936, height=160, corner_radius=8,
            fg_color="#0a070b", border_width=1, border_color="#7f1d1d",
            font=ctk.CTkFont(family="Consolas", size=13),
            scrollbar_button_color="#ff2a2a", scrollbar_button_hover_color="#ff5555"
        )
        self.log_box.place(x=46, y=348)

        self.log_box.tag_config("check", foreground="#22c55e")
        self.log_box.tag_config("time", foreground="#cbd5e1")
        self.log_box.tag_config("msg", foreground="#ffffff")
        self.log_box.tag_config("highlight", foreground="#ff3b3b")
        self.log_box.tag_config("file", foreground="#38bdf8")
        self.log_box.configure(state="disabled")

        # Initialize System Tray, Global Hotkey & Watcher
        self._setup_tray()
        self._register_hotkey()
        purged = auto_purge_old_bin(7)
        if purged > 0:
            self.write_log(f"Auto-purged {purged} old item(s) (>7 days) from ", "_Undo_Bin", "highlight")
        self.start_watcher()
        self._animate_glow()

    def _setup_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("Open ChaosUndo", self.show_from_tray, default=True),
            pystray.MenuItem("Undo Last 5 Mins", lambda: self.after(0, lambda: self.run_undo(5, notify=True))),
            pystray.MenuItem("Open Undo Bin", lambda: self.open_undo_bin()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Completely", self.quit_app)
        )
        self.tray_icon = pystray.Icon("ChaosUndo", create_tray_pil_image(), "ChaosUndo v1.1.0", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def _register_hotkey(self):
        try:
            keyboard.add_hotkey("ctrl+shift+z", lambda: self.after(0, lambda: self.run_undo(5, notify=True)))
            self.write_log("Global Hotkey active — Press ", "Ctrl + Shift + Z", "highlight")
        except Exception:
            pass

    def hide_to_tray(self):
        self.withdraw()
        if self.tray_icon:
            self.tray_icon.notify("ChaosUndo is still watching in the background. Right-click tray icon to open or quit.", "Minimized to System Tray")

    def show_from_tray(self):
        self.after(0, self.deiconify)

    def toggle_protect(self):
        self.config["protect_installers"] = self.protect_var.get()
        save_config(self.config)
        state = "ON" if self.protect_var.get() else "OFF"
        self.write_log("Keep Installers Safe (.exe/.msi/.iso) — ", state, "highlight")

    def toggle_startup(self):
        enabled = self.startup_var.get()
        if set_startup_enabled(enabled):
            state = "Enabled" if enabled else "Disabled"
            self.write_log("Start with Windows — ", state, "highlight")
        else:
            self.startup_var.set(not enabled)
            self.write_log("Could not update Windows Startup registry.", "", "highlight")

    def _animate_glow(self):
        if self.state() != "withdrawn":
            self._pulse_step = (self._pulse_step + 1) % len(self.glow_frames)
            self.bg_label.configure(image=self.glow_frames[self._pulse_step])
            if self._pulse_step in (2, 3, 4):
                self.status_pill.configure(border_color="#4ade80")
            else:
                self.status_pill.configure(border_color="#16a34a")
        self.after(90, self._animate_glow)

    def _start_drag(self, event):
        self._drag_x = event.x
        self._drag_y = event.y

    def _do_drag(self, event):
        x = self.winfo_x() + (event.x - self._drag_x)
        y = self.winfo_y() + (event.y - self._drag_y)
        self.geometry(f"+{x}+{y}")

    def write_log(self, msg, highlight_text="", tag="highlight"):
        timestamp = datetime.now().strftime("[%H:%M:%S]")
        self.after(0, self._append_rich_text, timestamp, msg, highlight_text, tag)

    def _append_rich_text(self, timestamp, msg, highlight_text, tag):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", " 🟢  ", "check")
        self.log_box.insert("end", f"{timestamp}   ", "time")
        self.log_box.insert("end", msg, "msg")
        if highlight_text:
            self.log_box.insert("end", highlight_text, tag)
        self.log_box.insert("end", "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def start_watcher(self):
        if self.observer:
            self.observer.stop()
            self.observer.join()
        self.observer = Observer()
        self.observer.schedule(FileChaosHandler(self.write_log), self.watch_folder, recursive=True)
        self.observer.start()
        self.write_log("Monitoring started — ", self.watch_folder, "highlight")

    def pick_folder(self):
        chosen = filedialog.askdirectory(initialdir=self.watch_folder)
        if chosen:
            self.watch_folder = os.path.abspath(chosen)
            self.config["watch_folder"] = self.watch_folder
            save_config(self.config)
            self.folder_label.configure(text=f"  {self.watch_folder}")
            self.start_watcher()

    def open_undo_bin(self):
        os.startfile(UNDO_BIN)

    def run_undo(self, minutes, notify=False):
        history = load_history()
        cutoff = datetime.now() - timedelta(minutes=minutes)
        remaining = []
        undone_count = 0
        parent_dirs = set()
        protect = self.protect_var.get()

        for entry in reversed(history):
            event_time = datetime.fromisoformat(entry["timestamp"])
            current_path = entry["current_path"]

            if event_time >= cutoff and os.path.exists(current_path):
                if protect and current_path.lower().endswith(PROTECTED_EXTS):
                    self.write_log("Protected installer kept — ", os.path.basename(current_path), "file")
                    remaining.append(entry)
                    continue

                parent_dirs.add(os.path.dirname(current_path))
                if entry["action"] == "moved" and entry["old_path"]:
                    os.makedirs(os.path.dirname(entry["old_path"]), exist_ok=True)
                    if safe_move(current_path, entry["old_path"]):
                        self.write_log("Restored — ", os.path.basename(current_path), "file")
                        undone_count += 1
                    else:
                        self.write_log("Skipped (file in use) — ", os.path.basename(current_path), "highlight")
                        remaining.append(entry)
                elif entry["action"] == "created":
                    dest = os.path.join(UNDO_BIN, os.path.basename(current_path))
                    if safe_move(current_path, dest):
                        self.write_log("Moved to Undo Bin — ", os.path.basename(current_path), "file")
                        undone_count += 1
                    else:
                        self.write_log("Skipped (file in use) — ", os.path.basename(current_path), "highlight")
                        remaining.append(entry)
            else:
                remaining.append(entry)

        for folder in sorted(parent_dirs, key=len, reverse=True):
            if folder != self.watch_folder and os.path.isdir(folder):
                try:
                    if not os.listdir(folder):
                        os.rmdir(folder)
                        self.write_log("Removed empty folder — ", os.path.basename(folder), "highlight")
                except OSError:
                    pass

        remaining.reverse()
        save_history(remaining)
        self.write_log(f"Undo complete: {undone_count} item(s) recovered from last ", f"{minutes} mins", "highlight")

        if notify and self.tray_icon:
            self.tray_icon.notify(f"Cleaned up {undone_count} file(s) from the last {minutes} minutes.", "ChaosUndo Recovery")

    def quit_app(self):
        try:
            keyboard.unhook_all_hotkeys()
        except Exception:
            pass
        if self.observer:
            self.observer.stop()
            self.observer.join()
        if self.tray_icon:
            self.tray_icon.stop()
        self.after(0, self.destroy)


if __name__ == "__main__":
    app = ChaosUndoAppV110()
    app.mainloop()






