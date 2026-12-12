"""Open a new tab without taking the user's focus.

On macOS, Playwright's `context.new_page()` over CDP makes a headed Chrome the
frontmost app. `Target.createTarget` with `background: True` opens the tab
behind whatever the user is doing. Anything that is not a headed browser we are
connected to over CDP (Playwright-launched, headless, or any CDP error) uses
plain `context.new_page()`.
"""

from __future__ import annotations

import time
from typing import Any

_WAIT_S = 5.0
_POLL_S = 0.05


def _target_id(context: Any, page: Any) -> str | None:
    session = None
    try:
        session = context.new_cdp_session(page)
        info = session.send("Target.getTargetInfo")
        return (info.get("targetInfo") or {}).get("targetId")
    except Exception:  # noqa: BLE001 — a page we cannot identify is simply not a match
        return None
    finally:
        if session is not None:
            try:
                session.detach()
            except Exception:  # noqa: BLE001
                pass


def open_background_page(context: Any, browser: Any = None) -> Any:
    """Return a new page in `context`, opened in the background when that is possible."""
    browser = browser if browser is not None else getattr(context, "browser", None)
    if browser is None:
        return context.new_page()
    cdp = None
    target_id = None
    try:
        cdp = browser.new_browser_cdp_session()
        product = str((cdp.send("Browser.getVersion") or {}).get("product", ""))
        if "headless" in product.lower():
            return context.new_page()
        before = set(map(id, context.pages))
        created = cdp.send("Target.createTarget", {"url": "about:blank", "background": True})
        target_id = created["targetId"]
        deadline = time.monotonic() + _WAIT_S
        while True:
            for page in list(context.pages):
                if id(page) not in before and _target_id(context, page) == target_id:
                    return page
            if time.monotonic() >= deadline:
                break
            cdp.send("Target.getTargets")  # a round trip lets Playwright register the new page
            time.sleep(_POLL_S)
    except Exception:  # noqa: BLE001 — any CDP trouble falls back to the normal path
        pass
    if cdp is not None and target_id:
        try:
            cdp.send("Target.closeTarget", {"targetId": target_id})
        except Exception:  # noqa: BLE001
            pass
    return context.new_page()
