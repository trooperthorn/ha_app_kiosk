import os
import re
import shlex
import logging
import asyncio
import time
import json
import hmac
import ssl
from security_config import effective_ha_url, load_options, standalone, validate_options, validate_url, origin
from credential_login import credential_login
from crash_monitor import cgroup_dir, watch_crashes, memory_events, process_census
from typing import Any, Dict, Optional
from urllib.parse import urlsplit
from aiohttp import ClientSession, ClientTimeout, WSMsgType, web

# Type alias for your payload
Payload = Dict[str, Any]
SHORT_TIMEOUT = 5
WATCHDOG_RENDERER_TIMEOUT = 15
WATCHDOG_FINAL_TIMEOUT = 30
WATCHDOG_FAILURE_LIMIT = 3
WATCHDOG_INTERVAL = 30
# Each poll spawns one wlr-randr process; 5s keeps the freeze prompt while
# spawning 60% fewer processes than the original 2s.
DISPLAY_POLL_INTERVAL = 5
MEMORY_LOG_INTERVAL = 1800
# Delay before a background task that raised is started again.
TASK_RESTART_DELAY = 30
API_PORT = 8034
# Chromium's own error pages (unreachable host, DNS failure, renderer crash
# recovery) all report this document URI while the renderer itself stays
# perfectly responsive; see docs/operations.md.
ERROR_PAGE_PREFIX = "chrome-error://"
# One line per this many watchdog cycles while an error page persists, so a
# Core restart does not fill the log.
ERROR_PAGE_LOG_EVERY = 10

START_TIME = time.monotonic()
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096

# Set by display_freeze_watcher, read by chromium_watchdog and health_handler;
# see docs/operations.md.
RUNTIME_STATE: Dict[str, Any] = {
    "renderer_crashes": 0,
    "last_crash": None,
    "display_on": None,
    "display_frozen": False,
    "chromium_responsive": True,
    "on_error_page": False,
    "error_page_reloads": 0,
    "unresponsive_reloads": 0,
    "container_memory_bytes": None,
    "container_memory_limit_bytes": None,
    "chromium_rss_bytes": None,
    "chromium_rss_peak_bytes": None,
    "process_census": None,
}

# CDP calls are serialized; see docs/design.md.
CDP_LOCK = asyncio.Lock()

# wlr-randr has no wildcard support; run.sh exports the real connector name.
KIOSK_OUTPUT = os.environ.get("KIOSK_OUTPUT", "")


def _static_blanking_possible() -> bool:
    """True when run.sh's own swayidle can blank the output at any time.

    run.sh exports screen_timeout as KIOSK_SCREEN_TIMEOUT. If it is absent or
    unreadable the answer is unknown, so assume blanking is possible and keep
    polling, which is the old behavior.
    """
    try:
        return int(os.environ["KIOSK_SCREEN_TIMEOUT"]) > 0
    except (KeyError, ValueError):
        return True


# Whether anything can blank the output, and the event that wakes an idle
# freeze watcher when an API command makes it possible; see
# display_freeze_watcher.
BLANKING: Dict[str, Any] = {"possible": _static_blanking_possible(), "wake": asyncio.Event()}

# The fully assembled dashboard URL (ha_url + ha_dashboard) exported by run.sh.
KIOSK_URL = os.environ.get("KIOSK_URL", "")
# Mirrors the Chromium managed policy run.sh writes; see docs/security.md.
NAVIGATION_LOCKED = os.environ.get("KIOSK_LOCK_NAVIGATION", "") == "true"
# A blocked auth redirect would just bounce back here every cycle.
RETURN_EXEMPT_PREFIXES = ("/auth/",)

# Command whitelist enforced by execute_command/start_background_command;
# see docs/security.md.
ALLOWED_COMMANDS = frozenset({"wlr-randr", "wtype", "killall", "swayidle"})

# The wlr_randr command accepts only these wlr-randr flags, and every value
# must be a plain token (connector names, modes such as 1920x1080@60Hz,
# positions such as 0,0, scales, transforms); see docs/security.md.
WLR_RANDR_FLAGS = frozenset({
    "--output", "--on", "--off", "--toggle", "--mode", "--custom-mode",
    "--preferred", "--pos", "--transform", "--scale", "--adaptive-sync", "--json",
})
WLR_RANDR_VALUE = re.compile(r"^[A-Za-z0-9._@:,+x-]{1,64}$")
WLR_RANDR_MAX_ARGS = 256
# Largest display_on blanking timeout accepted, in seconds (one day).
MAX_BLANK_TIMEOUT = 86400

CDP_BASE = "http://127.0.0.1:9222"

OPTIONS = validate_options(load_options())
API_TOKEN: Optional[str] = OPTIONS.get("api_token") or None

try:
    RETURN_TO_DASHBOARD = int(OPTIONS.get("return_to_dashboard") or 0)
except (TypeError, ValueError):
    RETURN_TO_DASHBOARD = 0

# SERVER ROUTING
# Control API commands by name. Each value is the handler wrapped by
# api_command, which checks the request body before the handler sees it.
ROUTES = {}


def _refusal(data: Payload, required, checks) -> Optional[str]:
    """Why a request body cannot go to its handler, or None when it can."""
    absent = sorted(field for field in required if field not in data)
    if absent:
        return "Request is missing " + ", ".join(absent)
    for field, check in checks.items():
        if field in data and not check(data[field]):
            return f"Request field {field} has a value this command does not accept"
    return None


def api_command(name, *, required=(), checks=None):
    """Publish a coroutine as the control API command `name`.

    Every field listed in `required` must be in the request body, and a
    field that has an entry in `checks` must pass it whenever it is sent.
    A request that fails either test gets an error response and the
    handler never runs, so handlers can trust their inputs instead of
    turning a bad request into an exception and a 500. The coroutine is
    returned unchanged so tests and other code can still call it directly.
    """
    field_checks = dict(checks or {})

    def publish(handler):
        async def guarded(data: Payload) -> Dict[str, Any]:
            reason = _refusal(data, required, field_checks)
            if reason is not None:
                return {"success": False, "error": reason}
            return await handler(data)

        ROUTES[name] = guarded
        return handler

    return publish


async def execute_command(cmd_list, timeout=SHORT_TIMEOUT, log_prefix="", print_stdout=True):
    """Safe execution wrapper enforcing the command whitelist."""
    if not cmd_list or cmd_list[0] not in ALLOWED_COMMANDS:
        return {"success": False, "error": "Command is not whitelisted."}
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd_list, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except (TimeoutError, asyncio.CancelledError):
            proc.kill()
            await proc.communicate()
            raise
        if print_stdout and stdout:
            logging.info("[%s] stdout: %s", log_prefix, stdout.decode().strip())
        if stderr:
            logging.warning("[%s] stderr: %s", log_prefix, stderr.decode().strip())
        return {"success": proc.returncode == 0, "stdout": stdout.decode(), "stderr": stderr.decode()}
    except Exception as e:
        logging.exception("[%s] execution failed", log_prefix)
        return {"success": False, "error": str(e)}


async def query_display_on() -> Optional[bool]:
    """Query wlr-randr for the current output power state, or None on failure."""
    result = await execute_command(
        ["wlr-randr"], print_stdout=False, timeout=SHORT_TIMEOUT,
        log_prefix="display_poll",
    )
    if not result["success"]:
        return None
    return "Enabled: yes" in result["stdout"]


async def start_background_command(cmd_list, log_prefix=""):
    """Start a whitelisted long-running process without waiting for exit."""
    if not cmd_list or cmd_list[0] not in ALLOWED_COMMANDS:
        return {"success": False, "error": "Command is not whitelisted."}
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd_list,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.sleep(0.2)
        if proc.returncode is not None:
            return {
                "success": False,
                "error": f"Command exited immediately with status {proc.returncode}",
            }
        logging.info("[%s] started PID %d", log_prefix, proc.pid)
        return {"success": True, "pid": proc.pid}
    except Exception as exc:
        logging.exception("[%s] background start failed", log_prefix)
        return {"success": False, "error": str(exc)}


def _read_int(path: str) -> Optional[int]:
    try:
        with open(path, encoding="utf-8") as handle:
            return int(handle.read().strip())
    except (OSError, ValueError):
        return None


def container_memory() -> tuple:
    """(used, limit) bytes for this container, or (None, None).

    cgroup v2 first, then v1. An "unlimited" v1 limit is a sentinel near the
    word size rather than a real number, so it is reported as no limit.
    """
    base = cgroup_dir()
    used = _read_int(base + "/memory.current")
    if used is not None:
        limit = _read_int(base + "/memory.max")  # "max" -> None
        return used, limit
    used = _read_int("/sys/fs/cgroup/memory/memory.usage_in_bytes")
    limit = _read_int("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    if limit is not None and limit > (1 << 60):
        limit = None
    return used, limit


def chromium_rss() -> tuple:
    """(summed RSS bytes, process count) for Chromium's process tree.

    Chromium is multi-process and RSS counts shared pages once per process,
    so this over-reports somewhat. It is a trend line for "is memory
    climbing between restarts", not an accounting figure.
    """
    # comm is the same name status reports, but the kernel renders one short
    # line for it instead of the whole status file, and statm's second field
    # is the same RSS as status's VmRSS, in pages. Only Chromium's own
    # processes get the second read.
    total = 0
    count = 0
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/comm", "rb") as handle:
                if not handle.read(5).startswith(b"chrom"):
                    continue
            with open(f"/proc/{entry}/statm", "rb") as handle:
                total += int(handle.read().split()[1]) * PAGE_SIZE
            count += 1
        except (OSError, ValueError, IndexError):
            continue
    return (total, count) if count else (None, 0)


def _mib(value: Optional[int]) -> str:
    return "unknown" if value is None else f"{value / (1024 * 1024):.0f} MiB"


async def memory_reporter():
    """Log a periodic memory line so resource questions have evidence.

    Answering "is the kiosk crashing because it is out of memory" from a
    support log needs a trend, not a snapshot taken after the fact; see
    docs/operations.md.
    """
    while True:
        # A /proc walk over every process; run it in a thread so it never
        # delays an API request or a CDP round trip on the event loop.
        used, limit = await asyncio.to_thread(container_memory)
        rss, procs = await asyncio.to_thread(chromium_rss)
        RUNTIME_STATE["container_memory_bytes"] = used
        RUNTIME_STATE["container_memory_limit_bytes"] = limit
        RUNTIME_STATE["chromium_rss_bytes"] = rss
        if rss is not None:
            peak = RUNTIME_STATE["chromium_rss_peak_bytes"]
            if peak is None or rss > peak:
                RUNTIME_STATE["chromium_rss_peak_bytes"] = rss

        share = ""
        if used is not None and limit:
            share = f" ({used / limit:.0%} of {_mib(limit)})"
        logging.info(
            "Memory: container %s%s, Chromium summed RSS %s across %d process(es), sampled RSS peak %s (shared pages counted per process).",
            _mib(used),
            share,
            _mib(rss),
            procs,
            _mib(RUNTIME_STATE["chromium_rss_peak_bytes"]),
        )
        await asyncio.sleep(MEMORY_LOG_INTERVAL)


# One HTTP client for every DevTools call this process makes, instead of a
# new session (connector, resolver) per call. Bound to the running loop and
# recreated if that loop changes, as it does between test cases.
_HTTP: Dict[str, Any] = {"loop": None, "session": None}


def http_session() -> ClientSession:
    loop = asyncio.get_running_loop()
    session = _HTTP["session"]
    if session is None or session.closed or _HTTP["loop"] is not loop:
        session = ClientSession()
        _HTTP.update(loop=loop, session=session)
    return session


async def read_cdp_targets(timeout: float = SHORT_TIMEOUT):
    """Read Chromium's DevTools target list."""
    async with http_session().get(
        f"{CDP_BASE}/json", timeout=ClientTimeout(total=timeout)
    ) as response:
        response.raise_for_status()
        return await response.json(content_type=None)


async def cdp_page_command(
    method: str,
    params: Optional[Dict[str, Any]] = None,
    timeout: float = SHORT_TIMEOUT,
    log_failure: bool = True,
) -> Dict[str, Any]:
    """Send one serialized command to the first Chromium page target."""
    try:
        async with CDP_LOCK, asyncio.timeout(timeout + SHORT_TIMEOUT):
            targets = await read_cdp_targets(min(timeout, SHORT_TIMEOUT))
            page = next((target for target in targets if target.get("type") == "page"), None)
            if not page or not page.get("webSocketDebuggerUrl"):
                return {"success": False, "error": "No Chromium page target found"}

            async with http_session().ws_connect(
                page["webSocketDebuggerUrl"],
                receive_timeout=timeout,
            ) as ws:
                await ws.send_json({"id": 1, "method": method, "params": params or {}})
                async for message in ws:
                    if message.type == WSMsgType.TEXT:
                        response = json.loads(message.data)
                        if response.get("id") != 1:
                            continue
                        if "error" in response:
                            return {"success": False, "error": response["error"]}
                        return {"success": True, "result": response.get("result", {})}
                    if message.type in (WSMsgType.CLOSED, WSMsgType.ERROR):
                        break
            return {"success": False, "error": "Chromium closed the CDP connection"}
    except TimeoutError:
        error = f"CDP command {method} timed out after {timeout:g}s"
        if log_failure:
            logging.warning(error)
        return {"success": False, "error": error, "timed_out": True}
    except Exception as exc:
        if log_failure:
            logging.exception("CDP command %s failed", method)
        return {"success": False, "error": str(exc)}


def same_origin(url: str, reference: str) -> bool:
    """True when both URLs share a scheme, host and port."""
    try:
        return origin(url) == origin(reference)
    except ValueError:
        return False


def on_dashboard(url: str) -> bool:
    """True when the page is still somewhere inside the kiosk dashboard.

    Sub-views such as /lovelace/kitchen count as the dashboard: bouncing a
    wall panel back to the first view every cycle would be a bug, not
    lockdown. Only leaving the dashboard's own path counts as wandering.
    """
    if not KIOSK_URL or not url:
        return True
    if not same_origin(url, KIOSK_URL):
        return False
    path = urlsplit(url).path.rstrip("/")
    if path.startswith(RETURN_EXEMPT_PREFIXES):
        return True
    home = urlsplit(KIOSK_URL).path.rstrip("/")
    return path == home or path.startswith(home + "/")


async def current_page_url() -> Optional[str]:
    """URL of the first Chromium page target, or None if it cannot be read."""
    try:
        targets = await read_cdp_targets()
    except Exception:
        return None
    return next((t.get("url", "") for t in targets if t.get("type") == "page"), None)


async def report_browser_timezone():
    """Read the real renderer's timezone once it is available at startup."""
    for _ in range(12):
        await asyncio.sleep(10)
        result = await cdp_page_command(
            "Runtime.evaluate",
            {"expression": "JSON.stringify({zone: Intl.DateTimeFormat().resolvedOptions().timeZone, local: new Date().toString()})",
             "returnByValue": True},
            timeout=5,
            log_failure=False,
        )
        if result["success"]:
            value = result["result"].get("result", {}).get("value")
            if isinstance(value, str):
                logging.info("Chromium time zone: %s (requested TZ=%s)", value, os.environ.get("TZ", "unset"))
                return
    logging.warning("Could not verify Chromium time zone at startup.")


# Require a rendered surface and animation progress, not merely a live JS VM.
# Walk open shadow roots because Home Assistant renders its UI inside them.
# The walk runs on the dashboard's own main thread every watchdog cycle, and
# getComputedStyle/getBoundingClientRect force style and layout, so it stops
# at the first visible content instead of visiting the whole tree: on a
# healthy dashboard that is a handful of elements, not thousands. Skipped
# subtrees and the answer are unchanged.
DISPLAY_PROBE = r"""new Promise(resolve => {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const SKIP = new Set(['HEAD','SCRIPT','STYLE','TEMPLATE','NOSCRIPT']);
    const MEDIA = new Set(['CANVAS','VIDEO','IMG','SVG','INPUT','BUTTON']);
    function scan(root) {
      for (const el of root.children || []) {
        if (SKIP.has(el.tagName)) continue;
        const style = getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' ||
            Number(style.opacity) === 0) continue;
        const r = el.getBoundingClientRect();
        const visible = r.width > 0 && r.height > 0 && r.bottom > 0 &&
          r.right > 0 && r.top < innerHeight && r.left < innerWidth;
        if (visible) {
          if (MEDIA.has(el.tagName)) return true;
          for (const n of el.childNodes)
            if (n.nodeType === Node.TEXT_NODE && n.textContent.trim()) return true;
        }
        if (el.shadowRoot && scan(el.shadowRoot)) return true;
        if (scan(el)) return true;
      }
      return false;
    }
    const content = document.body ? scan(document.documentElement) : false;
    resolve({uri: document.documentURI, visible: content,
      ready: document.readyState !== 'loading'});
  }));
})"""


async def display_health_probe(timeout):
    result = await cdp_page_command(
        "Runtime.evaluate",
        {"expression": DISPLAY_PROBE, "returnByValue": True, "awaitPromise": True},
        timeout=timeout, log_failure=False,
    )
    value = result.get("result", {}).get("result", {}).get("value")
    RUNTIME_STATE["on_error_page"] = bool(
        isinstance(value, dict) and isinstance(value.get("uri"), str)
        and value["uri"].startswith(ERROR_PAGE_PREFIX))
    healthy = (result.get("success") and isinstance(value, dict)
               and value.get("visible") is True and value.get("ready") is True
               and isinstance(value.get("uri"), str)
               and not value["uri"].startswith(ERROR_PAGE_PREFIX))
    return bool(healthy)


async def chromium_watchdog():
    """Restart on a recorded crash or persistent rendering failure.

    Intentional display-off remains exempt. DOM and animation checks cannot
    prove that a physical monitor is receiving pixels.
    """
    failures = 0
    await asyncio.sleep(20)
    while True:
        if RUNTIME_STATE["renderer_crashes"]:
            logging.error("Watchdog: recorded Chromium crash; restarting kiosk.")
            await execute_command(["killall", "cage"], log_prefix="watchdog")
            return
        if RUNTIME_STATE["display_frozen"]:
            await asyncio.sleep(WATCHDOG_INTERVAL)
            continue

        healthy = await display_health_probe(WATCHDOG_RENDERER_TIMEOUT)
        RUNTIME_STATE["chromium_responsive"] = healthy
        if healthy:
            if failures:
                logging.info("Watchdog: visible page content and animation checks recovered.")
            failures = 0
        else:
            failures += 1
            used, limit = container_memory()
            rss, procs = chromium_rss()
            logging.warning(
                "Display failure diagnostics: container=%s limit=%s; summed RSS=%s "
                "processes=%d; memory.events=%s; last_crash=%s",
                _mib(used), _mib(limit), _mib(rss), procs,
                memory_events(), RUNTIME_STATE["last_crash"],
            )
            logging.warning("Watchdog: display health failed (%d/%d).",
                            failures, WATCHDOG_FAILURE_LIMIT)
            if failures == 1:
                RUNTIME_STATE["unresponsive_reloads"] += 1
                await cdp_page_command("Page.reload", {"ignoreCache": False},
                                       timeout=WATCHDOG_RENDERER_TIMEOUT,
                                       log_failure=False)
            if failures >= WATCHDOG_FAILURE_LIMIT:
                # Never cancel restart just because evaluating '1' succeeds.
                if not await display_health_probe(WATCHDOG_FINAL_TIMEOUT):
                    logging.error("Watchdog: display health failed final confirmation; restarting kiosk.")
                    await execute_command(["killall", "cage"], log_prefix="watchdog")
                    return
                failures = 0
                RUNTIME_STATE["chromium_responsive"] = True
        await asyncio.sleep(WATCHDOG_INTERVAL)


async def display_freeze_watcher():
    """Freeze Chromium's page lifecycle while the output is blanked.

    The physical output can go dark through three independent paths --
    run.sh's static swayidle process, a second swayidle started by
    display_on's `timeout` argument, or a direct display_off/wlr_randr call --
    none of which know about this server. Polling wlr-randr instead of
    hooking each path is what makes freezing cover all three; see
    docs/operations.md.
    """
    if not KIOSK_OUTPUT:
        logging.info("Freeze watcher: KIOSK_OUTPUT is not set; not starting.")
        return

    while True:
        await _freeze_poll()
        # With no static swayidle and no blanking API call yet, nothing can
        # turn the output off, so polling would only spawn wlr-randr for
        # nothing. Sleep until an API command that can blank it wakes us.
        if (not BLANKING["possible"] and RUNTIME_STATE["display_on"] is True
                and not RUNTIME_STATE["display_frozen"]):
            logging.info("Freeze watcher idle: screen_timeout is 0 and no API "
                         "display command has run, so nothing can blank the output.")
            await BLANKING["wake"].wait()
            logging.info("Freeze watcher polling: a display command may blank the output.")
            continue
        await asyncio.sleep(DISPLAY_POLL_INTERVAL)


def note_blanking_possible():
    """Record that the output may now be blanked and wake the freeze watcher."""
    BLANKING["possible"] = True
    BLANKING["wake"].set()


async def _freeze_poll():
    """Read the output's power state once and freeze or thaw the page to match."""
    is_on = await query_display_on()
    if is_on is None:
        return
    RUNTIME_STATE["display_on"] = is_on
    should_freeze = not is_on
    if should_freeze == RUNTIME_STATE["display_frozen"]:
        return
    state = "frozen" if should_freeze else "active"
    result = await cdp_page_command(
        "Page.setWebLifecycleState", {"state": state}, log_failure=False
    )
    if result["success"]:
        RUNTIME_STATE["display_frozen"] = should_freeze
        logging.info(
            "Freeze watcher: output %s -> page %s",
            "off" if should_freeze else "on",
            state,
        )


async def dashboard_return_watcher():
    """Send the browser home after it has wandered off the dashboard.

    The Chromium policy stops navigation to another host, but Home Assistant
    is a single-page app: moving from the dashboard to Settings or Developer
    tools is client-side routing, which no URL policy can see. Polling the
    current page and navigating back is the only thing that covers it; the
    real fix for a shared panel is a non-admin Home Assistant user, and
    docs/security.md says so.
    """
    if RETURN_TO_DASHBOARD <= 0:
        return
    if not KIOSK_URL:
        logging.warning(
            "return_to_dashboard is set but KIOSK_URL is not in the environment; "
            "the dashboard return watcher was NOT started."
        )
        return

    logging.info(
        "Dashboard return watcher: checking every %ds, home is %s",
        RETURN_TO_DASHBOARD,
        KIOSK_URL,
    )
    while True:
        await asyncio.sleep(RETURN_TO_DASHBOARD)
        # A blanked screen has a frozen page lifecycle; navigating it would
        # only fight display_freeze_watcher.
        if RUNTIME_STATE["display_frozen"]:
            continue
        url = await current_page_url()
        if url is None or on_dashboard(url):
            continue
        logging.info("Dashboard return watcher: page is at %s, navigating home.", url)
        result = await cdp_page_command("Page.navigate", {"url": KIOSK_URL})
        if not result["success"]:
            logging.warning(
                "Dashboard return watcher: navigation home failed: %s",
                result.get("error"),
            )


# WAYLAND API ENDPOINTS

@api_command("refresh_browser")
async def handle_refresh_browser(data: Payload) -> Dict[str, Any]:
    """Reload the kiosk page through Chromium's DevTools protocol."""
    return await cdp_page_command("Page.reload", {"ignoreCache": False})


@api_command("is_display_on")
async def handle_is_display_on(data: Payload) -> Dict[str, Any]:
    """Report the output's power state as wlr-randr sees it."""
    state = await query_display_on()
    if state is None:
        return {"success": False, "error": "wlr-randr could not report the output state"}
    logging.info("Control API: output %s is powered %s",
                 KIOSK_OUTPUT or "(not set)", "on" if state else "off")
    return {"success": True, "display_on": state}


@api_command("screenshot")
async def handle_screenshot(data: Payload) -> Dict[str, Any]:
    """Capture the current Chromium frame via CDP, base64-encoded PNG."""
    result = await cdp_page_command("Page.captureScreenshot", {"format": "png"})
    if not result["success"]:
        return result
    return {"success": True, "format": "png", "data": result["result"].get("data", "")}


def valid_blank_timeout(value) -> bool:
    """None, or whole seconds from 0 (disable) to one day; never a bool."""
    return value is None or (type(value) is int and 0 <= value <= MAX_BLANK_TIMEOUT)


def wlr_randr_arguments(value) -> Optional[list]:
    """The argument list for the wlr_randr command, or None if refused.

    Only the flags in WLR_RANDR_FLAGS, each value a plain token; nothing
    that could name a file, open a pipe or reach another program.
    """
    if not isinstance(value, str) or len(value) > WLR_RANDR_MAX_ARGS:
        return None
    try:
        args = shlex.split(value)
    except ValueError:
        return None
    for arg in args:
        if arg.startswith("-"):
            if arg not in WLR_RANDR_FLAGS:
                return None
        elif not WLR_RANDR_VALUE.match(arg):
            return None
    return args


NO_OUTPUT_ERROR = "No output is selected (KIOSK_OUTPUT is empty), so there is nothing to switch."


def _power_command(state: str) -> list:
    """wlr-randr arguments that switch the kiosk output to `state` (on or off)."""
    return ["wlr-randr", "--output", KIOSK_OUTPUT, f"--{state}"]


def _blanking_plan(seconds: Optional[int]) -> tuple:
    """Commands that apply display_on's timeout, as (awaited, detached).

    No timeout leaves the running swayidle alone. Zero stops it, so the
    screen no longer blanks. Any other value stops it and starts a new
    swayidle that powers the output off after that many idle seconds and
    back on at the next input. swayidle stays running, so it is started
    detached instead of awaited.
    """
    if seconds is None:
        return [], []
    stop_idle = [["killall", "swayidle"]]
    if seconds == 0:
        return stop_idle, []
    idle = [
        "swayidle", "-w",
        "timeout", str(seconds), shlex.join(_power_command("off")),
        "resume", shlex.join(_power_command("on")),
    ]
    return stop_idle, [idle]


@api_command("display_on", checks={"timeout": valid_blank_timeout})
async def handle_display_on(data: Payload) -> Dict[str, Any]:
    """Power the output on; with `timeout`, also reset idle blanking.

    Every step runs even when an earlier one fails, and each step's own
    result is returned in order, so a caller can see which one failed.
    """
    if not KIOSK_OUTPUT:
        return {"success": False, "error": NO_OUTPUT_ERROR}
    seconds = data.get("timeout")
    awaited, detached = _blanking_plan(seconds)
    if detached:
        # A positive timeout starts a swayidle that can blank the output.
        note_blanking_possible()
    steps = []
    for command in [_power_command("on"), *awaited]:
        steps.append(await execute_command(command, timeout=SHORT_TIMEOUT, log_prefix="display_on"))
    for command in detached:
        steps.append(await start_background_command(command, log_prefix="display_on"))
    failures = [step for step in steps if not step["success"]]
    if seconds is None:
        blanking = "idle blanking unchanged"
    elif seconds == 0:
        blanking = "idle blanking off"
    else:
        blanking = f"idle blanking after {seconds} s"
    logging.info("Control API: output %s on, %s, %d of %d step(s) failed",
                 KIOSK_OUTPUT, blanking, len(failures), len(steps))
    return {"success": not failures, "results": steps}


@api_command("display_off")
async def handle_display_off(data: Payload) -> Dict[str, Any]:
    """Power the output off now, without changing idle blanking."""
    if not KIOSK_OUTPUT:
        return {"success": False, "error": NO_OUTPUT_ERROR}
    note_blanking_possible()
    outcome = await execute_command(_power_command("off"), timeout=SHORT_TIMEOUT, log_prefix="display_off")
    return {"success": bool(outcome["success"])}


@api_command("wlr_randr", required=("args",),
             checks={"args": lambda value: wlr_randr_arguments(value) is not None})
async def handle_wlr_randr(data: Payload) -> Dict[str, Any]:
    """Run wlr-randr with whitelisted flags only; see docs/security.md."""
    args_list = wlr_randr_arguments(data["args"])
    # --off and --toggle blank directly; any reconfiguration may, so wake.
    note_blanking_possible()
    result = await execute_command(["wlr-randr"] + args_list, timeout=SHORT_TIMEOUT, log_prefix="wlr_randr")
    return {"success": result["success"], "result": result}


@api_command("launch_url")
async def handle_launch_url(data: Payload) -> Dict[str, Any]:
    """Redirect browser to given URL via Chrome DevTools Protocol."""
    if data.get("url"):
        url = str(data["url"])
    else:
        try:
            url = KIOSK_URL or effective_ha_url(OPTIONS)
        except ValueError as error:
            return {"success": False, "error": str(error)}
    if url != "about:blank":
        try:
            validate_url(url, OPTIONS.get('allow_http', True))
        except ValueError as error:
            return {"success": False, "error": str(error)}
    # Chromium would refuse this anyway once lock_navigation is on; refusing
    # it here turns a silently blocked page into an answer the caller can act
    # on. Origins in allowed_origins are deliberately not accepted here: they
    # exist so dashboard cards can embed a site in an iframe, not so the API
    # can put one full-screen. See docs/security.md.
    if (
        NAVIGATION_LOCKED
        and KIOSK_URL
        and url != "about:blank"
        and not same_origin(url, KIOSK_URL)
    ):
        return {
            "success": False,
            "error": (
                "lock_navigation is enabled and launch_url loads only the "
                "Home Assistant origin "
                f"{urlsplit(KIOSK_URL).scheme}://{urlsplit(KIOSK_URL).netloc}; "
                "origins in allowed_origins are for embedded frames only."
            ),
        }
    result = await cdp_page_command("Page.navigate", {"url": url})
    if result["success"]:
        result["url"] = url
    return result

# SERVER INITIALIZATION & WATCHDOG EXECUTION


def bearer_ok(request) -> bool:
    """Constant-time check of the Authorization header against api_token."""
    if not API_TOKEN:
        return False
    auth_header = request.headers.get('Authorization', '')
    return hmac.compare_digest(auth_header.encode(), f'Bearer {API_TOKEN}'.encode())


async def api_handler(request):
    """Handles incoming POST requests and routes them to the correct function."""
    if not OPTIONS.get('control_api_enabled', False) or not API_TOKEN:
        return web.json_response({"success": False, "error": "Control API disabled"}, status=503)
    if request.headers.get('Origin') is not None:
        return web.json_response({"success": False, "error": "Browser-origin requests are not accepted"}, status=403)
    if not bearer_ok(request):
        return web.json_response({"success": False, "error": "Unauthorized"}, status=401)
    if request.content_type != 'application/json':
        return web.json_response({"success": False, "error": "Use application/json"}, status=415)

    try:
        data = await request.json()
    except Exception:
        return web.json_response({"success": False, "error": "Invalid JSON body"}, status=400)

    if not isinstance(data, dict) or not isinstance(data.get('command'), str):
        return web.json_response({"success": False, "error": "Expected an object with a command string"}, status=400)
    command = data.get("command")
    if command not in ROUTES:
        return web.json_response({"success": False, "error": f"Unknown command: {command}"}, status=400)

    try:
        result = await ROUTES[command](data)
        return web.json_response(result)
    except Exception:
        # Log the real exception server-side, but don't leak internals to
        # the caller.
        logging.exception("Unhandled error handling command: %s", command)
        return web.json_response({"success": False, "error": "Internal server error"}, status=500)


async def health_handler(request):
    """Unauthenticated read-only status, for external monitoring; see
    docs/security.md for why this endpoint carries no token check.

    Counters only. last_crash names the page that died (its path), so it is
    included only for a caller that presents the API token.
    """
    status = {
        "success": True,
        "app_uptime_seconds": round(time.monotonic() - START_TIME, 1),
        "display_on": RUNTIME_STATE["display_on"],
        "display_frozen": RUNTIME_STATE["display_frozen"],
        "chromium_responsive": RUNTIME_STATE["chromium_responsive"],
        "navigation_locked": NAVIGATION_LOCKED,
        "renderer_crashes": RUNTIME_STATE["renderer_crashes"],
        "on_error_page": RUNTIME_STATE["on_error_page"],
        "error_page_reloads": RUNTIME_STATE["error_page_reloads"],
        "unresponsive_reloads": RUNTIME_STATE["unresponsive_reloads"],
        "container_memory_bytes": RUNTIME_STATE["container_memory_bytes"],
        "container_memory_limit_bytes": RUNTIME_STATE["container_memory_limit_bytes"],
        "chromium_rss_bytes": RUNTIME_STATE["chromium_rss_bytes"],
        "chromium_rss_peak_bytes": RUNTIME_STATE["chromium_rss_peak_bytes"],
    }
    if bearer_ok(request):
        status["last_crash"] = RUNTIME_STATE["last_crash"]
    return web.json_response(status)


# The event loop keeps only weak references to tasks; holding them here stops
# a running watcher from being garbage-collected mid-flight.
BACKGROUND_TASKS: set = set()


def start_supervised(name, factory, restart_delay=TASK_RESTART_DELAY):
    """Run factory() as a named background task that is never lost silently.

    A task that returns normally is finished (the watchdog returns after it
    has stopped Cage). A task that raises is logged with its traceback and
    started again after restart_delay, so one unexpected error cannot leave
    the kiosk without its watchdog or freeze watcher.
    """
    async def runner():
        while True:
            try:
                await factory()
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.exception(
                    "Background task %s failed; restarting it in %ds.", name, restart_delay
                )
                await asyncio.sleep(restart_delay)

    task = asyncio.create_task(runner(), name=name)
    BACKGROUND_TASKS.add(task)
    task.add_done_callback(BACKGROUND_TASKS.discard)
    return task


def api_bind_address() -> str:
    """Where the control API listens.

    In the container the address is on the Supervisor bridge only (no
    published ports), so every interface is right. On a standalone host every
    interface is the LAN, so the default there is loopback and exposing it is
    an explicit KIOSK_API_BIND choice; see pi/README.md.
    """
    configured = os.environ.get('KIOSK_API_BIND')
    if configured:
        return configured
    return '127.0.0.1' if standalone() else '0.0.0.0'  # nosec B104


def api_ssl_context() -> Optional[ssl.SSLContext]:
    """TLS for the control API when KIOSK_API_TLS_CERT and _KEY are set.

    Loaded before the privilege drop so the key file can stay root-only.
    Setting only one of the two is a configuration error, not plain HTTP.
    """
    cert = os.environ.get('KIOSK_API_TLS_CERT')
    key = os.environ.get('KIOSK_API_TLS_KEY')
    if not cert and not key:
        return None
    if not (cert and key):
        raise ValueError('Set both KIOSK_API_TLS_CERT and KIOSK_API_TLS_KEY, or neither')
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    return context


def is_loopback(address: str) -> bool:
    return address in ('127.0.0.1', '::1', 'localhost') or address.startswith('127.')


async def main(ssl_context: Optional[ssl.SSLContext] = None):
    logging.info("Starting kiosk watchdog services...")
    start_supervised("credential_login", lambda: credential_login(OPTIONS, cdp_page_command))
    start_supervised("report_browser_timezone", report_browser_timezone)
    start_supervised("watch_crashes", lambda: watch_crashes(RUNTIME_STATE))
    logging.info("Browser crash event monitor initialized (no ptrace capability).")
    start_supervised("process_census", lambda: process_census(RUNTIME_STATE))
    logging.info("Chromium process census initialized (logs when a child process or target comes or goes).")
    start_supervised("chromium_watchdog", chromium_watchdog)
    logging.info("Chromium Watchdog initialized.")
    start_supervised("display_freeze_watcher", display_freeze_watcher)
    logging.info("Display freeze watcher initialized.")
    start_supervised("dashboard_return_watcher", dashboard_return_watcher)
    start_supervised("memory_reporter", memory_reporter)
    logging.info("Memory reporter initialized (one line every %ds).", MEMORY_LOG_INTERVAL)

    if OPTIONS.get('control_api_enabled', False):
        app = web.Application(client_max_size=16 * 1024)
        app.router.add_post('/api', api_handler)
        app.router.add_get('/api/health', health_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        bind = api_bind_address()
        site = web.TCPSite(runner, bind, API_PORT, reuse_address=True, ssl_context=ssl_context)
        await site.start()
        scheme = 'HTTPS' if ssl_context else 'HTTP'
        logging.info('Authenticated control API listening on %s port %d (%s).', bind, API_PORT, scheme)
        if standalone() and not ssl_context and not is_loopback(bind):
            logging.warning(
                'The control API is reachable from the network over plain HTTP, so its '
                'bearer token crosses the network unencrypted. Set KIOSK_API_TLS_CERT and '
                'KIOSK_API_TLS_KEY, or limit port %d to the Home Assistant host with a '
                'firewall rule; see pi/README.md.', API_PORT)
    else:
        logging.info('Control API disabled; browser watchdog remains active.')

    await asyncio.Event().wait()


def run():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
    # Everything that needs root (the 0600 options file, a root-only TLS key)
    # has been read by now: OPTIONS at import, the TLS context here. The
    # network-facing server itself runs as the unprivileged kiosk user, which
    # owns Cage, Chromium and the Wayland socket it drives.
    ssl_context = api_ssl_context()
    if os.geteuid() == 0:
        from prepare_runtime import drop_privileges
        drop_privileges()
        logging.info("Control API and watchdog running as the kiosk user.")
    asyncio.run(main(ssl_context))


if __name__ == "__main__":
    run()
