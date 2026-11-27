"""Configurable display text for the web and stock ZSNES directory."""
from urllib.parse import urlsplit


WEB_TEXT = dict(
    title="ZBattle II", heading="ZBattle II", nav_servers="Servers",
    nav_games="Waiting games", nav_both="Overview", servers_heading="Online servers",
    games_heading="Waiting games", server="Server", endpoint="Endpoint",
    users="Users", waiting="Waiting games", total_games="Total games", game="Game", players="Players",
    version="Version", transport="Transport", empty_servers="No servers online.",
    empty_games="No games waiting.",
)

WEB_PATHS = {"both": "/both", "servers": "/servers", "games": "/games"}


def page_options(values, web=True):
    if not isinstance(values, dict) or values.keys()-WEB_PATHS.keys()-{"default"}:
        raise ValueError("web_pages accepts servers, games, both and default")
    enabled = {}
    for name, path in WEB_PATHS.items():
        setting = values.get(name, True)
        if type(setting) is not bool:
            raise ValueError("web_pages."+name+" requires true or false")
        if setting:
            enabled[name] = path
    default = values.get("default", next(iter(enabled), None))
    if (default is not None and not isinstance(default, str)) or (web and default not in enabled):
        raise ValueError("web_pages.default must name an enabled view")
    return enabled, default

CLASSIC_TEXT = dict(
    greeting="ZBATTLE II: SERVERS/WAITING", servers_heading="SERVERS",
    games_heading="WAITING GAMES", empty="NONE ONLINE", more="MORE: SPACE THEN ENTER",
    end="END. R TO REFRESH", disabled="DIRECTORY MODE DISABLED", users="USERS", total_games="GAMES",
)


def text_options(name, values, defaults, classic=False):
    if not isinstance(values, dict):
        raise ValueError(name+" must be an object")
    for key, value in values.items():
        if key not in defaults:
            raise ValueError("unknown option "+name+"."+key)
        if not isinstance(value, str) or (classic and any(not " " <= c <= "~" for c in value)):
            kind = "printable ASCII text" if classic else "text"
            raise ValueError(name+"."+key+" requires "+kind)
    return dict(defaults, **values)


def notice_options(values):
    if not isinstance(values, dict) or values.keys()-{"title", "paragraphs", "links"}:
        raise ValueError("web_notice requires an object with title, paragraphs and links")
    title, paragraphs, links = values.get("title", ""), values.get("paragraphs", []), values.get("links", [])
    if not isinstance(title, str):
        raise ValueError("web_notice.title requires text")
    if not isinstance(paragraphs, list) or not all(isinstance(p, str) for p in paragraphs):
        raise ValueError("web_notice.paragraphs requires a list of text strings")
    if not isinstance(links, list):
        raise ValueError("web_notice.links requires a list of links")
    for link in links:
        if (not isinstance(link, dict) or link.keys() != {"label", "url"}
                or not all(isinstance(v, str) and v.strip() for v in link.values())):
            raise ValueError("each web_notice link requires a label and URL")
        url = link["url"]
        if any(c.isspace() or ord(c) < 32 or c in "\\\x7f" for c in url):
            raise ValueError("web_notice link URL contains an invalid character")
        parts = urlsplit(url)
        if not ((parts.scheme in ("http", "https") and parts.hostname)
                or (url.startswith("/") and not url.startswith("//"))):
            raise ValueError("web_notice link URL must use HTTP, HTTPS or a site-relative path")
    return title, paragraphs, links
