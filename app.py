# -*- coding: utf-8 -*-
import os, io, re, json, time, hmac, hashlib, threading, datetime
import requests as http_req
from flask import Flask, request as flask_request, jsonify, Response

# ═══════════════════════════════════════════════════════════
#  CONFIG
# ═══════════════════════════════════════════════════════════
PAGE_ACCESS_TOKEN = os.environ.get(
    "PAGE_ACCESS_TOKEN",
    "EAAVyW2iO4KABTW6ZB91MrUHu31VsBZAoXaHcj6ZBOuH9jvbtctjZAj0zxO8MRhZAYYLxBZCclNUMIFDSv31U3NjqhWMauZC3PpWAonC9eGYRLWaepZA6tCkR2310IoVl8LTWhZBwJonI6rGocUngAgIKsA8mPLlp384ilcAoL6soH2H2XwRK6ZBKlaCMRRZBiHt8pxAReC1EaYbxQZDZD",
)
APP_SECRET        = os.environ.get("APP_SECRET", "")          # ពី App settings -> Basic
VERIFY_TOKEN      = os.environ.get("VERIFY_TOKEN", "kairozen_verify_2026")
ADMIN_PSID        = os.environ.get("ADMIN_PSID", "")          # ដាក់ PSID របស់ Admin (string)
GRAPH_VERSION     = "v21.0"

BAKONG_TOKEN      = os.environ.get("BAKONG_TOKEN", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJkYXRhIjp7ImlkIjoiMjI2YTQ5YmJkNWY5NDRhMyJ9LCJpYXQiOjE3OTQxOTIzOTgsImV4cCI6MTgwMTk2ODM5OH0.PggPYpRIIZJA7GzXWWpWnCXcI7VX9-3T3wuy2Pn1e1Y")
BANK_ACCOUNT      = "mon_samnang@bkrt"
MERCHANT_NAME     = "KhmerSMM"
MERCHANT_CITY     = "Phnom Penh"

DEPOSIT_EXPIRE_SEC = 300
STOCK_ALERT_MIN    = 5

WALLETS_FILE    = "aio_wallets.json"
USERS_FILE      = "aio_users.json"
LANG_FILE       = "aio_lang.json"
DISCOUNT_FILE   = "aio_discount.json"
PRODUCTS_FILE   = "aio_products.json"
ORDERS_FILE     = "aio_orders.json"
STOCK_FILE      = "aio_stock.json"
STORE_DEP_FILE  = "aio_store_deposits.json"
SMM_API_FILE    = "aio_smm_api.json"
SMM_SVC_FILE    = "aio_smm_services.json"
SMM_ORD_FILE    = "aio_smm_orders.json"
SMM_PROFIT_FILE = "aio_smm_profit.json"

def _load(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def _save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

wallets         = _load(WALLETS_FILE, {})
users_db        = _load(USERS_FILE, {})
user_lang       = _load(LANG_FILE, {})
discount_config = _load(DISCOUNT_FILE, {"active": False, "pct": 0})
products        = _load(PRODUCTS_FILE, [])
orders          = _load(ORDERS_FILE, {})
stock           = _load(STOCK_FILE, {})
store_deps      = _load(STORE_DEP_FILE, {})
smm_api         = _load(SMM_API_FILE, {"url": "", "key": ""})
smm_services    = _load(SMM_SVC_FILE, {})
smm_orders      = _load(SMM_ORD_FILE, {})
smm_profit      = _load(SMM_PROFIT_FILE, {"pct": 20})
waiting         = {}

if not products:
    products = [
        {"id": "mobilelegends", "name": "Mobile Legends", "icon": "⚔️",
         "desc": "MLBB Top Up · Delivery via User ID & Zone ID",
         "plans": [
             {"label": "86 Diamonds", "price": 1.20},
             {"label": "172 Diamonds", "price": 2.40},
             {"label": "257 Diamonds", "price": 3.60},
             {"label": "706 Diamonds", "price": 9.50},
         ]},
        {"id": "freefire", "name": "Free Fire KH/SG", "icon": "💎",
         "desc": "Free Fire KH/SG Top Up · Delivery via User ID",
         "plans": [
             {"label": "Weekly Pass", "price": 1.54},
             {"label": "Monthly Membership", "price": 7.59},
             {"label": "100 Diamonds", "price": 0.87},
         ]},
        {"id": "roblox", "name": "Roblox Robux", "icon": "🟥",
         "desc": "Roblox Robux Top Up · Delivery via Username",
         "plans": [
             {"label": "400 Robux", "price": 4.99},
             {"label": "800 Robux", "price": 9.99},
         ]},
        {"id": "pubgmobile", "name": "PUBG Mobile", "icon": "🔫",
         "desc": "PUBG Mobile UC Top Up · Delivery via Player ID",
         "plans": [
             {"label": "60 UC", "price": 0.99},
             {"label": "325 UC", "price": 4.99},
         ]},
    ]
    _save(PRODUCTS_FILE, products)

def bal(uid): return float(wallets.get(str(uid), 0))
def add_bal(uid, amt):
    wallets[str(uid)] = round(bal(uid) + float(amt), 2)
    _save(WALLETS_FILE, wallets)
def ded_bal(uid, amt):
    wallets[str(uid)] = max(0.0, round(bal(uid) - float(amt), 2))
    _save(WALLETS_FILE, wallets)
def calc_price(price):
    if discount_config.get("active"):
        return round(float(price) * (1 - float(discount_config.get("pct", 0)) / 100), 2)
    return round(float(price), 2)
def is_admin(psid): return bool(ADMIN_PSID) and str(psid) == str(ADMIN_PSID)
def is_banned(psid): return bool(users_db.get(str(psid), {}).get("banned", False))

# ─── Messenger Send API ───
def send_text(psid, text, quick_replies=None):
    payload = {"recipient": {"id": str(psid)}, "message": {"text": text[:2000]}}
    if quick_replies:
        payload["message"]["quick_replies"] = quick_replies[:13]
    try:
        r = http_req.post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/me/messages",
            params={"access_token": PAGE_ACCESS_TOKEN},
            json=payload,
            timeout=15,
        )
        print(f"SEND_TEXT to={psid} status={r.status_code} body={r.text[:300]}", flush=True)
    except Exception as e:
        print(f"SEND_TEXT_ERR to={psid} err={e}", flush=True)

def send_buttons(psid, text, buttons):
    payload = {
        "recipient": {"id": str(psid)},
        "message": {
            "attachment": {
                "type": "template",
                "payload": {
                    "template_type": "button",
                    "text": text[:640],
                    "buttons": buttons[:3],
                },
            }
        },
    }
    try:
        r = http_req.post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/me/messages",
            params={"access_token": PAGE_ACCESS_TOKEN},
            json=payload,
            timeout=15,
        )
        print(f"SEND_BTN to={psid} status={r.status_code} body={r.text[:300]}", flush=True)
    except Exception as e:
        print(f"SEND_BTN_ERR to={psid} err={e}", flush=True)

def send_image_bytes(psid, img_bytes, caption=None):
    files = {"filedata": ("khqr.png", img_bytes, "image/png")}
    data = {
        "recipient": json.dumps({"id": str(psid)}),
        "message": json.dumps({"attachment": {"type": "image", "payload": {}}}),
    }
    try:
        r = http_req.post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/me/messages",
            params={"access_token": PAGE_ACCESS_TOKEN},
            data=data,
            files=files,
            timeout=20,
        )
        print(f"SEND_IMG to={psid} status={r.status_code} body={r.text[:300]}", flush=True)
    except Exception as e:
        print(f"SEND_IMG_ERR to={psid} err={e}", flush=True)
    if caption:
        send_text(psid, caption)

def qr_payload(title, payload):
    return {"content_type": "text", "title": title[:20], "payload": payload}

def main_quick_replies(uid):
    lang = user_lang.get(str(uid), "kh")
    if lang == "en":
        return [
            qr_payload("🛍️ Shop", "MENU_SHOP"),
            qr_payload("💎 Game Top Up", "MENU_GAME"),
            qr_payload("📊 SMM", "MENU_SMM"),
            qr_payload("💳 Top Up", "MENU_DEP"),
            qr_payload("👜 Wallet", "MENU_WALLET"),
            qr_payload("📦 Orders", "MENU_ORDERS"),
            qr_payload("🌐 ភាសា", "TOGGLE_LANG"),
        ]
    return [
        qr_payload("🛍️ ហាងឌីជីថល", "MENU_SHOP"),
        qr_payload("💎 ថុបអាប់ហ្គេម", "MENU_GAME"),
        qr_payload("📊 សេវា SMM", "MENU_SMM"),
        qr_payload("💳 ដាក់ប្រាក់", "MENU_DEP"),
        qr_payload("👜 កាបូបលុយ", "MENU_WALLET"),
        qr_payload("📦 បញ្ជាទិញ", "MENU_ORDERS"),
        qr_payload("🌐 English", "TOGGLE_LANG"),
    ]

def show_menu(psid, prefix=""):
    b = bal(psid)
    lang = user_lang.get(str(psid), "kh")
    txt = (
        f"{prefix}Kairozen カイロゼン\nBalance: ${b:.2f}"
        if lang == "en"
        else f"{prefix}Kairozen カイロゼン\nសាច់ប្រាក់: ${b:.2f}"
    )
    send_text(psid, txt, main_quick_replies(psid))

# ─── KHQR & Deposit Watcher ───
def _generate_khqr(uid, amount, note=""):
    try:
        from bakong_khqr import KHQR
        k = KHQR(BAKONG_TOKEN)
        return k.create_qr(
            bank_account=BANK_ACCOUNT, merchant_name=MERCHANT_NAME,
            merchant_city=MERCHANT_CITY, amount=round(float(amount), 2),
            currency="USD", bill_number=(note or f"uid{uid}")[:25], static=False,
        ) or ""
    except Exception:
        return ""

def _check_bakong(md5):
    try:
        from bakong_khqr import KHQR
        return KHQR(BAKONG_TOKEN).check_payment(str(md5)) == "PAID"
    except Exception:
        return False

def _watch_deposit(psid, dep_id, amount):
    deadline = time.time() + DEPOSIT_EXPIRE_SEC
    while time.time() < deadline:
        dep = store_deps.get(dep_id)
        if not dep or dep.get("status") == "confirmed":
            return
        if dep.get("md5") and _check_bakong(dep["md5"]):
            add_bal(psid, amount)
            dep["status"] = "confirmed"
            _save(STORE_DEP_FILE, store_deps)
            send_text(psid, f"✅ ដាក់លុយបានជោគជ័យ! +${amount:.2f}\nBalance: ${bal(psid):.2f}", main_quick_replies(psid))
            if ADMIN_PSID:
                send_text(ADMIN_PSID, f"💰 ដាក់លុយ ✅ (Auto)\n👤 {psid}\n💰 ${amount:.2f}")
            return
        time.sleep(5)
    dep = store_deps.get(dep_id)
    if dep and dep.get("status") == "pending":
        dep["status"] = "expired"
        _save(STORE_DEP_FILE, store_deps)
        send_text(psid, "⏰ QR ផុតកំណត់! សូមដាក់ប្រាក់ម្ដងទៀត។", main_quick_replies(psid))

def send_deposit_qr(psid, amount):
    import qrcode
    qr_str = _generate_khqr(psid, amount, f"uid={psid} ${amount}")
    if not qr_str:
        send_text(psid, "⚠️ មានបញ្ហា Generate QR! ទំនាក់ទំនង Admin។")
        return
    try:
        from bakong_khqr import KHQR
        md5_hash = KHQR(BAKONG_TOKEN).generate_md5(qr_str)
    except Exception:
        md5_hash = hashlib.md5(qr_str.encode()).hexdigest()

    dep_id = f"dep_{psid}_{int(time.time())}"
    store_deps[dep_id] = {"uid": str(psid), "amount": float(amount), "status": "pending", "md5": md5_hash}
    _save(STORE_DEP_FILE, store_deps)

    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(qr_str); qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    buf = io.BytesIO(); img.save(buf, format="PNG"); buf.seek(0)

    send_image_bytes(psid, buf, f"💳 ដាក់ប្រាក់ ${float(amount):.2f} (ផុតកំណត់ 5 នាទី)")
    if ADMIN_PSID:
        send_buttons(
            ADMIN_PSID,
            f"📥 ស្នើដាក់លុយថ្មី\n👤 {psid}\n💰 ${float(amount):.2f}",
            [
                {"type": "postback", "title": "✅ យល់ព្រម", "payload": f"DEP_OK:{dep_id}"},
                {"type": "postback", "title": "❌ បដិសេធ", "payload": f"DEP_NO:{dep_id}"},
            ],
        )
    threading.Thread(target=_watch_deposit, args=(psid, dep_id, float(amount)), daemon=True).start()

# ─── SMM & Order Helpers ───
def _smm_api_post(params):
    url = smm_api.get("url", "")
    if not url: return None
    try:
        return http_req.post(url, data=params, timeout=25).json()
    except Exception:
        return None

def _stock_key(pid, idx): return f"{pid}__{idx}"
def _pop_stock(pid, idx):
    key = _stock_key(pid, idx)
    items = stock.get(key, [])
    if not items: return None
    item = items.pop(0)
    stock[key] = items
    _save(STOCK_FILE, stock)
    return item

def _make_order_id(): return f"KZ{int(time.time())%100000:05d}"

# ─── Payload / Action Handlers ───
def handle_payload(psid, payload):
    if payload == "TOGGLE_LANG":
        cur = user_lang.get(str(psid), "kh")
        user_lang[str(psid)] = "en" if cur == "kh" else "kh"
        _save(LANG_FILE, user_lang)
        show_menu(psid, "✅ ")
        return
    if payload == "MENU_WALLET":
        send_text(psid, f"👜 សាច់ប្រាក់: ${bal(psid):.2f}", main_quick_replies(psid)); return
    if payload == "MENU_DEP":
        qrs = [qr_payload(f"${a}", f"DEP_AMT:{a}") for a in [1, 2, 5, 10, 20, 50]]
        qrs.append(qr_payload("✏️ ផ្ទាល់ខ្លួន", "DEP_CUSTOM"))
        send_text(psid, "💳 ជ្រើសចំនួនដាក់ប្រាក់:", qrs); return
    if payload == "DEP_CUSTOM":
        waiting[psid] = {"step": "dep_custom"}
        send_text(psid, "✏️ វាយចំនួន $ (ចាប់ពី 0.10 ឡើងទៅ):"); return
    if payload.startswith("DEP_AMT:"):
        send_deposit_qr(psid, float(payload.split(":", 1)[1])); return
    if payload == "MENU_GAME":
        game_ids = ["mobilelegends", "freefire", "roblox", "pubgmobile"]
        qrs = [qr_payload(f"{p.get('icon','🎮')} {p['name']}", f"GAME:{p['id']}") for p in products if p["id"] in game_ids]
        send_text(psid, "💎 ជ្រើសរើសហ្គេម:", qrs or main_quick_replies(psid)); return
    if payload.startswith("GAME:"):
        gid = payload.split(":", 1)[1]
        p = next((x for x in products if x["id"] == gid), None)
        if not p: return
        qrs = [qr_payload(f"{pl['label']} ${calc_price(pl['price']):.2f}", f"BUY_GAME:{gid}:{i}") for i, pl in enumerate(p.get("plans", []))]
        send_text(psid, f"{p['name']} — ជ្រើសកញ្ចប់:", qrs); return
    if payload.startswith("BUY_GAME:"):
        _, gid, idx = payload.split(":")
        waiting[psid] = {"step": "game_id", "gid": gid, "idx": int(idx)}
        send_text(psid, "🎮 ផ្ញើ User ID / Zone ID / Username របស់អ្នក:"); return
    if payload == "MENU_SHOP":
        game_ids = {"mobilelegends", "freefire", "roblox", "pubgmobile"}
        qrs = [qr_payload(f"{p.get('icon','🛍️')} {p['name']}", f"PROD:{p['id']}") for p in products if p["id"] not in game_ids]
        send_text(psid, "🛍️ ជ្រើសផលិតផល:", qrs or main_quick_replies(psid)); return
    if payload.startswith("PROD:"):
        pid = payload.split(":", 1)[1]
        p = next((x for x in products if x["id"] == pid), None)
        if not p: return
        qrs = [qr_payload(f"{pl['label']} ${calc_price(pl['price']):.2f}", f"BUY_PROD:{pid}:{i}") for i, pl in enumerate(p.get("plans", []))]
        send_text(psid, f"{p['name']} — ជ្រើស Plan:", qrs); return
    if payload.startswith("BUY_PROD:"):
        _, pid, idx = payload.split(":")
        idx = int(idx)
        p = next((x for x in products if x["id"] == pid), None)
        if not p: return
        plan = p["plans"][idx]
        price = calc_price(plan["price"])
        if bal(psid) < price:
            send_text(psid, f"❌ លុយមិនគ្រប់! Balance: ${bal(psid):.2f}", main_quick_replies(psid)); return
        item = _pop_stock(pid, idx)
        if not item:
            send_text(psid, "❌ ស្តុកអស់ហើយ!", main_quick_replies(psid)); return
        ded_bal(psid, price)
        oid = _make_order_id()
        orders[oid] = {"uid": str(psid), "prod_name": p["name"], "plan": plan["label"], "price": price, "items": [item], "ts": int(time.time())}
        _save(ORDERS_FILE, orders)
        val = item["data"] if isinstance(item, dict) else item
        send_text(psid, f"✅ ទិញបានជោគជ័យ! ({oid})\n{val}", main_quick_replies(psid)); return
    if payload == "MENU_SMM":
        cats = []
        for s in smm_services.values():
            if s.get("category") not in cats: cats.append(s.get("category"))
        qrs = [qr_payload(c, f"SMM_CAT:{c}") for c in cats]
        send_text(psid, "📊 ជ្រើស Platform SMM:", qrs or main_quick_replies(psid)); return
    if payload.startswith("SMM_CAT:"):
        cat = payload.split(":", 1)[1]
        qrs = [qr_payload(s.get("label", k), f"SMM_SVC:{k}") for k, s in smm_services.items() if s.get("category") == cat]
        send_text(psid, f"📂 {cat}:", qrs); return
    if payload.startswith("SMM_SVC:"):
        slug = payload.split(":", 1)[1]
        waiting[psid] = {"step": "smm_qty", "slug": slug}
        send_text(psid, "🔢 វាយចំនួន (Quantity) ដែលចង់កម្ម៉ង់:"); return
    if payload == "MENU_ORDERS":
        my = [f"{oid}: {o.get('prod_name') or o.get('label')} (${o.get('price',0):.2f})" for oid, o in {**orders, **smm_orders}.items() if o.get("uid") == str(psid)][-10:]
        send_text(psid, "📦 បញ្ជាទិញ:\n" + ("\n".join(my) if my else "គ្មាន Order"), main_quick_replies(psid)); return
    if payload.startswith("DEP_OK:") and is_admin(psid):
        dep_id = payload.split(":", 1)[1]
        dep = store_deps.get(dep_id)
        if dep and dep.get("status") != "confirmed":
            dep["status"] = "confirmed"; _save(STORE_DEP_FILE, store_deps)
            add_bal(dep["uid"], dep["amount"])
            send_text(dep["uid"], f"✅ Admin បានបញ្ចូលប្រាក់ ${float(dep['amount']):.2f}!", main_quick_replies(dep["uid"]))
            send_text(psid, f"✅ Approved {dep_id}")
        return
    if payload.startswith("DEP_NO:") and is_admin(psid):
        dep_id = payload.split(":", 1)[1]
        if dep_id in store_deps:
            store_deps[dep_id]["status"] = "rejected"; _save(STORE_DEP_FILE, store_deps)
            send_text(psid, f"❌ Rejected {dep_id}")
        return
    show_menu(psid)

def handle_text(psid, text):
    uid_str = str(psid)
    users_db.setdefault(uid_str, {"banned": False})
    users_db[uid_str]["last"] = int(time.time())
    _save(USERS_FILE, users_db)
    if is_banned(psid) and not is_admin(psid):
        send_text(psid, "🚫 គណនីរបស់អ្នកត្រូវបាន ban!"); return

    text = (text or "").strip()
    if text.lower() in ("/start", "start", "menu", "hi", "hello", "សួស្តី"):
        waiting.pop(psid, None)
        show_menu(psid, "👋 ")
        return

    step = waiting.get(psid)
    if step:
        if step["step"] == "dep_custom":
            waiting.pop(psid, None)
            try:
                amt = float(text.replace("$", ""))
                if amt < 0.1: raise ValueError
                send_deposit_qr(psid, amt)
            except Exception:
                send_text(psid, "❌ ចំនួនមិនត្រឹមត្រូវ (ចាប់ពី 0.10 ឡើងទៅ)។")
            return
        if step["step"] == "game_id":
            waiting.pop(psid, None)
            p = next((x for x in products if x["id"] == step["gid"]), None)
            plan = p["plans"][step["idx"]]
            price = calc_price(plan["price"])
            if bal(psid) < price:
                send_text(psid, f"❌ លុយមិនគ្រប់! Balance: ${bal(psid):.2f}", main_quick_replies(psid)); return
            ded_bal(psid, price)
            oid = _make_order_id()
            orders[oid] = {"uid": uid_str, "prod_name": p["name"], "plan": plan["label"], "price": price, "input_id": text, "status": "pending_topup", "ts": int(time.time())}
            _save(ORDERS_FILE, orders)
            send_text(psid, f"✅ បានទទួល Order ({oid}) សម្រាប់ {text}!", main_quick_replies(psid))
            if ADMIN_PSID:
                send_text(ADMIN_PSID, f"🎮 Game Order {oid}\nUser: {psid}\n{p['name']} - {plan['label']}\nID: {text}")
            return
        if step["step"] == "smm_qty":
            try:
                qty = int(re.sub(r"[^\d]", "", text))
                waiting[psid] = {"step": "smm_link", "slug": step["slug"], "qty": qty}
                send_text(psid, "🔗 ផ្ញើ Link របស់អ្នក:")
            except Exception:
                send_text(psid, "❌ វាយចំនួនជាលេខ។")
            return
        if step["step"] == "smm_link":
            waiting.pop(psid, None)
            slug, qty = step["slug"], step["qty"]
            s = smm_services.get(slug)
            if not s: return
            pct = float(smm_profit.get("pct", 20))
            rate = float(s.get("custom_price") or float(s["cost_rate"]) * (1 + pct / 100))
            price = round(calc_price(rate) * qty / 1000, 4)
            if bal(psid) < price:
                send_text(psid, f"❌ លុយមិនគ្រប់! ត្រូវការ ${price:.4f}", main_quick_replies(psid)); return
            ded_bal(psid, price)
            res = _smm_api_post({"key": smm_api.get("key", ""), "action": "add", "service": s["api_id"], "link": text, "quantity": qty}) or {}
            oid = _make_order_id()
            smm_orders[oid] = {"uid": uid_str, "slug": slug, "label": s.get("label", slug), "qty": qty, "price": price, "link": text, "api_order_id": str(res.get("order", "")), "status": "pending", "ts": int(time.time())}
            _save(SMM_ORD_FILE, smm_orders)
            send_text(psid, f"✅ បញ្ជា SMM បានជោគជ័យ! ({oid})\nBalance: ${bal(psid):.2f}", main_quick_replies(psid))
            return

    if is_admin(psid) and text.startswith("/addbal "):
        parts = text.split()
        if len(parts) == 3:
            add_bal(parts[1], float(parts[2]))
            send_text(psid, f"✅ +{parts[2]} -> {parts[1]}")
            return

    show_menu(psid, "❓ ប្រើប៊ូតុងខាងក្រោម:\n")

# ─── Flask Webhook ───
app = Flask(__name__)

def _valid_sig(raw_body, sig_header):
    if not APP_SECRET:
        return True
    if not sig_header or not sig_header.startswith("sha256="):
        return False
    expected = hmac.new(APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig_header.split("=", 1)[1])

@app.route("/webhook", methods=["GET"])
def verify_webhook():
    mode = flask_request.args.get("hub.mode")
    token = (flask_request.args.get("hub.verify_token") or "").strip()
    challenge = flask_request.args.get("hub.challenge", "")
    print(f"WEBHOOK GET mode={mode} token_match={token == (VERIFY_TOKEN or '').strip()}", flush=True)
    if mode == "subscribe" and token == (VERIFY_TOKEN or "").strip():
        return Response(challenge, status=200, mimetype="text/plain")
    return Response("Forbidden", status=403, mimetype="text/plain")

@app.route("/webhook", methods=["POST"])
def receive_webhook():
    raw = flask_request.get_data()
    print(f"WEBHOOK POST len={len(raw)}", flush=True)
    if not _valid_sig(raw, flask_request.headers.get("X-Hub-Signature-256", "")):
        print("WEBHOOK 403: invalid signature", flush=True)
        return "Invalid signature", 403
    data = flask_request.get_json(silent=True) or {}
    if data.get("object") == "page":
        for entry in data.get("entry", []):
            for ev in entry.get("messaging", []):
                sender = ev.get("sender", {}).get("id")
                if not sender:
                    continue
                print(f"MSG from={sender} keys={list(ev.keys())}", flush=True)
                if "message" in ev:
                    msg = ev["message"]
                    qr = msg.get("quick_reply", {}).get("payload")
                    if qr:
                        handle_payload(sender, qr)
                    elif msg.get("text"):
                        handle_text(sender, msg["text"])
                elif "postback" in ev:
                    handle_payload(sender, ev["postback"].get("payload", ""))
    return "EVENT_RECEIVED", 200

@app.route("/health")
def health():
    return jsonify({"status": "ok", "platform": "messenger"})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5055)))
