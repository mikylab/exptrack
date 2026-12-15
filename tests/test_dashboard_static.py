"""The dashboard bundle lists exactly the JS/CSS files on disk.

static.py concatenates static/{js,css}/ in the order of _JS_ORDER/_CSS_ORDER.
A file that is on disk but not listed would silently never ship; a listed
name with no file would break the dashboard at import.
"""
from exptrack.dashboard import static


def _on_disk(kind):
    return {p.stem for p in (static.STATIC_DIR / kind).glob(f"*.{kind}")}


def test_every_js_file_is_in_the_bundle_order_and_vice_versa():
    assert set(static._JS_ORDER) == _on_disk("js")
    assert len(static._JS_ORDER) == len(set(static._JS_ORDER))


def test_every_css_file_is_in_the_bundle_order_and_vice_versa():
    assert set(static._CSS_ORDER) == _on_disk("css")
    assert len(static._CSS_ORDER) == len(set(static._CSS_ORDER))


def test_core_first_init_last_reset_first():
    assert static._JS_ORDER[0] == "core"
    assert static._JS_ORDER[-1] == "init"
    assert static._CSS_ORDER[0] == "reset"
