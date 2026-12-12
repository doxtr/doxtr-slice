"""Zero-touch Sphinx confdir shim generator for projects without ``doxtr_slice`` in ``conf.py``."""

from __future__ import annotations

import ast
from pathlib import Path

from doxtr_slice.scanner import parse_conf_py_metadata


def conf_has_doxtr_slice(conf_path: Path) -> bool:
    """Return True if *conf_path* already enables ``doxtr_slice`` in ``extensions``."""
    if not conf_path.is_file():
        return False
    meta = parse_conf_py_metadata(conf_path)
    if bool(meta.get("has_doxtr_slice", False)):
        return True
    try:
        source = conf_path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source, filename=str(conf_path))
    except (OSError, SyntaxError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == "doxtr_slice":
            return True
    return False


_SHIM_TEMPLATE = """\"\"\"Auto-generated doxtr-slice confdir shim (keeps source/conf.py untouched).\"\"\"

from __future__ import annotations

import os
import sys
from pathlib import Path

_REAL_SRCDIR = Path({srcdir_repr})
_REAL_CONF = _REAL_SRCDIR / "conf.py"

if str(_REAL_SRCDIR) not in sys.path:
    sys.path.insert(0, str(_REAL_SRCDIR))

__file__ = str(_REAL_CONF)
if _REAL_CONF.is_file():
    exec(compile(_REAL_CONF.read_text(encoding="utf-8-sig"), str(_REAL_CONF), "exec"), globals())


def _absolutize_path_value(val: object) -> object:
    if isinstance(val, str) and val and not os.path.isabs(val) and "://" not in val:
        candidate = (_REAL_SRCDIR / val).resolve()
        if candidate.exists():
            return str(candidate)
    return val


for _list_var in (
    "templates_path",
    "html_static_path",
    "html_extra_path",
    "bibtex_bibfiles",
    "latex_additional_files",
    "doxtr_sty_override_paths",
):
    _cur = globals().get(_list_var)
    if isinstance(_cur, list):
        globals()[_list_var] = [_absolutize_path_value(item) for item in _cur]

for _dict_var in ("doxtr_title_page", "doxtr_parts", "doxtr_globals"):
    _mapping = globals().get(_dict_var)
    if isinstance(_mapping, dict):
        for _k, _v in list(_mapping.items()):
            if isinstance(_v, dict):
                for _sub_k, _sub_v in list(_v.items()):
                    if isinstance(_sub_v, dict):
                        for _leaf_k in ("image", "background_image", "footer_logo"):
                            if _leaf_k in _sub_v:
                                _sub_v[_leaf_k] = _absolutize_path_value(_sub_v[_leaf_k])
                    elif _sub_k in ("image", "background_image", "footer_logo"):
                        _v[_sub_k] = _absolutize_path_value(_sub_v)
            elif _k in ("image", "background_image", "footer_logo"):
                _mapping[_k] = _absolutize_path_value(_v)

_exts = globals().get("extensions")
if isinstance(_exts, list):
    if "doxtr_slice" not in _exts:
        _exts.append("doxtr_slice")
elif isinstance(_exts, tuple):
    if "doxtr_slice" not in _exts:
        globals()["extensions"] = [*_exts, "doxtr_slice"]
else:
    globals()["extensions"] = ["doxtr_slice"]
"""


def create_conf_shim(srcdir: Path, shim_dir: Path) -> Path:
    """Create a non-destructive confdir shim in *shim_dir* if needed, else return *srcdir*."""
    resolved_src = srcdir.resolve()
    real_conf = resolved_src / "conf.py"
    if conf_has_doxtr_slice(real_conf):
        return resolved_src

    resolved_shim = shim_dir.resolve()
    resolved_shim.mkdir(parents=True, exist_ok=True)

    docutils_conf = resolved_src / "docutils.conf"
    if docutils_conf.is_file():
        (resolved_shim / "docutils.conf").write_bytes(docutils_conf.read_bytes())

    shim_conf = resolved_shim / "conf.py"
    shim_conf.write_text(
        _SHIM_TEMPLATE.format(srcdir_repr=repr(str(resolved_src))),
        encoding="utf-8",
    )
    return resolved_shim
