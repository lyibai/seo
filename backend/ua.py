"""Tiny dependency-free user-agent parser tuned for analytics."""
import re

BOT_RE = re.compile(
    r"(bot|crawler|crawl|spider|slurp|bingpreview|facebookexternalhit|embedly|"
    r"quora link preview|showyoubot|outbrain|pinterest|slackbot|twitterbot|"
    r"vkshare|w3c_validator|redditbot|applebot|whatsapp|flipboard|tumblr|"
    r"bitlybot|skypeuripreview|nuzzel|discordbot|qwantify|bitrix link preview|"
    r"xing-contenttabreceiver|chrome-lighthouse|telegrambot|google-inspectiontool|"
    r"petalbot|yandexbot|baiduspider|sogou|bytespider|semrush|ahrefs|mj12|dotbot|"
    r"headlesschrome|phantomjs|python-requests|curl/|wget/|go-http-client|okhttp)",
    re.I,
)


def is_bot(ua):
    if not ua:
        return True
    return bool(BOT_RE.search(ua))


def parse_ua(ua):
    """Return {device, browser, os} using conservative regex matching."""
    ua = ua or ""
    device = "desktop"
    if re.search(r"iPad|Tablet|PlayBook|Silk|Android(?!.*Mobile)", ua, re.I):
        device = "tablet"
    elif re.search(r"Mobi|iPhone|iPod|Android.*Mobile|Windows Phone|IEMobile|BlackBerry", ua, re.I):
        device = "mobile"

    browser = "Other"
    if re.search(r"Edg/|EdgA/|EdgiOS/", ua):
        browser = "Edge"
    elif "OPR/" in ua or "Opera" in ua:
        browser = "Opera"
    elif "SamsungBrowser/" in ua:
        browser = "Samsung Internet"
    elif "Firefox/" in ua or "FxiOS/" in ua:
        browser = "Firefox"
    elif "Chrome/" in ua or "CriOS/" in ua:
        browser = "Chrome"
    elif "Safari/" in ua and "Version/" in ua:
        browser = "Safari"
    elif "MSIE " in ua or "Trident/" in ua:
        browser = "Internet Explorer"
    elif "AppleWebKit/" in ua:
        browser = "WebKit"

    os_name = "Other"
    if re.search(r"Windows NT|Windows Phone|Win64|Win32", ua):
        os_name = "Windows"
    if re.search(r"iPhone|iPad|iPod", ua):
        os_name = "iOS"
    elif "Android" in ua:
        os_name = "Android"
    elif re.search(r"Mac OS X|Macintosh", ua):
        os_name = "macOS"
    elif "CrOS" in ua:
        os_name = "ChromeOS"
    elif "Linux" in ua:
        os_name = "Linux"

    return {"device": device, "browser": browser, "os": os_name}
