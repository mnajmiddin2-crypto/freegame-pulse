import os, re, json, html, time, threading, requests
from datetime import datetime, timezone
from flask import Flask

RAW_TOKEN = (os.environ.get("BOT_TOKEN") or "").strip()
m = re.search(r"(\d+:[A-Za-z0-9_-]{20,})", RAW_TOKEN)
BOT_TOKEN = m.group(1) if m else RAW_TOKEN
TG_URL = "https://api.telegram.org/bot" + BOT_TOKEN
CHANNEL_ID = "@gametraverse"
# На Render укажите путь на постоянном диске, например /data/bot_users.json
STATE_FILE = os.environ.get("STATE_FILE", "bot_users.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"}
CAPTION_LIMIT = 1020
app = Flask(__name__)

STATE_LOCK = threading.RLock()

UI = {
    "uz": {
        "menu": "🎮 <b>Asosiy menyu:</b> Kerakli bo'limni tanlang 👇",
        "s_sale": "🔥 Steam chegirmalar", "s_free": "🎁 Steam tekinlar",
        "e_sale": "⚡ Epic Games chegirmalar", "e_free": "🎉 Epic Games tekinlar",
        "rates": "💱 Valyuta kurslari", "lang": "🌐 Tilni o'zgartirish",
        "load": "⏳ O'yinlar, rasmlar va 3 tilli tavsiflar yuklanmoqda...", "empty": "😔 Hozircha bu bo'limda faol aksiyalar topilmadi.",
        "btn": "🎮 O'yinni olish / Ochish",
        "r_msg": "💱 <b>Valyuta kurslari:</b>\n\n🇺🇸 <b>1 USD</b> = <code>{usd}</code> so'm\n🇷🇺 <b>1 RUB</b> = <code>{rub}</code> so'm"
    },
    "ru": {
        "menu": "🎮 <b>Главное меню:</b> Выберите раздел 👇",
        "s_sale": "🔥 Скидки Steam", "s_free": "🎁 Бесплатно в Steam",
        "e_sale": "⚡ Скидки Epic Games", "e_free": "🎉 Бесплатно в Epic Games",
        "rates": "💱 Курсы валют", "lang": "🌐 Сменить язык",
        "load": "⏳ Загрузка игр, картинок и описаний на 3 языках...", "empty": "😔 В этом разделе пока нет активных акций.",
        "btn": "🎮 Забрать / Открыть игру",
        "r_msg": "💱 <b>Курсы валют:</b>\n\n🇺🇸 <b>1 USD</b> = <code>{usd}</code> сум\n🇷🇺 <b>1 RUB</b> = <code>{rub}</code> сум"
    },
    "en": {
        "menu": "🎮 <b>Main Menu:</b> Choose a category below 👇",
        "s_sale": "🔥 Steam Discounts", "s_free": "🎁 Steam Freebies",
        "e_sale": "⚡ Epic Games Discounts", "e_free": "🎉 Epic Games Freebies",
        "rates": "💱 Exchange Rates", "lang": "🌐 Change Language",
        "load": "⏳ Loading games, images & 3-language descriptions...", "empty": "😔 No active deals in this section right now.",
        "btn": "🎮 Claim / Open Game",
        "r_msg": "💱 <b>Exchange Rates:</b>\n\n🇺🇸 <b>1 USD</b> = <code>{usd}</code> UZS\n🇷🇺 <b>1 RUB</b> = <code>{rub}</code> UZS"
    }
}

GENRE_MAP = {
    "action": ("Ekshn", "Экшен"),
    "adventure": ("Sarguzasht", "Приключения"),
    "rpg": ("RPG", "RPG"),
    "strategy": ("Strategiya", "Стратегия"),
    "simulation": ("Simulyator", "Симулятор"),
    "sports": ("Sport", "Спорт"),
    "racing": ("Poyga", "Гонки"),
    "indie": ("Indi", "Инди"),
    "casual": ("Kundalik", "Казуальная"),
    "puzzle": ("Boshqotirma", "Головоломка"),
    "shooter": ("Otishma", "Шутер"),
    "horror": ("Qo'rqinchli", "Хоррор"),
    "early access": ("Erta kirish", "Ранний доступ"),
    "free to play": ("Bepul", "Бесплатная"),
    "multiplayer": ("Ko'p o'yinchili", "Многопользовательская"),
}

LANG_KB = json.dumps({"inline_keyboard": [[
    {"text": "🇺🇿 O'zbekcha", "callback_data": "setlang:uz"},
    {"text": "🇷🇺 Русский", "callback_data": "setlang:ru"},
    {"text": "🇬🇧 English", "callback_data": "setlang:en"}]]})


def main_kb(lang):
    u = UI[lang]
    return json.dumps({"keyboard": [[{"text": u["s_sale"]}, {"text": u["s_free"]}],
                                    [{"text": u["e_sale"]}, {"text": u["e_free"]}],
                                    [{"text": u["lang"]}, {"text": u["rates"]}]], "resize_keyboard": True})


# ---------- Состояние (потокобезопасное, атомарная запись) ----------
def load_state():
    with STATE_LOCK:
        if os.path.exists(STATE_FILE):
            try:
                with open(STATE_FILE, "r", encoding="utf-8") as f:
                    st = json.load(f)
                    st.setdefault("users", {})
                    st.setdefault("sent", [])
                    return st
            except Exception:
                pass
        return {"users": {}, "sent": []}


def save_state(st):
    with STATE_LOCK:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATE_FILE)


def update_state(fn):
    """Прочитать -> изменить -> записать под одной блокировкой."""
    with STATE_LOCK:
        st = load_state()
        fn(st)
        save_state(st)
        return st


# ---------- Курсы и локализация ----------
def get_rates():
    try:
        r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=10).json()["rates"]
        uzs = float(r["UZS"])
        return uzs, uzs / float(r["RUB"])
    except Exception:
        return 12800.0, 135.0


def cut(text, n):
    """Обрезка по границе слова, без обрыва посреди слова."""
    text = (text or "").strip()
    if len(text) <= n:
        return text
    t = text[:n]
    sp = t.rfind(" ")
    if sp > n * 0.6:
        t = t[:sp]
    return t.rstrip(" ,.;:-") + "…"


def localize_genres(genres_str):
    if not genres_str:
        return ""
    uz_list, ru_list, en_list = [], [], []
    for raw in genres_str.split(","):
        g = raw.strip()
        if not g:
            continue
        en_list.append(g)
        mapped = GENRE_MAP.get(g.lower())
        if mapped:
            uz_list.append(mapped[0])
            ru_list.append(mapped[1])
        else:
            uz_list.append(g)
            ru_list.append(g)
    return " / ".join([", ".join(uz_list), ", ".join(ru_list), ", ".join(en_list)])


def build_localized_descs(g):
    """Формирует описания на 3 языках без внешних переводчиков."""
    clean_en = re.sub(r"<[^>]+>", "", g.get("desc") or "")
    clean_en = re.sub(r"\s+", " ", clean_en).strip()
    title = g.get("title") or "O'yin"
    first_genre = (g.get("genres") or "").split(",")[0].strip().lower()
    uz_g, ru_g = GENRE_MAP.get(first_genre, ("o'yin", "игра"))

    if g.get("free"):
        d_uz = f"«{title}» {uz_g.lower()} o'yini hozir bepul! Kutubxonangizga qo'shib oling."
        d_ru = f"Игра «{title}» ({ru_g.lower()}) сейчас бесплатна! Добавьте её в библиотеку."
    else:
        disc = g.get("disc") or 0
        d_uz = f"«{title}» ({uz_g.lower()}) o'yiniga {disc}% chegirma amal qilmoqda."
        d_ru = f"На игру «{title}» ({ru_g.lower()}) действует скидка {disc}%."

    d_en = cut(clean_en, 180) if clean_en else f"{title} special offer available now."
    return cut(d_uz, 180), cut(d_ru, 180), d_en


# ---------- Steam ----------
def get_steam_details(appid):
    try:
        u = f"https://store.steampowered.com/api/appdetails?appids={appid}&l=english"
        d = requests.get(u, headers=HEADERS, timeout=5).json()
        info = (d.get(str(appid), {}).get("data") or {})
        desc = info.get("short_description", "")
        genres = ", ".join([g.get("description", "") for g in (info.get("genres") or [])[:3]])
        img = info.get("header_image", "")
        return desc, genres, img
    except Exception:
        return "", "", ""


def get_steam_games(free_only):
    res = []
    try:
        u = "https://store.steampowered.com/api/featuredcategories/?cc=us&l=english"
        r = requests.get(u, headers=HEADERS, timeout=15)
        data = r.json()
        buckets = []
        for k in ("specials", "featured_win", "top_sellers"):
            b = (data.get(k) or {}).get("items") or []
            buckets.extend(b)
        seen = set()
        for it in buckets:
            appid = it.get("id")
            if not appid or appid in seen:
                continue
            seen.add(appid)
            disc = int(it.get("discount_percent") or 0)
            final_c = int(it.get("final_price") or 0)
            orig_c = int(it.get("original_price") or 0)
            if orig_c <= 0:
                continue
            isf = (final_c == 0 or disc == 100)
            if free_only != isf:
                continue
            if not isf and disc <= 0:
                continue
            exp = it.get("discount_expiration")
            end_s = datetime.fromtimestamp(exp, timezone.utc).strftime("%d.%m.%Y") if exp else ""
            desc, genres, h_img = get_steam_details(appid) if len(res) < 8 else ("", "", "")
            img = h_img or it.get("large_capsule_image") or it.get("header_image") or ""
            res.append({
                "id": f"st_{appid}",
                "title": it.get("name", "Steam Game"),
                "desc": desc, "genres": genres, "img": img,
                "orig": orig_c / 100.0, "sale": final_c / 100.0,
                "disc": disc if disc > 0 else 100,
                "free": isf, "end": end_s,
                "link": f"https://store.steampowered.com/app/{appid}/"
            })
            if len(res) >= 10:
                break
    except Exception as e:
        print("Steam err:", e, flush=True)
    return res

# ---------- Epic ----------
def _parse_epic_element(el, free_only, now, seen_ids):
    eid = el.get("id")
    if not eid or eid in seen_ids:
        return None
    price = (el.get("price") or {}).get("totalPrice") or {}
    orig_c = int(price.get("originalPrice") or 0)
    final_c = int(price.get("discountPrice") or 0)
    if orig_c <= 0 or final_c >= orig_c:
        return None
    promos = el.get("promotions") or {}
    active = False
    end_s = ""
    for b in promos.get("promotionalOffers") or []:
        for o in b.get("promotionalOffers") or []:
            try:
                sd = datetime.fromisoformat(o["startDate"].replace("Z", "+00:00"))
                ed = datetime.fromisoformat(o["endDate"].replace("Z", "+00:00"))
                if sd <= now <= ed:
                    active = True
                    end_s = ed.strftime("%d.%m.%Y")
            except Exception:
                pass
    isf = (final_c == 0)
    if free_only != isf:
        return None
    if isf and not active and not promos.get("promotionalOffers"):
        return None
    seen_ids.add(eid)
    disc = int(round((1 - (final_c / orig_c)) * 100))
    img = ""
    for im in el.get("keyImages") or []:
        if im.get("type") in ("OfferImageWide", "DieselStoreFrontWide", "Thumbnail"):
            img = im.get("url", "")
            break
    tags = [t.get("name", "") for t in (el.get("tags") or []) if t.get("groupName") == "genre"][:3]
    if not tags:
        tags = [c.get("path", "").split("/")[-1].title() for c in (el.get("categories") or [])
                if c.get("path") and c.get("path") != "games"][:2]
    genres = ", ".join([t for t in tags if t])
    slug = el.get("productSlug") or el.get("urlSlug") or ""
    for m_item in (el.get("catalogNs") or {}).get("mappings") or []:
        if m_item.get("pageSlug"):
            slug = m_item["pageSlug"]
            break
    slug = slug.split("/")[-1]
    link = f"https://store.epicgames.com/en-US/p/{slug}" if slug else "https://store.epicgames.com/en-US/free-games"
    return {
        "id": f"ep_{eid}",
        "title": el.get("title", "Epic Game"),
        "desc": el.get("description", ""), "genres": genres, "img": img,
        "orig": orig_c / 100.0, "sale": final_c / 100.0,
        "disc": disc, "free": isf, "end": end_s, "link": link
    }


def get_epic_games(free_only):
    res = []
    seen_ids = set()
    now = datetime.now(timezone.utc)

    # 1. Rasmiy Epic freeGamesPromotions endpointi
    try:
        u = "https://store-site-backend-static-ipv4.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=US&allowCountries=US"
        r = requests.get(u, headers=HEADERS, timeout=15)
        if r.status_code == 200 and r.text.strip().startswith("{"):
            data = r.json()
            elements = (((data.get("data") or {}).get("Catalog") or {}).get("searchStore") or {}).get("elements") or []
            for el in elements:
                parsed = _parse_epic_element(el, free_only, now, seen_ids)
                if parsed:
                    res.append(parsed)
                    if len(res) >= 10:
                        return res
    except Exception as e:
        print("Epic promo err:", e, flush=True)

    # 2. Tekin o'yinlar uchun GamerPower API
    if free_only and len(res) < 10:
        try:
            gp = requests.get("https://www.gamerpower.com/api/giveaways?platform=epic-games-store", headers=HEADERS, timeout=15)
            print("Epic GP status:", gp.status_code, flush=True)
            if gp.status_code == 200 and gp.text.strip().startswith("["):
                for it in gp.json():
                    gid = str(it.get("id") or "")
                    if not gid or gid in seen_ids:
                        continue
                    seen_ids.add(gid)
                    worth = str(it.get("worth") or "0").replace("$", "").strip()
                    try:
                        orig = float(worth)
                    except ValueError:
                        orig = 19.99
                    title = it.get("title") or "Epic Game"
                    end_raw = (it.get("end_date") or "")[:10]
                    res.append({
                        "id": f"ep_gp_{gid}",
                        "title": title,
                        "desc": it.get("description") or f"{title} free on Epic Games.",
                        "genres": it.get("type") or "Game",
                        "img": it.get("image") or it.get("thumbnail") or "",
                        "orig": orig if orig > 0 else 19.99,
                        "sale": 0.0,
                        "disc": 100,
                        "free": True,
                        "end": end_raw if end_raw != "N/A" else "",
                        "link": it.get("open_giveaway_url") or "https://store.epicgames.com/en-US/free-games"
                    })
                    if len(res) >= 10:
                        break
        except Exception as e:
            print("Epic GP err:", e, flush=True)

    # 3. Chegirmali o'yinlar uchun CheapShark API (storeID=25)
    if not free_only and len(res) < 10:
        try:
            params = {"storeID": "25", "pageSize": "30", "onSale": "1"}
            cs = requests.get("https://www.cheapshark.com/api/1.0/deals", params=params, headers=HEADERS, timeout=15)
            print("Epic CS status:", cs.status_code, flush=True)
            if cs.status_code == 200 and cs.text.strip().startswith("["):
                for it in cs.json():
                    deal_id = str(it.get("dealID") or "")
                    if not deal_id or deal_id in seen_ids:
                        continue
                    orig = float(it.get("normalPrice") or 0)
                    sale = float(it.get("salePrice") or 0)
                    if orig <= 0 or sale <= 0 or sale >= orig:
                        continue
                    seen_ids.add(deal_id)
                    disc = int(round((1 - (sale / orig)) * 100))
                    if disc <= 0:
                        continue
                    title = it.get("title") or "Epic Game"
                    res.append({
                        "id": f"ep_cs_{deal_id}",
                        "title": title,
                        "desc": f"{title} discount on Epic Games Store.",
                        "genres": "Action, Adventure",
                        "img": it.get("thumb") or "",
                        "orig": orig,
                        "sale": sale,
                        "disc": disc,
                        "free": False,
                        "end": "",
                        "link": f"https://www.cheapshark.com/redirect?dealID={deal_id}"
                    })
                    if len(res) >= 10:
                        break
        except Exception as e:
            print("Epic CS err:", e, flush=True)

    print(f"Epic final (free={free_only}): {len(res)}", flush=True)
    return res

# ---------- Подпись (собирается один раз на игру, одна и та же для всех языков) ----------
def build_caption(g, uzs_r, rub_r):
    """Подпись содержит все 3 языка сразу, поэтому одинакова для всех пользователей."""
    if g["free"]:
        pt = "🎁 <s>${:.2f}</s> ➡️ <b>0$ / 0 so'm / 0 ₽ (TEKIN)</b>".format(g["orig"])
    else:
        uzs = f"{int(round(g['sale'] * uzs_r, -2)):,}".replace(",", " ")
        rub = f"{int(round((g['sale'] * uzs_r) / rub_r)):,}".replace(",", " ")
        pt = f"🔥 <b>-{g['disc']}%</b> | <s>${g['orig']:.2f}</s> ➡️ <b>${g['sale']:.2f}</b> ({uzs} so'm | {rub} ₽)"
    loc_genres = localize_genres(g.get("genres"))
    genre_txt = f"\n🏷 <b>Janr / Жанр / Genre:</b> {html.escape(loc_genres)}" if loc_genres else ""
    end_txt = f"\n⏳ <b>Muddat / До / Ends:</b> {g['end']}" if g.get("end") else ""
    head = f"🎮 <b>{html.escape(g['title'])}</b>\n{pt}{genre_txt}{end_txt}"

    d_uz, d_ru, d_en = build_localized_descs(g)
    for max_part in (180, 140, 100, 70, 45):
        u_part = cut(d_uz, max_part)
        r_part = cut(d_ru, max_part)
        e_part = cut(d_en, max_part)
        block = f"\n\n🇺🇿 {html.escape(u_part)}\n🇷🇺 {html.escape(r_part)}\n🇬🇧 {html.escape(e_part)}"
        cap = head + block
        if len(cap) <= CAPTION_LIMIT:
            return cap
    return head[:CAPTION_LIMIT]


# ---------- Отправка ----------
def tg_post(method, data):
    try:
        return requests.post(f"{TG_URL}/{method}", data=data, timeout=15).json()
    except Exception as e:
        print(f"{method} err:", e, flush=True)
        return {"ok": False}


def forget_user_if_blocked(cid, resp):
    if resp.get("ok"):
        return
    if resp.get("error_code") == 403 and str(cid) != CHANNEL_ID:
        def rm(st):
            st["users"].pop(str(cid), None)
        update_state(rm)


def send(cid, txt, kb=None):
    d = {"chat_id": cid, "text": txt, "parse_mode": "HTML", "disable_web_page_preview": True}
    if kb:
        d["reply_markup"] = kb
    resp = tg_post("sendMessage", d)
    forget_user_if_blocked(cid, resp)
    return resp


def send_game_card(cid, g, lang, cap=None):
    if cap is None:
        uzs_r, rub_r = get_rates()
        cap = build_caption(g, uzs_r, rub_r)
    ikb = json.dumps({"inline_keyboard": [[{"text": UI[lang]["btn"], "url": g["link"]}]]})
    if g.get("img"):
        resp = tg_post("sendPhoto", {"chat_id": cid, "photo": g["img"], "caption": cap,
                                      "parse_mode": "HTML", "reply_markup": ikb})
        if resp.get("ok"):
            return
        forget_user_if_blocked(cid, resp)
        if resp.get("error_code") == 403:
            return
    send(cid, cap, ikb)


def send_games_list(cid, games, lang):
    if not games:
        send(cid, UI[lang]["empty"], main_kb(lang))
        return
    uzs_r, rub_r = get_rates()  # один раз на список
    for g in games:
        send_game_card(cid, g, lang, build_caption(g, uzs_r, rub_r))
        time.sleep(0.3)


# ---------- Обработка сообщений ----------
def on_msg(cid, txt):
    l = load_state()["users"].get(cid, "uz")
    if txt in ("/start", "/lang", UI["uz"]["lang"], UI["ru"]["lang"], UI["en"]["lang"]):
        send(cid, "🌍 <b>Tilni tanlang / Выберите язык / Choose language:</b>", LANG_KB)
    elif txt in (UI["uz"]["s_sale"], UI["ru"]["s_sale"], UI["en"]["s_sale"]):
        send(cid, UI[l]["load"])
        send_games_list(cid, get_steam_games(False), l)
    elif txt in (UI["uz"]["s_free"], UI["ru"]["s_free"], UI["en"]["s_free"]):
        send(cid, UI[l]["load"])
        send_games_list(cid, get_steam_games(True), l)
    elif txt in (UI["uz"]["e_sale"], UI["ru"]["e_sale"], UI["en"]["e_sale"]):
        send(cid, UI[l]["load"])
        send_games_list(cid, get_epic_games(False), l)
    elif txt in (UI["uz"]["e_free"], UI["ru"]["e_free"], UI["en"]["e_free"]):
        send(cid, UI[l]["load"])
        send_games_list(cid, get_epic_games(True), l)
    elif txt in (UI["uz"]["rates"], UI["ru"]["rates"], UI["en"]["rates"]):
        uzs, rub = get_rates()
        send(cid, UI[l]["r_msg"].format(usd=f"{uzs:,.2f}".replace(",", " "), rub=f"{rub:,.2f}".replace(",", " ")), main_kb(l))
    else:
        send(cid, UI[l]["menu"], main_kb(l))


def safe_on_msg(cid, txt):
    try:
        on_msg(cid, txt)
    except Exception as e:
        print("on_msg err:", e, flush=True)


def auto_channel_loop():
    while True:
        try:
            free_games = get_epic_games(True) + get_steam_games(True)
            st = load_state()
            new_games = [g for g in free_games if g["id"] not in st["sent"]]
            if new_games:
                uzs_r, rub_r = get_rates()
                for g in new_games:
                    cap = build_caption(g, uzs_r, rub_r)  # один раз на игру
                    send_game_card(CHANNEL_ID, g, "uz", cap)
                    for uid, ul in list(load_state()["users"].items()):
                        send_game_card(uid, g, ul, cap)
                        time.sleep(0.05)  # лимит Telegram ~30 сообщений/сек
                    update_state(lambda s, gid=g["id"]: (s["sent"].append(gid), s.__setitem__("sent", s["sent"][-500:])))
        except Exception as e:
            print("Auto loop err:", e, flush=True)
        time.sleep(1800)


def poll_loop():
    offset = 0
    while True:
        try:
            r = requests.get(f"{TG_URL}/getUpdates", params={"offset": offset, "timeout": 25}, timeout=35).json()
            for upd in r.get("result", []):
                offset = upd["update_id"] + 1
                if "message" in upd and "text" in upd["message"]:
                    cid = str(upd["message"]["chat"]["id"])
                    update_state(lambda s: s["users"].setdefault(cid, "uz"))
                    # отдельный поток: долгая загрузка игр не блокирует опрос
                    threading.Thread(target=safe_on_msg, args=(cid, upd["message"]["text"]), daemon=True).start()
                elif "callback_query" in upd:
                    cb = upd["callback_query"]
                    cid = str(cb["message"]["chat"]["id"])
                    data = cb.get("data", "")
                    if data.startswith("setlang:"):
                        lang = data.split(":")[1]
                        if lang in UI:
                            update_state(lambda s: s["users"].__setitem__(cid, lang))
                            tg_post("answerCallbackQuery", {"callback_query_id": cb["id"]})
                            send(cid, UI[lang]["menu"], main_kb(lang))
        except Exception as e:
            print("Poll err:", e, flush=True)
            time.sleep(5)


@app.route("/")
def health():
    return "FreeGame Pulse is alive!", 200


if __name__ == "__main__":
    threading.Thread(target=poll_loop, daemon=True).start()
    threading.Thread(target=auto_channel_loop, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
