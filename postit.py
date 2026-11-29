"""Post-it de bureau pour Windows.

Un post-it jaune, sans bordure, qui reste au-dessus des autres fenetres.
Une tache par ligne, une case a cocher par tache, et un mode crayon pour
rayer une tache a la souris ou au stylet. Taches, position et taille sont
sauvegardees dans ``%APPDATA%\\PostIt\\state.json``.

Lancement : ``pythonw postit.py`` (ou double-clic sur ``Lancer Post-it.bat``).
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sys
import tkinter as tk
from pathlib import Path
from typing import Callable
from tkinter import font as tkfont

from shadow import Shadow
from tray import TrayIcon

logger = logging.getLogger(__name__)

MIN_W, MIN_H = 190, 150
DEFAULT_W, DEFAULT_H = 300, 320
KEY_COLOR = "#ff00fe"  # couleur rendue transparente par Windows
INK = "#3b3200"
INK_DONE = "#9a8a3c"
PEN_INK = "#34406b"


# --------------------------------------------------------------------------
# Etat (sans interface) : chargement, sauvegarde, detection du trait de crayon
# --------------------------------------------------------------------------


def state_dir() -> Path:
    """Return the folder holding the saved state.

    Returns
    -------
    Path
        ``$POSTIT_STATE_DIR`` if set (tests), else ``%APPDATA%\\PostIt``.
    """
    override = os.environ.get("POSTIT_STATE_DIR")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "PostIt"


def new_task(text: str = "") -> dict:
    """Return a fresh, not-done task holding ``text`` and no sub-tasks."""
    return {"text": text, "done": False, "stroke": None, "subtasks": []}


def _clean_task(item: dict, nested: bool) -> dict:
    """Return a valid task built from a loaded dict (sub-tasks if ``nested``)."""
    stroke = item.get("stroke")
    points = None
    if isinstance(stroke, list):
        points = [
            [int(p[0]), int(p[1])]
            for p in stroke
            if isinstance(p, (list, tuple))
            and len(p) == 2
            and all(isinstance(v, (int, float)) for v in p)
        ]
        if len(points) < 2:
            points = None
    subs = item.get("subtasks") if nested else None
    return {
        "text": str(item.get("text", "")).replace("\n", " "),
        "done": bool(item.get("done", False)),
        "stroke": points,
        "subtasks": [
            _clean_task(sub, nested=False)
            for sub in (subs if isinstance(subs, list) else [])
            if isinstance(sub, dict) and str(sub.get("text", "")).strip()
        ],
    }


def tasks_as_text(tasks: list[dict]) -> str:
    """Format tasks (and their sub-tasks) as plain text for the clipboard.

    Parameters
    ----------
    tasks : list of dict
        Tasks as stored in the state; empty ones are skipped.

    Returns
    -------
    str
        One ``[x] text`` or ``[ ] text`` line per task, sub-tasks indented
        by four spaces.

    Examples
    --------
    >>> tasks_as_text([dict(new_task("a"), done=True), new_task("b")])
    '[x] a\n[ ] b'
    """
    lines = []
    for task in tasks:
        if not task["text"]:
            continue
        lines.append(f"[{'x' if task['done'] else ' '}] {task['text']}")
        for sub in task["subtasks"]:
            if sub["text"]:
                lines.append(f"    [{'x' if sub['done'] else ' '}] {sub['text']}")
    return "\n".join(lines)


def sync_parent_done(task: dict) -> bool:
    """Make a task's ``done`` follow its sub-tasks.

    A task with at least one non-empty sub-task is done exactly when all of
    them are done. A task without sub-tasks is left untouched.

    Parameters
    ----------
    task : dict
        Task with a ``subtasks`` list; modified in place.

    Returns
    -------
    bool
        True if ``task["done"]`` changed.

    Examples
    --------
    >>> t = new_task("parent")
    >>> t["subtasks"] = [dict(new_task("a"), done=True)]
    >>> sync_parent_done(t), t["done"]
    (True, True)
    """
    subs = [sub for sub in task["subtasks"] if sub["text"]]
    if not subs:
        return False
    done = all(sub["done"] for sub in subs)
    if done == task["done"]:
        return False
    task["done"] = done
    if not done:
        task["stroke"] = None
    return True


def normalize_state(raw: object) -> dict:
    """Turn any loaded JSON value into a valid state dict.

    Parameters
    ----------
    raw : object
        Value decoded from ``state.json`` (possibly malformed).

    Returns
    -------
    dict
        Keys ``x``, ``y`` (int or None), ``w``, ``h`` (int, pixels),
        ``topmost`` and ``desktop`` (bool, never both true) and ``tasks``
        (non-empty list of task dicts with
        ``text``, ``done``, ``stroke``, ``subtasks``).
    """
    data = raw if isinstance(raw, dict) else {}

    def _int(value: object, default: int | None) -> int | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        return int(value)

    desktop = bool(data.get("desktop", False))
    topmost = bool(data.get("topmost", True)) and not desktop
    raw_tasks = data.get("tasks")
    tasks = [
        _clean_task(item, nested=True)
        for item in (raw_tasks if isinstance(raw_tasks, list) else [])
        if isinstance(item, dict)
    ]
    return {
        "x": _int(data.get("x"), None),
        "y": _int(data.get("y"), None),
        "w": max(MIN_W, _int(data.get("w"), DEFAULT_W) or DEFAULT_W),
        "h": max(MIN_H, _int(data.get("h"), DEFAULT_H) or DEFAULT_H),
        "topmost": topmost,
        "desktop": desktop,
        "tasks": tasks or [new_task()],
    }


def load_state(path: Path) -> dict:
    """Load the saved state, falling back to defaults if missing or broken.

    Parameters
    ----------
    path : Path
        Location of ``state.json``.

    Returns
    -------
    dict
        A valid state (see :func:`normalize_state`).
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = None
    except (OSError, ValueError) as exc:
        logger.warning("etat illisible (%s), valeurs par defaut", exc)
        raw = None
    return normalize_state(raw)


def save_state(path: Path, state: dict) -> None:
    """Write ``state`` to ``path`` atomically (temp file then replace).

    Parameters
    ----------
    path : Path
        Location of ``state.json``; parent folders are created.
    state : dict
        State as returned by :func:`normalize_state`.

    Raises
    ------
    OSError
        If the folder or file cannot be written.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def pick_struck_row(
    points: list[tuple[float, float]],
    rows: list[tuple[float, float, float, float] | None],
) -> int | None:
    """Find which task line a pencil stroke crosses out.

    The stroke is assigned to the line containing most of its points, and
    counts as a strike only if it covers at least half of that line's text
    width (and at least 12 px).

    Parameters
    ----------
    points : list of (x, y)
        Stroke points in canvas pixels.
    rows : list of (left, top, right, bottom) or None
        Text bounding box of each task; ``None`` for lines that cannot be
        struck (empty or scrolled out of view).

    Returns
    -------
    int or None
        Index of the struck line, or None if the stroke strikes nothing.

    Examples
    --------
    >>> pick_struck_row([(10, 15), (60, 16), (110, 14)], [(10, 10, 110, 22)])
    0
    """
    if len(points) < 2:
        return None
    best, best_count = None, 0
    for i, box in enumerate(rows):
        if box is None:
            continue
        count = sum(1 for _, y in points if box[1] <= y <= box[3])
        if count > best_count:
            best, best_count = i, count
    if best is None or best_count * 2 < len(points):
        return None
    left, top, right, bottom = rows[best]
    xs = [x for x, y in points if top <= y <= bottom]
    overlap = min(max(xs), right) - max(min(xs), left)
    width = right - left
    if width <= 0 or overlap < 12 or overlap < 0.5 * width:
        return None
    return best


# --------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------


def _lerp_color(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> str:
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


class PostIt:
    """The sticky-note window.

    Parameters
    ----------
    root : tk.Tk
        Tk root window; it is made borderless and transparent around the note.
    path : Path
        ``state.json`` location used for loading and saving.
    """

    allow_subs = True
    placeholder = "Écris une tâche…"

    def __init__(self, root: tk.Tk, path: Path) -> None:
        self.path = Path(path)
        state = load_state(self.path)
        self.subnotes: dict[int, SubNote] = {}
        self._setup(
            root,
            state["tasks"],
            state["topmost"],
            lambda: self._initial_geometry(state),
        )
        root.title("Post-it")
        self.desktop = state["desktop"]
        root.after(150, self._apply_pin)
        self.tray: TrayIcon | None = None
        self._tray_events: list[str] = []
        try:
            self.tray = TrayIcon(
                Path(__file__).with_name("postit.ico"),
                "Post-it : clic pour afficher ou masquer",
                lambda: self._tray_events.append("left"),
                lambda: self._tray_events.append("right"),
            )
            self._tray_job = root.after(80, self._poll_tray)
        except OSError:
            logger.exception("icone de notification indisponible")

    def _setup(
        self,
        window: tk.Tk | tk.Toplevel,
        tasks: list[dict],
        topmost: bool,
        geometry: Callable[[], str],
    ) -> None:
        """Build the note (canvas, bindings, shadow) inside ``window``."""
        self.root = root = window
        self.tasks = tasks
        self.topmost = topmost
        self.desktop = False  # epingle en arriere-plan
        self._back_job: str | None = None
        self.pencil = False
        self.hidden = False
        self.cur = len(self.tasks) - 1
        self.pos = len(self.tasks[self.cur]["text"])
        self.anchor: int | None = None  # autre bout de la selection
        self.scroll = 0.0
        self.content_h = 0.0
        self.rows: list[dict] = []
        self._drag: dict | None = None
        self._save_job: str | None = None
        self.more = {"up": False, "down": False}

        self.s = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self.M = self.px(10)  # marge transparente a droite et en bas
        self.HDR = self.px(26)
        self.F = self.px(26)  # coin replie
        self.PAD = self.px(10)
        self.BOX = self.px(14)
        self.TX = self.PAD + self.BOX + self.px(8)
        self.SUBW = self.px(46)  # colonne de l'icone des sous-taches

        self.font = tkfont.Font(family="Segoe Print", size=11)
        self.font_done = tkfont.Font(family="Segoe Print", size=11, overstrike=1)
        self.icon_font = tkfont.Font(family="Segoe MDL2 Assets", size=10)
        self.small_font = tkfont.Font(family="Segoe UI", size=8)
        self.line_h = self.font.metrics("linespace")

        root.overrideredirect(True)
        root.configure(bg=KEY_COLOR)
        root.attributes("-transparentcolor", KEY_COLOR)
        root.attributes("-topmost", self.topmost)
        self.canvas = tk.Canvas(
            root,
            bg=KEY_COLOR,
            highlightthickness=0,
            bd=0,
            insertbackground=INK,
            insertwidth=self.px(2),
            selectbackground="#e9b62f",
            selectforeground=INK,
            selectborderwidth=0,
        )
        self.canvas.pack(fill="both", expand=True)

        root.geometry(geometry())

        c = self.canvas
        c.bind("<Configure>", lambda e: self.redraw())
        c.bind("<Button-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", self.on_release)
        c.bind("<Motion>", self.on_hover)
        c.bind("<Button-3>", self.on_menu)
        c.bind("<MouseWheel>", self.on_wheel)
        c.bind("<Key>", self.on_key)
        c.bind("<Control-v>", self.on_paste)
        c.bind("<Control-c>", lambda e: self.copy())
        c.bind("<Control-x>", lambda e: self.cut())
        c.bind("<Control-a>", lambda e: self.select_line())
        c.bind("<Double-Button-1>", self.on_double_click)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(50, self._take_focus)

        self.shadow: Shadow | None = None
        try:
            self.shadow = Shadow(self.px(16), (self.px(2), self.px(7)), 0.4)
        except OSError:
            logger.exception("ombre indisponible")
        for sequence in ("<Configure>", "<Map>"):
            root.bind(sequence, lambda e: self.sync_shadow(), add="+")
        root.bind("<FocusIn>", lambda e: self._apply_pin(), add="+")

    # ---- geometrie ------------------------------------------------------

    def px(self, n: float) -> int:
        """Scale a 96-dpi pixel length to the screen's DPI."""
        return int(round(n * self.s))

    def _initial_geometry(self, state: dict) -> str:
        w = max(self.px(MIN_W), state["w"])
        h = max(self.px(MIN_H), state["h"])
        if state["x"] is None or state["y"] is None:
            w, h = self.px(DEFAULT_W), self.px(DEFAULT_H)
            x = self.root.winfo_screenwidth() - w - self.px(24)
            y = self.px(24)
        else:
            try:
                gm = ctypes.windll.user32.GetSystemMetrics
                vx, vy, vw, vh = gm(76), gm(77), gm(78), gm(79)
            except (AttributeError, OSError):
                vx, vy = 0, 0
                vw, vh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            x = min(max(state["x"], vx), vx + vw - self.px(80))
            y = min(max(state["y"], vy), vy + vh - self.px(80))
        return f"{w}x{h}+{x}+{y}"

    def sync_shadow(self) -> None:
        """Move the soft shadow under the paper, just behind the window."""
        if self.shadow is None or self.hidden:
            return
        pw, ph = self._paper()
        try:
            owner = ctypes.windll.user32.GetAncestor(self.root.winfo_id(), 2)
            self.shadow.place(
                owner, self.root.winfo_rootx(), self.root.winfo_rooty(), pw, ph
            )
        except OSError:
            logger.exception("ombre desactivee")
            self.shadow.destroy()
            self.shadow = None

    def _paper(self) -> tuple[int, int]:
        return (
            self.canvas.winfo_width() - self.M,
            self.canvas.winfo_height() - self.M,
        )

    def _body(self) -> tuple[int, int]:
        return self.HDR + self.px(8), self._paper()[1] - self.F // 2

    def _buttons(self) -> dict[str, tuple[int, int]]:
        pw, _ = self._paper()
        cy = self.HDR // 2
        return {
            "close": (pw - self.px(16), cy),
            "pin": (pw - self.px(42), cy),
            "pencil": (pw - self.px(68), cy),
        }

    def _button_at(self, x: int, y: int) -> str | None:
        r = self.px(12)
        for name, (bx, by) in self._buttons().items():
            if abs(x - bx) <= r and abs(y - by) <= r:
                return name
        return None

    def _in_fold(self, x: int, y: int) -> bool:
        pw, ph = self._paper()
        return x >= pw - self.F and y >= ph - self.F

    def _row_at(self, y: int) -> int | None:
        for i, row in enumerate(self.rows):
            if row["visible"] and row["top"] <= y <= row["bottom"]:
                return i
        return None

    # ---- dessin ---------------------------------------------------------

    def redraw(self) -> None:
        """Redraw the whole note (paper, header, tasks)."""
        self.draw_paper()
        self.draw_header()
        self.render()

    def draw_paper(self) -> None:
        """Draw shadow, gradient paper and folded corner."""
        c = self.canvas
        c.delete("paper")
        pw, ph = self._paper()
        if pw < 20 or ph < 20:
            return
        F = self.F
        shape = [0, 0, pw, 0, pw, ph - F, pw - F, ph, 0, ph]

        top, bottom = (255, 248, 166), (249, 222, 92)
        hdr_top, hdr_bottom = (250, 226, 104), (244, 211, 76)
        for y in range(ph):
            if y < self.HDR:
                color = _lerp_color(hdr_top, hdr_bottom, y / self.HDR)
            else:
                color = _lerp_color(top, bottom, (y - self.HDR) / max(1, ph - self.HDR))
            x_end = pw if y <= ph - F else pw - (y - (ph - F))
            c.create_line(0, y, x_end, y, fill=color, tags="paper")
        c.create_line(0, self.HDR, pw, self.HDR, fill="#e2c040", tags="paper")

        # coin replie : ombre sous le rabat, puis le rabat
        d = self.px(3)
        c.create_polygon(
            pw - F - d,
            ph,
            pw - F - d,
            ph - F - d,
            pw,
            ph - F - d,
            pw,
            ph - F,
            pw - F,
            ph,
            fill="#e3bf3a",
            outline="",
            tags="paper",
        )
        c.create_polygon(
            pw - F,
            ph,
            pw,
            ph - F,
            pw - F,
            ph - F,
            fill="#fdf2a8",
            outline="#cfae2c",
            tags="paper",
        )
        c.create_polygon(shape, fill="", outline="#dcb936", tags="paper")
        c.tag_lower("paper")

    def draw_header(self) -> None:
        """Draw the header buttons (pencil, pin, close)."""
        c = self.canvas
        c.delete("hdr")
        r = self.px(11)
        glyphs = {"pencil": "", "pin": "", "close": ""}
        pinned = self.topmost or self.desktop
        active = {"pencil": self.pencil, "pin": pinned, "close": False}
        for name, (bx, by) in self._buttons().items():
            if active[name]:
                c.create_oval(
                    bx - r,
                    by - r,
                    bx + r,
                    by + r,
                    fill="#c79d1c" if name == "pin" and self.desktop else "#fff6b8",
                    outline="#c9a52a",
                    tags="hdr",
                )
            color = "#b8322a" if (name == "pencil" and self.pencil) else "#6b5a10"
            if name == "pin" and self.desktop:
                color = "#fffbe0"
            elif name == "pin" and not self.topmost:
                color = "#b79d3a"
            c.create_text(
                bx, by, text=glyphs[name], font=self.icon_font, fill=color, tags="hdr"
            )
        title = "Crayon : rayez une ligne" if self.pencil else self.title_text()
        if title:
            leftmost = min(bx for bx, _ in self._buttons().values())
            limit = leftmost - self.px(16) - self.PAD
            while len(title) > 2 and self.small_font.measure(title) > limit:
                title = title[:-2] + "…"
            c.create_text(
                self.PAD,
                self.HDR // 2,
                anchor="w",
                text=title,
                fill="#8a5a10",
                font=self.small_font,
                tags="hdr",
            )

    def title_text(self) -> str:
        """Return the text shown at the left of the header (none here)."""
        return ""

    def render(self, ensure: bool = True) -> None:
        """Lay out and draw the task lines.

        Parameters
        ----------
        ensure : bool, default True
            Scroll so the edited line is visible, redrawing once if needed.
        """
        c = self.canvas
        c.delete("row")
        pw, _ = self._paper()
        body_top, body_bottom = self._body()
        wrap = pw - self.TX - self.PAD - (self.SUBW if self.allow_subs else 0)
        wrap = max(self.px(40), wrap)
        gap = self.px(4)
        self.rows = []
        y = body_top - self.scroll
        for task in self.tasks:
            struck = task["done"] and task["stroke"]
            tid = c.create_text(
                self.TX,
                y,
                text=task["text"],
                anchor="nw",
                width=wrap,
                font=self.font_done if (task["done"] and not struck) else self.font,
                fill=INK_DONE if task["done"] else INK,
                tags="row",
            )
            box = c.bbox(tid)
            h = max(self.line_h, (box[3] - box[1]) if box else 0)
            top, bottom = y, y + h
            visible = top >= body_top - 1 and bottom <= body_bottom + 1
            row = {
                "top": top,
                "bottom": bottom,
                "visible": visible,
                "tid": None,
                "box": None,
            }
            if not visible:
                c.delete(tid)
            else:
                row["tid"] = tid
                if task["text"] and box:
                    row["box"] = (box[0], top, box[2], bottom)
                cy = top + (self.line_h - self.BOX) / 2
                c.create_rectangle(
                    self.PAD,
                    cy,
                    self.PAD + self.BOX,
                    cy + self.BOX,
                    fill="#fffbe0",
                    outline="#8a7422",
                    tags="row",
                )
                if self.allow_subs and task["text"]:
                    self._draw_sub_icon(task, top, pw)
                if task["done"]:
                    b = self.BOX
                    c.create_line(
                        self.PAD + b * 0.2,
                        cy + b * 0.55,
                        self.PAD + b * 0.42,
                        cy + b * 0.78,
                        self.PAD + b * 0.85,
                        cy + b * 0.2,
                        fill="#2e7d32",
                        width=self.px(2),
                        capstyle="round",
                        joinstyle="round",
                        tags="row",
                    )
                if struck:
                    flat = [
                        v
                        for px_, py_ in task["stroke"]
                        for v in (self.TX + px_, top + py_)
                    ]
                    c.create_line(
                        *flat,
                        fill=PEN_INK,
                        width=self.px(2),
                        smooth=True,
                        capstyle="round",
                        tags="row",
                    )
            self.rows.append(row)
            y = bottom + gap
        self.content_h = y + self.scroll - body_top

        if (
            len(self.tasks) == 1
            and not self.tasks[0]["text"]
            and self.rows[0]["visible"]
        ):
            c.create_text(
                self.TX + self.px(4),
                self.rows[0]["top"],
                anchor="nw",
                text=self.placeholder,
                font=self.font,
                fill="#cdb650",
                tags="row",
            )

        max_scroll = max(0.0, self.content_h - (body_bottom - body_top))
        if ensure:
            cur = self.rows[self.cur]
            target = self.scroll
            if cur["top"] < body_top:
                target -= body_top - cur["top"]
            elif cur["bottom"] > body_bottom:
                target += cur["bottom"] - body_bottom
            target = min(max(0.0, target), max_scroll)
            if abs(target - self.scroll) > 0.5:
                self.scroll = target
                self.render(ensure=False)
                return
        tid = self.rows[self.cur]["tid"]
        c.select_clear()
        if tid is not None and not self.pencil:
            c.focus(tid)
            c.icursor(tid, self.pos)
            span = self._selection()
            if span is not None:
                c.select_from(tid, span[0])
                c.select_to(tid, span[1] - 1)
        else:
            c.focus("")
        self._draw_scroll_arrows(body_top, body_bottom)
        c.tag_raise("hdr")
        for note in list(self.subnotes.values()):
            if any(task is note.task for task in self.tasks):
                note.draw_header()  # le titre suit le texte de la tache
            else:
                note.close()  # la tache a ete supprimee

    def _sub_icon_x(self) -> int:
        return self._paper()[0] - self.PAD - self.px(8)

    def _draw_sub_icon(self, task: dict, top: float, pw: int) -> None:
        """Draw the sub-task notebook icon (and its done/total count)."""
        c = self.canvas
        subs = [sub for sub in task["subtasks"] if sub["text"]]
        x, cy = self._sub_icon_x(), top + self.line_h / 2
        used = bool(subs) or id(task) in self.subnotes
        c.create_text(
            x,
            cy,
            text="\ue70b",
            font=self.icon_font,
            fill="#6b5a10" if used else "#cdb650",
            tags="row",
        )
        if subs:
            done = sum(1 for sub in subs if sub["done"])
            c.create_text(
                x - self.px(11),
                cy,
                anchor="e",
                text=f"{done}/{len(subs)}",
                font=self.small_font,
                fill="#8a7422",
                tags="row",
            )

    def _on_sub_icon(self, x: int, y: int) -> int | None:
        """Return the row whose sub-task icon is at ``(x, y)``, if any."""
        if not self.allow_subs or x < self._sub_icon_x() - self.px(12):
            return None
        i = self._row_at(y)
        return i if i is not None and self.tasks[i]["text"] else None

    def _arrow_centers(self) -> dict[str, tuple[int, int]]:
        pw, ph = self._paper()
        return {
            "up": (pw // 2, self.HDR + self.px(12)),
            "down": (pw // 2, ph - self.px(12)),
        }

    def _draw_scroll_arrows(self, body_top: float, body_bottom: float) -> None:
        """Draw an up/down arrow only where tasks continue out of view."""
        self.more = {
            "up": any(r["top"] < body_top - 1 for r in self.rows),
            "down": any(r["bottom"] > body_bottom + 1 for r in self.rows),
        }
        c = self.canvas
        r, a = self.px(9), self.px(4)
        for name, (cx, cy) in self._arrow_centers().items():
            if not self.more[name]:
                continue
            d = a // 2 if name == "down" else -(a // 2)
            c.create_oval(
                cx - r,
                cy - r,
                cx + r,
                cy + r,
                fill="#fff6b8",
                outline="#c9a52a",
                tags="row",
            )
            c.create_line(
                cx - a,
                cy - d,
                cx,
                cy + d,
                cx + a,
                cy - d,
                fill="#6b5a10",
                width=self.px(2),
                capstyle="round",
                joinstyle="round",
                tags="row",
            )

    def _scroll_arrow_at(self, x: int, y: int) -> str | None:
        r = self.px(12)
        for name, (cx, cy) in self._arrow_centers().items():
            if self.more[name] and abs(x - cx) <= r and abs(y - cy) <= r:
                return name
        return None

    def scroll_by(self, step: float) -> None:
        """Scroll the task list by ``step`` pixels (positive = down)."""
        body_top, body_bottom = self._body()
        max_scroll = max(0.0, self.content_h - (body_bottom - body_top))
        self.scroll = min(max(0.0, self.scroll + step), max_scroll)
        self.render(ensure=False)

    # ---- souris ---------------------------------------------------------

    def _take_focus(self) -> None:
        self.root.focus_force()
        self.canvas.focus_set()

    def on_hover(self, event: tk.Event) -> None:
        x, y = event.x, event.y
        if self._button_at(x, y) or self._scroll_arrow_at(x, y):
            cursor = "hand2"
        elif self._in_fold(x, y):
            cursor = "size_nw_se"
        elif y < self.HDR:
            cursor = "fleur"
        elif self.pencil:
            cursor = "pencil"
        elif x < self.TX - self.px(4) or self._on_sub_icon(x, y) is not None:
            cursor = "hand2"
        else:
            cursor = "xterm"
        self.canvas.configure(cursor=cursor)

    def on_press(self, event: tk.Event) -> None:
        self._take_focus()
        x, y = event.x, event.y
        button = self._button_at(x, y)
        if button == "close":
            self.close()
        elif button == "pin":
            self.cycle_pin()
        elif button == "pencil":
            self.toggle_pencil()
        elif self._scroll_arrow_at(x, y):
            step = self.px(60)
            self.scroll_by(step if self._scroll_arrow_at(x, y) == "down" else -step)
        elif self._in_fold(x, y):
            self._drag = {
                "kind": "resize",
                "sx": event.x_root,
                "sy": event.y_root,
                "w": self.root.winfo_width(),
                "h": self.root.winfo_height(),
            }
        elif y < self.HDR:
            self._drag = {
                "kind": "move",
                "ox": event.x_root - self.root.winfo_x(),
                "oy": event.y_root - self.root.winfo_y(),
            }
        elif self.pencil:
            line = self.canvas.create_line(
                x,
                y,
                x + 1,
                y,
                fill=PEN_INK,
                width=self.px(2),
                capstyle="round",
                tags="row",
            )
            self._drag = {"kind": "draw", "points": [(x, y)], "line": line}
        else:
            self._click_body(x, y)

    def _click_body(self, x: int, y: int) -> None:
        i = self._row_at(y)
        if i is None:
            self.cur = len(self.tasks) - 1
            self.pos = len(self.tasks[self.cur]["text"])
        elif x < self.TX - self.px(4):
            self.toggle_done(i)
            return
        elif self._on_sub_icon(x, y) is not None:
            self.open_sub(i)
            return
        else:
            self.cur = i
            self.pos = self.canvas.index(self.rows[i]["tid"], f"@{x},{y}")
            self._drag = {"kind": "select", "anchor": self.pos}
        self.anchor = None
        self.render()

    def on_double_click(self, event: tk.Event) -> None:
        """Select the whole line under the pointer.

        Anywhere else (buttons, checkbox, header, corner) the second click
        of a quick pair is handled as an ordinary click.
        """
        x, y = event.x, event.y
        i = self._row_at(y)
        on_text = (
            not self.pencil
            and i is not None
            and x >= self.TX - self.px(4)
            and self._on_sub_icon(x, y) is None
            and self._scroll_arrow_at(x, y) is None
            and not self._in_fold(x, y)
        )
        if not on_text:
            self.on_press(event)
            return
        self.cur = i
        self.select_line()

    def on_drag(self, event: tk.Event) -> None:
        d = self._drag
        if d is None:
            return
        if d["kind"] == "move":
            self.root.geometry(f"+{event.x_root - d['ox']}+{event.y_root - d['oy']}")
        elif d["kind"] == "resize":
            w = max(self.px(MIN_W), d["w"] + event.x_root - d["sx"])
            h = max(self.px(MIN_H), d["h"] + event.y_root - d["sy"])
            self.root.geometry(f"{w}x{h}")
        elif d["kind"] == "select":
            tid = self.rows[self.cur]["tid"]
            if tid is not None:
                self.pos = self.canvas.index(tid, f"@{event.x},{event.y}")
                self.anchor = d["anchor"]
                self.render(ensure=False)
        else:
            lx, ly = d["points"][-1]
            if abs(event.x - lx) + abs(event.y - ly) >= self.px(3):
                d["points"].append((event.x, event.y))
                flat = [v for p in d["points"] for v in p]
                self.canvas.coords(d["line"], *flat)

    def on_release(self, event: tk.Event) -> None:
        d, self._drag = self._drag, None
        if d is None:
            return
        if d["kind"] == "select":
            return
        if d["kind"] == "draw":
            self._finish_stroke(d["points"])
        self.schedule_save()

    def _finish_stroke(self, points: list[tuple[int, int]]) -> None:
        boxes = [row["box"] for row in self.rows]
        i = pick_struck_row(points, boxes)
        if i is not None:
            top = self.rows[i]["top"]
            self.tasks[i]["done"] = True
            self.tasks[i]["stroke"] = [
                [int(x - self.TX), int(y - top)] for x, y in points
            ]
            self._after_done_change(self.tasks[i])
        self.render(ensure=False)

    def on_wheel(self, event: tk.Event) -> None:
        self.scroll_by(-event.delta / 120 * self.px(30))

    def on_menu(self, event: tk.Event) -> None:
        menu = tk.Menu(self.root, tearoff=0)
        self._add_clipboard_items(menu)
        menu.add_command(label="Effacer les tâches terminées", command=self.clear_done)
        menu.add_command(
            label=(
                "Mode crayon : désactiver" if self.pencil else "Mode crayon : activer"
            ),
            command=self.toggle_pencil,
        )
        self._add_pin_items(menu)
        menu.add_separator()
        if self.tray is not None:
            menu.add_command(
                label="Masquer (reste près de l'horloge)", command=self.hide
            )
        menu.add_command(label="Quitter", command=self.close)
        menu.tk_popup(event.x_root, event.y_root)

    def _poll_tray(self) -> None:
        # Le callback Win32 de l'icone ne doit pas appeler Tk (il s'execute
        # pendant que Tk a relache son verrou) : il depose ses clics ici.
        while self._tray_events:
            if self._tray_events.pop(0) == "left":
                self.toggle_visible()
            else:
                self.on_tray_menu()
        self._tray_job = self.root.after(80, self._poll_tray)

    def on_tray_menu(self) -> None:
        """Show the notification-area icon's menu at the mouse pointer."""
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="Afficher le post-it", command=self.show)
        menu.add_command(label="Masquer le post-it", command=self.hide)
        self._add_pin_items(menu)
        menu.add_separator()
        menu.add_command(label="Quitter", command=self.close)
        menu.tk_popup(*self.root.winfo_pointerxy())

    def show(self) -> None:
        """Show the note and bring it in front of the other windows."""
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.attributes("-topmost", self.topmost)
        self.root.lift()
        self.hidden = False
        self._apply_pin()
        self._take_focus()

    def hide(self) -> None:
        """Hide the note; it stays reachable from the notification area."""
        for note in list(self.subnotes.values()):
            note.close()
        self.save()
        self.root.withdraw()
        self.hidden = True
        if self.shadow is not None:
            self.shadow.hide()

    def toggle_visible(self) -> None:
        """Show the note if hidden, hide it otherwise (tray left click)."""
        if self.hidden:
            self.show()
        else:
            self.hide()

    # ---- actions --------------------------------------------------------

    def toggle_done(self, i: int) -> None:
        """Check or uncheck task ``i``; unchecking also removes its stroke."""
        task = self.tasks[i]
        task["done"] = not task["done"]
        if not task["done"]:
            task["stroke"] = None
        self._after_done_change(task)
        self.render(ensure=False)
        self.schedule_save()

    def _after_done_change(self, task: dict) -> None:
        """Checking or unchecking a task does the same to all its sub-tasks."""
        for sub in task["subtasks"]:
            sub["done"] = task["done"]
            if not sub["done"]:
                sub["stroke"] = None
        note = self.subnotes.get(id(task))
        if note is not None:
            note.render(ensure=False)

    def sub_changed(self, task: dict) -> None:
        """Called when sub-tasks of ``task`` changed: sync, redraw, save."""
        sync_parent_done(task)
        self.render(ensure=False)
        self.schedule_save()

    def open_sub(self, i: int) -> None:
        """Open (or bring forward) the sub-task notebook of task ``i``."""
        task = self.tasks[i]
        note = self.subnotes.get(id(task))
        if note is not None:
            note.root.lift()
            note._take_focus()
            return
        w, h, gap = self.px(270), self.px(230), self.px(14)
        try:
            gm = ctypes.windll.user32.GetSystemMetrics
            left, upper = gm(76), gm(77)
        except (AttributeError, OSError):
            left, upper = 0, 0
        x = self.root.winfo_rootx() - gap - (w - self.M)
        if x < left:  # pas de place a gauche : a droite du post-it
            x = self.root.winfo_rootx() + self._paper()[0] + gap
        y = max(upper, self.root.winfo_rooty() + int(self.rows[i]["top"]) - self.HDR)
        self.subnotes[id(task)] = SubNote(self, task, f"{w}x{h}+{x}+{y}")
        self.render(ensure=False)

    def toggle_pencil(self) -> None:
        """Switch the pencil (strike-through) mode on or off."""
        self.pencil = not self.pencil
        self.draw_header()
        self.render(ensure=False)

    def pin_mode(self) -> str:
        """Return ``"top"``, ``"desktop"`` or ``"none"``."""
        return "top" if self.topmost else ("desktop" if self.desktop else "none")

    def set_pin(self, mode: str) -> None:
        """Pin the note on top, pin it to the desktop, or unpin it.

        Parameters
        ----------
        mode : {"top", "desktop", "none"}
            ``"top"`` keeps the note above every window, ``"desktop"`` keeps
            it behind every window (stuck on the desktop), ``"none"`` makes
            it an ordinary window.

        Raises
        ------
        ValueError
            If ``mode`` is not one of the three values.
        """
        if mode not in ("top", "desktop", "none"):
            raise ValueError(f"mode d'epingle inconnu : {mode!r}")
        self.topmost, self.desktop = mode == "top", mode == "desktop"
        self._apply_pin()
        self.root.after(120, self.sync_shadow)  # une fois la pile a jour
        self.draw_header()
        self.schedule_save()

    def cycle_pin(self) -> None:
        """Pin button: on top, then on the desktop, then unpinned."""
        order = ("top", "desktop", "none")
        self.set_pin(order[(order.index(self.pin_mode()) + 1) % 3])

    def _apply_pin(self) -> None:
        """Apply the pin mode to the window stack, then move the shadow.

        Sending the window to the back is deferred and done once: doing it
        inside the event that Windows raises for it would loop forever.
        """
        if self.hidden:
            return
        if bool(self.root.attributes("-topmost")) != self.topmost:
            self.root.attributes("-topmost", self.topmost)
        if self.desktop and self._back_job is None:
            self._back_job = self.root.after(40, self._send_to_back)
        self.sync_shadow()

    def _send_to_back(self) -> None:
        self._back_job = None
        if not self.desktop or self.hidden:
            return
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetAncestor(self.root.winfo_id(), 2)
            # HWND_BOTTOM ; SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
            user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        except (AttributeError, OSError):
            logger.exception("mise en arriere-plan impossible")
        self.sync_shadow()

    def _add_pin_items(self, menu: tk.Menu) -> None:
        mode = self.pin_mode()
        for value, label in (
            ("top", "Épingler au premier plan"),
            ("desktop", "Épingler en arrière-plan (bureau)"),
            ("none", "Ne pas épingler"),
        ):
            menu.add_command(
                label=("✓ " if value == mode else "    ") + label,
                command=lambda v=value: self.set_pin(v),
            )

    def clear_done(self) -> None:
        """Remove every task marked as done."""
        self.tasks[:] = [t for t in self.tasks if not t["done"]] or [new_task()]
        self.cur = len(self.tasks) - 1
        self.pos = len(self.tasks[self.cur]["text"])
        self.scroll = 0.0
        self.render()
        self.schedule_save()

    # ---- clavier --------------------------------------------------------

    def _selection(self) -> tuple[int, int] | None:
        """Return the selected ``(start, end)`` range of the current line."""
        if self.anchor is None:
            return None
        size = len(self.tasks[self.cur]["text"])
        a, b = sorted((min(self.anchor, size), min(self.pos, size)))
        return (a, b) if a < b else None

    def _delete_selection(self) -> bool:
        """Remove the selected text; return True if something was removed."""
        span = self._selection()
        self.anchor = None
        if span is None:
            return False
        task = self.tasks[self.cur]
        task["text"] = task["text"][: span[0]] + task["text"][span[1] :]
        self.pos = span[0]
        return True

    def select_line(self) -> str:
        """Select the whole current line (Ctrl+A, double-click)."""
        if not self.pencil:
            self.anchor, self.pos = 0, len(self.tasks[self.cur]["text"])
            self.render()
        return "break"

    def _set_clipboard(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def copy(self) -> str:
        """Copy the selection, or the whole current line if nothing is selected."""
        text = self.tasks[self.cur]["text"]
        span = self._selection()
        if span is not None:
            text = text[span[0] : span[1]]
        if text:
            self._set_clipboard(text)
        return "break"

    def cut(self) -> str:
        """Copy like :meth:`copy`, then remove what was copied."""
        if self.pencil:
            return "break"
        if self._selection() is None:
            self.anchor, self.pos = 0, len(self.tasks[self.cur]["text"])
        self.copy()
        self._delete_selection()
        self.render()
        self.schedule_save()
        return "break"

    def copy_all(self) -> None:
        """Copy every task of this note (with sub-tasks) as plain text."""
        text = tasks_as_text(self.tasks)
        if text:
            self._set_clipboard(text)

    def _add_clipboard_items(self, menu: tk.Menu) -> None:
        menu.add_command(label="Copier", accelerator="Ctrl+C", command=self.copy)
        menu.add_command(label="Couper", accelerator="Ctrl+X", command=self.cut)
        menu.add_command(
            label="Coller", accelerator="Ctrl+V", command=lambda: self.on_paste(None)
        )
        menu.add_command(label="Copier toute la liste", command=self.copy_all)
        menu.add_separator()

    def on_key(self, event: tk.Event) -> str | None:
        key = event.keysym
        if key == "Escape" and self.pencil:
            self.toggle_pencil()
            return "break"
        if self.pencil:
            return "break"
        shift = bool(event.state & 0x1)
        if key in ("Left", "Right", "Home", "End"):
            size = len(self.tasks[self.cur]["text"])
            pos = min(self.pos, size)
            span = self._selection()
            if shift:
                if self.anchor is None:
                    self.anchor = pos
            else:
                self.anchor = None
            if key == "Home":
                pos = 0
            elif key == "End":
                pos = size
            elif span is not None and not shift:
                pos = span[0] if key == "Left" else span[1]
            elif key == "Left":
                if pos > 0:
                    pos -= 1
                elif self.cur > 0 and not shift:
                    self.cur -= 1
                    pos = len(self.tasks[self.cur]["text"])
            elif pos < size:
                pos += 1
            elif self.cur < len(self.tasks) - 1 and not shift:
                self.cur += 1
                pos = 0
            self.pos = pos
            self.render()
            return "break"
        if key in ("Up", "Down"):
            self.anchor = None
            step = -1 if key == "Up" else 1
            self.cur = min(len(self.tasks) - 1, max(0, self.cur + step))
            self.pos = min(self.pos, len(self.tasks[self.cur]["text"]))
            self.render()
            return "break"

        typed = event.char if event.char and event.char.isprintable() else ""
        if key not in ("Return", "KP_Enter", "BackSpace", "Delete") and not typed:
            return None
        removed = self._delete_selection()
        task = self.tasks[self.cur]
        text = task["text"]
        pos = min(self.pos, len(text))
        if key in ("Return", "KP_Enter"):
            task["text"] = text[:pos]
            self.tasks.insert(self.cur + 1, new_task(text[pos:]))
            self.cur += 1
            pos = 0
        elif key == "BackSpace":
            if removed:
                pass
            elif pos > 0:
                task["text"] = text[: pos - 1] + text[pos:]
                pos -= 1
            elif self.cur > 0:
                prev = self.tasks[self.cur - 1]
                if not prev["text"]:
                    del self.tasks[self.cur - 1]
                else:
                    pos = len(prev["text"])
                    prev["text"] += text
                    prev["subtasks"] += task["subtasks"]
                    del self.tasks[self.cur]
                self.cur -= 1
        elif key == "Delete":
            if removed:
                pass
            elif pos < len(text):
                task["text"] = text[:pos] + text[pos + 1 :]
            elif self.cur < len(self.tasks) - 1:
                task["text"] += self.tasks[self.cur + 1]["text"]
                task["subtasks"] += self.tasks[self.cur + 1]["subtasks"]
                del self.tasks[self.cur + 1]
        else:
            task["text"] = text[:pos] + typed + text[pos:]
            pos += len(typed)
        self.pos = pos
        self.render()
        self.schedule_save()
        return "break"

    def on_paste(self, event: tk.Event | None) -> str:
        if self.pencil:
            return "break"
        try:
            clip = self.root.clipboard_get()
        except tk.TclError:
            return "break"
        lines = [ln.strip() for ln in clip.splitlines() if ln.strip()]
        if not lines:
            return "break"
        self._delete_selection()
        task = self.tasks[self.cur]
        text, pos = task["text"], min(self.pos, len(task["text"]))
        tail = text[pos:]
        task["text"] = text[:pos] + lines[0]
        for offset, line in enumerate(lines[1:], start=1):
            self.tasks.insert(self.cur + offset, new_task(line))
        self.cur += len(lines) - 1
        self.pos = len(self.tasks[self.cur]["text"])
        self.tasks[self.cur]["text"] += tail
        self.render()
        self.schedule_save()
        return "break"

    # ---- sauvegarde -----------------------------------------------------

    def snapshot(self) -> dict:
        """Return the current state (geometry, pin, tasks) as a dict."""
        return {
            "x": self.root.winfo_x(),
            "y": self.root.winfo_y(),
            "w": self.root.winfo_width(),
            "h": self.root.winfo_height(),
            "topmost": self.topmost,
            "desktop": self.desktop,
            "tasks": self.tasks,
        }

    def schedule_save(self) -> None:
        """Save shortly after the last change (debounced)."""
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(400, self.save)

    def save(self) -> None:
        """Write the current state to disk now."""
        self._save_job = None
        try:
            save_state(self.path, self.snapshot())
        except OSError:
            logger.exception("sauvegarde impossible dans %s", self.path)

    def close(self) -> None:
        """Save and close the note."""
        for note in list(self.subnotes.values()):
            note.close()
        if self._back_job is not None:
            self.root.after_cancel(self._back_job)
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
        self.save()
        if self.tray is not None:
            self.root.after_cancel(self._tray_job)
            self.tray.remove()
        if self.shadow is not None:
            self.shadow.destroy()
        self.root.destroy()


class SubNote(PostIt):
    """Small notebook holding the sub-tasks of one task of the main note.

    It edits ``task["subtasks"]`` in place. Every change is reported to the
    parent note, which checks the task once all its sub-tasks are done and
    saves the state.

    Parameters
    ----------
    parent : PostIt
        The main note owning ``task``.
    task : dict
        The task whose sub-tasks are edited.
    geometry : str
        Tk geometry string (``WxH+X+Y``) of the notebook window.
    """

    allow_subs = False
    placeholder = "Écris une sous-tâche…"

    def __init__(self, parent: PostIt, task: dict, geometry: str) -> None:
        self.parent, self.task = parent, task
        self.subnotes = {}
        self.tray = None
        if not task["subtasks"]:
            task["subtasks"].append(new_task())
        self._setup(tk.Toplevel(parent.root), task["subtasks"], True, lambda: geometry)
        self.root.title("Post-it : sous-tâches")

    def _buttons(self) -> dict[str, tuple[int, int]]:
        pw, _ = self._paper()
        cy = self.HDR // 2
        return {"close": (pw - self.px(16), cy), "pencil": (pw - self.px(42), cy)}

    def title_text(self) -> str:
        """Return the parent task's text, shown in the header."""
        return self.task["text"]

    def on_menu(self, event: tk.Event) -> None:
        menu = tk.Menu(self.root, tearoff=0)
        self._add_clipboard_items(menu)
        menu.add_command(
            label="Effacer les sous-tâches terminées", command=self.clear_done
        )
        menu.add_command(
            label=(
                "Mode crayon : désactiver" if self.pencil else "Mode crayon : activer"
            ),
            command=self.toggle_pencil,
        )
        menu.add_separator()
        menu.add_command(label="Fermer le carnet", command=self.close)
        menu.tk_popup(event.x_root, event.y_root)

    def schedule_save(self) -> None:
        """Report the change to the parent note (which syncs and saves)."""
        self.parent.sub_changed(self.task)

    def save(self) -> None:
        """Save through the parent note."""
        self.parent.save()

    def hide(self) -> None:
        """A notebook is not hidden, it is closed."""
        self.close()

    def close(self) -> None:
        """Drop empty sub-tasks, close the notebook and update the parent."""
        if self.parent.subnotes.pop(id(self.task), None) is None:
            return
        self.task["subtasks"][:] = [sub for sub in self.tasks if sub["text"]]
        if self.shadow is not None:
            self.shadow.destroy()
        self.root.destroy()
        self.parent.sub_changed(self.task)


def _already_running() -> bool:
    """Return True if another Post-it holds the single-instance mutex."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _already_running.handle = kernel32.CreateMutexW(
            None, False, "PostItDesktopMutex"
        )
        return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    except (AttributeError, OSError):
        return False


def main() -> int:
    """Start the Post-it. Returns the process exit code."""
    folder = state_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=folder / "postit.log",
            level=logging.WARNING,
            format="%(asctime)s %(levelname)s %(message)s",
        )
    except OSError:
        logging.basicConfig(level=logging.WARNING)
    if "POSTIT_STATE_DIR" not in os.environ and _already_running():
        return 0
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    root.report_callback_exception = lambda *exc: logger.error(
        "erreur d'interface", exc_info=exc
    )
    PostIt(root, folder / "state.json")
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
