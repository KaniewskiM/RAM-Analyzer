"""
RAM Analyzer - Okienkowy analizator pamięci RAM
================================================
Funkcje:
- Szczegółowa analiza RAM (użyta, wolna, dostępna, buforowana, cache, paged/nonpaged pool)
- Lista WSZYSTKICH procesów z sortowaniem
- Wykres historii zużycia RAM
- Zapis do bazy SQLite + logi tekstowe
- Auto-odświeżanie co kilka sekund
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import psutil
import sqlite3
import os
import csv
import threading
import time
from datetime import datetime, timedelta
from collections import defaultdict

# ─── Ścieżki ───────────────────────────────────────────────────────────────────
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "ram_history.db")
LOG_DIR = os.path.join(APP_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)


# ═══════════════════════════════════════════════════════════════════════════════
#  BAZA DANYCH
# ═══════════════════════════════════════════════════════════════════════════════
class RAMDatabase:
    """Zarządza bazą SQLite do przechowywania historii RAM."""

    def __init__(self, db_path=DB_PATH):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.lock = threading.Lock()
        self._create_tables()

    def _create_tables(self):
        with self.lock:
            c = self.conn.cursor()
            c.execute("""
                CREATE TABLE IF NOT EXISTS ram_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    total_bytes INTEGER,
                    used_bytes INTEGER,
                    free_bytes INTEGER,
                    available_bytes INTEGER,
                    percent_used REAL,
                    buffers_bytes INTEGER DEFAULT 0,
                    cached_bytes INTEGER DEFAULT 0,
                    shared_bytes INTEGER DEFAULT 0,
                    swap_total INTEGER DEFAULT 0,
                    swap_used INTEGER DEFAULT 0,
                    swap_free INTEGER DEFAULT 0,
                    swap_percent REAL DEFAULT 0,
                    commit_total INTEGER DEFAULT 0,
                    commit_used INTEGER DEFAULT 0
                )
            """)
            c.execute("""
                CREATE TABLE IF NOT EXISTS process_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    snapshot_id INTEGER,
                    pid INTEGER,
                    name TEXT,
                    status TEXT,
                    username TEXT,
                    rss_bytes INTEGER,
                    vms_bytes INTEGER,
                    percent_mem REAL,
                    num_threads INTEGER DEFAULT 0,
                    cpu_percent REAL DEFAULT 0,
                    FOREIGN KEY (snapshot_id) REFERENCES ram_snapshots(id)
                )
            """)
            self.conn.commit()

    def save_snapshot(self, mem_data, processes):
        """Zapisuje snapshot RAM i procesów do bazy."""
        with self.lock:
            c = self.conn.cursor()
            c.execute("""
                INSERT INTO ram_snapshots
                (timestamp, total_bytes, used_bytes, free_bytes, available_bytes,
                 percent_used, buffers_bytes, cached_bytes, shared_bytes,
                 swap_total, swap_used, swap_free, swap_percent,
                 commit_total, commit_used)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                mem_data["timestamp"],
                mem_data["total"], mem_data["used"], mem_data["free"],
                mem_data["available"], mem_data["percent"],
                mem_data.get("buffers", 0), mem_data.get("cached", 0),
                mem_data.get("shared", 0),
                mem_data.get("swap_total", 0), mem_data.get("swap_used", 0),
                mem_data.get("swap_free", 0), mem_data.get("swap_percent", 0),
                mem_data.get("commit_total", 0), mem_data.get("commit_used", 0),
            ))
            snapshot_id = c.lastrowid

            for p in processes:
                c.execute("""
                    INSERT INTO process_snapshots
                    (snapshot_id, pid, name, status, username,
                     rss_bytes, vms_bytes, percent_mem, num_threads, cpu_percent)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    snapshot_id, p["pid"], p["name"], p["status"],
                    p["user"], p["rss"], p["vms"], p["percent"],
                    p["threads"], p["cpu"],
                ))
            self.conn.commit()
            return snapshot_id

    def get_history(self, minutes=60):
        """Pobiera historię zużycia RAM z ostatnich N minut."""
        with self.lock:
            cutoff = (datetime.now() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
            c = self.conn.cursor()
            c.execute("""
                SELECT timestamp, percent_used, used_bytes, total_bytes,
                       swap_percent, commit_used, commit_total
                FROM ram_snapshots
                WHERE timestamp >= ?
                ORDER BY timestamp ASC
            """, (cutoff,))
            return c.fetchall()

    def get_snapshot_count(self):
        with self.lock:
            c = self.conn.cursor()
            c.execute("SELECT COUNT(*) FROM ram_snapshots")
            return c.fetchone()[0]

    def close(self):
        self.conn.close()


# ═══════════════════════════════════════════════════════════════════════════════
#  LOGGER TEKSTOWY
# ═══════════════════════════════════════════════════════════════════════════════
class RAMLogger:
    """Zapisuje logi do plików tekstowych (jeden plik na dzień)."""

    def __init__(self, log_dir=LOG_DIR):
        self.log_dir = log_dir

    def log(self, mem_data, processes):
        today = datetime.now().strftime("%Y-%m-%d")
        log_file = os.path.join(self.log_dir, f"ram_log_{today}.txt")
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(f"\n{'='*80}\n")
            f.write(f"  SNAPSHOT: {mem_data['timestamp']}\n")
            f.write(f"{'='*80}\n")
            f.write(f"  RAM: {self._fmt(mem_data['used'])} / {self._fmt(mem_data['total'])} "
                    f"({mem_data['percent']:.1f}%)\n")
            f.write(f"  Wolna: {self._fmt(mem_data['free'])}  |  "
                    f"Dostępna: {self._fmt(mem_data['available'])}\n")
            if mem_data.get("buffers"):
                f.write(f"  Bufory: {self._fmt(mem_data['buffers'])}  |  "
                        f"Cache: {self._fmt(mem_data.get('cached', 0))}\n")
            if mem_data.get("swap_total"):
                f.write(f"  SWAP: {self._fmt(mem_data['swap_used'])} / "
                        f"{self._fmt(mem_data['swap_total'])} ({mem_data['swap_percent']:.1f}%)\n")
            f.write(f"\n  Top 20 procesów:\n")
            f.write(f"  {'PID':>7}  {'Nazwa':<30}  {'RAM':>12}  {'%':>6}\n")
            f.write(f"  {'-'*60}\n")
            for p in sorted(processes, key=lambda x: x["rss"], reverse=True)[:20]:
                f.write(f"  {p['pid']:>7}  {p['name']:<30}  "
                        f"{self._fmt(p['rss']):>12}  {p['percent']:>5.1f}%\n")

    @staticmethod
    def _fmt(b):
        for u in ["B", "KB", "MB", "GB", "TB"]:
            if abs(b) < 1024:
                return f"{b:.1f} {u}"
            b /= 1024
        return f"{b:.1f} PB"


# ═══════════════════════════════════════════════════════════════════════════════
#  ZBIERANIE DANYCH
# ═══════════════════════════════════════════════════════════════════════════════
def format_bytes(b):
    for u in ["B", "KB", "MB", "GB", "TB"]:
        if abs(b) < 1024:
            return f"{b:.2f} {u}"
        b /= 1024
    return f"{b:.2f} PB"


def collect_memory_data():
    """Zbiera kompletne dane o pamięci."""
    mem = psutil.virtual_memory()
    swap = psutil.swap_memory()

    data = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total": mem.total,
        "used": mem.used,
        "free": mem.free,
        "available": mem.available,
        "percent": mem.percent,
        "buffers": getattr(mem, "buffers", 0) or 0,
        "cached": getattr(mem, "cached", 0) or 0,
        "shared": getattr(mem, "shared", 0) or 0,
        "swap_total": swap.total,
        "swap_used": swap.used,
        "swap_free": swap.free,
        "swap_percent": swap.percent,
    }

    # Windows: commit memory (pagefile)
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(stat)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        data["commit_total"] = stat.ullTotalPageFile
        data["commit_used"] = stat.ullTotalPageFile - stat.ullAvailPageFile
    except Exception:
        data["commit_total"] = 0
        data["commit_used"] = 0

    return data


def collect_processes():
    """Zbiera dane o WSZYSTKICH procesach."""
    procs = []
    for proc in psutil.process_iter([
        "pid", "name", "memory_info", "memory_percent",
        "status", "username", "num_threads", "cpu_percent",
        "create_time"
    ]):
        try:
            info = proc.info
            mi = info.get("memory_info")
            if mi is None:
                continue
            ct = info.get("create_time")
            try:
                start = datetime.fromtimestamp(ct).strftime("%H:%M:%S") if ct else "?"
            except Exception:
                start = "?"
            procs.append({
                "pid": info["pid"],
                "name": info.get("name") or "N/A",
                "rss": mi.rss,
                "vms": mi.vms,
                "percent": info.get("memory_percent") or 0,
                "status": info.get("status") or "?",
                "user": info.get("username") or "SYSTEM",
                "threads": info.get("num_threads") or 0,
                "cpu": info.get("cpu_percent") or 0,
                "start": start,
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return procs


# ═══════════════════════════════════════════════════════════════════════════════
#  KOLORY / STYL
# ═══════════════════════════════════════════════════════════════════════════════
COLORS = {
    "bg":           "#0f1117",
    "bg_card":      "#1a1d27",
    "bg_card2":     "#222632",
    "bg_input":     "#2a2e3a",
    "border":       "#2e3347",
    "text":         "#e4e6ef",
    "text_dim":     "#8b90a5",
    "accent":       "#6c5ce7",
    "accent2":      "#a29bfe",
    "green":        "#00cec9",
    "green_dark":   "#00827f",
    "yellow":       "#fdcb6e",
    "orange":       "#e17055",
    "red":          "#d63031",
    "blue":         "#74b9ff",
    "chart_line":   "#6c5ce7",
    "chart_fill":   "#6c5ce730",
    "chart_grid":   "#2e3347",
}


# ═══════════════════════════════════════════════════════════════════════════════
#  GŁÓWNA APLIKACJA GUI
# ═══════════════════════════════════════════════════════════════════════════════
class RAMAnalyzerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("🖥️ RAM Analyzer")
        self.root.geometry("1280x820")
        self.root.minsize(1000, 650)
        self.root.configure(bg=COLORS["bg"])

        # Ikona (opcjonalnie)
        try:
            self.root.iconbitmap(default="")
        except Exception:
            pass

        self.db = RAMDatabase()
        self.logger = RAMLogger()
        self.auto_refresh = True
        self.refresh_interval = 5  # sekundy
        self.sort_col = "rss"
        self.sort_reverse = True
        self.search_var = tk.StringVar()
        self.show_grouped = tk.BooleanVar(value=False)

        self._history_data = []
        self._current_processes = []

        self._build_styles()
        self._build_ui()
        self._do_refresh()

    # ── Style TTK ───────────────────────────────────────────────────────────
    def _build_styles(self):
        style = ttk.Style()
        style.theme_use("clam")

        style.configure(".", background=COLORS["bg"], foreground=COLORS["text"],
                         fieldbackground=COLORS["bg_input"], borderwidth=0)
        style.configure("TFrame", background=COLORS["bg"])
        style.configure("Card.TFrame", background=COLORS["bg_card"])
        style.configure("TLabel", background=COLORS["bg"], foreground=COLORS["text"],
                         font=("Segoe UI", 10))
        style.configure("Card.TLabel", background=COLORS["bg_card"])
        style.configure("Title.TLabel", font=("Segoe UI", 13, "bold"),
                         foreground=COLORS["accent2"])
        style.configure("Big.TLabel", font=("Segoe UI", 22, "bold"),
                         foreground=COLORS["text"])
        style.configure("Dim.TLabel", foreground=COLORS["text_dim"], font=("Segoe UI", 9))
        style.configure("Green.TLabel", foreground=COLORS["green"])
        style.configure("Orange.TLabel", foreground=COLORS["orange"])
        style.configure("Red.TLabel", foreground=COLORS["red"])
        style.configure("Value.TLabel", font=("Segoe UI Semibold", 11))

        # Treeview
        style.configure("Treeview",
                         background=COLORS["bg_card"],
                         foreground=COLORS["text"],
                         fieldbackground=COLORS["bg_card"],
                         borderwidth=0,
                         font=("Consolas", 9),
                         rowheight=24)
        style.configure("Treeview.Heading",
                         background=COLORS["bg_card2"],
                         foreground=COLORS["accent2"],
                         font=("Segoe UI Semibold", 9),
                         borderwidth=0)
        style.map("Treeview",
                   background=[("selected", COLORS["accent"])],
                   foreground=[("selected", "#ffffff")])
        style.map("Treeview.Heading",
                   background=[("active", COLORS["accent"])])

        # Buttons
        style.configure("Accent.TButton",
                         background=COLORS["accent"],
                         foreground="#ffffff",
                         font=("Segoe UI Semibold", 10),
                         padding=(12, 6))
        style.map("Accent.TButton",
                   background=[("active", COLORS["accent2"]), ("pressed", COLORS["accent"])])

        style.configure("TButton",
                         background=COLORS["bg_card2"],
                         foreground=COLORS["text"],
                         font=("Segoe UI", 9),
                         padding=(10, 5))
        style.map("TButton",
                   background=[("active", COLORS["border"])])

        # Entry
        style.configure("TEntry",
                         fieldbackground=COLORS["bg_input"],
                         foreground=COLORS["text"],
                         insertcolor=COLORS["text"],
                         padding=6)

        # Checkbutton
        style.configure("TCheckbutton",
                         background=COLORS["bg"],
                         foreground=COLORS["text"],
                         font=("Segoe UI", 9))

        # Progressbar
        style.configure("pointed.Horizontal.TProgressbar",
                         troughcolor=COLORS["bg_card2"],
                         background=COLORS["accent"],
                         borderwidth=0,
                         thickness=14)
        style.configure("green.Horizontal.TProgressbar",
                         troughcolor=COLORS["bg_card2"],
                         background=COLORS["green"],
                         borderwidth=0,
                         thickness=14)
        style.configure("orange.Horizontal.TProgressbar",
                         troughcolor=COLORS["bg_card2"],
                         background=COLORS["orange"],
                         borderwidth=0,
                         thickness=14)
        style.configure("red.Horizontal.TProgressbar",
                         troughcolor=COLORS["bg_card2"],
                         background=COLORS["red"],
                         borderwidth=0,
                         thickness=14)

    # ── Budowa UI ───────────────────────────────────────────────────────────
    def _build_ui(self):
        # Górny pasek
        topbar = tk.Frame(self.root, bg=COLORS["bg_card"], height=50)
        topbar.pack(fill="x", padx=0, pady=(0, 2))
        topbar.pack_propagate(False)

        tk.Label(topbar, text="🖥️  RAM Analyzer", font=("Segoe UI", 16, "bold"),
                 bg=COLORS["bg_card"], fg=COLORS["accent2"]).pack(side="left", padx=16)

        self.status_label = tk.Label(topbar, text="", font=("Segoe UI", 9),
                                     bg=COLORS["bg_card"], fg=COLORS["text_dim"])
        self.status_label.pack(side="right", padx=16)

        self.timestamp_label = tk.Label(topbar, text="", font=("Segoe UI", 9),
                                         bg=COLORS["bg_card"], fg=COLORS["text_dim"])
        self.timestamp_label.pack(side="right", padx=8)

        # Główny kontener z podziałem lewo/prawo
        main = tk.PanedWindow(self.root, orient="horizontal", bg=COLORS["bg"],
                               sashwidth=4, sashrelief="flat")
        main.pack(fill="both", expand=True, padx=4, pady=4)

        # ── LEWA KOLUMNA: Dashboard + Wykres ────────────────────────────────
        left = tk.Frame(main, bg=COLORS["bg"])
        main.add(left, width=420, minsize=340)

        # Karta RAM Overview
        self._build_ram_card(left)

        # Karta SWAP
        self._build_swap_card(left)

        # Karta szczegółów (commit, pool)
        self._build_details_card(left)

        # Wykres historii
        self._build_chart(left)

        # Przyciski na dole lewej kolumny
        self._build_controls(left)

        # ── PRAWA KOLUMNA: Tabela procesów ──────────────────────────────────
        right = tk.Frame(main, bg=COLORS["bg"])
        main.add(right, minsize=500)

        self._build_process_panel(right)

    # ── Karta RAM ───────────────────────────────────────────────────────────
    def _build_ram_card(self, parent):
        card = tk.Frame(parent, bg=COLORS["bg_card"], highlightbackground=COLORS["border"],
                         highlightthickness=1)
        card.pack(fill="x", padx=4, pady=(4, 2))

        tk.Label(card, text="⚡ PAMIĘĆ RAM", font=("Segoe UI Semibold", 11),
                 bg=COLORS["bg_card"], fg=COLORS["accent2"]).pack(anchor="w", padx=12, pady=(8, 2))

        # Duża wartość procentowa
        pct_frame = tk.Frame(card, bg=COLORS["bg_card"])
        pct_frame.pack(fill="x", padx=12, pady=2)
        self.ram_pct_label = tk.Label(pct_frame, text="0%", font=("Segoe UI", 28, "bold"),
                                       bg=COLORS["bg_card"], fg=COLORS["text"])
        self.ram_pct_label.pack(side="left")
        self.ram_summary_label = tk.Label(pct_frame, text="", font=("Segoe UI", 10),
                                           bg=COLORS["bg_card"], fg=COLORS["text_dim"])
        self.ram_summary_label.pack(side="left", padx=(12, 0), pady=(10, 0))

        # Progress bar
        self.ram_bar = ttk.Progressbar(card, length=100, mode="determinate",
                                        style="green.Horizontal.TProgressbar")
        self.ram_bar.pack(fill="x", padx=12, pady=(0, 4))

        # Detale
        details = tk.Frame(card, bg=COLORS["bg_card"])
        details.pack(fill="x", padx=12, pady=(0, 8))

        self.ram_detail_labels = {}
        for i, (key, label) in enumerate([
            ("used", "Używana"), ("free", "Wolna"),
            ("available", "Dostępna"), ("buffers", "Bufory"),
            ("cached", "Cache"), ("shared", "Współdzielona"),
        ]):
            row = i // 2
            col = i % 2
            f = tk.Frame(details, bg=COLORS["bg_card"])
            f.grid(row=row, column=col, sticky="w", padx=(0, 20), pady=1)
            tk.Label(f, text=f"{label}:", font=("Segoe UI", 9),
                     bg=COLORS["bg_card"], fg=COLORS["text_dim"]).pack(side="left")
            lbl = tk.Label(f, text="—", font=("Segoe UI Semibold", 9),
                           bg=COLORS["bg_card"], fg=COLORS["text"])
            lbl.pack(side="left", padx=(4, 0))
            self.ram_detail_labels[key] = lbl

    # ── Karta SWAP ──────────────────────────────────────────────────────────
    def _build_swap_card(self, parent):
        card = tk.Frame(parent, bg=COLORS["bg_card"], highlightbackground=COLORS["border"],
                         highlightthickness=1)
        card.pack(fill="x", padx=4, pady=2)

        tk.Label(card, text="💾 SWAP / PAGEFILE", font=("Segoe UI Semibold", 11),
                 bg=COLORS["bg_card"], fg=COLORS["accent2"]).pack(anchor="w", padx=12, pady=(8, 2))

        bf = tk.Frame(card, bg=COLORS["bg_card"])
        bf.pack(fill="x", padx=12, pady=2)
        self.swap_pct_label = tk.Label(bf, text="0%", font=("Segoe UI", 16, "bold"),
                                        bg=COLORS["bg_card"], fg=COLORS["text"])
        self.swap_pct_label.pack(side="left")
        self.swap_info_label = tk.Label(bf, text="", font=("Segoe UI", 9),
                                         bg=COLORS["bg_card"], fg=COLORS["text_dim"])
        self.swap_info_label.pack(side="left", padx=(10, 0), pady=(4, 0))

        self.swap_bar = ttk.Progressbar(card, length=100, mode="determinate",
                                         style="pointed.Horizontal.TProgressbar")
        self.swap_bar.pack(fill="x", padx=12, pady=(0, 8))

    # ── Karta szczegółów ────────────────────────────────────────────────────
    def _build_details_card(self, parent):
        card = tk.Frame(parent, bg=COLORS["bg_card"], highlightbackground=COLORS["border"],
                         highlightthickness=1)
        card.pack(fill="x", padx=4, pady=2)

        tk.Label(card, text="📊 SZCZEGÓŁY PAMIĘCI", font=("Segoe UI Semibold", 11),
                 bg=COLORS["bg_card"], fg=COLORS["accent2"]).pack(anchor="w", padx=12, pady=(8, 2))

        grid = tk.Frame(card, bg=COLORS["bg_card"])
        grid.pack(fill="x", padx=12, pady=(0, 8))

        self.extra_labels = {}
        items = [
            ("commit", "Commit Charge"),
            ("commit_limit", "Commit Limit"),
            ("total_procs", "Procesów"),
            ("total_threads", "Wątków"),
            ("handles", "Uchwytów (handles)"),
        ]
        for i, (key, label) in enumerate(items):
            f = tk.Frame(grid, bg=COLORS["bg_card"])
            f.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 16), pady=1)
            tk.Label(f, text=f"{label}:", font=("Segoe UI", 9),
                     bg=COLORS["bg_card"], fg=COLORS["text_dim"]).pack(side="left")
            lbl = tk.Label(f, text="—", font=("Segoe UI Semibold", 9),
                           bg=COLORS["bg_card"], fg=COLORS["text"])
            lbl.pack(side="left", padx=(4, 0))
            self.extra_labels[key] = lbl

    # ── Wykres historii ─────────────────────────────────────────────────────
    def _build_chart(self, parent):
        card = tk.Frame(parent, bg=COLORS["bg_card"], highlightbackground=COLORS["border"],
                         highlightthickness=1)
        card.pack(fill="x", padx=4, pady=2)

        tk.Label(card, text="📈 HISTORIA ZUŻYCIA RAM", font=("Segoe UI Semibold", 11),
                 bg=COLORS["bg_card"], fg=COLORS["accent2"]).pack(anchor="w", padx=12, pady=(8, 2))

        self.chart_canvas = tk.Canvas(card, height=120, bg=COLORS["bg_card2"],
                                       highlightthickness=0)
        self.chart_canvas.pack(fill="x", padx=12, pady=(0, 8))

    # ── Przyciski sterujące ─────────────────────────────────────────────────
    def _build_controls(self, parent):
        bf = tk.Frame(parent, bg=COLORS["bg"])
        bf.pack(fill="x", padx=4, pady=4)

        self.auto_btn = ttk.Button(bf, text="⏸ Pauza", command=self._toggle_auto,
                                    style="TButton")
        self.auto_btn.pack(side="left", padx=(0, 4))

        ttk.Button(bf, text="🔄 Odśwież", command=self._do_refresh,
                    style="TButton").pack(side="left", padx=(0, 4))

        ttk.Button(bf, text="📥 Eksport CSV", command=self._export_csv,
                    style="TButton").pack(side="left", padx=(0, 4))

        ttk.Button(bf, text="📂 Otwórz logi", command=self._open_logs,
                    style="TButton").pack(side="left")

        # Interwał
        f2 = tk.Frame(parent, bg=COLORS["bg"])
        f2.pack(fill="x", padx=4, pady=(0, 4))
        tk.Label(f2, text="Interwał (s):", font=("Segoe UI", 9),
                 bg=COLORS["bg"], fg=COLORS["text_dim"]).pack(side="left")
        self.interval_var = tk.StringVar(value="5")
        entry = ttk.Entry(f2, textvariable=self.interval_var, width=5)
        entry.pack(side="left", padx=4)
        entry.bind("<Return>", self._update_interval)
        ttk.Button(f2, text="Ustaw", command=self._update_interval,
                    style="TButton").pack(side="left")

        self.db_info_label = tk.Label(f2, text="", font=("Segoe UI", 8),
                                       bg=COLORS["bg"], fg=COLORS["text_dim"])
        self.db_info_label.pack(side="right")

    # ── Panel procesów ──────────────────────────────────────────────────────
    def _build_process_panel(self, parent):
        header = tk.Frame(parent, bg=COLORS["bg_card"])
        header.pack(fill="x", padx=4, pady=(4, 2))

        tk.Label(header, text="📋 PROCESY", font=("Segoe UI Semibold", 12),
                 bg=COLORS["bg_card"], fg=COLORS["accent2"]).pack(side="left", padx=12, pady=8)

        self.proc_count_label = tk.Label(header, text="", font=("Segoe UI", 9),
                                          bg=COLORS["bg_card"], fg=COLORS["text_dim"])
        self.proc_count_label.pack(side="left", padx=4, pady=8)

        # Wyszukiwarka
        sf = tk.Frame(header, bg=COLORS["bg_card"])
        sf.pack(side="right", padx=12, pady=6)
        tk.Label(sf, text="🔍", bg=COLORS["bg_card"], fg=COLORS["text_dim"]).pack(side="left")
        search_entry = ttk.Entry(sf, textvariable=self.search_var, width=22)
        search_entry.pack(side="left", padx=(4, 8))
        self.search_var.trace_add("write", lambda *_: self._update_process_table())

        ttk.Checkbutton(sf, text="Grupuj", variable=self.show_grouped,
                         command=self._update_process_table).pack(side="left")

        # Treeview
        tree_frame = tk.Frame(parent, bg=COLORS["bg"])
        tree_frame.pack(fill="both", expand=True, padx=4, pady=(0, 4))

        columns = ("pid", "name", "rss", "vms", "percent", "cpu", "threads", "status", "user", "start")
        self.tree = ttk.Treeview(tree_frame, columns=columns, show="headings",
                                  selectmode="browse")

        col_config = {
            "pid":     ("PID", 60, "e"),
            "name":    ("Nazwa procesu", 200, "w"),
            "rss":     ("RAM (RSS)", 100, "e"),
            "vms":     ("RAM (VMS)", 100, "e"),
            "percent": ("% RAM", 65, "e"),
            "cpu":     ("% CPU", 60, "e"),
            "threads": ("Wątki", 55, "e"),
            "status":  ("Status", 75, "w"),
            "user":    ("Użytkownik", 140, "w"),
            "start":   ("Start", 70, "center"),
        }

        for col, (heading, width, anchor) in col_config.items():
            self.tree.heading(col, text=heading,
                              command=lambda c=col: self._sort_tree(c))
            self.tree.column(col, width=width, minwidth=40, anchor=anchor)

        # Scrollbar
        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")

        h_scrollbar = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(xscrollcommand=h_scrollbar.set)
        h_scrollbar.pack(side="bottom", fill="x")

        self.tree.pack(fill="both", expand=True)

        # Podsumowanie na dole
        self.bottom_bar = tk.Frame(parent, bg=COLORS["bg_card2"], height=28)
        self.bottom_bar.pack(fill="x", padx=4, pady=(0, 4))
        self.bottom_bar.pack_propagate(False)
        self.sum_label = tk.Label(self.bottom_bar, text="", font=("Consolas", 9),
                                   bg=COLORS["bg_card2"], fg=COLORS["text_dim"])
        self.sum_label.pack(side="left", padx=12)

    # ═══════════════════════════════════════════════════════════════════════
    #  LOGIKA ODŚWIEŻANIA
    # ═══════════════════════════════════════════════════════════════════════
    def _do_refresh(self):
        """Odświeża wszystkie dane."""
        try:
            mem = collect_memory_data()
            procs = collect_processes()

            # Zapis do bazy i logów
            self.db.save_snapshot(mem, procs)
            self.logger.log(mem, procs)

            self._current_processes = procs

            # Aktualizuj UI
            self._update_ram_card(mem)
            self._update_swap_card(mem)
            self._update_details(mem, procs)
            self._update_process_table()
            self._update_chart()

            snap_count = self.db.get_snapshot_count()
            self.status_label.config(text=f"Auto: {'ON' if self.auto_refresh else 'OFF'}  |  "
                                          f"Co {self.refresh_interval}s")
            self.timestamp_label.config(text=f"🕐 {mem['timestamp']}")
            self.db_info_label.config(text=f"💾 Baza: {snap_count} snapshotów  |  {os.path.basename(DB_PATH)}")

        except Exception as e:
            self.status_label.config(text=f"❌ Błąd: {e}")

        # Zaplanuj następne odświeżenie
        if self.auto_refresh:
            self.root.after(self.refresh_interval * 1000, self._do_refresh)

    def _update_ram_card(self, mem):
        pct = mem["percent"]
        self.ram_pct_label.config(text=f"{pct:.1f}%")
        self.ram_summary_label.config(
            text=f"{format_bytes(mem['used'])} / {format_bytes(mem['total'])}")
        self.ram_bar["value"] = pct

        # Kolor paska w zależności od zużycia
        if pct < 60:
            style = "green.Horizontal.TProgressbar"
            self.ram_pct_label.config(fg=COLORS["green"])
        elif pct < 85:
            style = "orange.Horizontal.TProgressbar"
            self.ram_pct_label.config(fg=COLORS["yellow"])
        else:
            style = "red.Horizontal.TProgressbar"
            self.ram_pct_label.config(fg=COLORS["red"])
        self.ram_bar.config(style=style)

        for key in ["used", "free", "available", "buffers", "cached", "shared"]:
            val = mem.get(key, 0)
            lbl = self.ram_detail_labels.get(key)
            if lbl:
                lbl.config(text=format_bytes(val) if val else "—")

    def _update_swap_card(self, mem):
        pct = mem.get("swap_percent", 0)
        self.swap_pct_label.config(text=f"{pct:.1f}%")
        total = mem.get("swap_total", 0)
        used = mem.get("swap_used", 0)
        if total > 0:
            self.swap_info_label.config(
                text=f"{format_bytes(used)} / {format_bytes(total)}")
        else:
            self.swap_info_label.config(text="Brak SWAP")
        self.swap_bar["value"] = pct

    def _update_details(self, mem, procs):
        commit_used = mem.get("commit_used", 0)
        commit_total = mem.get("commit_total", 0)

        total_threads = sum(p["threads"] for p in procs)

        self.extra_labels["commit"].config(
            text=format_bytes(commit_used) if commit_used else "—")
        self.extra_labels["commit_limit"].config(
            text=format_bytes(commit_total) if commit_total else "—")
        self.extra_labels["total_procs"].config(text=str(len(procs)))
        self.extra_labels["total_threads"].config(text=str(total_threads))

        # Handles (Windows)
        try:
            import ctypes
            perf = psutil.os
            # Prosty sposób - suma z procesów
            handles = 0
            for p in psutil.process_iter(["num_handles"]):
                try:
                    h = p.info.get("num_handles")
                    if h:
                        handles += h
                except Exception:
                    pass
            self.extra_labels["handles"].config(text=f"{handles:,}")
        except Exception:
            self.extra_labels["handles"].config(text="—")

    def _update_process_table(self):
        """Aktualizuje tabelę procesów."""
        procs = self._current_processes
        search = self.search_var.get().lower().strip()

        # Filtruj
        if search:
            procs = [p for p in procs if search in p["name"].lower()
                     or search in str(p["pid"])
                     or search in p["user"].lower()]

        if self.show_grouped.get():
            # Grupowanie po nazwie
            grouped = defaultdict(lambda: {"rss": 0, "vms": 0, "percent": 0,
                                            "cpu": 0, "threads": 0, "count": 0})
            for p in procs:
                g = grouped[p["name"]]
                g["rss"] += p["rss"]
                g["vms"] += p["vms"]
                g["percent"] += p["percent"]
                g["cpu"] += p["cpu"]
                g["threads"] += p["threads"]
                g["count"] += 1

            display = []
            for name, g in grouped.items():
                display.append({
                    "pid": f"x{g['count']}",
                    "name": name,
                    "rss": g["rss"],
                    "vms": g["vms"],
                    "percent": g["percent"],
                    "cpu": g["cpu"],
                    "threads": g["threads"],
                    "status": "—",
                    "user": "—",
                    "start": "—",
                })
            procs = display

        # Sortuj
        sort_key = self.sort_col
        if sort_key in ("rss", "vms", "percent", "cpu", "threads"):
            procs = sorted(procs, key=lambda p: p.get(sort_key, 0), reverse=self.sort_reverse)
        elif sort_key == "pid":
            procs = sorted(procs, key=lambda p: str(p.get("pid", "")),
                           reverse=self.sort_reverse)
        else:
            procs = sorted(procs, key=lambda p: str(p.get(sort_key, "")).lower(),
                           reverse=self.sort_reverse)

        # Wypełnij treeview
        self.tree.delete(*self.tree.get_children())

        total_rss = 0
        for p in procs:
            total_rss += p["rss"]
            self.tree.insert("", "end", values=(
                p["pid"],
                p["name"],
                format_bytes(p["rss"]),
                format_bytes(p["vms"]),
                f"{p['percent']:.1f}%",
                f"{p['cpu']:.1f}%",
                p["threads"],
                p["status"],
                p["user"],
                p.get("start", "?"),
            ))

        self.proc_count_label.config(text=f"({len(procs)} procesów)")
        self.sum_label.config(
            text=f"Łączne zużycie RAM (wyświetlane): {format_bytes(total_rss)}  |  "
                 f"Procesów: {len(procs)}  |  "
                 f"Sortowanie: {self.sort_col} {'▼' if self.sort_reverse else '▲'}")

    def _sort_tree(self, col):
        if self.sort_col == col:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_col = col
            self.sort_reverse = True
        self._update_process_table()

    # ── Wykres ──────────────────────────────────────────────────────────────
    def _update_chart(self):
        history = self.db.get_history(minutes=30)
        canvas = self.chart_canvas
        canvas.delete("all")

        w = canvas.winfo_width() or 380
        h = canvas.winfo_height() or 120
        pad_l, pad_r, pad_t, pad_b = 40, 10, 10, 20

        chart_w = w - pad_l - pad_r
        chart_h = h - pad_t - pad_b

        if chart_w < 50 or chart_h < 30:
            return

        # Siatka
        for i in range(5):
            y = pad_t + (chart_h * i / 4)
            canvas.create_line(pad_l, y, w - pad_r, y, fill=COLORS["chart_grid"], dash=(2, 4))
            pct = 100 - (i * 25)
            canvas.create_text(pad_l - 5, y, text=f"{pct}%", anchor="e",
                               fill=COLORS["text_dim"], font=("Consolas", 7))

        if len(history) < 2:
            canvas.create_text(w / 2, h / 2, text="Zbieranie danych...",
                               fill=COLORS["text_dim"], font=("Segoe UI", 9))
            return

        # Rysuj linię
        points = []
        n = len(history)
        for i, row in enumerate(history):
            x = pad_l + (i / max(n - 1, 1)) * chart_w
            y = pad_t + chart_h - (row[1] / 100.0) * chart_h
            points.append((x, y))

        # Wypełnienie pod linią
        fill_points = list(points) + [
            (pad_l + chart_w, pad_t + chart_h),
            (pad_l, pad_t + chart_h),
        ]
        flat_fill = [coord for p in fill_points for coord in p]
        canvas.create_polygon(flat_fill, fill="#2d2557", outline="", smooth=True)

        # Linia
        flat_line = [coord for p in points for coord in p]
        if len(flat_line) >= 4:
            canvas.create_line(flat_line, fill=COLORS["chart_line"], width=2, smooth=True)

        # Ostatnia wartość
        if points:
            lx, ly = points[-1]
            canvas.create_oval(lx - 3, ly - 3, lx + 3, ly + 3,
                               fill=COLORS["accent"], outline=COLORS["accent2"])
            canvas.create_text(lx - 8, ly - 10, text=f"{history[-1][1]:.1f}%",
                               anchor="e", fill=COLORS["accent2"],
                               font=("Segoe UI Semibold", 8))

        # Etykiety czasu
        if n > 1:
            canvas.create_text(pad_l, h - 4, text=history[0][0][11:16],
                               anchor="w", fill=COLORS["text_dim"], font=("Consolas", 7))
            canvas.create_text(w - pad_r, h - 4, text=history[-1][0][11:16],
                               anchor="e", fill=COLORS["text_dim"], font=("Consolas", 7))

    # ── Akcje przycisków ────────────────────────────────────────────────────
    def _toggle_auto(self):
        self.auto_refresh = not self.auto_refresh
        if self.auto_refresh:
            self.auto_btn.config(text="⏸ Pauza")
            self._do_refresh()
        else:
            self.auto_btn.config(text="▶ Wznów")

    def _update_interval(self, event=None):
        try:
            val = int(self.interval_var.get())
            if val < 1:
                val = 1
            if val > 300:
                val = 300
            self.refresh_interval = val
        except ValueError:
            pass

    def _export_csv(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("Wszystkie", "*.*")],
            initialfile=f"ram_procesy_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f, delimiter=";")
                writer.writerow(["PID", "Nazwa", "RAM (RSS)", "RAM (VMS)",
                                 "% RAM", "% CPU", "Wątki", "Status", "Użytkownik", "Start"])
                for p in sorted(self._current_processes,
                                key=lambda x: x["rss"], reverse=True):
                    writer.writerow([
                        p["pid"], p["name"], format_bytes(p["rss"]),
                        format_bytes(p["vms"]), f"{p['percent']:.1f}%",
                        f"{p['cpu']:.1f}%", p["threads"], p["status"],
                        p["user"], p.get("start", "?"),
                    ])
            messagebox.showinfo("Eksport", f"Zapisano do:\n{path}")
        except Exception as e:
            messagebox.showerror("Błąd", f"Nie udało się zapisać:\n{e}")

    def _open_logs(self):
        os.startfile(LOG_DIR)

    def on_close(self):
        self.auto_refresh = False
        self.db.close()
        self.root.destroy()


# ═══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ═══════════════════════════════════════════════════════════════════════════════
def main():
    root = tk.Tk()
    app = RAMAnalyzerApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
