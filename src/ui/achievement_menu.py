import time
import logging

from rich.console import Console
from rich.table import Table
from rich.prompt import Prompt, Confirm
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn

from ..api.steam_web_api import SteamWebAPI
from ..preflight import is_steam_running
from ..steamworks.ctypes_wrapper import SteamworksCtypes
from ..steamworks.dylib_manager import pick_dylib
from .game_selector import load_game_achievements

console = Console()
logger = logging.getLogger("steam_unlock.ui.achievement_menu")


def show_achievements(achievements: list, game_name: str):
    unlocked = sum(1 for a in achievements if a["unlocked"])
    total    = len(achievements)
    pct      = round(unlocked / total * 100) if total else 0

    console.print(f"\n[bold]{game_name}[/bold] — {unlocked}/{total} достижений ({pct}%)")
    bar_len = 40
    filled  = int(bar_len * unlocked / total) if total else 0
    console.print("[green]" + "█" * filled + "[/green]" + "[dim]" + "░" * (bar_len - filled) + "[/dim]")

    table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    table.add_column("#",           style="dim", width=4)
    table.add_column("Ст.",         width=4)
    table.add_column("Достижение",  min_width=28)
    table.add_column("Описание",    min_width=30)
    table.add_column("%игр",        justify="right", width=6)
    table.add_column("Дата",        width=12)

    for i, a in enumerate(achievements, 1):
        status = "[green]✓[/green]" if a["unlocked"] else "[dim]○[/dim]"
        desc   = ("[dim italic]Скрытое[/dim italic]"
                  if a["hidden"] and not a["unlocked"]
                  else a["desc"][:40] + ("…" if len(a["desc"]) > 40 else ""))

        pct_str = f"{a['global_pct']:.1f}%" if a["global_pct"] else "?"
        if   a["global_pct"] and a["global_pct"] < 5:  pct_str = f"[red]{pct_str}[/red]"
        elif a["global_pct"] and a["global_pct"] < 15: pct_str = f"[yellow]{pct_str}[/yellow]"

        date_str = (time.strftime("%d.%m.%Y", time.localtime(a["unlock_time"]))
                    if a["unlocked"] and a["unlock_time"] else "")

        table.add_row(str(i), status, a["name"], desc, pct_str, date_str)

    console.print(table)


def apply_achievements(api: SteamWebAPI, game: dict, achievements: list, action: str):
    app_id = game["appid"]

    if action == "1":
        targets = [a for a in achievements if not a["unlocked"]]
        unlock, label = True,  "разблокировать все"
    elif action == "2":
        targets = [a for a in achievements if a["unlocked"]]
        unlock, label = False, "заблокировать все"
    elif action in ("3", "4"):
        try:
            number = int(Prompt.ask("Номер достижения"))
        except ValueError:
            number = 0
        if not 1 <= number <= len(achievements):
            console.print("[red]Неверный номер[/red]")
            return
        target = achievements[number - 1]
        unlock = action == "3"
        targets = [target] if target["unlocked"] != unlock else []
        verb = "разблокировать" if unlock else "заблокировать"
        label = f"{verb} «{target['name']}»"
    else:
        return

    if not targets:
        logger.info("apply_achievements_noop", extra={"app_id": app_id, "action": action})
        console.print("[yellow]Нечего менять — все уже в нужном статусе[/yellow]")
        return

    console.print(f"\n[yellow]Действие: {label} ({len(targets)} шт.)[/yellow]")
    console.print("[bold red]⚠  Это изменит данные на серверах Steam![/bold red]")
    if not Confirm.ask("Продолжить?", default=False):
        logger.info("apply_achievements_cancelled_by_user", extra={"app_id": app_id, "action": action, "target_count": len(targets)})
        console.print("[dim]Отменено.[/dim]"); return

    if not is_steam_running():
        console.print(
            "[red]Steam не запущен. Откройте Steam, войдите в аккаунт и повторите.[/red]"
        )
        logger.error("apply_achievements_steam_not_running", extra={"app_id": app_id})
        return

    dylib = pick_dylib(app_id)
    if not dylib:
        logger.error("apply_achievements_no_dylib", extra={"app_id": app_id})
        console.print("[red]Отмена — библиотека недоступна[/red]"); return

    sw = SteamworksCtypes()
    accepted, failed_names = [], []
    stored = False
    try:
        console.print(f"\n[dim]Инициализация Steamworks (AppID {app_id})...[/dim]")
        ok, info = sw.init(app_id, dylib)

        if not ok:
            logger.error(
                "apply_achievements_steamworks_init_failed",
                extra={"app_id": app_id, "dylib": str(dylib), "info": info},
            )
            console.print(f"[red]✗ Ошибка:[/red]\n{info}")
            return

        if sw.active_steam_id() != api.steam_id:
            console.print("[red]Не удалось подтвердить совпадение SteamID с клиентом. Запись отменена.[/red]")
            return

        logger.info(
            "apply_achievements_started",
            extra={"app_id": app_id, "action": action, "target_count": len(targets), "dylib": str(dylib)},
        )
        console.print(f"[green]✓ Steamworks подключён[/green] ({dylib.name})\n")

        with Progress(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
        ) as p:
            verb = "Разблокировка" if unlock else "Сброс"
            task = p.add_task(f"{verb}...", total=len(targets))
            for a in targets:
                res = sw.set_achievement(a["id"]) if unlock else sw.clear_achievement(a["id"])
                if res:
                    accepted.append(a["id"])
                else:
                    failed_names.append(a["name"])
                p.advance(task)
                time.sleep(0.03)

        console.print("\n[dim]Сохранение на серверы Steam...[/dim]")
        stored = bool(accepted) and sw.store_stats()
        logger.info(
            "apply_achievements_finished",
            extra={
                "app_id": app_id,
                "action": action,
                "accepted": len(accepted),
                "failed": len(failed_names),
                "store_stats": bool(stored),
            },
        )
    finally:
        sw.shutdown()

    console.print()
    if stored:
        rows = api.get_player_achievements(app_id)
        current = {row["apiname"]: row for row in rows}
        if all(a["id"] in current for a in achievements):
            for a in achievements:
                row = current[a["id"]]
                a["unlocked"] = row["achieved"] == 1
                a["unlock_time"] = row.get("unlocktime", 0)
            confirmed = sum(current[key]["achieved"] == unlock for key in accepted)
            console.print(f"Steam подтвердил изменений: {confirmed} из {len(accepted)}")
            if confirmed < len(accepted):
                console.print("[yellow]Синхронизация может занять время. Обновите список (5).[/yellow]")
        else:
            console.print("[yellow]Нет подтверждения от Steam. Показаны прежние данные. Обновите список (5).[/yellow]")
    elif accepted:
        console.print("[yellow]Ошибка сохранения. Показаны прежние данные. Обновите список (5).[/yellow]")

    if failed_names:
        console.print(f"[red]Ошибок: {len(failed_names)}[/red]")
        for n in failed_names[:5]:
            console.print(f"  [dim]- {n}[/dim]")

def achievement_menu(api: SteamWebAPI, game: dict, achievements: list):
    name = game.get("name", str(game["appid"]))
    while True:
        show_achievements(achievements, name)
        console.print("\n[bold]Действия:[/bold]")
        console.print("  [cyan]1[/cyan] — Разблокировать ВСЕ достижения")
        console.print("  [cyan]2[/cyan] — Заблокировать ВСЕ достижения")
        console.print("  [cyan]3[/cyan] — Разблокировать конкретное")
        console.print("  [cyan]4[/cyan] — Заблокировать конкретное")
        console.print("  [cyan]5[/cyan] — Обновить список с сервера")
        console.print("  [cyan]0[/cyan] — Назад к выбору игры")

        action = Prompt.ask("\nДействие")

        if action == "0":
            break
        elif action == "5":
            refreshed = load_game_achievements(api, game)
            if refreshed:
                achievements[:] = refreshed
            else:
                console.print("[yellow]Не удалось обновить список. Показаны прежние данные.[/yellow]")
        elif action in ("1", "2", "3", "4"):
            apply_achievements(api, game, achievements, action)
        else:
            console.print("[red]Неверный выбор[/red]")
