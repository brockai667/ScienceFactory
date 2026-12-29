# -*- coding: utf-8 -*-
"""Priame nahratie na YouTube bez Buffera (YouTube Data API v3), vola ho publish.py. Prevzate z vydavaca ostatnych fabrik.

Zapne sa samo, ked su nastavene YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN. Tajomstva sa nikdy nevypisuju."""
import datetime as dt
import json
import os
import re
import time
from pathlib import Path

import requests

API = "https://www.googleapis.com/youtube/v3"
NAHRAJ = "https://www.googleapis.com/upload/youtube/v3/videos"
KLUCE = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")


class Odmietnute(Exception):
    """YouTube jasne povedal nie a video tam urcite nie je ."""


def zapnute():
    return all(os.environ.get(k, "").strip() for k in KLUCE)


def dovod(r):
    try:
        e = r.json()["error"]
        if isinstance(e, str):                       # prihlasovaci server
            return f"HTTP {r.status_code} {e}"
        return f"HTTP {r.status_code} {(e.get('errors') or [{}])[0].get('reason', '')}: {re.sub('<[^>]+>', '', e.get('message', ''))}"[:250]
    except Exception:
        return f"HTTP {r.status_code}"


def pristup():
    c, s, o = (os.environ[k].strip() for k in KLUCE)
    r = requests.post("https://oauth2.googleapis.com/token", timeout=30,
                      data={"client_id": c, "client_secret": s, "refresh_token": o, "grant_type": "refresh_token"})
    if r.status_code != 200:
        raise Odmietnute("prihlasenie na YouTube neplati: " + dovod(r))
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def citaj(h, co, **p):
    r = requests.get(f"{API}/{co}", params=p, headers=h, timeout=30)
    if r.status_code != 200:
        raise Odmietnute(f"{co}: {dovod(r)}")
    return r.json()


def moj_kanal(h, ocakavany=None):
    k = (citaj(h, "channels", part="snippet,contentDetails", mine="true").get("items") or [None])[0]
    if not k:
        raise Odmietnute("prihlasenie nema ziadny kanal")
    if ocakavany and k["id"] != ocakavany:
        raise Odmietnute(f"prihlasenie patri kanalu {k['snippet']['title']} ({k['id']}), nie {ocakavany}: nenahravam")
    return {"id": k["id"], "meno": k["snippet"]["title"], "nahrate": k["contentDetails"]["relatedPlaylists"]["uploads"]}


def posledne(h, k, pocet=25):
    """[(id, titulok)] naposledy nahratych videi kanala, aj sukromnych a naplanovanych."""
    try:
        d = citaj(h, "playlistItems", part="snippet", playlistId=k["nahrate"], maxResults=pocet)
    except Odmietnute as e:
        if "HTTP 404" in str(e):                    # kanal este nema ziadne video
            return []
        raise
    return [(p["snippet"]["resourceId"]["videoId"], p["snippet"]["title"].strip()) for p in d.get("items") or []]


def cisto(t):
    return t.replace("<", "").replace(">", "")      # tieto dva znaky YouTube v texte odmieta


def telo(titulok, popis, due, kategoria):
    if due > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5):
        stav = {"privacyStatus": "private", "publishAt": due.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    else:
        stav = {"privacyStatus": "public"}
    return {"snippet": {"title": titulok, "description": cisto(popis)[:4900], "categoryId": str(kategoria),
                        "tags": re.findall(r"#(\w+)", popis)[:15]},
            "status": {**stav, "selfDeclaredMadeForKids": False}}


def posli(url, h, mp4, pokusov=6):
    """Posle subor; pri vypadku sa opyta, kolko uz dorazilo, a pokracuje od toho miesta. Vrati odpoved s videom."""
    n, od = mp4.stat().st_size, 0
    for i in range(pokusov):
        try:
            with open(mp4, "rb") as f:
                f.seek(od)
                r = requests.put(url, data=f, timeout=(30, 600),
                                 headers={**h, "Content-Type": "video/mp4", "Content-Length": str(n - od), "Content-Range": f"bytes {od}-{n - 1}/{n}"})
            if r.status_code in (200, 201):
                return r.json()
            if 400 <= r.status_code < 500 and r.status_code not in (408, 429):
                raise (Odmietnute if i == 0 else RuntimeError)("nahratie: " + dovod(r))    # po vypadku uz video na YouTube byt moze
        except requests.RequestException:
            pass
        time.sleep(min(60, 3 * 2 ** i))
        try:
            r = requests.put(url, headers={**h, "Content-Length": "0", "Content-Range": f"bytes */{n}"}, timeout=60)
        except requests.RequestException:
            continue
        if r.status_code in (200, 201):
            return r.json()
        if r.status_code == 308:
            m = re.match(r"bytes=0-(\d+)", r.headers.get("Range", ""))
            od = int(m[1]) + 1 if m else 0
    raise RuntimeError("nahratie na YouTube sa prerusilo, dalsi beh zisti, ci tam video je")


def nahraj(mp4, titulok, popis, due, kanal_id, kategoria):
    """Nahra video ako sukromne s casom zverejnenia. Vrati jeho ID. To iste video druhykrat nenahra (podla titulku)."""
    mp4, titulok = Path(mp4), cisto(titulok).strip()[:100].strip()
    if not kanal_id:
        raise Odmietnute("chyba id kanala, neviem overit kanal")
    h = pristup()
    k = moj_kanal(h, kanal_id)
    for vid, t in posledne(h, k):
        if t == titulok:
            print(f"  [youtube] {vid} uz na kanali je, znova nenahravam")
            return vid
    r = requests.post(NAHRAJ, params={"uploadType": "resumable", "part": "snippet,status"}, timeout=60,
                      headers={**h, "Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Type": "video/mp4",
                               "X-Upload-Content-Length": str(mp4.stat().st_size)},
                      data=json.dumps(telo(titulok, popis, due, kategoria)).encode())
    if r.status_code != 200 or not r.headers.get("Location"):
        raise Odmietnute(dovod(r))
    return posli(r.headers["Location"], h, mp4)["id"]
