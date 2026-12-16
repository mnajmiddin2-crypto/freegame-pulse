import os, re, json, html, time, threading, urllib.parse, requests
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
TR_CACHE = {}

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


# ---------- Курсы и перевод ----------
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

def _translate_lingva(text, lang):
    q = urllib.parse.quote(text)
    hosts = [
        "https://lingva.ml",
        "https://lingva.lunar.icu",
    ]
    for h in hosts:
        try:
            resp = requests.get(f"{h}/api/v1/en/{lang}/{q}", headers=HEADERS, timeout=8)
            if resp.status_code != 200 or not resp.text:
                continue
            data = resp.json()
            out = (data.get("translation") or "").strip()
            if out and out.lower() != text.lower():
                return html.unescape(out)
        except Exception:
            continue
    return ""


def _translate_google(text, lang):
    q = urllib.parse.quote(text)
    u = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl={lang}&dt=t&q={q}"
    resp = requests.get(u, headers=HEADERS, timeout=8)
    if resp.status_code != 200 or not resp.text or not resp.text.strip().startswith("["):
        return ""
    try:
        r = resp.json()
    except ValueError:
        return ""
    if isinstance(r, list) and r and isinstance(r[0], list):
        out = "".join(part[0] for part in r[0] if part and part[0]).strip()
        return html.unescape(out)
    return ""


def _translate_mymemory(text, lang):
    q = urllib.parse.quote(text)
    u = f"https://api.mymemory.translated.net/get?q={q}&langpair=en|{lang}&de=freegamepulse.uz@gmail.com"
    resp = requests.get(u, headers=HEADERS, timeout=8)
    if resp.status_code != 200 or not resp.text:
        return ""
    try:
        r = resp.json()
    except ValueError:
        return ""
    out = html.unescape((r.get("responseData") or {}).get("translatedText") or "").strip()
    if out and "MYMEMORY" not in out.upper() and "QUERY LENGTH LIMIT" not in out.upper():
        return out
    return ""


def tr(text, lang, limit=300):
    clean = re.sub(r"<[^>]+>", "", text or "")
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return ""
    clean = cut(clean, limit)
    if lang == "en":
        return clean

    key = (clean, lang)
    if key in TR_CACHE:
        return TR_CACHE[key]

    # 1-urinish: Lingva (Google tarjimonining muqobil API'si)
    try:
        res = _translate_lingva(clean, lang)
        if res and res.lower() != clean.lower():
            TR_CACHE[key] = res
            return res
    except Exception as e:
        print("Lv tr err:", e, flush=True)

    # 2-urinish: MyMemory
    try:
        res = _translate_mymemory(clean, lang)
        if res and res.lower() != clean.lower():
            TR_CACHE[key] = res
            return res
    except Exception as e:
        print("MM tr err:", e, flush=True)

    # 3-urinish: Google Translate web endpoint
    try:
        res = _translate_google(clean, lang)
        if res and res.lower() != clean.lower():
            TR_CACHE[key] = res
            return res
    except Exception as e:
        print("G tr err:", e, flush=True)

    return clean

# ---------- Steam ----------
def get_steam_details(appid):
    try:
        u = f"https://store.steampowered.com/api/appdetails?appids={appid}&l=english"
        d = requests.get(u, headers=HEADERS, timeout=8).json()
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
        items = (r.json().get("specials") or {}).get("items") or []
        seen = set()
        for it in items:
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
            exp = it.get("discount_expiration")
            end_s = datetime.fromtimestamp(exp, timezone.utc).strftime("%d.%m.%Y") if exp else ""
            desc, genres, h_img = get_steam_details(appid)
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
            if len(res) >= 5:
                break
    except Exception as e:
        print("Steam err:", e, flush=True)
    return res


# ---------- Epic ----------
def get_epic_games(free_only):
    res = []
    try:
        u = "https://store-site-backend-static-ipv4.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=US&allowCountries=US"
        r = requests.get(u, headers=HEADERS, timeout=15)
        elements = r.json()["data"]["Catalog"]["searchStore"]["elements"]
        now = datetime.now(timezone.utc)
        for el in elements:
            price = (el.get("price") or {}).get("totalPrice") or {}
            orig_c = int(price.get("originalPrice") or 0)
            final_c = int(price.get("discountPrice") or 0)
            if orig_c <= 0 or final_c >= orig_c:
                continue
            promos = el.get("promotions") or {}
            active = False
            end_s = ""
            for b in promos.get("promotionalOffers") or []:
                for o in b.get("promotionalOffers") or []:
                    sd = datetime.fromisoformat(o["startDate"].replace("Z", "+00:00"))
                    ed = datetime.fromisoformat(o["endDate"].replace("Z", "+00:00"))
                    if sd <= now <= ed:
                        active = True
                        end_s = ed.strftime("%d.%m.%Y")
            if not active and final_c == 0:
                continue
            isf = (final_c == 0)
            if free_only != isf:
                continue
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
            res.append({
                "id": f"ep_{el['id']}",
                "title": el.get("title", "Epic Game"),
                "desc": el.get("description", ""), "genres": genres, "img": img,
                "orig": orig_c / 100.0, "sale": final_c / 100.0,
                "disc": disc, "free": isf, "end": end_s, "link": link
            })
            if len(res) >= 5:
                break
    except Exception as e:
        print("Epic err:", e, flush=True)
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
    genre_txt = f"\n🏷 <b>Janr / Жанр / Genre:</b> {html.escape(g['genres'])}" if g.get("genres") else ""
    end_txt = f"\n⏳ <b>Muddat / До / Ends:</b> {g['end']}" if g.get("end") else ""
    head = f"🎮 <b>{html.escape(g['title'])}</b>\n{pt}{genre_txt}{end_txt}"

    if not g.get("desc"):
        return head[:CAPTION_LIMIT]

    # Сначала переводим один раз до 220 символов, а при необходимости просто укорачиваем готовый текст
    d_en = tr(g["desc"], "en", 220)
    d_uz = tr(g["desc"], "uz", 220)
    d_ru = tr(g["desc"], "ru", 220)

    for max_part in (220, 170, 125, 85, 50):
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
