"""
Small UI extras for the Folium maps (they live inside the map HTML, which is shown in an iframe):

* the "Interference Analysis" legend (PASS / FAIL / not overlap ... info box, bottom-left) gets a
  minimize button; when minimized, a small round "i" button brings it back;
* every map gets an "expand" button (under the zoom +/- buttons). The button asks the parent page
  (desktop_app.py, see the 'message' listener there) to make the map fill the whole window; while
  expanded the Leaflet / OpenStreetMap attribution in the bottom-right corner is hidden.

Call :func:`install` once at start-up (desktop_app.py does). It replaces
``map_visualization.create_interference_legend``, ``create_shielding_legend`` and
``localize_map_file`` with versions that add the extras, so ui/middle_pane.py and
core/map_visualization.py need no changes.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from core import map_visualization as mv

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Legend with a minimize button
# ---------------------------------------------------------------------------
_BOX_STYLE = (
    "position: relative; background-color: white; padding: 10px 30px 10px 14px;"
    " border: 2px solid #666; border-radius: 6px; font-size: 13px;"
    " font-family: Arial, sans-serif; box-shadow: 2px 2px 6px rgba(0,0,0,0.3);"
)
_MIN_BTN_STYLE = (
    "position:absolute; top:4px; right:6px; width:20px; height:20px; line-height:16px;"
    " padding:0; border:1px solid #999; border-radius:4px; background:#f4f4f4; color:#333;"
    " font-size:16px; font-weight:bold; cursor:pointer; text-align:center;"
)
_RESTORE_BTN_STYLE = (
    "display:none; width:32px; height:32px; padding:0; border:2px solid #666; border-radius:50%;"
    " background:white; color:#1565c0; font:bold 17px Georgia, serif; font-style:italic;"
    " cursor:pointer; align-items:center; justify-content:center;"
    " box-shadow:2px 2px 6px rgba(0,0,0,0.3);"
)
_MINIMIZE_JS = (
    "document.getElementById('lbc-legend-box').style.display='none';"
    "document.getElementById('lbc-legend-restore').style.display='flex';"
)
_RESTORE_JS = (
    "document.getElementById('lbc-legend-restore').style.display='none';"
    "document.getElementById('lbc-legend-box').style.display='block';"
)


def _wrap_legend(inner_html: str) -> str:
    """Put legend rows into the fixed bottom-left box that can be minimized and restored."""
    return (
        '<div id="lbc-legend" style="position: fixed; bottom: 30px; left: 30px; z-index: 9999;">'
        f'<div id="lbc-legend-box" style="{_BOX_STYLE}">'
        f'<button type="button" title="Minimize" aria-label="Minimize legend"'
        f' onclick="{_MINIMIZE_JS}" style="{_MIN_BTN_STYLE}">&minus;</button>'
        f"{inner_html}"
        "</div>"
        f'<button id="lbc-legend-restore" type="button" title="Show legend"'
        f' aria-label="Show legend" onclick="{_RESTORE_JS}" style="{_RESTORE_BTN_STYLE}">i</button>'
        "</div>"
    )


def create_interference_legend(*, include_shielding: bool = False) -> str:
    """Same content as map_visualization.create_interference_legend, but minimizable."""
    inner = """
    <div style="font-weight:bold; margin-bottom:6px;">Interference Analysis</div>
    <div style="margin-bottom:4px;">
        <span style="display:inline-block; width:14px; height:14px; background:green;
                     opacity:0.6; border:1px solid green; margin-right:6px;"></span>
        PASS &mdash; within I/N limit
    </div>
    <div style="margin-bottom:4px;">
        <span style="display:inline-block; width:14px; height:14px; background:red;
                     opacity:0.6; border:1px solid red; margin-right:6px;"></span>
        FAIL &mdash; exceeds I/N limit
    </div>
    <div>
        <span style="display:inline-block; width:14px; height:2px; background:black;
                     border-top:2px dashed black; margin-right:6px; margin-bottom:3px;"></span>
        Required coordination distance
    </div>
"""
    if include_shielding:
        inner += mv.shielding_legend_rows()
    return _wrap_legend(inner)


def create_shielding_legend() -> str:
    """Stand-alone shielding legend (used when there are no PASS/FAIL sectors), minimizable."""
    return _wrap_legend(mv.shielding_legend_rows())


# ---------------------------------------------------------------------------
# Expand button (injected into the saved map HTML)
# ---------------------------------------------------------------------------
_EXPAND_CSS = """
<style id="lbc-expand-css">
.lbc-expand-ctl a { display:flex !important; align-items:center; justify-content:center; }
/* While the map is expanded the Leaflet / OpenStreetMap attribution is hidden. */
html.lbc-expanded .leaflet-control-attribution { display:none !important; }
</style>
"""

_EXPAND_JS = """
<script id="lbc-expand-js">
(function () {
  var MAP_NAME = "__MAP_NAME__";
  var SVG = function (d) {
    return '<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">' +
           '<path d="' + d + '" fill="none" stroke="#333" stroke-width="1.8" stroke-linecap="round"/></svg>';
  };
  var ICON_EXPAND = SVG("M1 5V1h4M9 1h4v4M13 9v4H9M5 13H1V9");
  var ICON_COLLAPSE = SVG("M5 1v4H1M13 5H9V1M9 13V9h4M1 9h4v4");

  function init(tries) {
    var map = window[MAP_NAME];
    if (!map || !window.L) {
      if (tries < 60) { setTimeout(function () { init(tries + 1); }, 100); }
      return;
    }
    var expanded = false, btn = null;

    function paint() {
      if (!btn) { return; }
      btn.innerHTML = expanded ? ICON_COLLAPSE : ICON_EXPAND;
      btn.title = expanded ? "Shrink map (Esc)" : "Enlarge map";
      btn.setAttribute("aria-label", btn.title);
    }
    function request() {
      if (window.parent && window.parent !== window) {
        window.parent.postMessage({ type: "lbc-map-toggle" }, "*");   // parent resizes the frame
      } else {
        window.lbcSetExpanded(!expanded);                             // map opened on its own
      }
    }
    // Called by the parent page (desktop_app.py) after it has resized / restored the frame.
    window.lbcSetExpanded = function (on) {
      expanded = !!on;
      document.documentElement.classList.toggle("lbc-expanded", expanded);
      paint();
      setTimeout(function () { map.invalidateSize(); }, 60);
    };

    var Ctl = L.Control.extend({
      options: { position: "topleft" },
      onAdd: function () {
        var div = L.DomUtil.create("div", "leaflet-bar leaflet-control lbc-expand-ctl");
        btn = L.DomUtil.create("a", "", div);
        btn.href = "#";
        btn.setAttribute("role", "button");
        paint();
        L.DomEvent.disableClickPropagation(div);
        L.DomEvent.on(btn, "click", function (ev) { L.DomEvent.preventDefault(ev); request(); });
        return div;
      }
    });
    map.addControl(new Ctl());

    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && expanded) { request(); }
    });
    // Tell the parent the map is ready, so it can re-apply "expanded" after a map rebuild.
    if (window.parent && window.parent !== window) {
      window.parent.postMessage({ type: "lbc-map-ready" }, "*");
    }
  }
  setTimeout(function () { init(0); }, 0);
})();
</script>
"""

_MAP_VAR_RE = re.compile(r"var\s+(map_[0-9a-zA-Z_]+)\s*=\s*L\.map\(")


def add_expand_control(path: Any) -> bool:
    """Inject the expand button into the saved Folium map file ``path``. True if it was added."""
    with open(path, "r", encoding="utf-8") as fh:
        html = fh.read()
    if 'id="lbc-expand-js"' in html:
        return False
    found = _MAP_VAR_RE.search(html)
    if not found:
        logger.warning("Expand button not added: no Leaflet map variable found in %s", path)
        return False
    extra = _EXPAND_CSS + _EXPAND_JS.replace("__MAP_NAME__", found.group(1))
    idx = html.rfind("</body>")
    new_html = html[:idx] + extra + html[idx:] if idx != -1 else html + extra
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(new_html)
    return True


# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
_installed = False


def install() -> None:
    """Replace the legend builders and the post-save step of map_visualization (idempotent)."""
    global _installed
    if _installed:
        return
    _installed = True

    original_localize = mv.localize_map_file

    def localize_and_enhance(path: Any, assets_dir: Optional[str] = None) -> bool:
        changed = original_localize(path, assets_dir)
        try:
            changed = add_expand_control(path) or changed
        except Exception:  # noqa: BLE001 - the map still works without the extra button
            logger.exception("Could not add the expand button to %s", path)
        return changed

    mv.create_interference_legend = create_interference_legend
    mv.create_shielding_legend = create_shielding_legend
    mv.localize_map_file = localize_and_enhance