"""The app keeps its own copy of the bundled Python, so background tasks survive moving the app."""
import importlib.util, os, platform, sys, tempfile

def load_gui(res, home):
    os.environ.update(HOME=home, FORWARDIST_HOME=os.path.join(home, "Forwardist"), FORWARDIST_GUI_MOCK="1")
    spec = importlib.util.spec_from_file_location("gui_under_test", os.path.join(res, "gui.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod

def test_copies_bundled_python_and_uses_it():
    app = os.path.join(os.path.dirname(__file__), "..", "app")
    with tempfile.TemporaryDirectory() as res, tempfile.TemporaryDirectory() as home:
        for f in ("gui.py",): os.symlink(os.path.abspath(os.path.join(app, f)), os.path.join(res, f))
        b = os.path.join(res, "python", platform.machine(), "bin"); os.makedirs(b)
        os.symlink(sys.executable, os.path.join(b, "python3"))
        open(os.path.join(res, "python", platform.machine(), "VERSION"), "w").write("cpython test")
        gui = load_gui(res, home)
        os.makedirs(gui.BASE, exist_ok=True)
        gui.install_python()
        dest = os.path.join(gui.BASE, "python")
        assert gui.PY == os.path.join(dest, "bin", "python3")
        assert open(os.path.join(dest, "VERSION")).read() == "cpython test"
        gui.install_python()            # second run: nothing to copy, still the local copy
        assert gui.PY == os.path.join(dest, "bin", "python3")

def test_without_bundled_python_keeps_current_interpreter():
    app = os.path.join(os.path.dirname(__file__), "..", "app")
    with tempfile.TemporaryDirectory() as res, tempfile.TemporaryDirectory() as home:
        os.symlink(os.path.abspath(os.path.join(app, "gui.py")), os.path.join(res, "gui.py"))
        gui = load_gui(res, home); before = gui.PY
        gui.install_python()
        assert gui.PY == before
