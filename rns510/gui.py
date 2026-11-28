"""Main window. Layout follows the sketch: car signals, what the radio reports, bus monitor.

All board commands run on one worker thread so the window never freezes
(parking takes 3 s). The worker and the serial reader talk back through a
queue that the window empties ten times a second.
"""
import os
import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

from . import HOME, LOG_DIR, PROFILE_PATH, bap
from .emulator import Emulator, load_profile
from .link import Link, list_ports, open_serial
from .sim import SimBoard

DEMO = "Demo (no board)"

DARK, BG, CARD, BORDER = "#1B1F24", "#ECEEF1", "#FFFFFF", "#D5D9DF"
MUTED, ACCENT, SOFT, GREEN, GREY = "#4A5261", "#1D4ED8", "#F6F7F9", "#14532D", "#4A5261"
UI = "Segoe UI"
MONO = "Consolas"
MONITOR_ROWS = 400


class App(tk.Tk):
    def __init__(self, demo=False):
        super().__init__()
        self.title("RNS 510 Bench Emulator")
        self.geometry("1320x900")
        self.minsize(1040, 700)
        self.configure(bg=BG)

        self.profile = load_profile(PROFILE_PATH)
        self.emu = None
        self.jobs = queue.Queue()
        self.ui = queue.Queue()
        self.capture = []               # (ms since connect, id, data) of every frame from the radio
        self.connected_at = None
        self.last_shown = {}            # monitor: key -> value, for "changes only"
        self.paused = False
        self.closing = False            # the user closed the window, waiting for the radio to park
        self.closed = False

        self._styles()
        self._top_bar()
        body = tk.Frame(self, bg=BG, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        for col, weight in enumerate((10, 11, 14)):
            body.columnconfigure(col, weight=weight, uniform="col")
        body.rowconfigure(0, weight=1)
        self._signals_column(self._column(body, 0, "Car signals"))
        self._radio_column(self._column(body, 1, "What the radio reports"))
        self._monitor_column(self._column(body, 2, "Bus monitor (from the radio)"))
        self._footer()

        threading.Thread(target=self._worker, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll)
        self.after(2000, self._stat_tick)
        self._refresh()
        if demo:
            self.port_var.set(DEMO)
            self._toggle_connection()

    # ---------- building blocks ----------

    def _styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Treeview", font=(MONO, 10), rowheight=24, background=CARD, fieldbackground=CARD,
                        borderwidth=0)
        style.configure("Treeview.Heading", font=(UI, 9), foreground=MUTED, background=CARD, relief="flat")
        style.map("Treeview", background=[("selected", "#DCE6FB")], foreground=[("selected", DARK)])
        style.configure("Volume.Horizontal.TProgressbar", troughcolor=GREY, background="#FFFFFF",
                        bordercolor=DARK, lightcolor="#FFFFFF", darkcolor="#FFFFFF")

    def _button(self, parent, text, command=None, **kw):
        opts = dict(text=text, command=command, font=(UI, 10, "bold"), bg=CARD, fg=DARK, activebackground=SOFT,
                    relief="solid", bd=1, padx=12, pady=7, cursor="hand2")
        opts.update(kw)
        return tk.Button(parent, **opts)

    def _column(self, body, col, heading):
        frame = tk.Frame(body, bg=BG)
        frame.grid(row=0, column=col, sticky="nsew", padx=(0, 16) if col < 2 else 0)
        tk.Label(frame, text=heading.upper(), font=(UI, 8, "bold"), fg=MUTED, bg=BG).pack(anchor="w", pady=(0, 8))
        return frame

    def _card(self, parent, title=None, tag=None, expand=False, bg=CARD):
        card = tk.Frame(parent, bg=bg, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        card.pack(fill="both" if expand else "x", expand=expand, pady=(0, 12))
        if title:
            head = tk.Frame(card, bg=bg)
            head.pack(fill="x", pady=(0, 8))
            tk.Label(head, text=title, font=(UI, 11, "bold"), bg=bg, fg=DARK).pack(side="left")
            if tag:
                tk.Label(head, text=tag, font=(MONO, 9), bg=bg, fg=MUTED).pack(side="right")
        return card

    # ---------- top bar ----------

    def _top_bar(self):
        bar = tk.Frame(self, bg=DARK, padx=18, pady=10)
        bar.pack(fill="x")
        names = tk.Frame(bar, bg=DARK)
        names.pack(side="left")
        tk.Label(names, text="RNS 510 Bench Emulator", font=(UI, 12, "bold"), bg=DARK, fg="#FFFFFF").pack(anchor="w")
        self.sub_label = tk.Label(names, text="Not connected", font=(UI, 9), bg=DARK, fg="#B9C0CA")
        self.sub_label.pack(anchor="w")

        self.park_button = self._button(bar, "Park radio and stop", self._park, bg="#FFFFFF")
        self.park_button.pack(side="right")
        self.connect_button = self._button(bar, "Connect", self._toggle_connection, bg="#2A303A", fg="#FFFFFF",
                                           activebackground="#3A4250", activeforeground="#FFFFFF")
        self.connect_button.pack(side="right", padx=10)
        tk.Label(bar, text=self.profile["name"], font=(UI, 10), bg=DARK, fg="#FFFFFF").pack(side="right", padx=(0, 14))
        tk.Label(bar, text="Profile", font=(UI, 9), bg=DARK, fg="#B9C0CA").pack(side="right", padx=(0, 6))
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(bar, textvariable=self.port_var, width=30, state="readonly",
                                     postcommand=self._fill_ports)
        self.port_box.pack(side="right", padx=(0, 18))
        tk.Label(bar, text="Port", font=(UI, 9), bg=DARK, fg="#B9C0CA").pack(side="right", padx=(0, 6))
        self._fill_ports()

    def _fill_ports(self):
        try:
            ports = [f"{dev}  {desc}" for dev, desc in list_ports()]
        except Exception:
            ports = []
        self.port_box["values"] = ports + [DEMO]
        if not self.port_var.get():
            self.port_var.set(ports[0] if ports else DEMO)

    # ---------- left: car signals ----------

    def _signals_column(self, col):
        card = self._card(col, "Ignition", "0x" + self.profile["ignition"]["frame"])
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x")
        self.ign_buttons = {}
        for i, (state, text) in enumerate((("off", "Off"), ("acc", "ACC"), ("run", "Run"))):
            row.columnconfigure(i, weight=1, uniform="ign")
            b = self._button(row, text, lambda s=state: self._ignition(s), pady=10)
            b.grid(row=0, column=i, sticky="ew", padx=(0, 6) if i < 2 else 0)
            self.ign_buttons[state] = b
        self.ign_hint = tk.Label(card, font=(UI, 9), bg=CARD, fg=MUTED, justify="left", wraplength=300, anchor="w",
                                 text="Off sends the off state for 3 s, then stops every frame so the radio "
                                      "can sleep. ACC and Run wake it again.")
        self.ign_hint.pack(fill="x", pady=(8, 4))
        self.park_var = tk.BooleanVar(value=True)
        tk.Checkbutton(card, text="Park the radio when the app closes or loses the PC", variable=self.park_var,
                       command=self._park_option, font=(UI, 9), bg=CARD, activebackground=CARD, anchor="w",
                       wraplength=290, justify="left").pack(fill="x")

        card = self._card(col)
        tk.Label(card, text="Reverse gear", font=(UI, 11, "bold"), bg=CARD, fg=DARK).pack(side="left")
        self.rev_var = tk.BooleanVar(value=False)
        self.rev_button = tk.Checkbutton(card, text="Off", variable=self.rev_var, indicatoron=False, width=6,
                                         command=self._reverse, font=(UI, 10, "bold"), bg=SOFT, fg=DARK,
                                         selectcolor=ACCENT, relief="solid", bd=1, pady=6, cursor="hand2")
        self.rev_button.pack(side="right")
        tk.Label(card, text="0x" + self.profile["reverse"]["frame"], font=(MONO, 9), bg=CARD,
                 fg=MUTED).pack(side="right", padx=10)

        card = self._card(col, "Illumination (KL58D)", "0x" + self.profile["illumination"]["frame"])
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x")
        self.ill_label = tk.Label(row, text="0%", font=(MONO, 10), bg=CARD, fg=DARK, width=5, anchor="e")
        self.ill_label.pack(side="right")
        self.ill_var = tk.DoubleVar(value=0)
        scale = ttk.Scale(row, from_=0, to=100, variable=self.ill_var,
                          command=lambda v: self.ill_label.config(text=f"{int(float(v))}%"))
        scale.pack(side="left", fill="x", expand=True)
        scale.bind("<ButtonRelease-1>", lambda e: self._illumination())
        scale.bind("<KeyRelease>", lambda e: self._illumination())

        card = self._card(col)
        left = tk.Frame(card, bg=CARD)
        left.pack(side="left")
        tk.Label(left, text="Clock", font=(UI, 11, "bold"), bg=CARD, fg=DARK).pack(anchor="w")
        self.clock_label = tk.Label(left, text="--:--:--", font=(MONO, 17), bg=CARD, fg=DARK)
        self.clock_label.pack(anchor="w")
        self._button(card, "Sync to PC time", self._sync_clock).pack(side="right")

        wheel = self.profile["wheel"]
        card = self._card(col, "Steering wheel buttons", "0x" + wheel["frame"])
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x")
        for i, (key, text) in enumerate((("prev", "Prev"), ("next", "Next"), ("vol_down", "Vol -"),
                                         ("vol_up", "Vol +"))):
            row.columnconfigure(i, weight=1, uniform="wheel")
            b = self._button(row, text, bg=SOFT, pady=11)
            b.grid(row=0, column=i, sticky="ew", padx=(0, 6) if i < 3 else 0)
            code = int(wheel["buttons"][key], 16)
            b.bind("<ButtonPress-1>", lambda e, c=code: self._job(lambda emu: emu.hold_start(c)))
            b.bind("<ButtonRelease-1>", lambda e: self._job(lambda emu: emu.hold_end()))
        tk.Label(card, text="Click for one step. Hold to repeat, like the real button.", font=(UI, 9), bg=CARD,
                 fg=MUTED, anchor="w").pack(fill="x", pady=(8, 6))
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text="Other code", font=(UI, 10), bg=CARD, fg=DARK).pack(side="left")
        self.code_var = tk.StringVar(value="2A")
        tk.Entry(row, textvariable=self.code_var, width=5, font=(MONO, 11), relief="solid", bd=1).pack(
            side="left", padx=8, ipady=5)
        self._button(row, "Press", self._press_code).pack(side="left")

    # ---------- middle: radio status, frames, raw ----------

    def _radio_column(self, col):
        card = tk.Frame(col, bg=DARK, padx=16, pady=14)
        card.pack(fill="x", pady=(0, 12))
        head = tk.Frame(card, bg=DARK)
        head.pack(fill="x")
        self.state_pill = tk.Label(head, text="Not connected", font=(UI, 10, "bold"), bg=GREY, fg="#FFFFFF",
                                   padx=10, pady=3)
        self.state_pill.pack(side="left")
        self.bus_label = tk.Label(head, text="", font=(UI, 9), bg=DARK, fg="#B9C0CA")
        self.bus_label.pack(side="right")
        self.source_label = tk.Label(card, text="", font=(UI, 9), bg=DARK, fg="#B9C0CA", anchor="w")
        self.source_label.pack(fill="x", pady=(12, 0))
        self.title_label = tk.Label(card, text="No data yet", font=(UI, 20, "bold"), bg=DARK, fg="#FFFFFF",
                                    anchor="w")
        self.title_label.pack(fill="x")
        self.sub_title = tk.Label(card, text="", font=(MONO, 10), bg=DARK, fg="#D5D9DF", anchor="w")
        self.sub_title.pack(fill="x")
        row = tk.Frame(card, bg=DARK)
        row.pack(fill="x", pady=(12, 0))
        tk.Label(row, text="Volume", font=(UI, 9), bg=DARK, fg="#B9C0CA").pack(side="left")
        self.vol_label = tk.Label(row, text="-", font=(MONO, 10), bg=DARK, fg="#FFFFFF", width=4, anchor="e")
        self.vol_label.pack(side="right")
        self.vol_bar = ttk.Progressbar(row, maximum=30, style="Volume.Horizontal.TProgressbar")
        self.vol_bar.pack(side="left", fill="x", expand=True, padx=10)

        card = self._card(col, "Frames being sent")
        self.frames_tree = ttk.Treeview(card, columns=("id", "name", "data", "every"), show="headings", height=6,
                                        selectmode="none")
        for name, text, width, anchor in (("id", "ID", 44, "w"), ("name", "Signal", 130, "w"),
                                          ("data", "Data", 170, "w"), ("every", "Every", 60, "e")):
            self.frames_tree.heading(name, text=text, anchor=anchor)
            self.frames_tree.column(name, width=width, anchor=anchor, stretch=name in ("name", "data"))
        self.frames_tree.pack(fill="x")

        card = self._card(col, "Raw frame")
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x")
        self.raw_id = self._field(row, "ID", "571", 5)
        self.raw_data = self._field(row, "Data bytes", "8F 5F 00 09 04 00", 22, expand=True)
        self.raw_ms = self._field(row, "Every (ms)", "500", 6, last=True)
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", pady=(10, 0))
        self._button(row, "Send once", lambda: self._raw(False)).pack(side="left")
        self._button(row, "Add as repeating", lambda: self._raw(True)).pack(side="left", padx=8)

    def _field(self, row, label, value, width, expand=False, last=False):
        box = tk.Frame(row, bg=CARD)
        box.pack(side="left", fill="x", expand=expand, padx=0 if last else (0, 8))
        tk.Label(box, text=label, font=(UI, 9), bg=CARD, fg=MUTED).pack(anchor="w")
        var = tk.StringVar(value=value)
        tk.Entry(box, textvariable=var, width=width, font=(MONO, 11), relief="solid", bd=1).pack(fill="x", ipady=5)
        return var

    # ---------- right: bus monitor ----------

    def _monitor_column(self, col):
        card = self._card(col, expand=True)
        bar = tk.Frame(card, bg=CARD)
        bar.pack(fill="x", pady=(0, 8))
        self.changes_var = tk.BooleanVar(value=True)
        tk.Checkbutton(bar, text="Changes only", variable=self.changes_var, font=(UI, 10), bg=CARD,
                       activebackground=CARD).pack(side="left")
        self._button(bar, "Save capture", self._save_capture).pack(side="right")
        self.pause_button = self._button(bar, "Pause", self._pause)
        self.pause_button.pack(side="right", padx=8)
        wrap = tk.Frame(card, bg=CARD)
        wrap.pack(fill="both", expand=True)
        # Meaning before Data: when the column is narrow the raw bytes are what gets cut
        self.monitor = ttk.Treeview(wrap, columns=("time", "id", "meaning", "data"), show="headings",
                                    selectmode="browse")
        for name, text, width in (("time", "Time", 84), ("id", "ID", 40), ("meaning", "Meaning", 200),
                                  ("data", "Data", 140)):
            self.monitor.heading(name, text=text, anchor="w")
            self.monitor.column(name, width=width, anchor="w", stretch=name == "meaning")
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.monitor.yview)
        self.monitor.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.monitor.pack(side="left", fill="both", expand=True)

    def _footer(self):
        bar = tk.Frame(self, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=18, pady=7)
        bar.pack(fill="x", side="bottom")
        self.counts_label = tk.Label(bar, text="", font=(UI, 9), bg=CARD, fg=MUTED)
        self.counts_label.pack(side="left")
        self.log_label = tk.Label(bar, text="", font=(UI, 9), bg=CARD, fg=MUTED)
        self.log_label.pack(side="right")
        self.message_label = tk.Label(bar, text="", font=(UI, 9, "bold"), bg=CARD, fg="#9A1C1C")
        self.message_label.pack(side="left", padx=24)

    # ---------- worker ----------

    def _worker(self):
        while True:
            job = self.jobs.get()
            try:
                job()
            except Exception as e:      # shown in the footer, the window keeps working
                self.ui.put(("error", str(e)))
            self.ui.put(("refresh",))

    def _job(self, action):
        """Queues action(emulator) for the worker. Ignored while not connected."""
        emu = self.emu
        if emu is None or not emu.connected:
            self._message("Not connected.")
            return
        self._message("")
        self.jobs.put(lambda: action(emu))

    # ---------- actions ----------

    def _toggle_connection(self):
        if self.emu is not None:
            emu, park = self.emu, self.park_var.get()
            self.emu = None
            self.jobs.put(lambda: self._disconnect(emu, park))
            self.connect_button.config(state="disabled", text="Disconnecting")
            return
        choice = self.port_var.get()
        park = self.park_var.get()
        self.connect_button.config(state="disabled", text="Connecting")
        self._message("")
        self.jobs.put(lambda: self._connect(choice, park))

    def _connect(self, choice, park):
        log_path = os.path.join(LOG_DIR, datetime.now().strftime("%Y-%m-%d") + ".log")
        try:
            transport = SimBoard() if choice == DEMO else open_serial(choice.split()[0])
            link = Link(transport, log_path=log_path)
            emu = Emulator(link, self.profile, park_on_loss=park)
            emu.on_entry = lambda entry: self.ui.put(("entry", entry))
            emu.on_event = lambda kind, text: self.ui.put(("event", kind, text))
            try:
                emu.connect()
            except Exception:
                link.close()
                raise
        except Exception as e:
            self.ui.put(("connect_failed", str(e)))
            return
        self.ui.put(("connected", emu, choice, log_path))

    def _disconnect(self, emu, park):
        try:
            emu.disconnect(park=park)
        finally:
            self.ui.put(("disconnected",))

    def _ignition(self, state):
        self._job(lambda emu: emu.set_ignition(state))

    def _park(self):
        self._job(lambda emu: emu.park())

    def _park_option(self):
        enabled = self.park_var.get()
        if self.emu is not None:
            self._job(lambda emu: emu.set_park_on_loss(enabled))

    def _reverse(self):
        on = self.rev_var.get()
        self.rev_button.config(text="On" if on else "Off", fg="#FFFFFF" if on else DARK)
        if self.emu is not None:
            self._job(lambda emu: emu.set_reverse(on))

    def _illumination(self):
        value = int(self.ill_var.get())
        if self.emu is not None:
            self._job(lambda emu: emu.set_illumination(value))

    def _sync_clock(self):
        self._job(lambda emu: emu.sync_clock() if emu.running else None)

    def _press_code(self):
        try:
            code = int(self.code_var.get(), 16)
            if not 0 <= code <= 0xFF:
                raise ValueError
        except ValueError:
            self._message("Code must be two hex digits, 00 to FF.")
            return
        self._job(lambda emu: emu.press(code))

    def _raw(self, repeating):
        try:
            cid = int(self.raw_id.get(), 16)
            data = bytes.fromhex(self.raw_data.get())
            period = int(self.raw_ms.get()) if repeating else 0
            if not 1 <= cid <= 0x7FF or len(data) > 8 or (repeating and not 10 <= period <= 60000):
                raise ValueError
        except ValueError:
            self._message("Raw frame: ID 001 to 7FF, up to 8 hex bytes, period 10 to 60000 ms.")
            return
        if repeating:
            self._job(lambda emu: emu.raw_add(cid, data, period))
        else:
            self._job(lambda emu: emu.raw_send(cid, data))

    def _pause(self):
        self.paused = not self.paused
        self.pause_button.config(text="Resume" if self.paused else "Pause")

    def _save_capture(self):
        if not self.capture:
            self._message("Nothing captured yet.")
            return
        path = filedialog.asksaveasfilename(
            initialdir=LOG_DIR, defaultextension=".txt",
            initialfile=datetime.now().strftime("capture_%Y%m%d_%H%M%S.txt"),
            filetypes=[("CAN capture", "*.txt")])
        if not path:
            return
        # car capture format (see docs/can-signals.md), so tools/bap_decode.py car <file> reads it
        with open(path, "w", encoding="ascii") as f:
            for ms, cid, data in self.capture:
                cells = [f"{b:02X}" for b in data] + ["--"] * (8 - len(data))
                f.write(f"{ms},0x{cid:03X},0,0,{len(data)},{','.join(cells)}\n")
        self._message("")
        self.log_label.config(text=f"Saved {len(self.capture)} frames to {os.path.basename(path)}")

    def _message(self, text):
        self.message_label.config(text=text)

    # ---------- updates ----------

    def _poll(self):
        try:
            while not self.closed:
                self._handle(self.ui.get_nowait())
        except queue.Empty:
            pass
        if self.closed:
            return
        self._live()
        self.after(100, self._poll)

    def _handle(self, item):
        kind = item[0]
        if kind == "entry":
            self._entry(item[1])
        elif kind == "refresh":
            self._refresh()
        elif kind == "error":
            self._message(item[1])
        elif kind == "stat":
            s = item[1]
            self.counts_label.config(text=f"Sent {s.get('tx_ok', 0)}     Not acknowledged {s.get('tx_fail', 0)}"
                                          f"     Received {s.get('rx', 0)}")
        elif kind == "event":
            if item[1] == "LOST":
                self._message("Lost the board: " + item[2])
                self.emu = None
                self._disconnected()
            elif item[1] == "EVT" and item[2] == "WD STOPPED":
                self._message("The board parked the radio by itself.")
            self._refresh()
        elif kind == "connected":
            _, self.emu, choice, log_path = item
            self.connected_at = datetime.now()
            self.capture.clear()
            self.last_shown.clear()
            self.sub_label.config(text=f"Firmware {self.emu.firmware} on {choice.split()[0]}, CAN 100 kbps")
            self.log_label.config(text="Session log: " + os.path.relpath(log_path, HOME))
            self.connect_button.config(state="normal", text="Disconnect")
            # signals chosen before connecting apply at the next Run
            emu, rev, ill = self.emu, self.rev_var.get(), int(self.ill_var.get())
            self.jobs.put(lambda: (emu.set_reverse(rev), emu.set_illumination(ill)))
        elif kind == "connect_failed":
            self.connect_button.config(state="normal", text="Connect")
            messagebox.showerror("Cannot connect", item[1], parent=self)
        elif kind == "disconnected":
            if self.closing:
                self.closed = True
                self.destroy()
            else:
                self._disconnected()

    def _disconnected(self):
        self.sub_label.config(text="Not connected")
        self.connect_button.config(state="normal", text="Connect")
        self.counts_label.config(text="")
        self._refresh()

    def _refresh(self):
        """Ignition buttons and the frame list, after anything changed."""
        emu = self.emu
        state = emu.ignition if emu else "off"
        for name, button in self.ign_buttons.items():
            chosen = emu is not None and name == state
            button.config(bg=ACCENT if chosen else CARD, fg="#FFFFFF" if chosen else DARK,
                          state="disabled" if state == "parking" else "normal")
        self.park_button.config(text="Parking, 3 s" if state == "parking" else "Park radio and stop")
        self.frames_tree.delete(*self.frames_tree.get_children())
        if emu and emu.running:
            for cid, name, data, period in emu.table():
                every = f"{period} ms" if period < 1000 else f"{period / 1000:g} s"
                self.frames_tree.insert("", "end", values=(f"{cid:03X}", name, data, every))

    def _live(self):
        """Things that move on their own: clock, bus age, radio status."""
        emu = self.emu
        running = emu is not None and emu.running
        self.clock_label.config(text=datetime.now().strftime("%H:%M:%S") if running and emu.clock_synced
                                else "--:--:--")
        if emu is None:
            self._status("Not connected", GREY, "", "", "No data yet", "", None)
            return
        age = emu.bus_age()
        radio = emu.radio
        if age is None:
            self._status("No frames yet", GREY, "", "", "No data yet", "", None)
        elif age > 3:
            self._status("Radio asleep", GREY, f"Bus silent for {age:.0f} s", "", "Asleep", "", None)
        else:
            pill, colour = {0: ("Radio on", GREEN), 1: ("Radio off or standby", GREY),
                            2: ("Shutting down", GREY)}.get(radio.display, ("Radio awake", GREY))
            on = radio.display == 0
            self._status(pill, colour, "Bus awake", radio.source if on and radio.source else "",
                         radio.title if on and radio.title else pill, radio.subtitle if on else "",
                         radio.volume if on else None)

    def _status(self, pill, colour, bus, source, title, subtitle, volume):
        self.state_pill.config(text=pill, bg=colour)
        self.bus_label.config(text=bus)
        self.source_label.config(text=source)
        self.title_label.config(text=title)
        self.sub_title.config(text=subtitle)
        self.vol_label.config(text="-" if volume is None else str(volume))
        self.vol_bar["value"] = volume or 0

    def _entry(self, entry):
        if self.connected_at and len(self.capture) < 500000:
            ms = int((entry.time - self.connected_at).total_seconds() * 1000)
            self.capture.append((ms, entry.cid, entry.data))
        if self.paused:
            return
        data = entry.data
        if self.changes_var.get():
            if not entry.complete or self.last_shown.get(entry.key) == entry.value:
                return
            self.last_shown[entry.key] = entry.value
            if entry.cid in bap.RADIO_BAP_IDS:
                data = entry.value      # the whole message, not just its last frame
        text = bap.hexs(data[:8]) + (" ..." if len(data) > 8 else "")
        self.monitor.insert("", 0, values=(entry.time.strftime("%H:%M:%S.%f")[:-5], f"{entry.cid:03X}",
                                           entry.meaning, text))
        rows = self.monitor.get_children()
        if len(rows) > MONITOR_ROWS:
            self.monitor.delete(*rows[MONITOR_ROWS:])

    def _stat_tick(self):
        if self.closed:
            return
        emu = self.emu
        if emu is not None and emu.connected and self.jobs.empty():
            self.jobs.put(lambda: self.ui.put(("stat", emu.stat())))
        self.after(2000, self._stat_tick)

    def _on_close(self):
        if self.closing:
            return
        if self.emu is None:
            self.closed = True
            self.destroy()
            return
        self.closing = True
        if self.park_var.get() and self.emu.running:
            self._message("Parking the radio, closing in 3 s.")
        self._toggle_connection()


def main(demo=False):
    App(demo=demo).mainloop()
