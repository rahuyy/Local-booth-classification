"""Local Windows launcher for the BOOTH wardrobe."""
import os
from pathlib import Path
from queue import Empty, Queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

PROGRAM = Path(__file__).resolve().parent
sys.path.insert(0, str(PROGRAM))
import intake


def checked_folder(path):
    root = Path(path).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("기존 폴더를 선택해 주세요.")
    if root.is_relative_to(PROGRAM):
        raise ValueError("프로그램 폴더와 그 하위 폴더는 옷장으로 사용할 수 없습니다.")
    return root


def settings_path():
    base = os.environ.get("LOCALAPPDATA")
    if not base or not Path(base).is_absolute():
        return None
    path = (Path(base) / "BoothClosetPortable" / "last-folder.txt").resolve()
    return None if path.is_relative_to(PROGRAM) else path


def previous_folder():
    try:
        path = settings_path()
        if path and path.is_file():
            with path.open(encoding="utf-8") as stream:
                last = stream.read(32768).strip()
            if Path(last).is_absolute():
                return str(checked_folder(last))
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def remember(root):
    try:
        path = settings_path()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(root), encoding="utf-8")
    except (OSError, ValueError, RuntimeError):
        pass  # An unavailable settings directory must not block the wardrobe.


def run_job(events, folder, action, online, editor=""):
    """No Tk calls on this thread."""
    def progress(text):
        events.put(("progress", str(text)))

    try:
        root = checked_folder(folder)
        if root != folder:
            raise ValueError("폴더 위치가 바뀌었습니다. 옷장 폴더를 다시 선택해 주세요.")
        if action == "prepare":
            report = intake.prepare(root, progress)
            remember(root)
            title = "옷장 준비 완료"
        elif action == "organize":
            title, report = intake.organize(root, online, progress)
        elif action in ("connect", "disconnect"):
            connect = action == "connect"
            intake.configure_links(root, progress, connect=connect, editor=editor)
            title = "파일 열기 연결 완료" if connect else "연결 해제 완료"
            report = ("ZIP은 Windows 기본 앱으로 열립니다.\nUnity 패키지 열기  ·  "
                      + (editor or "Windows 기본 앱") + "\n" if connect else "")
            report += ("‘옷장 열기’를 눌러 바로 열기 모드를 시작하세요." if connect else "옷장을 새로고침하세요.")
        else:
            raise ValueError("작업을 확인해 주세요.")
        events.put(("done", title, report, root))
    except Exception as exc:
        events.put(("error", str(exc) or "폴더 접근 권한과 파일 상태를 확인해 주세요."))


class Window:
    def __init__(self, win):
        self.win = win
        self.folder = None
        self.running = False
        self.events = Queue()
        self.online = tk.BooleanVar(win, True)
        self.path_text = tk.StringVar(win, "선택한 폴더가 없습니다")
        self.status = tk.StringVar(win, "폴더 선택 대기 중")
        win.title("BOOTH 옷장")
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.configure(background="#f2f5fa")
        win.minsize(600, 490)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        style = ttk.Style(win)
        style.theme_use("clam")
        font = "Malgun Gothic"
        ink, blue, bg = "#172a44", "#185abe", "#f2f5fa"
        style.configure(".", font=(font, 10), background=bg, foreground=ink)
        style.configure("Heading.TLabel", font=(font, 19, "bold"))
        style.configure("Label.TLabel", font=(font, 10, "bold"))
        style.configure("Muted.TLabel", foreground="#495e78", font=(font, 9))
        style.configure("TButton", padding=(12, 8), background="white", borderwidth=1)
        style.map("TButton", background=[("disabled", "#ebeff5"), ("active", "#e2ecfa")],
                  foreground=[("disabled", "#788697")])
        style.configure("Main.TButton", background=blue, foreground="white",
                        font=(font, 11, "bold"), padding=(20, 13))
        style.map("Main.TButton", background=[("disabled", "#dce4ef"), ("active", "#104694")],
                  foreground=[("disabled", "#607089"), ("!disabled", "white")])
        style.configure("Horizontal.TProgressbar", background=blue, troughcolor="#dce4ef")
        frame = ttk.Frame(win, padding=(24, 18, 24, 22))
        frame.grid(sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(9, weight=1)

        def label(row, text, style="TLabel", **kw):
            ttk.Label(frame, text=text, style=style).grid(row=row, column=0, sticky="w", **kw)

        label(0, "BOOTH 옷장", "Heading.TLabel")
        label(1, "빈 폴더나 기존 옷장 폴더를 선택하면 그 안에 옷장과 새 옷 폴더를 준비합니다.",
              "Muted.TLabel", pady=(3, 14))
        location = ttk.Frame(frame)
        location.grid(row=2, column=0, sticky="ew")
        location.columnconfigure(0, weight=1)
        self.path = ttk.Entry(location, textvariable=self.path_text, state="readonly", width=44)
        self.path.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.choose = ttk.Button(location, text="옷장 폴더 선택", command=self.select)
        self.choose.grid(row=0, column=1)
        links = ttk.Frame(frame)
        links.grid(row=3, column=0, sticky="w", pady=(10, 17))
        self.inbox = ttk.Button(links, text="새 옷 폴더 열기", command=lambda: self.open_item(True))
        self.inbox.pack(side="left", padx=(0, 8))
        self.catalog = ttk.Button(links, text="옷장 열기", command=lambda: self.open_item(False))
        self.catalog.pack(side="left")
        self.connect = ttk.Button(links, text="파일 열기 연결", command=self.choose_app)
        self.connect.pack(side="left", padx=8)
        self.disconnect = ttk.Button(links, text="연결 해제", command=self.remove_link)
        self.disconnect.pack(side="left")
        label(4, f"‘{intake.INBOX}’에 파일을 넣고 ‘새 옷 정리’를 누르면 파일을 분류해 옮깁니다.",
              "Label.TLabel")
        actions = ttk.Frame(frame)
        actions.grid(row=5, column=0, sticky="ew", pady=(8, 16))
        actions.columnconfigure(0, weight=1)
        self.lookup = ttk.Checkbutton(actions, variable=self.online,
                                      text="의상 상품 번호로 BOOTH 공개 사진 조회")
        self.lookup.grid(row=0, column=0, sticky="w")
        ttk.Label(actions, text="체크를 해제하면 사진 조회 없이 정리합니다.",
                  style="Muted.TLabel").grid(row=1, column=0, sticky="w", padx=(23, 0))
        self.organize = ttk.Button(actions, text="새 옷 정리", style="Main.TButton",
                                   command=self.start_organize)
        self.organize.grid(row=0, rowspan=2, column=1, sticky="e", padx=(10, 0))
        ttk.Separator(frame).grid(row=6, column=0, sticky="ew")
        self.heading = ttk.Label(frame, textvariable=self.status, style="Label.TLabel",
                                 width=1, anchor="w")
        self.heading.grid(row=7, column=0, sticky="ew", pady=(12, 6))
        self.bar = ttk.Progressbar(frame, mode="determinate", maximum=100)
        self.bar.grid(row=8, column=0, sticky="ew", pady=(0, 9))
        log = ttk.Frame(frame)
        log.grid(row=9, column=0, sticky="nsew")
        log.columnconfigure(0, weight=1)
        log.rowconfigure(0, weight=1)
        self.report = tk.Text(log, height=7, width=64, wrap="word", font=(font, 10),
                              background="white", foreground=ink, relief="flat",
                              padx=12, pady=10, spacing3=3, state="disabled")
        scroll = ttk.Scrollbar(log, command=self.report.yview)
        self.report.configure(yscrollcommand=scroll.set)
        self.report.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.show("먼저 ‘옷장 폴더 선택’을 눌러 주세요.\n프로그램을 실행하는 것만으로 파일이 이동하지 않습니다.")
        self.controls()
        self.choose.focus_set()

    def controls(self):
        for button in (self.choose, self.lookup):
            button.configure(state="disabled" if self.running else "normal")
        for button in (self.inbox, self.catalog, self.organize, self.connect, self.disconnect):
            button.configure(state="normal" if self.folder and not self.running else "disabled")

    def show(self, text):
        self.report.configure(state="normal")
        self.report.delete("1.0", "end")
        self.report.insert("end", str(text))
        self.report.configure(state="disabled")

    def select(self):
        if self.running:
            return
        last = str(self.folder) if self.folder else previous_folder()
        selected = filedialog.askdirectory(
            parent=self.win, title="옷장을 준비할 빈 폴더 또는 기존 옷장 폴더 선택",
            mustexist=True, **({"initialdir": last} if last else {}))
        if not selected:
            return
        try:
            root = checked_folder(selected)
        except (ValueError, OSError, RuntimeError) as exc:
            messagebox.showerror("폴더를 선택할 수 없습니다", str(exc), parent=self.win)
            return
        self.folder = None
        self.path_text.set(str(root))
        self.path.xview_moveto(1)
        self.start(root, "prepare")

    def start_organize(self):
        if self.folder and not self.running:
            self.start(self.folder, "organize")

    def choose_app(self):
        if self.running or not self.folder:
            return
        dialog = tk.Toplevel(self.win)
        dialog.title("파일 열기 연결")
        dialog.transient(self.win)
        dialog.resizable(False, False)
        frame = ttk.Frame(dialog, padding=18)
        frame.pack()
        ttk.Label(frame, text="선택한 옷장의 파일 열기 기능을 현재 Windows 계정에 등록합니다.\n"
                  "ZIP은 Windows 기본 앱으로 열립니다.").pack(anchor="w")
        ttk.Label(frame, text="Unity 패키지를 열 앱을 선택하세요.",
                  style="Label.TLabel").pack(anchor="w", pady=(14, 8))

        def connect(editor=""):
            dialog.destroy()
            self.start(self.folder, "connect", editor)

        def browse():
            editor = filedialog.askopenfilename(parent=dialog, title="Unity 에디터 선택",
                                                filetypes=[("Unity 에디터", "Unity.exe")])
            if not editor:
                return
            if Path(editor).name.lower() != "unity.exe":
                messagebox.showerror("파일 확인", "Unity.exe를 선택하세요.", parent=dialog)
                return
            connect(str(Path(editor)))

        ttk.Button(frame, text="Windows 기본 앱", command=connect).pack(side="left")
        ttk.Button(frame, text="Unity.exe 선택", command=browse).pack(side="left", padx=8)
        cancel = ttk.Button(frame, text="취소", command=dialog.destroy)
        cancel.pack(side="right")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()
        cancel.focus_set()

    def remove_link(self):
        if self.folder and not self.running and messagebox.askyesno(
                "연결 해제", "현재 Windows 계정에서 선택한 옷장의 파일 열기 연결을 해제할까요?",
                parent=self.win, default=messagebox.NO):
            self.start(self.folder, "disconnect")

    def start(self, root, action, editor=""):
        self.running = True
        self.controls()
        self.status.set({"prepare": "옷장 준비 중", "organize": "새 옷 정리 중",
                         "connect": "파일 열기 연결 중", "disconnect": "연결 해제 중"}[action])
        self.show("작업이 끝날 때까지 창을 열어 두세요.")
        self.bar.configure(mode="indeterminate", value=0)
        self.bar.start(15)
        threading.Thread(target=run_job, args=(self.events, root, action, self.online.get(), editor),
                         daemon=False).start()
        self.win.after(80, self.poll)

    def poll(self):
        latest = None
        for _ in range(200):
            try:
                event = self.events.get_nowait()
            except Empty:
                break
            if event[0] == "progress":
                latest = event[1]
                continue
            self.running = False
            self.bar.stop()
            self.bar.configure(mode="determinate", value=100 if event[0] == "done" else 0)
            if event[0] == "done":
                _, title, result, self.folder = event
                self.status.set(title)
                self.show(result)
            else:
                self.status.set("작업을 마치지 못했습니다")
                self.show(event[1])
                if self.folder is None:
                    self.path_text.set("옷장 폴더를 다시 선택해 주세요")
            self.controls()
            return
        if latest:
            self.show(latest)
        self.win.after(80, self.poll)

    def open_item(self, inbox):
        if self.running or self.folder is None:
            return
        try:
            root = checked_folder(self.folder)
            target = root / (intake.INBOX if inbox else intake.APP)
            if not inbox and not target.exists():
                target = root / intake.LEGACY
            if (root != self.folder or target.resolve(strict=True) != target
                    or not (target.is_dir() if inbox else target.is_file())):
                raise ValueError("옷장 경로가 바뀌었습니다. 폴더를 다시 선택해 주세요.")
            if not inbox and target.name == intake.APP:
                intake.file_links.open_catalog(root, target.name)
            else:
                os.startfile(str(target))
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("열 수 없습니다", str(exc), parent=self.win)

    def close(self):
        if self.running:
            messagebox.showinfo("작업 진행 중", "파일 작업이 끝나면 창을 닫을 수 있습니다.", parent=self.win)
        else:
            self.win.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    Window(window)
    window.mainloop()
