import io, os, datetime as dt, requests
from PIL import Image, ImageDraw

KEY = os.environ["TMDB_API_KEY"]
# netwerk-id's (series), filmstudio's, en of de dienst in NL gefilterd moet worden
def S(net=(), comp=(), nl=False, prov=()):
    return {"net": list(net), "comp": list(comp), "nl": nl, "prov": list(prov)}

SERVICES = {
    "netflix":     S([213], ["Netflix"], True, ["Netflix"]),
    "prime":       S([1024], ["Amazon Studios", "Amazon MGM Studios"], True, ["Amazon Prime Video"]),
    "appletv":     S([2552], ["Apple Studios", "Apple Original Films"], True, ["Apple TV+", "Apple TV"]),
    "hbomax":      S([49, 3186], [], True, ["HBO Max", "Max"]),
    "skyshowtime": S([5944], [], True, ["SkyShowtime"]),
    "viaplay":     S([1585], [], True, ["Viaplay"]),
    "videoland":   S([1334], [], True, ["Videoland"]),
    "disneyplus":  S([2739], [], True, ["Disney Plus", "Disney+"]),
    "discoveryplus": S([4353], [], True, ["Discovery+", "Discovery +"]),
    "natgeo":      S([43], ["National Geographic"], True),
    "peacock":     S([3353], [], False, ["Peacock Premium"]),
    "hulu":        S([453], [], False, ["Hulu"]),
    "mgmplus":     S([6219, 922], [], False, ["MGM Plus", "MGM+"]),
    "paramountplus": S([4330], [], False, ["Paramount Plus", "Paramount+"]),
    "starz":       S([318], [], False, ["Starz"]),
    "canalplus":   S([285], ["Canal+"], False, ["Canal+"]),
    "britbox":     S([4025], [], False, ["BritBox"]),
    "mubi":        S([], ["MUBI"], False, ["MUBI", "Mubi"]),
}
W, H, PW, PH, GAP = 1920, 1080, 260, 390, 14
NL = {"watch_region": "NL", "with_watch_monetization_types": "flatrate"}
CACHE = {}

def get(path, **params):
    r = requests.get("https://api.themoviedb.org/3" + path,
                     params={"api_key": KEY, **params}, timeout=30)
    r.raise_for_status()
    return r.json()

def api(path, **params):
    return get(path, **params)["results"]

def company_ids(names):
    return [c["id"] for n in names for c in api("/search/company", query=n)
            if c["name"].lower() == n.lower()]

def trending():
    """Wekelijkse TMDB-trends, een keer opgehaald en gedeeld door alle diensten."""
    if "t" not in CACHE:
        CACHE["t"] = [(k, get(f"/{k}/{x['id']}")) for k in ("tv", "movie")
                      for page in range(1, 6)
                      for x in api(f"/trending/{k}/week", page=page)]
    return CACHE["t"]

def discover(kind, pages=2, **p):
    return [(kind, x) for page in range(1, pages + 1)
            for x in api(f"/discover/{kind}", page=page, **p)]

def mix(lists, seen, found):
    for i in range(max(map(len, lists), default=0)):
        for l in lists:
            if i < len(l):
                kind, x = l[i]
                if x.get("poster_path") and (kind, x["id"]) not in seen:
                    seen.add((kind, x["id"]))
                    found.append(x["poster_path"])

def originals(cfg, comp, nl):
    today = dt.date.today().isoformat()
    queries = []
    if cfg["net"]:
        queries.append(("tv", {"with_networks": "|".join(map(str, cfg["net"])),
                               "first_air_date.lte": today}))
    if comp:
        queries.append(("movie", {"with_companies": "|".join(map(str, comp)),
                                  "primary_release_date.lte": today}))
    popular, best = [], []
    for kind, q in queries:
        q = {**q, **(NL if nl else {})}
        popular += discover(kind, sort_by="popularity.desc", **q)
        best += discover(kind, sort_by="vote_average.desc", **{"vote_count.gte": 100}, **q)
    popular.sort(key=lambda k: -k[1].get("popularity", 0))
    best.sort(key=lambda k: -k[1].get("vote_average", 0))
    hot = [(k, x) for k, x in trending()
           if (k == "tv" and {n["id"] for n in x.get("networks", [])} & set(cfg["net"]))
           or {c["id"] for c in x.get("production_companies", [])} & set(comp)]
    found, seen = [], set()
    mix([hot, popular, best], seen, found)
    return found, seen

def catalogue(cfg, found, seen):
    """Te weinig originals: aanvullen met het aanbod van de dienst."""
    region = "NL" if cfg["nl"] else "US"
    wanted = {n.lower() for n in cfg["prov"]}
    for kind in ("tv", "movie"):
        ids = [str(p["provider_id"]) for p in api(f"/watch/providers/{kind}", watch_region=region)
               if p["provider_name"].lower() in wanted]
        if ids:
            mix([discover(kind, with_watch_providers="|".join(ids), watch_region=region,
                          sort_by="popularity.desc")], seen, found)

def titles(cfg):
    comp = company_ids(cfg["comp"])
    found, seen = originals(cfg, comp, cfg["nl"])
    if cfg["nl"] and len(found) < 20:
        found, seen = originals(cfg, comp, False)
    if len(found) < 15:
        print("  weinig originals:", len(found), "- aangevuld met aanbod")
        catalogue(cfg, found, seen)
    return found[:45]

def download(path):
    r = requests.get("https://image.tmdb.org/t/p/w342" + path, timeout=30)
    r.raise_for_status()
    return Image.open(io.BytesIO(r.content)).convert("RGB").resize((PW, PH), Image.LANCZOS)

def render(posters):
    cols, rows = 10, 6
    wall = Image.new("RGB", (cols * (PW + GAP), rows * (PH + GAP)), (10, 10, 14))
    # populairste posters in het zichtbare midden/rechts
    cells = [(c, r) for c in range(cols) for r in range(rows)]
    pos = lambda c, r: (c * (PW + GAP), r * (PH + GAP) - (c % 2) * PH // 2)
    cx, cy = wall.width * 0.6, wall.height * 0.42
    cells.sort(key=lambda k: (pos(*k)[0] + PW/2 - cx)**2 + (pos(*k)[1] + PH/2 - cy)**2)
    for i, cell in enumerate(cells):
        wall.paste(posters[i % len(posters)], pos(*cell))
    wall = wall.rotate(8, resample=Image.BICUBIC, expand=True)
    x, y = (wall.width - W) // 2, (wall.height - H) // 2
    img = wall.crop((x, y, x + W, y + H))
    # donkerder links en onder, zodat tekst leesbaar blijft
    left = Image.new("L", (W, 1))
    left.putdata([int(235 * max(0, 1 - i / (W * 0.7))) for i in range(W)])
    bottom = Image.new("L", (1, H))
    bottom.putdata([int(230 * max(0, (i / H - 0.5) / 0.5)) for i in range(H)])
    black = Image.new("RGB", (W, H), (8, 8, 12))
    for mask in (left, bottom):
        img.paste(black, (0, 0), mask.resize((W, H)))
    return img

if __name__ == "__main__":
    os.makedirs("backdrops", exist_ok=True)
    failed = []
    for name, cfg in SERVICES.items():
        try:
            posters = [download(p) for p in titles(cfg)]
            if not posters:
                raise RuntimeError("geen titels gevonden")
            render(posters).save(f"backdrops/{name}.jpg", quality=88)
            print(name, len(posters))
        except Exception as e:
            failed.append(name)
            print(name, "mislukt:", type(e).__name__)   # geen URL loggen (bevat de key)
    if failed:
        raise SystemExit("Mislukt: " + ", ".join(failed))
