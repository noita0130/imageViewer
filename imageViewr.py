#!/usr/bin/env python3
"""
Simple Image Viewer
- Select a root folder (saved to last_path.txt)
- Loads all subfolders into left list
- Double-click folder -> show files (images) as thumbnails on right
- Single-click an item -> open in system file explorer
- Zoom thumbnails with Ctrl+MouseWheel or +/- buttons or slider
"""

import os
import sys
import threading
from pathlib import Path
from PIL import Image, ImageTk
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# Config
LAST_PATH_FILE = "last_path.txt"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tiff"}
THUMB_MIN = 32
THUMB_MAX = 512
DEFAULT_THUMB = 120


def open_in_explorer(path: Path):
    """Open the file or folder in OS file explorer."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))
        elif sys.platform.startswith("darwin"):
            import subprocess
            subprocess.run(["open", str(path)])
        else:
            import subprocess
            subprocess.run(["xdg-open", str(path)])
    except Exception as e:
        messagebox.showerror("Error", f"Cannot open {path}:\n{e}")


class ThumbLabel(ttk.Label):
    """Simple label holding a thumbnail and the filepath."""
    def __init__(self, master, path: Path, thumb_img, text="", *args, **kwargs):
        super().__init__(master, image=thumb_img, text=text, compound="top", *args, **kwargs)
        self.filepath = path
        self.thumb_img = thumb_img  # keep reference


class ImageViewerApp:
    def __init__(self, root):
        self.root = root
        root.title("Simple Image Viewer")
        root.geometry("1000x650")

        self.thumb_size = DEFAULT_THUMB
        self.thumb_cache = {}  # path -> PhotoImage
        self.loading_threads = []

        self._build_ui()
        self.load_last_path()

        # Bind ctrl+wheel for zoom on the thumbnails area
        self.root.bind_all("<Control-MouseWheel>", self.on_ctrl_wheel)  # windows
        self.root.bind_all("<Control-Button-4>", self.on_ctrl_wheel)   # linux wheel up
        self.root.bind_all("<Control-Button-5>", self.on_ctrl_wheel)   # linux wheel down

    def _build_ui(self):
        # Top toolbar
        toolbar = ttk.Frame(self.root)
        toolbar.pack(side="top", fill="x")

        btn_choose = ttk.Button(toolbar, text="폴더 선택", command=self.choose_root)
        btn_choose.pack(side="left", padx=4, pady=4)

        btn_up = ttk.Button(toolbar, text="이전(상위) 폴더", command=self.go_up)
        btn_up.pack(side="left", padx=4, pady=4)

        ttk.Label(toolbar, text="썸네일 크기:").pack(side="left", padx=(10, 2))
        self.size_label = ttk.Label(toolbar, text=str(self.thumb_size))
        self.size_label.pack(side="left")

        btn_minus = ttk.Button(toolbar, text="-", width=3, command=lambda: self.change_thumb(-16))
        btn_minus.pack(side="right", padx=4)
        btn_plus = ttk.Button(toolbar, text="+", width=3, command=lambda: self.change_thumb(+16))
        btn_plus.pack(side="right")

        # main panes
        main_pane = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        main_pane.pack(fill="both", expand=True)

        # Left: folder list
        left_frame = ttk.Frame(main_pane, width=260)
        main_pane.add(left_frame, weight=1)

        lbl = ttk.Label(left_frame, text="폴더 목록 (더블클릭해서 이동, 클릭하면 탐색기에서 열기)")
        lbl.pack(anchor="w", padx=6, pady=4)

        self.folder_list = tk.Listbox(left_frame, activestyle="none")
        self.folder_list.pack(fill="both", expand=True, padx=6, pady=(0,6))
        self.folder_list.bind("<Double-Button-1>", self.on_folder_double)
        self.folder_list.bind("<<ListboxSelect>>", self.on_folder_select)

        # Right: content area (thumbnails)
        right_frame = ttk.Frame(main_pane)
        main_pane.add(right_frame, weight=4)

        # Scrollable canvas for thumbs
        canvas_frame = ttk.Frame(right_frame)
        canvas_frame.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(canvas_frame, background="#f0f0f0")
        self.scroll_y = ttk.Scrollbar(canvas_frame, orient="vertical", command=self.canvas.yview)
        self.scroll_x = ttk.Scrollbar(canvas_frame, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.scroll_y.set, xscrollcommand=self.scroll_x.set)

        self.scroll_y.pack(side="right", fill="y")
        self.scroll_x.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.thumb_container = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.thumb_container, anchor="nw")
        self.thumb_container.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))

        # Bottom: slider for exact size
        bottom = ttk.Frame(self.root)
        bottom.pack(side="bottom", fill="x", padx=6, pady=6)
        self.size_slider = ttk.Scale(bottom, from_=THUMB_MIN, to=THUMB_MAX, orient="horizontal",
                                     command=self.on_slider_change)
        self.size_slider.set(self.thumb_size)
        self.size_slider.pack(fill="x", expand=True)

    def choose_root(self):
        d = filedialog.askdirectory()
        if not d:
            return
        self.root_path = Path(d)
        self.save_last_path(d)
        self.load_folder_list(self.root_path)

    def load_last_path(self):
        if Path(LAST_PATH_FILE).exists():
            try:
                p = Path(LAST_PATH_FILE).read_text(encoding="utf-8").strip()
                if p and Path(p).is_dir():
                    self.root_path = Path(p)
                    self.load_folder_list(self.root_path)
                    return
            except Exception:
                pass
        # default to home
        self.root_path = Path.home()
        self.load_folder_list(self.root_path)

    def save_last_path(self, p):
        try:
            Path(LAST_PATH_FILE).write_text(str(p), encoding="utf-8")
        except Exception as e:
            print("Failed saving last path:", e)

    def load_folder_list(self, root_path: Path):
        self.folder_list.delete(0, tk.END)
        # list only directories (top-level children)
        try:
            entries = sorted([e for e in root_path.iterdir() if e.is_dir()], key=lambda x: x.name.lower())
        except PermissionError:
            messagebox.showerror("Permission denied", f"Cannot access {root_path}")
            return
        # show parent as '..' if not root of filesystem
        if root_path.parent != root_path:
            self.folder_list.insert(tk.END, ".. (상위 폴더)")
        for d in entries:
            self.folder_list.insert(tk.END, d.name)
        # store mapping for index -> path
        self._current_dir = root_path
        self._list_map = {}
        i_offset = 0
        if root_path.parent != root_path:
            self._list_map[0] = root_path.parent
            i_offset = 1
        for idx, d in enumerate(entries):
            self._list_map[idx + i_offset] = d
        # Clear thumbnails area
        self.clear_thumbs()

    def clear_thumbs(self):
        for w in self.thumb_container.winfo_children():
            w.destroy()
        self.thumb_cache.clear()

    def on_folder_double(self, ev):
        sel = self.folder_list.curselection()
        if not sel:
            return
        idx = sel[0]
        target = self._list_map.get(idx)
        if not target:
            return
        # navigate into folder
        if target.is_dir():
            self.load_files_in_folder(target)

    def on_folder_select(self, ev):
        # single selection: open in file explorer
        sel = self.folder_list.curselection()
        if not sel:
            return
        idx = sel[0]
        target = self._list_map.get(idx)
        if target:
            open_in_explorer(target)

    def load_files_in_folder(self, folder: Path):
        """Load files (images first) and display thumbnails."""
        # Optionally you could open in new window; for now we reuse right pane.
        self.current_folder = folder
        # clear old thumbs
        self.clear_thumbs()
        files = sorted(folder.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        # show directories first (so user can navigate deeper)
        # We'll display both directories (as icons) and image files as thumbnails.
        row = 0
        col = 0
        max_cols = max(1, int(self.root.winfo_width() / (self.thumb_size + 20)))
        # create a small frame for each item
        for f in files:
            if f.name.startswith('.'):
                continue
            frame = ttk.Frame(self.thumb_container, width=self.thumb_size+20)
            frame.grid_propagate(False)
            frame.grid(row=row, column=col, padx=6, pady=6, sticky="n")
            if f.is_dir():
                # show folder icon (simple text placeholder) and name
                lbl = ttk.Label(frame, text=f.name, compound="top", width=20, wraplength=self.thumb_size)
                # create a small folder-like image using PIL (simple rectangle) - optional
                folder_img = self._get_folder_icon(self.thumb_size)
                lbl_img = ImageTk.PhotoImage(folder_img)
                lbl.configure(image=lbl_img)
                lbl.image = lbl_img
                lbl.filepath = f
                lbl.bind("<Double-Button-1>", lambda e, p=f: self.load_files_in_folder(p))
                lbl.bind("<Button-1>", lambda e, p=f: open_in_explorer(p))
                lbl.pack(fill="both", expand=True)
            else:
                ext = f.suffix.lower()
                if ext in IMAGE_EXTS:
                    # placeholder then load async
                    placeholder = ttk.Label(frame, text=f.name, compound="top", width=20, wraplength=self.thumb_size)
                    placeholder.pack(fill="both", expand=True)
                    placeholder.filepath = f
                    placeholder.bind("<Button-1>", lambda e, p=f: open_in_explorer(p))
                    placeholder.bind("<Double-Button-1>", lambda e, p=f: open_in_explorer(p))
                    # spawn loader thread
                    t = threading.Thread(target=self._load_thumb_into_label, args=(f, placeholder, self.thumb_size), daemon=True)
                    t.start()
                    self.loading_threads.append(t)
                else:
                    # non-image file: show icon+name but still allow open
                    lbl = ttk.Label(frame, text=f.name, compound="top", width=20, wraplength=self.thumb_size)
                    lbl.filepath = f
                    lbl.bind("<Button-1>", lambda e, p=f: open_in_explorer(p))
                    lbl.pack(fill="both", expand=True)
            col += 1
            if col >= max_cols:
                col = 0
                row += 1
        # update canvas scrollregion
        self.thumb_container.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _load_thumb_into_label(self, path: Path, label_widget: ttk.Label, size: int):
        """Load image thumbnail and set it to the label (in UI thread)."""
        try:
            # Use cache key as (path, size)
            key = (str(path), int(size))
            if key in self.thumb_cache:
                photo = self.thumb_cache[key]
            else:
                with Image.open(path) as im:
                    im.thumbnail((size, size), Image.LANCZOS)
                    photo = ImageTk.PhotoImage(im.copy())
                    self.thumb_cache[key] = photo
            # update label in main thread
            def set_image():
                label_widget.configure(image=photo, text=path.name)
                label_widget.image = photo
                label_widget.filepath = path
            self.root.after(0, set_image)
        except Exception as e:
            # ignore load errors
            print("Thumb load failed:", path, e)

    def _get_folder_icon(self, size):
        """Return a simple PIL Image representing a folder icon (placeholder)."""
        im = Image.new("RGBA", (size, size), (240, 240, 240, 255))
        from PIL import ImageDraw
        d = ImageDraw.Draw(im)
        d.rectangle([size*0.05, size*0.25, size*0.95, size*0.85], fill=(220,180,80))
        d.rectangle([size*0.05, size*0.15, size*0.6, size*0.35], fill=(200,160,60))
        return im

    def change_thumb(self, delta):
        new = max(THUMB_MIN, min(THUMB_MAX, self.thumb_size + delta))
        self.set_thumb_size(new)

    def set_thumb_size(self, new_size):
        if int(new_size) == int(self.thumb_size):
            return
        self.thumb_size = int(new_size)
        self.size_label.config(text=str(self.thumb_size))
        self.size_slider.set(self.thumb_size)
        # reload current folder thumbnails with new size
        if hasattr(self, "current_folder") and self.current_folder:
            # clear cache entries for other sizes? keep cache to allow fast toggles
            self.clear_thumbs()
            self.load_files_in_folder(self.current_folder)

    def on_slider_change(self, v):
        self.set_thumb_size(int(float(v)))

    def on_ctrl_wheel(self, ev):
        # MouseWheel: ev.delta (Windows) positive = up, negative = down
        delta = 0
        if hasattr(ev, "delta") and ev.delta:
            delta = ev.delta
        elif ev.num == 4:
            delta = 120
        elif ev.num == 5:
            delta = -120
        if delta > 0:
            self.change_thumb(+16)
        else:
            self.change_thumb(-16)

    def go_up(self):
        if hasattr(self, "_current_dir") and self._current_dir:
            parent = self._current_dir.parent
            if parent and parent.exists():
                self.load_folder_list(parent)


if __name__ == "__main__":
    root = tk.Tk()
    app = ImageViewerApp(root)
    root.mainloop()
