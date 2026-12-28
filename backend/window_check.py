"""Exercise tkinter programs in the sandbox, where no window can exist.

The stand-in accepts the calls a program makes, runs its timers on a virtual clock and sends it keys.
It finds crashes. It says nothing about how a window looks.
"""
NAMES = """
activate add add_cascade add_checkbutton add_command add_radiobutton add_separator addtag addtag_above
addtag_all addtag_below addtag_closest addtag_enclosed addtag_overlapping addtag_withtag after after_cancel
after_idle after_info anchor aspect attributes bbox bell bind bind_all bind_class bindtags busy busy_cget
busy_config busy_configure busy_current busy_forget busy_hold busy_status canvasx canvasy cget client
clipboard_append clipboard_clear clipboard_get colormapwindows column columnconfigure command compare config
configure coords count create_arc create_bitmap create_image create_line create_oval create_polygon
create_rectangle create_text create_window current curselection dchars debug deiconify delete deletecommand
delta deselect destroy detach dlineinfo dtag dump edit edit_modified edit_redo edit_reset edit_separator
edit_undo element_create element_names element_options enable_traversal entrycget entryconfig entryconfigure
event_add event_delete event_generate event_info exists find find_above find_all find_below find_closest
find_enclosed find_overlapping find_withtag flash focus focus_displayof focus_force focus_get focus_lastfor
focus_set focusmodel forget fraction frame geometry get get_children getboolean getdouble getint gettags
getvar grab_current grab_release grab_set grab_set_global grab_status grid grid_anchor grid_bbox
grid_columnconfigure grid_configure grid_forget grid_info grid_location grid_propagate grid_remove
grid_rowconfigure grid_size grid_slaves group heading hide iconbitmap iconify iconmask iconname iconphoto
iconposition iconwindow icursor identify identify_column identify_element identify_region identify_row
image_cget image_configure image_create image_names image_types index info info_patchlevel insert
insert_cascade insert_checkbutton insert_command insert_radiobutton insert_separator instate invoke item
itemcget itemconfig itemconfigure keys layout lift loadtk location lookup lower mainloop manage map
mark_gravity mark_names mark_next mark_previous mark_set mark_unset maxsize minsize move moveto nametowidget
nearest next option_add option_clear option_get option_readfile overrideredirect pack pack_configure
pack_forget pack_info pack_propagate pack_slaves panecget paneconfig paneconfigure panes parent peer_create
peer_names place place_configure place_forget place_info place_slaves positionfrom post postscript prev
propagate protocol proxy proxy_coord proxy_forget proxy_place quit readprofile reattach register remove
replace report_callback_exception resizable rowconfigure sash sash_coord sash_mark sash_place scale scan
scan_dragto scan_mark search see select select_adjust select_anchor select_clear select_from select_includes
select_item select_present select_range select_set select_to selection selection_add selection_adjust
selection_anchor selection_clear selection_element selection_from selection_get selection_handle
selection_includes selection_own selection_own_get selection_present selection_range selection_remove
selection_set selection_to selection_toggle send set set_children setvar size sizefrom slaves start state step
stop tab tabs tag_add tag_bind tag_cget tag_config tag_configure tag_delete tag_has tag_lower tag_names
tag_nextrange tag_prevrange tag_raise tag_ranges tag_remove tag_unbind theme_create theme_names theme_settings
theme_use title tk_bisque tk_busy tk_busy_cget tk_busy_config tk_busy_configure tk_busy_current tk_busy_forget
tk_busy_hold tk_busy_status tk_focusFollowsMouse tk_focusNext tk_focusPrev tk_popup tk_setPalette
tk_strictMotif tkraise toggle transient type unbind unbind_all unbind_class unpost update update_idletasks
validate wait_variable wait_visibility wait_window waitvar window_cget window_config window_configure
window_create window_names winfo_atom winfo_atomname winfo_cells winfo_children winfo_class winfo_colormapfull
winfo_containing winfo_depth winfo_exists winfo_fpixels winfo_geometry winfo_height winfo_id winfo_interps
winfo_ismapped winfo_manager winfo_name winfo_parent winfo_pathname winfo_pixels winfo_pointerx
winfo_pointerxy winfo_pointery winfo_reqheight winfo_reqwidth winfo_rgb winfo_rootx winfo_rooty winfo_screen
winfo_screencells winfo_screendepth winfo_screenheight winfo_screenmmheight winfo_screenmmwidth
winfo_screenvisual winfo_screenwidth winfo_server winfo_toplevel winfo_viewable winfo_visual winfo_visualid
winfo_visualsavailable winfo_vrootheight winfo_vrootwidth winfo_vrootx winfo_vrooty winfo_width winfo_x
winfo_y withdraw wm_aspect wm_attributes wm_client wm_colormapwindows wm_command wm_deiconify wm_focusmodel
wm_forget wm_frame wm_geometry wm_grid wm_group wm_iconbitmap wm_iconify wm_iconmask wm_iconname wm_iconphoto
wm_iconposition wm_iconwindow wm_manage wm_maxsize wm_minsize wm_overrideredirect wm_positionfrom wm_protocol
wm_resizable wm_sizefrom wm_state wm_title wm_transient wm_withdraw xposition xview xview_moveto xview_scroll
yposition yview yview_moveto yview_pickplace yview_scroll
"""

STAND_IN = r'''
import heapq, itertools, random, sys, time, types
CONSTANTS = {
    'ACTIVE': 'active', 'ALL': 'all', 'ANCHOR': 'anchor', 'ARC': 'arc', 'BASELINE': 'baseline', 'BEVEL':
    'bevel', 'BOTH': 'both', 'BOTTOM': 'bottom', 'BROWSE': 'browse', 'BUTT': 'butt', 'CASCADE': 'cascade',
    'CENTER': 'center', 'CHAR': 'char', 'CHECKBUTTON': 'checkbutton', 'CHORD': 'chord', 'COMMAND':
    'command', 'CURRENT': 'current', 'DISABLED': 'disabled', 'DOTBOX': 'dotbox', 'E': 'e', 'END': 'end',
    'EW': 'ew', 'EXTENDED': 'extended', 'FALSE': 0, 'FIRST': 'first', 'FLAT': 'flat', 'GROOVE': 'groove',
    'HIDDEN': 'hidden', 'HORIZONTAL': 'horizontal', 'INSERT': 'insert', 'INSIDE': 'inside', 'LAST': 'last',
    'LEFT': 'left', 'MITER': 'miter', 'MOVETO': 'moveto', 'MULTIPLE': 'multiple', 'N': 'n', 'NE': 'ne',
    'NO': 0, 'NONE': 'none', 'NORMAL': 'normal', 'NS': 'ns', 'NSEW': 'nsew', 'NUMERIC': 'numeric', 'NW':
    'nw', 'OFF': 0, 'ON': 1, 'OUTSIDE': 'outside', 'PAGES': 'pages', 'PIESLICE': 'pieslice', 'PROJECTING':
    'projecting', 'RADIOBUTTON': 'radiobutton', 'RAISED': 'raised', 'RIDGE': 'ridge', 'RIGHT': 'right',
    'ROUND': 'round', 'S': 's', 'SCROLL': 'scroll', 'SE': 'se', 'SEL': 'sel', 'SEL_FIRST': 'sel.first',
    'SEL_LAST': 'sel.last', 'SEPARATOR': 'separator', 'SINGLE': 'single', 'SOLID': 'solid', 'SUNKEN':
    'sunken', 'SW': 'sw', 'TOP': 'top', 'TRUE': 1, 'UNDERLINE': 'underline', 'UNITS': 'units', 'VERTICAL':
    'vertical', 'W': 'w', 'WORD': 'word', 'X': 'x', 'Y': 'y', 'YES': 1
}
LIMIT = 400
KEYS = ("Right", "Down", "Left", "Up", "space", "d", "s", "a", "w", "Return", "p", "p", "r")
state = types.SimpleNamespace(now=1000.0, steps=0, root=None, over=False)
queue, bindings, commands, order = [], [], [], itertools.count(1)


class Finished(BaseException):
    """Ends a program that would otherwise run forever."""


class TclError(Exception):
    pass


class Event:
    def __init__(self, **values):
        self.__dict__.update(dict(keysym="", char="", keycode=0, x=5, y=5, x_root=5, y_root=5, num=1, delta=120,
                                  state=0, widget=state.root, width=640, height=480, type="2", time=0), **values)


def step(ms=0):
    state.now += ms / 1000
    state.steps += 1
    if state.steps > LIMIT:
        raise Finished


def send_input():
    key = KEYS[(state.steps // 4) % len(KEYS)]
    char = key if len(key) == 1 else {"space": " ", "Return": "\r"}.get(key, "")
    keys = {f"<{key}>", key, f"<KeyPress-{key}>", f"<Key-{key}>", "<Key>", "<KeyPress>", "<Any-KeyPress>"}
    mouse = {"<Button-1>", "<ButtonPress-1>", "<1>", "<Motion>", "<B1-Motion>", "<ButtonRelease-1>"}
    for sequence, handler in list(bindings):
        if sequence in keys:
            handler(Event(keysym=key, char=char))
        elif sequence in mouse and state.steps % 20 == 0:
            handler(Event(x=40 + state.steps % 200, y=40 + state.steps % 150))
        elif sequence.startswith("<KeyRelease") and (sequence == "<KeyRelease>" or sequence == f"<KeyRelease-{key}>"):
            handler(Event(keysym=key, char=char, type="3"))
    if state.steps % 60 == 0 and commands:
        commands[(state.steps // 60) % len(commands)]()


def run_due():
    for _ in range(len(queue)):
        if not queue or queue[0][0] > state.now:
            break
        due, number, handler, args = heapq.heappop(queue)
        handler(*args)


def number(value, default):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


class Misc:
    def __init__(self, master=None, cnf=None, **options):
        if state.root is None:
            state.root = self
        self.master = master if master is not None else (None if state.root is self else state.root)
        self._sim_options = {**(cnf or {}), **options}
        self._sim_items, self.children, self._sim_text, self.tk = {}, {}, "", self
        if callable(self._sim_options.get("command")):
            commands.append(lambda: self._sim_options["command"]() if type(self).__name__ != "Scale" else None)

    def __getattr__(self, name):
        if name not in NAMES:
            raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")
        if name.startswith("winfo_"):
            return lambda *a: {"winfo_screenwidth": 1920, "winfo_screenheight": 1080, "winfo_exists": 1,
                               "winfo_ismapped": 1, "winfo_viewable": 1, "winfo_children": [], "winfo_toplevel": state.root,
                               "winfo_name": "widget", "winfo_class": type(self).__name__}.get(name, 10)
        if name.startswith("create_"):
            return lambda *a, **k: self._sim_item(a, k)
        if name.startswith("find_"):
            return lambda *a: tuple(self._sim_items) if name == "find_all" else tuple(self._sim_match(a[0]) if name == "find_withtag" else ())
        return lambda *a, **k: None

    def __setitem__(self, key, value):
        self._sim_options[key] = value

    def __getitem__(self, key):
        return self._sim_options.get(key, "")

    def __str__(self):
        return ".widget"

    def cget(self, key):
        return self._sim_options.get(key, "")

    def configure(self, cnf=None, **options):
        if isinstance(cnf, str):
            return (cnf, "", "", "", self._sim_options.get(cnf, ""))
        self._sim_options.update(cnf or {}, **options)
        return self._sim_options if not (cnf or options) else None

    config = configure

    def winfo_width(self):
        return number(self._sim_options.get("width"), 640)

    def winfo_height(self):
        return number(self._sim_options.get("height"), 480)

    winfo_reqwidth, winfo_reqheight = winfo_width, winfo_height

    def geometry(self, value=None):
        return None if value else "640x480+0+0"

    wm_geometry = geometry

    def title(self, value=None):
        return None if value is not None else "Window"

    wm_title = title

    def _sim_item(self, points, options):
        flat = []
        for point in points:
            for value in point if isinstance(point, (tuple, list)) else (point,):
                flat.extend(value if isinstance(value, (tuple, list)) else (value,))
        tags = options.get("tags", options.get("tag", ()))
        key = next(order)
        self._sim_items[key] = [[float(v) for v in flat], options, set(tags.split() if isinstance(tags, str) else tags or ())]
        return key

    def _sim_match(self, tag):
        return [key for key, item in self._sim_items.items() if tag == "all" or key == tag or str(key) == str(tag) or tag in item[2]]

    def coords(self, tag, *points):
        found = self._sim_match(tag)
        if not points:
            return list(self._sim_items[found[0]][0]) if found else []
        flat = [v for p in points for v in (p if isinstance(p, (tuple, list)) else (p,))]
        for key in found[:1]:
            self._sim_items[key][0] = [float(v) for v in flat]

    def move(self, tag, dx=0, dy=0, *rest):
        for key in self._sim_match(tag):
            self._sim_items[key][0] = [v + (dy if i % 2 else dx) for i, v in enumerate(self._sim_items[key][0])]

    def delete(self, *tags):
        for tag in tags:
            for key in self._sim_match(tag):
                del self._sim_items[key]
        if tags and not self._sim_items:
            self._sim_text = ""

    def bbox(self, *tags):
        points = [self._sim_items[k][0] for t in tags for k in self._sim_match(t) if self._sim_items[k][0]]
        if not points:
            return (0, 0, 10, 10)
        xs, ys = [v for p in points for v in p[::2]], [v for p in points for v in p[1::2]]
        return int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))

    def itemconfigure(self, tag, cnf=None, **options):
        for key in self._sim_match(tag):
            self._sim_items[key][1].update(cnf or {}, **options)

    itemconfig = itemconfigure

    def itemcget(self, tag, option):
        found = self._sim_match(tag)
        return self._sim_items[found[0]][1].get(option, "") if found else ""

    def gettags(self, tag):
        found = self._sim_match(tag)
        return tuple(self._sim_items[found[0]][2]) if found else ()

    def insert(self, index, value="", *rest, **options):
        self._sim_text += str(value)

    def get(self, *where):
        return number(self._sim_options.get("from_"), 0) if type(self).__name__ == "Scale" else self._sim_text

    def after(self, ms, handler=None, *args):
        if handler is None:
            step(number(ms, 0))
            return None
        key = next(order)
        due = state.now + (0 if ms == "idle" else max(1, int(ms)) / 1000)
        heapq.heappush(queue, (due, key, handler, args))
        return f"after#{key}"

    def after_idle(self, handler, *args):
        return self.after("idle", handler, *args)

    def after_cancel(self, key):
        queue[:] = [entry for entry in queue if f"after#{entry[1]}" != key]
        heapq.heapify(queue)

    def bind(self, sequence=None, func=None, add=None):
        if callable(func):
            bindings.append((sequence, func))
            return "handler"

    bind_all = bind

    def tag_bind(self, tag, sequence=None, func=None, add=None):
        return self.bind(sequence, func)

    def bind_class(self, name, sequence=None, func=None, add=None):
        return self.bind(sequence, func)

    def unbind(self, sequence, key=None):
        bindings[:] = [entry for entry in bindings if entry[0] != sequence]

    unbind_all = unbind

    def invoke(self, *rest):
        if callable(self._sim_options.get("command")):
            return self._sim_options["command"]()

    def destroy(self):
        if self is state.root:
            state.over = True

    def quit(self):
        state.over = True

    def update(self):
        if state.over:
            raise TclError("can't invoke \"update\" command: application has been destroyed")
        step(8)
        run_due()
        send_input()

    def register(self, handler, *rest):
        return "handler"

    nametowidget = lambda self, name: state.root

    def mainloop(self, n=0):
        while queue or bindings or commands:
            if state.over:
                return
            step(0)
            if queue:
                state.now = max(state.now, queue[0][0])
                run_due()
            if not state.over:
                send_input()


class Tk(Misc):
    def __init__(self, *rest, **options):
        state.root, state.over = self, False
        super().__init__()


class Variable:
    default = ""

    def __init__(self, master=None, value=None, name=None):
        self.value, self.watchers = self.default if value is None else value, []

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        for watcher in self.watchers:
            watcher("var", "", "write")

    def trace_add(self, mode, handler):
        self.watchers.append(handler)
        return "trace"

    def trace(self, mode, handler):
        return self.trace_add(mode, handler)

    def trace_remove(self, *rest):
        self.watchers.clear()


class Font:
    def __init__(self, root=None, font=None, **options):
        self._sim_options = options

    def measure(self, text, *rest):
        return 8 * len(text)

    def metrics(self, *names):
        values = {"ascent": 12, "descent": 3, "linespace": 15, "fixed": 0}
        return values[names[0]] if names else values

    def actual(self, option=None):
        values = {"family": "Segoe UI", "size": 10, "weight": "normal", "slant": "roman", "underline": 0, "overstrike": 0}
        return values[option] if option else values

    def configure(self, **options):
        self._sim_options.update(options)

    config = configure

    def cget(self, option):
        return self._sim_options.get(option, "")

    def copy(self):
        return Font(**self._sim_options)


def install():
    def module(name, **values):
        result = sys.modules[name] = types.ModuleType(name)
        result.__dict__.update(values)
        return result

    def kinds(names):
        return {name: type(name, (Misc,), {}) for name in names.split()}

    widgets = kinds("Frame Label Button Entry Scale Spinbox Checkbutton Radiobutton Menubutton Scrollbar LabelFrame PanedWindow")
    tk = module("tkinter", Tk=Tk, TclError=TclError, Event=Event, Misc=Misc, Variable=Variable, TkVersion=8.6, TclVersion=8.6,
                EXCEPTION=1, NoDefaultRoot=lambda: None, mainloop=lambda n=0: state.root.mainloop(), **CONSTANTS, **widgets,
                **kinds("Toplevel Canvas Text Listbox Menu Message OptionMenu PhotoImage BitmapImage Widget Wm"))
    for name, default in (("StringVar", ""), ("IntVar", 0), ("DoubleVar", 0.0), ("BooleanVar", False)):
        setattr(tk, name, type(name, (Variable,), {"default": default}))
    tk.__all__ = [name for name in vars(tk) if not name.startswith("_")]
    tk.__path__ = []
    tk.constants = module("tkinter.constants", **CONSTANTS)
    tk.ttk = module("tkinter.ttk", **widgets, **kinds("Style Progressbar Combobox Notebook Treeview Separator Labelframe Sizegrip"))
    tk.font = module("tkinter.font", Font=Font, NORMAL="normal", BOLD="bold", ITALIC="italic", ROMAN="roman",
                     families=lambda *a: ("Segoe UI", "Consolas"), nametofont=lambda name, root=None: Font(),
                     names=lambda *a: ("TkDefaultFont",))
    dialogs = {f"ask{n}": (lambda *a, **k: False) for n in ("yesno", "okcancel", "retrycancel", "yesnocancel")}
    tk.messagebox = module("tkinter.messagebox", askquestion=lambda *a, **k: "no", **dialogs,
                           **{f"show{n}": (lambda *a, **k: "ok") for n in ("info", "warning", "error")})
    tk.simpledialog = module("tkinter.simpledialog", **{f"ask{n}": (lambda *a, **k: None) for n in ("string", "integer", "float")})
    tk.filedialog = module("tkinter.filedialog", **{f"ask{n}": (lambda *a, **k: "") for n in
                           ("openfilename", "saveasfilename", "directory")})
    tk.colorchooser = module("tkinter.colorchooser", askcolor=lambda *a, **k: (None, None))
    module("winsound", Beep=lambda *a: None, PlaySound=lambda *a: None, MessageBeep=lambda *a: None,
           **{n: 0 for n in ("SND_ASYNC", "SND_ALIAS", "SND_FILENAME", "SND_PURGE", "SND_NODEFAULT", "MB_OK", "MB_ICONHAND", "MB_ICONASTERISK", "MB_ICONEXCLAMATION")})


def virtual_clock():
    time.time = time.monotonic = time.perf_counter = lambda: state.now
    time.sleep = lambda seconds: step(seconds * 1000)
    random.seed(7)
'''

STAND_IN = STAND_IN.replace("import heapq", "NAMES = frozenset(" + repr(" ".join(NAMES.split())) + ".split())\nimport heapq", 1)

RUNNER = """
import linecache, pathlib, sys, traceback, types
sys.path.append(str(pathlib.Path.cwd()))
import barnum_window
barnum_window.install()
barnum_window.virtual_clock()
outcome = 'ok'
try:
    program = types.ModuleType('__main__')
    program.__file__ = 'candidate.py'
    sys.modules['__main__'] = program
    source = pathlib.Path('candidate.py').read_text(encoding='utf-8')
    linecache.cache['candidate.py'] = (len(source), None, source.splitlines(True), 'candidate.py')
    exec(compile(source, 'candidate.py', 'exec'), vars(program))
except barnum_window.Finished:
    pass
except SystemExit as stop:
    if stop.code not in (None, 0):
        outcome = 'program'
        print(f'The program stopped with exit code {stop.code!r}.', file=sys.stderr)
except BaseException as error:
    frames = traceback.extract_tb(error.__traceback__)
    # A gap in the stand-in is not a fault in the program.
    mine = frames and frames[-1].filename.endswith('barnum_window.py') and frames[-1].name != '__getattr__'
    outcome = 'stand-in' if mine or isinstance(error, barnum_window.TclError) else 'program'
    print(''.join(traceback.format_exception(error))[-1500:], file=sys.stderr)
print()
print(MARKER, outcome, min(barnum_window.state.steps, barnum_window.LIMIT))
"""
