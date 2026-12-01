"""Load an executable plugin hook without invoking it against the test host."""
import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[2] / "plugins"


def load_hook(plugin, filename):
    path = PLUGINS / plugin / "hooks" / filename
    name = f"testhook_{plugin}_{filename}"
    spec = importlib.util.spec_from_loader(name, SourceFileLoader(name, str(path)))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
