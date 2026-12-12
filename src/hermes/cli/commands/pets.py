"""Commands for the same profile-local pets used by the desktop."""

import base64
import io
import shutil
import sys
import time
from typing import TYPE_CHECKING

import httpx

from hermes.cli.context import Context
from hermes.core.config.store import Unreadable
from hermes.core.scalars import parse_bool
from hermes.store import pets
from hermes.tools.media import petdex

if TYPE_CHECKING:
    from PIL import Image

_LEGACY = ("idle", "wave", "run", "failed", "review", "jump")
_CURRENT = ("idle", "running-right", "running-left", "wave", "jump", "failed", "waiting", "run", "review")


def _list(ctx: Context, store: pets.Pets) -> None:
    args = ctx.args
    local = store.installed()
    if args.installed:
        if not local:
            print("No pets installed. Try: hermes pets install boba")
            return
        print(f"Installed pets ({len(local)}):")
        for pet in local:
            print(f"  {pet.slug:<24} {pet.name}")
        return
    query = args.query.strip().lower()
    found = [item for item in petdex.gallery(ctx.environ) if query in item.slug.lower() or query in item.name.lower()]
    match = " matching " + repr(query) if query else ""
    print(f"petdex gallery — {len(found)} pet(s){match}:")
    installed = {pet.slug for pet in local}
    for item in found[:args.limit if args.limit > 0 else None]:
        mark = "✓" if item.slug in installed else " "
        print(f"  {mark} {item.slug:<28} {item.name}  ({item.kind})")
    if 0 < args.limit < len(found):
        print(f"  … {len(found) - args.limit} more (use --limit 0 or --query to filter)")
    print("\nInstall one with: hermes pets install <slug>")


def _mode(ctx: Context, configured: str) -> str:
    if configured != "auto":
        return configured
    if ctx.environ.get("KITTY_WINDOW_ID") or ctx.environ.get("TERM") == "xterm-kitty":
        return "kitty"
    return "iterm" if ctx.environ.get("TERM_PROGRAM") == "iTerm.app" else "unicode"


def _blocks(frame: Image.Image, cols: int) -> str:
    height = max(2, round(cols * 208 / 192 / 2) * 2)
    image = frame.resize((cols, height))
    output = []
    for y in range(0, height, 2):
        row = []
        for x in range(cols):
            top = image.getpixel((x, y))
            bottom = image.getpixel((x, y + 1))
            if not isinstance(top, tuple) or not isinstance(bottom, tuple):
                continue
            colors = []
            for code, pixel in ((38, top), (48, bottom)):
                if pixel[3] > 64:
                    colors.append(f"\x1b[{code};2;{pixel[0]};{pixel[1]};{pixel[2]}m")
            if top[3] <= 64 and bottom[3] > 64:
                row.append(colors[-1] + " ")
            else:
                row.append("".join(colors) + ("▀" if top[3] > 64 else " "))
            row.append("\x1b[0m")
        output.append("".join(row))
    return "\r\n".join(output)


def _frame(frame: Image.Image, mode: str, cols: int) -> str:
    if mode not in ("kitty", "iterm"):
        return _blocks(frame, cols)
    data = io.BytesIO()
    frame.save(data, "PNG")
    payload = base64.b64encode(data.getvalue()).decode("ascii")
    if mode == "iterm":
        return f"\x1b]1337;File=inline=1;width={cols}:{payload}\a"
    parts = []
    for start in range(0, len(payload), 4096):
        more = int(start + 4096 < len(payload))
        header = f"a=T,f=100,t=d,c={cols},q=2," if not start else ""
        parts.append(f"\x1b_G{header}m={more};{payload[start:start + 4096]}\x1b\\")
    return "".join(parts)


def _frames(sheet: Image.Image, row: int) -> list[Image.Image]:
    """Petdex rows are left-packed. Stop at the first transparent cell."""
    frames = []
    y = row * 208
    for index in range(min(sheet.width // 192, 6)):
        x = 192 * index
        frame = sheet.crop((x, y, x + 192, y + 208))
        if max(frame.getchannel("A").tobytes()) <= 8:
            break
        frames.append(frame)
    return frames


def _show(ctx: Context, store: pets.Pets) -> None:
    from PIL import Image

    args = ctx.args
    cfg = store.settings()
    chosen = args.slug or cfg.get("slug")
    local = store.installed()
    pet = next((item for item in local if item.slug == chosen), local[0] if local else None)
    if pet is None:
        raise pets.PetError("no pet to show — run: hermes pets install boba")
    mode = _mode(ctx, args.mode or cfg.get("render_mode") or "auto")
    if not sys.stdout.isatty() or mode == "off":
        raise pets.PetError(f"cannot render here (no TTY / graphics disabled). Effective mode: {mode}.")
    scale = pets.scale(args.scale or cfg.get("scale", 0.33))
    width = int(cfg.get("unicode_cols", 0)) if mode == "unicode" else 0
    cols = max(1, min(shutil.get_terminal_size().columns, width or max(16, round(24 * scale))))
    with Image.open(io.BytesIO(pet.read_sheet())) as image:
        sheet = image.convert("RGBA")
    rows = _CURRENT if sheet.height >= 9 * 208 else _LEGACY
    names = rows if args.cycle else (args.state or "idle",)
    idle = _frames(sheet, 0)
    if not idle:
        raise pets.PetError("Pet sprite has no visible idle frames.")
    poses = [_frames(sheet, rows.index(state)) or idle if state in rows else idle for state in names]
    print("\x1b[?25l\x1b[s", end="", flush=True)
    try:
        while True:
            for frames in poses:
                for frame in frames:
                    output = _frame(frame, mode, cols)
                    print("\x1b[u" + output, end="", flush=True)
                    time.sleep(1.1 / len(frames))
            if args.once:
                break
    except KeyboardInterrupt:
        pass
    finally:
        print("\x1b[0m\x1b[?25h", flush=True)


def _doctor(ctx: Context, store: pets.Pets) -> None:
    cfg, rows = store.settings(), store.installed()
    name = str(cfg.get("slug") or "")
    active = next((p.slug for p in rows if p.slug == name), rows[0].slug if rows else "")
    configured = cfg.get("render_mode") or "auto"
    enabled = parse_bool(cfg.get("enabled"))
    print("petdex doctor")
    print(f"  pets dir:        {store.root}")
    print(f"  installed:       {len(rows)} ({', '.join(p.slug for p in rows) or 'none'})")
    print(f"  display.pet.enabled:     {enabled}")
    print(f"  display.pet.slug:        {name or '(unset)'}")
    print(f"  active (resolved):       {active or '(none)'}")
    print(f"  display.pet.render_mode: {configured}")
    print(f"  detected graphics:       {_mode(ctx, 'auto')}")
    print(f"  effective mode (TTY):    {_mode(ctx, configured)}")
    if not active:
        print("  → no pets installed. Run: hermes pets install boba")
    elif not enabled:
        print("  → pet display is disabled. Run: hermes pets select " + active)
    print("  ✓ ready" if active and enabled else "  (run the suggestions above to finish setup)")


def _command(ctx: Context) -> None:
    args = ctx.args
    store = pets.Pets(ctx.home.path)
    match args.pets_command:
        case "list":
            _list(ctx, store)
        case "doctor":
            _doctor(ctx, store)
        case "show":
            _show(ctx, store)
        case "off":
            store.config.set(("display", "pet", "enabled"), False)
            print("✓ pet disabled (display.pet.enabled=false)")
        case "scale":
            try:
                factor = pets.scale(args.factor)
            except ValueError:
                raise pets.PetError(f"not a number: {args.factor!r} — try a value like 0.5") from None
            store.config.set(("display", "pet", "scale"), factor)
            print(f"✓ pet scale set to {factor:g} (display.pet.scale)")
        case "remove":
            store.remove(args.slug)
            print(f"✓ removed {args.slug}")
        case "install":
            pet = petdex.install(store, args.slug, ctx.environ, force=args.force)
            print(f"✓ installed {pet.name} → {pet.sheet.parent}")
            if args.select or not store.settings().get("slug"):
                store.select(pet.slug)
                print(f"✓ {pet.name} is now the active pet (display.pet.slug={pet.slug}, enabled)")
            else:
                print(f"  Make it active with: hermes pets select {pet.slug}")
        case "select":
            slug = args.slug.strip()
            if not slug:
                rows = store.installed()
                if not rows:
                    raise pets.PetError("no pets installed — run: hermes pets install boba")
                for index, row in enumerate(rows, 1):
                    print(f"{index}. {row.name} ({row.slug})")
                choice = input("Pet: ").strip()
                slug = rows[int(choice)-1].slug if choice.isdigit() and 0 < int(choice) <= len(rows) else choice
            pet = store.select(slug)
            print(f"✓ active pet set to {pet.name} (display.pet.slug={pet.slug}, enabled)")


def main(ctx: Context) -> int:
    try:
        _command(ctx)
    except (OSError, Unreadable, ValueError, EOFError, httpx.HTTPError) as error:
        print(f"✗ {error}", file=sys.stderr)
        return 1
    return 0
