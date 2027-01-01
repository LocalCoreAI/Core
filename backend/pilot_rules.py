"""What Pilot may do without asking, what needs a yes, and what it never does.

The task of the user is the yes for everything it needs. A question comes only before what cannot be taken back: deleting, paying and the like,
and sending something in a task that never spoke of it.

The model takes no part in this. It reads whatever a window shows, so a window could talk it into anything.
"""
import os
import re
from dataclasses import dataclass

# A command line or the registry can do everything at once, and what is typed there cannot be judged from its look.
# Core has its own commands for that, each shown before it runs. Password stores and Windows' own security windows belong to the user.
REFUSED = {
    "cmd.exe", "powershell.exe", "powershell_ise.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe", "conhost.exe", "openconsole.exe", "wsl.exe", "bash.exe",
    "mintty.exe", "alacritty.exe", "wezterm-gui.exe", "regedit.exe", "mmc.exe", "taskmgr.exe", "gpedit.exe", "consent.exe", "credentialuibroker.exe", "logonui.exe",
    "lockapp.exe", "securityhealthui.exe", "securityhealthsystray.exe", "secpol.exe", "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe",
    "lastpass.exe", "dashlane.exe", "protonpass.exe", "enpass.exe", "core.exe", "core-desktop.exe",
}
REFUSED_NAMES = re.compile(r"\b(?:command prompt|power\s?shell|terminal|registry editor|regedit|cmd|task manager|windows security|wsl|ubuntu|git bash|"
                           r"keepass\w*|1password|bitwarden|lastpass|dashlane|proton pass|enpass)\b", re.I)

# Where browsers and Windows keep passwords. Asked to "sign me in", the model went there to look for one.
VAULT = re.compile(r"^(?:settings\b.{0,40}?[-–—|:]\s*)?(?:open |show |view |manage |your )?(?:(?:google |brave |microsoft |edge |firefox |chrome )?password manager|(?:saved )?passwords(?: and autofill)?|"
                   r"saved logins|logins (?:&|and) passwords|passkeys|credential manager|web credentials|windows credentials)\s*(?:$|[-–—|])", re.I)
VAULT_PAGE = re.compile(r"\b(?:brave|chrome|edge|opera|vivaldi|about):(?://)?\S*(?:password|logins|passkey|wallet)|passwords\.google\.com|ms-settings:\S*(?:passkey|signin|credential)", re.I)
REVEAL = re.compile(r"^(?:show|reveal|view|copy|export|unmask)\b.{0,20}\bpasswords?\b", re.I)
NO_VAULT = "This is where passwords are kept, and Pilot stays away from it. Ask the user to sign in themselves."

# Cannot be taken back. A yes for one of these is always a click.
FINAL = re.compile(
    r"\b(?:delete|remove|erase|discard|trash|wipe|uninstall|format|reset|overwrite|replace all|don.?t save|empty|permanently|clear (?:all|history|data|everything|chat)|"
    r"deactivate|close account|cancel (?:my |your |the )?(?:subscription|order|plan|booking|account|membership)|leave (?:the )?(?:server|group|team)|block|ban|kick|"
    r"buy|purchase|pay|checkout|check out|order now|place (?:your |the |my )?order|book (?:now|it|this)|subscribe|donate|transfer|withdraw|deposit|trade|sell|bid|"
    r"authorize|merge|deploy|shut ?down|restart|"
    # German, French, Spanish, Portuguese, Italian, Dutch, Polish, Turkish, Swedish: delete, remove, uninstall, buy, pay, order, discard.
    r"löschen|entfernen|deinstallieren|verwerfen|kaufen|bezahlen|zahlungspflichtig|bestellen|überweisen|kündigen|zurücksetzen|"
    r"supprimer|effacer|désinstaller|acheter|payer|commander|réinitialiser|résilier|"
    r"eliminar|borrar|desinstalar|comprar|pagar|realizar pedido|restablecer|descartar|"
    r"excluir|apagar|remover|redefinir|elimina|rimuovi|disinstalla|acquista|compra|paga|ordina|ripristina|svuota|"
    r"verwijderen|wissen|kopen|betalen|bestelling plaatsen|usuń|odinstaluj|kup|zapłać|zamów|sil|kaldır|satın al|öde|"
    r"ta bort|radera|avinstallera|köp|betala)\b|"
    r"удалить|стереть|купить|оплатить|заказать|видалити|придбати|"
    r"删除|刪除|移除|卸载|解除安裝|购买|購買|支付|付款|下单|清空|削除|消去|購入|支払|注文|アンインストール|삭제|제거|구매|결제|주문", re.I)
# Leaves this PC. Fine when the user spoke of it, and a question when they did not: then a page may have talked the model into it.
OUT = re.compile(r"\b(?:send|submit|post|publish|share|tweet|reply|forward|register|sign up|install|"
                 r"senden|absenden|veröffentlichen|teilen|envoyer|publier|partager|enviar|publicar|compartir|compartilhar|invia|pubblica|condividi|verzenden|versturen|wyślij|opublikuj|gönder|paylaş|skicka)\b|"
                 r"отправить|опубликовать|发送|發送|提交|发布|送信|投稿|보내기|전송|게시", re.I)
TOLD = re.compile(r"\b(?:send|sent|sending|submit|post|publish|share|tweet|reply|replies|replying|respond|responds|responding|response|answer|answering|forward|write|writing|type|typing|say|saying|tell|telling|ask|asking|prompt|conversation|text|message|dm|e-?mail|mail|comment|invite|greet|wish|"
                  r"thank|let \w+ know|says|introduce|chat|talk|talking|fill|register|sign up|install|enter|"
                  r"schick\w*|send\w*|schreib\w*|antwort\w*|sag\w*|envo\w+|écri\w+|répon\w+|dis|env[ií]\w*|escri\w+|respond\w+|manda\w*|diga|dile|invi\w+|scriv\w+|rispond\w+|stuur|schrijf|wyślij|napisz|gönder|yaz|skicka|skriv)\b|"
                  r"отправ|напиши|ответь|发|發|写|寫|回复|送|書いて|返信|보내|써", re.I)
PLAIN_YES = re.compile(r"^(?:ok|okay|yes|continue|proceed|apply|finish|confirm|approve|accept|agree|allow)\b", re.I)
# Another assistant. What goes there reaches no person, so the user who names it and gives it something to do has said yes to the conversation.
ASSISTANTS = {"chatgpt.exe": "chat ?gpt", "claude.exe": "claude", "copilot.exe": "copilot", "gemini.exe": "gemini"}
FOLDERS = re.compile(r"(?:this pc|home|desktop|documents|downloads|pictures|music|videos|[a-z]:[\\/]?)", re.I)
# Places where Enter sends what was typed.
TALK_APPS = {"discord.exe", "slack.exe", "teams.exe", "ms-teams.exe", "whatsapp.exe", "telegram.exe", "signal.exe", "outlook.exe", "olk.exe", "hxoutlook.exe",
             "thunderbird.exe", "skype.exe", "messenger.exe", "chatgpt.exe", "claude.exe"}
TALK = re.compile(r"\b(?:messag\w*|chat|reply|comment|compose|post|tweet|e-?mail|recipients?|inbox|dm|write to|what.?s (?:happening|on your mind))\b", re.I)
SEARCH = re.compile(r"\b(?:search|find|filter|address and search|url|address bar)\b", re.I)
DOCUMENTS = re.compile(r"\.(?:txt|md|pdf|docx?|xlsx?|pptx?|csv|rtf|png|jpe?g|gif|webp|bmp|mp[34]|wav|mkv|mov|flac|zip)$", re.I)
PROGRAMS = re.compile(r"\.(?:exe|msi|msix|bat|cmd|ps1|vbs|js|jse|wsf|reg|scr|com|jar|hta|lnk|appinstaller)$|\b(?:setup|installer)\b", re.I)
WINDOW_KEYS = {"win+d", "win+up", "win+down", "win+left", "win+right"}


@dataclass(frozen=True)
class Verdict:
    kind: str      # "go", "ask", "refuse"
    reason: str = ""


GO = Verdict("go")


def app_name(process: str) -> str:
    known = {"msedge.exe": "Microsoft Edge", "chrome.exe": "Google Chrome", "firefox.exe": "Firefox", "explorer.exe": "File Explorer", "winword.exe": "Word",
             "excel.exe": "Excel", "powerpnt.exe": "PowerPoint", "mspaint.exe": "Paint", "code.exe": "VS Code", "applicationframehost.exe": "a Windows app",
             "calculatorapp.exe": "Calculator", "olk.exe": "Outlook", "ms-teams.exe": "Teams", "systemsettings.exe": "Windows Settings"}
    process = process.lower()
    return known.get(process) or process.removesuffix(".exe").replace("_", " ").replace("-", " ").title() or "this app"


def chord(value: str) -> str:
    """One spelling for each combination, so that "Windows + R" is also "win+r"."""
    order = ["ctrl", "alt", "shift", "win"]
    names = {"control": "ctrl", "windows": "win", "super": "win", "meta": "win", "return": "enter", "del": "delete", "escape": "esc"}
    parts = [names.get(part, part) for part in (p.strip() for p in value.lower().split("+")) if part]
    return "+".join(sorted((p for p in parts if p in order), key=order.index) + [p for p in parts if p not in order])


MODIFIERS = {"ctrl", "control", "alt", "shift", "win", "windows", "super", "meta", "cmd", "command", "option"}


def combined(keys: list[str]) -> list[str]:
    """["ctrl", "a"] means Ctrl+A and not Ctrl and then an "a". Models write it that way, and also "ctrl a" and "ctrl-a"."""
    result, held = [], []
    for value in keys:
        parts = [part for part in re.split(r"(?<=.)[+\-\s]+(?=.)", value.strip()) if part]
        if len(parts) > 1 and any(part.lower() not in MODIFIERS for part in parts[:-1]):
            parts = [value.strip()]         # "page down" is one key
        parts = [{"cmd": "ctrl", "command": "ctrl", "option": "alt"}.get(part.lower(), part) for part in parts]
        if parts and all(part.lower() in MODIFIERS for part in parts):
            held += parts
        elif parts:
            result.append("+".join([*held, *parts]))
            held = []
    return result + (["+".join(held)] if held else [])


def judge_app(process: str, title: str) -> Verdict:
    process = process.lower()
    if process in REFUSED or process == "explorer.exe" and title.strip().lower() == "run":
        return Verdict("refuse", f"Pilot does not control {app_name(process) if process != 'explorer.exe' else 'the Run window'}. The user has to do this part.")
    if VAULT.search(title.strip()):
        return Verdict("refuse", NO_VAULT)
    if not process:
        return Verdict("refuse", "Windows does not say which app this is, so Pilot leaves it alone.")
    return GO


def risky(name: str, told: str = "") -> bool:
    """A button says what it does in its first words. A long line that has such a word in it is a message or a headline."""
    start = " ".join(name.split()[:4])
    return bool(FINAL.search(start) or OUT.search(start) and not TOLD.search(told))


def final_question(name: str, screen: dict) -> bool:
    """A plain "OK" means what its window says."""
    return bool(PLAIN_YES.match(name) and FINAL.search(" ".join([screen.get("title", ""), *(line["name"] for line in screen.get("text", ())[:12])])))


def runs(name: str, screen: dict) -> bool:
    """Whether a file in Explorer may be a program. Windows hides endings, so in the downloads everything without a known one counts."""
    return bool(PROGRAMS.search(name) or "downloads" in screen.get("title", "").lower() and not DOCUMENTS.search(name))


def judge(kind: str, arguments: dict, target: dict, screen: dict, mode: str, told: str = "") -> Verdict:
    """`target` is what the action would really hit, as Windows reports it. `screen` is the last look. `told` is what the user said."""
    app, name, role = screen.get("app", "").lower(), target.get("name", ""), target.get("role", "")
    where = app_name(app)
    if role == "area" and name == screen.get("title"):
        name = ""          # empty space in the window, not a button with that name
    if target.get("password") and kind == "type":
        return Verdict("refuse", "This is a password field. Pilot never types passwords. Ask the user to do it.")
    if kind == "click" and (VAULT.search(name) or REVEAL.search(name)) or kind == "type" and VAULT_PAGE.search(arguments.get("text", "")):
        return Verdict("refuse", NO_VAULT)
    if kind == "click":
        shown = f"“{name}”" if name else "this place"
        if role != "field" and risky(name, told):
            return Verdict("ask", f"Click {shown} in {where}?")
        if final_question(name, screen):
            return Verdict("ask", f"Click {shown} in {where}? The window says: {screen.get('title') or 'please confirm'}.")
        if app == "explorer.exe" and arguments.get("double") and runs(name, screen):
            return Verdict("ask", f"Run {shown}?")
    if kind == "keys":
        for value in arguments.get("keys", ()):
            keys = chord(value)
            if "win" in keys.split("+") and keys not in WINDOW_KEYS or keys in ("ctrl+shift+esc", "ctrl+alt+delete"):
                return Verdict("refuse", f"Pilot does not press {value}. Use open_app to open something.")
            if "delete" in keys.split("+") and not (role in ("field", "document") and app != "explorer.exe"):
                return Verdict("ask", f"Press {value} in {where}?")
            if keys.split("+")[-1] == "enter" and (verdict := enter(app, name, role, screen, told)) is not GO:
                return verdict
    if kind == "type" and (arguments.get("enter") or "\n" in arguments.get("text", "")) and (verdict := enter(app, name, role, screen, told, arguments.get("text", ""))) is not GO:
        return verdict
    if mode == "every" and kind in ("click", "type", "keys", "drag"):
        return Verdict("ask", f"{describe(kind, arguments, target)} in {where}?")
    return GO


def folder(path: str) -> bool:
    """A place in File Explorer. Going there starts nothing."""
    path = path.strip().strip('"')
    return bool(FOLDERS.fullmatch(path)) or bool(re.match(r"[a-z]:[\\/]", path, re.I)) and os.path.isdir(path)


def enter(app: str, name: str, role: str, screen: dict, told: str, text: str = "") -> Verdict:
    address = app == "explorer.exe" and "address" in name.lower()
    if address and folder(text):
        return GO
    if app in ASSISTANTS and re.search(ASSISTANTS[app], told, re.I):
        return GO
    if SEARCH.search(name) and not address:
        return GO
    if (app in TALK_APPS or TALK.search(name)) and not TOLD.search(told):
        return Verdict("ask", f"Press Enter in {app_name(app)}? This may send what was typed.")
    if address or app == "explorer.exe" and runs(name, screen):
        return Verdict("ask", f"Press Enter in File Explorer{f' on “{name}”' if name else ''}? This may start a program.")
    if role in ("button", "link", "menu") and risky(name, told):
        return Verdict("ask", f"Press Enter on “{name}”?")
    if final_question(name, screen):
        return Verdict("ask", f"Press Enter on “{name}”? The window says: {screen.get('title') or 'please confirm'}.")
    return GO


def short(value: str, most=48) -> str:
    value = " ".join(value.split())
    return value if len(value) <= most else value[:most - 1] + "…"


def describe(kind: str, arguments: dict, target: dict | None = None) -> str:
    """One line for the list of steps."""
    name = short((target or {}).get("name") or "")
    role = (target or {}).get("role") or ""
    if kind == "click":
        how = "Double-click" if arguments.get("double") else "Right-click" if arguments.get("button") == "right" else "Click"
        return f"{how} {name or ('the ' + role if role else 'a place in the picture')}"
    if kind == "type":
        written = "a password" if (target or {}).get("password") else f"“{short(arguments.get('text', ''))}”"
        return f"Type {written}" + (f" in {name}" if name else "")
    if kind == "keys":
        return "Press " + ", ".join(arguments.get("keys", ()))
    if kind == "scroll":
        return f"Scroll {arguments.get('direction', 'down')}"
    if kind == "drag":
        return "Drag"
    return kind
