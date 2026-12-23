# Neuer Signal-Bot: Trend 2h + Volumen 2h + PBD 4h auf 20 Coins, mit Testkonto (kein echtes Geld)
# Laeuft neben smc_bot.py. Eigene Dateien: state_neu.json, journal_neu.csv
import csv, json, math, os, time, urllib.request, urllib.error
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

# ================= EINSTELLUNGEN =================
GRUPPEN = [["BTC", "ETH", "SOL", "XRP", "BNB", "ADA", "DOGE", "LTC", "LINK", "AVAX"],
           ["TRX", "DOT", "BCH", "ETC", "ATOM", "UNI", "NEAR", "XLM", "AAVE", "FIL"]]
START_KONTO = 1000.0
STUFEN = [(2000, 3.5), (5000, 7), (10000, 14), (50000, 35), (float("inf"), 175)]   # Konto bis ... -> Risiko je Trade
GEWICHT = {"A": 1.0, "B": 0.5, "C": 0.5, "D": 0.0}   # A = Coin stark + Markt ruhig, B/C = eins davon, D = kein Trade
KOSTEN = 0.0014            # Gebuehr + Slippage, Ein- und Ausstieg zusammen
FUNDING_LONG = 0.0003      # geschaetzte Finanzierungskosten je Tag (nur Longs)
MAX_DIST_R = 0.3           # Hinweis "auslassen", wenn der Kurs schon so weit weg ist
H2, H4, TAG = 2 * 3600000, 4 * 3600000, 24 * 3600000
TZ = ZoneInfo("Europe/Berlin")
STATE, JOURNAL = "state_neu.json", "journal_neu.csv"
FELDER = ["strat", "sym", "side", "stufe", "entry_time", "exit_time", "entry", "sl", "tp", "reason", "r", "eur", "konto"]

# ================= DATEN =================
def fetch(sym, iv, total):
    fehler = None
    for base in ("https://data-api.binance.vision", "https://api.binance.com"):
        try:
            out, end = {}, None
            while len(out) < total:
                url = f"{base}/api/v3/klines?symbol={sym}USDT&interval={iv}&limit=1000" + (f"&endTime={end}" if end else "")
                req = urllib.request.Request(url, headers={"User-Agent": "neu-bot"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    rows = json.loads(r.read().decode())
                for k in rows:
                    out[int(k[0])] = [int(k[0])] + [float(x) for x in k[1:6]]
                if len(rows) < 1000:
                    break
                end = int(rows[0][0]) - 1
            return [out[t] for t in sorted(out)][-total:]
        except Exception as e:
            fehler = e
    raise RuntimeError(f"{sym} {iv}: {fehler}")

# ================= TREND 2h UND VOLUMEN 2h =================
def signale_2h(b):
    # liefert je Kerze: ATR, Trend-Signal, Volumen-Signal (1 = long, -1 = short, 0 = nichts)
    n = len(b); atr = [0.0] * n; tr_s = [0] * n; vo_s = [0] * n
    num = den = 0.0; q = 1 - 2 / 276          # EMA 275
    oben = unten = False
    for i in range(n):
        t, o, h, l, c, v = b[i]
        tr = h - l if i == 0 else max(h - l, abs(h - b[i - 1][4]), abs(l - b[i - 1][4]))
        atr[i] = tr if i == 0 else atr[i - 1] + (tr - atr[i - 1]) / 14
        num = num * q + c; den = den * q + 1; ema = num / den
        if i < 55:
            continue
        hi = max(x[2] for x in b[i - 55:i]); lo = min(x[3] for x in b[i - 55:i])
        jo, ju = c > hi, c < lo
        if jo and not oben and c > ema: tr_s[i] = 1
        if ju and not unten and c < ema: tr_s[i] = -1
        oben, unten = jo, ju
        mv = sum(x[5] for x in b[i - 24:i]) / 24
        if mv > 0 and v > 3 * mv:
            r = (c - o) / atr[i - 1]
            vo_s[i] = 1 if r > 1.5 else -1 if r < -1.5 else 0
    return atr, tr_s, vo_s

def simuliere_2h(b, offen_open, atr, sig, hold=168, ziel=3.0):
    # b = geschlossene Kerzen; Einstieg = Eroeffnung der naechsten Kerze; Stop zaehlt vor Ziel
    n = len(b); trades = []; frei = 0
    for i in range(55, n):
        if sig[i] == 0 or i < frei:
            continue
        s = sig[i]; e = b[i + 1][1] if i + 1 < n else offen_open; k = 3 * atr[i]
        sl, tp = e - s * k, e + s * ziel * k
        t = dict(sd=s, e=e, sl=sl, tp=tp, sp=k / e, t_in=b[i][0] + H2, t_out=None)
        j = i + 1
        while j < n:
            _, o, h, l, c, _ = b[j]; x = None
            if (s > 0 and l <= sl) or (s < 0 and h >= sl):
                x = sl if j == i + 1 else (min(o, sl) if s > 0 else max(o, sl)); grund = "Stop-Loss"
            elif (s > 0 and h >= tp) or (s < 0 and l <= tp):
                x, grund = tp, "Ziel erreicht"
            elif j - i >= hold:
                x, grund = c, "Zeitstopp - jetzt schliessen"
            if x is not None:
                t.update(t_out=b[j][0] + H2, x=x, grund=grund, g=s * (x - e) / k); break
            j += 1
        trades.append(t)
        frei = j if t["t_out"] else n
    return trades

# ================= PBD 4h (wie im alten Bot) =================
def pbd_zone(h, l, c, end, a):
    for W in range(40, 7, -4):
        st = end - W + 1
        if st < 0 or a is None: continue
        hi = max(h[st:end + 1]); lo = min(l[st:end + 1]); H = hi - lo
        if not (a <= H <= 6 * a): continue
        mid = (hi + lo) / 2; cr = prev = 0
        for k in range(st, end + 1):
            sg = 1 if c[k] > mid else -1 if c[k] < mid else 0
            if sg != 0:
                if prev != 0 and sg != prev: cr += 1
                prev = sg
        if cr < 3: continue
        tt = tb = 0; lt = lb = -100
        for pos, k in enumerate(range(st, end + 1)):
            if h[k] >= hi - 0.15 * H:
                if pos - lt > 2: tt += 1
                lt = pos
            if l[k] <= lo + 0.15 * H:
                if pos - lb > 2: tb += 1
                lb = pos
        if tt >= 2 and tb >= 2: return hi, lo
    return None

def simuliere_pbd(b):
    o, h, l, c = ([x[k] for x in b] for k in (1, 2, 3, 4)); n = len(b)
    atr = [None] * n; trs = []
    for i in range(n):
        tr = h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        if i < 14:
            trs.append(tr)
            if i == 13: atr[i] = sum(trs) / 14
        else: atr[i] = (atr[i - 1] * 13 + tr) / 14
    trades = []; t = None; bar = 0; frei = 0
    for i in range(60, n):
        if t is not None and i > bar:
            s = t["sd"]
            stop = l[i] <= t["sl"] if s == 1 else h[i] >= t["sl"]
            ziel = h[i] >= t["tp"] if s == 1 else l[i] <= t["tp"]
            if stop or ziel or i - bar >= 95:
                x = (min(o[i], t["sl"]) if s == 1 else max(o[i], t["sl"])) if stop else t["tp"] if ziel else c[i]
                t.update(t_out=b[i][0] + H4, x=x, g=s * (x - t["e"]) / (t["sp"] * t["e"]),
                         grund="Stop-Loss" if stop else "Ziel erreicht" if ziel else "Zeitstopp - jetzt schliessen")
                t = None; frei = i + 1
        if t is not None or i < frei: continue
        z = pbd_zone(h, l, c, i - 2, atr[i - 1])
        if z is None: continue
        hi, lo = z; s = 1 if c[i - 1] > hi else -1 if c[i - 1] < lo else 0
        if s == 0: continue
        body = abs(c[i] - o[i]); auf = max(o[i], c[i]); ab = min(o[i], c[i])
        innen = min(o[i - 1], c[i - 1]) <= ab and auf <= max(o[i - 1], c[i - 1])
        docht = h[i] - auf if s == 1 else ab - l[i]
        if not (c[i] > hi if s == 1 else c[i] < lo) or (innen and docht >= 2 * max(body, 1e-12)): continue
        sl = lo - 0.1 * atr[i] if s == 1 else hi + 0.1 * atr[i]; k = abs(c[i] - sl)
        if k <= 0: continue
        t = dict(sd=s, e=c[i], sl=sl, tp=c[i] + s * 2 * k, sp=k / c[i], t_in=b[i][0] + H4, t_out=None)
        bar = i; trades.append(t)
    return trades

# ================= EINSTUFUNG A/B/C/D =================
def std(x):
    m = sum(x) / len(x); return math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))

def einstufung(tage, gruppe, sym, sd, t_in):
    # tage[sym] = {Tagesbeginn: Schlusskurs}; es zaehlen nur Tage, die vor dem Einstieg abgeschlossen waren
    heute = t_in // TAG * TAG
    lr = {}
    for s in gruppe:
        cl = [tage.get(s, {}).get(heute - k * TAG) for k in range(32, 0, -1)]
        if all(cl): lr[s] = [math.log(cl[i] / cl[i - 1]) for i in range(1, 32)]
    if sym not in lr or len(lr) < 5: return "D"
    staerke = {s: sum(x[-14:]) / max(std(x[-30:]), 1e-12) for s, x in lr.items()}
    rang = sum(v <= staerke[sym] for v in staerke.values()) / len(staerke)
    stark = rang > 0.5 if sd > 0 else rang <= 0.5
    m = [sum(x[k] for x in lr.values()) / len(lr) for k in range(-20, 0)]
    ruhig = abs(sum(m)) / max(sum(abs(v) for v in m), 1e-12) <= 0.2
    return "A" if stark and ruhig else "B" if stark else "C" if ruhig else "D"

# ================= AUSGABE =================
def send(msg):
    hook = (os.environ.get("DISCORD_WEBHOOK_NEU") or os.environ.get("DISCORD_WEBHOOK") or "").strip()
    print("----\n" + msg)
    if not hook: return
    data = json.dumps({"content": msg[:1990]}).encode()
    for _ in range(4):
        req = urllib.request.Request(hook, data=data, headers={"Content-Type": "application/json", "User-Agent": "neu-bot"})
        try:
            urllib.request.urlopen(req, timeout=20); time.sleep(1); return
        except urllib.error.HTTPError as e:
            if e.code != 429:
                print("Discord-Fehler", e.code); return
            time.sleep(3)
        except Exception as e:
            print("Discord-Fehler", e); time.sleep(3)

def sende_bloecke(bloecke):
    text = ""
    for b in bloecke:
        if text and len(text) + len(b) > 1900:
            send(text); text = ""
        text += ("\n\n" if text else "") + b
    if text: send(text)

def zeit(ms, f="%d.%m. %H:%M"): return datetime.fromtimestamp(ms / 1000, TZ).strftime(f)
def preis(p): return f"{p:.{max(2, 4 - math.floor(math.log10(p)))}f}"
def eur(x, plus=False): return (f"{x:+,.2f}" if plus else f"{x:,.2f}").replace(",", "_").replace(".", ",").replace("_", ".") + " €"

def lies(datei):
    return list(csv.DictReader(open(datei, newline=""))) if os.path.exists(datei) else []

def tabelle(Z, offen_eur):
    neu = lies(JOURNAL); alt = lies("journal.csv")[Z.get("alt_zeilen", 0):]
    def zeile(name, rows):
        r = [float(x["r"]) for x in rows]; n = len(r)
        return f"{name:<12}{n:>6}{(sum(v > 0 for v in r) / n * 100 if n else 0):>7.0f}%{sum(r):>+8.1f}R"
    z = [f"{'seit Start':<12}{'Trades':>6}{'Gewinn':>8}{'Summe':>9}", zeile("NEU gesamt", neu)]
    z += [zeile("- " + s, [x for x in neu if x["strat"] == s]) for s in ("Trend 2h", "Volumen 2h", "PBD 4h")]
    z += [zeile("ALTER Bot", alt)]
    ges = Z["konto"] + offen_eur
    return ("```\n" + "\n".join(z) + f"\n\nTestkonto   {eur(ges)} ({(ges / START_KONTO - 1) * 100:+.1f}%)"
            + f"\ndavon offen {eur(offen_eur, True)} in {len(Z['offen'])} Trades\n```")

# ================= HAUPTTEIL =================
def main():
    now = int(time.time() * 1000); grenze = now // H2 * H2
    Z = json.load(open(STATE)) if os.path.exists(STATE) else {}
    erststart = not Z
    if erststart:
        Z = dict(konto=START_KONTO, start=grenze, last={}, offen={}, fehl=0, alt_zeilen=len(lies("journal.csv")),
                 woche=zeit(now, "%G-%V"))
    coins = [s for g in GRUPPEN for s in g]
    if all(Z["last"].get(s, 0) >= grenze for s in coins):
        print("Keine neue 2h-Kerze"); return
    d2, d4, tage, fehler = {}, {}, {}, []
    for s in coins:
        try:
            a, p, d = fetch(s, "2h", 1500), fetch(s, "4h", 1000), fetch(s, "1d", 40)
            zu = [x for x in a if x[0] + H2 <= now]
            if not zu or zu[-1][0] + H2 != grenze: raise RuntimeError(f"{s}: letzte Kerze fehlt")
            d2[s] = (zu, a[-1]); d4[s] = [x for x in p if x[0] + H4 <= now]
            tage[s] = {x[0]: x[4] for x in d if x[0] + TAG <= now}
        except Exception as e:
            fehler.append(s); print("Datenfehler", e)
    if fehler and (Z["fehl"] < 4 or len(fehler) > 10):      # in 15 Minuten nochmal; nach 4 Versuchen ohne diese Coins
        Z["fehl"] += 1
        if not erststart: json.dump(Z, open(STATE, "w"), indent=1)
        print("Abbruch, neuer Versuch beim naechsten Lauf"); return
    Z["fehl"] = 0
    kurs = {s: d2[s][1][4] for s in d2}
    def offen_eur():
        return sum(t["risiko"] * t["sd"] * (kurs[t["sym"]] - t["e"]) / t["e"] / t["sp"] for t in Z["offen"].values() if t["sym"] in kurs)

    ein, aus = [], []
    for g in GRUPPEN:
        for s in g:
            if s not in d2: continue
            seit = Z["last"].get(s); Z["last"][s] = grenze
            if seit is None: continue                       # erster Lauf: keine alten Signale melden
            b, akt = d2[s]; oo = akt[1] if akt[0] == grenze else b[-1][4]
            atr, ts, vs = signale_2h(b)
            for st, tr in (("Trend 2h", simuliere_2h(b, oo, atr, ts)), ("Volumen 2h", simuliere_2h(b, oo, atr, vs)),
                           ("PBD 4h", simuliere_pbd(d4[s]))):
                for t in tr:
                    key = f"{st}|{s}|{t['t_in']}"
                    if t["t_in"] > seit:
                        stufe = einstufung(tage, g, s, t["sd"], t["t_in"])
                        if GEWICHT[stufe] > 0: ein.append((key, st, s, stufe, t))
                    if t["t_out"] and t["t_out"] > seit: aus.append((key, st, s, t))
    bloecke, rows = [], []
    # --- Ausstiege zuerst (nur Trades, die der Bot auch gemeldet hat) ---
    def schliesse(key, st, s, t):
        p = Z["offen"].pop(key, None)
        if p is None: return
        tg = (t["t_out"] - t["t_in"]) / TAG
        r = t["g"] - (KOSTEN + (FUNDING_LONG * tg if t["sd"] > 0 else 0)) / t["sp"]
        geld = r * p["risiko"]; Z["konto"] += geld
        seite = "LONG" if t["sd"] > 0 else "SHORT"
        rows.append(dict(strat=st, sym=s, side=seite, stufe=p["stufe"], entry_time=zeit(t["t_in"], "%d.%m.%Y %H:%M"),
                         exit_time=zeit(t["t_out"], "%d.%m.%Y %H:%M"), entry=preis(p["e"]), sl=preis(p["sl"]), tp=preis(p["tp"]),
                         reason=t["grund"], r=round(r, 3), eur=round(geld, 2), konto=round(Z["konto"], 2)))
        bloecke.append(f"NEU · Trade beendet: {seite} {s} ({st})\n{t['grund']} bei {preis(t['x'])}\n**{eur(geld, True)}** ({r:+.2f}R)")
    for a in sorted(aus, key=lambda a: a[3]["t_out"]): schliesse(*a)
    # --- Einstiege ---
    for key, st, s, stufe, t in sorted(ein, key=lambda x: x[4]["t_in"]):
        konto = Z["konto"] + offen_eur(); risiko = next(r for g, r in STUFEN if konto < g) * GEWICHT[stufe]
        Z["offen"][key] = dict(sym=s, sd=t["sd"], e=t["e"], sl=t["sl"], tp=t["tp"], sp=t["sp"], stufe=stufe, risiko=risiko)
        pos = risiko / t["sp"]; hebel = max(1, min(10, int(0.8 / t["sp"])))
        dist = t["sd"] * (kurs[s] - t["e"]) / t["e"] / t["sp"]
        txt = (f"**NEU · {'KAUFEN (LONG)' if t['sd'] > 0 else 'VERKAUFEN (SHORT)'} {s}** – {st}, {'volles' if stufe == 'A' else 'halbes'} Risiko\n"
               f"Einstieg: {preis(t['e'])}\nStop: {preis(t['sl'])}\nZiel: {preis(t['tp'])}\n"
               f"Verlust am Stop: {eur(risiko)} → Position {pos:.0f} €, bei {hebel}x Hebel {pos / hebel:.0f} € Einsatz\n"
               f"Signal von {zeit(t['t_in'])}, Kurs jetzt {preis(kurs[s])}")
        if abs(dist) > MAX_DIST_R: txt += "\nACHTUNG: Kurs ist schon zu weit weg – auslassen"
        bloecke.append(txt)
        if t["t_out"]: schliesse(key, st, s, t)              # nur nach laengerem Ausfall: schon wieder beendet
    # --- speichern, dann senden ---
    if rows:
        neu = not os.path.exists(JOURNAL)
        with open(JOURNAL, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FELDER)
            if neu: w.writeheader()
            w.writerows(rows)
    if rows: bloecke.append(f"Testkonto: {eur(Z['konto'] + offen_eur())} · offene Trades: {len(Z['offen'])}")
    lokal = datetime.fromtimestamp(now / 1000, TZ); woche = zeit(now, "%G-%V")
    if lokal.weekday() == 6 and lokal.hour >= 18 and Z["woche"] != woche:
        Z["woche"] = woche; bloecke.append("**Wochenübersicht**\n" + tabelle(Z, offen_eur()))
    if erststart:
        Z["woche"] = ""
        bloecke.append(f"**Neuer Bot gestartet** – {len(d2)} Coins, Testkonto {eur(START_KONTO)}, kein echtes Geld.\n"
                       "Seine Nachrichten beginnen mit NEU. Sonntags kommt eine Übersicht: neuer gegen alter Bot.")
    json.dump(Z, open(STATE, "w"), indent=1)
    sende_bloecke(bloecke)

if __name__ == "__main__":
    main()
